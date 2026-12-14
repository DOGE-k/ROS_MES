from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db import models
from app.schemas import unit as schemas


def get_units(db: Session):
    return db.query(models.Unit).filter(models.Unit.del_flag == False).all()


def get_units_by_device(db: Session, device_id: int):
    return db.query(models.Unit).filter(
        models.Unit.Module_ID == device_id,
        models.Unit.del_flag == False,
    ).all()


def get_unit(db: Session, unit_id: int):
    return db.query(models.Unit).filter(
        models.Unit.id == unit_id,
        models.Unit.del_flag == False,
    ).first()


def get_unit_by_module_and_arm_id(db: Session, module_id: int, arm_id: int):
    return db.query(models.Unit).filter(
        models.Unit.Module_ID == module_id,
        models.Unit.Unit_ID == arm_id,
        models.Unit.del_flag == False,
    ).first()


def create_unit(db: Session, data: schemas.UnitCreate):
    module = db.query(models.Module).filter(
        models.Module.Module_ID == data.Module_ID,
        models.Module.del_flag == False,
    ).first()
    if module is None:
        raise ValueError("所属模块不存在")
    existing = db.query(models.Unit).filter(
        models.Unit.Module_ID == data.Module_ID,
        models.Unit.Unit_ID == data.Unit_ID,
    ).first()
    if existing and not existing.del_flag:
        return None
    create_data = data.model_dump(exclude={"Device_ID"})
    if existing:
        if arm_referenced(db, existing):
            raise HTTPException(409, "已删除的机械臂仍有关联记录，不能重新登记")
        db_item = existing
        for field, value in create_data.items():
            setattr(db_item, field, value)
        db_item.del_flag = False
    else:
        db_item = models.Unit(**create_data)
    db.add(db_item)
    db.commit()
    db.refresh(db_item)
    return db_item


def arm_referenced(db: Session, unit: models.Unit) -> bool:
    # 复合键与行主键两种引用均包括历史记录。
    return any(
        db.query(table).filter_by(Module_id=unit.Module_id, Arm_id=unit.Arm_id).first()
        for table in (models.Sensor, models.FineTuning, models.FineTuningBatch)
    ) or any(
        db.query(table).filter_by(Unit_id=unit.Unit_id).first()
        for table in (models.Work, models.Calculation, models.FineTuningConfig)
    )


def update_unit(db: Session, unit_id: int, data: schemas.UnitUpdate):
    db_item = get_unit(db, unit_id)
    if not db_item:
        return None
    update_data = data.model_dump(exclude_unset=True)
    update_data.pop("Device_ID", None)
    target = update_data.get("Module_ID", db_item.Module_id)
    if not db.query(models.Module).filter_by(Module_id=target, Del_flag=False).first():
        raise HTTPException(422, "所属模块不存在或已删除")
    if target != db_item.Module_id:
        if db.query(models.Unit).filter_by(Module_id=target, Arm_id=db_item.Arm_id).first():
            raise HTTPException(409, "目标模块已占用或保留该机械臂号")
        if arm_referenced(db, db_item):
            raise HTTPException(409, "该机械臂已有传感器、工作或历史记录，不能迁移")
    for field, value in update_data.items():
        setattr(db_item, field, value)
    db.commit()
    db.refresh(db_item)
    return db_item


def delete_unit(db: Session, unit_id: int):
    db_item = get_unit(db, unit_id)
    if not db_item:
        return False
    db_item.del_flag = True
    db.commit()
    return True
