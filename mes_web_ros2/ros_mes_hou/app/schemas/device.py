from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class DeviceBase(BaseModel):
    Model_ID: int
    Devicedescript: Optional[str] = None
    DeviceAddress: int
    Notes: Optional[str] = None


class DeviceCreate(DeviceBase):
    Module_id: int = Field(ge=0, le=14, description="模块 CAN SEG，必须显式指定")
    creater_id: int = 1


class DeviceUpdate(BaseModel):
    Model_ID: Optional[int] = None
    Devicedescript: Optional[str] = None
    DeviceAddress: Optional[int] = None
    Notes: Optional[str] = None


class DeviceResponse(DeviceBase):
    Device_ID: int
    creater_id: int
    Createtime: Optional[datetime] = None
    del_flag: bool = False

    class Config:
        from_attributes = True
