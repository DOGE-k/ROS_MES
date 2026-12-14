#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轴状态聚合节点（固件不发 MSG=3 状态字时的状态/位置转发）—— ROS2 / rclpy 版

背景：
    下位机固件不会周期性上报轴状态字帧，后端微调批次的执行前预检又要求
    /hardware/axis_status（状态 + base_valid）与三轴位置反馈都保持新鲜。
    本节点订阅真实指令/反馈/事件，推导每轴状态并统一发布状态字；
    空闲时按“最后一次真实位置”补发位置帧，让预检在无固件周期帧时也能工作。

数据来源：
    - /control/seg_assign、/control/seg_bind、/hardware/seg_confirm：SEG/ARM 绑定
    - /hardware/{rotation,swing,telescope}_output：指令发出 → RUNNING
    - /arm/cmd_vel：模块停/单轴停 → IDLE_CONFIRMED，急停解除 → IDLE_CONFIRMED
    - /control/axis_zero：人工校零，清零当前臂三轴缓存并恢复有效空闲
    - /control/softstop、/control/softstop_release：全局急停/解除
    - /hardware/{rotation,swing,telescope}_feedback：真实位置（单位：度/mm）
    - /hardware/cmd_ack：指令应答（result != 0 时回退空闲；轴节点回执的 module_id
      是业务网格号，按 device_id 定位）
    - /hardware/arrive_notification：到位（angle 为 0.01°，缓存前 ÷100 转度）
    - /hardware/stop_notification、axis_fault、limit_event：停止/故障/限位/急停

发布：
    - /hardware/axis_status：5Hz，三轴状态字
    - /hardware/{rotation,swing,telescope}_feedback：空闲时 2Hz 补发缓存位置（度/mm）

注意：
    1. 位置补发只在 IDLE_ASSUMED / IDLE_CONFIRMED / ARRIVED 状态进行，
       RUNNING 或故障/限位/急停时绝不补发，避免把旧值当成新测量。
    2. 基准按“上电/人工调零后为 0”的现有约定建立；故障、限位、急停、
       看门狗停止、重新绑定都会使基准失效。
    3. 固件后续若开始主动上报 MSG=3，应停用本节点，避免双发布者混流。
    4. ROS2 没有 master：启动时的“同话题其他发布者”检查改用
       get_publishers_info_by_topic（ROS1 的 rospy.get_master().getSystemState() 已移除）。
"""

import os
import threading

import rclpy
from rclpy.node import Node
from rclpy.executors import ExternalShutdownException
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
from std_msgs.msg import Header

from robot_control_backend.msg import (
    AxisStatus,
    ArriveNotification,
    StopNotification,
    CmdAck,
    AxisFault,
    LimitEvent,
    IntCmd,
    SegAssign,
    SegConfirm,
    RotationCmd,
    SwingCmd,
    TelescopicCmd,
)


def load_env_config(logger):
    """从 ../rob_arm.env 加载配置（与其余节点保持一致）"""
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '../rob_arm.env')
    if not os.path.exists(env_path):
        raise FileNotFoundError(f"配置文件 {env_path} 未找到")
    with open(env_path, 'r') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                os.environ[key] = value
    logger.info("✅ axis_status_aggregator 已从 rob_arm.env 加载配置")


# 状态字位定义（与 AxisStatus.msg 注释一致）
BIT_ENABLE = 1 << 0
BIT_RUN = 1 << 1
BIT_ARRIVE = 1 << 2
BIT_LIMIT_UP = 1 << 3
BIT_LIMIT_DOWN = 1 << 4
BIT_FAULT = 1 << 5
BIT_BUSY = 1 << 6
BIT_ESTOP = 1 << 7
BIT_BASE = 1 << 8

STATE_IDLE_ASSUMED = "IDLE_ASSUMED"
STATE_RUNNING = "RUNNING"
STATE_ARRIVED = "ARRIVED"
STATE_IDLE_CONFIRMED = "IDLE_CONFIRMED"
STATE_FAULT = "FAULT"
STATE_LIMIT = "LIMIT"
STATE_ESTOP = "ESTOP"

IDLE_STATES = (STATE_IDLE_ASSUMED, STATE_IDLE_CONFIRMED, STATE_ARRIVED)
LOCKED_STATES = (STATE_FAULT, STATE_LIMIT, STATE_ESTOP)


class AxisRuntime(object):
    """单轴运行状态与缓存"""

    def __init__(self, local_index):
        self.local = local_index
        self.reset()

    def reset(self):
        # 按现有“上电/人工调零后为 0”约定初始化；用户已确认沿用该假设
        self.cache = 0.0
        self.last_real = 0.0
        self.state = STATE_IDLE_ASSUMED
        self.pre_run_state = STATE_IDLE_ASSUMED
        self.arrive_until = 0.0
        self.arrive_latched = False
        self.motion_seen = False
        self.base_valid = True
        self.fault = False
        self.limit_up = False
        self.limit_down = False
        self.estop = False

    def bits(self):
        bits = 0
        if self.state not in (STATE_FAULT, STATE_ESTOP):
            bits |= BIT_ENABLE
        if self.state == STATE_RUNNING:
            bits |= BIT_RUN | BIT_BUSY
        if self.arrive_latched:
            bits |= BIT_ARRIVE
        if self.limit_up:
            bits |= BIT_LIMIT_UP
        if self.limit_down:
            bits |= BIT_LIMIT_DOWN
        if self.fault:
            bits |= BIT_FAULT
        if self.estop:
            bits |= BIT_ESTOP
        if self.base_valid:
            bits |= BIT_BASE
        return bits

    def axis_state_code(self):
        if self.state == STATE_RUNNING:
            return 1
        if self.state == STATE_ARRIVED:
            return 2
        if self.state in LOCKED_STATES:
            return 3
        return 0


class AxisStatusAggregator(Node):

    def __init__(self):
        super().__init__('axis_status_aggregator')
        load_env_config(self.get_logger())

        self.publish_hz = float(os.environ.get('AXIS_STATUS_PUBLISH_HZ', 5.0))
        self.cache_hz = float(os.environ.get('AXIS_CACHE_POSITION_HZ', 2.0))
        self.idle_confirm_s = float(os.environ.get('AXIS_IDLE_CONFIRM_S', 0.3))
        self.cache_hold_off_s = float(os.environ.get('AXIS_CACHE_HOLD_OFF_S', 0.5))
        self.motion_eps_deg = float(os.environ.get('AXIS_MOTION_EPS_DEG', 0.2))
        self.motion_eps_mm = float(os.environ.get('AXIS_MOTION_EPS_MM', 0.1))

        self._lock = threading.RLock()
        self.bound_seg = None
        self.bound_arm = None
        self._pending_seg = None
        self._assign_arm = {}
        self._last_arm_confirm = None
        self._last_arm_confirm_time = 0.0
        self.axes = {1: AxisRuntime(1), 2: AxisRuntime(2), 3: AxisRuntime(3)}
        self._last_unbound_warn = 0.0

        # ---------- 话题（只读 env，无硬编码默认值） ----------
        topic_status = os.environ['ROS_TOPIC_AXIS_STATUS']
        topic_rot_fb = os.environ['ROS_TOPIC_ROTATION_FEEDBACK']
        topic_sw_fb = os.environ['ROS_TOPIC_SWING_FEEDBACK']
        topic_tel_fb = os.environ['ROS_TOPIC_TELESCOPE_FEEDBACK']
        topic_rot_out = os.environ['ROS_TOPIC_ROTATION_OUTPUT']
        topic_sw_out = os.environ['ROS_TOPIC_SWING_OUTPUT']
        topic_tel_out = os.environ['ROS_TOPIC_TELESCOPE_OUTPUT']
        topic_ack = os.environ['ROS_TOPIC_CMD_ACK']
        topic_arrive = os.environ['ROS_TOPIC_ARRIVE_NOTIFICATION']
        topic_stop = os.environ['ROS_TOPIC_STOP_NOTIFICATION']
        topic_fault = os.environ['ROS_TOPIC_AXIS_FAULT']
        topic_limit = os.environ['ROS_TOPIC_LIMIT_EVENT']
        topic_seg_assign = os.environ['ROS_TOPIC_SEG_ASSIGN']
        topic_seg_bind = os.environ['ROS_TOPIC_SEG_BIND']
        topic_seg_confirm = os.environ['ROS_TOPIC_SEG_CONFIRM']
        topic_arm_cmd = os.environ['ROS_TOPIC_ARM_CMD_VEL']
        topic_axis_zero = os.environ['ROS_TOPIC_AXIS_ZERO']
        topic_softstop = os.environ['ROS_TOPIC_SOFTSTOP']
        topic_release = os.environ['ROS_TOPIC_SOFTSTOP_RELEASE']

        def qos(depth):
            return QoSProfile(depth=depth,
                              reliability=ReliabilityPolicy.RELIABLE,
                              history=HistoryPolicy.KEEP_LAST)

        # ---------- 发布 ----------
        self.pub_status = self.create_publisher(AxisStatus, topic_status, qos(30))
        self.pub_rot_fb = self.create_publisher(RotationCmd, topic_rot_fb, qos(10))
        self.pub_sw_fb = self.create_publisher(SwingCmd, topic_sw_fb, qos(10))
        self.pub_tel_fb = self.create_publisher(TelescopicCmd, topic_tel_fb, qos(10))

        # ---------- 订阅 ----------
        self.create_subscription(SegAssign, topic_seg_assign, self._on_seg_assign, qos(10))
        self.create_subscription(IntCmd, topic_seg_bind, self._on_seg_bind, qos(10))
        self.create_subscription(SegConfirm, topic_seg_confirm, self._on_seg_confirm, qos(10))

        self.create_subscription(IntCmd, topic_rot_out, self._on_output, qos(10))
        self.create_subscription(IntCmd, topic_sw_out, self._on_output, qos(10))
        self.create_subscription(IntCmd, topic_tel_out, self._on_output, qos(10))

        self.create_subscription(RotationCmd, topic_rot_fb, self._on_rotation_feedback, qos(10))
        self.create_subscription(SwingCmd, topic_sw_fb, self._on_swing_feedback, qos(10))
        self.create_subscription(TelescopicCmd, topic_tel_fb, self._on_telescopic_feedback, qos(10))

        self.create_subscription(CmdAck, topic_ack, self._on_cmd_ack, qos(10))
        self.create_subscription(ArriveNotification, topic_arrive, self._on_arrive, qos(10))
        self.create_subscription(StopNotification, topic_stop, self._on_stop, qos(10))
        self.create_subscription(AxisFault, topic_fault, self._on_fault, qos(10))
        self.create_subscription(LimitEvent, topic_limit, self._on_limit, qos(10))
        self.create_subscription(IntCmd, topic_arm_cmd, self._on_arm_cmd, qos(10))
        self.create_subscription(IntCmd, topic_axis_zero, self._on_axis_zero, qos(10))
        self.create_subscription(IntCmd, topic_softstop, self._on_softstop_cmd, qos(10))
        self.create_subscription(IntCmd, topic_release, self._on_release_cmd, qos(10))

        self.create_timer(1.0 / self.publish_hz, self._publish_status)
        self.create_timer(1.0 / self.cache_hz, self._publish_cached_positions)

        self.get_logger().info(
            "✅ 轴状态聚合节点启动（ROS2）：状态 %.1fHz，缓存位置 %.1fHz，到位保持 %.2fs"
            % (self.publish_hz, self.cache_hz, self.idle_confirm_s))
        self._warn_other_publishers()

    # ===================== 工具 =====================
    def _now(self):
        return self.get_clock().now().nanoseconds / 1e9

    def _now_msg(self):
        return self.get_clock().now().to_msg()

    # ===================== 绑定 =====================
    def _warn_other_publishers(self):
        """启动时提示同话题的其他发布者，避免与模拟节点/真实状态字混流

        ROS2 无 master：用 get_publishers_info_by_topic 查询当前已知发布端。
        """
        try:
            topic = os.environ['ROS_TOPIC_AXIS_STATUS']
            infos = self.get_publishers_info_by_topic(topic)
            names = [i.node_name for i in infos if i.node_name != self.get_name()]
            if names:
                self.get_logger().warning(
                    ("⚠️ %s 已有其他发布者：%s；若固件不发状态字可共存，"
                     "但禁止再运行模拟状态节点") % (topic, ','.join(names)))
        except Exception as exc:
            self.get_logger().debug(f"发布者检查跳过：{exc}")

    def _bind(self, seg, arm, source):
        """绑定 SEG/ARM 并初始化三轴状态（调用方需持锁或处于回调内）"""
        if not (0 <= seg <= 14) or not (1 <= arm <= 5):
            self.get_logger().warning(
                ("⚠️ 非法绑定 SEG=%s ARM=%s，已忽略") % (seg, arm))
            return
        if self.bound_seg == seg and self.bound_arm == arm:
            return
        with self._lock:
            self.bound_seg, self.bound_arm = seg, arm
            self._pending_seg = None
            for axis in self.axes.values():
                axis.reset()
        self.get_logger().warning(
            ("🔗 轴状态绑定 SEG=%d ARM=%d（来源=%s）：按上电/人工调零约定"
             "初始化三轴基准=0、状态=假定空闲") % (seg, arm, source))

    def _device_id(self, local):
        return (self.bound_arm - 1) * 3 + local

    def _ensure_bound(self, module_id, device_id):
        """按消息中的 SEG/轴号补齐绑定；返回本臂局部轴号 1~3 或 None"""
        module_id = int(module_id)
        device_id = int(device_id)
        if self.bound_seg is None:
            if not (0 <= module_id <= 14 and 1 <= device_id <= 15):
                return None
            if self._pending_seg is not None and module_id != self._pending_seg:
                return None
            self._bind(module_id, (device_id - 1) // 3 + 1, "反馈推断")
        if module_id != self.bound_seg:
            return None
        local = device_id - (self.bound_arm - 1) * 3
        return local if 1 <= local <= 3 else None

    def _axis_from_msg(self, msg):
        return self._ensure_bound(msg.module_id, msg.device_id)

    def _local_from_device(self, device_id):
        """轴节点输出话题的 module_id 是业务模块号，只能按 device_id 定位"""
        if self.bound_arm is None:
            return None
        local = int(device_id) - (self.bound_arm - 1) * 3
        return local if 1 <= local <= 3 else None

    def _set_state(self, axis, new_state, reason):
        if axis.state == new_state:
            return
        self.get_logger().info(
            ("[轴状态] 轴%d %s → %s（%s）") % (self._device_id(axis.local), axis.state, new_state, reason))
        axis.state = new_state

    # ===================== 绑定回调 =====================
    def _on_seg_assign(self, msg):
        seg, arm = int(msg.seg), int(msg.arm)
        if 0 <= seg <= 14 and 1 <= arm <= 5:
            with self._lock:
                self._assign_arm[seg] = (arm, self._now())

    def _on_seg_confirm(self, msg):
        """臂位确认帧携带 ARM，作为绑定成功时的兜底来源

        V2 语义：臂位确认帧 arm=1~5、seg=0（旧口径用 seg=15 作哨兵，已随 V1 废除）。
        """
        arm = int(msg.arm)
        if 1 <= arm <= 5:
            with self._lock:
                self._last_arm_confirm = arm
                self._last_arm_confirm_time = self._now()

    def _on_seg_bind(self, msg):
        seg = int(msg.position[0]) if msg.position else -1
        if seg < 0:
            with self._lock:
                self.bound_seg = None
                self.bound_arm = None
            self.get_logger().warning("🔓 收到 SEG 解绑通知，暂停轴状态发布")
            return
        with self._lock:
            now = self._now()
            assigned = self._assign_arm.get(seg)
            arm = assigned[0] if assigned and now - assigned[1] <= 60.0 else None
            if arm is None and now - self._last_arm_confirm_time <= 60.0:
                arm = self._last_arm_confirm
            self._pending_seg = seg
        if arm:
            self._bind(seg, arm, "SEG绑定成功")
        else:
            self.get_logger().warning(
                ("⚠️ 收到 SEG=%d 绑定但缺少 ARM，等待反馈推断") % (seg))

    # ===================== 指令/反馈回调 =====================
    def _set_idle(self, local, reason):
        """停止命令直接确认空闲；故障/限位/急停仍需对应解除流程"""
        axis = self.axes.get(local)
        if axis is None or axis.state in LOCKED_STATES:
            return
        axis.pre_run_state = STATE_IDLE_CONFIRMED
        axis.arrive_latched = False
        axis.motion_seen = False
        self._set_state(axis, STATE_IDLE_CONFIRMED, reason)

    def _set_global_estop(self, reason):
        if self.bound_arm is None:
            return
        with self._lock:
            for axis in self.axes.values():
                axis.estop = True
                axis.base_valid = False
                axis.arrive_latched = False
                self._set_state(axis, STATE_ESTOP, reason)

    def _release_estop(self, reason):
        """操作员解除急停后，保留位置缓存并恢复三轴为有效空闲"""
        if self.bound_arm is None:
            return
        with self._lock:
            for axis in self.axes.values():
                axis.estop = False
                axis.base_valid = True
                axis.pre_run_state = STATE_IDLE_CONFIRMED
                axis.arrive_latched = False
                axis.motion_seen = False
                self._set_state(axis, STATE_IDLE_CONFIRMED, reason)

    def _on_axis_zero(self, msg):
        """下位机校零重启后，同步清零当前臂三轴缓存和推导状态"""
        if int(msg.device_id) != 0 or not msg.position:
            return
        arm = int(msg.position[0])
        with self._lock:
            if self.bound_arm is None or arm != self.bound_arm:
                return
            for axis in self.axes.values():
                axis.reset()
        self.get_logger().warning(
            ("🎯 Arm%d 状态缓存已校零：三轴位置=0、基准有效、空闲") % (arm))

    def _on_softstop_cmd(self, _msg):
        self._set_global_estop("收到全局急停命令")

    def _on_release_cmd(self, _msg):
        self._release_estop("收到急停解除命令")

    def _on_arm_cmd(self, msg):
        """直接消费停止/解除下行命令，避免无停止回帧时一直停留在 RUNNING"""
        if not msg.position:
            return
        device_id = int(msg.device_id)
        sub_cmd = int(msg.position[0]) & 0xFF
        if device_id == 0:
            if sub_cmd == 0x01:
                self._set_global_estop("收到全局急停命令")
            elif sub_cmd == 0x04:
                self._release_estop("收到急停解除命令")
            elif sub_cmd == 0x08:
                with self._lock:
                    if self.bound_seg is None or int(msg.module_id) != self.bound_seg:
                        return
                    for local in (1, 2, 3):
                        self._set_idle(local, "收到模块停止命令")
            return
        if sub_cmd == 0x0C and len(msg.position) >= 2 and int(msg.position[1]) == 1:
            with self._lock:
                local = self._local_from_device(device_id)
                if local:
                    self._set_idle(local, "收到单轴停止命令")

    def _mark_running(self, local, reason):
        axis = self.axes.get(local)
        if axis is None or axis.state in LOCKED_STATES:
            return
        if axis.state != STATE_RUNNING:
            axis.pre_run_state = axis.state if axis.state in IDLE_STATES else STATE_IDLE_CONFIRMED
            axis.motion_seen = False
            axis.arrive_latched = False
            self._set_state(axis, STATE_RUNNING, reason)

    def _on_output(self, msg):
        with self._lock:
            local = self._local_from_device(msg.device_id)
            if local:
                self._mark_running(local, "收到指令输出")

    def _on_cmd_ack(self, msg):
        with self._lock:
            local = self._axis_from_msg(msg)
            if not local and not (0 <= int(msg.module_id) <= 14):
                # 轴节点回执的 module_id 是业务网格号（如 17），按 SEG 比对必然落空；
                # 与 *_output 同理，只能按 device_id 定位（见 _local_from_device）
                local = self._local_from_device(msg.device_id)
            if not local:
                return
            axis = self.axes[local]
            if int(msg.result) == 0:
                self._mark_running(local, "命令应答接受")
            elif axis.state == STATE_RUNNING and not axis.motion_seen:
                self._set_state(axis, axis.pre_run_state,
                                "命令应答拒绝 result=%d" % int(msg.result))
                axis.arrive_latched = False

    def _update_position(self, local, position, source):
        axis = self.axes[local]
        now = self._now()
        old = axis.cache
        had_real = axis.last_real > 0.0
        axis.cache = float(position)
        axis.last_real = now
        if axis.state == STATE_RUNNING:
            axis.motion_seen = True
            return
        # 绑定后的第一帧只用于同步缓存，不据此判运动
        eps = self.motion_eps_mm if local == 3 else self.motion_eps_deg
        if had_real and axis.state in (STATE_IDLE_ASSUMED, STATE_IDLE_CONFIRMED) \
                and abs(axis.cache - old) > eps:
            self._mark_running(local, "位置变化(%s)" % source)

    def _on_rotation_feedback(self, msg):
        with self._lock:
            local = self._axis_from_msg(msg)
            if local == 1 and msg.position:
                self._update_position(local, msg.position[0], "rot")

    def _on_swing_feedback(self, msg):
        with self._lock:
            local = self._axis_from_msg(msg)
            if local == 2 and msg.position:
                self._update_position(local, msg.position[0], "swing")

    def _on_telescopic_feedback(self, msg):
        with self._lock:
            local = self._axis_from_msg(msg)
            if local == 3 and msg.position:
                self._update_position(local, msg.position[0], "tel")

    def _on_arrive(self, msg):
        with self._lock:
            local = self._axis_from_msg(msg)
            if not local:
                return
            axis = self.axes[local]
            now = self._now()
            # V2：ArriveNotification.angle 仍为 0.01°（总线原始量），缓存统一用度
            axis.cache = float(msg.angle) / 100.0
            axis.last_real = now
            axis.motion_seen = True
            axis.arrive_latched = True
            axis.arrive_until = now + self.idle_confirm_s
            self._set_state(axis, STATE_ARRIVED,
                            "到位 angle=%.2f pos_error=%d" % (axis.cache, int(msg.pos_error)))

    def _on_stop(self, msg):
        with self._lock:
            local = self._axis_from_msg(msg)
            if not local:
                return
            axis = self.axes[local]
            now = self._now()
            reason = int(msg.stop_reason)
            if reason == 1:  # 到位
                axis.arrive_latched = True
                axis.arrive_until = now + self.idle_confirm_s
                self._set_state(axis, STATE_ARRIVED, "停止原因=到位")
            elif reason == 3:  # 指令停止
                axis.arrive_latched = False
                self._set_state(axis, STATE_IDLE_CONFIRMED, "停止原因=指令停止")
            elif reason == 2:  # 急停
                axis.estop = True
                axis.base_valid = False
                axis.arrive_latched = False
                self._set_state(axis, STATE_ESTOP, "停止原因=急停")
            elif reason == 4:  # 限位（方向由 limit_event 补充）
                axis.base_valid = False
                axis.arrive_latched = False
                self._set_state(axis, STATE_LIMIT, "停止原因=限位")
            elif reason in (5, 6):  # 故障 / 看门狗
                axis.fault = True
                axis.base_valid = False
                axis.arrive_latched = False
                self._set_state(axis, STATE_FAULT, "停止原因=%d" % reason)
            else:
                axis.arrive_latched = False
                self._set_state(axis, STATE_IDLE_CONFIRMED, "停止原因=%d" % reason)

    def _on_fault(self, msg):
        with self._lock:
            local = self._axis_from_msg(msg)
            if not local:
                return
            axis = self.axes[local]
            axis.fault = True
            axis.base_valid = False
            axis.arrive_latched = False
            self._set_state(axis, STATE_FAULT,
                            "故障 fault_bits=0x%04X detail=%d"
                            % (int(msg.fault_bits), int(msg.detail)))

    def _on_limit(self, msg):
        with self._lock:
            local = self._axis_from_msg(msg)
            if not local:
                return
            axis = self.axes[local]
            if int(msg.limit_type) == 1:
                axis.limit_up = True
            elif int(msg.limit_type) == 2:
                axis.limit_down = True
            axis.base_valid = False
            axis.arrive_latched = False
            self._set_state(axis, STATE_LIMIT,
                            "限位类型=%d" % int(msg.limit_type))

    # ===================== 发布 =====================
    def _publish_status(self):
        now = self.get_clock().now()
        now_s = now.nanoseconds / 1e9
        out = []
        with self._lock:
            if self.bound_seg is None:
                if now_s - self._last_unbound_warn > 10.0:
                    self._last_unbound_warn = now_s
                    self.get_logger().warning("⚠️ 轴状态未绑定 SEG/ARM，暂不发布")
                return
            for local in (1, 2, 3):
                axis = self.axes[local]
                if axis.state == STATE_ARRIVED and now_s >= axis.arrive_until:
                    self._set_state(axis, STATE_IDLE_CONFIRMED, "到位保持结束")
                msg = AxisStatus()
                msg.header = Header(stamp=now.to_msg())
                msg.module_id = self.bound_seg
                msg.device_id = self._device_id(local)
                msg.status_bits = axis.bits()
                msg.axis_state = axis.axis_state_code()
                msg.base_valid = 1 if axis.base_valid else 0
                out.append(msg)
        for msg in out:
            self.pub_status.publish(msg)

    def _publish_cached_positions(self):
        now = self.get_clock().now()
        now_s = now.nanoseconds / 1e9
        batch = []
        with self._lock:
            if self.bound_seg is None:
                return
            for local in (1, 2, 3):
                axis = self.axes[local]
                if axis.state not in IDLE_STATES:
                    continue
                if now_s - axis.last_real < self.cache_hold_off_s:
                    continue
                batch.append((local, self._device_id(local), float(axis.cache)))
        if not batch:
            return
        header = Header(stamp=now.to_msg())
        for local, device_id, value in batch:
            if local == 1:
                self.pub_rot_fb.publish(RotationCmd(
                    header=header, module_id=self.bound_seg,
                    device_id=device_id, position=[value]))
            elif local == 2:
                self.pub_sw_fb.publish(SwingCmd(
                    header=header, module_id=self.bound_seg,
                    device_id=device_id, position=[value]))
            else:
                self.pub_tel_fb.publish(TelescopicCmd(
                    header=header, module_id=self.bound_seg,
                    device_id=device_id, position=[value]))


def main(args=None):
    rclpy.init(args=args)
    node = None
    try:
        node = AxisStatusAggregator()
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    except Exception as exc:
        if node is not None:
            node.get_logger().error(f"❌ 轴状态聚合节点异常：{exc}")
        raise
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
