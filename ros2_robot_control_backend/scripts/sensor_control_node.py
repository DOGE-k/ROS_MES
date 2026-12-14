#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
压力传感器控制节点 - 独立节点（立即响应版）
订阅话题：/control/sensor_cmd
发布话题：/arm/cmd_vel (IntCmd), /control/pressure_sample_trigger (IntCmd)

功能：接收触发信号后，立即发送压力传感器开关序列（关→0.5s→开）
      并触发5秒数据采集窗口
"""

import rclpy
from rclpy.node import Node
import os
import time
import datetime
import sqlite3
import json
from std_msgs.msg import Header
from robot_control_backend.msg import IntCmd
from ament_index_python.packages import get_package_share_directory

# 数据库路径唯一解析：scripts/db_path.py（与 CWD / colcon install 位置无关）
import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db_path import resolve_db_path  # noqa: E402  （须在 sys.path 注入之后导入）


def load_env_config():
    """从 .env 文件加载配置"""
    package_share_dir = get_package_share_directory('robot_control_backend')
    env_path = os.path.join(package_share_dir, 'rob_arm.env')

    if os.path.exists(env_path):
        with open(env_path, 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#'):
                    key, value = line.split('=', 1)
                    os.environ[key] = value
        print("✅ 已从 rob_arm.env 加载配置")


# ====================== 数据库：强制建表，绝对成功 ======================
def setup_database(logger):
    db_path = resolve_db_path(logger)
    if hasattr(logger, "info"):
        logger.info(f"🗄️ 数据库: {db_path}")

    conn = sqlite3.connect(db_path, check_same_thread=False)
    cursor = conn.cursor()

    # 🚨 核心：强制关闭外键约束，防止旧 Sensors 表没有 21~25 数据导致插入失败
    cursor.execute("PRAGMA foreign_keys = OFF;")

    # 严格按照真实的 ros_database.db 结构建表
    cursor.execute("""
                   CREATE TABLE IF NOT EXISTS sensor_log
                   (
                       Createtime
                       DATETIME
                       NOT
                       NULL,
                       creater_id
                       INTEGER
                       NOT
                       NULL,
                       Work_ID
                       INTEGER
                       NOT
                       NULL,
                       sensor_ID
                       INTEGER
                       NOT
                       NULL,
                       isread
                       INTEGER
                       NOT
                       NULL,
                       data
                       TEXT
                       NOT
                       NULL,
                       del_flag
                       BOOL
                       DEFAULT
                       false,
                       Notes
                       TEXT,
                       PRIMARY
                       KEY
                   (
                       Createtime,
                       sensor_ID
                   )
                       );
                   """)
    cursor.execute("""
                   CREATE INDEX IF NOT EXISTS idx_sensor_logs ON sensor_log (sensor_ID, Createtime);
                   """)
    conn.commit()
    logger.info("✅ 数据库表 sensor_log 已创建/已存在")
    return conn


# ====================== 写入数据库 ======================
def log_sensor_state(conn, sensor_id, state, action_desc, logger):
    try:
        cursor = conn.cursor()
        data_json = json.dumps({"state": state}, ensure_ascii=False)
        
        now_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")
        
        cursor.execute("""
            INSERT INTO sensor_log (Createtime, creater_id, Work_ID, sensor_ID, isread, data, del_flag, Notes)
            VALUES (?, 1, 1, ?, 2, ?, 0, ?)
        """, (now_time, sensor_id, data_json, action_desc))
        conn.commit()
        logger.info(f"✅ 数据库写入成功：sensor_ID={sensor_id}, state={state}")
    except Exception as e:
        logger.error(f"❌ 数据库写入失败：{e}")


class PressureSensorControlNode(Node):
    def __init__(self):
        super().__init__("pressure_sensor_control_node")
        load_env_config()

        # 配置参数（v2规范：臂级报文 AXIS 为 21~25）
        self.ARM_ID = int(os.environ.get('ARM_ID', '1'))
        self.AXIS_SENSOR = 20 + self.ARM_ID
        self.SAMPLE_WINDOW = float(os.environ.get('PRESSURE_SAMPLE_WINDOW', '5.0'))

        TOPIC_ARM_CMD_VEL = os.environ.get('ROS_TOPIC_ARM_CMD_VEL', '/arm/cmd_vel')
        TOPIC_SENSOR_CMD = os.environ.get('ROS_TOPIC_SENSOR_CMD', '/control/sensor_cmd')
        TOPIC_SAMPLE_TRIGGER = os.environ.get('ROS_TOPIC_PRESSURE_SAMPLE_TRIGGER', '/control/pressure_sample_trigger')

        self.get_logger().info(f"压力传感器控制节点已启动（立即响应模式）")
        self.get_logger().info(f"📥 订阅触发话题: {TOPIC_SENSOR_CMD}")
        self.get_logger().info(f"📤 发布指令话题: {TOPIC_ARM_CMD_VEL}")
        self.get_logger().info(f"📤 发布采集触发话题: {TOPIC_SAMPLE_TRIGGER}")

        self.pub_sensor_cmd = self.create_publisher(IntCmd, TOPIC_ARM_CMD_VEL, 10)
        self.pub_sample_trigger = self.create_publisher(IntCmd, TOPIC_SAMPLE_TRIGGER, 10)
        self.create_subscription(IntCmd, TOPIC_SENSOR_CMD, self.trigger_callback, 10)

        self.db_conn = setup_database(self.get_logger())

        self.timer_0_5s = None
        self.target_seg_id = None

    def trigger_callback(self, msg):
        """收到触发信号 → 立即发送压力传感器开关序列"""
        self.target_seg_id = msg.module_id
        self.get_logger().info(f"📡 收到传感器触发指令，seg={self.target_seg_id}，立即执行")
        self.send_sensor_sequence(self.target_seg_id)

    def send_sensor_sequence(self, seg_id):
        """发送压力传感器开关序列（2帧，间隔0.5秒）并触发数据采集"""
        self.get_logger().info("🔌 发送压力传感器指令序列")

        cmd1 = IntCmd()
        cmd1.header = Header()
        cmd1.header.stamp = self.get_clock().now().to_msg()
        cmd1.module_id = seg_id
        cmd1.device_id = self.AXIS_SENSOR
        cmd1.position = [0]
        self.pub_sensor_cmd.publish(cmd1)
        log_sensor_state(self.db_conn, self.AXIS_SENSOR, 0, "关闭压力传感器", self.get_logger())
        self.get_logger().info(f"压力传感器指令1: seg={seg_id}, axis={self.AXIS_SENSOR}, pos=0")

        if self.timer_0_5s is not None:
            self.timer_0_5s.cancel()
        self.timer_0_5s = self.create_timer(0.5, self.send_second_frame_callback)

    def send_second_frame_callback(self):
        """0.5秒定时器回调，发送第2帧并触发数据采集"""
        if self.timer_0_5s is not None:
            self.timer_0_5s.cancel()
            self.timer_0_5s = None

        seg_id = self.target_seg_id

        cmd2 = IntCmd()
        cmd2.header = Header()
        cmd2.header.stamp = self.get_clock().now().to_msg()
        cmd2.module_id = seg_id
        cmd2.device_id = self.AXIS_SENSOR
        cmd2.position = [1]
        self.pub_sensor_cmd.publish(cmd2)
        log_sensor_state(self.db_conn, self.AXIS_SENSOR, 1, "打开压力传感器", self.get_logger())
        self.get_logger().info(f"压力传感器指令2: seg={seg_id}, axis={self.AXIS_SENSOR}, pos=1")

        self.get_logger().info("✅ 压力传感器指令序列发送完成")

        trigger_msg = IntCmd()
        trigger_msg.header = Header()
        trigger_msg.header.stamp = self.get_clock().now().to_msg()
        trigger_msg.module_id = seg_id
        trigger_msg.device_id = self.AXIS_SENSOR
        trigger_msg.position = [1]
        self.pub_sample_trigger.publish(trigger_msg)
        self.get_logger().info(f"📡 已发送采集触发信号，开始采集 {self.SAMPLE_WINDOW} 秒数据")

    def shutdown_hook(self):
        self.db_conn.close()
        self.get_logger().info("✅ 数据库连接已关闭")


def main(args=None):
    rclpy.init(args=args)
    node = PressureSensorControlNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.shutdown_hook()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
