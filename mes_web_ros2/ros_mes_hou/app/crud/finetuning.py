# app/crud/finetuning.py
import json
import math
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.core.device_catalog import sensor_fields
from app.db import models
from app.ros2_contract.addressing import EntityKind, device_id_for
from app.schemas import finetuning as schemas


def get_fine_tuning_records(
    db: Session,
    skip: int = 0,
    limit: int = 100,
    module_id: Optional[int] = None,
    unit_id: Optional[int] = None,
):
    query = db.query(models.FineTuning)
    if module_id is not None:
        query = query.filter(models.FineTuning.Module_id == module_id)
    if unit_id is not None:
        query = query.filter(models.FineTuning.Arm_id == unit_id)
    return (
        query.order_by(models.FineTuning.Create_time.desc(), models.FineTuning.Fine_tuning_id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )


def get_latest_position(
    db: Session,
    module_id: int,
    unit_id: int,
    parameter_name: Optional[str] = None,
) -> Optional[float]:
    query = db.query(models.FineTuning).filter(
        models.FineTuning.Module_id == module_id,
        models.FineTuning.Arm_id == unit_id,
    )
    if parameter_name:
        query = query.filter(models.FineTuning.Parameter_name == parameter_name)

    latest = (
        query
        .order_by(models.FineTuning.Create_time.desc(), models.FineTuning.Fine_tuning_id.desc())
        .first()
    )
    if latest is None:
        return None
    # new_value 现在是「应到值」而非实测值，优先取到位实测位置，其次退回应到值
    if latest.observed_position is not None:
        return latest.observed_position
    return latest.new_value


def create_fine_tuning_record(
    db: Session,
    record: schemas.FineTuningCreate,
    creater_id: int = 1,
):
    module_id = int(record.module_id)
    unit_id = int(record.unit_id)
    # 与批次路径统一语义：old_value 是初始值，requested_delta 是本次请求增量，
    # new_value 是应到值。单轴接口只被 ROS 测试页使用，仍按增量解释 position。
    requested_delta = record.position if record.position is not None else record.new_value
    parameter_name = record.parameter_name or f"module_{module_id}_unit_{unit_id}_position"
    previous = get_latest_position(db, module_id, unit_id, parameter_name)
    start = record.old_value if record.old_value is not None else previous
    expected = start + requested_delta if start is not None and requested_delta is not None else None

    db_record = models.FineTuning(
        module_id=module_id,
        unit_id=unit_id,
        module_address=str(module_id),
        module_descript=None,
        parameter_name=parameter_name,
        old_value=start,
        requested_delta=float(requested_delta) if requested_delta is not None else None,
        new_value=float(expected) if expected is not None else None,
        creater_id=creater_id,
    )

    db.add(db_record)
    db.commit()
    db.refresh(db_record)
    return db_record


def resolve_config_targets(db: Session, config: schemas.FineTuningConfigCreate, *, pressure_mode="real"):
    """校零前检查所有显式编号。真实压力必须登记，未接入和模拟不关联硬件。"""
    if pressure_mode not in ("real", "mock", "off"):
        raise ValueError("压力反馈模式无效")
    unit = db.query(models.Unit).join(models.Module, models.Unit.Module_id == models.Module.Module_id).filter(
        models.Unit.Module_id == config.module_id, models.Unit.Arm_id == config.unit_id,
        models.Unit.Del_flag.is_(False), models.Module.Del_flag.is_(False),
    ).first()
    if unit is None:
        raise ValueError("机械臂未登记在指定模块中")
    if 21 <= config.unit_id <= 25:
        arm = config.unit_id - 20
        expected = device_id_for(arm, EntityKind.PRESSURE)
    else:
        # 兼容 ROS1 模式下旧机械臂号及其压力传感器登记号。
        expected = sensor_fields(config.unit_id, "压力传感器")["sensor_ID"]
        arm = config.unit_id // 32
    for item in config.devices:
        # 旧客户端的压力项 device_id 传臂级编号，仅校验归属，不用于推导 sensor_id。
        if item.parameter_name == "pressure" and item.device_id not in (None, 20 + arm, config.sensor_id):
            raise ValueError("压力设备编号与当前机械臂不匹配")
    if config.sensor_id is None:
        if pressure_mode == "real":
            raise ValueError("真实压力模式需要当前机械臂已登记的压力传感器编号")
        return unit, None
    if config.sensor_id != expected:
        raise ValueError("传感器编号不是当前机械臂的压力编号")
    sensor = db.query(models.Sensor).filter_by(
        Module_id=config.module_id, Arm_id=config.unit_id,
        Device_id=config.sensor_id, Unit_address=0, Del_flag=False,
    ).first()
    if sensor is None:
        raise ValueError("压力传感器未登记在指定模块/机械臂中")
    return unit, sensor if pressure_mode == "real" else None


def _snapshot(config: schemas.FineTuningConfigCreate, pressure_mode: str) -> Dict[str, Any]:
    """只改压力项。来源以当前服务端配置为准，空值不能靠默认 0 补成实测。"""
    snapshot = config.model_dump()
    sensor_id = config.sensor_id if pressure_mode == "real" else None
    snapshot["sensor_id"] = sensor_id
    pressure = next((d for d in config.devices if d.parameter_name == "pressure"), None)
    state = config.feedback_state.get("pressure")
    status = state.get("status") if isinstance(state, dict) else None
    current, age_ms = None, None
    if pressure_mode == "off":
        status = "off"
    elif pressure_mode == "mock":
        status, current = "simulated", 0.5
    elif status in ("stale", "history"):
        age_ms = state.get("age_ms")
    elif (status == "current" and not state.get("simulated")
          and pressure is not None and "current" in pressure.model_fields_set
          and pressure.current is not None and math.isfinite(pressure.current)):
        current, age_ms = pressure.current, state.get("age_ms")
    else:
        status = "waiting"
    snapshot["feedback_state"]["pressure"] = {"status": status, "age_ms": age_ms}

    # 重建压力项，避免旧缓存的 raw_current、基准等混入等待、模拟或未接入状态。
    item = schemas.FineTuningConfigDevice(
        parameter_name="pressure", label=pressure.label if pressure else "压力传感器",
        unit_id=config.unit_id, device_id=sensor_id, sensor_id=sensor_id,
        initial=None, current=current,
    ).model_dump()
    if pressure is None:
        snapshot["devices"].append(item)
    else:
        snapshot["devices"][config.devices.index(pressure)] = item
    return snapshot


def save_fine_tuning_config(
    db: Session,
    config: schemas.FineTuningConfigCreate,
    creater_id: int = 1,
    *,
    pressure_mode: str = "real",
    targets=None,
):
    if targets is None:
        targets = resolve_config_targets(db, config, pressure_mode=pressure_mode)
    unit_record, sensor = targets
    config_dict = _snapshot(config, pressure_mode)
    # 备注列：校零保存时写入"校零…"，普通微调保存留空
    notes = config.notes
    if config.calibrated and not notes:
        drawing_references = {
            device.parameter_name: device.reference_position
            for device in config.devices if device.reference_source == "drawing_settled"
        }
        if drawing_references:
            reference_parts = []
            for parameter, label, unit in (("rotation", "旋转", "°"), ("swing", "摆动", "°"), ("telescopic", "伸缩", "mm")):
                reference = drawing_references.get(parameter)
                value = "待采集" if reference is None else f"{reference:.2f}{unit}"
                reference_parts.append(f"{label} {value}")
            notes = "校零记录采用图纸固定基准，" + "，".join(reference_parts)
        else:
            notes = "校零：三轴基准初始值按 0 记录（人工下发归位后保存）"
    db_config = models.FineTuningConfig(
        module_id=config.module_id,
        Unit_id=unit_record.Unit_id,
        Sensor_id=sensor.Sensor_id if sensor is not None else None,
        config_json=json.dumps(config_dict, ensure_ascii=False),
        creater_id=creater_id,
        notes=notes,
    )
    db.add(db_config)
    db.commit()
    db.refresh(db_config)
    return db_config


def parse_config(db_config: models.FineTuningConfig) -> Dict[str, Any]:
    try:
        return json.loads(db_config.config_json)
    except Exception:
        return {}
