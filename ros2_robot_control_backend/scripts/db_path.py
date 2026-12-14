#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据库路径唯一解析（ROS 端唯一口径：<仓库根>/ros_database_v2.db）

背景（2026-12-14 整改）：
    改造前 9 个节点各写一套解析，同一次 launch 会落到不同文件：
      A 组 calculation/data_process/kinematics
          repo_root = dirname(__file__)/../.. + DB_PATH
          → 源码跑落到仓库根；colcon install 后 dirname 变成 install/lib/<pkg>，
            ../.. = install/，库落到 install/ros_database_v2.db（重建 install 即清零）
      B/C 组 hardware/三轴/sensor_control/tuo_luo_yi
          把相对 DB_PATH 原样交给 sqlite3.connect → 相对进程 CWD
          （ros2 launch 时通常是工作空间根，于是又落一个文件）
    现在全部改成调用本模块的 resolve_db_path()：落点只由 DB_PATH 决定，
    与 CWD、是否 colcon install、install 目录在哪都无关。

解析规则（优先级从高到低）：
    1) DB_PATH 为绝对路径（~ 会先展开）→ 直接用；父目录不存在则告警并回退
    2) DB_PATH 为相对路径 → 相对「仓库根」，绝不相对 CWD
    3) 未设置 DB_PATH → ros_database_v2.db（相对仓库根）

仓库根判定：
    1) 环境变量 PROJECT_ROOT（最高优先级，部署时可显式指定）
    2) 从本文件所在目录逐级向上，命中以下任一标记的目录即仓库根：
       sqlite_create_ros2.py / sqlite_create.py / ros2_robot_control_backend / mes_web_ros2
       （colcon install 后从 install/lib/robot_control_backend/ 向上仍能回到仓库根）
    3) 都找不到 → 回退 dirname(__file__)/../..（与改造前 A 组行为一致，仅兜底）

自检：
    python3 db_path.py          # 打印当前解析结果与判定依据
"""

import os
import sys

DEFAULT_DB_NAME = "ros_database_v2.db"  # 设计文档 V2.0 §6.1：ROS2 线专属库名

# 仓库根标记：这些文件/目录只存在于 ROS_MES 仓库根
_REPO_MARKERS = (
    "sqlite_create_ros2.py",
    "sqlite_create.py",
    "ros2_robot_control_backend",
    "mes_web_ros2",
)


def _warn(logger, msg):
    """有 rclpy logger 就走它，没有就写 stderr（本模块不依赖 rclpy）"""
    if logger is not None and hasattr(logger, "warning"):
        logger.warning(msg)
    else:
        print(f"[db_path] {msg}", file=sys.stderr)


def repo_root(logger=None):
    """定位 ROS_MES 仓库根目录（绝对路径）"""
    env_root = os.environ.get("PROJECT_ROOT") or ""
    if env_root:
        if os.path.isdir(env_root):
            return os.path.abspath(env_root)
        _warn(logger, f"⚠️ PROJECT_ROOT={env_root} 不是目录，忽略该环境变量")

    cur = os.path.dirname(os.path.abspath(__file__))
    while True:
        for marker in _REPO_MARKERS:
            if os.path.exists(os.path.join(cur, marker)):
                return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent

    fallback = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    _warn(logger,
          f"⚠️ 未能识别仓库根（未找到 {'/'.join(_REPO_MARKERS)}），回退 {fallback}；"
          "建议在 rob_arm.env 里给 DB_PATH 写绝对路径")
    return fallback


def resolve_db_path(logger=None):
    """解析出唯一的数据库绝对路径（所有节点必须用这一个函数）"""
    raw = (os.environ.get("DB_PATH") or "").strip() or DEFAULT_DB_NAME
    raw = os.path.expanduser(raw)

    if os.path.isabs(raw):
        parent = os.path.dirname(raw)
        if os.path.isdir(parent):
            return raw
        _warn(logger, f"⚠️ DB_PATH 的上级目录不存在：{parent}，回退到仓库根 / {DEFAULT_DB_NAME}")
        return os.path.join(repo_root(logger), DEFAULT_DB_NAME)

    return os.path.join(repo_root(logger), raw)


if __name__ == "__main__":
    root = repo_root()
    path = resolve_db_path()
    print(f"仓库根      : {root}")
    print(f"DB_PATH 原值: {os.environ.get('DB_PATH', '<未设置>')}")
    print(f"解析结果    : {path}")
    print(f"数据库存在  : {os.path.exists(path)}")
