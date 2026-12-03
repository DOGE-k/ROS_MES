import asyncio
import unittest
from collections import Counter
from contextlib import aclosing
from unittest.mock import patch

from app.core.config import settings
from app.ros.mock_client import MockRobot, MockRosClient
from app.ros.profile import ROS1_PROFILE


class MockClientTelemetryTest(unittest.IsolatedAsyncioTestCase):
    async def test_mapped_segments_share_the_telemetry_rate(self):
        client = MockRosClient(ROS1_PROFILE, robot=MockRobot())
        with patch.object(settings, "ROS_MODULE_SEG_MAP", '{"17":0,"18":1,"33":8}'):
            async with aclosing(client.stream_feedback()) as stream:
                # 每轮一个组，三轮后所有已配置组都带完整状态和位置。
                frames_per_segment = 15 * 2 + 5
                for expected_seg in (0, 1, 8, 0):
                    frames = [await anext(stream) for _ in range(frames_per_segment)]
                    self.assertEqual({expected_seg}, {frame["module_id"] for frame in frames})
                    self.assertEqual(15, Counter(frame["data_type"] for frame in frames)["axis_status"])

    async def test_drawing_path_dispatch_simulates_motion_and_settles_target_pose(self):
        robot = MockRobot()
        client = MockRosClient(ROS1_PROFILE, robot=robot)
        emitted = []
        client._emit = emitted.append
        result = client.dispatch("drawing_path", {
            "drawing_source": "builtin_mock",
            "business": {
                "bindings": [{"module_id": 17, "seg": 0, "unit_ids": [1, 4]}],
            },
        })
        self.assertTrue(result["simulated"])
        # 立即发出运行态，便于前端基准状态机捕获运动开始
        running_axes = {e["device_id"] for e in emitted if e["data_type"] == "axis_status" and e["axis_state"] == 1}
        self.assertEqual(running_axes, {1, 2, 3, 10, 11, 12})
        await asyncio.sleep(0.5)
        self.assertEqual(robot.running, set())
        self.assertEqual(robot.positions[(0, 1)], 12.5)
        self.assertEqual(robot.positions[(0, 2)], 6.0)
        self.assertEqual(robot.positions[(0, 3)], 15.0)
        self.assertEqual(robot.positions[(0, 10)], 12.5)
