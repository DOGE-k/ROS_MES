#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
压力传感器平均值计算节点
- 订阅压力传感器原始数据中转话题
- 订阅采集触发话题，收到触发后采集5秒数据计算平均值
- 发布平均值到传感器反馈话题（供前端使用）
"""
import rclpy
from rclpy.node import Node
import os
import numpy as np
from std_msgs.msg import Header
from robot_control_backend.msg import SensorCmd, IntCmd
from ament_index_python.packages import get_package_share_directory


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


class PressureAverageCalculator(Node):
    def __init__(self):
        super().__init__('pressure_average_calculator')
        load_env_config()

        self.SAMPLE_WINDOW = float(os.environ.get('PRESSURE_SAMPLE_WINDOW', '5.0'))
        self.WINDOW_SIZE = int(os.environ.get('PRESSURE_WINDOW_SIZE', '50'))

        TOPIC_SENSOR_RAW = os.environ.get('ROS_TOPIC_SENSOR_RAW', '/hardware/sensor_raw')
        TOPIC_SENSOR_AVG = os.environ.get('ROS_TOPIC_SENSOR_AVG', '/hardware/sensor_feedback')
        TOPIC_SAMPLE_TRIGGER = os.environ.get('ROS_TOPIC_PRESSURE_SAMPLE_TRIGGER', '/control/pressure_sample_trigger')

        self.data_buffer = []
        self.is_collecting = False
        self.current_module_id = None
        self.current_axis = None
        self.window_timer = None  # 🚨 核心修复：独立的时间窗口定时器

        self.sensor_sub = self.create_subscription(SensorCmd, TOPIC_SENSOR_RAW, self.sensor_callback, 10)
        self.trigger_sub = self.create_subscription(IntCmd, TOPIC_SAMPLE_TRIGGER, self.trigger_callback, 10)
        self.avg_pub = self.create_publisher(SensorCmd, TOPIC_SENSOR_AVG, 10)

        self.get_logger().info("🧮 压力传感器平均值计算节点已启动")
        self.get_logger().info(f"⏱️ 采集窗口: {self.SAMPLE_WINDOW}秒")

    def trigger_callback(self, msg):
        """采集触发回调函数"""
        self.get_logger().info(f"📡 收到采集触发信号，module_id={msg.module_id}, axis={msg.device_id}")

        self.data_buffer = []
        self.is_collecting = True
        self.current_module_id = msg.module_id
        self.current_axis = msg.device_id

        # 如果之前有正在跑的定时器，先取消
        if self.window_timer is not None:
            self.window_timer.cancel()
            
        # 🚨 核心修复：直接开启一个 5 秒的一次性定时器，时间一到直接结算
        self.window_timer = self.create_timer(self.SAMPLE_WINDOW, self.calculate_and_publish_average)
        self.get_logger().info(f"⏱️ 开始 {self.SAMPLE_WINDOW} 秒倒计时...")

    def sensor_callback(self, msg):
        """传感器数据回调函数（只负责无脑塞数据）"""
        if self.is_collecting and len(msg.position) > 0:
            self.data_buffer.append(msg.position[0])
            # 维持 50 点滑动窗口大小
            if len(self.data_buffer) > self.WINDOW_SIZE:
                self.data_buffer.pop(0)

    def calculate_and_publish_average(self):
        """时间一到，立刻计算并发布"""
        # 必须先取消定时器，防止它循环触发
        if self.window_timer is not None:
            self.window_timer.cancel()
            self.window_timer = None
            
        self.is_collecting = False

        if not self.data_buffer:
            self.get_logger().warn("⚠️ 没有采集到数据，无法计算平均值")
            return

        average_value = float(np.mean(self.data_buffer))

        avg_msg = SensorCmd()
        avg_msg.header = Header()
        avg_msg.header.stamp = self.get_clock().now().to_msg()
        avg_msg.header.frame_id = "pressure_avg"
        
        avg_msg.module_id = self.current_module_id
        avg_msg.device_id = self.current_axis
        avg_msg.position = [average_value]

        self.avg_pub.publish(avg_msg)

        self.get_logger().info(
            f"✅ 已发布压力传感器平均值: {average_value:.2f} N (采集了 {len(self.data_buffer)} 个数据点)"
        )
        
        self.data_buffer = []


def main(args=None):
    rclpy.init(args=args)
    calculator = PressureAverageCalculator()
    try:
        rclpy.spin(calculator)
    except KeyboardInterrupt:
        pass
    finally:
        calculator.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
