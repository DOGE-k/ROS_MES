#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
压力传感器控制节点 - 独立节点（立即响应版）
订阅话题：/control/sensor_cmd
发布话题：/arm/cmd_vel (IntCmd), /control/pressure_sample_trigger (IntCmd)

功能：接收触发信号后，立即发送压力传感器开关序列（关→0.5s→开）
      并触发5秒数据采集窗口

V2 归档：写 `Sensor_logs`（`Is_read=2` 下行、微秒时间戳、`Sensor_id` 取 `Sensors`
自增主键），本节点不建表；库缺表时只告警、不阻断指令下发。
"""

import rclpy
from rclpy.node import Node
import os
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


# V2 设备号（设计 §5.1 / §6.3）
PRESSURE_DEVICE_BASE = 31   # 内部号：压力 = 31 + (臂序-1) → 31~35
ARM_DEVICE_BASE = 21        # 总线 AXIS 与 Sensors.Arm_id：21~25


# ====================== V2 归档：只 INSERT 不建表 ======================
class SensorLogWriter:
    """V2 归档写入：只 INSERT 不建表（与三轴节点同口径）。

    `Sensor_logs.Sensor_id` 引用 `Sensors` 的自增主键（代理键，本身没有业务含义）：
    压力传感器在 `Sensors` 上登记为 `Device_id=31~35` + `Arm_id=21~25`，而本节点下发的
    `IntCmd.device_id` 是总线 AXIS 21~25。按设计「内部 31~35 只用于上行转发/归档映射」，
    这里仅在做 Sensors 反查时把总线 21~25 折算成内部 31~35，不下发、不改报文。
    归档失败只告警，不影响压力指令下发。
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
            logger.warning(f"⚠️ 数据库 {db_path} 不存在，压力段归档已禁用（不影响指令下发）")
            return
        try:
            self._conn = sqlite3.connect(db_path, check_same_thread=False)
        except Exception as exc:
            logger.warning(f"⚠️ 数据库连接失败（{exc}），压力段归档已禁用")
            return
        if not (self._table_exists('Sensor_logs') and self._table_exists('Sensors')):
            logger.warning(
                "⚠️ 库中缺少 V2 表 Sensor_logs / Sensors，压力段归档已禁用"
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

    def _sensor_id(self, arm_index):
        """返回该臂压力传感器在 `Sensors` 上的自增主键 `Sensor_id`。

        身份 = `Device_id`(31~35) + `Arm_id`(21~25)。查不到（未登记）或命中多行
        （多模块共用臂号，报文无法区分）时返回 None。
        """
        key = int(arm_index)
        if key in self._sensor_ids:
            return self._sensor_ids[key]
        device_id = PRESSURE_DEVICE_BASE + key - 1
        arm_id = ARM_DEVICE_BASE + key - 1
        rows = self._conn.execute(
            "SELECT Sensor_id FROM Sensors"
            " WHERE Device_id=? AND Arm_id=? AND Del_flag=0",
            (device_id, arm_id)).fetchall()
        if len(rows) != 1:
            return None
        sensor_id = int(rows[0][0])
        self._sensor_ids[key] = sensor_id
        return sensor_id

    def insert(self, module_id, arm_index, position, note):
        """写一条压力传感器开关状态（`Is_read=2` 下行）。"""
        if self._conn is None:
            return
        try:
            sensor_id = self._sensor_id(arm_index)
            if sensor_id is None:
                self._warn_once(
                    ('sensor', int(arm_index)),
                    f"⚠️ Sensors 未登记或命中多行 arm_index={arm_index}"
                    f"（device={PRESSURE_DEVICE_BASE + arm_index - 1}），"
                    f"本次压力状态（module={module_id}）不入库")
                return
            self._conn.execute(
                "INSERT INTO Sensor_logs"
                " (Create_time, Creator_id, Work_id, Sensor_id, Is_read, Data, Del_flag, Notes)"
                " VALUES (?, 1, 1, ?, 2, ?, 0, ?)",
                (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"), sensor_id,
                 json.dumps({"module_id": int(module_id),
                             "device_id": ARM_DEVICE_BASE + int(arm_index) - 1,
                             "position": int(position)}),
                 note))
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


class PressureSensorControlNode(Node):
    def __init__(self):
        super().__init__("pressure_sensor_control_node")
        load_env_config()

        # 配置参数（v2规范：臂级报文 AXIS 为 21~25）
        self.ARM_ID = int(os.environ.get('ARM_ID', '1'))
        if not 1 <= self.ARM_ID <= 5:
            raise ValueError(f"ARM_ID 必须为 1~5（对应 Arm_id 21~25），当前 {self.ARM_ID}")
        self.AXIS_SENSOR = ARM_DEVICE_BASE + self.ARM_ID - 1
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

        db_path = resolve_db_path(self.get_logger())
        self._archive = SensorLogWriter(db_path, self.get_logger())
        self.get_logger().info(f"🗄️ 数据库: {db_path}")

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
        self._archive.insert(seg_id, self.ARM_ID, 0, "关闭压力传感器")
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
        self._archive.insert(seg_id, self.ARM_ID, 1, "打开压力传感器")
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
        self._archive.close()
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
