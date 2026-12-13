from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class DrawingCreate(BaseModel):
    Drawing_name: str
    Drawing_descript: str
    Notes: Optional[str] = None


class DrawingUpdate(BaseModel):
    Drawing_name: str
    Drawing_descript: str
    Notes: Optional[str] = None


class DrawingResponse(BaseModel):
    Drawing_id: int
    Drawing_name: str
    Drawing_descript: str
    Drawing_file_address: str
    Creator_id: int
    Create_time:datetime
    Modify_time: Optional[datetime] = None
    latest_version_id: Optional[int] = None
    Del_flag: bool = FALSE
    Notes: Optional[str] = None

    class Config:
        from_attributes = True


class DrawingVersionResponse(BaseModel):
    Drawing_version_id: int
    Drawing_id: int
    Drawing_file_address: str
    Creator_id: int
    Create_time: datetime
    Modify_id: int
    Modify_time: Optional[datetime] = None
    Del_flag: bool = FALSE
    Notes: Optional[str] = None

    class Config:
        from_attributes = True
