#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ROS MES V2 启动文件（ROS2 版）

用法：
    ros2 launch robot_control_backend ros_robot.launch.py

说明（2026-12-14 更新）：
    1. V2 栈已合并进 scripts/，不再有 scripts_me/ 目录。
    2. 三轴节点（rotation / swing / telescopic）已按设计文档 v2.0 §5.4 改造：
       去掉对 robot_control_runtime 的依赖，话题/限位只读 rob_arm.env，
       超位发 CmdAck、支持 /control/axis_zero 校零、归档写 V2 表 Sensor_logs，
       因此**已纳入 launch**（共 13 个节点）。
    3. module_confirme_node / softstop_node 的 robot_control_runtime 依赖已就地内联
       （load_env_config + env_str_param/env_float_param，env 值作参数默认值，
       仍可用 -p 覆盖），**已纳入 launch**（合计 15 个节点）。
    4. 各节点均从 rob_arm.env 读取话题名与参数。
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

            # ---- 执行层三轴（V2.0 改造后已可独立启动：无 robot_control_runtime 依赖）----
            _node("rotation_node", "rotation_simple_node"),
            _node("swing_node", "swing_simple_node"),
            _node("telescopic_node", "telescope_simple_node"),

            # ---- 模块确认 / 急停（runtime 依赖已内联，无外部包依赖）----
            _node("module_confirme_node", "module_confirme_node"),
            _node("softstop_node", "softstop_node"),

            # rosbridge_gateway.py 是后端网关脚本，由后端/独立进程启动，不作为 ROS 节点拉起。
        ]
    )
