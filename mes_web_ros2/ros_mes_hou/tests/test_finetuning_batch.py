import asyncio
import json
import tempfile
import threading
import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.device_catalog import sensor_fields
from app.db import models
from app.db.database import Base
from app.ros.finetuning_batch import AxisMotionLimits, BatchManager
from app.ros.normalizer import normalize_feedback_message
from app.ros.profile import ROS1_PROFILE, ROS2_PROFILE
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

    def __init__(self, *, initial=True, complete=False, arrive_offset=0.0, pos_error=0, positions=None):
        self.queue = asyncio.Queue()
        self.sent = []
        self.complete = complete
        self.arrive_offset = arrive_offset
        self.pos_error = pos_error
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
            self.finish(axis, payload["message"]["position"][0], arrive_offset=self.arrive_offset, pos_error=self.pos_error)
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
                # 偏差格式测试在模拟发送时同步生成反馈，不依靠主循环轮询赶在超时前注入。
                client = FakeClient(positions={axis: 9.05}, complete=True, arrive_offset=-0.45, pos_error=45)
                job, task = await self.start(client, key=f"warning_{name}", adjustments=[
                    {"parameter_name": name, "position": 5},
                ])
                await task
                self.assertEqual([axis], [p["message"]["device_id"] for p in client.sent])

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


def vacuum_message(device_id, seg=0):
    return {"header": {"stamp": {"sec": 10, "nanosec": 500}, "frame_id": f"module_{seg}"},
            "module_id": seg, "device_id": device_id, "pressure_raw": -1234, "loss_threshold": 250}


class BatchSafetyTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"ROS_VERSION": "2"}))
        folder = self.enterContext(tempfile.TemporaryDirectory())
        engine = create_engine(f"sqlite:///{folder}/batch.db", connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine)
        with self.sessions() as db:
            db.add(models.User(User_id=1, User_name="test", Password="x", Creator_id=1))
            db.add(models.Type(Type_id=1, Type_name="type", Creator_id=1))
            db.add(models.Module(Module_row_id=100, Module_id=0, Type_id=1, Module_address="17", Creator_id=1))
            db.add(models.Unit(Unit_id=200, Module_id=0, Arm_id=21, Creator_id=1))
            db.commit()
        self.manager = BatchManager(self.sessions, state_timeout=1, motion_timeout=1)

    async def asyncTearDown(self):
        tasks = list(self.manager.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def start(self, client, key="request_001", unit_id=21):
        client.profile = ROS2_PROFILE
        request = FineTuningBatchCreate(request_id=key, module_id=0, unit_id=unit_id, adjustments=[
            {"parameter_name": "rotation", "position": 2}, {"parameter_name": "swing", "position": 1},
        ])
        job = await self.manager.start(request, client, 1)
        return job, self.manager.tasks[job["id"]]

    async def test_ros2_vacuum_from_hardware_blocks_next_axis_for_each_arm(self):
        with self.sessions() as db:
            for unit_id in range(22, 26):
                db.add(models.Unit(Module_id=0, Arm_id=unit_id, Creator_id=1))
            db.commit()
        for arm in range(1, 6):
            with self.subTest(arm=arm):
                sensor = sensor_fields(20 + arm, "压力传感器")["sensor_ID"]
                self.assertEqual(30 + arm, sensor)
                msg = vacuum_message(sensor)
                frame = normalize_feedback_message("/hardware/vacuum_loss", msg)
                first = 3 * arm - 2
                client = FakeClient(positions={axis: 0 for axis in range(first, first + 3)})

                async def publish(action, payload):
                    client.sent.append(payload)
                    client.queue.put_nowait(frame)
                    client.finish(payload["message"]["device_id"], payload["message"]["position"][0])
                    return {"sent": True}

                client.publish = publish
                job, task = await self.start(client, f"vacuum_arm_{arm}", unit_id=20 + arm)
                await asyncio.wait_for(task, 3)
                result = self.manager.get(job["id"])
                self.assertEqual([first], [p["message"]["device_id"] for p in client.sent], frame)
                self.assertEqual("uncertain", result["status"])
                self.assertTrue(result["target_locked"])
                self.assertIn("失压", result["message"])
                self.assertEqual("vacuum_loss_event", frame["data_type"])
                self.assertEqual(f"臂{arm}吸盘失压告警", frame["feedback_type"])
                self.assertEqual(("seg", 0, sensor), (frame["module_id_space"], frame["module_id"], frame["device_id"]))
                self.assertEqual((-1234, 250), (frame["pressure_raw"], frame["loss_threshold"]))
                self.assertCountEqual(["pressure_raw", "loss_threshold"], frame["valid_fields"])
                self.assertFalse(frame["position_valid"])
                self.assertEqual(msg, frame["raw"])

    async def test_ros2_vacuum_before_first_axis_blocks_even_with_preflight_off(self):
        client = FakeClient(complete=True)
        client.finetuning_preflight_enabled = False
        client.queue.put_nowait(normalize_feedback_message("/hardware/vacuum_loss", vacuum_message(31)))
        job, task = await self.start(client)
        await asyncio.wait_for(task, 3)
        self.assertEqual([], client.sent)
        result = self.manager.get(job["id"])
        self.assertEqual("blocked", result["status"])
        self.assertIn("失压", result["message"])

    async def test_ros2_vacuum_bridge_uses_client_profile_and_preserves_zero_values(self):
        topic = "/hardware/vacuum_loss"
        subscriptions = []

        class Socket:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def send(self, value):
                subscriptions.append(json.loads(value)["topic"])

            async def __aiter__(self):
                for device in (21, 31):
                    msg = dict(vacuum_message(device), pressure_raw=0, loss_threshold=0)
                    yield json.dumps({"op": "publish", "topic": topic, "msg": msg})

        with patch.dict("os.environ", {"ROS_VERSION": "1"}), patch(
                "app.ros.rosbridge.websockets.connect", return_value=Socket()):
            bridge = RosbridgeClient(ROS2_PROFILE)
            other, event = [frame async for frame in bridge.stream_feedback(max_reconnects=0)]
        self.assertIn(topic, subscriptions)
        self.assertEqual("unknown", other["data_type"])
        self.assertEqual("vacuum_loss_event", event["data_type"])
        self.assertEqual((0, 0), (event["pressure_raw"], event["loss_threshold"]))

    async def test_ros2_vacuum_rejects_other_targets_and_unrelated_or_invalid_data(self):
        topic = "/hardware/vacuum_loss"
        client = FakeClient(complete=True)
        for msg in (vacuum_message(31, 14), vacuum_message(32)):
            frame = normalize_feedback_message(topic, msg)
            self.assertEqual("vacuum_loss_event", frame["data_type"])
            client.queue.put_nowait(frame)
        for invalid in ({"header": {}}, {"module_id": False}, {"module_id": -1}, {"module_id": 15},
                        {"module_id": None}, {"device_id": 21}, {"device_id": 30}, {"device_id": 36},
                        {"device_id": 31.5}, {"device_id": "31"}, {"device_id": None},
                        {"pressure_raw": True}, {"loss_threshold": 65536}):
            with self.subTest(invalid=invalid):
                frame = normalize_feedback_message(topic, {**vacuum_message(31), **invalid})
                self.assertEqual("unknown", frame["data_type"])
                client.queue.put_nowait(frame)
        for msg in ({}, None, {"device_id": 31}, {"module_id": 0}):
            self.assertEqual("unknown", normalize_feedback_message(topic, msg)["data_type"])
        client.queue.put_nowait(normalize_feedback_message("/hardware/sensor_feedback", vacuum_message(31)))
        client.queue.put_nowait({"module_id_space": "seg", "module_id": 0, "device_id": 21,
                                 "data_type": "vacuum_loss_event"})
        client.queue.put_nowait({**normalize_feedback_message(topic, vacuum_message(31)), "simulated": True})
        job, task = await self.start(client)
        await asyncio.wait_for(task, 3)
        self.assertEqual("completed", self.manager.get(job["id"])["status"])
        self.assertEqual([1, 2], [p["message"]["device_id"] for p in client.sent])

    async def pause_after_record(self, client, number, action, key):
        """只暂停目标轴的记账提交。主循环在恢复执行前已完成停止或删除。"""
        reached, resume = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        inserts = 0

        def before_flush(db, *_):
            if any(isinstance(row, models.FineTuning) for row in db.new):
                db.info["inserted_step"] = True

        def after_commit(db):
            nonlocal inserts
            if db.info.pop("inserted_step", False):
                inserts += 1
                if inserts == number:
                    loop.call_soon_threadsafe(reached.set)
                    if not resume.wait(5):
                        raise TimeoutError("记账测试没有释放")

        event.listen(self.sessions, "before_flush", before_flush)
        event.listen(self.sessions, "after_commit", after_commit)
        try:
            job, task = await self.start(client, key=key)
            try:
                await asyncio.wait_for(reached.wait(), 2)
                await action(job["id"])
            finally:
                resume.set()
            await asyncio.wait_for(task, 2)
            self.assertEqual(list(range(1, number)), [p["message"]["device_id"] for p in client.sent])
            return job["id"]
        finally:
            event.remove(self.sessions, "before_flush", before_flush)
            event.remove(self.sessions, "after_commit", after_commit)

    async def test_stop_or_delete_after_accounting_never_publishes_first_or_later_axis(self):
        for number in (1, 2):
            for operation in ("interrupt", "hold", "emergency", "delete"):
                with self.subTest(axis=number, operation=operation):
                    client = FakeClient(complete=True)
                    client.finetuning_preflight_enabled = operation != "interrupt"

                    async def stop(batch_id):
                        if operation == "interrupt":
                            await asyncio.to_thread(self.manager.interrupt, batch_id)
                        elif operation == "hold":
                            await asyncio.to_thread(self.manager.hold_target, 0, device_id=number)
                        elif operation == "emergency":
                            await asyncio.to_thread(self.manager.set_safety, "stop_requested")
                            await asyncio.to_thread(self.manager.set_safety, "clear")
                        else:
                            with self.sessions() as db:
                                db.delete(db.get(models.FineTuningBatch, batch_id))
                                db.commit()

                    batch_id = await self.pause_after_record(client, number, stop, f"stop_{operation}_{number}")
                    if operation == "delete":
                        with self.assertRaises(HTTPException):
                            self.manager.get(batch_id)
                    else:
                        result = self.manager.get(batch_id)
                        self.assertEqual("uncertain", result["status"])
                        self.assertTrue(result["target_locked"])
                        self.assertEqual("unknown", result["steps"][number - 1]["outcome"])
                        if number == 2:
                            self.assertEqual("moved", result["steps"][0]["outcome"])
                        self.manager.acknowledge(batch_id)

    async def test_final_check_rejects_changed_generation_stale_or_new_busy_feedback(self):
        for reason in ("generation", "stale", "busy", "invalid_position"):
            with self.subTest(reason=reason):
                client = FakeClient(complete=True)
                self.manager.freshness = 3
                delivered = asyncio.Event()
                stream = client.stream_feedback

                async def feedback(*, ready=None):
                    async for frame in stream(ready=ready):
                        yield frame
                        if frame.get("axis_state") == 1 or frame.get("position_valid") is False:
                            delivered.set()

                client.stream_feedback = feedback

                async def change(_):
                    if reason == "generation":
                        self.manager.set_safety("clear")
                    elif reason == "stale":
                        self.manager.freshness = 0
                    else:
                        frame = status(2, 1, 259) if reason == "busy" else dict(position(2), position_valid=False)
                        client.queue.put_nowait(frame)
                        await asyncio.wait_for(delivered.wait(), 1)

                batch_id = await self.pause_after_record(client, 1, change, f"changed_{reason}")
                self.assertEqual("blocked", self.manager.get(batch_id)["status"])

    async def test_stop_committed_between_final_read_and_enqueue_invalidates_read(self):
        loop = asyncio.get_running_loop()
        read, release = asyncio.Event(), threading.Event()
        original = self.manager._check
        client = FakeClient(complete=True)

        def delayed_check(*args):
            original(*args)
            with self.sessions() as db:
                recorded = db.query(models.FineTuning).count()
            if recorded:
                loop.call_soon_threadsafe(read.set)
                if not release.wait(3):
                    raise TimeoutError("读取测试没有释放")

        with patch.object(self.manager, "_check", delayed_check):
            job, task = await self.start(client)
            try:
                await asyncio.wait_for(read.wait(), 2)
                await asyncio.to_thread(self.manager.interrupt, job["id"])
            finally:
                release.set()
            await asyncio.wait_for(task, 2)
        self.assertFalse(client.sent)

    async def test_transport_ready_wait_rechecks_stop_and_network_wait_does_not_block_stop(self):
        # 使用真实的 publish -> to_thread -> send -> _send_and_confirm，
        # 在独立线程上运行发送循环，替换连接管理器和 WebSocket，不联机。
        for stop_before_ready in (True, False):
            with self.subTest(stop_before_ready=stop_before_ready):
                client = RosbridgeClient(ROS2_PROFILE, url="ws://test.invalid")
                client.stream_feedback = FakeClient().stream_feedback
                link = client._adjust_link
                batch_loop = asyncio.get_running_loop()
                waiting, ready, writing, finish, done = (asyncio.Event() for _ in range(5))
                frames = []

                async def wait_ready():
                    batch_loop.call_soon_threadsafe(waiting.set)
                    await ready.wait()

                async def write(raw):
                    frames.append(json.loads(raw))
                    batch_loop.call_soon_threadsafe(writing.set)
                    await finish.wait()
                    link._on_message(json.dumps({"op": "publish", "topic": link._ack_topic,
                                                 "msg": {"request_id": frames[-1]["msg"]["request_id"]}}))

                async def run_link():
                    link._loop = asyncio.get_running_loop()
                    link._ready = SimpleNamespace(wait=wait_ready, is_set=ready.is_set)
                    link._ws = SimpleNamespace(send=write)
                    link._loop_up.set()
                    await done.wait()

                with patch.object(link, "start"):
                    worker = asyncio.create_task(asyncio.to_thread(asyncio.run, run_link()))
                    try:
                        job, task = await self.start(client, key=f"ready_{stop_before_ready}")
                        await asyncio.wait_for(waiting.wait(), 2)
                        if not stop_before_ready:
                            link._loop.call_soon_threadsafe(ready.set)
                            await asyncio.wait_for(writing.wait(), 2)
                        stopped = await asyncio.wait_for(asyncio.to_thread(self.manager.interrupt, job["id"]), 1)
                        self.assertEqual("uncertain", stopped["status"])
                        link._loop.call_soon_threadsafe(ready.set)
                        link._loop.call_soon_threadsafe(finish.set)
                        await asyncio.wait_for(task, 2)
                    finally:
                        link._loop.call_soon_threadsafe(done.set)
                        await asyncio.wait_for(worker, 2)
                self.assertEqual(0 if stop_before_ready else 1, len(frames))
                self.manager.acknowledge(job["id"])

    async def test_terminal_commit_contains_outcome_and_lock_for_completed_and_uncertain(self):
        terminal_writes = []

        def observe(db):
            for row in list(db.dirty):
                if isinstance(row, models.FineTuningBatch) and row.Status in ("completed", "uncertain"):
                    step = json.loads(row.Progress_json)[0]
                    record = db.get(models.FineTuning, step["record_id"])
                    terminal_writes.append((row.Status, row.Target_key is not None, step.get("outcome"), record.Outcome))

        event.listen(self.sessions, "before_commit", observe)
        try:
            for complete in (True, False):
                client = FakeClient(complete=complete)
                if not complete:
                    async def refused(*_):
                        return {"sent": False}
                    client.publish = refused
                job, task = await self.start(client, key=f"terminal_{complete}")
                await asyncio.wait_for(task, 3)
                result = self.manager.get(job["id"])
                self.assertEqual(complete, not result["target_locked"])
        finally:
            event.remove(self.sessions, "before_commit", observe)
        self.assertEqual([("completed", False, "moved", "moved"),
                          ("uncertain", True, "unknown", "unknown")], terminal_writes)

    async def test_manual_no_motion_survives_late_network_completion_and_automatic_write(self):
        entered, resume = asyncio.Event(), asyncio.Event()
        client = FakeClient()

        async def delayed(*_):
            entered.set()
            await resume.wait()
            return {"sent": True}

        client.publish = delayed
        job, task = await self.start(client)
        try:
            await asyncio.wait_for(entered.wait(), 2)
            stopped = await asyncio.to_thread(self.manager.interrupt, job["id"])
            self.assertEqual("unknown", stopped["steps"][0]["outcome"])
            self.assertEqual("uncertain", stopped["steps"][0]["status"])
            self.assertIn("record_id", stopped["steps"][0])
            self.assertEqual("waiting_start", stopped["steps"][0]["phase"])
            marked = self.manager.set_outcome(job["id"], "rotation", True, 1)
            self.assertEqual("no_motion", marked["steps"][0]["outcome"])
        finally:
            resume.set()
        await asyncio.wait_for(task, 2)
        self.assertEqual("no_motion", self.manager.get(job["id"])["steps"][0]["outcome"])
        with self.sessions() as db:
            record = db.query(models.FineTuning).one()
            self.assertEqual(f"batch={job['id']}; mode=real", record.Notes)
            self.assertEqual(("no_motion", 1), (record.Outcome, record.Outcome_by))
            self.assertIsNotNone(record.Outcome_at)

    async def test_terminal_write_failure_rolls_back_unlock_and_reports_locked_target(self):
        attempts = []

        def fail(db):
            for row in list(db.dirty):
                if isinstance(row, models.FineTuningBatch) and row.Status in ("completed", "uncertain"):
                    attempts.append(row.Status)
                    raise RuntimeError("simulated transaction failure")

        event.listen(self.sessions, "before_commit", fail)
        try:
            with self.assertLogs("app.ros.finetuning_batch", "ERROR") as logs:
                job, task = await self.start(FakeClient(complete=True))
                await asyncio.wait_for(task, 3)
        finally:
            event.remove(self.sessions, "before_commit", fail)
        self.assertEqual(["completed", "uncertain"], attempts)
        self.assertTrue(any("保留目标锁" in message for message in logs.output))
        result = self.manager.get(job["id"])
        self.assertEqual("executing", result["status"])
        self.assertTrue(result["target_locked"])
        with self.sessions() as db:
            self.assertTrue(all(record.Outcome == "unknown" for record in db.query(models.FineTuning)))

    async def test_initial_read_failures_are_logged_and_closed_without_sending(self):
        for method in ("get", "safety"):
            with self.subTest(method=method):
                client = FakeClient(complete=True)
                with patch.object(self.manager, method, side_effect=RuntimeError("read failed")), self.assertLogs(
                    "app.ros.finetuning_batch", "ERROR"
                ) as logs:
                    job, task = await self.start(client, key=f"startup_{method}")
                    await task
                result = self.manager.get(job["id"])
                self.assertEqual("blocked", result["status"])
                self.assertFalse(result["target_locked"])
                self.assertEqual(2, len(result["steps"]))
                self.assertFalse(client.sent)
                self.assertTrue(logs.records[0].exc_info)

    async def test_failed_startup_and_failed_recovery_keep_lock_and_log_both(self):
        with patch.object(self.manager, "safety", side_effect=RuntimeError("read failed")), patch.object(
            self.manager, "_save", side_effect=RuntimeError("write failed")
        ), self.assertLogs("app.ros.finetuning_batch", "ERROR") as logs:
            job, task = await self.start(FakeClient())
            await task
        self.assertEqual(2, len(logs.records))
        self.assertIn("保留目标锁", logs.output[-1])
        self.assertTrue(self.manager.get(job["id"])["target_locked"])

    async def test_live_progress_includes_only_current_step_and_logs_phase_changes(self):
        loop = asyncio.get_running_loop()
        waiting, moving = asyncio.Event(), asyncio.Event()
        original = self.manager._save

        def observe(*args, **kwargs):
            original(*args, **kwargs)
            step = args[3][0]
            if step.get("phase") in ("waiting_start", "moving"):
                loop.call_soon_threadsafe((waiting if step["phase"] == "waiting_start" else moving).set)

        client = FakeClient()
        with patch.object(self.manager, "_save", observe), self.assertLogs("app.ros.finetuning_batch", "INFO") as logs:
            job, task = await self.start(client)
            await asyncio.wait_for(waiting.wait(), 2)
            steps = self.manager.get(job["id"])["steps"]
            self.assertEqual("waiting_start", steps[0]["phase"])
            self.assertEqual(0, steps[0]["last_position"])
            self.assertIsNotNone(datetime.fromisoformat(steps[0]["started_at"]).tzinfo)
            self.assertNotIn("phase", steps[1])
            client.queue.put_nowait(position(1, 0.5))
            await asyncio.wait_for(moving.wait(), 2)
            current = self.manager.get(job["id"])["steps"][0]
            self.assertEqual("moving", current["phase"])
            self.assertEqual(0.5, current["last_position"])
            self.assertEqual(steps[0]["started_at"], current["started_at"])
            self.manager.interrupt(job["id"])
            await task
        for message in ("等待运行或位移反馈", "已检测到运动"):
            self.assertTrue(any(message in line for line in logs.output))

    def test_invalid_env_only_resets_bad_values_and_explicit_limits_still_raise(self):
        env = {"ROS_FINETUNING_ROTATION_START_TIMEOUT_S": "bad-input",
               "ROS_FINETUNING_ROTATION_STALL_TIMEOUT_S": "inf",
               "ROS_FINETUNING_ROTATION_MAX_TIMEOUT_S": "0",
               "ROS_FINETUNING_ROTATION_PROGRESS_THRESHOLD": "-1",
               "ROS_FINETUNING_SWING_START_TIMEOUT_S": "3",
               "ROS_FINETUNING_SWING_STALL_TIMEOUT_S": "nan"}
        with patch.dict("os.environ", env), self.assertLogs("app.ros.finetuning_batch", "WARNING") as logs:
            manager = BatchManager(self.sessions)
        self.assertEqual(5, len(logs.records))
        self.assertNotIn("bad-input", str(logs.output))
        self.assertEqual(AxisMotionLimits(6, 8, 30), manager.axis_limits["rotation"])
        self.assertEqual(AxisMotionLimits(3, 8, 30), manager.axis_limits["swing"])
        for value in (0, -1, float("nan"), float("inf"), True, "invalid"):
            with self.assertRaises(ValueError):
                AxisMotionLimits(value, 1, 1)


    async def test_unexpected_publish_exception_logs_stack_without_configuration(self):
        client = FakeClient()
        sensitive = "private-config-marker"

        async def fail(*_):
            raise RuntimeError(sensitive)

        client.publish = fail
        with self.assertLogs("app.ros.finetuning_batch", "ERROR") as logs:
            job, task = await self.start(client)
            await task
        result = self.manager.get(job["id"])
        self.assertTrue(logs.records[0].exc_info)
        self.assertNotIn(sensitive, str(logs.output))
        self.assertNotIn(sensitive, result["message"])
        self.assertEqual("uncertain", result["status"])
        self.assertTrue(result["target_locked"])


if __name__ == '__main__':
    unittest.main()
