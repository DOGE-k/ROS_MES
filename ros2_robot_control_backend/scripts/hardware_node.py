#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import json
import queue
import struct
import threading
import sqlite3
import time
from collections import deque
from datetime import datetime

import rclpy
import can
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from std_msgs.msg import Header

from robot_control_backend.msg import (
    IntCmd,
    Feedback,
    SensorCmd,
    GyroFeedback,
    Heartbeat,
    AxisStatus,
    ArriveNotification,
    StopNotification,
    CmdAck,
    HomeStatus,
    AxisFault,
    LimitEvent,
    VacuumLoss,
    UidAnnounce,
    SegAssign,
    SegConfirm,
    ModuleStatus,
)

# 数据库路径唯一解析：scripts/db_path.py（与 CWD / colcon install 位置无关）
import sys as _sys
_sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db_path import resolve_db_path  # noqa: E402  （须在 sys.path 注入之后导入）


def load_env_config(logger):
    """从 .env 文件加载配置"""
    env_path = os.path.join(os.path.dirname(__file__), '../rob_arm.env')
    if os.path.exists(env_path):
        with open(env_path, 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, value = line.split('=', 1)
                    os.environ[key] = value
        logger.info("✅ hardware_node 已从 rob_arm.env 加载配置")


class CANBusBridge(Node):
    """V2 CAN 总线 ↔ ROS 话题 唯一桥接节点"""

    # ===== 29 位 ID 位域常量 =====
    PRI_SAFETY, PRI_MOTION, PRI_EVENT, PRI_SENSOR, PRI_CONFIG, PRI_DIAG = 0, 1, 2, 3, 4, 5
    GRP_SYSTEM, GRP_MOTION_CMD, GRP_MOTION_FB, GRP_EVENT, GRP_SENSOR, GRP_CONFIG, GRP_DIAG = 0, 1, 2, 3, 4, 5, 6
    DIR_DOWN, DIR_PERIODIC, DIR_EVENT = 0, 1, 2

    # 急停/解除子命令
    SUB_EMERGENCY_STOP = 0x01
    SUB_RELEASE_STOP = 0x04
    SUB_MODULE_STOP = 0x08
    SUB_AXIS_STOP = 0x0C

    # 命令应答 Result 码（0x0480xx54 的 data[1]）→ 中文含义
    ACK_RESULT_TEXT = {
        0: "接受",
        1: "轴忙（等当前电机停止）",
        2: "未绑定/无基准",
        3: "参数越界",
        4: "超位故障锁存",
        5: "急停锁存",
    }

    # ===== 会话式模块确认（领号段，独立协议，不走 V2 位域分派）=====
    UID_FRAME_BASE = 0x15BC0000        # 领号段基址（掩码匹配 0x15BC00xx）
    UID_FRAME_MASK = 0x1FFFFF00
    UID_ASSIGN_ID = 0x15BC0020         # 组号+臂位绑定（下行）：UID56 + (SEG<<3)|(ARM-1)
    UID_CONFIRM_ID = 0x15BC0050        # 组号确认（上行）：UID56 + (SEG<<4)|Result
    UID_ARM_CONFIRM_ID = 0x15BC0060    # 臂位确认（上行，只收不发）：UID56 + (ARM<<4)|AxisBase
    UID_ANNOUNCE_BASE = 0x15BC0080     # 未编号宣告基址（上行，16 槽步长 4）
    UID_ANNOUNCE_MAX = 0x15BC00BC

    # ===== 模块状态查询（绑定成功后复核用）=====
    STATUS_QUERY_ID = 0x00000020       # 广播状态查询（下行）：DLC=4 Token 大端
    STATUS_RESP_BASE = 0x00002060      # 状态应答基址：应答 ID = 0x00002060 + (SEG<<18)
    STATUS_RESP_MASK = 0x1FC3FFFF      # 匹配时剔除 SEG 位（bit21~18）

    # 事件类型编码（写入 Can_event_log.Event_type）
    EVT_ARRIVE, EVT_STOP, EVT_AXIS_FAULT, EVT_HOME, EVT_LIMIT = 1, 2, 3, 4, 5
    EVT_CMD_ACK, EVT_VACUUM_LOSS, EVT_WDG_WARN, EVT_NODE_FAULT, EVT_BOOT = 6, 7, 8, 9, 10

    def __init__(self):
        super().__init__("hardware_node")
        self.stop_event = threading.Event()
        load_env_config(self.get_logger())

        # ---------- CAN 配置（全部只读 rob_arm.env，无硬编码默认值）----------
        self.channel = os.environ['CAN_CHANNEL']
        self.bitrate = int(os.environ['CAN_BITRATE'])
        self.node_count = int(os.environ['CAN_NODE_COUNT'])
        self.axis_count = int(os.environ['CAN_AXIS_COUNT'])
        # 最新消息契约中 module_id 即 SEG；该表只记录已完成握手的SEG，不用于改写消息ID。
        self.default_seg = int(os.environ['CAN_DEFAULT_SEG'])
        if not (0 <= self.default_seg <= 14):
            raise ValueError('CAN_DEFAULT_SEG 必须在 0~14')
        self.seg_bind = {}                 # SEG -> SEG（仅用于记录握手后已绑定的SEG）
        self.seg_bind_lock = threading.Lock()
        self.uid_seg = {}                  # UID56 -> 分配时的 SEG，用于补全臂位确认消息
        self.uid_seg_lock = threading.Lock()
        # V2：ROS 层 device_id 即 AXIS（1~15 轴 / 21~25 臂级），下行帧 CAN NODE 段恒填主控节点号
        self.master_node = int(os.environ['CAN_MASTER_NODE_ID'])
        self.default_speed = int(os.environ['CAN_DEFAULT_SPEED_LIMIT'])
        self.heartbeat_timeout = float(os.environ['CAN_HEARTBEAT_TIMEOUT'])
        self.gyro_scale = float(os.environ['IMU_GYRO_SCALE'])
        self.acc_scale = float(os.environ['IMU_ACC_SCALE'])
        # V2：上行 ROS 消息的 module_id 不做静态配置，一律取 CAN 帧 ID 的 SEG 位域（帧自带模块号）
        self.sensor_arm_base = int(os.environ['CAN_SENSOR_ARM_BASE'])
        # V2：单帧相对增量上限（0.01°）与分帧下发周期（秒）
        self.max_delta_centideg = int(os.environ['CAN_MAX_DELTA_CENTIDEG'])
        self.chunk_period = float(os.environ['CAN_CHUNK_PERIOD'])
        self.motion_ack_timeout = float(os.environ.get('CAN_ACK_TIMEOUT', '2.0'))
        self.motion_busy_retry_delay = float(os.environ.get('CAN_BUSY_RETRY_DELAY', '3.0'))
        self.pressure_g_to_n = float(os.environ.get('PRESSURE_G_TO_N', '9.81'))
        if not (1 <= self.max_delta_centideg <= 32767):
            raise ValueError('CAN_MAX_DELTA_CENTIDEG 必须在 1~32767')
        if not (0 <= self.default_speed <= 65535):
            raise ValueError('CAN_DEFAULT_SPEED_LIMIT 必须在 0~65535')
        if self.chunk_period <= 0 or self.motion_ack_timeout <= 0 or self.motion_busy_retry_delay < 0:
            raise ValueError('CAN_CHUNK_PERIOD/CAN_ACK_TIMEOUT 必须大于0，CAN_BUSY_RETRY_DELAY 不得小于0')
        # 固件当前不支持回零（下发即返回 Result=3），默认不下发 CAN 帧
        self.home_supported = os.environ['CAN_HOME_SUPPORTED'].lower() == 'true'

        # ---------- 运行状态 ----------
        self.bus = None
        self.running = True
        self.bus_lock = threading.Lock()
        self.last_sent = None
        # (业务 module_id, axis) -> deque[(delta_centideg, seg)]，每帧固定目标模块
        self.tx_queues = {}
        self.tx_lock = threading.Lock()
        self.motion_lock = threading.Lock()
        self.motion_inflight = None        # 已发送、等待 ACK 的唯一运动帧
        self.motion_active = None          # 已接受、等待到位/停止的唯一运动
        self.motion_retry_at = 0.0
        # node -> {time, state, run_mask, base_mask}
        self.node_heartbeats = {}
        self.node_lost = set()
        # arm(1~5) -> {gyro, accel, ts}
        self.imu_cache = {}
        # (module_id, device_id) -> (最近归档的角度, 归档时刻)：位置反馈限频，
        # 否则下位机周期帧（约 1kHz）会把 Sensor_logs 写爆并长期占用 SQLite 写锁
        self.fb_archive_cache = {}
        # (module_id, device_id) -> (最近发布的角度, 发布时刻)：位置反馈发布节流。
        # 下位机位置反馈实测可达 ~5.5kHz，逐帧 publish 会占满 ROS 侧带宽并
        # 拖慢接收线程，导致 CmdAck 被淹没；这里限制到每轴 50Hz。
        self.fb_pub_cache = {}
        self.sensor_seq = 0

        # ---------- 话题（发布；只读 rob_arm.env，无硬编码默认值）----------
        feedback_qos = QoSProfile(depth=50, reliability=ReliabilityPolicy.BEST_EFFORT)
        command_qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
        event_qos = QoSProfile(depth=30, reliability=ReliabilityPolicy.RELIABLE)
        
        self.pub_all_feedback = self.create_publisher(
            Feedback, os.environ['ROS_TOPIC_ALL_FEEDBACK'], feedback_qos)
        self.pub_pressure = self.create_publisher(
            SensorCmd, os.environ['ROS_TOPIC_SENSOR_RAW'], event_qos)
        self.pub_gyro = self.create_publisher(
            GyroFeedback, os.environ['ROS_TOPIC_GYROSCOPE_FEEDBACK'], feedback_qos)
        self.pub_heartbeat = self.create_publisher(
            Heartbeat, os.environ['ROS_TOPIC_HEARTBEAT'], event_qos)
        self.pub_axis_status = self.create_publisher(
            AxisStatus, os.environ['ROS_TOPIC_AXIS_STATUS'], event_qos)
        self.pub_arrive = self.create_publisher(
            ArriveNotification, os.environ['ROS_TOPIC_ARRIVE_NOTIFICATION'], event_qos)
        self.pub_stop = self.create_publisher(
            StopNotification, os.environ['ROS_TOPIC_STOP_NOTIFICATION'], event_qos)
        # V2 新增话题
        self.pub_cmd_ack = self.create_publisher(
            CmdAck, os.environ['ROS_TOPIC_CMD_ACK'], event_qos)
        self.pub_home_status = self.create_publisher(
            HomeStatus, os.environ['ROS_TOPIC_HOME_STATUS'], event_qos)
        self.pub_axis_fault = self.create_publisher(
            AxisFault, os.environ['ROS_TOPIC_AXIS_FAULT'], event_qos)
        self.pub_limit_event = self.create_publisher(
            LimitEvent, os.environ['ROS_TOPIC_LIMIT_EVENT'], event_qos)
        self.pub_vacuum_loss = self.create_publisher(
            VacuumLoss, os.environ['ROS_TOPIC_VACUUM_LOSS'], event_qos)
        # 会话式模块确认（领号段桥接）
        self.pub_uid_announce = self.create_publisher(
            UidAnnounce, os.environ['ROS_TOPIC_UID_ANNOUNCE'], event_qos)
        self.pub_seg_confirm = self.create_publisher(
            SegConfirm, os.environ['ROS_TOPIC_SEG_CONFIRM'], event_qos)
        # 模块状态查询应答（0x00002060 + SEG偏移）
        self.pub_module_status = self.create_publisher(
            ModuleStatus, os.environ['ROS_TOPIC_MODULE_STATUS'], event_qos)

        # ---------- 订阅 ----------
        self.create_subscription(
            IntCmd, os.environ['ROS_TOPIC_ARM_CMD_VEL'], self.on_cmd_received, command_qos)
        self.create_subscription(
            IntCmd, os.environ['ROS_TOPIC_HOME_CMD'], self.on_home_cmd, command_qos)
        self.create_subscription(
            SegAssign, os.environ['ROS_TOPIC_SEG_ASSIGN'], self.on_seg_assign, command_qos)
        # 握手成功后的 SEG 绑定（module_confirme_node 发布）：用于运动帧动态寻址
        self.create_subscription(
            IntCmd, os.environ['ROS_TOPIC_SEG_BIND'], self.on_seg_bind, command_qos)
        # 模块状态查询（广播 0x00000020，Token 大端 4 字节）
        self.create_subscription(
            IntCmd, os.environ['ROS_TOPIC_MODULE_STATUS_QUERY'], self.on_status_query, command_qos)

        # ---------- 心跳看门狗 ----------
        # 下位机暂未做心跳机制，看门狗定时器先注释掉（恢复时取消注释即可）
        # self.create_timer(0.1, self._heartbeat_watchdog)

        # ---------- 相对增量分帧下发 ----------
        self.tx_timer = self.create_timer(self.chunk_period, self._flush_tx_queues)

        # ---------- 数据库归档 ----------
        self._init_archive_db()

        # ---------- 启动 CAN ----------
        self.read_thread = threading.Thread(target=self._read_can_loop)
        self.read_thread.daemon = True
        self.read_thread.start()

        self.get_logger().info(
            "✅ V2 CAN 桥接节点启动：%s @ %dbps（节点=%d, 轴=%d）"
            % (self.channel, self.bitrate, self.node_count, self.axis_count)
        )

    # ======================================================================
    # V2 29 位 ID 位域
    # ======================================================================
    def _build_id(self, pri, grp, node=0, axis=0, direction=0, msg=0, seg=None):
        """构造 29 位 ID；seg 缺省时使用默认 SEG（多工位场景由调用方按模块动态传入）"""
        use_seg = self.default_seg if seg is None else int(seg)
        return ((pri & 0x7) << 26) | ((grp & 0xF) << 22) | ((use_seg & 0xF) << 18) | \
               ((node & 0x1F) << 13) | ((axis & 0x1F) << 8) | ((direction & 0x3) << 6) | ((msg & 0xF) << 2)

    def _seg_for(self, module_id):
        """返回已确认的SEG；未绑定时返回None，禁止把运动静默发往默认SEG。"""
        with self.seg_bind_lock:
            return self.seg_bind.get(int(module_id))

    @staticmethod
    def _parse_id(can_id):
        aid = can_id & 0x1FFFFFFF
        return {
            "pri":  (aid >> 26) & 0x7,
            "grp":  (aid >> 22) & 0xF,
            "seg":  (aid >> 18) & 0xF,
            "node": (aid >> 13) & 0x1F,
            "axis": (aid >> 8) & 0x1F,
            "dir":  (aid >> 6) & 0x3,
            "msg":  (aid >> 2) & 0xF,
        }

    # ======================================================================
    # CAN 连接 / 过滤器（V2 类级掩码 0x1FFFE000）
    # ======================================================================
    def _make_filters(self):
        rtr_mask = 0x20000000
        sys_mask = 0x1FC00000 | rtr_mask          # 安全/系统组：只看 PRI+GRP
        # 运动/事件/传感器：只看 PRI+GRP+NODE，**SEG 位不参与过滤**（0x1FC3E000 去掉了 SEG 位）
        # 多工位动态绑定后，任一组（SEG=0~14）的反馈/事件/传感器帧都要能收到，按帧内 SEG 区分模块
        cls_mask = 0x1FC3E000 | rtr_mask
        def f(base, mask):
            return {"can_id": base, "can_mask": mask, "extended": True}
        return [
            f(self._build_id(self.PRI_SAFETY, self.GRP_SYSTEM), sys_mask),
            f(self._build_id(self.PRI_MOTION, self.GRP_MOTION_FB, node=self.master_node), cls_mask),
            f(self._build_id(self.PRI_EVENT, self.GRP_EVENT, node=self.master_node), cls_mask),
            f(self._build_id(self.PRI_SENSOR, self.GRP_SENSOR, node=self.master_node), cls_mask),
            # 会话式模块确认：领号段 0x15BC00xx（未编号宣告 0x80~0xBC + 分配确认 0x50）
            f(self.UID_FRAME_BASE, self.UID_FRAME_MASK | rtr_mask),
        ]

    def _connect_bus(self):
        # CAN 后端：socketcan（SocketCAN 网卡）或 zlg（ZLG USBCAN-II libusbcan）
        iface = os.environ.get('CAN_INTERFACE', 'socketcan').lower()
        if iface == 'zlg':
            import sys as _sys, os as _os
            _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
            from zlg_bus import ZLGBus
            return ZLGBus(channel=self.channel, bitrate=self.bitrate)
        # SocketCAN：真实波特率由系统层 ip link set can0 type can bitrate 500000 设置
        return can.interface.Bus(
            channel=self.channel, interface="socketcan", bitrate=self.bitrate,
            can_filters=self._make_filters())

    def _bus_alive(self):
        """CAN 句柄是否仍对应在场的设备（socketcan 无 is_alive 方法时视为存活）"""
        bus = self.bus
        if bus is None:
            return False
        checker = getattr(bus, 'is_alive', None)
        return bool(checker()) if checker else True

    def _drop_bus(self):
        """关闭并丢弃当前 CAN 句柄，由读线程负责重建（USB 重新枚举后必须重新打开）"""
        with self.bus_lock:
            bus, self.bus = self.bus, None
        if bus is not None:
            try:
                bus.shutdown()
            except Exception:
                pass

    def _read_can_loop(self):
        while self.running and rclpy.ok():
            if self.bus is None:
                try:
                    with self.bus_lock:
                        self.bus = self._connect_bus()
                    self.get_logger().info("✅ CAN 总线已连接：%s" % (self.channel,))
                except Exception as e:
                    self.get_logger().error("❌ CAN 连接失败（5s 后重试）：%s" % (e,), throttle_duration_sec=5.0)
                    self.stop_event.wait(1.0)
                    continue
            # 断线检测：USB 掉线/重新枚举后旧句柄不会抛异常，recv() 只会一直返回 None
            if not self._bus_alive():
                self.get_logger().warning("⚠️ CAN 设备已掉线（USB 句柄失效），关闭句柄等待重新枚举")
                self._drop_bus()
                self.stop_event.wait(1.0)
                continue
            try:
                msg = self.bus.recv(timeout=0.5)
            except Exception as e:
                self.get_logger().error("❌ CAN 接收异常，准备重连：%s" % (e,), throttle_duration_sec=2.0)
                self._drop_bus()
                self.stop_event.wait(0.5)
                continue
            if msg is None:
                continue
            if not msg.is_extended_id or getattr(msg, 'is_remote_frame', False) or \
                    getattr(msg, 'is_error_frame', False):
                self.get_logger().warning("⚠️ 收到非扩展数据帧/RTR/错误帧，已丢弃",
                                          throttle_duration_sec=10.0)
                continue
            try:
                self._parse_can_frame(msg)
            except Exception as e:
                # 单个畸形/不兼容报文不能被当成 CAN 断线，否则会关闭正常句柄。
                self.get_logger().error("❌ CAN 报文解析失败，已丢弃该帧：%s" % (e,),
                                        throttle_duration_sec=2.0)

    # ======================================================================
    # 发送
    # ======================================================================
    def _send_can_frame(self, can_id, data):
        bus = self.bus
        if bus is None:
            self.get_logger().warning("⚠️ CAN 未连接，丢弃帧 0x%08X" % (can_id,))
            return False
        frame = can.Message(arbitration_id=can_id, data=data, is_extended_id=True)
        try:
            with self.bus_lock:
                bus.send(frame, timeout=0.2)
            return True
        except Exception as e:
            self.get_logger().error("❌ CAN 发送失败 0x%08X: %s" % (can_id, e))
            # 发送失败且设备已不在位（USB 掉线/重新枚举）→ 丢弃句柄交给读线程重连
            if not self._bus_alive():
                self.get_logger().warning("⚠️ CAN 发送失败且设备已掉线，关闭句柄等待重连")
                self._drop_bus()
            return False

    def on_cmd_received(self, msg):
        """/arm/cmd_vel：ROS 指令 → CAN 帧"""
        device_id = int(msg.device_id)
        if not msg.position:
            return

        # ---- 系统级指令（device_id=0）----
        if device_id == 0:
            sub = int(msg.position[0]) & 0xFF
            if sub == self.SUB_EMERGENCY_STOP:
                self._clear_all_queues()
                self._send_can_frame(0x00000000, bytes([0x01]))
                self.get_logger().warning("🚨 已发送 CAN 广播急停 0x00000000")
            elif sub == self.SUB_RELEASE_STOP:
                self._clear_all_queues()
                self._send_can_frame(0x00000004, bytes([0x01]))
                self.get_logger().warning("✅ 已发送 CAN 急停解除 0x00000004")
            elif sub == self.SUB_MODULE_STOP:
                mod = int(msg.position[1]) if len(msg.position) > 1 else -1
                with self.seg_bind_lock:
                    seg = self.seg_bind.get(mod)
                if seg is None:
                    self.get_logger().error("⛔ SEG=%d 未确认绑定，拒绝发送模块停帧" % mod)
                    return
                self._clear_module_queues(mod)
                can_id = 0x00000008 | ((seg & 0xF) << 18)
                self._send_can_frame(can_id, bytes([0x01]))
                self.get_logger().warning("🚨 模块%d 安全停 0x%08X" % (mod, can_id))
            else:
                self.get_logger().warning("⚠️ 未知系统子命令 0x%02X" % (sub,))
            return

        # V2：ROS 层 device_id 即 AXIS 寻址单元（1~15 轴 / 21~25 臂级），CAN NODE 段恒为主控节点
        axis = device_id
        node = self.master_node

        # ---- 单轴停止：position=[0x0C, 1] ----
        # 仅当第二个元素为 1 时才判定为停止，避免与普通相对增量（0x0C=12）冲突
        if len(msg.position) >= 2 and (int(msg.position[0]) & 0xFF) == self.SUB_AXIS_STOP \
                and int(msg.position[1]) == 1:
            if not (1 <= axis <= self.axis_count):
                self.get_logger().warning("⚠️ 单轴停止 device_id=%d 非法（允许轴号 1~%d）" % (device_id, self.axis_count))
                return
            # 先丢弃该轴尚未发完的增量分帧，再发停止帧
            module_id = int(msg.module_id)  # 新契约：module_id 本身即目标 SEG
            with self.seg_bind_lock:
                seg = self.seg_bind.get(module_id)
            self._clear_axis_queue(axis, module_id)
            if seg is None:
                self.get_logger().error("⛔ 模块%d 未绑定，未发送可能指向错误模块的停止帧" % module_id)
                return
            can_id = self._build_id(self.PRI_MOTION, self.GRP_MOTION_CMD,
                                    node, axis, self.DIR_DOWN, 3,
                                    seg=seg)
            self._send_can_frame(can_id, bytes([0x00]))
            self.get_logger().warning("🚨 轴%d 单轴停止 0x%08X" % (axis, can_id))
            return

        # ---- 传感器启停：压力31~35 / IMU36~40 映射至总线AXIS 21~25 ----
        if 31 <= axis <= 40:
            if len(msg.position) < 3:
                self.get_logger().warning("⚠️ 臂级传感器指令需要 position=[cmd_type, cmd_value, rate_idx]")
                return
            cmd_type = int(msg.position[0]) & 0xFF
            cmd_value = int(msg.position[1]) & 0xFF
            rate_idx = int(msg.position[2]) & 0xFF
            is_pressure = 31 <= axis <= 35
            if cmd_type != (1 if is_pressure else 2):
                self.get_logger().warning("⚠️ 传感器 device_id=%d 与 cmd_type=%d 不匹配" % (axis, cmd_type))
                return
            bus_axis = axis - (10 if is_pressure else 15)
            module_id = int(msg.module_id)  # 新契约：module_id 本身即目标 SEG
            with self.seg_bind_lock:
                seg = self.seg_bind.get(module_id)
            if seg is None:
                self.get_logger().warning("⚠️ 传感器指令所属模块%d 未绑定，已拒绝" % module_id)
                return
            can_id = self._build_id(self.PRI_SENSOR, self.GRP_SENSOR, node, bus_axis,
                                    self.DIR_DOWN, 0 if is_pressure else 1, seg=seg)
            self._send_can_frame(can_id, bytes([cmd_value, rate_idx]))
            self.get_logger().info(
                "📶 臂级传感器 axis=%d type=%d cmd=0x%02X rate=%d → 0x%08X"
                % (bus_axis, cmd_type, cmd_value, rate_idx, can_id)
            )
            return

        # ---- 单轴相对增量命令：上游已将度/mm换算为总线0.01单位 ----
        if 1 <= axis <= self.axis_count:
            value = int(msg.position[0])
            if value == 0:
                return
            # 去重签名含 header.stamp：仅抑制同一条指令的回声/重复投递（stamp 相同）。
            # stamp 缺失（=0）时不做去重。
            stamp = msg.header.stamp if msg.header else None
            stamp_nsec = (stamp.sec * 1_000_000_000 + stamp.nanosec) if stamp else 0
            stamp_nsec = stamp_nsec or None
            module_id = int(msg.module_id)
            sig = (module_id, device_id, value, stamp_nsec)
            if stamp_nsec is not None and sig == self.last_sent:
                self.get_logger().info("↪️ 轴%d 重复指令（stamp 相同，增量 %d）已抑制" % (axis, value))
                return
            with self.seg_bind_lock:
                seg = self.seg_bind.get(module_id)
            if seg is None:
                self.get_logger().error("⛔ 模块%d 未完成 SEG 绑定，拒绝轴%d 运动指令" % (module_id, axis))
                return
            frames = self._enqueue_axis_delta(module_id, axis, value, seg)
            self.last_sent = sig
            unit = "mm" if (axis - 1) % 3 == 2 else "度"
            self.get_logger().info("📤 轴%d 相对增量 %+.2f%s（总线 %+d×0.01）→ 排入 %d 帧" %
                                   (axis, float(msg.position[0]), unit, value, frames))
            return

        self.get_logger().warning(
            "⚠️ device_id=%d 非法（允许 1~%d 轴 / %d~%d 臂级）"
            % (device_id, self.axis_count, self.sensor_arm_base, self.sensor_arm_base + 4)
        )

    # ======================================================================
    # 相对增量分帧队列
    # ======================================================================
    def _split_delta(self, delta_centideg):
        """把一次相对增量按单帧上限 CAN_MAX_DELTA_CENTIDEG 切分为同号帧序列"""
        step = self.max_delta_centideg
        chunks = []
        while abs(delta_centideg) > step:
            chunks.append(step if delta_centideg > 0 else -step)
            delta_centideg -= step if delta_centideg > 0 else -step
        if delta_centideg != 0:
            chunks.append(delta_centideg)
        return chunks

    def _enqueue_axis_delta(self, module_id, axis, delta_centideg, seg):
        """按模块和轴隔离分帧队列，并在每个分帧中固定当时的 SEG。"""
        chunks = self._split_delta(int(delta_centideg))
        if not chunks:
            return 0
        key = (int(module_id), int(axis))
        with self.tx_lock:
            q = self.tx_queues.setdefault(key, deque())
            q.extend((delta, int(seg)) for delta in chunks)
            self.get_logger().info(
                "📥 模块%d 轴%d 增量 %+d 拆为 %d 帧，队列剩余 %d 帧"
                % (module_id, axis, delta_centideg, len(chunks), len(q))
            )
        return len(chunks)

    def _clear_axis_queue(self, axis, module_id=None):
        """清空指定轴的一个模块队列；未给模块时清空该轴所有模块队列。"""
        with self.tx_lock:
            keys = [k for k in self.tx_queues if k[1] == axis and
                    (module_id is None or k[0] == module_id)]
            total = sum(len(self.tx_queues.pop(k)) for k in keys)
        with self.motion_lock:
            if self.motion_inflight and self.motion_inflight['axis'] == axis and \
                    (module_id is None or self.motion_inflight['module_id'] == module_id):
                self.motion_inflight = None
            if self.motion_active and self.motion_active['axis'] == axis and \
                    (module_id is None or self.motion_active['module_id'] == module_id):
                self.motion_active = None
        if total:
            self.get_logger().warning("🗑️ 模块%s 轴%d 待发增量分帧已清空（%d 帧）" %
                                      (module_id if module_id is not None else "全部", axis, total))

    def _clear_module_queues(self, module_id):
        """模块安全停/解绑时清空该模块所有待发和在途分帧。"""
        with self.tx_lock:
            keys = [k for k in self.tx_queues if k[0] == module_id]
            total = sum(len(self.tx_queues.pop(k)) for k in keys)
        with self.motion_lock:
            if self.motion_inflight and self.motion_inflight['module_id'] == module_id:
                self.motion_inflight = None
            if self.motion_active and self.motion_active['module_id'] == module_id:
                self.motion_active = None
        if total:
            self.get_logger().warning("🗑️ 模块%d 待发增量分帧已清空（%d 帧）" % (module_id, total))

    def _complete_motion(self, seg, axis):
        """到位或停止事件完成当前已接受的运动，开放下一分帧。"""
        with self.motion_lock:
            if self.motion_active and self.motion_active['seg'] == seg and self.motion_active['axis'] == axis:
                self.motion_active = None

    def _clear_all_queues(self):
        """清空全部轴待发的增量分帧（急停时调用）"""
        with self.tx_lock:
            total = sum(len(q) for q in self.tx_queues.values())
            self.tx_queues.clear()
        with self.motion_lock:
            self.motion_inflight = None
            self.motion_active = None
            self.motion_retry_at = 0.0
        if total:
            self.get_logger().warning("🗑️ 已清空全部待发增量分帧（%d 帧）" % (total,))

    def _try_send_next(self, key):
        """全局只允许一条运动在途；收到接受ACK及后续到位/停止后再发送下一帧。"""
        now = time.monotonic()
        with self.motion_lock:
            if self.motion_inflight is not None or self.motion_active is not None or now < self.motion_retry_at:
                return False
        with self.tx_lock:
            q = self.tx_queues.get(key)
            if not q:
                return False
            delta, seg = q[0]
        module_id, axis = key
        with self.seg_bind_lock:
            current_seg = self.seg_bind.get(module_id)
        if current_seg is None or current_seg != seg:
            self._clear_module_queues(module_id)
            self.get_logger().error("⛔ 模块%d 绑定已失效或SEG变化，丢弃旧运动队列" % module_id)
            return False
        can_id = self._build_id(self.PRI_MOTION, self.GRP_MOTION_CMD,
                                self.master_node, axis, self.DIR_DOWN, 1, seg=seg)
        payload = struct.pack('>hH', int(delta), self.default_speed)
        pending = {'module_id': module_id, 'axis': axis, 'seg': seg,
                   'delta': int(delta), 'sent_at': time.monotonic()}
        with self.motion_lock:
            if self.motion_inflight is not None or self.motion_active is not None:
                return False
            self.motion_inflight = pending
        with self.tx_lock:
            q = self.tx_queues.get(key)
            if not q or q[0] != (delta, seg):
                with self.motion_lock:
                    if self.motion_inflight is pending:
                        self.motion_inflight = None
                return False
            q.popleft()
            if not q:
                del self.tx_queues[key]
        if self._send_can_frame(can_id, payload):
            unit = "0.01mm" if (axis - 1) % 3 == 2 else "0.01°"
            self.get_logger().info("📤 轴%d 相对增量 %+d(%s) → 0x%08X（SEG=%d）" % (axis, delta, unit, can_id, seg))
            return True
        # 发送失败：保留队首分帧；若已知总线异常，读线程负责重连后再试。
        with self.motion_lock:
            if self.motion_inflight is pending:
                self.motion_inflight = None
        with self.tx_lock:
            self.tx_queues.setdefault(key, deque()).appendleft((delta, seg))
        return False

    def _flush_tx_queues(self):
        """周期扫描等待队列；同时只保留一个待应答或运动中的分帧。"""
        with self.motion_lock:
            if self.motion_inflight is not None and \
                    time.monotonic() - self.motion_inflight['sent_at'] > self.motion_ack_timeout:
                pending = self.motion_inflight
                self.motion_inflight = None
                self.motion_active = {'module_id': pending['module_id'], 'axis': pending['axis'],
                                      'seg': pending['seg'], 'uncertain': True}
                self.get_logger().error("⛔ 模块%d 轴%d 运动ACK超时，结果未知；需先停止或人工核实" %
                                        (pending['module_id'], pending['axis']))
                return
        with self.tx_lock:
            keys = list(self.tx_queues.keys())
        for key in keys:
            if self._try_send_next(key):
                break

    def on_home_cmd(self, msg):
        """/control/home_cmd：回零命令，position=[home_mode]（0x01=回零, 0x02=清除基准）"""
        device_id = int(msg.device_id)
        if not msg.position:
            return
        axis = device_id
        if not (1 <= axis <= self.axis_count):
            self.get_logger().warning("⚠️ 回零指令 device_id=%d 非法（允许轴号 1~%d）" % (device_id, self.axis_count))
            return
        if not self.home_supported:
            # 台架实测：下发回零帧固件固定返回 Result=3（参数越界），故不下发 CAN 帧，仅回执失败
            self.get_logger().error("🏠 轴%d 回零不受固件支持（Result=3 参数越界），已拒绝且未下发 CAN 帧" % (axis,))
            self.pub_cmd_ack.publish(CmdAck(
                header=self._header(int(msg.module_id)), module_id=msg.module_id, device_id=axis,
                ack_msg=4, result=3, detail=0))
            return
        module_id = int(msg.module_id)  # 新契约：module_id 本身即目标 SEG
        with self.seg_bind_lock:
            seg = self.seg_bind.get(module_id)
        if seg is None:
            self.get_logger().error("⛔ 模块%d 未绑定，拒绝下发回零命令" % module_id)
            return
        home_mode = int(msg.position[0]) & 0xFF
        can_id = self._build_id(self.PRI_MOTION, self.GRP_MOTION_CMD,
                                self.master_node, axis, self.DIR_DOWN, 4, seg=seg)
        self._send_can_frame(can_id, bytes([home_mode]))
        self.get_logger().info("🏠 轴%d 回零命令 mode=0x%02X → 0x%08X" % (axis, home_mode, can_id))

    # ======================================================================
    # 接收：CAN 帧 → ROS 话题
    # ======================================================================
    def _header(self, module_id=None):
        frame_id = "" if module_id is None else "module_%d" % int(module_id)
        return Header(stamp=self.get_clock().now().to_msg(), frame_id=frame_id)

    def _now_seconds(self):
        return self.get_clock().now().nanoseconds / 1_000_000_000.0

    # ======================================================================
    # 会话式模块确认：领号段 CAN 帧桥接（唯一 CAN 出入口）
    # ======================================================================
    def _handle_uid_frame(self, can_id, data):
        """解析领号段上行帧：未编号宣告 / 组号确认 / 臂位确认，转发给模块确认节点"""
        if can_id == self.UID_CONFIRM_ID and len(data) >= 8:
            # 组号确认：data[0..6]=Uid56，data[7]=(SEG<<4)|Result；arm=0 标记本帧为组号确认
            uid56 = int.from_bytes(data[0:7], 'big')
            seg, result = data[7] >> 4, data[7] & 0xF
            if not (0 <= seg <= 14):
                self.get_logger().warning("⚠️ 组号确认包含非法 SEG=%d，跳过" % seg)
                return
            self.pub_seg_confirm.publish(SegConfirm(
                header=self._header(seg), module_id=seg, device_id=0,
                uid56=uid56, seg=seg, result=result, arm=0, axis_base=0))
            self.get_logger().info("🤝 组号确认：UID56=%X SEG=%d Result=%d" % (uid56, seg, result))
            return
        if can_id == self.UID_ARM_CONFIRM_ID and len(data) >= 8:
            # 臂位确认：data[0..6]=Uid56，data[7]=(ARM<<4)|AxisBase；seg 按 MSG 契约填0
            uid56 = int.from_bytes(data[0:7], 'big')
            arm, axis_base = data[7] >> 4, data[7] & 0xF
            with self.uid_seg_lock:
                module_seg = self.uid_seg.get(uid56)
            if module_seg is None:
                self.get_logger().warning("⚠️ 臂位确认 UID56=%X 无对应绑定会话，跳过" % uid56)
                return
            self.pub_seg_confirm.publish(SegConfirm(
                header=self._header(module_seg), module_id=module_seg, device_id=0,
                uid56=uid56, seg=0, result=0, arm=arm, axis_base=axis_base))
            self.get_logger().info("🤝 臂位确认：UID56=%X ARM=%d AxisBase=%d" % (uid56, arm, axis_base))
            return
        if self.UID_ANNOUNCE_BASE <= can_id <= self.UID_ANNOUNCE_MAX \
                and (can_id - self.UID_ANNOUNCE_BASE) % 4 == 0 and len(data) >= 8:
            # 未编号宣告：data[0]=DeviceType，data[1..7]=UID 低 56 位（大端）
            slot = (can_id - self.UID_ANNOUNCE_BASE) // 4
            uid56 = int.from_bytes(data[1:8], 'big')
            self.pub_uid_announce.publish(UidAnnounce(
                header=self._header(), device_type=data[0], uid56=uid56, slot=slot))
            self.get_logger().info("📢 未编号宣告：槽%d 类型=0x%02X UID56=%X" % (slot, data[0], uid56))

    def on_seg_assign(self, msg):
        """模块确认节点的绑定请求 → 发绑定帧 0x15BC0020（UID56 大端 7 字节 + (SEG<<3)|(ARM-1)）"""
        seg, arm = int(msg.seg), int(msg.arm)
        if not (0 <= seg <= 14):
            self.get_logger().warning("⚠️ 绑定 SEG=%d 非法（0~14），已丢弃" % (seg,))
            return
        if not (1 <= arm <= 5):
            self.get_logger().warning("⚠️ 绑定 ARM=%d 非法（1~5），已丢弃" % (arm,))
            return
        uid56 = int(msg.target_uid56) & 0x00FFFFFFFFFFFFFF
        data = uid56.to_bytes(7, 'big') + bytes([((seg & 0xF) << 3) | ((arm - 1) & 0x7)])
        if self._send_can_frame(self.UID_ASSIGN_ID, data):
            with self.uid_seg_lock:
                self.uid_seg[uid56] = seg
            self.get_logger().info(
                "📤 组号+臂位绑定 → UID56=%X SEG=%d ARM=%d（起始AXIS=%d）"
                % (uid56, seg, arm, (arm - 1) * 3 + 1)
            )

    def on_status_query(self, msg):
        """模块状态查询 → 广播帧 0x00000020（DLC=4，Token uint32 大端）；position=[token]"""
        if not msg.position:
            return
        token = int(msg.position[0]) & 0xFFFFFFFF
        if self._send_can_frame(self.STATUS_QUERY_ID, token.to_bytes(4, 'big')):
            self.get_logger().info("🔎 模块状态查询 → 0x%08X Token=0x%08X" % (self.STATUS_QUERY_ID, token))

    def _handle_status_resp(self, can_id, data):
        """状态应答 0x00002060+(SEG<<18)：解析电机掩码/模块状态并转发 ModuleStatus"""
        if len(data) < 8:
            self.get_logger().warning("⚠️ 状态应答帧长度不足（DLC=%d），跳过" % (len(data),), throttle_duration_sec=10.0)
            return
        frame_seg = (can_id >> 18) & 0xF
        raw_seg = data[1]
        if raw_seg not in range(15):
            self.get_logger().warning("⚠️ 状态应答包含非法绑定SEG=%d，跳过" % raw_seg)
            return
        # 绑定态以当前握手会话为准；raw SEG=0 既可能是合法SEG，也可能是未绑定默认值。
        with self.seg_bind_lock:
            is_bound = raw_seg in self.seg_bind.values()
        status = 1 if is_bound else 0
        normalized_seg = raw_seg if status else 0
        m = ModuleStatus(header=self._header(frame_seg), module_id=frame_seg, device_id=0,
                         seg=normalized_seg, status=status,
                         arm_slot=data[2] >> 4, axis_base=data[2] & 0xF,
                         exist_mask=data[3], ready_mask=data[4], module_state=data[5],
                         token=struct.unpack_from('>H', data, 6)[0])
        self.pub_module_status.publish(m)
        self.get_logger().info(
            "📋 状态应答 SEG=%d（数据段SEG=%s ARM=%d AxisBase=%d）"
            "存在=0x%02X 就绪=0x%02X 状态=0x%02X Token=0x%04X"
            % (
                frame_seg,
                "未绑定" if m.status == 0 else str(m.seg),
                m.arm_slot,
                m.axis_base,
                m.exist_mask,
                m.ready_mask,
                m.module_state,
                m.token,
            )
        )

    def on_seg_bind(self, msg):
        """握手成功后的SEG状态同步；新契约要求module_id与position中的SEG一致。"""
        module_id = int(msg.module_id)
        if not (0 <= module_id <= 14):
            self.get_logger().warning("⚠️ 绑定消息module_id=%d不是合法SEG，已丢弃" % module_id)
            return
        if not msg.position:
            return
        seg = int(msg.position[0])
        with self.seg_bind_lock:
            if seg < 0:
                old = self.seg_bind.pop(module_id, None)
                self.get_logger().warning("🔗 SEG%d 解除绑定（原状态=%s）" % (module_id, old))
                self._clear_module_queues(module_id)
                with self.uid_seg_lock:
                    self.uid_seg = {uid: bound_seg for uid, bound_seg in self.uid_seg.items()
                                    if bound_seg != old}
                return
            if seg > 14:
                self.get_logger().warning("⚠️ 模块%d 绑定 SEG=%d 非法（0~14），已丢弃" % (module_id, seg))
                return
            if seg != module_id:
                self.get_logger().error("⛔ module_id=%d 与绑定SEG=%d不一致；请先适配绑定发布方" %
                                        (module_id, seg))
                return
            self.seg_bind[module_id] = module_id
        self.get_logger().info("🔗 SEG%d 已确认绑定" % module_id)

    def _parse_can_frame(self, msg):
        if not msg.is_extended_id or getattr(msg, 'is_remote_frame', False) or \
                getattr(msg, 'is_error_frame', False):
            return
        # 领号段（0x15BC00xx）：会话式模块确认协议，独立处理，不走 V2 位域分派
        if (msg.arbitration_id & self.UID_FRAME_MASK) == self.UID_FRAME_BASE:
            self._handle_uid_frame(msg.arbitration_id, bytes(msg.data))
            return
        # 模块状态应答（0x00002060 + SEG<<18）：先于 V2 位域分派拦截
        if (msg.arbitration_id & self.STATUS_RESP_MASK) == self.STATUS_RESP_BASE:
            frame_seg = (msg.arbitration_id >> 18) & 0xF
            if frame_seg > 14:
                self.get_logger().warning("⚠️ 状态应答包含非法SEG=%d，跳过" % frame_seg)
                return
            self._handle_status_resp(msg.arbitration_id, bytes(msg.data))
            return
        f = self._parse_id(msg.arbitration_id)
        grp, seg, node, axis, direction, mnum, data = (
            f["grp"], f["seg"], f["node"], f["axis"], f["dir"], f["msg"], bytes(msg.data))
        # device_id 不承载 NODE；节点级事件的 device_id 恒为0。
        device_id = axis
        # module_id 直接取 CAN 帧 SEG 位域（模块号由帧自带，不做静态配置）
        module_id = seg
        if module_id > 14:
            self.get_logger().warning("⚠️ 收到非法SEG=%d的CAN帧，已丢弃" % module_id,
                                      throttle_duration_sec=10.0)
            return

        # ---------------- GRP=0 系统与安全 ----------------
        if grp == self.GRP_SYSTEM:
            if direction == self.DIR_PERIODIC:
                if mnum == 0:                                    # 心跳 DLC=8
                    # 下位机暂未做心跳机制，心跳登记/恢复/转发逻辑先注释（恢复时取消注释即可）
                    pass
                    # state = data[0]
                    # run_mask = struct.unpack_from('>I', b'\x00' + data[1:4])[0] if len(data) >= 4 else 0
                    # base_mask = struct.unpack_from('>I', b'\x00' + data[4:7])[0] if len(data) >= 7 else 0
                    # self.node_heartbeats[node] = {"time": self._now_seconds(),
                    #                               "state": state, "run": run_mask, "base": base_mask}
                    # self.node_lost.discard(node)
                    # self.pub_heartbeat.publish(Heartbeat(
                    #     header=self._header(module_id), module_id=module_id, device_id=0, node=node,
                    #     state=state, run_axis_mask=run_mask, base_valid_mask=base_mask))
                elif mnum == 1:                                  # 看门狗告警
                    if len(data) >= 2:
                        self.get_logger().error("🚨 节点%d 看门狗告警 Src=%d Action=%d" % (node, data[0], data[1]))
                        self._archive_event(module_id, 0, self.EVT_WDG_WARN,
                                            {"node": node, "src": data[0], "action": data[1]},
                                            "下位机看门狗告警", node=node)
                elif mnum == 2:                                  # 节点故障
                    if len(data) >= 4:
                        self.get_logger().error(
                            "❌ 节点%d 故障 Err=%d Sev=%d TEC=%d REC=%d"
                            % (node, data[0], data[1], data[2], data[3])
                        )
                        self._archive_event(module_id, 0, self.EVT_NODE_FAULT,
                                            {"node": node, "err": data[0], "sev": data[1],
                                             "tec": data[2], "rec": data[3]},
                                            "节点故障", node=node)
                elif mnum == 3:                                  # 启动握手
                    if len(data) >= 4:
                        self.get_logger().info(
                            "🤝 节点%d 上线 v%d.%d.%d type=%d"
                            % (node, data[0], data[1], data[3], data[2])
                        )
                        self._archive_event(module_id, 0, self.EVT_BOOT,
                                            {"node": node, "ver_major": data[0], "ver_minor": data[1],
                                             "ver_patch": data[3], "node_type": data[2]},
                                            "节点上线握手", node=node)
            elif direction == self.DIR_EVENT and mnum == 0:      # 吸盘失压（PRI=0 臂级）
                if not (21 <= axis <= 25) or len(data) < 6:
                    self.get_logger().warning("⚠️ 失压帧AXIS/DLC无效（AXIS=%d DLC=%d），跳过" % (axis, len(data)))
                    return
                pressure_raw = struct.unpack_from('>i', data, 0)[0]
                loss_th = struct.unpack_from('>H', data, 4)[0]
                pressure_id = axis + 10
                self.pub_vacuum_loss.publish(VacuumLoss(
                    header=self._header(module_id), module_id=module_id, device_id=pressure_id,
                    pressure_raw=pressure_raw, loss_threshold=loss_th))
                self.get_logger().error(
                    "🌀 吸盘失压 臂=%d pressure=%d threshold=%d"
                    % (axis - 20, pressure_raw, loss_th)
                )
                self._archive_event(module_id, pressure_id, self.EVT_VACUUM_LOSS,
                                    {"pressure_raw": pressure_raw, "loss_threshold": loss_th},
                                    "吸盘失压", node=node)
            return

        # ---------------- GRP=2 运动反馈 ----------------
        if grp == self.GRP_MOTION_FB and direction == self.DIR_PERIODIC:
            if mnum == 0:                                        # 单轴角度 int32 (0.01°)
                if not (1 <= axis <= self.axis_count) or len(data) < 4:
                    self.get_logger().warning("⚠️ 轴角度帧AXIS/DLC无效（AXIS=%d DLC=%d），跳过" % (axis, len(data)))
                    return
                angle = struct.unpack_from('>i', data, 0)[0]
                self._dispatch_axis_feedback(module_id, device_id, axis, angle)
                self._archive_axis_angle_throttled(module_id, device_id, angle)
            elif mnum == 3:                                      # 轴状态字 DLC=4
                if not (1 <= axis <= self.axis_count) or len(data) < 4:
                    self.get_logger().warning("⚠️ 轴状态帧AXIS/DLC无效（AXIS=%d DLC=%d），跳过" % (axis, len(data)))
                    return
                status_bits = struct.unpack_from('>H', data, 0)[0]
                axis_state = data[2]
                base_valid = (status_bits >> 8) & 0x01
                self.pub_axis_status.publish(AxisStatus(
                    header=self._header(module_id), module_id=module_id, device_id=device_id,
                    status_bits=status_bits, axis_state=axis_state, base_valid=base_valid))
            elif mnum == 4:                                      # 位置打包上报 DLC=8
                if len(data) < 8:
                    self.get_logger().warning(
                        "⚠️ 位置打包帧长度不足（DLC=%d），跳过" % (len(data),),
                        throttle_duration_sec=10.0,
                    )
                    return
                start_axis = data[0]
                axis_count = data[1]
                if not (1 <= axis_count <= 3) or start_axis < 1 or start_axis + axis_count - 1 > self.axis_count:
                    self.get_logger().warning("⚠️ 位置打包帧轴范围无效（start=%d count=%d），跳过" %
                                              (start_axis, axis_count))
                    return
                for i in range(axis_count):
                    off = 2 + i * 2
                    if off + 2 > len(data):
                        break
                    a = struct.unpack_from('>h', data, off)[0]
                    ax = start_axis + i
                    did = ax
                    self._dispatch_axis_feedback(module_id, did, ax, a)
            elif mnum == 5:                                      # 命令应答 DLC=3
                if len(data) < 3:
                    self.get_logger().warning("⚠️ 命令应答帧长度不足（DLC=%d），跳过" % len(data))
                    return
                ack_msg, result, detail = data[0], data[1], data[2]
                pending = None
                with self.motion_lock:
                    candidate = self.motion_inflight
                    if candidate and candidate['seg'] == module_id and candidate['axis'] == axis and ack_msg == 1:
                        pending = candidate
                        self.motion_inflight = None
                        if result == 0:
                            self.motion_active = pending
                        elif result == 1:
                            self.motion_retry_at = time.monotonic() + self.motion_busy_retry_delay
                        else:
                            self.motion_active = None
                if pending and result == 1:
                    key = (pending['module_id'], pending['axis'])
                    with self.tx_lock:
                        self.tx_queues.setdefault(key, deque()).appendleft((pending['delta'], pending['seg']))
                elif pending and result != 0:
                    self._clear_axis_queue(pending['axis'], pending['module_id'])
                    self.get_logger().error("⛔ 轴%d 运动命令被拒绝 result=%d；该轴剩余分帧已撤销" %
                                            (axis, result))
                self.pub_cmd_ack.publish(CmdAck(
                    header=self._header(module_id), module_id=module_id, device_id=device_id,
                    ack_msg=ack_msg, result=result, detail=detail))
                self._archive_event(module_id, device_id, self.EVT_CMD_ACK,
                                    {"ack_msg": ack_msg, "result": result, "detail": detail},
                                    "命令应答", node=node)
                if result != 0:
                    self.get_logger().warning(
                        "📝 轴%d 命令应答 result=%d %s（ack_msg=%d detail=%d）"
                        % (axis, result, self.ACK_RESULT_TEXT.get(result, "未知结果码"), ack_msg, detail)
                    )
            return

        # ---------------- GRP=3 事件通知 ----------------
        if grp == self.GRP_EVENT and direction == self.DIR_EVENT:
            if not (1 <= axis <= self.axis_count):
                self.get_logger().warning("⚠️ 轴事件AXIS=%d不在1~%d，跳过" % (axis, self.axis_count))
                return
            if mnum == 0:                                        # 到位通知 DLC=8
                if len(data) < 8:
                    self.get_logger().warning("⚠️ 到位通知帧长度不足（DLC=%d），跳过" % len(data))
                    return
                angle = struct.unpack_from('>i', data, 0)[0]
                pos_err = struct.unpack_from('>h', data, 4)[0]
                sb = data[6]
                fl = data[7]
                self.pub_arrive.publish(ArriveNotification(
                    header=self._header(module_id), module_id=module_id, device_id=device_id,
                    angle=angle, pos_error=pos_err, status_bits=sb, flags=fl))
                self._complete_motion(module_id, axis)
                self.get_logger().info(
                    "🎯 轴%d 到位 angle=%d(0.01) pos_err=%d status=0x%02X flags=0x%02X"
                    % (axis, angle, pos_err, sb, fl)
                )
                self._archive_event(module_id, device_id, self.EVT_ARRIVE,
                                    {"angle": angle, "pos_error": pos_err,
                                     "status_bits": sb, "flags": fl},
                                    "轴到位", node=node)
            elif mnum == 1:                                      # 停止通知 DLC=2
                if len(data) < 2:
                    self.get_logger().warning(
                        "⚠️ 停止通知帧长度不足（DLC=%d），跳过" % (len(data),),
                        throttle_duration_sec=10.0,
                    )
                    return
                self._complete_motion(module_id, axis)
                self.pub_stop.publish(StopNotification(
                    header=self._header(module_id), module_id=module_id, device_id=device_id,
                    stop_reason=data[0], output_level=data[1]))
                self.get_logger().warning(
                    "🛑 轴%d 停止 reason=%d(1=到位2=急停3=命令停止) output=%d"
                    % (axis, data[0], data[1])
                )
                self._archive_event(module_id, device_id, self.EVT_STOP,
                                    {"stop_reason": data[0], "output_level": data[1]},
                                    "轴停止", node=node)
            elif mnum == 2:                                      # 轴故障事件 DLC=6
                if len(data) < 6:
                    self.get_logger().warning("⚠️ 轴故障帧长度不足（DLC=%d），跳过" % len(data))
                    return
                fault_bits = struct.unpack_from('>H', data, 0)[0]
                la = data[2]
                det = data[3]
                dur = struct.unpack_from('>H', data, 4)[0]
                self.pub_axis_fault.publish(AxisFault(
                    header=self._header(module_id), module_id=module_id, device_id=device_id,
                    fault_bits=fault_bits, local_action=la, detail=det, duration_ms=dur))
                self.get_logger().error("❌ 轴%d 故障 bits=0x%04X" % (axis, fault_bits))
                self._archive_event(module_id, device_id, self.EVT_AXIS_FAULT,
                                    {"fault_bits": fault_bits, "local_action": la,
                                     "detail": det, "duration_ms": dur},
                                    "轴故障", node=node)
            elif mnum == 3:                                      # 回零状态 DLC=6
                if len(data) < 6:
                    self.get_logger().warning(
                        "⚠️ 回零状态帧长度不足（DLC=%d），跳过" % (len(data),),
                        throttle_duration_sec=10.0,
                    )
                    return
                hr = data[0]
                bv = data[1]
                angle = struct.unpack_from('>i', data, 2)[0]
                self.pub_home_status.publish(HomeStatus(
                    header=self._header(module_id), module_id=module_id, device_id=device_id,
                    home_result=hr, base_valid=bv, angle=angle))
                self.get_logger().info("🏠 轴%d 回零 result=%d base_valid=%d angle=%d" % (axis, hr, bv, angle))
                self._archive_event(module_id, device_id, self.EVT_HOME,
                                    {"home_result": hr, "base_valid": bv, "angle": angle},
                                    "回零状态", node=node)
            elif mnum == 4:                                      # 限位事件 DLC=2
                if len(data) < 2:
                    self.get_logger().warning(
                        "⚠️ 限位事件帧长度不足（DLC=%d），跳过" % (len(data),),
                        throttle_duration_sec=10.0,
                    )
                    return
                self.pub_limit_event.publish(LimitEvent(
                    header=self._header(module_id), module_id=module_id, device_id=device_id,
                    limit_type=data[0], output_level=data[1]))
                self.get_logger().warning("⚠️ 轴%d 限位 type=%d" % (axis, data[0]))
                self._archive_event(module_id, device_id, self.EVT_LIMIT,
                                    {"limit_type": data[0], "output_level": data[1]},
                                    "限位触发", node=node)
            return

        # ---------------- GRP=4 传感器（臂级 axis 21~25）----------------
        if grp == self.GRP_SENSOR:
            if not (21 <= axis <= 25):
                self.get_logger().warning("⚠️ 传感器帧AXIS=%d不在21~25，跳过" % axis,
                                          throttle_duration_sec=10.0)
                return
            if direction == self.DIR_PERIODIC:
                if mnum == 0:                                    # 压力上报 DLC=6
                    if len(data) < 6:
                        self.get_logger().warning("⚠️ 压力帧长度不足（DLC=%d），跳过" % len(data))
                        return
                    pressure_raw = struct.unpack_from('>i', data, 0)[0]
                    pressure_n = pressure_raw / 1000.0 * self.pressure_g_to_n
                    pressure_id = axis + 10
                    self.sensor_seq = (self.sensor_seq + 1) & 0xFF
                    self.pub_pressure.publish(SensorCmd(
                        header=self._header(module_id), module_id=module_id, device_id=pressure_id,
                        id=self.sensor_seq, position=[float(pressure_n)]))
                    self._archive_sensor(module_id, pressure_id, pressure_n, "压力传感器数据(N)")
                elif mnum == 1:                                  # 角速度 int16×3
                    if len(data) < 6:
                        self.get_logger().warning("⚠️ IMU角速度帧长度不足（DLC=%d），跳过" % len(data))
                        return
                    gx, gy, gz = struct.unpack_from('>hhh', data, 0)
                    self._cache_imu(axis, module_id, gyro=(gx, gy, gz))
                elif mnum == 2:                                  # 加速度 int16×3
                    if len(data) < 6:
                        self.get_logger().warning("⚠️ IMU加速度帧长度不足（DLC=%d），跳过" % len(data))
                        return
                    ax, ay, az = struct.unpack_from('>hhh', data, 0)
                    self._cache_imu(axis, module_id, accel=(ax, ay, az))
            elif direction == self.DIR_EVENT and mnum == 0:      # 通道停止通知
                if not data:
                    self.get_logger().warning("⚠️ 传感器停止帧缺少StopMask，跳过")
                    return
                self.get_logger().info("🔌 臂级传感器 axis=%d 停止 StopMask=0x%02X" % (axis, data[0]))
            return

        # ---------------- GRP=6 诊断 ----------------
        if grp == self.GRP_DIAG and direction == self.DIR_PERIODIC and mnum == 1:
            if len(data) < 2:
                self.get_logger().warning("⚠️ 诊断帧长度不足（DLC=%d），跳过" % len(data))
                return
            self.get_logger().warning(
                "🩺 CAN 链路 节点%d TEC=%d REC=%d" % (node, data[0], data[1]),
                throttle_duration_sec=10.0,
            )

    def _dispatch_axis_feedback(self, module_id, device_id, axis, angle):
        """发布MSG规定的物理单位位置，并按模块和轴限频。"""
        now = time.monotonic()
        key = (module_id, device_id)
        prev = self.fb_pub_cache.get(key)
        if prev is not None and (now - prev[1]) < 0.02:
            return
        self.fb_pub_cache[key] = (angle, now)
        fb = Feedback(header=self._header(module_id), module_id=module_id,
                      device_id=device_id, position=[float(angle) / 100.0])
        self.pub_all_feedback.publish(fb)

    # ---------- IMU 两帧合并（臂级）----------
    def _cache_imu(self, axis, module_id, gyro=None, accel=None):
        now = time.monotonic()
        key = (module_id, axis)
        c = self.imu_cache.setdefault(key, {})
        if gyro is not None:
            c["gyro"] = gyro
            c["gyro_ts"] = now
        if accel is not None:
            c["accel"] = accel
            c["accel_ts"] = now
        if "gyro" in c and "accel" in c:
            if abs(c["gyro_ts"] - c["accel_ts"]) > 0.2:
                if c["gyro_ts"] < c["accel_ts"]:
                    c.pop("gyro", None)
                    c.pop("gyro_ts", None)
                else:
                    c.pop("accel", None)
                    c.pop("accel_ts", None)
                return
            gx, gy, gz = c.pop("gyro")
            ax, ay, az = c.pop("accel")
            c.pop("gyro_ts", None)
            c.pop("accel_ts", None)
            device_id = axis + 15
            m = GyroFeedback(header=self._header(module_id), module_id=module_id, device_id=device_id)
            m.gyro_x, m.gyro_y, m.gyro_z = (v * self.gyro_scale for v in (gx, gy, gz))
            m.accel_x, m.accel_y, m.accel_z = (v * self.acc_scale for v in (ax, ay, az))
            self.pub_gyro.publish(m)
            self._archive_gyro(module_id, device_id, m)

    # ======================================================================
    # 心跳看门狗
    # 下位机暂未做心跳机制，超时急停巡检逻辑整体注释（恢复时连同上方 Timer 一起取消注释）
    # ======================================================================
    # def _heartbeat_watchdog(self, event):
    #     now = self._now_seconds()
    #     for node in range(1, self.node_count + 1):
    #         hb = self.node_heartbeats.get(node)
    #         if hb is None:
    #             continue
    #         if now - hb["time"] > self.heartbeat_timeout and node not in self.node_lost:
    #             self.node_lost.add(node)
    #             self.get_logger().error(
    #                 "🚨 节点%d 心跳超时 %.0fms，广播急停！" % (node, self.heartbeat_timeout * 1000)
    #             )
    #             self._clear_all_queues()
    #             self._send_can_frame(0x00000000, bytes([0x01]))

    # ======================================================================
    # 数据库归档
    # ======================================================================
    def _init_archive_db(self):
        self.db_lock = threading.Lock()
        self.db_dirty = False
        self.db_queue = queue.Queue(maxsize=10000)
        self.db_worker_stop = threading.Event()
        db_path = resolve_db_path(self.get_logger())
        self.db_conn = sqlite3.connect(db_path, check_same_thread=False)
        self.db_conn.execute("PRAGMA journal_mode=WAL;")
        # 统一归档到 Sensor_logs（传感器日志表，包括电机在内）
        # 结构与 sqlite_create_ros2.py 的 V2 DDL 保持一致（自增 Sensor_log_id 主键），
        # 这样没跑建库脚本的离线机器自建出来的表也能被后端 ORM 正确读取。
        self.db_conn.executescript("""
            CREATE TABLE IF NOT EXISTS Sensor_logs (
                Sensor_log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                Create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                Creator_id INTEGER NOT NULL,
                Work_id INTEGER NOT NULL,
                Sensor_id INTEGER NOT NULL,
                Is_read INTEGER NOT NULL,
                Data TEXT NOT NULL,
                Del_flag BOOL DEFAULT false,
                Notes TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_sensor_logs_sensor_time ON Sensor_logs(Sensor_id, Create_time);

            -- 事件日志表：到位/停止/故障/回零/限位/命令应答/失压/系统事件
            CREATE TABLE IF NOT EXISTS Can_event_log (
                Create_time DATETIME NOT NULL,
                Module_id INTEGER NOT NULL,
                Device_id INTEGER NOT NULL,
                Node INTEGER NOT NULL,
                Event_type INTEGER NOT NULL,
                Creator_id INTEGER NOT NULL DEFAULT 1,
                Work_id INTEGER NOT NULL DEFAULT 1,
                Is_read INTEGER NOT NULL DEFAULT 1,
                Data TEXT NOT NULL,
                Del_flag BOOL DEFAULT false,
                Notes TEXT,
                PRIMARY KEY (Create_time, Device_id, Node, Event_type, Module_id)
            );
            CREATE INDEX IF NOT EXISTS idx_event_time ON Can_event_log(Create_time);
            CREATE INDEX IF NOT EXISTS idx_event_device ON Can_event_log(Device_id, Event_type);
        """)
        self.db_conn.commit()
        # Sensor_logs.Sensor_id 是外键，必须存 Sensors 自增主键（代理键），不能存 device_id；
        # 库里没有 Sensors（未跑建库脚本）时无从反查，直接禁用 Sensor_logs 归档并告警一次。
        self._sensor_pk_cache = {}
        self._sensors_ready = self.db_conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='Sensors'").fetchone() is not None
        if not self._sensors_ready:
            self.get_logger().warning(
                "⚠️ 库中缺少 Sensors 表，Sensor_logs 归档已禁用"
                "（请先跑 sqlite_create_ros2.py 建 V2 库）")
        self.db_timer = self.create_timer(1.0, self._sync_db)
        self.db_thread = threading.Thread(target=self._db_writer_loop, name='hardware-db-writer', daemon=True)
        self.db_thread.start()
        self.get_logger().info(f"🗄️ CAN 数据归档库已连接（Sensor_logs + Can_event_log）：{db_path}")

    def _sensor_pk(self, module_id, device_id):
        """返回 `Sensors` 的自增主键 `Sensor_id`（代理键），供 `Sensor_logs.Sensor_id` 外键使用。

        `device_id` 是协议里的 V2 实体号（轴 1~15 / 臂 21~25 / 压力 31~35 / IMU 36~40），
        与 `Sensors.Sensor_id` 不是同一域，直接写进外键列会让归档行指向不存在的传感器。
        这里按 `Device_id` 反查：多模块共用同一 device_id 时用 `Module_id`(=CAN SEG) 收窄，
        仍未登记或命中多行则返回 None（该条归档丢弃，只告警一次）。
        """
        if not self._sensors_ready:
            return None
        key = (int(module_id), int(device_id))
        if key in self._sensor_pk_cache:
            return self._sensor_pk_cache[key]
        rows = self.db_conn.execute(
            "SELECT Sensor_id FROM Sensors WHERE Device_id=? AND Del_flag=0",
            (int(device_id),)).fetchall()
        if len(rows) > 1:
            rows = self.db_conn.execute(
                "SELECT Sensor_id FROM Sensors WHERE Device_id=? AND Module_id=? AND Del_flag=0",
                (int(device_id), int(module_id))).fetchall()
        if len(rows) != 1:
            self._sensor_pk_cache[key] = None
            self.get_logger().warning(
                f"⚠️ Sensors 未登记或命中 {len(rows)} 行（module={module_id}, device={device_id}），"
                "该条 Sensor_logs 归档跳过", throttle_duration_sec=60.0)
            return None
        sensor_pk = int(rows[0][0])
        self._sensor_pk_cache[key] = sensor_pk
        return sensor_pk

    def _insert_sensor_log(self, module_id, device_id, payload, note):
        """写入 Sensor_logs：Is_read=1（上行），具体数据以 JSON 存入 Data 字段"""
        sensor_pk = self._sensor_pk(module_id, device_id)
        if sensor_pk is None:
            return
        createtime = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")
        data_json = json.dumps(payload, ensure_ascii=False)
        self.db_conn.execute(
            "INSERT INTO Sensor_logs (Create_time, Creator_id, Work_id, Sensor_id, Is_read, Data, Del_flag, Notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (createtime, 1, 1, sensor_pk, 1, data_json, 0, note))
        self.db_dirty = True

    def _archive_sensor(self, module_id, device_id, value, note):
        """归档轴角度/压力等单值上行数据到 Sensor_logs；module_id 取 CAN 帧 SEG"""
        self._enqueue_db('sensor', (module_id, device_id, {
            "module_id": module_id, "device_id": device_id, "value": float(value)}, note))

    def _archive_axis_angle_throttled(self, module_id, device_id, angle):
        """轴位置归档限频：独立于角度变化，每个(module_id, device_id)最多1Hz

        下位机按 DIR_PERIODIC 高频（实测 ~1kHz）上报位置，逐帧落库会让
        Sensor_logs 每分钟增加数万行并长期持有 SQLite 写锁，导致后端与各
        轴节点写库超时（database is locked）。
        """
        key = (module_id, device_id)
        now = time.monotonic()
        prev = self.fb_archive_cache.get(key)
        if prev is not None and (now - prev[1]) < 1.0:
            return
        self.fb_archive_cache[key] = (angle, now)
        self._archive_sensor(module_id, device_id, angle / 100.0, "轴位置反馈(度/mm)")

    def _archive_gyro(self, module_id, device_id, m):
        """归档 IMU（加速度+角速度，已换算物理单位）上行数据到 Sensor_logs"""
        self._enqueue_db('sensor', (module_id, device_id, {
            "module_id": module_id,
            "device_id": device_id,
            "acc_x": m.accel_x, "acc_y": m.accel_y, "acc_z": m.accel_z,
            "gyro_x": m.gyro_x, "gyro_y": m.gyro_y, "gyro_z": m.gyro_z
        }, "IMU惯性数据"))

    def _insert_event_log(self, module_id, device_id, event_type, payload, note, node, create_time):
        """写入 Can_event_log：Is_read=1（上行），事件详情以 JSON 存入 Data 字段"""
        data_json = json.dumps(payload, ensure_ascii=False)
        self.db_conn.execute(
            "INSERT INTO Can_event_log"
            " (Create_time, Module_id, Device_id, Node, Event_type, Creator_id, Work_id, Is_read, Data, Del_flag, Notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (create_time, module_id, device_id, node, event_type, 1, 1, 1, data_json, 0, note))
        self.db_dirty = True

    def _archive_event(self, module_id, device_id, event_type, payload, note, node=0):
        """归档事件类上行数据到 Can_event_log；module_id 取 CAN 帧 SEG"""
        # 在入队时记下收到事件的时间，避免后台队列延迟改变事件发生时间。
        create_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")
        self._enqueue_db('event', (module_id, device_id, event_type, payload, note, node, create_time))

    def _enqueue_db(self, kind, args):
        try:
            self.db_queue.put_nowait((kind, args))
        except queue.Full:
            self.get_logger().error("数据库归档队列已满，丢弃%s记录" % kind,
                                    throttle_duration_sec=10.0)

    def _db_writer_loop(self):
        while not self.db_worker_stop.is_set() or not self.db_queue.empty():
            try:
                kind, args = self.db_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                with self.db_lock:
                    if kind == 'sensor':
                        self._insert_sensor_log(*args)
                    elif kind == 'event':
                        self._insert_event_log(*args)
            except Exception as e:
                self.get_logger().error("数据库归档失败: %s" % (e,), throttle_duration_sec=10.0)
            finally:
                self.db_queue.task_done()

    def _sync_db(self):
        if self.db_dirty:
            if not self.db_lock.acquire(blocking=False):
                return
            try:
                try:
                    self.db_conn.commit()
                    self.db_dirty = False
                except Exception:
                    self.db_conn.rollback()
            finally:
                self.db_lock.release()

    def close(self):
        self.running = False
        self.stop_event.set()
        for timer in (getattr(self, 'tx_timer', None), getattr(self, 'db_timer', None)):
            if timer is not None:
                timer.cancel()
        if hasattr(self, 'db_worker_stop'):
            self.db_worker_stop.set()
        # 先让读线程退出 recv 循环，避免关闭设备时仍有未完成的 USB 读传输
        if self.read_thread.is_alive():
            self.read_thread.join(timeout=2.0)
        db_stopped = True
        if hasattr(self, 'db_thread') and self.db_thread.is_alive():
            self.db_thread.join(timeout=5.0)
            db_stopped = not self.db_thread.is_alive()
        if db_stopped:
            try:
                with self.db_lock:
                    if self.db_dirty:
                        self.db_conn.commit()
                    self.db_conn.close()
            except Exception:
                pass
        else:
            self.get_logger().error("⚠️ 数据库归档线程仍在写入，跳过关闭连接以避免并发关闭")
        with self.bus_lock:
            if self.bus is not None:
                try:
                    self.bus.shutdown()
                except Exception:
                    pass
        self.get_logger().info("🛑 V2 CAN 桥接节点已关闭")


if __name__ == "__main__":
    rclpy.init()
    bridge = None
    logger = rclpy.logging.get_logger("hardware_node")
    try:
        bridge = CANBusBridge()
        rclpy.spin(bridge)
    except (KeyboardInterrupt, ExternalShutdownException):
        logger.info("hardware_node 已停止")
    except Exception as exc:
        logger.error("hardware_node 异常: %s" % exc)
    finally:
        if bridge is not None:
            bridge.close()
            bridge.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
