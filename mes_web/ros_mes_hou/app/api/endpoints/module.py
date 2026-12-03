# app/api/endpoints/module.py

import json
import logging
import time
from contextlib import nullcontext
from threading import Lock

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.logging_setup import current_operator_name
from app.db import models
from app.db.database import get_db
from app.ros import get_ros_dispatcher
from app.ros.base import RosbridgeError
from app.ros.control_session import session_manager
from app.ros.rosbridge import (
    build_module_confirm_publish_payload,
    resolve_arm_from_unit_id,
    resolve_module_seg,
)

router = APIRouter()
logger = logging.getLogger(__name__)
_handshake_lock = Lock()


def first_not_none(*values):
    for value in values:
        if value is not None:
            return value
    return None


@router.get("/seg_map")
def get_seg_map(current_user: models.User = Depends(get_current_user)):
    try:
        configured = json.loads(settings.ROS_MODULE_SEG_MAP or "{}")
        if not isinstance(configured, dict):
            raise ValueError("ROS_MODULE_SEG_MAP 必须是 JSON 对象")
        mapping = {str(int(module_id)): resolve_module_seg(int(module_id)) for module_id in configured}
    except (ValueError, TypeError, OverflowError, RosbridgeError) as exc:
        logger.error("ROS_MODULE_SEG_MAP 配置错误：%s", exc)
        raise HTTPException(500, "模块 SEG 映射配置无效") from exc
    return {"code": 200, "data": {"mapping": mapping}}


def _register_session(db, *, session_id, dispatcher, **binding) -> dict:
    """握手成功后登记可续接会话。

    写入失败不影响已完成的物理握手，但必须在响应里如实标注 session_error，
    前端据此提示“本次不可续接”，不能让失败看起来像成功。
    """
    if not isinstance(db, Session):
        # 直接调用（内部脚本/单测未解析 Depends）时不落会话
        return {"session_id": None, "session_error": "no_db"}
    try:
        revision = getattr(dispatcher, "revision", None)
        if session_id is None:
            record = session_manager.create(db, connection_revision=revision, **binding)
        else:
            record = session_manager.append(db, session_id, current_revision=revision, **binding)
            if record is None:
                return {"session_id": None, "session_error": "握手期间会话已失效，请重新确认"}
        return {"session_id": record["id"], "session": record}
    except Exception as exc:  # SQLite 写锁等异常不应把已完成的握手判为失败
        db.rollback()
        logger.warning("[会话] 登记失败，本次不可续接：%s", exc)
        return {"session_id": None, "session_error": str(exc)}


@router.post("/")
def lock_and_dispatch_module(payload: dict = Body(...), db: Session = Depends(get_db), dispatcher=None):
    dispatcher = dispatcher or get_ros_dispatcher()
    if payload.get("connection_revision") is not None and payload["connection_revision"] != getattr(dispatcher, "revision", None):
        raise HTTPException(409, "连接设置已更改，请重新读取设置后确认机械臂")
    session_id = payload.get("session_id")
    if session_id is not None and (not isinstance(session_id, str) or not session_id.strip()):
        raise HTTPException(422, "session_id 必须是非空字符串")
    x = first_not_none(
        payload.get("x"),
        payload.get("X"),
        payload.get("targetX"),
        payload.get("moduleX"),
        payload.get("col"),
    )

    y = first_not_none(
        payload.get("y"),
        payload.get("Y"),
        payload.get("targetY"),
        payload.get("moduleY"),
        payload.get("row"),
    )

    position = payload.get("position")
    module_id = payload.get("module_id")
    device_id = payload.get("device_id")
    unit_ids_raw = first_not_none(payload.get("unit_ids"), payload.get("unitIds"))
    if not isinstance(unit_ids_raw, list) or not unit_ids_raw:
        raise HTTPException(status_code=422, detail="缺少 unit_ids：请选择至少一台机械臂")
    if len(unit_ids_raw) > 5:
        raise HTTPException(status_code=422, detail="unit_ids 最多选择 5 台机械臂")
    try:
        unit_ids = [int(item) for item in unit_ids_raw]
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="unit_ids 必须全部是整数") from exc
    if len(set(unit_ids)) != len(unit_ids):
        raise HTTPException(status_code=422, detail="unit_ids 不能重复")

    if isinstance(position, dict):
        x = first_not_none(x, position.get("x"))
        y = first_not_none(y, position.get("y"))

    if x is None or y is None:
        raise HTTPException(status_code=422, detail="missing x or y coordinate")

    try:
        x = int(x)
        y = int(y)
        module_id = int(module_id) if module_id is not None else x * 16 + y
        device_id = int(device_id) if device_id is not None else None
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="invalid module parameters")

    try:
        seg = resolve_module_seg(module_id)
    except RosbridgeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    dispatch_payload = {
        "x": x,
        "y": y,
        "module_id": module_id,
        "device_id": device_id,
        "unit_ids": unit_ids,
        "position": position,
        "raw": payload,
    }

    arms = []
    for unit_id in unit_ids:
        try:
            arms.append(resolve_arm_from_unit_id(unit_id))
        except RosbridgeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # ROS1 只处理一个进行中的握手，新请求会取消旧握手，不能并行下发。
    if not _handshake_lock.acquire(blocking=False):
        logger.warning("⚠️ 机械臂绑定被拦截（并发握手冲突） | 操作员=%s | 模块=%s SEG=%s | 臂=%s(unit=%s)",
                       current_operator_name(), module_id, seg, arms, unit_ids)
        raise HTTPException(409, "已有机械臂正在确认，请等待完成后重试")
    try:
        with dispatcher.operation() if hasattr(dispatcher, "operation") else nullcontext():
            return _confirm_and_register(db, dispatcher, dispatch_payload, seg, arms, session_id)
    finally:
        _handshake_lock.release()


def _confirm_and_register(db, dispatcher, dispatch_payload, seg, arms, session_id):
    started = time.perf_counter()
    operator = current_operator_name()
    module_id = dispatch_payload["module_id"]
    unit_ids = dispatch_payload["unit_ids"]
    revision = getattr(dispatcher, "revision", None)
    if session_id is not None:
        record = session_manager.read(db, session_id, current_revision=revision) if isinstance(db, Session) else None
        if record is None:
            logger.warning("⚠️ 机械臂绑定被拦截（会话已失效） | 操作员=%s | 模块=%s SEG=%s | 臂=%s(unit=%s) | session=%s | revision=%s",
                           operator, module_id, seg, arms, unit_ids, session_id, revision)
            raise HTTPException(409, "会话已失效或不存在，请重新确认机械臂")
        for binding in record["bindings"]:
            if (binding["seg"] == seg) != (binding["module_id"] == module_id):
                logger.warning("⚠️ 机械臂绑定被拦截（SEG 映射冲突） | 操作员=%s | 模块=%s SEG=%s | 臂=%s(unit=%s) | session=%s",
                               operator, module_id, seg, arms, unit_ids, session_id)
                raise HTTPException(409, "模块与本次会话内已绑定的 SEG 冲突，请检查映射配置")

    target = {name: dispatch_payload[name] for name in ("module_id", "device_id", "x", "y")}
    confirmations = []
    for index, (unit_id, arm) in enumerate(zip(unit_ids, arms)):
        try:
            ros_payload = build_module_confirm_publish_payload(
                module_id, seg=seg, arm=arm
            )
            ros_payload["business"] = {
                **dispatch_payload,
                "unit_id": unit_id,
                "arm": arm,
                "seg": seg,
            }
            dispatch_result = dispatcher.dispatch("module_confirm", ros_payload)
            if dispatch_result.get("confirmed") is False:
                raise RosbridgeError(f"module confirm failed: unit_id={unit_id}, arm={arm}")
            confirmations.append({
                "unit_id": unit_id,
                "arm": arm,
                "confirmed": bool(dispatch_result.get("confirmed", True)),
                "dispatch": dispatch_result,
            })
        except RosbridgeError as exc:
            elapsed_ms = (time.perf_counter() - started) * 1000
            confirmed_ids = [item["unit_id"] for item in confirmations]
            recorded = {}
            if session_id is not None and confirmed_ids:
                recorded = _register_session(db, session_id=session_id, seg=seg,
                                             unit_ids=confirmed_ids, dispatcher=dispatcher, **target)
            logger.warning(
                "❌ 机械臂绑定失败 | 操作员=%s | 模块=%s SEG=%s | 失败臂=%s(unit=%s) | 已确认=%s 待确认=%s | session=%s | 耗时=%.0fms | 原因=%s%s",
                operator, module_id, seg, arm, unit_id, confirmed_ids, unit_ids[index:],
                session_id or "-", elapsed_ms, exc,
                f" | session_error={recorded.get('session_error')}" if recorded.get("session_error") else "",
            )
            raise HTTPException(
                status_code=502,
                detail={
                    "message": "机械臂模块确认失败，已停止后续确认",
                    "failed_unit_id": unit_id,
                    "failed_arm": arm,
                    "confirmed_unit_ids": confirmed_ids,
                    "pending_unit_ids": unit_ids[index:],
                    "reason": str(exc),
                    **recorded,
                },
            ) from exc

    session_info = _register_session(db, session_id=session_id, seg=seg, unit_ids=unit_ids,
                                     dispatcher=dispatcher, **target)
    elapsed_ms = (time.perf_counter() - started) * 1000
    session_err = session_info.get("session_error")
    log_fn = logger.warning if session_err and session_err != "no_db" else logger.info
    log_fn(
        "🔗 机械臂绑定完成 | 操作员=%s | 模块=%s SEG=%s | 臂=%s(unit=%s) | session=%s→%s | revision=%s | 耗时=%.0fms%s",
        operator, module_id, seg, arms, unit_ids,
        session_id or "新建", session_info.get("session_id") or "-", revision, elapsed_ms,
        f" | session_error={session_err}" if session_err else "",
    )
    return {
        "code": 200,
        "message": "module locked and confirmation command dispatched",
        "data": {**dispatch_payload, "seg": seg, "confirmations": confirmations,
                 "connection_revision": revision, **session_info},
        "dispatch": {
            "action": "module_confirm",
            "confirmed": True,
            "count": len(confirmations),
            "confirmations": confirmations,
        },
    }
