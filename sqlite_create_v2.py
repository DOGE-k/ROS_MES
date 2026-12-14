"""ROS2 线专用建库脚本：一键生成 ros_database_v2.db（23 张表 + 默认管理员 + V2 初始设备）。

用法：
    python sqlite_create_v2.py                        # 建到仓库根目录 ros_database_v2.db
    python sqlite_create_v2.py --db D:\\tmp\\t_v2.db   # 建到指定路径（做验证/灰度用，文件名须以 _v2.db 结尾）
    python sqlite_create_v2.py --force                # 允许覆盖已存在的库文件

与根目录 sqlite_create_ros2.py 的分工（两者目前并存，各有已知差异）
--------------------------------------------------------------------
两个脚本都能生成仓库根目录的 ros_database_v2.db，取向不同；是否收口成单一入口
属于产品决策，本脚本不替任何一方下「权威」结论：

                        本脚本 (sqlite_create_v2.py)              sqlite_create_ros2.py
  建表方式               Base.metadata.create_all                 手写 CREATE TABLE IF NOT EXISTS
  机械臂编号             走 device_catalog，已强制               硬编码 21~25
                         ROS_VERSION=2 并断言 21~25
  索引                   21 个 ix_*，与 ORM 一致                 0 个 ix_*（靠启动 ensure_schema 补）
  Drawings 复合外键      保留 fk_drawing_latest_version           丢失
  Control_sessions 外键  与 ORM 一致                            多一个 ORM 未声明的 Module 外键
  覆盖已有库             支持，先建临时库再原子替换                不支持 --force
  初始数据               管理员 admin，初始口令可用               管理员 admin / system
                         MES_ADMIN_PASSWORD 覆盖

几条约定（改之前先读）：
1. 表结构以 mes_web_ros2 的 ORM 模型（app/db/models.py）为准，用 create_all 建表，
   不要在这里手写 CREATE TABLE。注意 tools/check_schema_drift.py 目前只比对列
   （缺列/多列/可空性/类型），不比对索引与外键，所以「零漂移」仅指列层面。
2. 只写 *_v2.db，绝不触碰 ROS1 的 ros_database.db，也不要改根目录的
   sqlite_create.py（那是 ROS1 的主力建库脚本）。
3. 初始设备编号与 app/core/device_catalog.py 保持一致：
   模块 Module_id=0、机械臂 Arm_id=21~25、传感器 Device_id 轴 1~15 / 压力 31~35 /
   陀螺仪 36~40，避免脚本和页面配置各说一套。
4. 覆盖已有库时，先在同目录临时文件里完整建好（建表 + 种子 + 校验），再原子替换；
   中途任何一步失败都只删临时文件，原库保持不变。
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
BACKEND_ROOT = os.path.join(REPO_ROOT, "mes_web_ros2", "ros_mes_hou")
DEFAULT_DB = os.path.join(REPO_ROOT, "ros_database_v2.db")

# 必须在 import app.* 之前强制锁定：调用方终端里可能已经带着 ROS_VERSION=1（ROS1 调试环境），
# 用 setdefault 会被继承下来，device_catalog.resolve_ros_version() 就会走 ROS1 分支，
# 把 Arm_id 种成 32/64/96/128/160。此时表结构仍然正确，check_schema_drift 查不出数据错误。
os.environ["ROS_VERSION"] = "2"

sys.path.insert(0, BACKEND_ROOT)

from sqlalchemy import create_engine, inspect  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.core.device_catalog import arm_options, sensor_fields  # noqa: E402
from app.core.security import get_password_hash  # noqa: E402
from app.db import models  # noqa: E402
from app.db.database import Base  # noqa: E402

ADMIN_NAME = "admin"
# 允许部署时用环境变量覆盖初始口令；不设置时退回脚本默认值。
# 注意：本脚本的任何输出都不打印实际口令值，只说明是否用了默认值。
_DEFAULT_ADMIN_PASSWORD = "123456"
_ENV_ADMIN_PASSWORD = os.environ.get("MES_ADMIN_PASSWORD", "").strip()
ADMIN_PASSWORD = _ENV_ADMIN_PASSWORD or _DEFAULT_ADMIN_PASSWORD
ADMIN_PASSWORD_IS_DEFAULT = not _ENV_ADMIN_PASSWORD

EXPECTED_TABLE_COUNT = 23
# V2 协议编号：一号到五号机械臂固定为 21~25
V2_ARM_IDS = tuple(range(21, 26))

# 建库脚本只允许写 V2 约定的库文件；显式拒绝 ROS1 库名，避免 --db 指错把主库覆盖掉。
TARGET_SUFFIX = "_v2.db"
FORBIDDEN_TARGET_NAMES = frozenset(
    {"ros_database.db", "ros_database.sqlite", "ros_database.sqlite3"}
)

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


class BuildError(RuntimeError):
    """建库前的校验或建库过程失败；调用方负责非 0 退出，原库保持不变。"""


def _sqlite_url(path: str) -> str:
    return "sqlite:///" + path.replace(os.sep, "/")


def _sidecars(path: str) -> tuple[str, ...]:
    return (path + "-wal", path + "-shm")


def _remove_file(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _remove_sidecars(path: str) -> None:
    for sidecar in _sidecars(path):
        _remove_file(sidecar)


def _stash_sidecars(path: str) -> list[tuple[str, str]]:
    """替换前把旧库的 -wal/-shm 挪到 .bak，避免旧页混进新库；失败时还能还原。"""
    stashed: list[tuple[str, str]] = []
    try:
        for sidecar in _sidecars(path):
            if not os.path.exists(sidecar):
                continue
            backup = sidecar + ".bak"
            _remove_file(backup)
            os.replace(sidecar, backup)
            stashed.append((backup, sidecar))
    except OSError:
        _restore_sidecars(stashed)
        raise
    return stashed


def _restore_sidecars(stashed: list[tuple[str, str]]) -> None:
    for backup, original in stashed:
        try:
            os.replace(backup, original)
        except OSError:
            pass


def _drop_sidecars(stashed: list[tuple[str, str]]) -> None:
    for backup, _original in stashed:
        _remove_file(backup)


def validate_target(db_path: str) -> str:
    """校验目标路径只可能是 V2 库文件；返回绝对路径。"""
    target = os.path.abspath(db_path)
    name = os.path.basename(target)
    lowered = name.lower()
    if lowered in FORBIDDEN_TARGET_NAMES:
        raise BuildError(f"拒绝写入 {name}：这是 ROS1 线的主库，本脚本只建 V2 库")
    if not lowered.endswith(TARGET_SUFFIX):
        raise BuildError(
            f"目标库文件名必须以 {TARGET_SUFFIX} 结尾（收到 {name}），避免误覆盖其它数据库"
        )
    if os.path.isdir(target):
        raise BuildError(f"目标路径是目录：{target}")
    directory = os.path.dirname(target) or os.curdir
    if not os.path.isdir(directory):
        raise BuildError(f"目标目录不存在：{directory}")
    return target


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


def assert_v2_arm_ids(db) -> list[int]:
    """确认 Unit 表里的臂号确为 V2 的 21~25，不符直接失败。

    只查表结构发现不了这一类错：ROS_VERSION 串成 1 时表结构完全正确，
    但种子数据会写成 32/64/96/128/160。
    """
    arm_ids = [row[0] for row in db.query(models.Unit.Arm_id).order_by(models.Unit.Arm_id).all()]
    if tuple(arm_ids) != V2_ARM_IDS:
        raise BuildError(
            "机械臂编号不符合 V2 约定：期望 {expected}，实际 {actual}；"
            "请检查 ROS_VERSION 是否被运行环境串成 1".format(
                expected=list(V2_ARM_IDS), actual=arm_ids
            )
        )
    return arm_ids


def build_database(db_path: str, force: bool = False) -> dict:
    """在目标同目录的临时文件里建库，成功后再原子替换到目标路径。

    失败时删除临时文件及其 -wal/-shm，目标原库（若存在）保持原样。
    """
    target = validate_target(db_path)
    if os.path.exists(target) and not force:
        raise BuildError(
            f"目标库已存在：{target}\n"
            "如需覆盖请加 --force；本脚本不会自动删除任何已有数据库。"
        )

    directory = os.path.dirname(target) or os.curdir
    try:
        fd, temp_path = tempfile.mkstemp(
            prefix=f".{os.path.basename(target)}.", suffix=".tmp", dir=directory
        )
    except OSError as exc:
        raise BuildError(f"无法在目标目录创建临时库：{exc}") from exc
    os.close(fd)

    engine = None
    try:
        engine = create_engine(_sqlite_url(temp_path), connect_args={"check_same_thread": False})
        table_count = build_schema(engine)
        if table_count != EXPECTED_TABLE_COUNT:
            raise BuildError(
                f"建表数量不符：期望 {EXPECTED_TABLE_COUNT} 张，实际 {table_count} 张"
            )

        SessionLocal = sessionmaker(bind=engine)
        with SessionLocal() as db:
            counts = seed(db)
            assert_v2_arm_ids(db)

        # Windows 上必须先释放 SQLite 文件句柄才能 os.replace
        engine.dispose()
        engine = None

        # 旧库的 -wal/-shm 属于旧文件，替换前先挪走（不是直接删），替换失败可还原
        stashed = _stash_sidecars(target)
        try:
            os.replace(temp_path, target)
        except OSError:
            _restore_sidecars(stashed)
            raise
        temp_path = None
        _drop_sidecars(stashed)
        # 新库若留下边车也一并清掉，保证交付的是一个干净文件
        _remove_sidecars(target)

        return {"path": target, "table_count": table_count, **counts}
    except BuildError:
        raise
    except Exception as exc:
        raise BuildError(f"建库失败：{exc}") from exc
    finally:
        if engine is not None:
            engine.dispose()
        if temp_path is not None:
            try:
                _remove_file(temp_path)
                _remove_sidecars(temp_path)
            except OSError:
                # 临时文件清理失败不应掩盖原始错误
                pass


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成 ROS2 线专用数据库 ros_database_v2.db")
    parser.add_argument("--db", default=DEFAULT_DB, help=f"目标库路径（*_v2.db），默认 {DEFAULT_DB}")
    parser.add_argument("--force", action="store_true", help="目标已存在时覆盖（先建临时库再原子替换）")
    args = parser.parse_args(argv)

    print(f"目标库：{os.path.abspath(args.db)}")
    try:
        result = build_database(args.db, force=args.force)
    except BuildError as exc:
        print(f"建库失败：{exc}", file=sys.stderr)
        return 1

    print(f"建表完成：{result['table_count']} 张（期望 {EXPECTED_TABLE_COUNT}）")
    print(
        "初始数据：管理员 {users} 个（用户名 {admin}）、型号 {types} 个、模块 {modules} 个、"
        "机械臂 {units} 台、传感器 {sensors} 条、急停状态 {safety_rows} 行".format(
            admin=ADMIN_NAME, **result
        )
    )
    if ADMIN_PASSWORD_IS_DEFAULT:
        print("默认管理员已创建，当前使用脚本内默认初始口令；生产部署请用 MES_ADMIN_PASSWORD 覆盖，口令值不回显。")
    else:
        print("默认管理员已创建，初始口令来自 MES_ADMIN_PASSWORD；口令值不回显。")
    print("\n下一步自检（在 mes_web_ros2/ros_mes_hou 下执行）：")
    print(f"  set DATABASE_URL={_sqlite_url(result['path'])}")
    print("  python tools/check_schema_drift.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
