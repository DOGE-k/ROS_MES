"""压力报文与 WebSocket 转发边界。仅使用内存帧，不连接 ROS 或数据库。"""
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from app.ros.mock_client import MockRobot, MockRosClient
from app.ros.normalizer import normalize_feedback_message
from app.ros.profile import ROS1_PROFILE, ROS2_PROFILE
from app.ros.ros2 import Ros2Dispatcher
from app.ros.runtime_settings import ConnectionSettings, runtime_settings


def sensor(**changes):
    return {
        "header": {"stamp": {"sec": 123, "nanosec": 456}, "frame_id": ""},
        "module_id": 0, "device_id": 31, "id": 0, "position": [0.0], **changes,
    }


def normalize(msg, profile=ROS2_PROFILE):
    return normalize_feedback_message(profile.topics["feedback_sensor"], msg, profile=profile)


class PressureFeedbackTest(unittest.TestCase):
    def test_ros2_preserves_seg_zero_all_arm_addresses_and_signed_values(self):
        for arm, value in enumerate((0, 12.75, -0.125, 1, 2.5), 1):
            with self.subTest(arm=arm):
                msg = sensor(module_id=14 if arm == 5 else 0, device_id=30 + arm,
                             position=[value], id=255 if arm == 5 else 0)
                frame = normalize(msg)
                self.assertEqual(frame["data_type"], "pressure_sensor")
                self.assertEqual(frame["feedback_type"], f"臂{arm}压力传感器")
                self.assertEqual(frame["module_id_space"], "seg")
                for key in ("module_id", "device_id", "id"):
                    self.assertEqual(frame[key], msg[key])
                self.assertTrue(frame["position_valid"])
                self.assertEqual(frame["position"], value)
                self.assertEqual(frame["valid_fields"], ["position"])
                self.assertEqual(frame["raw"], msg)

    def test_ros2_rejects_legacy_addresses_and_invalid_sensor_cmd(self):
        for changes in (
            {"header": {}}, {"module_id": False}, {"module_id": 15}, {"module_id": "0"},
            {"device_id": 21}, {"device_id": 25}, {"device_id": 30}, {"device_id": 36},
            {"device_id": 31.0}, {"device_id": "31"}, {"id": True}, {"id": 256},
            {"position": 0}, {"position": []}, {"position": [1, 2]}, {"position": ["0"]},
            {"position": [True]}, {"position": [float("nan")]},
        ):
            with self.subTest(changes=changes):
                frame = normalize(sensor(**changes))
                self.assertEqual(frame["data_type"], "unknown")
                self.assertIsNone(frame["position"])
                self.assertFalse(frame["position_valid"])
                self.assertEqual(frame["valid_fields"], [])
                json.dumps(frame, allow_nan=False)

    def test_legacy_pressure_and_overridden_ros2_topic_remain_separate(self):
        profile = replace(ROS2_PROFILE, topics={**ROS2_PROFILE.topics, "feedback_sensor": "/pressure"})
        self.assertEqual(normalize(sensor(), profile)["data_type"], "pressure_sensor")
        old_topic_frame = normalize_feedback_message("/hardware/sensor_feedback", sensor(), profile=profile)
        self.assertEqual(old_topic_frame["data_type"], "unknown")
        for device_id in range(21, 26):
            frame = normalize({"module_id": 0, "device_id": device_id, "position": 0}, ROS1_PROFILE)
            self.assertEqual((frame["data_type"], frame["position"]), ("pressure_sensor", 0.0))
        self.assertEqual(normalize(sensor(), ROS1_PROFILE)["data_type"], "unknown")


class PressureStreamTest(unittest.IsolatedAsyncioTestCase):
    async def collect(self, mode, frames, *, source="real", changed=False):
        config = ConnectionSettings(ros_mode=source, pressure_mode=mode, drawing_mode="skip",
                                    emergency_mode=source).model_dump()
        snapshot = {**config, "revision": 7}

        async def stream():
            for frame in frames:
                yield frame

        with patch.object(runtime_settings, "snapshot", return_value=snapshot):
            dispatcher = Ros2Dispatcher()
            dispatcher.client.stream_feedback = stream
            if changed:
                snapshot["revision"] += 1
            return [frame async for frame in dispatcher.stream_feedback()]

    async def test_only_real_pressure_forwards_sensor_topic_from_real_source(self):
        pressure = normalize(sensor())
        invalid = normalize(sensor(device_id=21, position=[91]))
        vacuum = normalize_feedback_message(ROS2_PROFILE.topics["feedback_vacuum_loss"], {
            "header": sensor()["header"], "module_id": 0, "device_id": 31,
            "pressure_raw": -1234, "loss_threshold": 250,
        }, profile=ROS2_PROFILE)
        others = [vacuum, {"data_type": "axis_status"}, {"data_type": "pressure_average"},
                  {"data_type": "imu_pose"}, {"data_type": "can_fault"}]
        self.assertEqual(vacuum["data_type"], "vacuum_loss_event")
        for mode in ("off", "mock", "real"):
            with self.subTest(mode=mode):
                frames = await self.collect(mode, [pressure, invalid, {**pressure, "simulated": True}, *others])
                expected = [pressure, invalid, *others] if mode == "real" else others
                self.assertEqual(frames, [{**f, "simulated": False, "connection_revision": 7} for f in expected])

    async def test_revision_change_is_reported_before_filtering(self):
        frames = await self.collect("off", [normalize(sensor())], changed=True)
        self.assertEqual([f["data_type"] for f in frames], ["config_changed"])

    async def test_mock_pressure_uses_profile_addresses_and_stays_simulated(self):
        with patch("app.ros.mock_client.settings.ROS_MODULE_SEG_MAP", '{"17":0}'):
            for profile, start in ((ROS1_PROFILE, 21), (ROS2_PROFILE, 31)):
                stream = MockRosClient(profile, robot=MockRobot()).stream_feedback()
                try:
                    # 一个模块一轮，每轴状态与位置各一条，每臂压力一条。
                    telemetry = [await anext(stream) for _ in range(15 * 2 + 5)]
                finally:
                    await stream.aclose()
                samples = [f for f in telemetry if f["data_type"] == "pressure_sensor"]
                self.assertEqual([f["device_id"] for f in samples], list(range(start, start + 5)))
                self.assertTrue(all(f["simulated"] and f["position"] == 0.5 for f in samples))
        frames = await self.collect("mock", telemetry, source="mock")
        self.assertTrue(all(f["simulated"] for f in frames))
        self.assertEqual(len(frames), len(telemetry))
        filtered = await self.collect("off", telemetry, source="mock")
        self.assertEqual(len(filtered), len(telemetry) - len(samples))
        self.assertNotIn("pressure_sensor", [f["data_type"] for f in filtered])
