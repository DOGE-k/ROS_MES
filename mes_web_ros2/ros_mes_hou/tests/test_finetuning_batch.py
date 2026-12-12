import asyncio
import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.db import models
from app.db.database import Base
from app.ros.finetuning_batch import AxisMotionLimits, BatchManager
from app.ros.normalizer import normalize_feedback_message
from app.ros.profile import ROS1_PROFILE
from app.ros.rosbridge import RosbridgeClient
from app.schemas.finetuning import FineTuningBatchCreate


def status(axis, state=0, bits=257, seg=0):
    return {"data_type": "axis_status", "module_id_space": "seg", "module_id": seg,
            "device_id": axis, "axis_state": state, "status_bits": bits, "base_valid": 1}


def position(axis, value=0, seg=0):
    return {"data_type": ("rotation_axis_encoder", "swing_axis_encoder", "telescope_axis_encoder")[(axis - 1) % 3],
            "module_id_space": "seg", "module_id": seg, "device_id": axis, "position": value, "position_valid": True}


def arrive(axis, value, seg=0, pos_error=0):
    return {"data_type": "arrive_notification", "module_id_space": "seg", "module_id": seg, "device_id": axis,
            "angle": round(value * 100), "pos_error": pos_error, "status_bits": 5, "flags": 3}


class FakeClient:
    profile = ROS1_PROFILE

    def __init__(self, *, initial=True, complete=False, arrive_offset=0.0, positions=None):
        self.queue = asyncio.Queue()
        self.sent = []
        self.complete = complete
        self.arrive_offset = arrive_offset
        self.positions = {1: 0, 2: 0, 3: 0, **(positions or {})}
        if initial:
            for axis in self.positions:
                self.queue.put_nowait(status(axis))
                self.queue.put_nowait(position(axis, self.positions[axis]))

    async def stream_feedback(self, *, ready=None):
        ready.set()
        while True:
            yield await self.queue.get()

    async def publish(self, action, payload):
        self.sent.append(payload)
        axis = payload["message"]["device_id"]
        if self.complete:
            self.finish(axis, payload["message"]["position"][0], arrive_offset=self.arrive_offset)
        return {"sent": True}

    def finish(self, axis, increment, *, run=True, arrive_offset=0.0, pos_error=0):
        self.positions[axis] += increment
        if run:
            self.queue.put_nowait(status(axis, 1, 259))
        self.queue.put_nowait(arrive(axis, self.positions[axis] + arrive_offset, pos_error=pos_error))
        for did, value in self.positions.items():
            self.queue.put_nowait(position(did, value))
            self.queue.put_nowait(status(did, 2 if did == axis else 0))


class EventOnlyClient(FakeClient):
    """只回传设备事件（到位 + 正常停止），完全不发轴状态帧：模拟固件不周期上报状态的现场。"""

    def __init__(self):
        super().__init__(initial=False)
        self.finetuning_preflight_enabled = False

    async def publish(self, action, payload):
        self.sent.append(payload)
        axis = payload["message"]["device_id"]
        self.positions[axis] += payload["message"]["position"][0]
        self.queue.put_nowait(arrive(axis, self.positions[axis]))
        self.queue.put_nowait({"data_type": "stop_notification", "module_id_space": "seg", "module_id": 0,
                               "device_id": axis, "stop_reason": 1, "output_level": 0})
        return {"sent": True}


class FineTuningBatchTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        with self.sessions() as db:
            db.add(models.User(User_ID=1, Username="test", Password="x", Type_ID=1, Creator_ID=1))
            db.add(models.Type(Type_ID=1, Typename="type", creater_id=1))
            db.add(models.Module(Module_ID=17, Type_ID=1, ModuleAddress="17", creater_id=1))
            db.add(models.Unit(Module_ID=17, Unit_ID=32, creater_id=1))
            db.commit()
        self.mapping = patch.object(settings, "ROS_MODULE_SEG_MAP", '{"17":0}')
        self.mapping.start()
        self.manager = BatchManager(self.sessions, state_timeout=0.08, motion_timeout=0.12)

    async def asyncTearDown(self):
        for task in list(self.manager.tasks.values()):
            task.cancel()
            await task
        self.mapping.stop()
        self.engine.dispose()

    def request(self, key="request_001", adjustments=None):
        return FineTuningBatchCreate(request_id=key, module_id=17, unit_id=32,
            adjustments=adjustments or [{"parameter_name": "rotation", "position": 2}, {"parameter_name": "swing", "position": 1}, {"parameter_name": "telescopic", "position": 0.5}])

    async def start(self, client, **kwargs):
        job = await self.manager.start(self.request(**kwargs), client, 1)
        return job, self.manager.tasks[job["id"]]

    async def wait_sent(self, client, count=1):
        for _ in range(100):
            if len(client.sent) >= count:
                return
            await asyncio.sleep(0.001)
        self.fail("expected command was not sent")

    def test_default_preparation_timeout_and_axis_watchdogs(self):
        manager = BatchManager(self.sessions)
        self.assertEqual(60, manager.state_timeout)
        self.assertIsNone(manager.motion_timeout)
        self.assertEqual(AxisMotionLimits(6, 8, 30), manager.axis_limits["rotation"])
        self.assertEqual(AxisMotionLimits(6, 8, 30), manager.axis_limits["swing"])
        self.assertEqual(AxisMotionLimits(10, 12, 180), manager.axis_limits["telescopic"])
        self.assertEqual(3, manager.freshness)

    def test_axis_watchdog_environment_overrides(self):
        with patch.dict("os.environ", {
            "ROS_FINETUNING_TELESCOPIC_START_TIMEOUT_S": "4.5",
            "ROS_FINETUNING_TELESCOPIC_STALL_TIMEOUT_S": "6",
            "ROS_FINETUNING_TELESCOPIC_MAX_TIMEOUT_S": "80",
            "ROS_FINETUNING_TELESCOPIC_PROGRESS_THRESHOLD": "0.2",
        }):
            manager = BatchManager(self.sessions, axis_limits={"rotation": AxisMotionLimits(1, 2, 3)})
        self.assertEqual(AxisMotionLimits(1, 2, 3), manager.axis_limits["rotation"])
        self.assertEqual(AxisMotionLimits(6, 8, 30), manager.axis_limits["swing"])
        self.assertEqual(AxisMotionLimits(4.5, 6, 80, 0.2), manager.axis_limits["telescopic"])

    async def run_motion_timeline(self, parameter_name, frames):
        self.manager = BatchManager(self.sessions, state_timeout=0.3)
        clock = SimpleNamespace(now=0.0)
        delivered = asyncio.Event()
        client = FakeClient()
        original_stream = client.stream_feedback

        async def timed_feedback(*, ready=None):
            async for frame in original_stream(ready=ready):
                if isinstance(frame, tuple):
                    clock.now, item, last = frame
                    yield item
                    if last:
                        delivered.set()
                else:
                    yield frame

        async def publish(action, payload):
            client.sent.append(payload)
            for index, (at, item) in enumerate(frames):
                client.queue.put_nowait((at, item, index == len(frames) - 1))
            await delivered.wait()
            return {"sent": True}

        client.stream_feedback = timed_feedback
        client.publish = publish
        with patch("app.ros.finetuning_batch.time", SimpleNamespace(monotonic=lambda: clock.now)):
            job, task = await self.start(client, adjustments=[{"parameter_name": parameter_name, "position": 2}])
            await asyncio.wait_for(task, 1)
        self.assertEqual(1, len(client.sent))
        return self.manager.get(job["id"])

    async def test_start_watchdog_uses_six_second_rotation_limit(self):
        result = await self.run_motion_timeline("rotation", [
            (1.0, status(1, 1, 259, seg=1)),
            (3.0, position(1, 0.05)),
            (6.1, position(1, 0.0)),
        ])
        self.assertEqual("uncertain", result["status"])
        self.assertTrue(result["target_locked"])
        self.assertIn("轴 1（旋转）启动超时（6s", result["message"])

    async def test_start_watchdog_uses_ten_second_telescopic_limit(self):
        result = await self.run_motion_timeline("telescopic", [
            (9.9, position(3, 0.0)),
            (10.1, position(3, 0.0)),
        ])
        self.assertEqual("uncertain", result["status"])
        self.assertIn("轴 3（伸缩）启动超时（10s", result["message"])

    async def test_stall_watchdog_uses_eight_second_swing_limit(self):
        result = await self.run_motion_timeline("swing", [
            (1.0, position(2, 0.06)),
            (3.0, status(2, 1, 259)),
            (6.0, position(2, 0.08)),
            (7.0, status(2, 1, 259)),
            (9.1, position(2, 0.50)),
        ])
        self.assertEqual("uncertain", result["status"])
        self.assertIn("轴 2（摆动）运动停滞超时（连续 8s", result["message"])
        self.assertIn("当前实测 0.08°", result["message"])

    async def test_slow_telescopic_progress_renews_stall_deadline_past_sixty_seconds(self):
        frames = [(1.0, status(3, 1, 259))]
        frames += [(float(at), position(3, at / 40)) for at in range(10, 71, 10)]
        frames += [(74.0, position(3, 2)), (75.0, arrive(3, 2)), (75.1, status(3, 2))]
        result = await self.run_motion_timeline("telescopic", frames)
        self.assertEqual("completed", result["status"])
        self.assertEqual("run_arrive_idle", result["steps"][0]["completion_evidence"])

    async def test_maximum_rotation_watchdog_caps_continuing_progress_at_thirty_seconds(self):
        frames = [(1.0, status(1, 1, 259))]
        frames += [(float(at), position(1, at / 20)) for at in (5, 11, 17, 23, 29, 31)]
        result = await self.run_motion_timeline("rotation", frames)
        self.assertEqual("uncertain", result["status"])
        self.assertIn("轴 1（旋转）超过最大运动时限（30s）", result["message"])
        self.assertIn("当前实测 1.45°", result["message"])

    async def test_initial_feedback_after_eleven_seconds_can_still_start_motion(self):
        self.manager.state_timeout = 60
        clock = SimpleNamespace(now=0)
        client = FakeClient(complete=True)
        original_stream = client.stream_feedback

        async def delayed_feedback(*, ready=None):
            clock.now = 11
            async for item in original_stream(ready=ready):
                yield item

        client.stream_feedback = delayed_feedback
        with patch("app.ros.finetuning_batch.time", SimpleNamespace(monotonic=lambda: clock.now)):
            job, task = await self.start(client)
            await asyncio.wait_for(task, 0.5)
        self.assertEqual("completed", self.manager.get(job["id"])["status"])
        self.assertEqual(3, len(client.sent))

    async def test_feedback_readiness_and_initial_state_share_one_minute(self):
        self.manager.state_timeout = 60
        clock = SimpleNamespace(now=0)
        client = FakeClient(initial=False)
        original_stream = client.stream_feedback

        async def delayed_readiness(*, ready=None):
            clock.now = 61
            async for item in original_stream(ready=ready):
                yield item

        client.stream_feedback = delayed_readiness
        with patch("app.ros.finetuning_batch.time", SimpleNamespace(monotonic=lambda: clock.now)):
            job, task = await self.start(client)
            await asyncio.wait_for(task, 0.5)
        result = self.manager.get(job["id"])
        self.assertEqual("blocked", result["status"])
        self.assertIn("超时", result["message"])
        self.assertEqual([], client.sent)
        self.assertFalse(result["target_locked"])

    async def test_feedback_readiness_timeout_has_a_specific_message_and_sends_nothing(self):
        client = FakeClient(initial=False)

        async def unopened_feedback(*, ready=None):
            yield await client.queue.get()

        client.stream_feedback = unopened_feedback
        job, task = await self.start(client)
        await task
        result = self.manager.get(job["id"])
        self.assertEqual("blocked", result["status"])
        self.assertIn("等待反馈通道就绪超时", result["message"])
        self.assertEqual([], client.sent)

    async def test_disabled_preflight_sends_without_readiness_and_keeps_unknown_start_null(self):
        client = FakeClient(initial=False)
        client.finetuning_preflight_enabled = False

        async def unopened_feedback(*, ready=None):
            yield await client.queue.get()

        client.stream_feedback = unopened_feedback
        job, task = await self.start(client)
        client.finetuning_preflight_enabled = True
        await self.wait_sent(client)
        await task

        result = self.manager.get(job["id"])
        self.assertIs(result["finetuning_preflight_enabled"], False)
        self.assertIs(result["connection"]["finetuning_preflight_enabled"], False)
        self.assertEqual("uncertain", result["status"])
        self.assertTrue(result["target_locked"])
        self.assertEqual(1, len(client.sent))
        self.assertEqual([2], client.sent[0]["message"]["position"])
        for key in ("start_position", "expected_position", "observed_delta", "deviation"):
            self.assertIsNone(result["steps"][0][key])
        with self.sessions() as db:
            self.assertIsNone(db.query(models.FineTuning).one().old_value)

    async def test_disabled_preflight_ignores_incomplete_status_and_still_completes_in_order(self):
        client = FakeClient(initial=False, complete=True, positions={1: 50})
        client.finetuning_preflight_enabled = False
        for axis in (1, 2, 3):
            client.queue.put_nowait({"data_type": "axis_status", "module_id_space": "seg",
                                     "module_id": 0, "device_id": axis})
        job, task = await self.start(client)
        await task

        result = self.manager.get(job["id"])
        self.assertEqual("completed", result["status"])
        self.assertEqual([1, 2, 3], [sent["message"]["device_id"] for sent in client.sent])
        self.assertFalse(result["target_locked"])
        first_step = result["steps"][0]
        self.assertEqual(52, first_step["observed_angle"])
        for key in ("start_position", "expected_position", "observed_delta", "deviation"):
            self.assertIsNone(first_step[key])
        self.assertNotIn("warning", first_step)
        self.assertEqual(0, result["steps"][1]["start_position"])

    async def test_disabled_preflight_uses_available_nonzero_start_for_relative_results(self):
        client = FakeClient(complete=True, positions={1: 37.25})
        client.finetuning_preflight_enabled = False
        job, task = await self.start(client, adjustments=[{"parameter_name": "rotation", "position": 10}])
        await task

        step = self.manager.get(job["id"])["steps"][0]
        self.assertEqual("completed", step["status"])
        self.assertEqual(37.25, step["start_position"])
        self.assertEqual(47.25, step["expected_position"])
        self.assertEqual(10, step["observed_delta"])
        self.assertEqual(0, step["deviation"])
        self.assertEqual([10], client.sent[0]["message"]["position"])

    async def test_disabled_preflight_does_not_use_stale_start_positions(self):
        clock = SimpleNamespace(now=0)
        client = FakeClient(initial=False, complete=True, positions={1: 37.25})
        client.finetuning_preflight_enabled = False
        original_stream = client.stream_feedback

        async def stale_feedback(*, ready=None):
            yield position(1, 37.25)
            clock.now = 4
            async for item in original_stream(ready=ready):
                yield item

        client.stream_feedback = stale_feedback
        with patch("app.ros.finetuning_batch.time", SimpleNamespace(monotonic=lambda: clock.now)):
            job, task = await self.start(client, adjustments=[{"parameter_name": "rotation", "position": 10}])
            await asyncio.wait_for(task, 0.5)
        step = self.manager.get(job["id"])["steps"][0]
        self.assertEqual("completed", step["status"])
        self.assertIsNone(step["start_position"])
        self.assertIsNone(step["observed_delta"])
        self.assertEqual(47.25, step["observed_angle"])

    async def test_disabled_preflight_reports_only_firmware_error_when_start_is_unknown(self):
        client = FakeClient(initial=False, positions={1: 50})
        client.finetuning_preflight_enabled = False
        job, task = await self.start(client, adjustments=[{"parameter_name": "rotation", "position": 2}])
        await self.wait_sent(client)
        client.finish(1, 2, pos_error=45)
        await task

        result = self.manager.get(job["id"])
        step = result["steps"][0]
        self.assertEqual("completed", result["status"])
        self.assertEqual(52, step["observed_angle"])
        self.assertIsNone(step["observed_delta"])
        self.assertIsNone(step["deviation"])
        # 缺少起点：初始/应到/偏差显示为 —，只保留固件自报误差
        self.assertIn("初始 —", step["warning"])
        self.assertIn("微调 +2.00°", step["warning"])
        self.assertIn("应到 —", step["warning"])
        self.assertIn("到位实测 52.00°", step["warning"])
        self.assertIn("偏差 —", step["warning"])
        self.assertIn("固件自报误差 +0.45°", step["warning"])
        self.assertNotIn("本次实际转动", step["warning"])
        self.assertNotIn("历史记录", step["warning"])

    async def test_disabled_preflight_still_requires_run_before_arrival_advances_the_batch(self):
        client = FakeClient(initial=False)
        client.finetuning_preflight_enabled = False
        job, task = await self.start(client)
        await self.wait_sent(client)
        client.finish(1, 2, run=False)
        await task
        result = self.manager.get(job["id"])
        self.assertEqual("uncertain", result["status"])
        self.assertTrue(result["target_locked"])
        self.assertEqual(1, len(client.sent))

    async def test_disabled_preflight_preserves_explicit_fault_limit_stop_and_rejection_guards(self):
        events = [
            *[{"data_type": "axis_status", "status_bits": 1 << bit} for bit in (3, 4, 5, 7)],
            {"data_type": "axis_status", "axis_state": 3},
            {"data_type": "axis_fault", "fault_bits": 1},
            {"data_type": "limit_event", "limit_type": 1},
            {"data_type": "stop_notification", "stop_reason": 2},
            {"data_type": "cmd_ack", "result": 1, "ack_msg": 1},
        ]
        for index, event in enumerate(events):
            with self.subTest(event=event):
                client = FakeClient(initial=False)
                client.finetuning_preflight_enabled = False
                client.queue.put_nowait({"module_id_space": "seg", "module_id": 0, "device_id": 1, **event})
                job, task = await self.start(client, key=f"bypass_guard_{index}")
                await task
                self.assertEqual("blocked", self.manager.get(job["id"])["status"])
                self.assertEqual([], client.sent)

    async def test_disabled_preflight_preserves_safety_and_target_locks(self):
        client = FakeClient(initial=False)
        client.finetuning_preflight_enabled = False
        self.manager.set_safety("stop_sent")
        with self.assertRaises(HTTPException):
            await self.start(client)
        self.manager.set_safety("clear")
        job, task = await self.start(client)
        await self.wait_sent(client)
        with self.assertRaises(HTTPException):
            await self.start(client, key="bypass_duplicate")
        await task
        self.assertEqual("uncertain", self.manager.get(job["id"])["status"])
        self.assertEqual(1, len(client.sent))

    def persist_history(self, steps, message, batch_id="legacy_batch"):
        with self.sessions() as db:
            db.add(models.FineTuningBatch(
                id=batch_id, request_id=batch_id, module_id=17, unit_id=32,
                creator_id=1, target_key=None, request_json="{}",
                progress_json=json.dumps(steps, ensure_ascii=False), status="completed", message=message,
            ))
            db.commit()

    def test_legacy_snapshot_derives_relative_results_without_rewriting_persisted_json(self):
        for name, axis, unit in (("rotation", 1, "°"), ("telescopic", 3, "mm")):
            with self.subTest(parameter=name):
                old_warning = "到位角 13.60 与期望 14.05 相差 -0.45（容差 0.2），仅提示，不阻止后续轴"
                legacy_step = {
                    "parameter_name": name, "device_id": axis, "position": 5,
                    "expected_position": 14.05, "observed_angle": 13.6,
                    "position_error": 0.45, "deviation": -0.45,
                    "status": "completed", "warning": old_warning,
                }
                batch_id = f"legacy_{name}"
                old_message = f"轴 {axis} 已观测到运行、目标到位及空闲；{old_warning}"
                self.persist_history([legacy_step], old_message, batch_id)

                result = self.manager.get(batch_id)
                step = result["steps"][0]
                self.assertAlmostEqual(9.05, step["start_position"])
                self.assertAlmostEqual(4.55, step["observed_delta"])
                self.assertEqual(14.05, step["expected_position"])
                self.assertEqual(13.6, step["observed_angle"])
                self.assertIn(f"初始 9.05{unit} → 微调 +5.00{unit} → 应到 14.05{unit} → 到位实测 13.60{unit}", step["warning"])
                self.assertIn(f"偏差 -0.45{unit}", step["warning"])
                self.assertIn(step["warning"], result["message"])
                self.assertNotIn("到位角", result["message"])
                with self.sessions() as db:
                    row = db.get(models.FineTuningBatch, batch_id)
                    self.assertEqual([legacy_step], json.loads(row.progress_json))
                    self.assertEqual(old_message, row.message)

    def test_legacy_snapshot_preserves_existing_relative_fields(self):
        step = {
            "parameter_name": "rotation", "device_id": 1, "position": 5,
            "expected_position": 14.05, "observed_angle": 13.6,
            "start_position": 8.25, "observed_delta": 5.35, "status": "completed",
        }
        self.persist_history([step], "本批次已完成")
        result = self.manager.get("legacy_batch")
        self.assertEqual(step, result["steps"][0])

    def test_legacy_snapshot_without_finite_start_reports_relative_result_unknown(self):
        for index, expected in enumerate((None, float("inf"), True, "14.05")):
            with self.subTest(expected=expected):
                old_warning = "到位角 13.60 与期望 5.00 相差 +8.60（容差 0.2），仅提示，不阻止后续轴"
                step = {
                    "parameter_name": "rotation", "device_id": 1, "position": 5,
                    "expected_position": expected, "observed_angle": 13.6,
                    "status": "completed", "warning": old_warning,
                }
                batch_id = f"legacy_unknown_{index}"
                self.persist_history([step], f"轴 1 已完成；{old_warning}", batch_id)
                result = self.manager.get(batch_id)
                restored = result["steps"][0]
                self.assertNotIn("start_position", restored)
                self.assertNotIn("observed_delta", restored)
                # 起点无效：初始/应到/偏差显示 —，其余值照常给出
                self.assertIn("初始 — → 微调 +5.00° → 应到 — → 到位实测 13.60° → 偏差 —", restored["warning"])
                self.assertNotIn("到位角", result["message"])

    def test_legacy_message_with_identical_axis_warnings_keeps_the_current_axis_units(self):
        old_warning = "到位角 13.60 与期望 14.05 相差 -0.45（容差 0.2），仅提示，不阻止后续轴"
        steps = [{
            "parameter_name": name, "device_id": axis, "position": 5,
            "expected_position": 14.05, "observed_angle": 13.6,
            "position_error": 0.45, "status": "completed", "warning": old_warning,
        } for name, axis in (("rotation", 1), ("telescopic", 3))]
        self.persist_history(steps, f"轴 3 已观测到运行、目标到位及空闲；{old_warning}")
        result = self.manager.get("legacy_batch")
        # 两条轴历史提示文本相同，但各自按自己的单位重新生成
        self.assertIn("初始 9.05mm → 微调 +5.00mm → 应到 14.05mm → 到位实测 13.60mm → 偏差 -0.45mm", result["message"])
        self.assertIn("初始 9.05° → 微调 +5.00° → 应到 14.05° → 到位实测 13.60° → 偏差 -0.45°", result["steps"][0]["warning"])

    async def test_three_axes_complete_in_order_with_real_completion_pattern(self):
        client = FakeClient(complete=True)
        job, task = await self.start(client)
        await task
        result = self.manager.get(job["id"])
        self.assertEqual([1, 2, 3], [x["message"]["device_id"] for x in client.sent])
        self.assertEqual("completed", result["status"])
        self.assertFalse(result["target_locked"])
        with self.sessions() as db:
            self.assertEqual(3, db.query(models.FineTuning).count())

    async def test_nonzero_start_reports_positive_motion_as_relative_increment(self):
        initial_positions = {1: 37.2, 2: 4.05, 3: 7.5}
        client = FakeClient(complete=True, positions=initial_positions)
        job, task = await self.start(client)
        await task

        result = self.manager.get(job["id"])
        self.assertEqual("completed", result["status"])
        for step, sent in zip(result["steps"], client.sent):
            start = initial_positions[step["device_id"]]
            self.assertAlmostEqual(start, step["start_position"])
            self.assertAlmostEqual(start + step["position"], step["expected_position"])
            self.assertAlmostEqual(start + step["position"], step["observed_angle"])
            self.assertAlmostEqual(step["position"], step["observed_delta"])
            self.assertEqual(0, step["deviation"])
            self.assertNotIn("warning", step)
            self.assertEqual([step["position"]], sent["message"]["position"])

    async def test_nonzero_start_reports_negative_motion_as_relative_increment(self):
        initial_positions = {1: -43.5, 2: 9.05, 3: 20.0}
        adjustments = [
            {"parameter_name": "rotation", "position": -10},
            {"parameter_name": "swing", "position": -5},
            {"parameter_name": "telescopic", "position": -2.5},
        ]
        client = FakeClient(complete=True, positions=initial_positions)
        job, task = await self.start(client, adjustments=adjustments)
        await task

        result = self.manager.get(job["id"])
        self.assertEqual("completed", result["status"])
        for step, sent in zip(result["steps"], client.sent):
            self.assertAlmostEqual(initial_positions[step["device_id"]], step["start_position"])
            self.assertAlmostEqual(step["position"], step["observed_delta"])
            self.assertEqual(0, step["deviation"])
            self.assertNotIn("warning", step)
            self.assertEqual([step["position"]], sent["message"]["position"])

    async def test_repeated_increment_starts_from_each_batch_current_position(self):
        client = FakeClient(complete=True, positions={1: 37.25})
        adjustment = [{"parameter_name": "rotation", "position": 10}]
        first_job, first_task = await self.start(client, adjustments=adjustment)
        await first_task
        for axis, value in client.positions.items():
            client.queue.put_nowait(status(axis))
            client.queue.put_nowait(position(axis, value))
        second_job, second_task = await self.start(client, key="request_002", adjustments=adjustment)
        await second_task

        first = self.manager.get(first_job["id"])["steps"][0]
        second = self.manager.get(second_job["id"])["steps"][0]
        self.assertEqual("completed", second["status"])
        self.assertEqual([10, 10], [sent["message"]["position"][0] for sent in client.sent])
        self.assertAlmostEqual(37.25, first["start_position"])
        self.assertAlmostEqual(47.25, second["start_position"])
        self.assertAlmostEqual(10, first["observed_delta"])
        self.assertAlmostEqual(10, second["observed_delta"])
        self.assertAlmostEqual(57.25, second["observed_angle"])

    async def test_relative_motion_warning_reports_degrees_and_millimeters(self):
        for name, axis, unit, motion in (("rotation", 1, "°", "转动"), ("telescopic", 3, "mm", "移动")):
            with self.subTest(parameter=name):
                client = FakeClient(positions={axis: 9.05})
                job, task = await self.start(client, key=f"warning_{name}", adjustments=[
                    {"parameter_name": name, "position": 5},
                ])
                await self.wait_sent(client)
                client.finish(axis, 5, arrive_offset=-0.45, pos_error=45)
                await task

                step = self.manager.get(job["id"])["steps"][0]
                self.assertEqual("completed", step["status"])
                self.assertAlmostEqual(9.05, step["start_position"])
                self.assertAlmostEqual(4.55, step["observed_delta"])
                self.assertAlmostEqual(-0.45, step["deviation"])
                # 五段式：初始 → 微调 → 应到 → 到位实测 → 偏差，每个值只出现一次
                self.assertEqual(
                    f"初始 9.05{unit} → 微调 +5.00{unit} → 应到 14.05{unit} → 到位实测 13.60{unit} → 偏差 -0.45{unit}"
                    f"（仅提示，不阻止后续轴；固件自报误差 +0.45{unit}，容差 ±{0.1 if unit == "mm" else 0.2}{unit}）",
                    step["warning"],
                )
                self.assertNotIn("到位角", step["warning"])
                self.assertNotIn("指令增量", step["warning"])

    async def test_accept_ack_does_not_advance_next_axis(self):
        client = FakeClient()
        job, task = await self.start(client)
        await self.wait_sent(client)
        client.queue.put_nowait({"data_type": "cmd_ack", "device_id": 1, "result": 0, "ack_msg": 1})
        await asyncio.sleep(0.01)
        self.assertEqual(1, len(client.sent))
        client.finish(1, 2)
        await self.wait_sent(client, 2)
        self.manager.interrupt(job["id"])
        await task
        self.assertEqual(2, len(client.sent))

    async def test_operator_stop_reports_operator_stop_not_emergency(self):
        """操作者点「停止后续下发」时不能报成急停/联锁变化，否则会误导现场。"""
        client = FakeClient()
        job, task = await self.start(client)
        await self.wait_sent(client)
        self.manager.interrupt(job["id"])
        await task

        batch = self.manager.get(job["id"])
        self.assertEqual("uncertain", batch["status"])
        self.assertIn("操作者已停止后续下发", batch["message"])
        self.assertNotIn("急停", batch["message"])

    async def test_arrival_without_observed_run_does_not_prove_this_motion(self):
        client = FakeClient()
        job, task = await self.start(client)
        await self.wait_sent(client)
        client.finish(1, 2, run=False)
        await task
        self.assertEqual("uncertain", self.manager.get(job["id"])["status"])
        self.assertEqual(1, len(client.sent))

    async def test_arrival_outside_tolerance_completes_with_warning_instead_of_locking(self):
        client = FakeClient()
        job, task = await self.start(client)
        await self.wait_sent(client)
        # 实际到位比期望多 0.45°，超出 0.2° 容差：只记提示，仍算这一轴完成并继续下一轴
        client.finish(1, 2, arrive_offset=0.45)
        await self.wait_sent(client, 2)
        self.manager.interrupt(job["id"])
        await task

        step = self.manager.get(job["id"])["steps"][0]
        self.assertEqual("completed", step["status"])
        self.assertAlmostEqual(0.45, step["deviation"], places=2)
        self.assertIn("偏差 +0.45°", step["warning"])
        self.assertIn("不阻止", step["warning"])

    async def test_out_of_tolerance_arrival_keeps_dispatch_available(self):
        client = FakeClient(complete=True, arrive_offset=0.45)
        job, task = await self.start(client)
        await task

        result = self.manager.get(job["id"])
        self.assertEqual("completed", result["status"])
        self.assertFalse(result["target_locked"])
        self.assertTrue(all(step.get("warning") for step in result["steps"]))
        # 批次总述只报结论与超差轴数，细节留在各轴提示里
        self.assertIn("本批次各轴已到位；3 个轴偏差超出容差", result["message"])
        self.assertNotIn("未阻止下发", result["message"])
        # 容差不再锁批次：同一机械臂可以立刻开下一批
        await self.manager.start(self.request("request_002"), client, 1)

    async def test_missing_initial_feedback_blocks_without_sending(self):
        client = FakeClient(initial=False)
        job, task = await self.start(client)
        await task
        self.assertEqual([], client.sent)
        self.assertIs(self.manager.get(job["id"])["finetuning_preflight_enabled"], True)
        self.assertEqual("blocked", self.manager.get(job["id"])["status"])
        self.assertFalse(self.manager.get(job["id"])["target_locked"])

    async def test_wrong_segment_or_arm_feedback_cannot_open_preflight(self):
        client = FakeClient(initial=False)
        for axis in (1, 2, 3, 4):
            client.queue.put_nowait(status(axis, seg=7))
            client.queue.put_nowait(position(axis, seg=7))
        job, task = await self.start(client)
        await task
        self.assertEqual([], client.sent)

    async def test_timeout_keeps_target_locked_and_never_retries(self):
        client = FakeClient()
        job, task = await self.start(client)
        await task
        self.assertEqual(1, len(client.sent))
        result = self.manager.get(job["id"])
        self.assertEqual("uncertain", result["status"])
        self.assertTrue(result["target_locked"])
        with self.assertRaises(HTTPException):
            await self.manager.start(self.request("request_002"), client, 1)

    async def test_slow_database_reads_and_writes_leave_event_loop_responsive(self):
        client = FakeClient(initial=False)
        client.finetuning_preflight_enabled = False
        self.manager.motion_timeout = 0.35
        database_operation = threading.Event()
        database_operation_finished = threading.Event()
        event_loop_responded_during_database_call = asyncio.Event()
        original_check = self.manager._check
        original_save = self.manager._save

        def slow_check(*args, **kwargs):
            database_operation.set()
            time.sleep(0.12)
            database_operation_finished.set()
            return original_check(*args, **kwargs)

        def slow_save(*args, **kwargs):
            database_operation.set()
            time.sleep(0.12)
            database_operation_finished.set()
            return original_save(*args, **kwargs)

        self.manager._check = slow_check
        self.manager._save = slow_save

        async def observe_loop():
            while not database_operation_finished.is_set():
                if database_operation.is_set():
                    event_loop_responded_during_database_call.set()
                await asyncio.sleep(0.005)

        observer = asyncio.create_task(observe_loop())
        try:
            job, task = await self.start(client)
            await asyncio.wait_for(event_loop_responded_during_database_call.wait(), 1)
            await task
            self.assertEqual(1, len(client.sent))
            self.assertEqual("uncertain", self.manager.get(job["id"])["status"])
        finally:
            observer.cancel()
            await asyncio.gather(observer, return_exceptions=True)

    async def test_duplicate_request_and_conflicting_payload(self):
        client = FakeClient(complete=True)
        job, task = await self.start(client)
        duplicate = await self.manager.start(self.request(), client, 1)
        self.assertEqual(job["id"], duplicate["id"])
        await task
        await self.manager.start(self.request(), client, 1)
        self.assertEqual(3, len(client.sent))
        with self.assertRaises(HTTPException):
            await self.manager.start(self.request(adjustments=[{"parameter_name": "rotation", "position": 3}]), client, 1)

    async def test_busy_ack_fault_limit_and_abnormal_stop_halt_remaining_axes(self):
        events = [
            {"data_type": "cmd_ack", "device_id": 1, "result": 1, "module_resolution": "resolved", "module_candidates": [17]},
            {"data_type": "axis_fault", "fault_bits": 1},
            {"data_type": "limit_event", "limit_type": 1},
            {"data_type": "stop_notification", "stop_reason": 2},
        ]
        for index, event in enumerate(events):
            client = FakeClient()
            job, task = await self.start(client, key=f"fault_request_{index}")
            await self.wait_sent(client)
            client.queue.put_nowait({"module_id_space": "seg", "module_id": 0, "device_id": 1, **event})
            await task
            self.assertEqual(1, len(client.sent))
            self.assertEqual("uncertain", self.manager.get(job["id"])["status"])
            await asyncio.sleep(0)
            self.manager.acknowledge(job["id"])

    async def test_reject_ack_feedback_uses_chinese_reason_and_limit_messages(self):
        cases = [
            (1, 1, None, "resolved", "旋转轴拒绝执行：轴忙"),
            (2, 2, None, "resolved", "摆动轴拒绝执行：未绑定或基准无效"),
            (1, 3, 1, "resolved", "旋转轴目标超位（超出上限），指令已被拒绝"),
            (3, 3, 2, "ambiguous", "收到可能属于当前臂的回执：伸缩轴目标超位（超出下限）"),
            (2, 3, 7, "resolved", "摆动轴目标超位（参数越界）"),
            (1, 4, None, "resolved", "旋转轴拒绝执行：轴故障"),
            (2, 5, None, "resolved", "摆动轴拒绝执行：急停锁存"),
            (3, 99, None, "resolved", "伸缩轴拒绝执行：未知拒绝原因"),
        ]
        for index, (axis, result, detail, resolution, reason) in enumerate(cases):
            with self.subTest(result=result, detail=detail, resolution=resolution):
                client = FakeClient()
                job, task = await self.start(client, key=f"reject_ack_translation_{index}")
                await self.wait_sent(client)
                client.queue.put_nowait({
                    "data_type": "cmd_ack",
                    "device_id": axis,
                    "result": result,
                    "detail": detail,
                    "module_resolution": resolution,
                    "module_candidates": [17],
                })
                await task

                batch = self.manager.get(job["id"])
                self.assertEqual("uncertain", batch["status"])
                self.assertEqual(1, len(client.sent))
                self.assertIn(reason, batch["message"])
                self.assertIn("停止后续下发", batch["message"])
                raw = f"result={result}" + (f", detail={detail}" if detail is not None else "")
                self.assertIn(f"（{raw}）", batch["message"])
                await asyncio.sleep(0)
                self.manager.acknowledge(job["id"])

    async def test_emergency_stops_remaining_dispatch_and_release_does_not_resume(self):
        client = FakeClient()
        job, task = await self.start(client)
        await self.wait_sent(client)
        self.manager.set_safety("stop_requested")
        await task
        self.manager.set_safety("release_sent")
        self.assertEqual(1, len(client.sent))
        self.assertEqual("uncertain", self.manager.get(job["id"])["status"])

    async def test_restart_preserves_unknown_lock_and_does_not_resume(self):
        client = FakeClient()
        job, task = await self.start(client)
        await self.wait_sent(client)
        task.cancel()
        await task
        with self.sessions() as db:
            row = db.get(models.FineTuningBatch, job["id"])
            row.status = "executing"
            db.commit()
        restarted = BatchManager(self.sessions)
        restarted.recover()
        self.assertEqual("uncertain", restarted.get(job["id"])["status"])
        self.assertTrue(restarted.get(job["id"])["target_locked"])
        self.assertEqual(1, len(client.sent))

    async def test_normalizer_preserves_event_fields_and_never_fabricates_missing_status(self):
        result = normalize_feedback_message('/hardware/arrive_notification', {
            "module_id": 0, "device_id": 3, "angle": 125, "pos_error": 0, "flags": 3, "status_bits": 5,
        })
        self.assertEqual("arrive_notification", result["data_type"])
        self.assertEqual("seg", result["module_id_space"])
        self.assertEqual(125, result["angle"])
        self.assertIsNone(result["position"])
        bad = normalize_feedback_message('/hardware/axis_status', {"module_id": 0, "device_id": 1})
        self.assertIsNone(bad["axis_state"])
        self.assertIsNone(bad["status_bits"])

    async def test_legacy_single_axis_cannot_bypass_target_lock_or_mislabel_an_axis(self):
        from app.api.endpoints.control import send_fine_tuning
        from app.schemas.finetuning import FineTuningCreate
        client = FakeClient(initial=False)
        job, task = await self.start(client)
        with self.sessions() as db:
            for unit_id, axis, expected in ((32, 1, 409), (64, 1, 422), (32, 2, 422)):
                with self.assertRaises(HTTPException) as caught:
                    send_fine_tuning(FineTuningCreate(module_id=17, unit_id=unit_id, device_id=axis, parameter_name='rotation', position=1), db=db, dispatcher=object())
                self.assertEqual(expected, caught.exception.status_code)
            self.assertEqual(0, db.query(models.FineTuning).count())
        await task

    async def test_two_business_modules_cannot_control_the_same_physical_seg_arm(self):
        with self.sessions() as db:
            db.add(models.Module(Module_ID=18, Type_ID=1, ModuleAddress='18', creater_id=1))
            db.add(models.Unit(Module_ID=18, Unit_ID=32, creater_id=1))
            db.commit()
        client = FakeClient(initial=False)
        with patch.object(settings, 'ROS_MODULE_SEG_MAP', '{"17":0,"18":0}'):
            job, task = await self.start(client)
            other = self.request('aliased_request').model_copy(update={'module_id': 18})
            with self.assertRaises(HTTPException) as caught:
                await self.manager.start(other, client, 1)
            self.assertEqual(409, caught.exception.status_code)
            await task
        self.assertEqual([], client.sent)

    async def test_actual_transport_subscribes_new_events_and_signals_readiness(self):
        messages = []
        class Socket:
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def send(self, value): messages.append(json.loads(value))
            def __aiter__(self):
                async def events():
                    yield json.dumps({"op": "publish", "topic": "/hardware/axis_status", "msg": {
                        "module_id": 0, "device_id": 1, "axis_state": 0, "status_bits": 257, "base_valid": 1,
                    }})
                return events()
        ready = asyncio.Event()
        with patch('app.ros.rosbridge.websockets.connect', return_value=Socket()):
            # Socket 只产出一条帧就结束；生产语义是无限重连，这里用 max_reconnects 收敛，
            # 否则同一个已耗尽的 socket 会被反复重连，用例永久挂起。
            data = [item async for item in RosbridgeClient(ROS1_PROFILE).stream_feedback(
                ready=ready, max_reconnects=1)]
        topics = {item['topic'] for item in messages if item['op'] == 'subscribe'}
        self.assertTrue(ready.is_set())
        self.assertTrue({'/hardware/axis_status', '/hardware/arrive_notification', '/hardware/stop_notification', '/hardware/axis_fault', '/hardware/limit_event'} <= topics)
        self.assertEqual('axis_status', data[0]['data_type'])
        self.assertEqual(257, data[0]['status_bits'])

    async def test_preflight_fails_fast_when_firmware_never_sends_axis_status(self):
        # 现场固件可能根本不上报周期轴状态帧：不应等满 state_timeout，而应尽快给出可执行诊断。
        self.manager.state_timeout = 60
        self.manager.status_grace = 0.02
        client = FakeClient(initial=False)

        async def silent_feedback(*, ready=None):
            ready.set()
            yield await client.queue.get()

        client.stream_feedback = silent_feedback
        job, task = await self.start(client)
        await asyncio.wait_for(task, 5)
        result = self.manager.get(job["id"])
        self.assertEqual("blocked", result["status"])
        self.assertIn("未收到任何轴状态帧", result["message"])
        self.assertIn("/hardware/axis_status", result["message"])
        self.assertIn("关闭“发送前检查”", result["message"])
        self.assertEqual([], client.sent)
        self.assertFalse(result["target_locked"])

    async def test_arrive_and_normal_stop_events_complete_without_status_frames(self):
        client = EventOnlyClient()
        job, task = await self.start(client)
        await asyncio.wait_for(task, 2)
        result = self.manager.get(job["id"])
        self.assertEqual("completed", result["status"])
        self.assertEqual([1, 2, 3], [sent["message"]["device_id"] for sent in client.sent])
        first = result["steps"][0]
        self.assertEqual("arrive_stop", first["completion_evidence"])
        self.assertFalse(first["run_observed"])
        self.assertTrue(first["stop_observed"])
        # 批次总述只给结论；完成证据留在各轴 completion_evidence，由前端详情展示
        self.assertEqual("本批次各轴已到位", result["message"])

    async def test_status_frames_keep_the_strict_completion_evidence(self):
        client = FakeClient(complete=True)
        job, task = await self.start(client)
        await asyncio.wait_for(task, 2)
        result = self.manager.get(job["id"])
        self.assertEqual("completed", result["status"])
        self.assertEqual("run_arrive_idle", result["steps"][0]["completion_evidence"])
        self.assertTrue(result["steps"][0]["run_observed"])
        self.assertNotIn("到位+正常停止事件", result["message"])

    def test_missing_batch_check_stops_safely_and_save_skips_write(self):
        from app.ros.finetuning_batch import Halt

        with self.assertRaises(Halt) as error:
            self.manager._check("missing-batch-id", 0)
        self.assertIn("执行批次记录不存在", str(error.exception))
        self.manager._save("missing-batch-id", "blocked", "test", [], unlock=True)


if __name__ == '__main__':
    unittest.main()
