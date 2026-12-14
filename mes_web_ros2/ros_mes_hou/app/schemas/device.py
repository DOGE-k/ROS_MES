from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class GridAddress(BaseModel):
    @field_validator("DeviceAddress", check_fields=False)
    @classmethod
    def validate_address(cls, value):
        if value is None or not 1 <= value >> 4 <= 15 or not (value & 15):
            raise ValueError("网格坐标 X、Y 均须为 1~15 的整数")
        return value


class DeviceBase(GridAddress):
    Model_ID: int
    Devicedescript: Optional[str] = None
    DeviceAddress: int
    Notes: Optional[str] = None


class DeviceCreate(DeviceBase):
    Module_id: int = Field(ge=0, le=14, description="模块 CAN SEG，必须显式指定")
    creater_id: int = 1


class DeviceUpdate(GridAddress):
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
