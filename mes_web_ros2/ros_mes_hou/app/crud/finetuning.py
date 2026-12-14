# app/crud/finetuning.py
import json
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.db import models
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


def resolve_config_targets(db: Session, config: schemas.FineTuningConfigCreate):
    """接口仍传硬件编号；V2 配置外键必须存对应数据库行主键。"""
    unit = db.query(models.Unit).filter_by(
        Module_id=config.module_id, Arm_id=config.unit_id, Del_flag=False,
    ).first()
    sensor = db.query(models.Sensor).filter_by(
        Module_id=config.module_id, Arm_id=config.unit_id,
        Device_id=int(config.sensor_id), Del_flag=False,
    ).first()
    if unit is None or sensor is None:
        raise ValueError("机械臂或传感器未登记在指定模块/机械臂中")
    return unit, sensor


def save_fine_tuning_config(
    db: Session,
    config: schemas.FineTuningConfigCreate,
    creater_id: int = 1,
):
    unit_record, sensor = resolve_config_targets(db, config)
    config_dict: Dict[str, Any] = config.model_dump()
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
        Sensor_id=sensor.Sensor_id,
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
