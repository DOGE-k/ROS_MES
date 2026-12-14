# app/core/config.py
import os
import sys
from typing import List

from dotenv import load_dotenv


def _running_under_tests() -> bool:
    """判断当前进程是否是测试运行。

    测试必须自包含：不读 .env，只用代码默认值。否则本目录的 .env 把
    ROS_VERSION 设成 2、把 ROS_MODULE_SEG_MAP 设成 {} 之后，原本按 ROS1
    默认值编写的用例会成片失败——测试结果就取决于"本机有没有 .env"，
    这是不该有的耦合。
    """
    if os.getenv("MES_TESTING", "") in ("1", "true", "True", "yes"):
        return True
    argv = " ".join(sys.argv).lower()
    return "unittest" in argv or "pytest" in argv


# ROS2 线：运行期读 .env（含 ROS_VERSION=2 等差异项），测试期跳过。
if not _running_under_tests():
    load_dotenv()


def _find_project_root(start_dir: str) -> str:
    """从 start_dir 逐级向上查找仓库根目录。

    判定标记与 ROS 侧 ros2_robot_control_backend/scripts/db_path.py 对齐：
    ros2_robot_control_backend、mes_web_ros2、sqlite_create_ros2.py、
    robot_control_backend、.git。使用 os.path.exists，可同时识别目录、
    普通文件和 worktree 的 .git 文件。全部未命中时回退到 start_dir 向上两级
    （mes_web_ros2/ros_mes_hou → 仓库根），绝不退回到盘符根。
    """
    markers = (
        "ros2_robot_control_backend",
        "mes_web_ros2",
        "sqlite_create_ros2.py",
        "robot_control_backend",
        ".git",
    )
    current = os.path.abspath(start_dir)
    while True:
        if any(os.path.exists(os.path.join(current, marker)) for marker in markers):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return os.path.abspath(os.path.join(start_dir, "..", ".."))
        current = parent


class Settings:
    PROJECT_NAME: str = "ROS MES Backend"
    API_STR: str = os.getenv("API_STR", "/api")
    # 后端根目录（ros_mes_hou）：config.py 位于 app/core/ 下，向上 3 级
    BACKEND_ROOT: str = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    # 仓库根目录：向上自动查找，也可用环境变量 PROJECT_ROOT 直接指定
    PROJECT_ROOT: str = os.getenv("PROJECT_ROOT") or _find_project_root(BACKEND_ROOT)

    # 图纸离线预演的本地参数，不读取 ROS 配置或连接设置。
    PREVIEW_MODULE_SIZE_X_CM: float = float(os.getenv("PREVIEW_MODULE_SIZE_X_CM", "10.0"))
    PREVIEW_MODULE_SIZE_Y_CM: float = float(os.getenv("PREVIEW_MODULE_SIZE_Y_CM", "50.0"))
    PREVIEW_ARM_TIP_ZERO_CM: float = float(os.getenv("PREVIEW_ARM_TIP_ZERO_CM", "10.0"))
    PREVIEW_WORKPIECE_CLEARANCE_CM: float = float(os.getenv("PREVIEW_WORKPIECE_CLEARANCE_CM", "1.0"))
    PREVIEW_ROTATION_MIN_DEG: float = float(os.getenv("PREVIEW_ROTATION_MIN_DEG", "-180.0"))
    PREVIEW_ROTATION_MAX_DEG: float = float(os.getenv("PREVIEW_ROTATION_MAX_DEG", "180.0"))
    PREVIEW_SWING_MIN_DEG: float = float(os.getenv("PREVIEW_SWING_MIN_DEG", "-20.0"))
    PREVIEW_MAX_SWING_DEG: float = float(os.getenv("PREVIEW_MAX_SWING_DEG", "20.0"))
    PREVIEW_TELESCOPIC_MIN_MM: float = float(os.getenv("PREVIEW_TELESCOPIC_MIN_MM", "-20.0"))
    PREVIEW_TELESCOPIC_MAX_MM: float = float(os.getenv("PREVIEW_TELESCOPIC_MAX_MM", "20.0"))
    PREVIEW_MAX_RENDER_POINTS: int = int(os.getenv("PREVIEW_MAX_RENDER_POINTS", "30000"))

    # 数据库文件位于仓库根目录。
    # ROS2 线独立库 ros_database_v2.db，绝不与 ROS1 线的 ros_database.db 共用。
    # 用绝对路径，避免从不同工作目录启动时 SQLite 把库建到别处。
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL", f"sqlite:///{os.path.join(PROJECT_ROOT, 'ros_database_v2.db')}"
    )
    # ROS2 端脚本目录（ros2_robot_control_backend/scripts），供按需拉起底层脚本；
    # 换位置时用环境变量 ROS_SCRIPTS_DIR 覆盖即可
    ROS_SCRIPTS_DIR: str = os.getenv(
        "ROS_SCRIPTS_DIR", os.path.join(PROJECT_ROOT, "ros2_robot_control_backend", "scripts")
    )
    # rosbridge WebSocket 地址（ROS1/ROS2 通用；ROS_VERSION 环境变量见 app/ros/profile.py）
    ROSBRIDGE_URL: str = os.getenv("ROSBRIDGE_URL", "ws://localhost:9010")
    # 模块确认会话式握手的回执等待上限。
    # ROS 端 V2.1：等宣告窗口 30s（含操作员上电）+ 确认重试，后端必须 ≥35s，否则必然 502
    MODULE_CONFIRM_ACK_WAIT_S: float = float(os.getenv("ROS_MODULE_CONFIRM_ACK_WAIT_S", "35.0"))
    # 业务 module_id 到 ROS 下位机 SEG(0~14) 的显式映射。
    # 不允许根据业务模块号猜 SEG；部署时请按现场模块表覆盖此 JSON。
    ROS_MODULE_SEG_MAP: str = os.getenv("ROS_MODULE_SEG_MAP", '{"17": 0}')
    BACKEND_CORS_ORIGINS: List[str] = [
        origin.strip()
        for origin in os.getenv("BACKEND_CORS_ORIGINS", "*").split(",")
        if origin.strip()
    ]


settings = Settings()
