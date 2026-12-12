"""ROS2 线专用建库脚本：一键生成 ros_database_v2.db（23 张表 + 默认管理员 + V2 初始设备）。

用法：
    python sqlite_create_v2.py                     # 建到仓库根目录 ros_database_v2.db
    python sqlite_create_v2.py --db D:\\tmp\\t.db    # 建到指定路径（做验证/灰度用）
    python sqlite_create_v2.py --force             # 允许覆盖已存在的库文件

几条约定（改之前先读）：
1. 表结构以 mes_web_ros2 的 ORM 模型（app/db/models.py）为准，用 create_all 建表，
   所以和 tools/check_schema_drift.py 天然零漂移；不要在这里手写 CREATE TABLE。
2. 只写 ros_database_v2.db，绝不触碰 ROS1 的 ros_database.db，也不要改根目录的
   sqlite_create.py（那是 ROS1 的主力建库脚本）。
3. 初始设备编号与 app/core/device_catalog.py 保持一致：
   模块 Module_id=0、机械臂 Arm_id=21~25、传感器 Device_id 轴 1~15 / 压力 31~35 /
   陀螺仪 36~40，避免脚本和页面配置各说一套。
"""
from __future__ import annotations

import argparse
import os
import sys

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
BACKEND_ROOT = os.path.join(REPO_ROOT, "mes_web_ros2", "ros_mes_hou")
DEFAULT_DB = os.path.join(REPO_ROOT, "ros_database_v2.db")

# 必须在 import app.* 之前定好：让设备目录按 ROS2 编号生成（Arm_id 21~25）
os.environ.setdefault("ROS_VERSION", "2")
sys.path.insert(0, BACKEND_ROOT)

from sqlalchemy import create_engine, inspect  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.core.device_catalog import arm_options, sensor_fields  # noqa: E402
from app.core.security import get_password_hash  # noqa: E402
from app.db import models  # noqa: E402
from app.db.database import Base  # noqa: E402

ADMIN_NAME = "admin"
ADMIN_PASSWORD = "123456"

# V2 线每个机械臂登记的 5 类传感器；电机/编码器在 V2 共用同一个轴编号，只登记一条
SENSOR_LABELS = ("旋转电机", "摆动电机", "伸缩电机", "压力传感器", "陀螺仪传感器")
# 电机既要下发也要回读，压力/陀螺只回读
SENSOR_IS_READ = {
    "旋转电机": 3,
    "摆动电机": 3,
    "伸缩电机": 3,
    "压力传感器": 1,
    "陀螺仪传感器": 1,
}


def build_schema(engine) -> int:
    Base.metadata.create_all(bind=engine)
    return len(inspect(engine).get_table_names())


def seed(db) -> dict:
    """写入默认管理员、默认型号/模块、5 台机械臂及其传感器、两行急停状态。"""
    db.add(
        models.User(
            User_id=1,
            User_name=ADMIN_NAME,
            Password=get_password_hash(ADMIN_PASSWORD),
            Type_id=1,
            Creator_id=1,          # 第一个管理员由系统创建，创建者指向自己
            Name="管理员",
            Del_flag=False,
        )
    )
    db.add(
        models.Type(
            Type_id=1,
            Type_name="默认型号",
            Type_descript="V2.0 初始型号（建库脚本生成）",
            Creator_id=1,
        )
    )
    db.add(
        models.Module(
            Module_id=0,           # V2：Module_id 即 CAN SEG，0 为默认模块
            Type_id=1,
            Module_descript="默认模块（SEG 0）",
            Module_address="0x00",
            Creator_id=1,
        )
    )
    db.flush()                     # Unit/Sensors 有复合外键，先落 Module

    sensor_rows = 0
    for arm_id, label in arm_options():
        db.add(
            models.Unit(
                Arm_id=arm_id,
                Unit_descript=label,
                Module_id=0,
                Creator_id=1,
            )
        )
        for sensor_label in SENSOR_LABELS:
            fields = sensor_fields(arm_id, sensor_label)
            db.add(
                models.Sensor(
                    Device_id=fields["sensor_ID"],
                    Sensor_descript=f"{label}-{sensor_label}",
                    Is_read=SENSOR_IS_READ[sensor_label],
                    Module_id=0,
                    Arm_id=arm_id,
                    Unit_address=fields["Unit_address"],
                    Creator_id=1,
                )
            )
            sensor_rows += 1

    # 固定两行：1=真实模式、2=模拟模式；两套急停状态互不干扰
    for safety_id in (1, 2):
        db.add(models.ControlSafety(Safety_id=safety_id, State="clear", Generation=0))

    db.commit()
    return {
        "users": db.query(models.User).count(),
        "types": db.query(models.Type).count(),
        "modules": db.query(models.Module).count(),
        "units": db.query(models.Unit).count(),
        "sensors": sensor_rows,
        "safety_rows": db.query(models.ControlSafety).count(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 ROS2 线专用数据库 ros_database_v2.db")
    parser.add_argument("--db", default=DEFAULT_DB, help=f"目标库路径，默认 {DEFAULT_DB}")
    parser.add_argument("--force", action="store_true", help="目标已存在时先删除再重建")
    args = parser.parse_args()

    db_path = os.path.abspath(args.db)
    if os.path.exists(db_path):
        if not args.force:
            print(f"目标库已存在：{db_path}")
            print("如需覆盖请加 --force；本脚本不会自动删除任何已有数据库。")
            return 1
        os.remove(db_path)

    url = f"sqlite:///{db_path.replace(os.sep, '/')}"
    print(f"目标库：{db_path}")
    engine = create_engine(url, connect_args={"check_same_thread": False})

    table_count = build_schema(engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    try:
        counts = seed(db)
    finally:
        db.close()

    print(f"建表完成：{table_count} 张")
    print(
        "初始数据：管理员 {users} 个（{admin}/{pwd}）、型号 {types} 个、模块 {modules} 个、"
        "机械臂 {units} 台、传感器 {sensors} 条、急停状态 {safety_rows} 行".format(
            admin=ADMIN_NAME, pwd=ADMIN_PASSWORD, **counts
        )
    )
    print("\n下一步自检（在 mes_web_ros2/ros_mes_hou 下执行）：")
    print(f'  set DATABASE_URL=sqlite:///{db_path.replace(os.sep, "/")}')
    print("  python tools/check_schema_drift.py")
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
