"""设备管理的业务编号配置；不定义或修改 ROS device_id。

这里维护可登记的机械臂和传感器类型，既供页面读取，也供写接口校验。
ROS2 使用 V2 协议编号；ROS1 协议兼容模式保留旧编号。读取配置不会补写数据库。
"""

from __future__ import annotations

from app.ros.profile import resolve_ros_version

ARM_OPTIONS = (
    (32, "一号机械臂"),
    (64, "二号机械臂"),
    (96, "三号机械臂"),
    (128, "四号机械臂"),
    (160, "五号机械臂"),
)

# 名称、业务号偏移、臂内地址。
SENSOR_TYPES = (
    ("旋转电机", 1, 1),
    ("摆动电机", 2, 2),
    ("伸缩电机", 3, 3),
    ("旋转编码器", 9, 1),
    ("偏转编码器", 10, 2),
    ("伸缩编码器", 11, 3),
    ("压力传感器", 17, 0),
    ("陀螺仪传感器", 18, 4),
)


def arm_options():
    if resolve_ros_version() == "ros2":
        return tuple((21 + i, label) for i, (_, label) in enumerate(ARM_OPTIONS))
    return ARM_OPTIONS


def validate_unit_id(unit_id: int) -> int:
    if unit_id not in {value for value, _ in arm_options()}:
        raise ValueError("机械臂编号不在设备配置中，请重新加载设备配置")
    return unit_id


def sensor_fields(unit_id: int, label: str | None) -> dict:
    validate_unit_id(unit_id)
    for name, offset, address in SENSOR_TYPES:
        if name == label:
            if resolve_ros_version() == "ros2":
                arm = unit_id - 20
                if offset == 17:
                    device_id = 30 + arm
                elif offset == 18:
                    device_id = 35 + arm
                else:
                    device_id = (arm - 1) * 3 + address
                return {"sensor_ID": device_id, "Unit_address": address}
            return {"sensor_ID": unit_id + offset, "Unit_address": address}
    raise ValueError("传感器类型不在设备配置中，请重新选择")


def validate_sensor_fields(unit_id: int, label: str | None, supplied: dict) -> dict:
    expected = sensor_fields(unit_id, label)
    for field, value in expected.items():
        if field in supplied and supplied[field] is not None and supplied[field] != value:
            raise ValueError(f"{field} 与设备配置不一致，期望值为 {value}")
    return expected


def get_device_config() -> dict:
    arms = arm_options()
    # V2 电机/编码器共用轴编号，只展示一条可登记的轴记录。
    types = tuple(item for item in SENSOR_TYPES if item[1] not in (9, 10, 11)) if resolve_ros_version() == "ros2" else SENSOR_TYPES
    return {
        "arms": [{"label": label, "value": value} for value, label in arms],
        "sensor_types": [
            {
                "label": label,
                "Unit_address": address,
                "sensor_ids": {str(unit_id): sensor_fields(unit_id, label)["sensor_ID"] for unit_id, _ in arms},
            }
            for label, offset, address in types
        ],
    }
