# app/api/endpoints/finetuning.py

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.orm import Session

from app.core.logging_setup import current_operator_name
from app.crud import finetuning as crud
from app.db.database import get_db
from app.schemas import finetuning as schemas
from app.ros import get_ros_dispatcher
from app.ros.base import RosDispatchError, RosbridgeError
from app.ros.rosbridge import build_axis_zero_publish_payload, resolve_arm_from_unit_id

router = APIRouter()
logger = logging.getLogger(__name__)

# 落日志只记白名单字段 + 设备数量：整份配置（feedback_state、逐轴快照等）会很长，
# 也可能带现场参数，不能原样写进长期保留的日志。
_LOG_CONFIG_FIELDS = (
    "module_id", "unit_id", "sensor_id", "device_id", "drawing_id",
    "drawing_source", "connection_revision", "is_debug", "calibrated",
)


def _config_log_summary(config) -> str:
    fields = ", ".join(f"{name}={getattr(config, name, None)}" for name in _LOG_CONFIG_FIELDS)
    return f"{fields}, devices={len(config.devices or [])}"


@router.post("/", response_model=schemas.FineTuningApiResponse)
def create_record(
    record: schemas.FineTuningCreate,
    db: Session = Depends(get_db),
):
    """
    单轴微调：
    1. 记录 SQLite
    2. 返回前端需要的 data 数组
    """
    db_record = crud.create_fine_tuning_record(
        db=db,
        record=record,
        creater_id=1,
    )

    device_id = record.device_id or 0
    position = record.position if record.position is not None else db_record.new_value

    return {
        "code": 200,
        "message": "微调成功",
        "data": [
            {
                "device_id": int(device_id),
                "position": float(position),
                "type": "axis",
                "parameter_name": db_record.parameter_name,
            },
            {
                "device_id": -1,
                "position": 0.0,
                "type": "pressure",
            },
        ],
    }


@router.get("/", response_model=List[schemas.FineTuningResponse])
def read_records(
    skip: int = 0,
    limit: int = 100,
    module_id: Optional[int] = Query(None),
    unit_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    """
    获取微调记录列表。
    """
    return crud.get_fine_tuning_records(db, skip=skip, limit=limit, module_id=module_id, unit_id=unit_id)


@router.post("/config")
def save_config(
    config: schemas.FineTuningConfigCreate,
    db: Session = Depends(get_db),
):
    """
    保存机械臂当前配置快照：
    存 SQLite
    """
    from app.ros.runtime_settings import runtime_settings
    connection = runtime_settings.snapshot()
    if config.connection_revision is not None and config.connection_revision != connection["revision"]:
        raise HTTPException(409, "连接设置已变更，请重新确认后保存")
    if config.drawing_source == "builtin_mock" and connection["drawing_mode"] != "mock":
        raise HTTPException(422, "内置模拟图纸不能作为真实图纸保存")

    pressure_mode = connection.get("pressure_mode", "mock" if connection.get("ros_mode") == "mock" else "real")
    # 从目标校验到校零及落库共用一个版本，期间禁止切换连接或压力来源。
    with runtime_settings.operation(connection["revision"]):
        return _save_config(config, db, pressure_mode)


def _save_config(config: schemas.FineTuningConfigCreate, db: Session, pressure_mode: str):
    try:
        targets = crud.resolve_config_targets(db, config, pressure_mode=pressure_mode)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    operator = current_operator_name()
    try:
        arm_label = f"臂{resolve_arm_from_unit_id(config.unit_id)}"
    except Exception:
        arm_label = f"unit={config.unit_id}"

    ros_zero = None
    if config.calibrated:
        try:
            zero_payload = build_axis_zero_publish_payload(config.module_id, config.unit_id)
        except RosbridgeError as exc:
            logger.warning("⚠️ 校零参数无效，配置未保存 | 操作员=%s | 模块=%s %s(unit=%s) | 原因=%s",
                           operator, config.module_id, arm_label, config.unit_id, exc)
            raise HTTPException(422, str(exc)) from exc
        try:
            ros_zero = get_ros_dispatcher().dispatch("axis_zero", zero_payload)
        except (RosbridgeError, RosDispatchError) as exc:
            logger.warning("❌ ROS 校零命令发送失败，配置未保存 | 操作员=%s | 模块=%s %s(unit=%s) | 原因=%s",
                           operator, config.module_id, arm_label, config.unit_id, exc)
            raise HTTPException(503, f"ROS 校零命令发送失败，配置未保存：{exc}") from exc

    db_config = crud.save_fine_tuning_config(
        db=db,
        config=config,
        creater_id=1,
        pressure_mode=pressure_mode,
        targets=targets,
    )

    parsed_cfg = crud.parse_config(db_config)
    notes_raw = (db_config.Notes or "").strip()
    notes_summary = (notes_raw[:80] + "…") if len(notes_raw) > 80 else (notes_raw or "无")
    logger.info(
        "💾 %s | 操作员=%s | 模块=%s %s(unit=%s) | 校零=%s | 配置摘要=%s | 备注=%s",
        "人工校零并保存配置" if config.calibrated else "保存微调配置",
        operator, db_config.Module_id, arm_label, db_config.Unit_id,
        bool(config.calibrated), _config_log_summary(config), notes_summary,
    )

    data = {
        "id": db_config.Fine_tuning_config_id,
        "module_id": db_config.Module_id,
        "unit_id": config.unit_id,
        "sensor_id": config.sensor_id if pressure_mode == "real" else None,
        "config": parsed_cfg,
        "creater_id": db_config.Creator_id,
        "create_time": str(db_config.Create_time),
        "notes": db_config.Notes,
        "del_flag": db_config.Del_flag,
    }
    if ros_zero is not None:
        data["ros_zero"] = ros_zero

    return {
        "code": 200,
        "message": "ROS 校零命令已发送，配置保存成功" if config.calibrated else "配置保存成功",
        "data": data,
    }
