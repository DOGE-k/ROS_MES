# app/schemas/finetuning.py
from datetime import datetime
from typing import Any, Dict, List, Optional, Literal

from pydantic import BaseModel, Field, model_validator


class FineTuningCreate(BaseModel):
    module_id: Optional[int] = None
    device_id: Optional[int] = None
    Device_ID: Optional[int] = None
    unit_id: Optional[int] = None
    position: Optional[float] = None
    parameter_name: Optional[str] = None
    old_value: Optional[float] = None
    new_value: Optional[float] = None

    @model_validator(mode="after")
    def validate_payload(self):
        if self.device_id is None and self.Device_ID is not None:
            self.device_id = self.Device_ID
        if self.position is None and self.new_value is not None:
            self.position = self.new_value
        if self.module_id is None:
            raise ValueError("fine-tuning payload requires module_id")
        if self.unit_id is None:
            raise ValueError("fine-tuning payload requires unit_id")
        if self.position is None and self.new_value is None:
            raise ValueError("fine-tuning payload requires position or new_value")
        return self


class FineTuningResponse(BaseModel):
    id: int
    module_id: int
    unit_id: int
    module_address: Optional[str] = None
    module_descript: Optional[str] = None
    parameter_name: str
    old_value: Optional[float] = None
    new_value: Optional[float] = None
    requested_delta: Optional[float] = None
    observed_position: Optional[float] = None
    observed_delta: Optional[float] = None
    deviation: Optional[float] = None
    position_error: Optional[float] = None
    outcome: Optional[str] = None
    outcome_by: Optional[int] = None
    outcome_at: Optional[datetime] = None
    creater_id: int
    create_time: Optional[datetime] = None
    notes: Optional[str] = None
    del_flag: bool = False

    class Config:
        from_attributes = True


class FineTuningPoint(BaseModel):
    device_id: int
    position: float
    type: str = "axis"
    parameter_name: Optional[str] = None


class BatchAdjustment(BaseModel):
    parameter_name: Literal["rotation", "swing", "telescopic"]
    position: float = Field(ge=-360, le=360, allow_inf_nan=False)


class FineTuningBatchCreate(BaseModel):
    request_id: str = Field(min_length=8, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    module_id: int = Field(ge=0)
    unit_id: int = Field(gt=0)
    connection_revision: Optional[int] = Field(default=None, ge=0)
    adjustments: List[BatchAdjustment] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def validate_adjustments(self):
        names = [item.parameter_name for item in self.adjustments]
        if len(set(names)) != len(names) or any(item.position == 0 for item in self.adjustments):
            raise ValueError("每轴仅允许一个非零增量")
        return self


class BatchAcknowledge(BaseModel):
    operator_confirmed: Literal[True]


class BatchMotionOutcome(BaseModel):
    """人工判断某轴本次是否运动；只写数据库记录，不发送任何运动指令。"""

    no_motion: bool
    operator_confirmed: Literal[True]


class FineTuningApiResponse(BaseModel):
    code: int = 200
    message: str
    data: List[FineTuningPoint]
    dispatch: Optional[Dict[str, Any]] = None


class FineTuningConfigDevice(BaseModel):
    device_id: Optional[int] = None
    sensor_id: Optional[int] = None
    unit_id: Optional[int] = None
    parameter_name: Optional[str] = None
    label: Optional[str] = None
    initial: Optional[float] = 0
    current: Optional[float] = 0
    position_mode: Literal["raw", "relative"] = "raw"
    requested_delta: Optional[float] = Field(default=None, allow_inf_nan=False)
    reference_source: Literal["command_start", "drawing_settled"] = "command_start"
    reference_position: Optional[float] = None
    raw_current: Optional[float] = None


class FineTuningConfigCreate(BaseModel):
    module_id: int
    unit_id: int
    sensor_id: Optional[int] = None
    device_id: Optional[int] = None
    is_debug: bool = False
    drawing_id: Optional[int] = Field(default=None, gt=0)
    drawing_source: Literal["database", "builtin_mock"] = "database"
    connection_revision: Optional[int] = Field(default=None, ge=0)
    x: Optional[float] = 0
    y: Optional[float] = 0
    z: Optional[float] = 0
    feedback_state: Dict[str, Any] = Field(default_factory=dict)
    devices: List[FineTuningConfigDevice] = Field(default_factory=list)
    # 校准标记：保存时点亮「校准」则为 True，表示这条快照是人工下发归位后的校零值
    calibrated: bool = False
    # 备注：写入 fine_tuning_config.notes，用来区分校零值与微调值
    notes: Optional[str] = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def validate_config(self):
        if self.drawing_source == "builtin_mock" and (self.is_debug or self.drawing_id is not None):
            raise ValueError("builtin mock drawing must not bind a business drawing or skip drawing")
        if self.is_debug and self.drawing_id is not None:
            raise ValueError("debug fine-tuning config must not bind a drawing")
        # 兼容旧快照中只标 sensor_id 的压力项。模块、首轴编号都不能替代压力编号。
        pressure_items = [d for d in self.devices if d.parameter_name == "pressure" or d.sensor_id is not None]
        if len(pressure_items) > 1:
            raise ValueError("微调配置只能包含一条压力快照")
        for item in pressure_items:
            if item.parameter_name not in (None, "pressure") or item.sensor_id not in (None, self.sensor_id):
                raise ValueError("压力项与配置的传感器编号不一致")
            if item.unit_id not in (None, self.unit_id):
                raise ValueError("压力项与配置的机械臂编号不一致")
            item.parameter_name = "pressure"
        return self


class FineTuningConfigResponse(BaseModel):
    id: int
    module_id: int
    unit_id: int
    sensor_id: Optional[int]
    config: Dict[str, Any]
    creater_id: int
    create_time: Optional[datetime] = None
    notes: Optional[str] = None
    del_flag: bool = False
