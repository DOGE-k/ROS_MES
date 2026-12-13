from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db import models
from app.schemas import device as schemas


def get_devices(db: Session):
    return db.query(models.Module).filter(models.Module.Del_flag == FALSE).all()


def get_devices_by_model(db: Session, Model_id: int):
    return db.query(models.Module).filter(
        models.Module.Type_id == Model_id,
        models.Module.Del_flag == FALSE,
    ).all()


def get_device(db: Session, Device_id: int):
    return db.query(models.Module).filter(
        models.Module.Module_id == Device_id,
        models.Module.Del_flag == FALSE,
    ).first()


def get_device_by_model_and_address(db: Session, Model_id: int, address: int):
    return db.query(models.Module).filter(
        models.Module.Type_id == Model_id,
        models.Module.Module_address == str(address),
        models.Module.Del_flag == FALSE,
    ).first()


def create_device(db: Session, data: schemas.DeviceCreate):
    if db.query(models.Module).filter(models.Module.Module_id == data.Module_id).first():
        raise HTTPException(409, "该 CAN SEG 已登记，不能重复使用")
    existing = get_device_by_model_and_address(db, data.Model_id, data.Device_id)
    if existing:
        return None
    db_item = models.Module(
        Module_id=data.Module_id,
        Type_id=data.Model_id,
        Module_address=str(data.Device_id),
        Module_descript=data.Devicedescript,
        Notes=data.Notes,
        Creator_id=data.Creator_id,
    )
    db.add(db_item)
    db.commit()
    db.refresh(db_item)
    return db_item


def update_device(db: Session, Device_id: int, data: schemas.DeviceUpdate):
    db_item = get_device(db, Device_id)
    if not db_item:
        return None
    update_data = data.model_dump(exclude_unset=True)
    if "Device_id" in update_data and "Model_id" in update_data:
        existing = get_device_by_model_and_address(db, update_data["Model_id"], update_data["Device_id"])
        if existing and existing.Module_id != Device_id:
            return False
    elif "Device_id" in update_data:
        existing = get_device_by_model_and_address(db, db_item.Type_id, update_data["Device_id"])
        if existing and existing.Module_id != Device_id:
            return False
    field_map = {
        "Model_id": "Type_id",
        "Devicedescript": "Moduledescript",
        "Device_id": "Module_address",
        "Notes": "Notes",
    }
    for field, value in update_data.items():
        setattr(db_item, field_map[field], str(value) if field == "Device_id" else value)
    db.commit()
    db.refresh(db_item)
    return db_item


def delete_device(db: Session, Device_id: int):
    db_item = get_device(db, Device_id)
    if not db_item:
        return False
    db_item.del_flag = True
    db.commit()
    return True
