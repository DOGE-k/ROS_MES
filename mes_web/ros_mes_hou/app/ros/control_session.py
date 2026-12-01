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

logger = logging.getLogger(__name__)

REASON_CLOSED = "closed"
REASON_SUPERSEDED = "superseded"
REASON_CONNECTION_CHANGED = "connection_changed"
REASON_EXPIRED = "expired"
REASON_MISSING = "missing"


def format_bindings(bindings: Iterable[dict]) -> str:
    """把会话绑定清单压成单行日志摘要，例如：模块17(SEG0,unit=[1,2]); 模块18(SEG1,unit=[3])。"""
    parts = []
    for item in bindings or []:
        if not isinstance(item, dict):
            continue
        mod = item.get("module_id")
        seg = item.get("seg")
        units = item.get("unit_ids")
        parts.append(f"模块{mod}(SEG{seg},unit={units})")
    return "; ".join(parts) or "无"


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

    def _primary_binding(self, row: models.ControlSession) -> dict:
        try:
            units = [int(item) for item in json.loads(row.unit_ids_json or "[]")
                     if isinstance(item, (int, str))]
        except (TypeError, ValueError):
            units = []
        return {"module_id": int(row.module_id), "device_id": row.device_id,
                "x": row.x, "y": row.y, "seg": int(row.seg), "unit_ids": units}

    def _bindings(self, row: models.ControlSession) -> list[dict]:
        if row.bindings_json is not None:
            return json.loads(row.bindings_json)
        return [self._primary_binding(row)]

    def snapshot(self, row: models.ControlSession, ttl_seconds: Optional[int] = None) -> Dict[str, Any]:
        expires_at = None
        if row.last_active_at is not None and ttl_seconds:
            expires_at = _iso(row.last_active_at + timedelta(seconds=int(ttl_seconds)))
        return {
            "id": row.id,
            **self._primary_binding(row),
            "bindings": self._bindings(row),
            "connection_revision": row.connection_revision,
            "creator_id": row.creator_id,
            "created_at": _iso(row.created_at),
            "last_active_at": _iso(row.last_active_at),
            "expires_at": expires_at,
            "invalidated_at": _iso(row.invalidated_at),
            "invalid_reason": row.invalid_reason,
        }

    def _active_rows(self, db) -> Iterable[models.ControlSession]:
        return db.query(models.ControlSession).filter(models.ControlSession.invalidated_at.is_(None))

    def _supersede(self, db, *, seg: int, module_id: int, unit_ids: Iterable[int],
                   except_id: Optional[str] = None):
        """组号或同模块的机械臂重叠时，旧会话被新的握手取代。"""
        targets = {int(item) for item in (unit_ids or [])}
        for row in list(self._active_rows(db)):
            if row.id != except_id and any(
                binding["seg"] == seg or (binding["module_id"] == module_id
                                           and targets.intersection(binding["unit_ids"]))
                for binding in self._bindings(row)
            ):
                row.invalidated_at = utcnow_naive()
                row.invalid_reason = REASON_SUPERSEDED
                logger.info("♻️ 旧会话被新握手取代 | session=%s | reason=%s", row.id, REASON_SUPERSEDED)

    def invalidate_all(self, db, reason: str = REASON_CONNECTION_CHANGED) -> int:
        with self._lock:
            rows = self._active_rows(db).all()
            for row in rows:
                row.invalidated_at = utcnow_naive()
                row.invalid_reason = reason
            if rows:
                db.commit()
                logger.info("🧹 批量失效微调会话 | 数量=%s | reason=%s", len(rows), reason)
            return len(rows)

    def create(self, db, *, module_id: int, seg: int, unit_ids: Iterable[int],
               device_id: Optional[int] = None, x: Optional[int] = None, y: Optional[int] = None,
               connection_revision: Optional[int] = None, creator_id: int = 1) -> Dict[str, Any]:
        units = [int(item) for item in unit_ids]
        row = models.ControlSession(
            id=str(uuid.uuid4()),
            module_id=int(module_id),
            device_id=device_id,
            x=x,
            y=y,
            seg=int(seg),
            unit_ids_json=json.dumps(units),
            connection_revision=connection_revision,
            creator_id=creator_id,
            last_active_at=utcnow_naive(),
        )
        with self._lock:
            self._supersede(db, seg=int(seg), module_id=int(module_id), unit_ids=units)
            row.bindings_json = json.dumps([self._primary_binding(row)])
            db.add(row)
            db.commit()
            db.refresh(row)
            record = self.snapshot(row)
            logger.info("📌 会话已创建 | session=%s | 绑定=%s | revision=%s",
                        record["id"], format_bindings(record["bindings"]), connection_revision)
            return record

    def append(self, db, session_id: str, *, module_id: int, seg: int, unit_ids: Iterable[int],
               device_id: Optional[int] = None, x: Optional[int] = None, y: Optional[int] = None,
               current_revision: Optional[int] = None) -> Optional[dict]:
        """合并当前请求已确认的臂，兼容字段指向最近绑定的模块。"""
        with self._lock:
            row = db.get(models.ControlSession, session_id, populate_existing=True)
            if row is None or self._invalid_reason(row, None, current_revision) is not None:
                return None
            bindings = self._bindings(row)
            previous = next((item for item in bindings if item["module_id"] == module_id), None)
            units = list(dict.fromkeys([*(previous["unit_ids"] if previous else []), *unit_ids]))
            self._supersede(db, seg=seg, module_id=module_id, unit_ids=units, except_id=row.id)
            row.module_id, row.seg = module_id, seg
            row.device_id = device_id if device_id is not None else (previous or {}).get("device_id")
            row.x, row.y = x, y
            row.unit_ids_json = json.dumps(units)
            row.last_active_at = utcnow_naive()
            binding = self._primary_binding(row)
            if previous is None:
                bindings.append(binding)
            else:
                bindings[bindings.index(previous)] = binding
            row.bindings_json = json.dumps(bindings)
            db.commit()
            db.refresh(row)
            record = self.snapshot(row)
            logger.info("📌 会话追加绑定 | session=%s | 绑定=%s | revision=%s",
                        record["id"], format_bindings(record["bindings"]), current_revision)
            return record

    def read(self, db, session_id: str, *, current_revision: Optional[int] = None) -> Optional[dict]:
        """读取有效会话供其他操作使用，保持续接有效期。"""
        with self._lock:
            row = db.get(models.ControlSession, session_id, populate_existing=True)
            if row is None or self._invalid_reason(row, None, current_revision) is not None:
                return None
            return self.snapshot(row)

    def _invalid_reason(self, row: models.ControlSession, ttl_seconds: Optional[int],
                        current_revision: Optional[int]) -> Optional[str]:
        if row.invalidated_at is not None:
            return row.invalid_reason or REASON_CLOSED
        if current_revision is not None and row.connection_revision is not None \
                and int(row.connection_revision) != int(current_revision):
            return REASON_CONNECTION_CHANGED
        if ttl_seconds and row.last_active_at is not None:
            if utcnow_naive() > row.last_active_at + timedelta(seconds=int(ttl_seconds)):
                return REASON_EXPIRED
        return None

    def _finalize(self, db, row: models.ControlSession, reason: str) -> None:
        row.invalidated_at = utcnow_naive()
        row.invalid_reason = reason
        db.commit()
        logger.info("🔒 会话已失效 | session=%s | reason=%s | 绑定=%s",
                    row.id, reason, format_bindings(self._bindings(row)))

    def state(self, db, *, ttl_seconds: Optional[int] = None,
              current_revision: Optional[int] = None) -> Dict[str, Any]:
        """最近一条会话的有效性；session 只返回当前可续接的记录。"""
        with self._lock:
            by_activity = models.ControlSession.last_active_at.desc()
            active = self._active_rows(db).order_by(by_activity).first()
            if active is None:
                latest = db.query(models.ControlSession).order_by(by_activity).first()
                reason = latest.invalid_reason if latest is not None else None
                return {"session": None, "latest": self.snapshot(latest) if latest else None,
                        "reason": reason or (REASON_MISSING if latest is None else REASON_CLOSED)}
            reason = self._invalid_reason(active, ttl_seconds, current_revision)
            if reason is not None:
                self._finalize(db, active, reason)
                return {"session": None, "latest": self.snapshot(active, ttl_seconds), "reason": reason}
            snapshot = self.snapshot(active, ttl_seconds)
            return {"session": snapshot, "latest": snapshot, "reason": None}

    def resume(self, db, session_id: str, *, ttl_seconds: Optional[int] = None,
               current_revision: Optional[int] = None) -> Dict[str, Any]:
        """校验并滑动有效期；无效时返回原因，不抛异常（前端据 reason 提示并重新握手）。"""
        with self._lock:
            row = db.get(models.ControlSession, session_id, populate_existing=True)
            if row is None:
                return {"valid": False, "reason": REASON_MISSING, "session": None}
            reason = self._invalid_reason(row, ttl_seconds, current_revision)
            if reason is not None:
                if row.invalidated_at is None:
                    self._finalize(db, row, reason)
                return {"valid": False, "reason": reason, "session": None}
            row.last_active_at = utcnow_naive()
            db.commit()
            db.refresh(row)
            return {"valid": True, "reason": None, "session": self.snapshot(row, ttl_seconds)}

    def close(self, db, session_id: str, reason: str = REASON_CLOSED):
        with self._lock:
            row = db.get(models.ControlSession, session_id, populate_existing=True)
            if row is None:
                return None
            if row.invalidated_at is None:
                self._finalize(db, row, reason)
            return self.snapshot(row)


session_manager = ControlSessionManager()
