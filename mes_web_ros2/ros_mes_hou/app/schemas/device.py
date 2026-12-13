from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class DeviceBase(BaseModel):
    Model_id: int
    Devicedescript: Optional[str] = None
    Device_id: int
    Notes: Optional[str] = None


class DeviceCreate(DeviceBase):
    Module_id: int = Field(ge=0, le=14, description="模块 CAN SEG 0~14，必须显式指定")
    Creator_id: int = 1


class DeviceUpdate(BaseModel):
    Model_id: Optional[int] = None
    Devicedescript: Optional[str] = None
    Device_id: Optional[int] = None
    Notes: Optional[str] = None


class DeviceResponse(DeviceBase):
    Device_id: int
    Creator_id: int
    Create_time: Optional[datetime] = None
    Del_flag: bool = FALSE

    class Config:
        from_attributes = True
