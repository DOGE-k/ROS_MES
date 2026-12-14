#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
IMU 角度 + 末端坐标发布节点（正运动学，不漂移）
订阅：/hardware/gyroscope_feedback (GyroFeedback)
发布：/hardware/imu_angles (tuo_luo_yi)

V2 归档：写 `Sensor_logs`（`Is_read=1` 上行、微秒时间戳、`Sensor_id` 取 `Sensors`
自增主键），本节点不建表；库缺表时只告警、不阻断姿态发布。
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


# V2 设备号（设计 §5.1 / §6.3）
GYRO_DEVICE_BASE = 36       # 内部号：IMU = 36 + (臂序-1) → 36~40
ARM_DEVICE_BASE = 21        # 总线 AXIS 与 Sensors.Arm_id：21~25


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


# ====================== V2 归档：只 INSERT 不建表 ======================
class SensorLogWriter:
    """V2 归档写入：只 INSERT 不建表（与三轴节点同口径）。

    `Sensor_logs.Sensor_id` 引用 `Sensors` 的自增主键（代理键，本身没有业务含义）：
    陀螺仪在 `Sensors` 上登记为 `Device_id=36~40` + `Arm_id=21~25`，按 `Device_id`
    反查该行再取主键写入。消息里的 `module_id` 是业务网格号（CAN SEG 0~14），只原样
    写进 Data JSON 留痕，不参与匹配。
    """

    def __init__(self, db_path, logger):
        self._logger = logger
        self._conn = None
        self._sensor_ids = {}
        self._warned = set()
        if not os.path.isabs(db_path):
            logger.warning(
                f"⚠️ DB_PATH={db_path} 为相对路径，库会落到进程工作目录；"
                "上游应传 db_path.resolve_db_path() 解析后的绝对路径")
        if not os.path.exists(db_path):
            logger.warning(f"⚠️ 数据库 {db_path} 不存在，IMU 归档已禁用（不影响姿态发布）")
            return
        try:
            self._conn = sqlite3.connect(db_path, check_same_thread=False)
        except Exception as exc:
            logger.warning(f"⚠️ 数据库连接失败（{exc}），IMU 归档已禁用")
            return
        if not (self._table_exists('Sensor_logs') and self._table_exists('Sensors')):
            logger.warning(
                "⚠️ 库中缺少 V2 表 Sensor_logs / Sensors，IMU 归档已禁用"
                "（请用 sqlite_create_ros2.py 建 V2 库）")
            self._conn.close()
            self._conn = None

    def _table_exists(self, name):
        cur = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,))
        return cur.fetchone() is not None

    def _warn_once(self, key, message):
        if key in self._warned:
            return
        self._warned.add(key)
        self._logger.warning(message)

    def _sensor_id(self, device_id, arm_index):
        """返回该臂陀螺仪在 `Sensors` 上的自增主键 `Sensor_id`。

        身份 = `Device_id`(36~40) + `Arm_id`(21~25)。若收到总线臂级 21~25，按设计
        「内部 36~40 只用于上行转发/归档映射」折算一次再查。查不到或命中多行返回 None。
        """
        internal_device_id = (GYRO_DEVICE_BASE + device_id - ARM_DEVICE_BASE
                              if ARM_DEVICE_BASE <= device_id < GYRO_DEVICE_BASE
                              else device_id)
        key = (int(internal_device_id), int(arm_index))
        if key in self._sensor_ids:
            return self._sensor_ids[key]
        rows = self._conn.execute(
            "SELECT Sensor_id FROM Sensors"
            " WHERE Device_id=? AND Arm_id=? AND Del_flag=0",
            (internal_device_id, ARM_DEVICE_BASE + int(arm_index) - 1)).fetchall()
        if len(rows) != 1:
            return None
        sensor_id = int(rows[0][0])
        self._sensor_ids[key] = sensor_id
        return sensor_id

    def insert(self, module_id, device_id, arm_index, swing, rotation, x, y, z):
        """写一条 IMU 解算结果（`Is_read=1` 上行）。"""
        if self._conn is None:
            return
        try:
            sensor_id = self._sensor_id(device_id, arm_index)
            if sensor_id is None:
                self._warn_once(
                    ('sensor', int(device_id), int(arm_index)),
                    f"⚠️ Sensors 未登记或命中多行 device={device_id} arm_index={arm_index}，"
                    f"本次 IMU 解算（module={module_id}）不入库")
                return
            data_json = json.dumps({
                "module_id": int(module_id),
                "device_id": int(device_id),
                "swing_angle": round(swing, 2),
                "rotation_angle": round(rotation, 2),
                "x": round(x, 2),
                "y": round(y, 2),
                "z": round(z, 2),
            }, ensure_ascii=False)
            self._conn.execute(
                "INSERT INTO Sensor_logs"
                " (Create_time, Creator_id, Work_id, Sensor_id, Is_read, Data, Del_flag, Notes)"
                " VALUES (?, 1, 1, ?, 1, ?, 0, ?)",
                (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"), sensor_id,
                 data_json, "IMU解算的摆动角/旋转角及末端坐标"))
            self._conn.commit()
        except Exception as exc:
            self._warn_once('insert', f"⚠️ Sensor_logs 写入失败：{exc}")

    def close(self):
        if self._conn is None:
            return
        try:
            self._conn.close()
        except Exception:
            pass
        self._conn = None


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
        self._archive = SensorLogWriter(db_path, self.get_logger())
        self.get_logger().info(f"🗄️ 数据库: {db_path}")

        self.get_logger().info("IMU 角度+坐标节点启动 (正运动学)")

    def shutdown_hook(self):
        self._archive.close()
        self.get_logger().info("✅ IMU节点数据库连接已关闭")

    def _get_arm_id(self, device_id):
        """按 V2 设备号段返回臂序（1~5）；未识别返回 None。

        36~40 = IMU 内部号（hardware_node 由总线 21~25 换算而来，见设计 §5.4）；
        21~25 = 总线臂级地址（兼容旧报文）；1~15 = 轴（每臂 3 轴）。
        """
        if GYRO_DEVICE_BASE <= device_id <= GYRO_DEVICE_BASE + 4:
            return device_id - GYRO_DEVICE_BASE + 1
        if ARM_DEVICE_BASE <= device_id <= ARM_DEVICE_BASE + 4:
            return device_id - ARM_DEVICE_BASE + 1
        if 1 <= device_id <= 15:
            return (device_id - 1) // 3 + 1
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

        self._archive.insert(module_id, device_id, arm_id, swing, rotation, x, y, z)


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
