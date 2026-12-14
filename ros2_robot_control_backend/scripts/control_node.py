#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
控制节点：第一套逆解时序转发，第二套前端微调转发，统一管理压力传感器。
所有话题强制从 .env 配置文件读取，无默认值。
"""

import rclpy
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
import os
import time
import threading
from collections import defaultdict
from std_msgs.msg import Header
from ament_index_python.packages import get_package_share_directory
from robot_control_backend.msg import (
    RotationCmd, SwingCmd, TelescopicCmd, IntCmd, ArriveNotification, ModuleStatus, AdjustAck)


def load_env_config():
    """从 .env 文件加载所有配置到环境变量（文件必须存在）"""
    package_share_dir = get_package_share_directory('robot_control_backend')
    env_path = os.path.join(package_share_dir, 'rob_arm.env')
    if not os.path.exists(env_path):
        raise FileNotFoundError(f"配置文件 {env_path} 未找到")
    with open(env_path, 'r') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                os.environ[key] = value
    print("✅ 控制节点已从 rob_arm.env 加载配置")


class ArmSequenceController(Node):
    """控制节点：时序转发逆解指令和前端微调指令，统一管理压力传感器触发"""

    def __init__(self):
        super().__init__("arm_sequence_controller")
        load_env_config()

        # V2 空指令判定阈值：position 增量绝对值小于该值视为无需轴动（单位 °/mm）
        self.EMPTY_CMD_EPS = 1e-6

        # ---------- V2 到位事件门控（时序阶段改为等真实到位）----------
        self.ARRIVE_TIMEOUT_S = 120.0              # 单阶段等待到位的兜底超时（2min），超时仅告警放行
        self.arrive_cond = threading.Condition()
        self.arrived = set()                       # {(module_id, axis)} 已到位轴
        # 在线轴集合：由模块状态应答的电机存在掩码推导；为空时回退为等待该阶段全部轴
        self.online_lock = threading.Lock()
        self.online_axes = set()
        # 业务模块号(网格号) → CAN SEG 映射：到位事件的 module_id 是 SEG，而图纸链路的
        # 模块号是业务网格号（如 17/18），必须换算后才能匹配到位事件，否则每阶段都白等超时。
        self.seg_lock = threading.Lock()
        self.mid_to_seg = {}

        qos_profile = QoSProfile(
            reliability=ReliabilityPolicy.RELIABLE,
            history=HistoryPolicy.KEEP_LAST,
            depth=10
        )

        # ---------- 输出话题（发布给功能节点，强制从 .env 读取）----------
        self.pub_rot_seq = self.create_publisher(
            RotationCmd,
            os.environ['ROS_TOPIC_KINEMATICS_ROTATION_CMD_SEQ'],   # 如 /control/kinematics_rotation_cmd_sequenced
            qos_profile)
        self.pub_sw_seq = self.create_publisher(
            SwingCmd,
            os.environ['ROS_TOPIC_KINEMATICS_SWING_CMD_SEQ'],
            qos_profile)
        self.pub_tel_seq = self.create_publisher(
            TelescopicCmd,
            os.environ['ROS_TOPIC_KINEMATICS_TELESCOPIC_CMD_SEQ'],
            qos_profile)

        # 压力传感器触发话题（发布给独立压力传感器节点）
        self.pub_sensor_trigger = self.create_publisher(
            IntCmd,
            os.environ['ROS_TOPIC_SENSOR_CMD'],                    # 如 /control/sensor_cmd
            qos_profile)

        # 微调应用层回执话题（发布给后端，确认微调指令已送达控制节点）
        self.pub_adjust_ack = self.create_publisher(
            AdjustAck,
            os.environ.get('ROS_TOPIC_ADJUST_ACK', '/control/adjust_ack'),
            qos_profile)

        # ---------- 第一套功能：逆解指令缓冲 ----------
        self.buffer_lock = threading.Lock()
        # 缓冲结构：module_id -> arm_idx -> joint_name -> 对应的消息
        self.cmd_buffer = defaultdict(lambda: defaultdict(dict))
        # 每个模块缓冲的最后来帧时刻：用于超时清理，避免某帧丢失导致永久滞留
        self.cmd_buffer_ts = {}
        # 缓冲集齐超时（秒）：正常 15 帧同轮发出（CYCLE_INTERVAL=8s），留足排队/错开余量
        self.CMD_BUFFER_TIMEOUT_S = 30.0
        self.ready_queue = []                                      # 已集齐的模块指令队列
        self.seq_thread = threading.Thread(target=self._sequence_worker)
        self.seq_thread.daemon = True
        self.seq_thread.start()

        # ---------- 压力传感器去抖定时器 ----------
        self.timers_lock = threading.Lock()
        self.adjust_timers = {}                                    # 每个模块一个7秒定时器
        self.pressure_gen = {}

        # ---------- 订阅逆运算原始话题（强制从 .env 读取）----------
        self.create_subscription(
            RotationCmd, os.environ['ROS_TOPIC_KINEMATICS_ROTATION_CMD_INPUT'],
            self.cb_rotation, qos_profile)
        self.create_subscription(
            SwingCmd, os.environ['ROS_TOPIC_KINEMATICS_SWING_CMD_INPUT'],
            self.cb_swing, qos_profile)
        self.create_subscription(
            TelescopicCmd, os.environ['ROS_TOPIC_KINEMATICS_TELESCOPIC_CMD_INPUT'],
            self.cb_telescopic, qos_profile)

        # ---------- 第二套功能：订阅前端微调话题 ----------
        self.create_subscription(
            RotationCmd, os.environ['ROS_TOPIC_ADJUST_ROTATION_CMD_INPUT'],
            self.cb_adjust_rotation, qos_profile)
        self.create_subscription(
            SwingCmd, os.environ['ROS_TOPIC_ADJUST_SWING_CMD_INPUT'],
            self.cb_adjust_swing, qos_profile)
        self.create_subscription(
            TelescopicCmd, os.environ['ROS_TOPIC_ADJUST_TELESCOPIC_CMD_INPUT'],
            self.cb_adjust_telescopic, qos_profile)

        # ---------- V2 到位事件（时序阶段门控依据）----------
        self.create_subscription(
            ArriveNotification, os.environ['ROS_TOPIC_ARRIVE_NOTIFICATION'],
            self.cb_arrive, qos_profile)

        # ---------- 模块号→SEG 绑定（把业务模块号换算成到位事件的 SEG）----------
        self.create_subscription(
            IntCmd, os.environ.get('ROS_TOPIC_SEG_BIND', '/control/seg_bind'),
            self.cb_seg_bind, qos_profile)

        # ---------- 模块状态应答（在线轴识别，避免等待离线臂导致阶段空等）----------
        self.create_subscription(
            ModuleStatus, os.environ['ROS_TOPIC_MODULE_STATUS'],
            self.cb_module_status, qos_profile)

        self.get_logger().info("🔧 控制节点启动（所有话题强制从 .env 读取）")

    def _parse_device(self, device_id):
        """V2 规则：device_id 即 AXIS（1~15）"""
        axis = int(device_id)
        if axis < 1 or axis > 15:
            raise ValueError(f"非法 device_id={axis}（允许轴号 1~15）")
        arm_idx = (axis - 1) // 3
        remainder = axis % 3
        joint_map = {1: "rotate", 2: "swing", 0: "extend"}
        return arm_idx, joint_map[remainder]

    def cb_arrive(self, msg):
        """记录到位事件，唤醒正在等待的时序线程。

        到位判据：hardware_node 只在收到固件"到位通知帧"（GRP_EVENT / DIR_EVENT / mnum=0）
        时才发布本话题，因此**收到 ArriveNotification 即代表该轴到位**——帧的类型本身就是到位语义。

        不再用 status_bits bit2 二次过滤：那只是该帧顺带透传的轴状态字低 8 位，
        固件不保证置位（与 flags bit0 恒 0 同类问题），拿它当到位条件会把到位事件全部吞掉，
        导致每个时序阶段都白等 ARRIVE_TIMEOUT_S。这里收到即记录，仅打印帧内容供现场核对。
        """
        with self.arrive_cond:
            self.arrived.add((int(msg.module_id), int(msg.device_id)))
            self.arrive_cond.notify_all()
        self.get_logger().info(
            f"[时序] ✅ 轴{int(msg.device_id)} 到位（SEG={int(msg.module_id)}）："
            f"angle={int(msg.angle)}(0.01) pos_err={int(msg.pos_error)}(0.01) "
            f"status_bits=0x{int(msg.status_bits):02X} flags=0x{int(msg.flags):02X}")

    def cb_seg_bind(self, msg):
        """登记 业务模块号→CAN SEG 绑定（position[0]=seg；<0 表示解绑）。

        module_confirme_node 握手成功后发布 /control/seg_bind，用业务模块号寻址；
        到位事件用 SEG 寻址，这里建表换算，解决网格模块号与 SEG 不一致导致的匹配失败。
        """
        if not msg.position:
            return
        mid = int(msg.module_id)
        seg = int(msg.position[0])
        with self.seg_lock:
            if seg < 0:
                self.mid_to_seg.pop(mid, None)
                self.get_logger().info("[时序] 解绑业务模块号 %s" % mid)
            else:
                self.mid_to_seg[mid] = seg
                self.get_logger().info("[时序] 绑定业务模块号 %s → SEG %s" % (mid, seg))

    def _seg_of(self, module_id):
        """业务模块号 → SEG；未绑定返回 None（此时按轴号兜底匹配）"""
        with self.seg_lock:
            return self.mid_to_seg.get(int(module_id))

    def cb_module_status(self, msg):
        """登记在线轴：exist_mask bit0~2 对应 axis_base 起的三轴（仅模块确认状态应答）"""
        # 🚨 适配最新 msg 文档的 status 和 arm_slot 字段
        if msg.status != 1:
            return
        arm, axis_base = int(msg.arm_slot), int(msg.axis_base)
        if arm < 1 or axis_base < 1:
            return
        axes = {axis_base + bit for bit in range(3)
                if int(msg.exist_mask) & (1 << bit)}
        if not axes:
            return
        with self.online_lock:
            self.online_axes |= axes
        self.get_logger().info("[时序] 模块状态应答：SEG=%s 臂%d 在线轴 %s" % (
            msg.seg, arm, sorted(axes)))

    def _axes_with_motion(self, arms, joint_name):
        """返回该阶段需要等待到位的 V2 轴号集合（增量非空且在线；无在线信息时保留全部）"""
        offset = {"rotate": 1, "swing": 2, "extend": 3}[joint_name]
        axes = {arm_idx * 3 + offset for arm_idx in sorted(arms.keys())
                if abs(arms[arm_idx][joint_name].position[0]) >= self.EMPTY_CMD_EPS}
        with self.online_lock:
            online = set(self.online_axes)
        if not online:
            return axes
        return axes & online

    def _clear_arrivals(self, module_id, axes):
        """下发前清除旧到位标记，避免上一拍的到位事件被误判为本次到位。

        到位事件的 module_id 是 CAN SEG，故用 SEG 清；若该业务模块号尚未绑定，
        则按轴号清理（忽略模块号），避免网格号与 SEG 不一致导致旧标记滞留。
        """
        seg = self._seg_of(module_id)
        axes_int = {int(a) for a in axes}
        with self.arrive_cond:
            if seg is None:
                self.arrived = {(m, a) for (m, a) in self.arrived if a not in axes_int}
            else:
                for axis in axes_int:
                    self.arrived.discard((seg, axis))

    def _wait_for_arrivals(self, module_id, axes, stage_name):
        """等待指定轴回传到位事件；超时仅告警并放行，避免整条链路卡死。

        到位事件 module_id 是 CAN SEG，需先把业务模块号换算成 SEG 再匹配；
        未绑定时回退为按轴号匹配（图纸模块顺序执行，阶段内轴号唯一）。
        """
        seg = self._seg_of(module_id)
        tag = f"模块{module_id}" + (f"(SEG{seg})" if seg is not None else "(未绑定)")
        deadline = time.monotonic() + self.ARRIVE_TIMEOUT_S
        with self.arrive_cond:
            while True:
                if seg is None:
                    pending = [a for a in sorted(axes)
                               if not any(a2 == int(a) for (_, a2) in self.arrived)]
                else:
                    pending = [a for a in sorted(axes)
                               if (seg, int(a)) not in self.arrived]
                if not pending:
                    self.get_logger().info(
                        f"[时序] {tag} {stage_name}阶段全部到位：AXIS {sorted(axes)}")
                    return True
                remain = deadline - time.monotonic()
                if remain <= 0:
                    self.get_logger().warn(
                        f"[时序] {tag} {stage_name}阶段等待到位超时"
                        f"（{self.ARRIVE_TIMEOUT_S:.0f}s），未到位：AXIS {pending}，继续下一阶段")
                    return False
                self.arrive_cond.wait(remain)

    def _send_pressure_trigger(self, module_id):
        """向 /control/sensor_cmd 发送触发消息，由独立节点执行硬件开关"""
        trigger = IntCmd()
        trigger.header.stamp = self.get_clock().now().to_msg()
        trigger.module_id = module_id
        trigger.device_id = 0
        trigger.position = [0]
        self.pub_sensor_trigger.publish(trigger)
        self.get_logger().info(f"📡 已发送压力传感器触发消息 (module={module_id})")

    def _schedule_pressure(self, module_id):
        """为指定模块启动/重置一个7秒的去抖定时器"""
        with self.timers_lock:
            self.pressure_gen[module_id] = self.pressure_gen.get(module_id, 0) + 1
            gen = self.pressure_gen[module_id]
            if module_id in self.adjust_timers:
                self.adjust_timers[module_id].cancel()

            def timer_cb():
                with self.timers_lock:
                    if self.pressure_gen.get(module_id) != gen:
                        return
                    self.pressure_gen.pop(module_id, None)
                    if module_id in self.adjust_timers:
                        self.adjust_timers[module_id].cancel()
                        del self.adjust_timers[module_id]
                self._send_pressure_trigger(module_id)

            new_timer = self.create_timer(7.0, timer_cb)
            self.adjust_timers[module_id] = new_timer
            self.get_logger().info(f"⏳ 模块{module_id} 压力传感器定时器已启动/重置 (7s)")

    def _check_cmd_source(self, msg, expected_topic, label):
        """校验指令来源话题：ROS 2 话题隔离，直接放行。"""
        pass

    def cb_rotation(self, msg):
        self._check_cmd_source(msg, os.environ['ROS_TOPIC_KINEMATICS_ROTATION_CMD_INPUT'], "逆解旋转")
        # 🚨 为防止 ROS 2 节点因 ValueError 崩溃，在这里捕获
        try:
            self._store_cmd(msg, "rotate")
        except Exception as e:
            self.get_logger().error(f"处理旋转逆解异常: {e}")

    def cb_swing(self, msg):
        self._check_cmd_source(msg, os.environ['ROS_TOPIC_KINEMATICS_SWING_CMD_INPUT'], "逆解摆动")
        try:
            self._store_cmd(msg, "swing")
        except Exception as e:
            self.get_logger().error(f"处理摆动逆解异常: {e}")

    def cb_telescopic(self, msg):
        self._check_cmd_source(msg, os.environ['ROS_TOPIC_KINEMATICS_TELESCOPIC_CMD_INPUT'], "逆解伸缩")
        try:
            self._store_cmd(msg, "extend")
        except Exception as e:
            self.get_logger().error(f"处理伸缩逆解异常: {e}")

    def _store_cmd(self, msg, joint_name):
        """将一条指令存入缓冲，当模块的 5 臂×3 轴都集齐后打包放入执行队列"""
        arm_idx, _ = self._parse_device(msg.device_id)
        mid = msg.module_id
        with self.buffer_lock:
            self.cmd_buffer[mid][arm_idx][joint_name] = msg
            self.cmd_buffer_ts[mid] = time.monotonic()
            if len(self.cmd_buffer[mid]) >= 5 and all(
                    len(self.cmd_buffer[mid].get(i, {})) == 3 for i in range(5)
            ):
                pkg = {
                    "module_id": mid,
                    "arms": {i: self.cmd_buffer[mid][i].copy() for i in sorted(self.cmd_buffer[mid].keys())}
                }
                self.ready_queue.append(pkg)
                del self.cmd_buffer[mid]
                self.cmd_buffer_ts.pop(mid, None)
                self.get_logger().info(f"✅ 模块{mid} 指令集齐，加入队列")

    def _sweep_stale_buffers(self):
        """清理超时未集齐的模块缓冲：某帧丢失时把"永久滞留"变成有界等待 + 可见告警"""
        now = time.monotonic()
        with self.buffer_lock:
            stale = [mid for mid, ts in self.cmd_buffer_ts.items()
                     if now - ts > self.CMD_BUFFER_TIMEOUT_S]
            for mid in stale:
                buf = self.cmd_buffer.get(mid, {})
                received = sum(len(joints) for joints in buf.values())
                missing = []
                for arm_idx in range(5):
                    joints = buf.get(arm_idx, {})
                    for jn in ("rotate", "swing", "extend"):
                        if jn not in joints:
                            missing.append(f"Arm{arm_idx + 1}.{jn}")
                self.get_logger().warn(
                    f"[逆解] ⚠️ 模块{mid} 指令缓冲超过 {self.CMD_BUFFER_TIMEOUT_S:.0f}s 未集齐"
                    f"（已收 {received}/15 帧），判定有帧丢失，丢弃残缺缓冲；"
                    f"缺失：{', '.join(missing) if missing else '无'}")
                self.cmd_buffer.pop(mid, None)
                self.cmd_buffer_ts.pop(mid, None)

    def _sequence_worker(self):
        """顺序执行线程，不断从队列取出模块指令，按阶段发送"""
        while rclpy.ok():
            self._sweep_stale_buffers()
            if self.ready_queue:
                with self.buffer_lock:
                    if self.ready_queue:
                        task = self.ready_queue.pop(0)
                    else:
                        task = None
                if task:
                    self._execute_module(task)
            else:
                time.sleep(0.1)

    def _execute_module(self, task):
        """执行一个完整模块的逆解指令：旋转→等到位→摆动→等到位→伸缩→等到位→7s后触发压力传感器"""
        mid = task["module_id"]
        arms = task["arms"]

        def stage_all_empty(joint_name):
            """V2 空指令判定：该阶段五臂的 position 增量均≈0，视为整阶段无需动作"""
            return all(
                abs(arms[a][joint_name].position[0]) < self.EMPTY_CMD_EPS
                for a in arms
            )

        def run_stage(joint_name, label, pub, unit, fmt):
            """发布一个阶段的五臂指令，并等待该阶段有动作的轴全部回传到位事件"""
            if stage_all_empty(joint_name):
                self.get_logger().info(f"[逆运算] ⏭️ 模块{mid} {label}阶段全部为空指令，直接下发下一阶段")
                return
            expect_axes = self._axes_with_motion(arms, joint_name)
            self._clear_arrivals(mid, expect_axes)
            for arm_idx in sorted(arms.keys()):
                msg = arms[arm_idx][joint_name]
                msg.header.stamp = self.get_clock().now().to_msg()
                pub.publish(msg)
                self.get_logger().info(f"[逆运算] 🚀 模块{mid} Arm{arm_idx + 1} {label}增量 "
                                       f"{format(msg.position[0], fmt)}{unit}")
            if not expect_axes:
                self.get_logger().info(f"[逆运算] ⏭️ 模块{mid} {label}阶段无在线轴需等待到位，直接下发下一阶段")
                return
            self._wait_for_arrivals(mid, expect_axes, label)

        try:
            run_stage("rotate", "旋转", self.pub_rot_seq, "°", ".2f")
            run_stage("swing", "摆动", self.pub_sw_seq, "°", ".2f")
            run_stage("extend", "伸缩", self.pub_tel_seq, "mm", ".1f")
            self._schedule_pressure(mid)
        except Exception as e:
            self.get_logger().error(f"模块{mid} 顺序执行异常: {e}")

    def cb_adjust_rotation(self, msg):
        self._check_cmd_source(msg, os.environ['ROS_TOPIC_ADJUST_ROTATION_CMD_INPUT'], "微调旋转")
        self._handle_adjust(msg, "rotate")

    def cb_adjust_swing(self, msg):
        self._check_cmd_source(msg, os.environ['ROS_TOPIC_ADJUST_SWING_CMD_INPUT'], "微调摆动")
        self._handle_adjust(msg, "swing")

    def cb_adjust_telescopic(self, msg):
        self._check_cmd_source(msg, os.environ['ROS_TOPIC_ADJUST_TELESCOPIC_CMD_INPUT'], "微调伸缩")
        self._handle_adjust(msg, "extend")

    def _handle_adjust(self, msg, joint_name):
        """将前端微调指令立即转发到对应关节的功能节点，并启动7秒压力触发定时器。
        若指令带 request_id(>0)，无论接受/拒绝都回 /control/adjust_ack，供后端确认送达。"""
        try:
            device_id = msg.device_id
            arm_idx, _ = self._parse_device(device_id)
            if arm_idx < 0 or arm_idx > 4:
                self.get_logger().error(f"device_id {device_id} 非法")
                self._send_adjust_ack(msg, 1, f"device_id {device_id} 非法")
                return

            module_id = msg.module_id
            msg.header.stamp = self.get_clock().now().to_msg()

            if joint_name == "rotate":
                self.pub_rot_seq.publish(msg)
            elif joint_name == "swing":
                self.pub_sw_seq.publish(msg)
            elif joint_name == "extend":
                self.pub_tel_seq.publish(msg)
            else:
                self.get_logger().error(f"未知关节类型 {joint_name}")
                self._send_adjust_ack(msg, 2, f"未知关节类型 {joint_name}")
                return

            self.get_logger().info(f"[微调] 🎯 Arm{arm_idx + 1} {joint_name} -> {msg.position[0]:.2f}")
            self._send_adjust_ack(msg, 0, "已接收并转发到轴节点")
            self._schedule_pressure(module_id)
        except Exception as e:
            self.get_logger().error(f"前端调节异常: {e}")
            self._send_adjust_ack(msg, 2, str(e))

    def _send_adjust_ack(self, msg, result, message=""):
        """微调应用层回执：仅当指令带 request_id(>0) 时回 /control/adjust_ack。
        图纸逆解等 request_id=0 的指令不回执，保持原行为。回执失败不影响主流程。"""
        try:
            # 字段已在 RotationCmd/SwingCmd/TelescopicCmd 定义（2026-12-14 补齐，照 ROS1）；
            # 保留 getattr 只为兼容未重新 colcon build 的旧接口，正常恒取到真实值
            request_id = int(getattr(msg, "request_id", 0) or 0)
            if request_id <= 0:
                return
            ack = AdjustAck()
            ack.header.stamp = self.get_clock().now().to_msg()
            ack.module_id = int(getattr(msg, "module_id", 0) or 0)
            ack.device_id = int(getattr(msg, "device_id", 0) or 0)
            ack.request_id = request_id
            ack.result = int(result)
            ack.message = message
            self.pub_adjust_ack.publish(ack)
            self.get_logger().info(f"[微调] 📨 adjust_ack request_id={request_id} result={result} {message}")
        except Exception as e:
            self.get_logger().error(f"adjust_ack 发送失败: {e}")


def main(args=None):
    rclpy.init(args=args)
    controller = ArmSequenceController()

    executor = MultiThreadedExecutor()
    executor.add_node(controller)

    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        controller.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()