#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""急停 / 解除节点（V2.0 · ROS2 / rclpy）

逻辑对齐 ROS1 `robot_control_backend/scripts/softstop_node.py`：

  - 订阅 `/control/softstop`，收到即向 `/arm/cmd_vel` 转发系统级命令 `0x01`（急停）
  - 订阅 `/control/softstop_release`，转发 `0x04`（解除急停）
  - 转发帧 `IntCmd`：`module_id` 原样透传，`device_id=0`（系统级），`position=[命令字]`

话题只读 `rob_arm.env`；**不依赖 `robot_control_runtime` 包**
（原 `robot_control_runtime.params.declare_env_parameter / load_environment`
已就地内联为 `load_env_config` + `env_str_param`，语义保持一致：
env 值作参数默认值，仍可用 `--ros-args -p 名字:=值` 覆盖）。
"""

import os

import rclpy
from ament_index_python.packages import get_package_share_directory
from rclpy.node import Node

from robot_control_backend.msg import IntCmd


def load_env_config(logger):
    """从 rob_arm.env 加载配置：优先包 share，回退源码树上一级目录"""
    candidates = []
    try:
        candidates.append(
            os.path.join(get_package_share_directory('robot_control_backend'), 'rob_arm.env'))
    except Exception:
        pass
    candidates.append(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), '../rob_arm.env'))
    for env_path in candidates:
        if not os.path.exists(env_path):
            continue
        with open(env_path, 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, value = line.split('=', 1)
                    os.environ[key] = value
        logger.info(f"✅ softstop_node 已从 {env_path} 加载配置")
        return
    raise FileNotFoundError("rob_arm.env 未找到（包 share 与脚本上级目录均不存在）")


def env_str_param(node, name, env_key, default):
    """rob_arm.env 有该键则以其为默认值声明参数；缺键用 default（与运行时包语义一致）"""
    value = os.environ.get(env_key, default)
    node.declare_parameter(name, value)
    return str(node.get_parameter(name).value)


class EmergencyStopNode(Node):
    CMD_EMERGENCY_STOP = 0x01
    CMD_RELEASE_STOP = 0x04
    SYSTEM_DEVICE_ID = 0

    def __init__(self) -> None:
        super().__init__("softstop_node")
        load_env_config(self.get_logger())

        output_topic = env_str_param(
            self,
            "arm_command_topic",
            "ROS_TOPIC_ARM_CMD_VEL",
            "/arm/cmd_vel",
        )
        stop_topic = env_str_param(
            self,
            "softstop_topic",
            "ROS_TOPIC_SOFTSTOP",
            "/control/softstop",
        )
        release_topic = env_str_param(
            self,
            "softstop_release_topic",
            "ROS_TOPIC_SOFTSTOP_RELEASE",
            "/control/softstop_release",
        )

        self._command_publisher = self.create_publisher(IntCmd, output_topic, 10)
        self.create_subscription(IntCmd, stop_topic, self._on_stop, 10)
        self.create_subscription(IntCmd, release_topic, self._on_release, 10)
        self.get_logger().info(
            f"Softstop node ready: trigger={stop_topic}, release={release_topic}"
        )

    def _publish_system_command(self, command: int, tag: str, source: IntCmd) -> None:
        output = IntCmd()
        output.header.stamp = self.get_clock().now().to_msg()
        output.module_id = int(source.module_id)
        output.device_id = self.SYSTEM_DEVICE_ID
        output.position = [command]
        self._command_publisher.publish(output)
        self.get_logger().warning(
            f"{tag}: module_id={output.module_id}, device_id=0, "
            f"position=[0x{command:02X}]"
        )

    def _on_stop(self, message: IntCmd) -> None:
        self._publish_system_command(self.CMD_EMERGENCY_STOP, "ESTOP", message)

    def _on_release(self, message: IntCmd) -> None:
        self._publish_system_command(self.CMD_RELEASE_STOP, "RELEASE", message)


def main(args=None) -> None:
    rclpy.init(args=args)
    node = None
    try:
        node = EmergencyStopNode()
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
