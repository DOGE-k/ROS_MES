"""仅在 MES 后端产生明确标记的模拟反馈，绝不连接 rosbridge。"""
from __future__ import annotations

import asyncio
import json
import time
from itertools import cycle
from threading import RLock, Timer

from app.core.config import settings
from app.ros.base import RosbridgeError


class MockRobot:
    def __init__(self):
        self.positions, self.running = {}, set()
        self.stopped = False
        self.generation = 0
        self._lock = RLock()

    def _axis_telemetry(self, seg, axis):
        key = (seg, axis)
        busy = key in self.running
        bits = 257 | (2 if busy else 0) | (128 if self.stopped else 0)
        return (
            {"data_type": "axis_status", "module_id": seg, "device_id": axis,
             "status_bits": bits, "axis_state": 1 if busy else 0, "base_valid": 1},
            {"data_type": ("rotation_axis_encoder", "swing_axis_encoder", "telescope_axis_encoder")[(axis - 1) % 3],
             "module_id": seg, "device_id": axis, "position": self.positions.get(key, 0), "position_valid": True},
        )

    def telemetry(self, segs):
        with self._lock:
            events = []
            for seg in segs:
                for axis in range(1, 16):
                    events.extend(self._axis_telemetry(seg, axis))
                for arm in range(1, 6):
                    events.append({"data_type": "pressure_sensor", "module_id": seg, "device_id": 20 + arm,
                                   "position": 0.5, "position_valid": True})
            return events

    async def move(self, payload, publish_event):
        from app.ros.rosbridge import resolve_module_seg
        msg = payload["message"]
        # 下行消息使用业务模块号；反馈和模拟状态必须使用显式映射的 SEG。
        seg, axis = resolve_module_seg(msg["module_id"]), msg["device_id"]
        key = (seg, axis)
        with self._lock:
            if self.stopped or key in self.running:
                raise RosbridgeError("模拟轴急停或忙，未重复发送")
            self.running.add(key)
            generation = self.generation
        publish_event({"data_type": "axis_status", "module_id": seg, "device_id": axis,
                       "status_bits": 259, "axis_state": 1, "base_valid": 1})
        try:
            await asyncio.sleep(0.25)
            with self._lock:
                if generation != self.generation or self.stopped:
                    return
                value = self.positions.get(key, 0) + msg["position"][0]
                self.positions[key] = value
            publish_event({"data_type": "arrive_notification", "module_id": seg, "device_id": axis,
                           "angle": round(value * 100), "pos_error": 0, "status_bits": 5, "flags": 3})
        finally:
            with self._lock:
                self.running.discard(key)
                status, position = self._axis_telemetry(seg, axis)
            publish_event(position)
            publish_event(status)

    def simulate_drawing_move(self, axes, publish_event, *, duration=0.35):
        """模拟图纸下发后的机械臂定位运动，使前端基准锁定状态机能够观测到真实的运动→静止过程。"""
        if not axes:
            return
        unique_axes = list(dict.fromkeys(axes))
        with self._lock:
            if self.stopped:
                return
            generation = self.generation
            start_events = []
            for key in unique_axes:
                self.running.add(key)
                seg, axis = key
                start_events.append({
                    "data_type": "axis_status", "module_id": seg, "device_id": axis,
                    "status_bits": 259, "axis_state": 1, "base_valid": 1,
                })
        for event in start_events:
            publish_event(event)

        def finish():
            end_events = []
            with self._lock:
                if generation != self.generation or self.stopped:
                    for key in unique_axes:
                        self.running.discard(key)
                    return
                defaults = (12.5, 6.0, 15.0)
                deltas = (2.5, 1.5, 5.0)
                for key in unique_axes:
                    seg, axis = key
                    idx = (axis - 1) % 3
                    cur = float(self.positions.get(key, 0.0))
                    # 首次下发定位到典型姿态，重复下发微幅变动，确保每次都能被识别为新运动。
                    target = defaults[idx] if abs(cur) < 1e-6 else round(cur + (deltas[idx] if cur <= defaults[idx] else -deltas[idx]), 2)
                    self.positions[key] = target
                    self.running.discard(key)
                    status, position = self._axis_telemetry(seg, axis)
                    end_events.append(position)
                    end_events.append(status)
            for event in end_events:
                publish_event(event)

        timer = Timer(duration, finish)
        timer.daemon = True
        timer.start()

    def adjust_position(self, seg, axis, delta):
        """仅用于模拟模式人工标记/撤销未动时，同步修正模拟编码器位置。"""
        key = (int(seg), int(axis))
        with self._lock:
            cur = float(self.positions.get(key, 0.0))
            self.positions[key] = round(cur + float(delta), 4)
            return self.positions[key]

    def stop(self, stopped):
        with self._lock:
            self.stopped = stopped
            self.generation += 1
            self.running.clear()


def _unit_id_to_arm_index(unit_id):
    try:
        value = int(unit_id)
    except (TypeError, ValueError):
        return None
    if 1 <= value <= 5:
        return value
    if value > 0 and value % 32 == 0:
        arm = value // 32
        if 1 <= arm <= 5:
            return arm
    return None


def _extract_drawing_axes(payload):
    if not isinstance(payload, dict):
        return []
    business = payload.get("business")
    if not isinstance(business, dict):
        return []
    from app.ros.rosbridge import resolve_module_seg
    axes = []
    bindings = business.get("bindings")
    entries = bindings if isinstance(bindings, list) and bindings else [business]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        seg = entry.get("seg")
        if seg is None and entry.get("module_id") is not None:
            try:
                seg = resolve_module_seg(int(entry["module_id"]))
            except Exception:
                continue
        if seg is None:
            continue
        try:
            seg_int = int(seg)
        except (TypeError, ValueError):
            continue
        unit_ids = entry.get("unit_ids")
        if not isinstance(unit_ids, list) or not unit_ids:
            unit_ids = [entry.get("unit_id")] if entry.get("unit_id") is not None else []
        for uid in unit_ids:
            arm = _unit_id_to_arm_index(uid)
            if arm is None:
                continue
            base_axis = (arm - 1) * 3 + 1
            for offset in range(3):
                axes.append((seg_int, base_axis + offset))
    return axes


mock_robot = MockRobot()


class MockRosClient:
    execution_mode = "mock"

    def __init__(self, profile, *, robot=mock_robot):
        self.profile, self.robot = profile, robot
        self.url = "mock://mes"
        self.subscribers = set()

    def _emit(self, event):
        for loop, queue in tuple(self.subscribers):
            try:
                loop.call_soon_threadsafe(queue.put_nowait, event)
            except RuntimeError:
                pass

    async def publish(self, action, payload):
        if action == "fine_tuning":
            # 后台任务本身保持运行，批次仍须消费 RUN/到位/空闲，不能直接返回完成。
            task = asyncio.create_task(self.robot.move(payload, self._emit))
            await asyncio.sleep(0)
            if task.done():
                await task
        return self.dispatch(action, payload)

    def dispatch(self, action, payload):
        if action == "drawing_path":
            axes = _extract_drawing_axes(payload)
            if axes:
                self.robot.simulate_drawing_move(axes, self._emit)
        return {"sent": True, "confirmed": True if action == "module_confirm" else None,
                "mode": "mock", "simulated": True, "action": action,
                "message": "后端模拟成功，未连接设备"}

    async def stream_feedback(self, *, ready=None):
        try:
            segs = sorted({int(seg) for seg in json.loads(settings.ROS_MODULE_SEG_MAP).values()})
        except (AttributeError, TypeError, ValueError):
            segs = []
        # 每轮采一个 SEG，映射增加时遥测总量仍稳定；运动状态变化由 move 即时上报。
        segments = cycle(segs)
        queue = asyncio.Queue()
        subscriber = (asyncio.get_running_loop(), queue)
        self.subscribers.add(subscriber)
        if ready is not None:
            ready.set()
        try:
            while True:
                events = []
                while not queue.empty():
                    events.append(queue.get_nowait())
                seg = next(segments, None)
                if seg is not None:
                    events.extend(self.robot.telemetry((seg,)))
                for event in events:
                    yield {**event, "simulated": True, "module_id_space": "seg", "time_id": time.time()}
                await asyncio.sleep(0.05)
        finally:
            self.subscribers.discard(subscriber)

    async def publish_softstop(self):
        self.robot.stop(True)
        return True

    async def publish_stop_release(self):
        self.robot.stop(False)
        return True

    async def publish_local_stop(self, *, scope, module_id, device_id=None):
        """模拟局部停：只返回发送成功，不改变模拟遥测，避免看起来像设备已停。"""
        return True
