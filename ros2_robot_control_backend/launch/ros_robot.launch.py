#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ROS MES V2 启动文件（ROS2 版）

用法：
    ros2 launch robot_control_backend ros_robot.launch.py

说明（2026-12-11 更新）：
    1. V2 栈已合并进 scripts/，不再有 scripts_me/ 目录；module_confirme_node、
       三轴节点等均已存在于 scripts/，不再「留在 ROS1 目录」。
    2. 本文件按 scripts/ 实际可运行情况拉起节点。以下 5 个节点因依赖
       仓库中尚不存在的 robot_control_runtime 包（params / telemetry），
       启动会 ImportError，暂以注释列出，待该依赖补齐后取消注释：
         module_confirme_node / rotation_node / swing_node /
         telescopic_node / softstop_node
    3. 其余 9 个节点已全部纳入 launch，无需再逐个手动 ros2 run。
       各节点仍从 ../rob_arm.env 读取话题名与参数。
"""

from launch import LaunchDescription
from launch_ros.actions import Node

PACKAGE = "robot_control_backend"


def _node(executable, name):
    return Node(
        package=PACKAGE,
        executable=executable,
        name=name,
        output="screen",
        emulate_tty=True,
    )


def generate_launch_description():
    return LaunchDescription(
        [
            # ---- 感知 / 几何 ----
            _node("data_process_node", "pointcloud_processor_node"),
            _node("calculation_node", "arm_point_selector"),
            _node("kinematics_node", "arm_kinematics"),

            # ---- 时序编排 ----
            _node("control_node", "arm_sequence_controller"),

            # ---- CAN 桥接 / 反馈 ----
            _node("hardware_node", "hardware_node"),
            _node("feedback_node", "feedback_node"),

            # ---- 轴状态聚合（照 ROS1 逻辑：5Hz 状态 + 2Hz 空闲补位）----
            _node("axis_status_aggregator", "axis_status_aggregator"),

            # ---- 传感器 / IMU ----
            _node("sensor_control_node", "pressure_sensor_control_node"),
            _node("sensor_average_calculator_node", "pressure_average_calculator"),
            _node("tuo_luo_yi", "imu_angle_publisher"),

            # ---- 以下节点缺 robot_control_runtime 依赖，补齐后再启用 ----
            # _node("module_confirme_node", "module_confirme_node"),
            # _node("rotation_node", "rotation_simple_node"),
            # _node("swing_node", "swing_simple_node"),
            # _node("telescopic_node", "telescope_simple_node"),
            # _node("softstop_node", "softstop_node"),

            # rosbridge_gateway.py 是后端网关脚本，由后端/独立进程启动，不作为 ROS 节点拉起。
        ]
    )
