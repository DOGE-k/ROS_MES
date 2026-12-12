import asyncio
import json
import os
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from fastapi import FastAPI

from app.api.endpoints import control
from app.ros import get_ros_dispatcher, reset_ros_dispatcher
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

        watcher._ingest(publish(can_topic, json.dumps({"state": " OK "})),
                        ROS2_PROFILE.topics["robot_status"])
        status = watcher.can_status("real", 6)
        self.assertEqual("connected", status["status"])
        self.assertEqual("ok", status["can_state"])
        self.assertEqual(6, status["connection_revision"])


class CanStatusRoutesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.patches = ExitStack()
        self.addCleanup(self.patches.close)
        self.patches.enter_context(patch.dict(os.environ, {"ROS_VERSION": "2"}))
        self.patches.enter_context(
            patch.object(_RosbridgeStatusWatcher, "start", autospec=True))
        reset_ros_dispatcher()
        self.addCleanup(reset_ros_dispatcher)
        self.app = FastAPI()
        self.app.include_router(control.router, prefix="/api/control")
        self.app.dependency_overrides[control.get_current_user] = lambda: object()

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

    async def test_status_route_and_websocket_push_changes(self):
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

        await incoming.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(socket, 1)


async def socket_cleanup(socket):
    socket.cancel()
    await asyncio.gather(socket, return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
