#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""伸缩轴节点（V2.0 · ROS2 / rclpy）

按《ROS_MES_设计文档_v2.0》§5.4 / §8.1 口径实现，逻辑对齐 ROS1
`robot_control_backend/scripts/telescopic_node.py`：

  - `device_id` 即 AXIS：伸缩轴 ∈ {3,6,9,12,15}（每臂 J3），`arm_idx = (axis-1)//3`
  - 电机 3 为**直线位移轴**：下行增量 / 上行反馈的 CAN 字段均为 **0.01mm**，不做 mm↔角度换算
    （counts 换算由下位机固件完成）
  - 软件长度为**内存累计值**，上电/人工校零（`/control/axis_zero`）后为 0
  - 程序限位 `TELESCOPIC_MIN_MM ~ TELESCOPIC_MAX_MM`（当前 −20~20mm；有效工作范围 0~20mm，
    负段仅用于手动校零）；位置变量 + 增量超限则**丢弃指令、变量不变**，
    并回执 `CmdAck(ack_msg=1, result=3, detail=1 上限 / 2 下限)`
  - 未超限：增量按 0.01mm 原样透传 `IntCmd` 到 `/hardware/telescope_output`
  - 归档写 **V2 表 `Sensor_logs`**（微秒时间戳，`Sensor_id` 取 `Sensors` 自增主键），本节点不建表
  - 话题与限位只读 `rob_arm.env`；**不依赖 `robot_control_runtime` 包**
"""

import json
import os
import sqlite3
from datetime import datetime

import rclpy
from ament_index_python.packages import get_package_share_directory
from rclpy.node import Node
from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy

from robot_control_backend.msg import CmdAck, IntCmd, TelescopicCmd

# 数据库路径唯一解析：scripts/db_path.py（与 CWD / colcon install 位置无关）
import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db_path import resolve_db_path  # noqa: E402  （须在 sys.path 注入之后导入）

# CmdAck.ack_msg：对应下行命令的 CAN MSG 号；hardware_node 运动帧 MSG 位域=1
ACK_MSG_MOTION = 1
# CmdAck.result=3 表示参数越界（见 CmdAck.msg 注释）
ACK_RESULT_OUT_OF_RANGE = 3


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
        logger.info(f"✅ telescopic_node 已从 {env_path} 加载配置")
        return
    raise FileNotFoundError("rob_arm.env 未找到（包 share 与脚本上级目录均不存在）")


class SensorLogWriter:
    """V2 归档写入：只 INSERT 不建表。

    `Sensor_logs.Sensor_id` 引用 `Sensors` 的自增主键（代理键，本身没有业务含义）：
    按轴身份 `Device_id`（1~15，每臂 3 轴）+ 派生 `Arm_id`（21~25）定位真实的 Sensors 行，
    再取该行的主键写入。消息里的 `module_id` 是业务网格号（如 17），与 `Sensors.Module_id`
    （CAN SEG 0~14）不同域，不参与匹配，只原样写进 Data JSON 留痕。

    归档失败只告警，不影响轴指令下发（与 ROS1「日志失败不阻断运动」一致）。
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
            logger.warning(f"⚠️ 数据库 {db_path} 不存在，轴增量归档已禁用（不影响指令下发）")
            return
        try:
            self._conn = sqlite3.connect(db_path, check_same_thread=False)
        except Exception as exc:
            logger.warning(f"⚠️ 数据库连接失败（{exc}），轴增量归档已禁用")
            return
        if not (self._table_exists('Sensor_logs') and self._table_exists('Sensors')):
            logger.warning(
                "⚠️ 库中缺少 V2 表 Sensor_logs / Sensors，轴增量归档已禁用"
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

    def _sensor_id(self, device_id, arm_id):
        """返回该轴对应 `Sensors` 行的自增主键 `Sensor_id`（代理键，无业务含义）。

        轴身份 = `Device_id`（1~15，每臂 3 轴）+ `Arm_id`（21~25，由轴号派生），两者在
        `Sensors` 上均有登记；`Sensors.Module_id` 存 CAN SEG，与消息里的业务网格号不同域，
        不参与匹配。查不到（未登记）或命中多行（多模块共用轴号，消息无法区分）时返回 None。
        """
        key = (int(device_id), int(arm_id))
        if key in self._sensor_ids:
            return self._sensor_ids[key]
        rows = self._conn.execute(
            "SELECT Sensor_id FROM Sensors"
            " WHERE Device_id=? AND Arm_id=? AND Del_flag=0",
            key).fetchall()
        if len(rows) != 1:
            return None
        sensor_id = int(rows[0][0])
        self._sensor_ids[key] = sensor_id
        return sensor_id

    def insert(self, module_id, device_id, arm_id, position, note):
        if self._conn is None:
            return
        try:
            sensor_id = self._sensor_id(device_id, arm_id)
            if sensor_id is None:
                self._warn_once(
                    ('sensor', int(device_id), int(arm_id)),
                    f"⚠️ Sensors 未登记或命中多行 device={device_id} arm_id={arm_id}，"
                    f"该轴增量（module={module_id}）不入库")
                return
            self._conn.execute(
                "INSERT INTO Sensor_logs"
                " (Create_time, Creator_id, Work_id, Sensor_id, Is_read, Data, Del_flag, Notes)"
                " VALUES (?, 1, 1, ?, 2, ?, 0, ?)",
                (datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"), sensor_id,
                 json.dumps({"module_id": int(module_id),
                             "device_id": int(device_id),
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


class TelescopeSimple(Node):
    """伸缩轴：相对增量按软限位校验后透传，维护软件长度累计值"""

    AXIS_TO_ARM = {3: 0, 6: 1, 9: 2, 12: 3, 15: 4}
    FEEDBACK_TIMEOUT_S = 1.0

    def __init__(self):
        super().__init__('telescope_simple_node')
        load_env_config(self.get_logger())

        # ---------- 话题（只读 rob_arm.env，无硬编码默认值）----------
        self._cmd_topic = os.environ['ROS_TOPIC_KINEMATICS_TELESCOPIC_CMD_SEQ']
        self._feedback_topic = os.environ['ROS_TOPIC_TELESCOPE_FEEDBACK']
        self._output_topic = os.environ['ROS_TOPIC_TELESCOPE_OUTPUT']
        self._ack_topic = os.environ['ROS_TOPIC_CMD_ACK']
        self._zero_topic = os.environ['ROS_TOPIC_AXIS_ZERO']

        # ---------- 程序限位（mm）----------
        self._min_mm = float(os.environ['TELESCOPIC_MIN_MM'])
        self._max_mm = float(os.environ['TELESCOPIC_MAX_MM'])
        if self._min_mm >= self._max_mm:
            raise ValueError(
                f"TELESCOPIC_MIN_MM({self._min_mm}) 必须小于 TELESCOPIC_MAX_MM({self._max_mm})")

        # 零点由人工调零，下位机不回传基准：软件基准固定为 0mm，无需等反馈即可动作
        self._lengths = {arm: 0.0 for arm in range(5)}
        self._last_feedback_s = {arm: 0.0 for arm in range(5)}

        qos = QoSProfile(
            depth=10,
            reliability=ReliabilityPolicy.RELIABLE,
            history=HistoryPolicy.KEEP_LAST,
        )
        self._pub_output = self.create_publisher(IntCmd, self._output_topic, qos)
        self._pub_ack = self.create_publisher(CmdAck, self._ack_topic, qos)
        self.create_subscription(TelescopicCmd, self._cmd_topic, self._on_command, qos)
        self.create_subscription(TelescopicCmd, self._feedback_topic, self._on_feedback, qos)
        self.create_subscription(IntCmd, self._zero_topic, self._on_axis_zero, qos)

        db_path = resolve_db_path(self.get_logger())
        self._archive = SensorLogWriter(db_path, self.get_logger())
        self.get_logger().info(f"🗄️ 数据库: {db_path}")

        self.get_logger().info(
            "✅ 伸缩轴节点 V2 启动：device_id∈{3,6,9,12,15}，"
            f"程序限位 {self._min_mm:+.1f}~{self._max_mm:+.1f}mm，增量按 0.01mm 透传")

    # ---------- 工具 ----------
    def _now_s(self):
        return self.get_clock().now().nanoseconds / 1e9

    def _stamp(self):
        return self.get_clock().now().to_msg()

    def _arm_index(self, device_id):
        return self.AXIS_TO_ARM.get(int(device_id), -1)

    def _publish_over_limit(self, source, detail, next_length):
        """超位回执：ack_msg=1、result=3、detail=1 超上限 / 2 超下限"""
        ack = CmdAck()
        ack.header.stamp = self._stamp()
        ack.module_id = source.module_id
        ack.device_id = source.device_id
        ack.ack_msg = ACK_MSG_MOTION
        ack.result = ACK_RESULT_OUT_OF_RANGE
        ack.detail = detail
        self._pub_ack.publish(ack)
        self.get_logger().warning(
            f"⚠️ Arm{self._arm_index(source.device_id) + 1} 伸缩超位："
            f"{next_length:+.3f}mm 超出 [{self._min_mm:+.1f}, {self._max_mm:+.1f}]，"
            f"指令已丢弃（detail={detail}）")

    # ---------- 指令 ----------
    def _on_command(self, msg):
        arm = self._arm_index(msg.device_id)
        if arm < 0:
            self.get_logger().warning(f"伸缩节点收到无法识别的 device_id={msg.device_id}")
            return
        if not msg.position:
            self.get_logger().warning("伸缩指令 position 为空，已忽略")
            return

        delta_mm = float(msg.position[0])
        next_length = self._lengths[arm] + delta_mm
        if next_length > self._max_mm or next_length < self._min_mm:
            detail = 1 if next_length > self._max_mm else 2
            self._publish_over_limit(msg, detail, next_length)
            return

        self._lengths[arm] = next_length

        # 未超限：mm → 0.01mm 原样透传（直线位移轴下发距离，不换算角度）
        delta_centi_mm = int(round(delta_mm * 100.0))
        output = IntCmd()
        output.header.stamp = self._stamp()
        output.module_id = msg.module_id
        output.device_id = msg.device_id
        output.position = [delta_centi_mm]
        self._pub_output.publish(output)

        self._archive.insert(
            msg.module_id, msg.device_id, 21 + arm, delta_centi_mm, "下发伸缩增量数据")
        self.get_logger().info(
            f"Arm{arm + 1} 伸缩增量 {delta_mm:+.3f}mm → 下发 {delta_centi_mm}(0.01mm) | "
            f"长度变量 {next_length:+.3f}mm")

    # ---------- 人工校零 ----------
    def _on_axis_zero(self, msg):
        """人工校零：position=[arm]，把该臂伸缩轴软件基准重新归零"""
        if int(msg.device_id) != 0 or not msg.position:
            return
        arm = int(msg.position[0])
        if not 1 <= arm <= 5:
            self.get_logger().warning(f"⚠️ 伸缩轴校零 arm={arm} 非法（允许 1~5）")
            return
        self._lengths[arm - 1] = 0.0
        self._last_feedback_s[arm - 1] = 0.0
        self.get_logger().warning(f"🎯 Arm{arm} 伸缩轴软件基准已校零")

    # ---------- 位置反馈（仅观测，不改软件基准） ----------
    def _on_feedback(self, msg):
        arm = self._arm_index(msg.device_id)
        if arm < 0 or not msg.position:
            return
        now_s = self._now_s()
        previous_s = self._last_feedback_s[arm]
        if previous_s > 0.0 and now_s - previous_s > self.FEEDBACK_TIMEOUT_S:
            self.get_logger().warning(
                f"Arm{arm + 1} 伸缩反馈中断 {now_s - previous_s:.2f}s 后恢复；"
                f"软件基准仍为 {self._lengths[arm]:+.3f}mm（按 V2 口径不由反馈改写）")
        self._last_feedback_s[arm] = now_s

    def destroy_node(self):
        if hasattr(self, '_archive'):
            self._archive.close()
        return super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = None
    try:
        node = TelescopeSimple()
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
