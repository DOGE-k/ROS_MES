"""微调会话记录：把一次成功的模块握手登记为可续接会话。

边界说明（不要扩大解释）：
- 本表只记录 MES 侧的会话事实：业务模块号、ROS 组号、已确认机械臂、连接版本。
- 登记不代表设备侧仍保持绑定；ROS 的会话表在 module_confirme_node 内存中，节点重启或
  机械臂断电即失效，本侧无法查询，只能按记录续接，UI 必须标注未经设备复核。
- 续接只读本表并滑动有效期，不发送模块确认，也不自动重发任何运动指令。
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any, Dict, Iterable, Optional

from app.db import models
from app.ros.base import RosbridgeError
from app.ros.rosbridge import resolve_module_seg

logger = logging.getLogger(__name__)

REASON_CLOSED = "closed"
REASON_SUPERSEDED = "superseded"
REASON_CONNECTION_CHANGED = "connection_changed"
REASON_EXPIRED = "expired"
REASON_MISSING = "missing"
REASON_CORRUPTED = "corrupted_bindings"


class SessionBindingsCorruptedError(ValueError):
    """会话 Bindings_json 非空但损坏、为空或条目结构非法。"""


def _parse_strict_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SessionBindingsCorruptedError(f"会话绑定字段 {field_name} 必须是整数")
    return int(value)


def _parse_optional_int(value: Any, field_name: str) -> Optional[int]:
    if value is None:
        return None
    return _parse_strict_int(value, field_name)


def _parse_int_list(value: Any, field_name: str) -> list[int]:
    if not isinstance(value, list) or not value:
        raise SessionBindingsCorruptedError(f"会话绑定字段 {field_name} 必须是非空整数列表")
    return [_parse_strict_int(item, field_name) for item in value]


def utcnow_naive() -> datetime:
    """统一时间基准：SQLite 的 CURRENT_TIMESTAMP 为 UTC 且无时区，这里保持同口径。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(value: Optional[datetime]) -> Optional[str]:
    if not value:
        return None
    # 库里存的是无时区 UTC，补 Z 以免前端按本地时间解析导致有效期偏差。
    return value.isoformat() + ("Z" if value.tzinfo is None else "")


class ControlSessionManager:
    """会话记录的读写与失效判定；有效期由前端偏好按请求传入，不落库。"""

    def __init__(self):
        self._lock = Lock()

    @staticmethod
    def _format_binding(
        *,
        module_id: int,
        module_row_id: Optional[int],
        x: Optional[int],
        y: Optional[int],
        arm_ids: list[int],
        seg: Optional[int] = None,
    ) -> Dict[str, Any]:
        module_id = int(module_id)
        arms = [int(item) for item in arm_ids]
        resolved_seg = int(seg) if seg is not None else resolve_module_seg(module_id)
        return {
            "module_id": module_id,
            "module_row_id": module_row_id,
            "device_id": module_row_id,
            "x": x,
            "y": y,
            "seg": resolved_seg,
            "arm_ids": arms,
            "unit_ids": list(arms),
        }

    @staticmethod
    def _primary_arm_ids(row: models.ControlSession) -> list[int]:
        try:
            raw_arms = json.loads(row.Arm_ids_json or "[]")
            if not isinstance(raw_arms, list):
                return []
            return [
                int(item) for item in raw_arms
                if (isinstance(item, int) and not isinstance(item, bool)) or isinstance(item, str)
            ]
        except (TypeError, ValueError):
            return []

    def _primary_binding(self, row: models.ControlSession) -> Dict[str, Any]:
        return self._format_binding(
            module_id=int(row.Module_id),
            module_row_id=row.Module_row_id,
            x=row.X,
            y=row.Y,
            arm_ids=self._primary_arm_ids(row),
        )

    def _parse_bindings(self, row: models.ControlSession) -> list[Dict[str, Any]]:
        if row.Bindings_json is None:
            return [self._primary_binding(row)]

        try:
            raw_bindings = json.loads(row.Bindings_json)
        except (TypeError, ValueError) as exc:
            raise SessionBindingsCorruptedError("会话 Bindings_json 不是合法 JSON") from exc

        if not isinstance(raw_bindings, list) or not raw_bindings:
            raise SessionBindingsCorruptedError("会话 Bindings_json 必须是非空列表")

        normalized: list[Dict[str, Any]] = []
        for item in raw_bindings:
            if not isinstance(item, dict):
                raise SessionBindingsCorruptedError("会话绑定条目必须是 JSON 对象")

            if "module_id" not in item:
                raise SessionBindingsCorruptedError("会话绑定条目缺少 module_id")
            module_id = _parse_strict_int(item["module_id"], "module_id")

            has_arm_ids = "arm_ids" in item
            has_unit_ids = "unit_ids" in item
            if has_arm_ids:
                arm_ids = _parse_int_list(item["arm_ids"], "arm_ids")
                if has_unit_ids:
                    unit_ids = _parse_int_list(item["unit_ids"], "unit_ids")
                    if unit_ids != arm_ids:
                        raise SessionBindingsCorruptedError("会话绑定中的 arm_ids 与 unit_ids 不一致")
            elif has_unit_ids:
                arm_ids = _parse_int_list(item["unit_ids"], "unit_ids")
            else:
                raise SessionBindingsCorruptedError("会话绑定条目缺少 arm_ids")

            has_row_id = "module_row_id" in item
            has_device_id = "device_id" in item
            if has_row_id:
                module_row_id = _parse_optional_int(item["module_row_id"], "module_row_id")
                if has_device_id:
                    device_id = _parse_optional_int(item["device_id"], "device_id")
                    if device_id != module_row_id:
                        raise SessionBindingsCorruptedError("会话绑定中的 module_row_id 与 device_id 不一致")
            elif has_device_id:
                module_row_id = _parse_optional_int(item["device_id"], "device_id")
            else:
                module_row_id = None

            x = _parse_optional_int(item.get("x"), "x")
            y = _parse_optional_int(item.get("y"), "y")

            try:
                resolved_seg = resolve_module_seg(module_id)
            except RosbridgeError as exc:
                raise SessionBindingsCorruptedError(f"会话绑定 module_id={module_id} 无法解析 SEG") from exc

            if "seg" in item and item["seg"] is not None:
                raw_seg = _parse_strict_int(item["seg"], "seg")
                if raw_seg != resolved_seg:
                    raise SessionBindingsCorruptedError("会话绑定中的 seg 与 module_id 不一致")

            normalized.append(
                self._format_binding(
                    module_id=module_id,
                    module_row_id=module_row_id,
                    x=x,
                    y=y,
                    arm_ids=arm_ids,
                    seg=resolved_seg,
                )
            )
        return normalized

    def _bindings(self, row: models.ControlSession) -> list[Dict[str, Any]]:
        return self._parse_bindings(row)

    def _bindings_for_conflict_check(self, row: models.ControlSession) -> list[Dict[str, Any]]:
        try:
            return self._parse_bindings(row)
        except (SessionBindingsCorruptedError, RosbridgeError):
            return [{
                "module_id": int(row.Module_id),
                "arm_ids": self._primary_arm_ids(row),
            }]

    @staticmethod
    def _binding_seg(binding: Dict[str, Any]) -> Optional[int]:
        try:
            return resolve_module_seg(binding["module_id"])
        except (KeyError, TypeError, ValueError, RosbridgeError):
            return None

    def snapshot(self, row: models.ControlSession, ttl_seconds: Optional[int] = None) -> Dict[str, Any]:
        expires_at = None
        if row.Last_active_time is not None and ttl_seconds:
            expires_at = _iso(row.Last_active_time + timedelta(seconds=int(ttl_seconds)))
        primary = self._primary_binding(row)
        try:
            bindings = self._parse_bindings(row)
        except SessionBindingsCorruptedError:
            bindings = []
        return {
            "id": row.Session_id,
            "module_id": primary["module_id"],
            "device_id": primary["device_id"],
            "x": primary["x"],
            "y": primary["y"],
            "unit_ids": list(primary["unit_ids"]),
            "seg": primary["seg"],
            "bindings": bindings,
            "connection_revision": row.Connection_revision,
            "creator_id": row.Creator_id,
            "created_at": _iso(row.Create_time),
            "last_active_at": _iso(row.Last_active_time),
            "expires_at": expires_at,
            "invalidated_at": _iso(row.Invalidated_time),
            "invalid_reason": row.Invalid_reason,
        }

    def _active_rows(self, db) -> Iterable[models.ControlSession]:
        return db.query(models.ControlSession).filter(models.ControlSession.Invalidated_time.is_(None))

    def invalidate(self, db, *, seg: Optional[int] = None, unit_ids: Optional[Iterable[int]] = None,
                   reason: str = REASON_SUPERSEDED) -> int:
        with self._lock:
            count = self._mark_conflicts(db, seg=seg, unit_ids=unit_ids, reason=reason)
            if count:
                db.commit()
                logger.info("会话失效 count=%s reason=%r", count, reason)
            return count

    def _mark_conflicts(self, db, *, seg: Optional[int], unit_ids: Optional[Iterable[int]] = None,
                        reason: str = REASON_SUPERSEDED, except_id: Optional[str] = None) -> int:
        """按 SEG 检查会话中的全部绑定。不同模块可重复使用同一 Arm_id。

        - 指定 seg 时，仅按同 SEG 作用域判定冲突（不同模块复用相同 Arm_id 互不误作废）；
        - 仅当调用方显式传 seg=None（如 invalidate(db, seg=None, unit_ids=...)）时，
          才按全局 arm_ids 交集匹配。
        """
        targets = {int(item) for item in (unit_ids or [])}
        target_seg = int(seg) if seg is not None else None
        count = 0
        for row in self._active_rows(db):
            if row.Session_id == except_id:
                continue
            bindings = self._bindings_for_conflict_check(row)
            if target_seg is not None:
                matched = any(
                    self._binding_seg(binding) == target_seg
                    for binding in bindings
                )
            else:
                matched = bool(targets) and any(
                    bool(targets.intersection(binding["arm_ids"]))
                    for binding in bindings
                )
            if matched:
                row.Invalidated_time = utcnow_naive()
                row.Invalid_reason = reason
                count += 1
        return count

    def invalidate_all(self, db, reason: str = REASON_CONNECTION_CHANGED) -> int:
        with self._lock:
            rows = self._active_rows(db).all()
            for row in rows:
                row.Invalidated_time = utcnow_naive()
                row.Invalid_reason = reason
            if rows:
                db.commit()
                logger.info("批量失效会话 count=%s reason=%r", len(rows), reason)
            return len(rows)

    def create(self, db, *, module_id: int, seg: int, unit_ids: Iterable[int],
               device_id: Optional[int] = None, x: Optional[int] = None, y: Optional[int] = None,
               connection_revision: Optional[int] = None, creator_id: int = 1) -> Dict[str, Any]:
        units = [int(item) for item in unit_ids]
        module_id, seg = int(module_id), int(seg)
        if resolve_module_seg(module_id) != seg:
            raise ValueError("会话模块号与 SEG 不一致")
        with self._lock:
            module = db.query(models.Module).filter_by(Module_id=module_id).first()
            replaced = self._mark_conflicts(db, seg=seg, unit_ids=units)
            row = models.ControlSession(
                Session_id=str(uuid.uuid4()),
                Module_id=module_id,
                Module_row_id=module.Module_row_id if module is not None else (int(device_id) if device_id is not None else None),
                X=x,
                Y=y,
                Arm_ids_json=json.dumps(units),
                Connection_revision=connection_revision,
                Creator_id=creator_id,
                Last_active_time=utcnow_naive(),
            )
            row.Bindings_json = json.dumps([self._primary_binding(row)])
            db.add(row)
            db.commit()
            db.refresh(row)
            logger.info("会话已创建 session=%.8s module=%s seg=%s arms=%s revision=%s superseded=%s",
                        row.Session_id, module_id, seg, units, connection_revision, replaced)
            return self.snapshot(row)

    def append(self, db, session_id: str, *, module_id: int, seg: int,
               unit_ids: Iterable[int], device_id: Optional[int] = None,
               x: Optional[int] = None, y: Optional[int] = None,
               current_revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """把新确认的机械臂并入指定会话，支持同模块逐台追加。"""
        units = [int(item) for item in unit_ids]
        module_id, seg = int(module_id), int(seg)
        if resolve_module_seg(module_id) != seg:
            raise ValueError("会话模块号与 SEG 不一致")

        with self._lock:
            row = db.get(models.ControlSession, session_id, populate_existing=True)
            if row is None or self._invalid_reason(row, None, current_revision) is not None:
                return None

            module = db.query(models.Module).filter_by(Module_id=module_id).first()
            bindings = self._parse_bindings(row)
            bindings_by_module = {item["module_id"]: item for item in bindings}
            previous = bindings_by_module.get(module_id, {})
            merged_arms = list(dict.fromkeys([*previous.get("arm_ids", []), *units]))
            replaced = self._mark_conflicts(db, seg=seg, unit_ids=units, except_id=session_id)

            row.Module_id = module_id
            row.Module_row_id = (
                module.Module_row_id
                if module is not None
                else (int(device_id) if device_id is not None else previous.get("module_row_id"))
            )
            row.X = x
            row.Y = y
            row.Arm_ids_json = json.dumps(merged_arms)
            bindings_by_module[module_id] = self._primary_binding(row)
            row.Bindings_json = json.dumps(list(bindings_by_module.values()))
            row.Last_active_time = utcnow_naive()
            db.commit()
            db.refresh(row)
            logger.info("会话追加绑定 session=%.8s module=%s seg=%s arms=%s revision=%s superseded=%s",
                        row.Session_id, module_id, seg, merged_arms, current_revision, replaced)
            return self.snapshot(row)

    def read(self, db, session_id: str, *, current_revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """供模块握手前检查会话，保持原有有效期；非空 Bindings_json 损坏时显式抛出异常。"""
        with self._lock:
            row = db.get(models.ControlSession, session_id, populate_existing=True)
            if row is None or self._invalid_reason(row, None, current_revision) is not None:
                return None
            self._parse_bindings(row)
            return self.snapshot(row)

    def _invalid_reason(self, row: models.ControlSession, ttl_seconds: Optional[int],
                        current_revision: Optional[int]) -> Optional[str]:
        if row.Invalidated_time is not None:
            return row.Invalid_reason or REASON_CLOSED
        if current_revision is not None and row.Connection_revision is not None \
                and int(row.Connection_revision) != int(current_revision):
            return REASON_CONNECTION_CHANGED
        if ttl_seconds and row.Last_active_time is not None:
            if utcnow_naive() > row.Last_active_time + timedelta(seconds=int(ttl_seconds)):
                return REASON_EXPIRED
        return None

    def _finalize(self, db, row: models.ControlSession, reason: str) -> None:
        row.Invalidated_time = utcnow_naive()
        row.Invalid_reason = reason
        short_id = row.Session_id[:8]
        db.commit()
        logger.info("会话已失效 session=%s reason=%r", short_id, reason)

    def state(self, db, *, ttl_seconds: Optional[int] = None,
              current_revision: Optional[int] = None) -> Dict[str, Any]:
        """最近一条会话的有效性；session 只返回当前可续接的记录。"""
        order_by_activity = models.ControlSession.Last_active_time.desc()
        latest = (db.query(models.ControlSession)
                  .order_by(order_by_activity).first())
        active = (self._active_rows(db)
                  .order_by(order_by_activity).first())
        if active is None:
            reason = latest.Invalid_reason if latest is not None else None
            return {"session": None, "latest": self.snapshot(latest) if latest else None,
                    "reason": reason or (REASON_MISSING if latest is None else REASON_CLOSED)}
        reason = self._invalid_reason(active, ttl_seconds, current_revision)
        if reason is not None:
            self._finalize(db, active, reason)
            return {"session": None, "latest": self.snapshot(active, ttl_seconds), "reason": reason}
        try:
            self._parse_bindings(active)
        except SessionBindingsCorruptedError:
            return {"session": None, "latest": self.snapshot(active, ttl_seconds), "reason": REASON_CORRUPTED}
        return {"session": self.snapshot(active, ttl_seconds),
                "latest": self.snapshot(active, ttl_seconds), "reason": None}

    def resume(self, db, session_id: str, *, ttl_seconds: Optional[int] = None,
               current_revision: Optional[int] = None) -> Dict[str, Any]:
        """校验并滑动有效期；无效时返回原因，不抛异常（前端据 reason 提示并重新握手）。"""
        row = db.get(models.ControlSession, session_id)
        if row is None:
            return {"valid": False, "reason": REASON_MISSING, "session": None}
        reason = self._invalid_reason(row, ttl_seconds, current_revision)
        if reason is not None:
            if row.Invalidated_time is None:
                self._finalize(db, row, reason)
            return {"valid": False, "reason": reason, "session": None}
        try:
            self._parse_bindings(row)
        except SessionBindingsCorruptedError:
            return {"valid": False, "reason": REASON_CORRUPTED, "session": None}
        row.Last_active_time = utcnow_naive()
        db.commit()
        db.refresh(row)
        return {"valid": True, "reason": None, "session": self.snapshot(row, ttl_seconds)}

    def close(self, db, session_id: str, reason: str = REASON_CLOSED):
        row = db.get(models.ControlSession, session_id)
        if row is None:
            return None
        if row.Invalidated_time is None:
            self._finalize(db, row, reason)
        return self.snapshot(row)


session_manager = ControlSessionManager()
