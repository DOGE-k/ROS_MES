import asyncio
import json
import os
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import control
from app.db.database import Base
from app.ros import get_ros_dispatcher, reset_ros_dispatcher
from app.ros.profile import ROS1_PROFILE
from app.ros.rosbridge import _RosbridgeStatusWatcher
from app.ros.runtime_settings import RuntimeSettings, SettingsChange


def publish(topic, data):
    return json.dumps({"op": "publish", "topic": topic, "msg": {"data": data}})


def publish_can(watcher, **payload):
    watcher._ingest(publish(ROS1_PROFILE.topics["feedback_can_fault"], json.dumps(payload)),
                    ROS1_PROFILE.topics["robot_status"])


class WatcherCanStatusTest(unittest.IsolatedAsyncioTestCase):
    async def test_device_events_are_independent_of_robot_status(self):
        watcher = _RosbridgeStatusWatcher(ROS1_PROFILE, "ws://test")
        robot_topic = ROS1_PROFILE.topics["robot_status"]
        can_topic = ROS1_PROFILE.topics["feedback_can_fault"]
        subscriptions = []
        frames = iter([
            publish(robot_topic, "测试运行中"),
            publish(can_topic, '{"state":"failed","detail":"USB lost"}'),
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
                    watcher.stop()
                    return ""
                return raw

        with patch("app.ros.rosbridge.websockets.connect", return_value=FakeBridge()):
            await asyncio.wait_for(watcher._main(), 1)
        self.assertEqual([
            {"op": "subscribe", "topic": robot_topic, "type": "std_msgs/String"},
            {"op": "subscribe", "topic": can_topic, "type": "std_msgs/String"},
        ], subscriptions)
        self.assertEqual("测试运行中", watcher.snapshot()["robot_status"])
        self.assertEqual("USB lost", watcher.can_status("real", 1)["detail"])

    async def test_status_priorities_and_event_fields(self):
        watcher = _RosbridgeStatusWatcher(ROS1_PROFILE, "ws://test")
        self.assertEqual("mock", watcher.can_status("mock", 5)["status"])
        self.assertEqual("ros_disconnected", watcher.can_status("real", 5)["status"])
        watcher._set_connected(True)
        state = watcher.can_status("real", 5)
        self.assertEqual("connected", state["status"])
        self.assertFalse(state["confirmed_by_event"])
        self.assertIsNone(state["can_state"])
        self.assertIsNone(state["updated_at"])

        publish_can(watcher, message="CAN 掉线", detail="USB lost", channel=0, timestamp="12:01")
        state = watcher.can_status("real", 5)
        self.assertEqual("failed", state["status"])
        self.assertEqual("failed", state["can_state"])
        self.assertTrue(state["confirmed_by_event"])
        self.assertEqual("CAN 掉线", state["message"])
        self.assertEqual("USB lost", state["detail"])
        self.assertEqual(0, state["channel"])
        self.assertEqual("12:01", state["timestamp"])
        self.assertIsInstance(state["updated_at"], float)
        watcher._set_connected(False)
        self.assertEqual("ros_disconnected", watcher.can_status("real", 5)["status"])
        watcher._set_connected(True)
        self.assertEqual("failed", watcher.can_status("real", 5)["status"])

        publish_can(watcher, state=" OK ", timestamp=10.5)
        recovered = watcher.can_status("real", 5)
        self.assertEqual("connected", recovered["status"])
        self.assertEqual("ok", recovered["can_state"])
        self.assertTrue(recovered["confirmed_by_event"])
        self.assertIsNone(recovered["detail"])
        self.assertEqual(10.5, recovered["timestamp"])
        self.assertEqual(5, recovered["connection_revision"])


class CanStatusRoutesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.settings = RuntimeSettings(sessionmaker(bind=self.engine))
        patches = ExitStack()
        self.addCleanup(patches.close)
        patches.enter_context(patch.dict(os.environ, {"ROS_VERSION": "1"}))
        patches.enter_context(patch("app.ros.runtime_settings.runtime_settings", self.settings))
        self.start_watcher = patches.enter_context(patch.object(_RosbridgeStatusWatcher, "start", autospec=True))
        reset_ros_dispatcher()
        self.addCleanup(reset_ros_dispatcher)
        self.app = FastAPI()
        self.app.include_router(control.router, prefix="/api/control")

    def update_settings(self, **changes):
        revision = self.settings.snapshot()["revision"]
        return self.settings.update(SettingsChange(expected_revision=revision, changes=changes))

    async def get_status(self):
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        await self.app({
            "type": "http", "method": "GET", "path": "/api/control/can_status",
            "query_string": b"", "headers": [],
        }, receive, send)
        return sent[0]["status"], json.loads(sent[-1]["body"])

    async def test_websocket_pushes_first_snapshot_and_relevant_changes(self):
        incoming, outgoing = asyncio.Queue(), asyncio.Queue()
        socket = asyncio.create_task(self.app({
            "type": "websocket", "path": "/api/control/can_status/ws",
            "query_string": b"", "headers": [], "subprotocols": [],
        }, incoming.get, outgoing.put))
        self.addAsyncCleanup(socket_cleanup, socket)
        await incoming.put({"type": "websocket.connect"})
        self.assertEqual("websocket.accept", (await asyncio.wait_for(outgoing.get(), 1))["type"])

        async def snapshot():
            return json.loads((await asyncio.wait_for(outgoing.get(), 1))["text"])

        initial = await snapshot()
        self.assertEqual("ros_disconnected", initial["status"])
        self.assertEqual(401, (await self.get_status())[0])
        self.app.dependency_overrides[control.get_current_user] = lambda: object()
        self.assertEqual((200, {"code": 200, "message": "当前 CAN 连接状态", "data": initial}),
                         await self.get_status())

        dispatcher = get_ros_dispatcher()
        watcher = dispatcher._watcher
        self.start_watcher.assert_called_once_with(watcher)
        await asyncio.to_thread(watcher._set_connected, True)
        self.assertEqual("connected", (await snapshot())["status"])
        await asyncio.to_thread(publish_can, watcher, state="failed", detail="USB lost")
        self.assertEqual("failed", (await snapshot())["status"])
        await asyncio.to_thread(publish_can, watcher, state="failed", detail="still offline")
        self.assertEqual("still offline", (await snapshot())["detail"])
        await asyncio.to_thread(publish_can, watcher, state="ok")
        self.assertEqual("ok", (await snapshot())["can_state"])
        watcher._ingest(publish(ROS1_PROFILE.topics["robot_status"], "测试状态变化"),
                        ROS1_PROFILE.topics["robot_status"])
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(outgoing.get(), 0.05)

        await asyncio.to_thread(self.update_settings, ros_mode="mock")
        self.assertEqual("mock", (await snapshot())["status"])
        self.assertTrue(watcher._stop.is_set())
        self.start_watcher.assert_called_once()
        await asyncio.to_thread(self.update_settings, ros_mode="real", ros_url="ws://bridge1")
        real = await snapshot()
        self.assertEqual("ros_disconnected", real["status"])
        self.assertFalse(real["confirmed_by_event"])
        self.assertEqual(2, real["connection_revision"])
        rebuilt = get_ros_dispatcher()
        self.assertEqual("ws://bridge1", rebuilt._watcher._url)
        self.start_watcher.assert_called_with(rebuilt._watcher)
        await asyncio.to_thread(self.update_settings, ros_url="ws://bridge2")
        self.assertEqual(3, (await snapshot())["connection_revision"])
        self.assertTrue(rebuilt._watcher._stop.is_set())
        self.assertEqual("ws://bridge2", get_ros_dispatcher()._watcher._url)
        self.assertEqual(3, self.start_watcher.call_count)
        await incoming.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(socket, 1)


async def socket_cleanup(socket):
    socket.cancel()
    await asyncio.gather(socket, return_exceptions=True)
