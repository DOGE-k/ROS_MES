#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
IMU 角度 + 末端坐标发布节点（正运动学，不漂移）
订阅：/hardware/gyroscope_feedback (GyroFeedback)
发布：/hardware/imu_angles (tuo_luo_yi)
"""

import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
import os
import math
import numpy as np
import sqlite3
import json
import datetime
from std_msgs.msg import Header
from robot_control_backend.msg import GyroFeedback, TuoLuoYi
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


class ImuAnglePublisher(Node):
    def __init__(self):
        super().__init__('imu_angle_publisher')
        load_env_config()

        self.INITIAL_ROLL = float(os.environ.get('IMU_INITIAL_ROLL', '0.0'))
        self.INITIAL_PITCH = float(os.environ.get('IMU_INITIAL_PITCH', '0.0'))
        self.INITIAL_YAW = float(os.environ.get('IMU_INITIAL_YAW', '0.0'))
        self.GRAVITY = float(os.environ.get('IMU_GRAVITY', '9.81'))
        self.ACCEL_UNIT_IS_G = os.environ.get('IMU_ACCEL_UNIT_IS_G', 'False').lower() == 'true'
        self.KP = float(os.environ.get('IMU_KP', '0.5'))
        self.KI = float(os.environ.get('IMU_KI', '0.05'))
        self.ACC_TRUST_THRESH = float(os.environ.get('IMU_ACC_TRUST_THRESH', '1.0'))
        self.BASE_X = float(os.environ.get('IMU_BASE_X', '0.0'))
        self.BASE_Y = float(os.environ.get('IMU_BASE_Y', '0.0'))
        self.BASE_Z = float(os.environ.get('IMU_BASE_Z', '0.0'))
        self.SWING_CENTER_HEIGHT = float(os.environ.get('IMU_SWING_CENTER_HEIGHT', '30.0'))
        self.TELESCOPIC_LENGTH = float(os.environ.get('IMU_TELESCOPIC_LENGTH', '50.0'))

        self.TOPIC_GYROSCOPE_FEEDBACK = os.environ.get('ROS_TOPIC_GYROSCOPE_FEEDBACK', '/hardware/gyroscope_feedback')
        self.TOPIC_IMU_ANGLES = os.environ.get('ROS_TOPIC_IMU_ANGLES', '/hardware/imu_angles')

        self.states = {}

        # 高频传感器数据保留 Best Effort
        self.create_subscription(GyroFeedback, self.TOPIC_GYROSCOPE_FEEDBACK, self.imu_callback, qos_profile_sensor_data)
        self.angle_pub = self.create_publisher(TuoLuoYi, self.TOPIC_IMU_ANGLES, 10)

        db_path = resolve_db_path(self.get_logger())
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self._create_table()
        self.get_logger().info(f"✅ IMU节点数据库已连接：{db_path}")

        self.get_logger().info("IMU 角度+坐标节点启动 (正运动学)")

    def _create_table(self):
        self.conn.execute("PRAGMA foreign_keys = OFF;")
        self.conn.execute("""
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
                              )
                          """)
        self.conn.execute("""
                          CREATE INDEX IF NOT EXISTS idx_sensor_logs ON sensor_log (sensor_ID, Createtime);
                          """)
        self.conn.commit()

    def _save_record(self, module_id, device_id, arm_id, swing, rotation, x, y, z):
        data_dict = {
            "swing_angle": round(swing, 2),
            "rotation_angle": round(rotation, 2),
            "x": round(x, 2),
            "y": round(y, 2),
            "z": round(z, 2)
        }
        data_json = json.dumps(data_dict, ensure_ascii=False)

        now_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")

        try:
            self.conn.execute("""
                              INSERT INTO sensor_log
                              (Createtime, creater_id, Work_ID, sensor_ID, isread, data, del_flag, Notes)
                              VALUES (?, 1, 1, ?, 1, ?, 0, ?)
                              """, (now_time, device_id, data_json, "IMU解算的摆动角/旋转角及末端坐标"))
            self.conn.commit()
        except Exception as e:
            self.get_logger().error(f"数据库写入失败: {e}")

    def shutdown_hook(self):
        self.conn.close()
        self.get_logger().info("✅ IMU节点数据库连接已关闭")

    def _get_arm_id(self, axis_id):
        # 🚨 修正：按最新 CAN v2 规范，1~20 为轴（每臂4轴），21~25为臂级
        if 21 <= axis_id <= 25:
            return axis_id - 20
        elif 1 <= axis_id <= 20:
            return (axis_id - 1) // 4 + 1
        return None

    def _ensure_state(self, module_id, arm_id):
        key = (module_id, arm_id)
        if key not in self.states:
            self.states[key] = {
                'quat': self._euler_to_quat(self.INITIAL_ROLL, self.INITIAL_PITCH, self.INITIAL_YAW),
                'eInt': np.zeros(3),
                'last_time': None
            }
        return self.states[key]

    @staticmethod
    def _euler_to_quat(roll, pitch, yaw):
        cy = math.cos(yaw * 0.5)
        sy = math.sin(yaw * 0.5)
        cp = math.cos(pitch * 0.5)
        sp = math.sin(pitch * 0.5)
        cr = math.cos(roll * 0.5)
        sr = math.sin(roll * 0.5)
        w = cr * cp * cy + sr * sp * sy
        x = sr * cp * cy - cr * sp * sy
        y = cr * sp * cy + sr * cp * sy
        z = cr * cp * sy - sr * sp * cy
        return np.array([w, x, y, z])

    @staticmethod
    def _quat_multiply(q1, q2):
        w1, x1, y1, z1 = q1
        w2, x2, y2, z2 = q2
        return np.array([
            w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
            w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
            w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2
        ])

    @staticmethod
    def _quat_normalize(q):
        norm = np.linalg.norm(q)
        if norm < 1e-10:
            return np.array([1.0, 0.0, 0.0, 0.0])
        return q / norm

    def _quat_to_euler_zyx_deg(self, quat):
        w, x, y, z = quat
        sin_pitch = 2.0 * (w * y - z * x)
        sin_pitch = max(-1.0, min(1.0, sin_pitch))
        pitch = math.asin(sin_pitch)
        yaw = math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))
        roll = math.atan2(2.0 * (w * x + y * z), 1.0 - 2.0 * (x * x + y * y))
        return math.degrees(roll), math.degrees(pitch), math.degrees(yaw)

    def imu_callback(self, msg):
        module_id = msg.module_id
        device_id = msg.device_id
        arm_id = self._get_arm_id(device_id)
        if arm_id is None:
            self.get_logger().warn(f"未识别的 device_id: {device_id}，忽略")
            return

        state = self._ensure_state(module_id, arm_id)

        now = self.get_clock().now().nanoseconds / 1e9
        if state['last_time'] is None:
            state['last_time'] = now
            return
        dt = now - state['last_time']
        state['last_time'] = now
        if dt <= 0:
            return

        accel = np.array([msg.accel_x, msg.accel_y, msg.accel_z])
        if self.ACCEL_UNIT_IS_G:
            accel *= self.GRAVITY
        gyro = np.radians([msg.gyro_x, msg.gyro_y, msg.gyro_z])

        gyro_corrected = gyro.copy()
        acc_norm = np.linalg.norm(accel)
        if abs(acc_norm - self.GRAVITY) < self.ACC_TRUST_THRESH and acc_norm > 1e-6:
            acc_unit = accel / acc_norm
            w, x, y, z = state['quat']
            R = np.array([
                [1 - 2 * y * y - 2 * z * z, 2 * x * y - 2 * w * z, 2 * x * z + 2 * w * y],
                [2 * x * y + 2 * w * z, 1 - 2 * x * x - 2 * z * z, 2 * y * z - 2 * w * x],
                [2 * x * z - 2 * w * y, 2 * y * z + 2 * w * x, 1 - 2 * x * x - 2 * y * y]
            ])
            gravity_est = R[2, :]
            error = np.cross(acc_unit, gravity_est)
            state['eInt'] += error * self.KI * dt
            correction = self.KP * error + state['eInt']
            gyro_corrected = gyro + correction

        omega_norm = np.linalg.norm(gyro_corrected)
        if omega_norm > 1e-6:
            axis = gyro_corrected / omega_norm
            angle = omega_norm * dt
            dq = np.array([math.cos(angle / 2),
                           axis[0] * math.sin(angle / 2),
                           axis[1] * math.sin(angle / 2),
                           axis[2] * math.sin(angle / 2)])
            state['quat'] = self._quat_multiply(state['quat'], dq)
            state['quat'] = self._quat_normalize(state['quat'])

        _, pitch_deg, yaw_deg = self._quat_to_euler_zyx_deg(state['quat'])
        swing = pitch_deg
        rotation = -yaw_deg

        swing_rad = math.radians(swing)
        rot_rad = math.radians(rotation)

        dx_rel = self.TELESCOPIC_LENGTH * math.sin(swing_rad) * math.cos(rot_rad)
        dy_rel = self.TELESCOPIC_LENGTH * math.sin(swing_rad) * math.sin(rot_rad)
        dz_rel = self.SWING_CENTER_HEIGHT + self.TELESCOPIC_LENGTH * math.cos(swing_rad)

        x = self.BASE_X + dx_rel
        y = self.BASE_Y + dy_rel
        z = self.BASE_Z + dz_rel

        angle_msg = TuoLuoYi()
        angle_msg.header = Header(stamp=self.get_clock().now().to_msg(), frame_id="world")
        angle_msg.module_id = module_id
        angle_msg.device_id = device_id
        angle_msg.swing_angle = swing
        angle_msg.rotation_angle = rotation
        angle_msg.x = x
        angle_msg.y = y
        angle_msg.z = z

        self.angle_pub.publish(angle_msg)

        self.get_logger().info(
            f"✅ IMU解算: swing={swing:.2f}°, rotation={rotation:.2f}°, x={x:.2f}, y={y:.2f}, z={z:.2f}")

        self._save_record(module_id, device_id, arm_id, swing, rotation, x, y, z)


def main(args=None):
    rclpy.init(args=args)
    node = ImuAnglePublisher()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.shutdown_hook()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()