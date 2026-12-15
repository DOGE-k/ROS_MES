import unittest
from unittest.mock import Mock, patch

from app.api.endpoints.module import lock_and_dispatch_module
from app.ros.base import RosbridgeError
from app.ros.profile import ROS1_PROFILE
from app.ros.rosbridge import RosbridgeClient, build_module_confirm_publish_payload


class DummyDispatcher:
    def __init__(self):
        self.calls = []

    def dispatch(self, action, payload):
        self.calls.append((action, payload))
        return {"sent": True, "mode": "test", "action": action, "payload": payload}


class FailingDispatcher(DummyDispatcher):
    def __init__(self, fail_on_call):
        super().__init__()
        self.fail_on_call = fail_on_call

    def dispatch(self, action, payload):
        self.calls.append((action, payload))
        if len(self.calls) == self.fail_on_call:
            raise RosbridgeError("simulated module confirm failure")
        return {"sent": True, "mode": "test", "action": action, "confirmed": True, "payload": payload}


class ModuleConfirmDispatchTest(unittest.TestCase):
    # 模块号 17/18 的旧协议夹具固定 ROS1，避免继承本机 ROS2 配置。
    @patch.dict("os.environ", {"ROS_VERSION": "1"})
    def test_build_module_confirm_payload_matches_topic_contract(self):
        # 新握手契约：position=[100, seg, arm]；module_id 为业务模块号原样回执。
        payload = build_module_confirm_publish_payload(18, seg=3, arm=2)

        self.assertEqual(payload["topic"], "/control/module_cmd")
        self.assertEqual(payload["message_type"], "robot_control_backend/IntCmd")
        self.assertEqual(payload["message"]["module_id"], 18)
        self.assertEqual(payload["message"]["device_id"], 0)
        self.assertEqual(payload["message"]["position"], [100, 3, 2])
        self.assertIn("stamp", payload["message"]["header"])

    def test_build_module_confirm_payload_rejects_invalid_seg_or_arm(self):
        with self.assertRaises(RosbridgeError):
            build_module_confirm_publish_payload(18, seg=15, arm=1)
        with self.assertRaises(RosbridgeError):
            build_module_confirm_publish_payload(18, seg=0, arm=6)

    def test_build_module_confirm_payload_accepts_seg_and_arm_boundaries(self):
        self.assertEqual(
            build_module_confirm_publish_payload(1, seg=0, arm=1)["message"]["position"],
            [100, 0, 1],
        )
        self.assertEqual(
            build_module_confirm_publish_payload(1, seg=14, arm=5)["message"]["position"],
            [100, 14, 5],
        )

    @patch.dict("os.environ", {"ROS_VERSION": "1"})
    def test_lock_module_dispatches_module_confirm_topic_before_returning_success(self):
        dispatcher = DummyDispatcher()

        response = lock_and_dispatch_module(
            {"x": 1, "y": 2, "module_id": 17, "device_id": 3, "position": 0,
             "unit_ids": [32, 64, 96]},
            dispatcher=dispatcher,
        )

        self.assertEqual(response["code"], 200)
        self.assertEqual(response["data"]["module_id"], 17)
        self.assertEqual(response["data"]["unit_ids"], [32, 64, 96])
        self.assertEqual(response["dispatch"]["action"], "module_confirm")
        self.assertEqual(len(dispatcher.calls), 3)
        for index, (action, payload) in enumerate(dispatcher.calls, start=1):
            self.assertEqual(action, "module_confirm")
            self.assertEqual(payload["topic"], "/control/module_cmd")
            self.assertEqual(payload["message_type"], "robot_control_backend/IntCmd")
            self.assertEqual(payload["message"]["module_id"], 17)
            self.assertEqual(payload["message"]["device_id"], 0)
            self.assertEqual(payload["message"]["position"], [100, 0, index])
            self.assertEqual(payload["business"]["x"], 1)
            self.assertEqual(payload["business"]["y"], 2)
            self.assertEqual(payload["business"]["device_id"], 3)
            self.assertEqual(payload["business"]["unit_id"], index * 32)
            self.assertEqual(payload["business"]["arm"], index)
            self.assertEqual(payload["business"]["seg"], 0)

    def test_lock_module_without_unit_ids_is_rejected_with_422(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as ctx:
            lock_and_dispatch_module(
                {"x": 1, "y": 2, "module_id": 17, "device_id": 3, "position": 0},
                dispatcher=DummyDispatcher(),
            )

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertIn("unit_ids", ctx.exception.detail)

    @patch.dict("os.environ", {"ROS_VERSION": "2"})
    def test_lock_module_rejects_out_of_range_coordinates(self):
        from fastapi import HTTPException

        for payload in (
            {"x": -1, "y": 2, "module_id": 3, "unit_ids": [21]},
            {"x": 1, "y": 9, "module_id": 3, "unit_ids": [21]},
        ):
            dispatcher = DummyDispatcher()
            with self.assertRaises(HTTPException) as ctx:
                lock_and_dispatch_module(payload, dispatcher=dispatcher)

            self.assertEqual(ctx.exception.status_code, 422)
            self.assertIn("0~8", ctx.exception.detail)
            self.assertEqual(dispatcher.calls, [])

    @patch.dict("os.environ", {"ROS_VERSION": "2"})
    def test_lock_module_accepts_zero_and_eight_coordinates(self):
        # 0 表示无网格坐标（侧栏/已登记坐标入口），8 是网格上限，都不应被范围校验拦下。
        for x, y in ((0, 0), (8, 8)):
            dispatcher = DummyDispatcher()
            response = lock_and_dispatch_module(
                {"x": x, "y": y, "module_id": 3, "unit_ids": [21]},
                dispatcher=dispatcher,
            )

            self.assertEqual(response["code"], 200)
            self.assertEqual(response["data"]["x"], x)
            self.assertEqual(response["data"]["y"], y)
            self.assertEqual(len(dispatcher.calls), 1)

    @patch.dict("os.environ", {"ROS_VERSION": "1"})
    def test_lock_module_stops_after_first_failed_arm(self):
        from fastapi import HTTPException

        dispatcher = FailingDispatcher(fail_on_call=2)
        with self.assertRaises(HTTPException) as ctx:
            lock_and_dispatch_module(
                {"x": 1, "y": 2, "module_id": 17, "device_id": 3,
                 "unit_ids": [32, 64, 96]},
                dispatcher=dispatcher,
            )

        self.assertEqual(ctx.exception.status_code, 502)
        self.assertEqual(len(dispatcher.calls), 2)
        self.assertEqual(ctx.exception.detail["failed_unit_id"], 64)
        self.assertEqual(ctx.exception.detail["confirmed_unit_ids"], [32])
        self.assertEqual(ctx.exception.detail["pending_unit_ids"], [64, 96])

    @patch.dict("os.environ", {"ROS_VERSION": "1"})
    def test_module_confirm_dispatch_subscribes_success_topic_and_waits_for_matching_ack(self):
        sent_messages = []

        class FakeWebSocket:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def send(self, message):
                sent_messages.append(message)

            async def recv(self):
                return (
                    '{"op":"publish","topic":"/hardware/module_confirm_success",'
                    '"msg":{"module_id":18,"device_id":0,"position":[100]}}'
                )

        dispatcher = RosbridgeClient(
            ROS1_PROFILE, url="ws://test", timeout=0.1, module_confirm_timeout=0.1)
        payload = build_module_confirm_publish_payload(18, seg=3, arm=2)

        with patch("app.ros.rosbridge.websockets") as websockets_mock:
            websockets_mock.connect = Mock(return_value=FakeWebSocket())
            result = dispatcher.dispatch("module_confirm", payload)

        self.assertTrue(result["confirmed"])
        self.assertEqual(result["confirm_topic"], "/hardware/module_confirm_success")
        self.assertIn('"op": "subscribe"', sent_messages[0])
        self.assertIn('/hardware/module_confirm_success', sent_messages[0])
        self.assertIn('"op": "subscribe"', sent_messages[1])
        self.assertIn('/hardware/web_module_cmd', sent_messages[1])
        self.assertIn('"op": "advertise"', sent_messages[2])
        self.assertIn('"op": "publish"', sent_messages[3])

    @patch.dict("os.environ", {"ROS_VERSION": "1"})
    def test_module_confirm_dispatch_subscribes_hardware_web_cmd_and_fails_on_position_one(self):
        sent_messages = []

        class FakeWebSocket:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def send(self, message):
                sent_messages.append(message)

            async def recv(self):
                return (
                    '{"op":"publish","topic":"/hardware/web_module_cmd",'
                    '"msg":{"module_id":18,"device_id":0,"position":[1]}}'
                )

        dispatcher = RosbridgeClient(
            ROS1_PROFILE, url="ws://test", timeout=0.1, module_confirm_timeout=0.1)
        payload = build_module_confirm_publish_payload(18, seg=3, arm=2)

        with patch("app.ros.rosbridge.websockets") as websockets_mock:
            websockets_mock.connect = Mock(return_value=FakeWebSocket())
            with self.assertRaises(RosbridgeError) as exc:
                dispatcher.dispatch("module_confirm", payload)

        self.assertIn("module confirm failed", str(exc.exception))
        self.assertIn('/hardware/module_confirm_success', sent_messages[0])
        self.assertIn('/hardware/web_module_cmd', sent_messages[1])
        self.assertIn('"op": "advertise"', sent_messages[2])
        self.assertIn('"op": "publish"', sent_messages[3])

    def test_ros2_lock_module_deduplicates_arm_aliases_and_persists_canonical_arm_id(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import StaticPool

        from app.db.database import Base

        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        Base.metadata.create_all(bind=engine)
        SessionLocal = sessionmaker(bind=engine)
        dispatcher = DummyDispatcher()
        try:
            with patch.dict("os.environ", {"ROS_VERSION": "2"}), SessionLocal() as db:
                response = lock_and_dispatch_module(
                    {"x": 0, "y": 0, "module_id": 0, "device_id": 10, "unit_ids": [21, 1, 32]},
                    db=db,
                    dispatcher=dispatcher,
                )

            self.assertEqual(response["code"], 200)
            self.assertEqual(len(dispatcher.calls), 1)
            action, payload = dispatcher.calls[0]
            self.assertEqual(action, "module_confirm")
            self.assertEqual(payload["message"]["position"], [100, 0, 1])
            self.assertEqual(payload["business"]["unit_id"], 21)
            self.assertEqual(payload["business"]["arm"], 1)
            self.assertEqual(response["data"]["unit_ids"], [21])
            self.assertEqual(len(response["data"]["confirmations"]), 1)
            self.assertEqual(response["data"]["session"]["bindings"], [{
                "module_id": 0,
                "module_row_id": 10,
                "device_id": 10,
                "x": 0,
                "y": 0,
                "seg": 0,
                "arm_ids": [21],
                "unit_ids": [21],
            }])
        finally:
            engine.dispose()

    def test_ros2_lock_module_canonicalizes_legacy_aliases_across_multiple_arms(self):
        dispatcher = DummyDispatcher()
        with patch.dict("os.environ", {"ROS_VERSION": "2"}):
            response = lock_and_dispatch_module(
                {"x": 0, "y": 3, "module_id": 3, "unit_ids": [1, 32, 64, 22]},
                dispatcher=dispatcher,
            )

        self.assertEqual(response["code"], 200)
        self.assertEqual(len(dispatcher.calls), 2)
        self.assertEqual(response["data"]["unit_ids"], [21, 22])
        self.assertEqual(
            [call[1]["message"]["position"] for call in dispatcher.calls],
            [[100, 3, 1], [100, 3, 2]],
        )

    @patch.dict("os.environ", {"ROS_VERSION": "1"})
    def test_ros1_lock_module_deduplicates_arm_aliases_preserving_ros1_unit_id(self):
        dispatcher = DummyDispatcher()
        response = lock_and_dispatch_module(
            {"x": 1, "y": 2, "module_id": 17, "device_id": 3, "unit_ids": [32, 1, 21]},
            dispatcher=dispatcher,
        )

        self.assertEqual(response["code"], 200)
        self.assertEqual(len(dispatcher.calls), 1)
        self.assertEqual(response["data"]["unit_ids"], [32])
        self.assertEqual(dispatcher.calls[0][1]["message"]["position"], [100, 0, 1])


if __name__ == "__main__":
    unittest.main()
