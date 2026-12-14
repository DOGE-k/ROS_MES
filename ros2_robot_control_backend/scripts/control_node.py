#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import rclpy
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor
import os
import time
import threading
from collections import defaultdict
from std_msgs.msg import Header
from robot_control_backend.msg import (
    RotationCmd, SwingCmd, TelescopicCmd, IntCmd,
    ArriveNotification, AdjustAck, ModuleStatus
)

EMPTY_CMD_EPS = 1e-6


def load_env_config():
    from ament_index_python.packages import get_package_share_directory
    package_share_dir = get_package_share_directory('robot_control_backend')
    env_path = os.path.join(package_share_dir, 'rob_arm.env')
    if not os.path.exists(env_path):
        raise FileNotFoundError(f"配置文件 {env_path} 未找到")
    with open(env_path, 'r') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#'):
                key, value = line.split('=', 1)
                os.environ[key] = value
    print("✅ 控制节点已从 rob_arm.env 加载配置")


class ArmSequenceController(Node):
    def __init__(self):
        super().__init__("arm_sequence_controller")
        load_env_config()

        self.pub_rot_seq = self.create_publisher(
            RotationCmd, os.environ['ROS_TOPIC_KINEMATICS_ROTATION_CMD_SEQ'], 10)
        self.pub_sw_seq = self.create_publisher(
            SwingCmd, os.environ['ROS_TOPIC_KINEMATICS_SWING_CMD_SEQ'], 10)
        self.pub_tel_seq = self.create_publisher(
            TelescopicCmd, os.environ['ROS_TOPIC_KINEMATICS_TELESCOPIC_CMD_SEQ'], 10)
        self.pub_sensor_trigger = self.create_publisher(
            IntCmd, os.environ['ROS_TOPIC_SENSOR_CMD'], 10)
        self.pub_adjust_ack = self.create_publisher(
            AdjustAck, os.environ['ROS_TOPIC_ADJUST_ACK'], 10)

        self.STAGE_TIMEOUT = float(os.environ['STAGE_TIMEOUT_S'])
        self.BUFFER_TIMEOUT = float(os.environ['CMD_BUFFER_TIMEOUT_S'])

        self.mid_to_seg = {}
        self.seg_lock = threading.Lock()
        self.online_axes = {}
        self.axes_lock = threading.Lock()

        self.cmd_buffer = {}
        self.buffer_lock = threading.Lock()

        self.arrive_events = {}
        self.arrive_lock = threading.Lock()

        self.timers_lock = threading.Lock()
        self.adjust_timers = {}

        self.create_subscription(
            RotationCmd, os.environ['ROS_TOPIC_KINEMATICS_ROTATION_CMD_INPUT'], self.cb_rotation, 10)
        self.create_subscription(
            SwingCmd, os.environ['ROS_TOPIC_KINEMATICS_SWING_CMD_INPUT'], self.cb_swing, 10)
        self.create_subscription(
            TelescopicCmd, os.environ['ROS_TOPIC_KINEMATICS_TELESCOPIC_CMD_INPUT'], self.cb_telescopic, 10)

        self.create_subscription(
            RotationCmd, os.environ['ROS_TOPIC_ADJUST_ROTATION_CMD_INPUT'], self.cb_adjust_rotation, 10)
        self.create_subscription(
            SwingCmd, os.environ['ROS_TOPIC_ADJUST_SWING_CMD_INPUT'], self.cb_adjust_swing, 10)
        self.create_subscription(
            TelescopicCmd, os.environ['ROS_TOPIC_ADJUST_TELESCOPIC_CMD_INPUT'], self.cb_adjust_telescopic, 10)

        self.create_subscription(IntCmd, os.environ['ROS_TOPIC_SEG_BIND'], self.cb_seg_bind, 10)
        self.create_subscription(ModuleStatus, os.environ['ROS_TOPIC_MODULE_STATUS'], self.cb_module_status, 10)
        self.create_subscription(ArriveNotification, os.environ['ROS_TOPIC_ARRIVE_NOTIFICATION'],
                                 self.cb_arrive_notification, 10)

        self.create_timer(1.0, self._sweep_stale_buffers)

        self.get_logger().info("🔧 控制节点启动")

    def cb_seg_bind(self, msg):
        mid = int(msg.module_id)
        if len(msg.position) > 0:
            seg = msg.position[0]
            with self.seg_lock:
                if seg < 0:
                    self.mid_to_seg.pop(mid, None)
                else:
                    self.mid_to_seg[mid] = int(seg)

    def _seg_of(self, module_id):
        with self.seg_lock:
            return self.mid_to_seg.get(int(module_id))

    def cb_module_status(self, msg):
        if msg.status != 1:
            return

        real_seg = msg.seg
        arm_slot = msg.arm_slot
        exist_mask = msg.exist_mask

        with self.axes_lock:
            if real_seg not in self.online_axes:
                self.online_axes[real_seg] = {}
            online_list = []
            base_axis = (arm_slot - 1) * 3
            for i in range(3):
                if (exist_mask >> i) & 1:
                    online_list.append(base_axis + i + 1)
            self.online_axes[real_seg][arm_slot] = online_list

    def cb_arrive_notification(self, msg):
        seg = msg.module_id
        axis = msg.device_id
        with self.arrive_lock:
            if seg in self.arrive_events:
                self.arrive_events[seg]['arrived'].add(axis)
                if self.arrive_events[seg]['expected'].issubset(self.arrive_events[seg]['arrived']):
                    self.arrive_events[seg]['event'].set()

    def _parse_device(self, axis_id):
        if 1 <= axis_id <= 15:
            arm_idx = (axis_id - 1) // 3
            joint_code = (axis_id - 1) % 3 + 1
            joint_map = {1: "rotate", 2: "swing", 3: "extend"}
            return arm_idx, joint_map.get(joint_code, "unknown")
        return None, None

    def _store_cmd(self, msg, joint_name):
        mid = msg.module_id
        arm_idx, expected_joint = self._parse_device(msg.device_id)

        if arm_idx is None or expected_joint != joint_name:
            return

        with self.buffer_lock:
            if mid not in self.cmd_buffer:
                self.cmd_buffer[mid] = {'timestamp': time.time(), 'data': defaultdict(dict)}
            self.cmd_buffer[mid]['data'][arm_idx][joint_name] = msg
            self.cmd_buffer[mid]['timestamp'] = time.time()

            if len(self.cmd_buffer[mid]['data']) >= 5 and all(
                    len(arm) == 3 for arm in self.cmd_buffer[mid]['data'].values()):
                pkg = {"module_id": mid, "arms": dict(self.cmd_buffer[mid]['data'])}
                del self.cmd_buffer[mid]

                t = threading.Thread(target=self._run_sequence, args=(pkg,))
                t.daemon = True
                t.start()

    def _sweep_stale_buffers(self):
        now = time.time()
        with self.buffer_lock:
            for mid in list(self.cmd_buffer.keys()):
                if now - self.cmd_buffer[mid]['timestamp'] > self.BUFFER_TIMEOUT:
                    data = self.cmd_buffer[mid]['data']
                    missing = []
                    for i in range(5):
                        if i not in data:
                            missing.append(f"Arm{i + 1}(全)")
                        else:
                            for j in ["rotate", "swing", "extend"]:
                                if j not in data[i]:
                                    missing.append(f"Arm{i + 1}-{j}")
                    self.get_logger().warn(
                        f"⚠️ 模块{mid} 指令集齐超时({self.BUFFER_TIMEOUT}s)，丢弃！缺失: {', '.join(missing)}")
                    del self.cmd_buffer[mid]

    def _wait_for_arrive(self, seg, expected_axes):
        if not expected_axes:
            return
        event = threading.Event()
        with self.arrive_lock:
            self.arrive_events[seg] = {
                'event': event,
                'expected': set(expected_axes),
                'arrived': set()
            }

        success = event.wait(timeout=self.STAGE_TIMEOUT)

        with self.arrive_lock:
            self.arrive_events.pop(seg, None)

        if not success:
            self.get_logger().error(f"🚨 SEG{seg} 等待到位超时({self.STAGE_TIMEOUT}s)，强制放行！")

    def stage_all_empty(self, arms, joint_type):
        return all(abs(arm_data[joint_type].position[0]) < EMPTY_CMD_EPS
                   for arm_data in arms.values() if joint_type in arm_data)

    def _run_sequence(self, task):
        mid = task["module_id"]
        arms = task["arms"]
        real_seg = self._seg_of(mid)

        if real_seg is None:
            self.get_logger().error(f"❌ 模块{mid} 未绑定 SEG，取消下发")
            return

        if not self.stage_all_empty(arms, "rotate"):
            active_axes = []
            for arm_idx, arm_data in sorted(arms.items()):
                if "rotate" in arm_data and abs(arm_data["rotate"].position[0]) >= EMPTY_CMD_EPS:
                    msg = arm_data["rotate"]
                    with self.axes_lock:
                        online = self.online_axes.get(real_seg, {}).get(arm_idx + 1, [])
                    if msg.device_id in online:
                        msg.header.stamp = self.get_clock().now().to_msg()
                        msg.module_id = real_seg
                        self.pub_rot_seq.publish(msg)
                        active_axes.append(msg.device_id)
            if active_axes:
                self._wait_for_arrive(real_seg, active_axes)

        if not self.stage_all_empty(arms, "swing"):
            active_axes = []
            for arm_idx, arm_data in sorted(arms.items()):
                if "swing" in arm_data and abs(arm_data["swing"].position[0]) >= EMPTY_CMD_EPS:
                    msg = arm_data["swing"]
                    with self.axes_lock:
                        online = self.online_axes.get(real_seg, {}).get(arm_idx + 1, [])
                    if msg.device_id in online:
                        msg.header.stamp = self.get_clock().now().to_msg()
                        msg.module_id = real_seg
                        self.pub_sw_seq.publish(msg)
                        active_axes.append(msg.device_id)
            if active_axes:
                self._wait_for_arrive(real_seg, active_axes)

        if not self.stage_all_empty(arms, "extend"):
            active_axes = []
            for arm_idx, arm_data in sorted(arms.items()):
                if "extend" in arm_data and abs(arm_data["extend"].position[0]) >= EMPTY_CMD_EPS:
                    msg = arm_data["extend"]
                    with self.axes_lock:
                        online = self.online_axes.get(real_seg, {}).get(arm_idx + 1, [])
                    if msg.device_id in online:
                        msg.header.stamp = self.get_clock().now().to_msg()
                        msg.module_id = real_seg
                        self.pub_tel_seq.publish(msg)
                        active_axes.append(msg.device_id)
            if active_axes:
                self._wait_for_arrive(real_seg, active_axes)

        self._schedule_pressure(real_seg)

    def cb_rotation(self, msg):
        self._store_cmd(msg, "rotate")

    def cb_swing(self, msg):
        self._store_cmd(msg, "swing")

    def cb_telescopic(self, msg):
        self._store_cmd(msg, "extend")

    def _send_adjust_ack(self, mid, axis, req_id, result, message):
        ack = AdjustAck()
        ack.header = Header(stamp=self.get_clock().now().to_msg())
        ack.module_id = mid
        ack.device_id = axis
        ack.request_id = req_id
        ack.result = result
        ack.message = message
        self.pub_adjust_ack.publish(ack)

    def _handle_adjust(self, msg, joint_name, publisher):
        mid = msg.module_id
        req_id = getattr(msg, 'request_id', 0)
        real_seg = self._seg_of(mid)

        if real_seg is None:
            if req_id > 0: self._send_adjust_ack(mid, msg.device_id, req_id, 1, "模块未绑定")
            return

        arm_idx, expected_joint = self._parse_device(msg.device_id)
        if arm_idx is None or expected_joint != joint_name:
            if req_id > 0: self._send_adjust_ack(mid, msg.device_id, req_id, 1, "轴号非法")
            return

        msg.module_id = real_seg
        msg.header.stamp = self.get_clock().now().to_msg()
        publisher.publish(msg)

        if req_id > 0:
            self._send_adjust_ack(mid, msg.device_id, req_id, 0, "已接收并转发")

        self._schedule_pressure(real_seg)

    def cb_adjust_rotation(self, msg):
        self._handle_adjust(msg, "rotate", self.pub_rot_seq)

    def cb_adjust_swing(self, msg):
        self._handle_adjust(msg, "swing", self.pub_sw_seq)

    def cb_adjust_telescopic(self, msg):
        self._handle_adjust(msg, "extend", self.pub_tel_seq)

    def _send_pressure_trigger(self, seg):
        trigger = IntCmd()
        trigger.header = Header(stamp=self.get_clock().now().to_msg())
        trigger.module_id = seg
        trigger.device_id = 0
        trigger.position = [0]
        self.pub_sensor_trigger.publish(trigger)

    def _schedule_pressure(self, seg):
        with self.timers_lock:
            if seg in self.adjust_timers:
                self.adjust_timers[seg].cancel()
            new_timer = self.create_timer(7.0, lambda: self._on_pressure_timeout(seg))
            self.adjust_timers[seg] = new_timer

    def _on_pressure_timeout(self, seg):
        with self.timers_lock:
            if seg in self.adjust_timers:
                self.adjust_timers[seg].cancel()
                del self.adjust_timers[seg]
        self._send_pressure_trigger(seg)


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