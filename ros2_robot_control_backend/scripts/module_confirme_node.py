#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模块确认节点（V2.0 · ROS2 / rclpy）

逻辑对齐 ROS1 `robot_control_backend/scripts/module_confirme_node.py` 的**简化两段式**版本：

  - 订阅 `/control/module_cmd`（web/gateway 发），`position[0] == 100` 视为确认触发
  - 收到触发后向 `/hardware/module_cmd` 下发 stage `[0]`，进入等待反馈状态
  - 在 `/hardware/module_feedback` 上收到同一 `module_id` 的反馈 → 下发 stage `[1]`，
    并向 `/hardware/module_confirm_success` 回 `position=[100]`
  - 反馈超时（`MODULE_CONFIRM_FEEDBACK_TIMEOUT_S`，默认 5s）→ 向
    `/hardware/module_confirm_failed` 回 `position=[1]`

话题与超时只读 `rob_arm.env`；**不依赖 `robot_control_runtime` 包**
（原 `robot_control_runtime.params.declare_env_parameter / load_environment`
已就地内联为 `load_env_config` + `env_str_param / env_float_param`，
语义保持一致：env 值作参数默认值，仍可用 `--ros-args -p 名字:=值` 覆盖）。
"""

import os
import threading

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
        logger.info(f"✅ module_confirme_node 已从 {env_path} 加载配置")
        return
    raise FileNotFoundError("rob_arm.env 未找到（包 share 与脚本上级目录均不存在）")


def env_str_param(node, name, env_key, default):
    """rob_arm.env 有该键则以其为默认值声明参数；缺键用 default（与运行时包语义一致）"""
    value = os.environ.get(env_key, default)
    node.declare_parameter(name, value)
    return str(node.get_parameter(name).value)


def env_float_param(node, name, env_key, default):
    """浮点参数：env 值优先，解析失败直接抛错（避免静默用错值）"""
    raw = os.environ.get(env_key)
    if raw is None or raw.strip() == '':
        value = float(default)
    else:
        try:
            value = float(raw)
        except ValueError as exc:
            raise ValueError(f"{env_key}={raw!r} 不是合法浮点数") from exc
    node.declare_parameter(name, value)
    return float(node.get_parameter(name).value)


class ModuleConfirmer(Node):
    """Runs the two-stage command and publishes one aggregate result."""

    RESULT_SUCCESS = 100
    RESULT_FAILED = 1
    STATE_IDLE = 0
    STATE_WAIT_FEEDBACK = 1

    def __init__(self) -> None:
        super().__init__("module_confirme_node")
        load_env_config(self.get_logger())

        self._trigger_topic = env_str_param(
            self,
            "module_trigger_topic",
            "ROS_TOPIC_MODULE_CMD",
            "/control/module_cmd",
        )
        self._command_topic = env_str_param(
            self,
            "module_command_topic",
            "ROS_TOPIC_MODULE_COMMAND_OUT",
            "/hardware/module_cmd",
        )
        self._feedback_topic = env_str_param(
            self,
            "module_feedback_topic",
            "ROS_TOPIC_MODULE_FEEDBACK",
            "/hardware/module_feedback",
        )
        self._success_topic = env_str_param(
            self,
            "module_success_topic",
            "ROS_TOPIC_MODULE_CONFIRM_SUCCESS",
            "/hardware/module_confirm_success",
        )
        self._failed_topic = env_str_param(
            self,
            "module_failed_topic",
            "ROS_TOPIC_MODULE_CONFIRM_FAILED",
            "/hardware/web_module_cmd",
        )
        self._feedback_timeout_s = env_float_param(
            self,
            "module_confirm_feedback_timeout_s",
            "MODULE_CONFIRM_FEEDBACK_TIMEOUT_S",
            5.0,
        )
        if self._feedback_timeout_s <= 0.0:
            raise ValueError(
                "module_confirm_feedback_timeout_s must be greater than zero"
            )

        self._lock = threading.Lock()
        self._state = self.STATE_IDLE
        self._pending_module_id: int | None = None
        self._deadline_s = 0.0

        self._command_publisher = self.create_publisher(IntCmd, self._command_topic, 10)
        self._success_publisher = self.create_publisher(IntCmd, self._success_topic, 10)
        self._failed_publisher = self.create_publisher(IntCmd, self._failed_topic, 10)
        self.create_subscription(IntCmd, self._trigger_topic, self._on_trigger, 10)
        self.create_subscription(IntCmd, self._feedback_topic, self._on_feedback, 10)
        self.create_timer(0.05, self._check_timeout)

        self.get_logger().info(
            "Module confirmer ready: "
            f"{self._trigger_topic} -> {self._command_topic}, "
            f"feedback timeout {self._feedback_timeout_s:.2f}s"
        )

    def _now_s(self) -> float:
        return self.get_clock().now().nanoseconds / 1_000_000_000.0

    def _publish_command(self, module_id: int, stage: int) -> None:
        message = IntCmd()
        message.header.stamp = self.get_clock().now().to_msg()
        message.module_id = module_id
        message.device_id = 0
        message.position = [stage]
        self._command_publisher.publish(message)
        self.get_logger().info(f"Module {module_id}: sent stage [{stage}]")

    def _publish_result(self, success: bool, module_id: int) -> None:
        message = IntCmd()
        message.header.stamp = self.get_clock().now().to_msg()
        message.module_id = module_id
        message.device_id = 0
        message.position = [
            self.RESULT_SUCCESS if success else self.RESULT_FAILED
        ]
        publisher = self._success_publisher if success else self._failed_publisher
        publisher.publish(message)

    def _on_trigger(self, message: IntCmd) -> None:
        if not message.position or int(message.position[0]) != 100:
            self.get_logger().warning(
                "Module confirm trigger must use position=[100]; ignored "
                f"{list(message.position)}"
            )
            return

        module_id = int(message.module_id)
        with self._lock:
            if self._state != self.STATE_IDLE:
                self.get_logger().warning(
                    f"Module {self._pending_module_id} confirmation replaced by "
                    f"module {module_id}"
                )
            self._pending_module_id = module_id
            self._deadline_s = self._now_s() + self._feedback_timeout_s
            self._state = self.STATE_WAIT_FEEDBACK
            self._publish_command(module_id, 0)

    def _on_feedback(self, message: IntCmd) -> None:
        with self._lock:
            if self._state != self.STATE_WAIT_FEEDBACK:
                return
            expected_module_id = self._pending_module_id
            if int(message.module_id) != expected_module_id:
                self.get_logger().warning(
                    f"Module confirm ignored feedback from {message.module_id}; "
                    f"waiting for {expected_module_id}",
                    throttle_duration_sec=1.0,
                )
                return

            self._state = self.STATE_IDLE
            self._pending_module_id = None
            self._deadline_s = 0.0
            self._publish_command(expected_module_id, 1)
            self._publish_result(True, expected_module_id)

        self.get_logger().info(
            f"Module {expected_module_id}: feedback matched, confirmation complete"
        )

    def _check_timeout(self) -> None:
        with self._lock:
            if self._state != self.STATE_WAIT_FEEDBACK:
                return
            if self._now_s() < self._deadline_s:
                return
            module_id = self._pending_module_id
            self._state = self.STATE_IDLE
            self._pending_module_id = None
            self._deadline_s = 0.0
            self._publish_result(False, module_id)

        self.get_logger().warning(
            f"Module {module_id}: feedback timed out after "
            f"{self._feedback_timeout_s:.2f}s"
        )


def main(args=None) -> None:
    rclpy.init(args=args)
    node = None
    try:
        node = ModuleConfirmer()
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
