#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
反馈节点 - 硬件反馈解析与指令转发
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
        
        # V2：位置量为绝对角度（0.01°），不再需要编码器换算系数
        self.angle_scale = 0.01              # 0.01° → 度
        # 电机3 为直线位移轴：CAN 位置字段单位为 0.01mm
        self.telescopic_scale = 0.01         # 0.01mm → mm
        self.g_to_n = float(os.environ['PRESSURE_G_TO_N'])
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
        self.pub_sensor_raw = self.create_publisher(SensorCmd, topic_sensor_raw, qos)
        self.pub_sensor_fb = self.create_publisher(SensorCmd, topic_sensor_fb, qos)

        self.create_subscription(Feedback, topic_all_feedback, self._cb_all_feedback, feedback_qos)

        self.create_subscription(IntCmd, topic_rot_out, self._cb_forward ,qos)
        self.create_subscription(IntCmd, topic_sw_out, self._cb_forward ,qos)
        self.create_subscription(IntCmd, topic_tel_out, self._cb_forward ,qos)

        self.get_logger().info("✅ 反馈节点 V2 启动（0.01°→° 角度换算 + 指令汇聚）")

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
        elif 21 <= device_id <= 25:
            self._cb_pressure_raw(msg)

    # ====================== 角度 0.01° → 度 ======================
    def _cb_rotation_raw(self, msg):
        angle = int(msg.position[0]) * self.angle_scale
        m = RotationCmd(header=Header(stamp=self.get_clock().now().to_msg()),
                        module_id=msg.module_id, device_id=msg.device_id, position=[angle])
        self.pub_rot_fb.publish(m)

    def _cb_swing_raw(self, msg):
        angle = int(msg.position[0]) * self.angle_scale
        m = SwingCmd(header=Header(stamp=self.get_clock().now().to_msg()),
                     module_id=msg.module_id, device_id=msg.device_id, position=[angle])
        self.pub_sw_fb.publish(m)

    def _cb_telescopic_raw(self, msg):
        """伸缩轴是直线位移轴：CAN 位置字段单位为 0.01mm，换算为 mm 后发布"""
        length_mm = int(msg.position[0]) * self.telescopic_scale
        m = TelescopicCmd(header=Header(stamp=self.get_clock().now().to_msg()),
                          module_id=msg.module_id, device_id=msg.device_id, position=[length_mm])
        self.pub_tel_fb.publish(m)

    def _cb_pressure_raw(self, msg):
        """压力 PressureRaw → N（PressureRaw 单位由嵌入式侧标定，此处按克→牛换算）"""
        raw = msg.position[0] if msg.position else 0.0
        newton = raw / 1000.0 * self.g_to_n
        for pub in (self.pub_sensor_raw, self.pub_sensor_fb):
            m = SensorCmd(header=Header(stamp=self.get_clock().now().to_msg()), id=0,
                          module_id=msg.module_id, device_id=msg.device_id, position=[newton])
            pub.publish(m)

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