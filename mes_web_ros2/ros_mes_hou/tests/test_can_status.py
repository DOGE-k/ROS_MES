import asyncio
import json
import os
import unittest
from contextlib import ExitStack
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import control
from app.core.security import create_access_token
from app.db import models
from app.db.database import Base, get_db
from app.ros import get_ros_dispatcher, reset_ros_dispatcher
from app.ros.can_status import can_status_updates
from app.ros.runtime_settings import RuntimeSettings, SettingsChange
from app.ros.profile import ROS2_PROFILE
from app.ros.rosbridge import _RosbridgeStatusWatcher


def publish(topic, data):
    return json.dumps({"op": "publish", "topic": topic, "msg": {"data": data}})


class WatcherCanStatusTest(unittest.IsolatedAsyncioTestCase):
    async def test_subscribes_to_ros2_can_fault_topic_and_reads_event(self):
        watcher = _RosbridgeStatusWatcher(ROS2_PROFILE, "ws://test")
        robot_topic = ROS2_PROFILE.topics["robot_status"]
        can_topic = ROS2_PROFILE.topics["feedback_can_fault"]
        subscriptions = []
        frames = iter([
            publish(robot_topic, "测试运行中"),
            publish(can_topic, json.dumps({"state": "failed", "detail": "USB lost"})),
        ])

        class FakeBridge:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def send(self, raw):
                subscriptions.append(json.loads(raw))

            async def recv(self):
                raw = next(frames, None)
                if raw is None:
                    watcher._set_connected(False)
                    watcher.stop()
                    return ""
                return raw

        with patch("app.ros.rosbridge.websockets.connect", return_value=FakeBridge()):
            await asyncio.wait_for(watcher._main(), 1)

        self.assertEqual([
            {"op": "subscribe", "topic": robot_topic, "type": "std_msgs/msg/String"},
            {"op": "subscribe", "topic": can_topic, "type": "std_msgs/msg/String"},
        ], subscriptions)
        self.assertEqual("测试运行中", watcher.snapshot()["robot_status"])
        self.assertEqual("failed", watcher.can_status("real", 1)["can_state"])
        self.assertEqual("USB lost", watcher.can_status("real", 1)["detail"])

    async def test_status_reports_disconnect_fault_and_recovery(self):
        watcher = _RosbridgeStatusWatcher(ROS2_PROFILE, "ws://test")
        self.assertEqual("mock", watcher.can_status("mock", 5)["status"])
        self.assertEqual("ros_disconnected", watcher.can_status("real", 5)["status"])

        watcher._set_connected(True)
        status = watcher.can_status("real", 5)
        self.assertEqual("connected", status["status"])
        self.assertFalse(status["confirmed_by_event"])
        self.assertIsNone(status["can_state"])

        can_topic = ROS2_PROFILE.topics["feedback_can_fault"]
        watcher._ingest(publish(can_topic, json.dumps({
            "state": "failed", "message": "CAN 掉线", "detail": "USB lost",
            "channel": "can0", "timestamp": 12.5,
        })), ROS2_PROFILE.topics["robot_status"])
        status = watcher.can_status("real", 5)
        self.assertEqual("failed", status["status"])
        self.assertEqual("failed", status["can_state"])
        self.assertTrue(status["confirmed_by_event"])
        self.assertEqual("CAN 掉线", status["message"])
        self.assertEqual("USB lost", status["detail"])
        self.assertEqual("can0", status["channel"])
        self.assertEqual(12.5, status["timestamp"])
        self.assertEqual(5, status["connection_revision"])

        watcher._set_connected(False)
        self.assertEqual("ros_disconnected", watcher.can_status("real", 5)["status"])
        watcher._set_connected(True)
        self.assertEqual("failed", watcher.can_status("real", 5)["status"])

        self.assertFalse(watcher.can_status("real", 6)["confirmed_by_event"])
        watcher._ingest(publish(can_topic, json.dumps({"state": " OK "})),
                        ROS2_PROFILE.topics["robot_status"])
        status = watcher.can_status("real", 6)
        self.assertEqual("connected", status["status"])
        self.assertEqual("ok", status["can_state"])
        self.assertEqual(6, status["connection_revision"])
        self.assertTrue(status["confirmed_by_event"])

    async def test_reconnect_and_revision_require_new_can_event(self):
        watcher = _RosbridgeStatusWatcher(ROS2_PROFILE, "ws://test")
        watcher._set_connected(True)
        topic = ROS2_PROFILE.topics["feedback_can_fault"]
        for revision in (1, 2):
            watcher.can_status("real", revision)
            watcher._ingest_can_status(topic, {"data": '{"state":"ok","detail":"old"}'})
            self.assertTrue(watcher.can_status("real", revision)["confirmed_by_event"])
            if revision == 1:
                watcher._set_connected(False)
                watcher._set_connected(True)
            status = watcher.can_status("real", revision if revision == 1 else revision + 1)
            self.assertFalse(status["confirmed_by_event"])
            for key in ("can_state", "detail", "updated_at"):
                self.assertIsNone(status[key])
        watcher._ingest_can_status(topic, {"data": '{"state":"ok"}'})
        self.assertTrue(watcher.can_status("real", 3)["confirmed_by_event"])


class CanStatusRoutesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.patches = ExitStack()
        self.addCleanup(self.patches.close)
        self.patches.enter_context(patch.dict(os.environ, {"ROS_VERSION": "2"}))
        self.patches.enter_context(
            patch.object(_RosbridgeStatusWatcher, "start", autospec=True))
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        with sessions() as db:
            for index, name in enumerate(("active", "locked", "deleted"), 1):
                db.add(models.User(User_id=index, User_name=name, Password="x", Creator_id=1,
                                   Is_lock=name == "locked", Del_flag=name == "deleted"))
            db.commit()

        def database():
            with sessions() as db:
                yield db

        self.token = create_access_token({"sub": "active"})
        self.settings = RuntimeSettings(sessions)
        self.patches.enter_context(patch("app.ros.runtime_settings.runtime_settings", self.settings))
        self.patches.enter_context(patch.object(control, "runtime_settings", self.settings))
        reset_ros_dispatcher()
        self.addCleanup(reset_ros_dispatcher)
        self.app = FastAPI()
        self.app.include_router(control.router, prefix="/api/control")
        self.app.dependency_overrides[get_db] = database

    def headers(self):
        return [(b"authorization", f"Bearer {self.token}".encode())]

    async def get_status(self):
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        await self.app({
            "type": "http", "method": "GET", "path": "/api/control/can_status",
            "query_string": b"", "headers": self.headers(),
        }, receive, send)
        return sent[0]["status"], json.loads(sent[-1]["body"])

    async def connect(self, query=b"", headers=None, *, allowed=True):
        incoming, outgoing = asyncio.Queue(), asyncio.Queue()
        scope = {
            "type": "websocket", "path": "/api/control/can_status/ws",
            "query_string": query, "headers": headers or [], "subprotocols": [],
        }
        socket = asyncio.create_task(self.app(scope, incoming.get, outgoing.put))
        self.addAsyncCleanup(socket_cleanup, socket)
        await incoming.put({"type": "websocket.connect"})
        event = await asyncio.wait_for(outgoing.get(), 2)
        self.assertFalse(scope["query_string"])
        if not allowed:
            self.assertEqual("websocket.close", event["type"])
            self.assertEqual(1008, event["code"])
            await asyncio.wait_for(socket, 2)
            self.assertTrue(outgoing.empty())
            return

        self.assertEqual("websocket.accept", event["type"])

        async def snapshot():
            return json.loads((await asyncio.wait_for(outgoing.get(), 2))["text"])

        return incoming, socket, snapshot

    async def test_ws_rejects_missing_invalid_expired_unknown_deleted_and_locked_before_accept(self):
        expired = create_access_token({"sub": "active"}, expires_delta=timedelta(minutes=-1))
        with patch.object(control, "get_ros_dispatcher") as dispatcher:
            await self.connect(allowed=False)
            await self.connect(headers=[(b"authorization", b"Basic invalid")], allowed=False)
            tokens = ["invalid", expired] + [create_access_token({"sub": name})
                                           for name in ("unknown", "deleted", "locked")]
            for token in tokens:
                await self.connect(query=f"token={token}".encode(), allowed=False)
                await self.connect(headers=[(b"authorization", f"Bearer {token}".encode())], allowed=False)
            dispatcher.assert_not_called()

    async def test_existing_socket_sees_mock_address_revision_and_return_to_real(self):
        incoming, socket, snapshot = await self.connect(query=f"token={self.token}".encode())
        self.assertEqual("ros_disconnected", (await snapshot())["status"])
        operator = SimpleNamespace(User_name="active")
        changes = [dict(ros_mode="mock"), dict(ros_url="ws://test.invalid:9010"), dict(ros_mode="real")]
        for revision, change in enumerate(changes, 1):
            await asyncio.to_thread(control.update_debug_settings,
                                    SettingsChange(expected_revision=revision - 1, changes=change), operator)
            state = await snapshot()
            self.assertEqual(revision, state["connection_revision"])
            self.assertEqual("mock" if revision < 3 else "ros_disconnected", state["status"])
            self.assertFalse(state["confirmed_by_event"])
        await incoming.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(socket, 2)

    async def test_dispatcher_replacement_wakes_subscribers(self):
        get_ros_dispatcher()
        with can_status_updates.subscribe() as changed:
            reset_ros_dispatcher()
            await asyncio.wait_for(changed.wait(), 1)
            changed.clear()
            get_ros_dispatcher()
            await asyncio.wait_for(changed.wait(), 1)

    async def test_status_route_and_websocket_push_changes(self):
        incoming, socket, snapshot = await self.connect(headers=self.headers())
        initial = await snapshot()
        self.assertEqual("ros_disconnected", initial["status"])
        self.assertEqual((200, {
            "code": 200,
            "message": "当前 CAN 连接状态",
            "data": initial,
        }), await self.get_status())

        watcher = get_ros_dispatcher()._watcher
        await asyncio.to_thread(watcher._set_connected, True)
        self.assertEqual("connected", (await snapshot())["status"])

        can_topic = ROS2_PROFILE.topics["feedback_can_fault"]
        await asyncio.to_thread(watcher._ingest, publish(can_topic, '{"state":"failed"}'),
                                 ROS2_PROFILE.topics["robot_status"])
        self.assertEqual("failed", (await snapshot())["status"])

        await asyncio.to_thread(watcher._ingest, publish(can_topic, '{"state":"ok"}'),
                                 ROS2_PROFILE.topics["robot_status"])
        self.assertEqual("ok", (await snapshot())["can_state"])
        watcher._set_connected(False)
        self.assertEqual("ros_disconnected", (await snapshot())["status"])
        watcher._set_connected(True)
        reconnected = await snapshot()
        self.assertFalse(reconnected["confirmed_by_event"])
        self.assertIsNone(reconnected["can_state"])
        watcher._ingest(publish(can_topic, '{"state":"ok"}'), ROS2_PROFILE.topics["robot_status"])
        self.assertTrue((await snapshot())["confirmed_by_event"])

        await incoming.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(socket, 1)


async def socket_cleanup(socket):
    socket.cancel()
    await asyncio.gather(socket, return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
