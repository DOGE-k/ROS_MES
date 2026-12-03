#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
节点B（V2）：角度解算与控制指令发布 —— ROS2 / rclpy 版（scripts_me V2 统一 ID 栈）

与 ROS1 版（robot_control_backend/scripts/kinematics_node.py）逻辑一一对应：
  - 5 臂映射，device_id 即 AXIS 寻址单元（每臂 3 轴 J1/J2/J3 = 3n-2/3n-1/3n）
  - 三轴限位全部由 rob_arm.env 控制，逆解按软限位裁剪，不可达目标三轴置 0 上报
  - 空指令占位：模块未分配到的臂补 position=0 空指令，保证控制节点收齐 5 臂×3 轴

统一 ID（msg消息格式设计 / 数据库设计V2.0）：
  - 指令 msg：module_id 为业务模块号（uint16，经模块确认绑定 SEG），device_id = CAN 轴号 1~15
  - DB Calculation 表 V2.0 列名；Unit_id 按 Unit 表 Arm_id 硬件编号口径（1~5 号臂 = 21~25），
    记录整臂结果时 Device_id 留空（NULL）；Axis_result 单位：旋转/摆动 度，伸缩 mm
"""

import os
import json
import traceback
import numpy as np
import math
import time
import sqlite3
from datetime import datetime
from threading import Lock
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import rclpy
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor, ExternalShutdownException
from rclpy.callback_groups import ReentrantCallbackGroup
from std_msgs.msg import String
from robot_control_backend.msg import RotationCmd, SwingCmd, TelescopicCmd


# ===================== 配置加载 =====================
def load_env_config(node):
    """从 .env 文件强制加载所有配置到环境变量（文件必须存在）"""
    env_path = os.path.join(os.path.dirname(__file__), '../rob_arm.env')
    if not os.path.exists(env_path):
        raise FileNotFoundError(f"配置文件 {env_path} 未找到")
    with open(env_path, 'r') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                os.environ[key] = value
    node.get_logger().info("✅ 节点B 已从 rob_arm.env 加载配置")


def resolve_db_path():
    """解析数据库路径：绝对路径直接用（上级目录不存在则回退仓库根 ros_database.db），
    相对路径相对仓库根解析，保证 data_process/calculation/kinematics 连同一个库"""
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
    db_path = os.environ.get('DB_PATH', 'ros_database.db')
    if os.path.isabs(db_path):
        if os.path.isdir(os.path.dirname(db_path)):
            return db_path
        return os.path.join(repo_root, 'ros_database.db')
    return os.path.join(repo_root, db_path)


# ===================== 配置参数（全部从环境变量强制读取） =====================
class Config:
    """所有参数通过 update_config_from_env 动态添加，无默认值"""
    pass


def update_config_from_env():
    """强制从环境变量读取运动学参数，缺少任何一项将引发 KeyError"""
    # 三轴绝对限位（与轴级节点共用同一组配置键）
    Config.ROTATION_MIN_ANGLE = float(os.environ['ROTATION_MIN_ANGLE'])
    Config.ROTATION_MAX_ANGLE = float(os.environ['ROTATION_MAX_ANGLE'])
    Config.SWING_MIN_ANGLE    = float(os.environ['SWING_MIN_ANGLE'])
    Config.MAX_SWING_ANGLE    = float(os.environ['MAX_SWING_ANGLE'])
    Config.TELESCOPIC_MIN_MM  = float(os.environ['TELESCOPIC_MIN_MM'])
    Config.TELESCOPIC_MAX_MM  = float(os.environ['TELESCOPIC_MAX_MM'])
    # 伸缩轴零点：伸缩读数为 0 时，臂端接触面距基座的高度（cm，现场实测 12.5）
    Config.ARM_TIP_HEIGHT_AT_ZERO = float(os.environ['ARM_TIP_HEIGHT_AT_ZERO'])
    # 单次伸缩增量告警阈值（mm），超过仅告警，不裁剪解算结果
    Config.TELESCOPIC_MAX_DELTA_MM = float(os.environ['TELESCOPIC_MAX_DELTA_MM'])
    Config.MAX_WORKERS      = int(os.environ['MAX_WORKERS'])
    Config.CYCLE_INTERVAL   = float(os.environ['CYCLE_INTERVAL'])       # 指令周期间隔


# ===================== 运动学解算 =====================
def solve_3dof(arm_base, target_p):
    """3自由度逆运动学解算，返回 (j1_deg, j2_deg, j3_ext_cm, reachable, reason)。

    图纸下发：解算结果必须按 rob_arm.env 的三轴软限位裁剪后再下发。
    轴节点（rotation/swing/telescopic）对超位指令是直接丢弃并回执 CmdAck，
    解算端不裁剪会导致图纸指令全部被判超位、命令下发不出去。
    微调不经过本节点，不受此裁剪影响。

    j3_ext_cm 是**相对臂端零位的伸出量**，不是基座到目标的绝对距离。
    reachable=False 表示即使裁到限位也够不到目标（摆动超软限位，或伸出量超行程），
    调用方据此把三轴置 0 并上报，不再把「歪着伸过去但托空」当成功指令发出去。
    """
    dx, dy, dz = target_p - arm_base
    dxy = np.hypot(dx, dy)
    r = float(np.hypot(dxy, dz))

    # 旋转轴限位裁剪（°）
    j1 = np.degrees(np.arctan2(dy, dx)) if dxy > 1e-3 else 0.0
    j1_clipped = float(np.clip(j1, Config.ROTATION_MIN_ANGLE, Config.ROTATION_MAX_ANGLE))
    if not np.isclose(j1_clipped, j1):
        pass  # 裁剪后仍可达的旋转目标直接用裁剪值，无需告警（旋转角全周可用）
    j1 = j1_clipped

    # 摆动轴限位裁剪（°）
    # 用 atan2(dxy, dz)，保留 dz 的符号：目标低于基座时 J2 > 90°，会被判不可达。
    # calculation 侧的 is_reachable / find_optimal_point 已统一改为此口径，两侧结论一致，
    # 不要在任何一侧退回 arcsin(dxy/r)。
    ideal_j2 = np.pi/2 if abs(dz) < 1e-6 else np.arctan2(dxy, dz)
    j2_deg = np.degrees(ideal_j2)
    j2_clipped = float(np.clip(j2_deg, Config.SWING_MIN_ANGLE, Config.MAX_SWING_ANGLE))
    swing_ok = bool(np.isclose(j2_clipped, j2_deg))

    # 伸缩轴：先用裁剪后的摆动角反算需要的臂长（保高度），再减掉零位得到伸出量。
    cos_j2 = float(np.cos(np.radians(j2_clipped)))
    reach_cm = r if abs(cos_j2) < 1e-6 else float(dz) / cos_j2

    # 轴节点限位单位是 mm，伸出量单位是 cm，需先换算
    j3_raw = reach_cm - Config.ARM_TIP_HEIGHT_AT_ZERO
    j3_min_cm = Config.TELESCOPIC_MIN_MM / 10.0
    j3_max_cm = Config.TELESCOPIC_MAX_MM / 10.0
    j3 = float(np.clip(j3_raw, j3_min_cm, j3_max_cm))
    ext_ok = bool(np.isclose(j3, j3_raw))

    if not swing_ok:
        reason = (f"摆动 {np.degrees(ideal_j2):.2f}° 超出软限位 "
                  f"[{Config.SWING_MIN_ANGLE:.1f}, {Config.MAX_SWING_ANGLE:.1f}]°")
        reachable = False
    elif not ext_ok:
        reason = (f"伸缩需 {j3_raw * 10:.1f}mm 超出软限位 "
                  f"[{Config.TELESCOPIC_MIN_MM:.0f}, {Config.TELESCOPIC_MAX_MM:.0f}]mm")
        reachable = False
    else:
        reason = ""
        reachable = True

    return round(j1, 2), round(j2_deg, 2), round(j3, 3), reachable, reason


# ===================== ROS2 节点B =====================
class KinematicsNode(Node):
    """逆运动学节点：接收最优托举点，发布增量指令，并记录数据库"""

    def __init__(self):
        super().__init__('arm_kinematics')
        load_env_config(self)
        update_config_from_env()

        # ---------- 从环境变量强制读取话题名称 ----------
        topic_alpha_beta = os.environ['ROS_TOPIC_ARM_ALPHA_BETA']
        topic_rot_fb = os.environ['ROS_TOPIC_ROTATION_FEEDBACK']
        topic_sw_fb  = os.environ['ROS_TOPIC_SWING_FEEDBACK']
        topic_tel_fb = os.environ['ROS_TOPIC_TELESCOPE_FEEDBACK']
        # 输出话题（即控制节点的输入话题）
        topic_rot_cmd = os.environ['ROS_TOPIC_KINEMATICS_ROTATION_CMD_INPUT']
        topic_sw_cmd  = os.environ['ROS_TOPIC_KINEMATICS_SWING_CMD_INPUT']
        topic_tel_cmd = os.environ['ROS_TOPIC_KINEMATICS_TELESCOPIC_CMD_INPUT']

        self.callback_group = ReentrantCallbackGroup()
        self.compute_pool = ThreadPoolExecutor(max_workers=Config.MAX_WORKERS)

        self.arm_states = {}      # 指令队列状态
        self.lock = Lock()

        # 队列统一由固定周期定时器驱动：不再为每条指令创建“一次性”定时器。
        # create_timer 在 ROS2 里是周期定时器，逐条创建且不 cancel 会导致定时器累积。
        queue_tick = max(0.05, min(0.5, Config.CYCLE_INTERVAL / 10.0))
        self.queue_timer = self.create_timer(
            queue_tick, self._drain_arm_queues, callback_group=self.callback_group)

        # ---------- 订阅目标信息 ----------
        self.create_subscription(String, topic_alpha_beta, self.alpha_beta_callback, 10,
                                 callback_group=self.callback_group)

        # ---------- 订阅硬件反馈（V2：device_id 即轴号，单位 度/mm）----------
        self.current_state = {}   # arm_id -> {rotation, swing, telescopic}
        self.create_subscription(RotationCmd, topic_rot_fb, self.rotation_feedback_cb, 10,
                                 callback_group=self.callback_group)
        self.create_subscription(SwingCmd, topic_sw_fb, self.swing_feedback_cb, 10,
                                 callback_group=self.callback_group)
        self.create_subscription(TelescopicCmd, topic_tel_fb, self.telescopic_feedback_cb, 10,
                                 callback_group=self.callback_group)

        # ---------- 发布指令 ----------
        self.pub_rotation   = self.create_publisher(RotationCmd, topic_rot_cmd, 10)
        self.pub_swing      = self.create_publisher(SwingCmd, topic_sw_cmd, 10)
        self.pub_telescopic = self.create_publisher(TelescopicCmd, topic_tel_cmd, 10)

        # ---------- 数据库初始化 ----------
        self.conn = sqlite3.connect(resolve_db_path(), check_same_thread=False)
        self._create_table()
        self.get_logger().info(f"✅ 节点B 数据库已连接，路径: {resolve_db_path()}")
        self.get_logger().info(f"节点B（增量模式）ROS2 启动 | 周期间隔: {Config.CYCLE_INTERVAL}s")

    def _create_table(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS Calculation (
                Calculation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                Create_time    DATETIME NOT NULL,
                Creator_id     INTEGER NOT NULL,
                Work_id        INTEGER NOT NULL,
                Module_id      INTEGER,
                Unit_id        INTEGER,
                Device_id      INTEGER,
                Is_read        INTEGER NOT NULL,
                Coordinates    TEXT,
                Axis_result    TEXT,
                Del_flag       BOOL DEFAULT false,
                Notes          TEXT
            )
        """)
        self.conn.commit()
        # V2 结构自检：库仍是旧结构时直接报错，避免运行期写入静默失败
        cols = {row[1].lower() for row in self.conn.execute("PRAGMA table_info(Calculation)")}
        missing = {'calculation_id', 'create_time', 'creator_id', 'coordinates', 'axis_result'} - cols
        if missing:
            raise RuntimeError(f"数据库表 Calculation 仍是旧结构，缺少列 {sorted(missing)}；请先执行 V2 迁移")

        # V2 结构自检：库仍是旧结构时直接报错，避免运行期写入静默失败
        cols = {row[1].lower() for row in self.conn.execute("PRAGMA table_info(Calculation)")}
        missing = {'calculation_id', 'create_time', 'creator_id', 'coordinates', 'axis_result'} - cols
        if missing:
            raise RuntimeError(
                f"数据库表 Calculation 仍是旧结构，缺少列 {sorted(missing)}；请先执行 V2 迁移")

    @staticmethod
    def arm_to_unit(arm_id):
        """统一 ID（数据库 V2.0 Unit 表 Arm_id 硬件编号口径）：1~5 号臂 = 21~25。
        Unit_id 列的严格含义是 Unit 表自增主键（模块确认流程维护），
        计算侧以 Arm_id 硬件编号标识，可通过 (Module_id, Arm_id) 唯一键回查。"""
        return arm_id + 20 if 1 <= arm_id <= 5 else None

    @staticmethod
    def axis_to_arm(device_id):
        """V2：device_id 即 CAN 轴号 AXIS，臂号 = (AXIS-1)//3 + 1（AXIS 1~15 → 臂 1~5）"""
        return (int(device_id) - 1) // 3 + 1

    # ----- 硬件反馈回调（V2：device_id 即轴号，单位 度/mm，直接存入 current_state）-----
    def rotation_feedback_cb(self, msg):
        arm_id = self.axis_to_arm(msg.device_id)
        self._ensure_arm(arm_id)
        self.current_state[arm_id]["rotation"] = msg.position[0]

    def swing_feedback_cb(self, msg):
        arm_id = self.axis_to_arm(msg.device_id)
        self._ensure_arm(arm_id)
        self.current_state[arm_id]["swing"] = msg.position[0]

    def telescopic_feedback_cb(self, msg):
        """伸缩轴为直线位移轴：反馈已是 mm，直接存入 current_state"""
        arm_id = self.axis_to_arm(msg.device_id)
        self._ensure_arm(arm_id)
        self.current_state[arm_id]["telescopic"] = msg.position[0]

    def _ensure_arm(self, arm_id):
        if arm_id not in self.current_state:
            self.current_state[arm_id] = {"rotation":0.0, "swing":0.0, "telescopic":0.0}
        if arm_id not in self.arm_states:
            self.arm_states[arm_id] = {"last_time":0, "pending_cmds":deque()}

    # ----- 主回调：接收最优托举点，解算后入队 -----
    def alpha_beta_callback(self, msg):
        try:
            fut = self.compute_pool.submit(self._task_work, msg.data)
            fut.add_done_callback(self._on_task_done)
        except Exception as e:
            self.get_logger().error(f"节点B回调异常: {e}\n{traceback.format_exc()}")

    def _task_work(self, json_str):
        start_time = time.time()
        modules = json.loads(json_str)
        all_module_results = []
        futures = [self.compute_pool.submit(self.process_module, mod) for mod in modules]
        for future in futures:
            res = future.result()
            if res:
                all_module_results.append(res)

        for mod_res in all_module_results:
            mid = mod_res["module_id"]
            active_arm_ids = set()
            for arm_res in mod_res["arm_result"]:
                arm_id = arm_res["arm_id"]
                active_arm_ids.add(arm_id)
                cmd = {
                    "module_id": mid,
                    "arm_id": arm_id,
                    "target_j1": arm_res["j1_rotate_deg"],
                    "target_j2": arm_res["j2_swing_deg"],
                    "target_j3_cm": arm_res["j3_extend_cm"],
                    "reachable": arm_res.get("reachable", True),
                    "reason": arm_res.get("reason", ""),
                }
                with self.lock:
                    self._ensure_arm(arm_id)
                    self.arm_states[arm_id]["pending_cmds"].append(cmd)
            self.get_logger().info(f"📥 模块{mid} 指令已加入队列")

            # V2 空指令占位：本模块未分配到的臂无需动作，补齐 position=0 的空指令，
            # 保证控制节点能收齐 5 臂×3 轴（否则其指令缓冲会永久等待）
            for arm_id in range(1, 6):
                if arm_id in active_arm_ids:
                    continue
                zero_cmd = {"module_id": mid, "arm_id": arm_id, "empty": True}
                with self.lock:
                    self._ensure_arm(arm_id)
                    self.arm_states[arm_id]["pending_cmds"].append(zero_cmd)
                self.get_logger().info(f"📥 模块{mid} Arm{arm_id} 无需动作，已生成 position=0 空指令占位")

        for arm_id in list(self.arm_states.keys()):
            self.process_arm_queue(arm_id)

        duration = round((time.time() - start_time) * 1000, 2)
        return {"module_cnt": len(all_module_results), "ms": duration}

    def _on_task_done(self, future):
        try:
            ret = future.result()
            self.get_logger().info(f"节点B 处理 {ret['module_cnt']} 个模块 | 耗时 {ret['ms']}ms")
        except Exception as e:
            self.get_logger().error(f"节点B计算任务完成回调异常: {e}\n{traceback.format_exc()}")

    def _drain_arm_queues(self):
        """固定周期扫描所有臂的队列；到点就发一条，队列空则什么都不做。"""
        for arm_id in list(self.arm_states.keys()):
            self.process_arm_queue(arm_id)

    def process_arm_queue(self, arm_id):
        """到点则从队列取出一条指令并发布，由固定周期定时器统一驱动。"""
        with self.lock:
            state = self.arm_states.get(arm_id)
            if not state or not state["pending_cmds"]:
                return
            now = time.time()
            if now - state["last_time"] < Config.CYCLE_INTERVAL:
                return
            cmd = state["pending_cmds"].popleft()
            state["last_time"] = now
        self.publish_cmd(cmd)

    def publish_cmd(self, cmd):
        """发布一条指令（三个轴）并写入数据库"""
        mid = cmd["module_id"]
        arm_id = cmd["arm_id"]
        # 空指令无目标值，用 0 占位（后续分支不会使用）
        target_j1 = cmd.get("target_j1", 0.0)
        target_j2 = cmd.get("target_j2", 0.0)
        target_j3_cm = cmd.get("target_j3_cm", 0.0)

        self._ensure_arm(arm_id)

        # V2 空指令：该臂本模块无需动作，三轴增量精确为 0（不读取反馈基准，避免缺反馈时取不到状态）
        if cmd.get("empty"):
            delta_rot = delta_sw = delta_tel = 0.0
        elif not cmd.get("reachable", True):
            # 目标不可达：裁到限位也够不到，发出去只会「歪着伸过去但托空」，
            # 且不会报错，比不动更隐蔽。这里三轴置 0 并上报原因。
            delta_rot = delta_sw = delta_tel = 0.0
            self.get_logger().error(f"⛔ 模块{mid} 臂{arm_id} 目标不可达，三轴保持不动 | {cmd.get('reason', '未知')}")
        else:
            cur_rot = self.current_state[arm_id]["rotation"]
            cur_sw  = self.current_state[arm_id]["swing"]
            cur_tel = self.current_state[arm_id]["telescopic"]

            # 计算增量（目标 - 当前 = 应移动的增量）
            # 旋转角按 ±180° 最短路径环绕：+170° → −170° 应走 +20°，不是 −340°
            delta_rot = (target_j1 - cur_rot + 180.0) % 360.0 - 180.0
            delta_sw  = target_j2 - cur_sw
            target_j3_mm = target_j3_cm * 10.0
            delta_tel = target_j3_mm - cur_tel

            # 解算目标已在 solve_3dof 按三轴软限位裁剪，这里只按裁剪后的目标求增量，
            # 不再额外裁剪增量，保证轴节点收到的是限位内的位置。
            if abs(delta_tel) > Config.TELESCOPIC_MAX_DELTA_MM:
                self.get_logger().warn(
                    f"臂{arm_id} 伸缩增量 {delta_tel:.2f}mm 超过建议单次值 "
                    f"{Config.TELESCOPIC_MAX_DELTA_MM:.1f}mm，按已裁剪目标下发")

        # 统一 ID：device_id 即 CAN 轴号 AXIS（每臂 3 轴，臂n 的 J1/J2/J3 = 3n-2/3n-1/3n）
        #   Arm1: 1/2/3  Arm2: 4/5/6  ...  Arm5: 13/14/15
        dev_rot = (arm_id - 1) * 3 + 1
        dev_sw  = (arm_id - 1) * 3 + 2
        dev_tel = (arm_id - 1) * 3 + 3

        now = self.get_clock().now().to_msg()
        # 旋转增量（度）
        rot_msg = RotationCmd()
        rot_msg.header.stamp = now
        rot_msg.module_id = mid
        rot_msg.device_id = dev_rot
        rot_msg.position = [float(delta_rot)]
        self.pub_rotation.publish(rot_msg)

        # 摆动增量（度）
        sw_msg = SwingCmd()
        sw_msg.header.stamp = now
        sw_msg.module_id = mid
        sw_msg.device_id = dev_sw
        sw_msg.position = [float(delta_sw)]
        self.pub_swing.publish(sw_msg)

        # 伸缩增量（mm）
        tel_msg = TelescopicCmd()
        tel_msg.header.stamp = now
        tel_msg.module_id = mid
        tel_msg.device_id = dev_tel
        tel_msg.position = [float(delta_tel)]
        self.pub_telescopic.publish(tel_msg)

        # 写入数据库（DB V2.0：整臂记录 Device_id 留空，轴调整量在 Axis_result JSON 中）；
        # 不可达时把原因写进 Notes 供后端/前端展示
        alpha = [target_j1, target_j2, target_j3_cm]
        notes = "" if cmd.get("reachable", True) else f"不可达：{cmd.get('reason', '')}"
        self._save_arm_record(mid, arm_id, alpha, delta_rot, delta_sw, delta_tel, notes)

        if cmd.get("reachable", True):
            self.get_logger().info(
                f"📤 模块{mid} 臂{arm_id} | 旋转增量:{delta_rot:+.2f}° "
                f"摆动增量:{delta_sw:+.2f}° 伸缩增量:{delta_tel:+.1f}mm")
        else:
            self.get_logger().warn(
                f"📤 模块{mid} 臂{arm_id} | 不可达，三轴 0 增量（{cmd.get('reason', '未知')}）")

    def _save_arm_record(self, module_id, arm_id, alpha, delta_rot, delta_sw, delta_tel, notes=""):
        """存储一条臂记录到 Calculation 表（V2.0 列名）。

        Device_id 按数据库规范留空（记录整臂结果）；真正的电机轴号在 Axis_result JSON 的 key 中
        （CAN 轴号 AXIS 1~15），旋转/摆动单位度、伸缩单位 mm。"""
        unit = self.arm_to_unit(arm_id)

        coord_dict = {str(unit): alpha}
        position_dict = {
            str((arm_id - 1) * 3 + 1): round(delta_rot, 2),
            str((arm_id - 1) * 3 + 2): round(delta_sw, 2),
            str((arm_id - 1) * 3 + 3): round(delta_tel, 1)
        }

        create_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            self.conn.execute("""
                INSERT INTO Calculation
                (Create_time, Creator_id, Work_id, Module_id, Unit_id, Device_id,
                 Is_read, Coordinates, Axis_result, Del_flag, Notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                create_time,
                1,
                1,
                module_id,
                unit,
                None,             # 整臂记录：Device_id 留空（DB V2.0）
                2,
                json.dumps(coord_dict),
                json.dumps(position_dict),
                False,
                notes
            ))
            self.conn.commit()
        except Exception as e:
            self.get_logger().error(f"数据库写入失败: {e}")

    def process_module(self, mod):
        """处理单个模块，返回臂的解算结果"""
        try:
            mid = mod["module_id"]
            arm_items = mod["alpha_beta"]
            arm_results = []
            # 内层直接串行解算：同一个 compute_pool 再 submit 会与 process_module
            # 互相等待，模块数 ≥ MAX_WORKERS-1 时线程饥饿死锁。
            for item in arm_items:
                res = self.process_single_arm(item)
                res["arm_id"] = item["arm_id"]
                res["base_pos"] = item["base"]
                res["strategy"] = item.get("strategy", "unknown")
                dx = res["alpha"][0] - item["base"][0]
                dy = res["alpha"][1] - item["base"][1]
                dz = res["alpha"][2] - item["base"][2]
                res["distance"] = round(math.sqrt(dx**2 + dy**2 + dz**2), 2)
                arm_results.append(res)
            return {"module_id": mid, "arm_result": arm_results}
        except Exception as e:
            self.get_logger().error(f"模块解算异常: {e}\n{traceback.format_exc()}")
            return None

    def process_single_arm(self, item):
        """单个机械臂的运动学解算"""
        base = np.array(item["base"])
        alpha = np.array(item["alpha"])
        j1, j2, j3, reachable, reason = solve_3dof(base, alpha)
        return {
            "alpha": alpha.tolist(),
            "beta": item["beta"],
            "j1_rotate_deg": j1,
            "j2_swing_deg": j2,
            "j3_extend_cm": j3,
            "reachable": reachable,
            "reason": reason,
        }

    def shutdown_hook(self):
        timer = getattr(self, 'queue_timer', None)
        if timer is not None:
            timer.cancel()
            self.destroy_timer(timer)
        self.compute_pool.shutdown(wait=True)
        self.conn.close()
        self.get_logger().info("✅ 节点B 数据库连接已关闭")


def main(args=None):
    rclpy.init(args=args)
    node = None
    try:
        node = KinematicsNode()
        executor = MultiThreadedExecutor(num_threads=2)
        executor.add_node(node)
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if node is not None:
            node.shutdown_hook()
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
