#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
反馈节点 - 硬件反馈数据分发与汇总发布
"""

import os

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.logging import get_logger
from rclpy.qos import QoSProfile, ReliabilityPolicy
from std_msgs.msg import Header

from robot_control_backend.msg import (
    RotationCmd,
    SwingCmd,
    TelescopicCmd,
    SensorCmd,
    Feedback,
    IntCmd,
)


def load_env_config(logger):
    env_path = os.path.join(os.path.dirname(__file__), '../rob_arm.env')
    if os.path.exists(env_path):
        with open(env_path, 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, value = line.split('=', 1)
                    os.environ[key] = value
        logger.info("✅ feedback_node 已从 rob_arm.env 加载配置")


class FeedbackNode(Node):
    def __init__(self):
        super().__init__("feedback_node")
        load_env_config(self.get_logger())
        
        # hardware_node 已将位置反馈从 0.01°/0.01mm 换算为度/mm；本节点只做话题分发。
        # V2：module_id 不做静态配置，全部从接收消息透传（上行源自 CAN 帧 SEG 位域）

        # ---------- 话题（只读 rob_arm.env，无硬编码默认值）----------
        topic_arm_cmd = os.environ['ROS_TOPIC_ARM_CMD_VEL']
        topic_rot_fb = os.environ['ROS_TOPIC_ROTATION_FEEDBACK']
        topic_sw_fb = os.environ['ROS_TOPIC_SWING_FEEDBACK']
        topic_tel_fb = os.environ['ROS_TOPIC_TELESCOPE_FEEDBACK']
        topic_sensor_fb = os.environ['ROS_TOPIC_SENSOR_FEEDBACK']
        topic_sensor_raw = os.environ['ROS_TOPIC_SENSOR_RAW']
        topic_rot_out = os.environ['ROS_TOPIC_ROTATION_OUTPUT']
        topic_sw_out = os.environ['ROS_TOPIC_SWING_OUTPUT']
        topic_tel_out = os.environ['ROS_TOPIC_TELESCOPE_OUTPUT']
        topic_all_feedback = os.environ['ROS_TOPIC_ALL_FEEDBACK']

        # ---------- QOS配置 ---------- #
        qos = QoSProfile(depth = 10, reliability=ReliabilityPolicy.RELIABLE)
        feedback_qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT)

        self.pub_arm_cmd = self.create_publisher(IntCmd, topic_arm_cmd, qos)
        self.pub_rot_fb = self.create_publisher(RotationCmd, topic_rot_fb, qos)
        self.pub_sw_fb = self.create_publisher(SwingCmd, topic_sw_fb, qos)
        self.pub_tel_fb = self.create_publisher(TelescopicCmd, topic_tel_fb, qos)
        # 保留压力瞬时值发布接口；同名话题的接收回调仅转发到 sensor_feedback。
        self.pub_sensor_raw = self.create_publisher(SensorCmd, topic_sensor_raw, qos)
        self.pub_sensor_fb = self.create_publisher(SensorCmd, topic_sensor_fb, qos)

        self.create_subscription(Feedback, topic_all_feedback, self._cb_all_feedback, feedback_qos)
        # hardware_node 已完成压力 ID 和单位换算；这里接收 31~35 的 N 值并转发。
        self.create_subscription(SensorCmd, topic_sensor_raw, self._cb_pressure_raw, qos)

        self.create_subscription(IntCmd, topic_rot_out, self._cb_forward ,qos)
        self.create_subscription(IntCmd, topic_sw_out, self._cb_forward ,qos)
        self.create_subscription(IntCmd, topic_tel_out, self._cb_forward ,qos)

        self.get_logger().info("✅ 反馈节点 V2 启动（反馈数据分发与汇总发布）")

    # ====================== 统一反馈按设备 ID 分发 ======================
    def _cb_all_feedback(self, msg):
        device_id = msg.device_id
        if 1 <= device_id <= 15 and not msg.position:
            return
        if device_id in (1, 4, 7, 10, 13):
            self._cb_rotation_raw(msg)
        elif device_id in (2, 5, 8, 11, 14):
            self._cb_swing_raw(msg)
        elif device_id in (3, 6, 9, 12, 15):
            self._cb_telescopic_raw(msg)

    # ====================== 位置反馈话题分发（hardware_node 已换算单位）======================
    def _cb_rotation_raw(self, msg):
        angle = float(msg.position[0])
        m = RotationCmd(header=Header(stamp=self.get_clock().now().to_msg()),
                        module_id=msg.module_id, device_id=msg.device_id, position=[angle])
        self.pub_rot_fb.publish(m)

    def _cb_swing_raw(self, msg):
        angle = float(msg.position[0])
        m = SwingCmd(header=Header(stamp=self.get_clock().now().to_msg()),
                     module_id=msg.module_id, device_id=msg.device_id, position=[angle])
        self.pub_sw_fb.publish(m)

    def _cb_telescopic_raw(self, msg):
        """伸缩轴位置由 hardware_node 转为 mm；此处保留数值并转发。"""
        length_mm = float(msg.position[0])
        m = TelescopicCmd(header=Header(stamp=self.get_clock().now().to_msg()),
                          module_id=msg.module_id, device_id=msg.device_id, position=[length_mm])
        self.pub_tel_fb.publish(m)

    def _cb_pressure_raw(self, msg):
        """将 hardware_node 已转换的压力瞬时值分发到 sensor_feedback。"""
        if not (31 <= msg.device_id <= 35):
            return
        pressure_n = msg.position[0] if msg.position else 0.0
        m = SensorCmd(header=Header(stamp=self.get_clock().now().to_msg()), id=msg.id,
                      module_id=msg.module_id, device_id=msg.device_id, position=[pressure_n])
        self.pub_sensor_fb.publish(m)

    # ====================== 指令汇聚转发 ======================
    def _cb_forward(self, msg):
        self.pub_arm_cmd.publish(msg)


if __name__ == "__main__":
    rclpy.init()
    node = None
    logger = get_logger("feedback")
    try:
        node = FeedbackNode()
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        logger.info("❌ 反馈节点已停止")
    except Exception as e:
        logger.error("❌ 反馈节点异常: %s" % str(e))
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
