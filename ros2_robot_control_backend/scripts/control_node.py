#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
控制节点：第一套逆解时序转发，第二套前端微调转发，统一管理压力传感器。
所有话题强制从 .env 配置文件读取，无默认值。
"""
from rclpy.qos import qos_profile_sensor_data
from ament_index_python.packages import get_package_share_directory
import rclpy
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor
import os
import time
import threading
from collections import defaultdict
from std_msgs.msg import Header
from robot_control_backend.msg import RotationCmd, SwingCmd, TelescopicCmd, IntCmd


def load_env_config():
    """从 .env 文件加载所有配置到环境变量（文件必须存在）"""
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
    """控制节点：时序转发逆解指令和前端微调指令，统一管理压力传感器触发"""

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

        self.buffer_lock = threading.Lock()
        self.cmd_buffer = defaultdict(lambda: defaultdict(dict))
        self.ready_queue = []
        self.seq_thread = threading.Thread(target=self._sequence_worker)
        self.seq_thread.daemon = True
        self.seq_thread.start()

        self.timers_lock = threading.Lock()
        self.adjust_timers = {}

        self.create_subscription(
            RotationCmd, os.environ['ROS_TOPIC_KINEMATICS_ROTATION_CMD_INPUT'],
            self.cb_rotation, qos_profile_sensor_data)
        self.create_subscription(
            SwingCmd, os.environ['ROS_TOPIC_KINEMATICS_SWING_CMD_INPUT'],
            self.cb_swing, qos_profile_sensor_data)
        self.create_subscription(
            TelescopicCmd, os.environ['ROS_TOPIC_KINEMATICS_TELESCOPIC_CMD_INPUT'],
            self.cb_telescopic, qos_profile_sensor_data)

        self.create_subscription(
            RotationCmd, os.environ['ROS_TOPIC_ADJUST_ROTATION_CMD_INPUT'],
            self.cb_adjust_rotation, qos_profile_sensor_data)
        self.create_subscription(
            SwingCmd, os.environ['ROS_TOPIC_ADJUST_SWING_CMD_INPUT'],
            self.cb_adjust_swing, qos_profile_sensor_data)
        self.create_subscription(
            TelescopicCmd, os.environ['ROS_TOPIC_ADJUST_TELESCOPIC_CMD_INPUT'],
            self.cb_adjust_telescopic, qos_profile_sensor_data)

        self.get_logger().info("🔧 控制节点启动（所有话题强制从 .env 读取）")

    def _parse_device(self, axis_id):
        """根据最新文档，通过 AXIS 轴号(1~15)反推臂号(0~4)和关节类型"""
        # 兼容旧数据（如果前端还没改，发的是旧的33/41等，这里直接拦截拒绝，强迫前端使用1~15的新规范）
        if axis_id < 1 or axis_id > 15:
            return None, None

        arm_idx = (axis_id - 1) // 3
        joint_code = axis_id % 3

        if joint_code == 1:
            joint_name = "rotate"
        elif joint_code == 2:
            joint_name = "swing"
        elif joint_code == 0:
            joint_name = "extend"  # 原 J4/axis % 4 == 0 逻辑
        else:
            joint_name = "unknown"

        return arm_idx, joint_name

    def _send_pressure_trigger(self, module_id):
        """向 /control/sensor_cmd 发送触发消息"""
        trigger = IntCmd()
        trigger.header = Header(stamp=self.get_clock().now().to_msg())
        trigger.module_id = module_id
        trigger.device_id = 0
        trigger.position = [0]
        self.pub_sensor_trigger.publish(trigger)
        self.get_logger().info(f"📡 已发送压力传感器触发消息 (module={module_id})")

    def _schedule_pressure(self, module_id):
        """为指定模块启动/重置一个7秒的去抖定时器"""
        with self.timers_lock:
            if module_id in self.adjust_timers:
                self.adjust_timers[module_id].cancel()

            new_timer = self.create_timer(7.0, lambda: self._on_pressure_timeout(module_id))
            self.adjust_timers[module_id] = new_timer
            self.get_logger().info(f"⏳ 模块{module_id} 压力传感器定时器已启动/重置 (7s)")

    def _on_pressure_timeout(self, module_id):
        """定时器到期，真正发送压力传感器触发指令"""
        with self.timers_lock:
            if module_id in self.adjust_timers:
                self.adjust_timers[module_id].cancel()
                del self.adjust_timers[module_id]
        self._send_pressure_trigger(module_id)

    def cb_rotation(self, msg):
        self._store_cmd(msg, "rotate")

    def cb_swing(self, msg):
        self._store_cmd(msg, "swing")

    def cb_telescopic(self, msg):
        self._store_cmd(msg, "extend")

    def _store_cmd(self, msg, joint_name):
        """将一条指令存入缓冲，文档要求：5个臂 × 3类关节指令全部就位才打包"""
        arm_idx, _ = self._parse_device(msg.device_id)
        mid = msg.module_id

        if arm_idx is None:
            self.get_logger().warn(f"收到非法轴号: {msg.device_id}，忽略")
            return

        with self.buffer_lock:
            self.cmd_buffer[mid][arm_idx][joint_name] = msg

            # 文档步骤3：集齐判定 —— 当某 module_id 下 5个臂 × 3类关节 全部就位
            # 检查当前收到的臂数是否达到 5 个，且这 5 个臂每个都有 3 个关节
            if len(self.cmd_buffer[mid]) >= 5 and all(len(arm_data) == 3 for arm_data in self.cmd_buffer[mid].values()):
                pkg = {
                    "module_id": mid,
                    "arms": {i: self.cmd_buffer[mid][i].copy() for i in sorted(self.cmd_buffer[mid].keys())}
                }
                self.ready_queue.append(pkg)
                del self.cmd_buffer[mid]
                self.get_logger().info(f"✅ 模块{mid} 指令集齐（5臂15轴），加入队列")

    def _sequence_worker(self):
        """顺序执行线程，不断从队列取出模块指令，按阶段发送"""
        while rclpy.ok():
            if self.ready_queue:
                with self.buffer_lock:
                    task = self.ready_queue.pop(0) if self.ready_queue else None
                if task:
                    self._execute_module(task)
            else:
                time.sleep(0.1)

        def _execute_module(self, task):
        """执行一个完整模块的逆解指令：旋转→8s→摆动→8s→伸缩→7s后触发压力传感器"""
        mid = task["module_id"]
        arms = task["arms"]
        try:
            # ================= 阶段1：旋转 =================
            is_empty_rotate = True
            for i in range(5):
                if i in arms and "rotate" in arms[i]:
                    if abs(arms[i]["rotate"].position[0]) >= 1e-6:
                        is_empty_rotate = False
                        break
            
            if not is_empty_rotate:
               
                for arm_idx in sorted(arms.keys()):
                    if "rotate" in arms[arm_idx]:
                        msg = arms[arm_idx]["rotate"]
                        msg.header.stamp = self.get_clock().now().to_msg()
                        self.pub_rot_seq.publish(msg)
                        self.get_logger().info(f"[逆运算] 🚀 模块{mid} Arm{arm_idx + 1} 旋转增量 {msg.position[0]:.2f}°")
                # 只要有非空指令，就必须等待 8 秒
                time.sleep(8.0) 
            else:
                self.get_logger().info(f"[逆运算] ⏭️ 模块{mid} 5臂旋转阶段全为空指令，跳过下发与等待")

            # ================= 阶段2：摆动 =================
            is_empty_swing = True
            for i in range(5):
                if i in arms and "swing" in arms[i]:
                    if abs(arms[i]["swing"].position[0]) >= 1e-6:
                        is_empty_swing = False
                        break
            
            if not is_empty_swing:
                for arm_idx in sorted(arms.keys()):
                    if "swing" in arms[arm_idx]:
                        msg = arms[arm_idx]["swing"]
                        msg.header.stamp = self.get_clock().now().to_msg()
                        self.pub_sw_seq.publish(msg)
                        self.get_logger().info(f"[逆运算] 🚀 模块{mid} Arm{arm_idx + 1} 摆动增量 {msg.position[0]:.2f}°")
                time.sleep(8.0)
            else:
                self.get_logger().info(f"[逆运算] ⏭️ 模块{mid} 5臂摆动阶段全为空指令，跳过下发与等待")

            # ================= 阶段3：伸缩 =================
            is_empty_extend = True
            for i in range(5):
                if i in arms and "extend" in arms[i]:
                    if abs(arms[i]["extend"].position[0]) >= 1e-6:
                        is_empty_extend = False
                        break
            
            if not is_empty_extend:
                for arm_idx in sorted(arms.keys()):
                    if "extend" in arms[arm_idx]:
                        msg = arms[arm_idx]["extend"]
                        msg.header.stamp = self.get_clock().now().to_msg()
                        self.pub_tel_seq.publish(msg)
                        self.get_logger().info(f"[逆运算] 🚀 模块{mid} Arm{arm_idx + 1} 伸缩增量 {msg.position[0]:.1f}mm")
            else:
                self.get_logger().info(f"[逆运算] ⏭️ 模块{mid} 5臂伸缩阶段全为空指令，跳过下发")

            self._schedule_pressure(mid)
            
        except Exception as e:
            self.get_logger().error(f"模块{mid} 顺序执行异常: {e}")
    def cb_adjust_rotation(self, msg):
        self._handle_adjust(msg, "rotate")

    def cb_adjust_swing(self, msg):
        self._handle_adjust(msg, "swing")

    def cb_adjust_telescopic(self, msg):
        self._handle_adjust(msg, "extend")

    def _handle_adjust(self, msg, joint_name):
        """将前端微调指令立即转发到对应关节的功能节点，并启动7秒压力触发定时器"""
        try:
            device_id = msg.device_id
            arm_idx, _ = self._parse_device(device_id)

            if arm_idx is None or arm_idx < 0 or arm_idx > 4:
                self.get_logger().error(f"device_id(axis) {device_id} 非法")
                return

            module_id = msg.module_id
            msg.header.stamp = self.get_clock().now().to_msg()

            # 文档要求：微调指令同样遵循透传原则，原样转发
            if joint_name == "rotate":
                self.pub_rot_seq.publish(msg)
            elif joint_name == "swing":
                self.pub_sw_seq.publish(msg)
            elif joint_name == "extend":
                self.pub_tel_seq.publish(msg)
            else:
                self.get_logger().error(f"未知关节类型 {joint_name}")
                return

            self.get_logger().info(f"[微调] 🎯 Arm{arm_idx + 1} {joint_name} -> {msg.position[0]:.2f}")
            self._schedule_pressure(module_id)
        except Exception as e:
            self.get_logger().error(f"前端调节异常: {e}")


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
