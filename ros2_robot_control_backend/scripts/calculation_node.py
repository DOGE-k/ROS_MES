#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
节点A：最优托举点计算（含数据库记录）—— ROS2 / rclpy 版（scripts_me V2 统一 ID 栈）

- 算法逻辑与 ROS1 版（robot_control_backend/scripts/calculation_node.py）一一对应：
  可达域按「臂端零位 + 伸缩软限位」推导，摆动软限位参与硬约束，不再用旧 1~60cm 参数
- 统一 ID（msg消息格式设计 / 数据库设计V2.0）：
  * /module_arm_task 的 arms[] 携带 arm_id（臂级统一 ID 21~25，臂号 = arm_id - 20）
  * DB Calculation 表 V2.0 列名（Calculation_id 自增主键 / Create_time / Coordinates / Axis_result）
  * Unit_id 按数据库 V2.0 Unit 表 Arm_id 硬件编号口径填写（1~5 号臂 = 21~25）；
    记录整模块结果时 Device_id 留空（NULL）
"""

import os
import json
import time
import traceback
import sqlite3
import numpy as np
import open3d as o3d
import os
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from scipy.spatial import KDTree

import rclpy
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException
from std_msgs.msg import String


# =============== 性能监控装饰器 ===============
def timeit(func):
    def wrapper(*args, **kwargs):
        start = time.time()
        result = func(*args, **kwargs)
        duration = round((time.time() - start) * 1000, 2)
        wrapper.total_time = getattr(wrapper, 'total_time', 0) + duration
        wrapper.call_count = getattr(wrapper, 'call_count', 1)
        return result
    return wrapper


# =============== 配置类（属性由 update_config_from_env 动态设置） ===============
class Config:
    pass


def load_env_config(node):
    """从 .env 文件加载所有配置到环境变量（ROS2 安装布局：lib 下上一级找 rob_arm.env）"""
    env_path = os.path.join(os.path.dirname(__file__), '../rob_arm.env')
    if not os.path.exists(env_path):
        raise FileNotFoundError(f"配置文件 {env_path} 未找到")
    with open(env_path, 'r') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                os.environ[key] = value
    node.get_logger().info("✅ 节点A 已从 rob_arm.env 加载配置")


def update_config_from_env():
    """配置全部只读 rob_arm.env（缺失即 KeyError 暴露；env 改了算法参数自动生效）"""
    Config.VOXEL_SIZE             = float(os.environ['VOXEL_SIZE'])
    Config.MAX_WORKERS            = int(os.environ['MAX_WORKERS'])
    Config.MAX_SWING_ANGLE        = float(os.environ['MAX_SWING_ANGLE'])
    # 可达臂长区间由「臂端零位高度 + 伸缩软限位」推导，不再单独读 ARM_MIN/MAX_EXTEND：
    # 旧参数 1~60cm 与 TELESCOPIC_*（±20mm）差 30 倍，12cm 的绝对臂长被当成合法伸缩量放行。
    Config.ARM_TIP_HEIGHT_AT_ZERO = float(os.environ['ARM_TIP_HEIGHT_AT_ZERO'])
    Config.TELESCOPIC_MIN_MM      = float(os.environ['TELESCOPIC_MIN_MM'])
    Config.TELESCOPIC_MAX_MM      = float(os.environ['TELESCOPIC_MAX_MM'])
    Config.ARM_MIN_EXTEND = Config.ARM_TIP_HEIGHT_AT_ZERO + Config.TELESCOPIC_MIN_MM / 10.0   # cm
    Config.ARM_MAX_EXTEND = Config.ARM_TIP_HEIGHT_AT_ZERO + Config.TELESCOPIC_MAX_MM / 10.0   # cm
    Config.VERTICAL_CHECK_RADIUS  = float(os.environ['VERTICAL_CHECK_RADIUS'])
    Config.VERTICAL_FLAT_TOLERANCE = float(os.environ['VERTICAL_FLAT_TOLERANCE'])
    Config.SURFACE_EXTRACT_K      = int(os.environ['SURFACE_EXTRACT_K'])
    Config.SURFACE_ANGLE_THRESH   = float(os.environ['SURFACE_ANGLE_THRESH'])
    Config.NORMAL_RADIUS          = float(os.environ['NORMAL_RADIUS'])
    Config.HORIZONTAL_ANGLE_THRESH = float(os.environ['HORIZONTAL_ANGLE_THRESH'])
    Config.HORIZONTAL_Z_STD       = float(os.environ['HORIZONTAL_Z_STD'])
    Config.MIN_POINTS_FOR_PCA     = int(os.environ['MIN_POINTS_FOR_PCA'])
    Config.POINT_SELECT_STRATEGY  = os.environ['POINT_SELECT_STRATEGY']
    Config.DISTANCE_WEIGHT        = float(os.environ['DISTANCE_WEIGHT'])
    Config.ANGLE_WEIGHT           = float(os.environ['ANGLE_WEIGHT'])
    Config.DB_PATH                = os.environ['DB_PATH']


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


# =============== 工具函数（修正默认参数） ===============
@timeit
def extract_surface_points(points, k=None, angle_thresh=None):
    """提取表面点，参数可从 Config 读取或显式传入"""
    if k is None:
        k = Config.SURFACE_EXTRACT_K
    if angle_thresh is None:
        angle_thresh = Config.SURFACE_ANGLE_THRESH

    if len(points) < k:
        return points.copy()
    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(points)
    pcd.estimate_normals(
        search_param=o3d.geometry.KDTreeSearchParamKNN(k),
        fast_normal_computation=True
    )
    normals = np.asarray(pcd.normals)
    tree = KDTree(points)
    _, indices = tree.query(points, k=k+1)
    is_surface = np.zeros(len(points), dtype=bool)
    for i in range(len(points)):
        ref = normals[i]
        neighbor_normals = normals[indices[i][1:]]
        cos_angles = np.abs(np.dot(neighbor_normals, ref))
        angles = np.degrees(np.arccos(np.clip(cos_angles, -1, 1)))
        if np.max(angles) > angle_thresh:
            is_surface[i] = True
    return points[is_surface]


@timeit
def compute_point_normal(point, points, radius=None):
    """计算点的局部法向量"""
    if radius is None:
        radius = Config.NORMAL_RADIUS

    if len(points) < Config.MIN_POINTS_FOR_PCA:
        return np.array([0, 0, -1])
    dists = np.linalg.norm(points - point, axis=1)
    neighbor_indices = np.where(dists < radius)[0]
    if len(neighbor_indices) < Config.MIN_POINTS_FOR_PCA:
        return np.array([0, 0, -1])
    neighbor_pts = points[neighbor_indices]
    pcd_neighbor = o3d.geometry.PointCloud()
    pcd_neighbor.points = o3d.utility.Vector3dVector(neighbor_pts)
    pcd_neighbor.estimate_normals(
        search_param=o3d.geometry.KDTreeSearchParamKNN(len(neighbor_indices))
    )
    normal = np.asarray(pcd_neighbor.normals)[0]
    return normal if normal[2] < 0 else -normal


@timeit
def is_horizontal_plane(points):
    """检测点云是否为水平平面"""
    if len(points) < 3:
        return False, np.array([0, 0, 1])
    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(points)
    plane_model, inliers = pcd.segment_plane(
        distance_threshold=Config.HORIZONTAL_Z_STD,
        ransac_n=3,
        num_iterations=100
    )
    if len(inliers) < 0.5 * len(points):
        return False, np.array([0, 0, 1])
    normal = np.array(plane_model[:3])
    normal /= np.linalg.norm(normal)
    gravity = np.array([0, 0, 1])
    angle = np.degrees(np.arccos(np.clip(np.abs(np.dot(normal, gravity)), 0, 1)))
    z_std = np.std(points[:, 2])
    return (angle < Config.HORIZONTAL_ANGLE_THRESH) and (z_std < Config.HORIZONTAL_Z_STD), normal


# =============== 点选择与策略控制器 ===============
class FusionPointSelector:
    def __init__(self):
        self.stats = {"vertical": 0, "horizontal": 0, "surface": 0, "unreachable": 0}
        self.tree_cache = {}
        self.strategy_used = ""

    def downsample_points(self, points):
        if len(points) < 1000:
            return points
        pcd = o3d.geometry.PointCloud()
        pcd.points = o3d.utility.Vector3dVector(points)
        pcd = pcd.voxel_down_sample(Config.VOXEL_SIZE)
        return np.asarray(pcd.points)

    def get_cached_tree(self, points):
        points_hash = hash(points.tobytes())
        if points_hash in self.tree_cache:
            return self.tree_cache[points_hash]
        tree = KDTree(points)
        self.tree_cache[points_hash] = tree
        return tree

    def is_reachable(self, arm_base, alpha):
        """按真实可达域判定：臂长落在伸缩行程内，且摆动角不超软限位。

        角度口径与 kinematics 的 solve_3dof 完全一致：atan2(dxy, dz)，保留 dz 的符号。
        用 arcsin(dxy/r) 时结果恒在 0~90°，目标低于基座也会被判成小角度可达，
        下游再按 >90° 判不可达，两侧结论打架；atan2 在 dz<0 时给出 >90°，两边同口径。
        """
        d = np.asarray(alpha) - np.asarray(arm_base)
        r = float(np.linalg.norm(d))
        if r < 1e-6:
            return False
        dxy = float(np.linalg.norm(d[:2]))
        dz = float(d[2])
        phi = float(np.degrees(np.arctan2(dxy, dz)))
        return (Config.ARM_MIN_EXTEND <= r <= Config.ARM_MAX_EXTEND) and (phi <= Config.MAX_SWING_ANGLE)

    def find_optimal_point(self, base, points):
        if len(points) == 0:
            return None
        local = points - base
        r = np.linalg.norm(local, axis=1)
        dxy = np.linalg.norm(local[:, :2], axis=1)
        # 与 is_reachable / kinematics 同口径：atan2(dxy, dz)，低于基座的点得到 >90°
        phi = np.arctan2(dxy, local[:, 2])
        # 硬约束：臂长在伸缩行程内 + 摆动角在软限位内（phi 只做惩罚会选出够不到的点）
        valid_mask = (r >= Config.ARM_MIN_EXTEND) & (r <= Config.ARM_MAX_EXTEND) & \
                     (phi <= np.radians(Config.MAX_SWING_ANGLE))
        candidates = np.where(valid_mask)[0]

        if Config.POINT_SELECT_STRATEGY == "min_angle":
            self.strategy_used = "min_angle"
            return points[candidates[np.argmin(phi[candidates])]] if len(candidates) else None
        elif Config.POINT_SELECT_STRATEGY == "min_distance":
            self.strategy_used = "min_distance"
            return points[candidates[np.argmin(r[candidates])]] if len(candidates) else None
        else:  # balanced
            self.strategy_used = "balanced"
            if not len(candidates):
                return None
            r_score = (r - np.min(r)) / (np.max(r) - np.min(r) + 1e-6)
            phi_score = phi / np.max(phi) if np.max(phi) > 0 else 0
            combined = Config.DISTANCE_WEIGHT * r_score + Config.ANGLE_WEIGHT * phi_score
            return points[candidates[np.argmin(combined[candidates])]]

    def process_arm(self, arm_base, points):
        points = self.downsample_points(points)
        if len(points) == 0:
            return self._create_default_result(arm_base)
        res = self._try_vertical_strategy(arm_base, points)
        if res:
            return res
        res = self._try_horizontal_strategy(arm_base, points)
        if res:
            return res
        return self._surface_strategy(arm_base, points)

    def _try_vertical_strategy(self, arm_base, points):
        cx, cy, cz = arm_base
        mask = (points[:, 0] - cx)**2 + (points[:, 1] - cy)**2 < Config.VERTICAL_CHECK_RADIUS**2
        local_pts = points[mask]
        if len(local_pts) >= 5 and (np.max(local_pts[:, 2]) - np.min(local_pts[:, 2]) <= Config.VERTICAL_FLAT_TOLERANCE):
            target_z = np.median(local_pts[:, 2])
            alpha = np.array([cx, cy, target_z])
            if self.is_reachable(arm_base, alpha):
                self.stats["vertical"] += 1
                self.strategy_used = "vertical"
                return alpha, np.array([0, 0, -1]), "vertical"
        return None

    def _try_horizontal_strategy(self, arm_base, points):
        is_flat, _ = is_horizontal_plane(points)
        if is_flat:
            center = np.mean(points, axis=0)
            dist_sq = (points[:,0]-center[0])**2 + (points[:,1]-center[1])**2
            near_center = dist_sq < 4.0
            z_med = np.median(points[near_center, 2]) if np.sum(near_center) > 3 else center[2]
            alpha = np.array([center[0], center[1], z_med])
            # 只比高度会漏掉横向距离：平面质心可能在 30cm 外，摆动要 80°，臂根本摆不过去
            if self.is_reachable(arm_base, alpha):
                self.stats["horizontal"] += 1
                self.strategy_used = "horizontal"
                return alpha, np.array([0, 0, -1]), "horizontal"
        return None

    def _surface_strategy(self, arm_base, points):
        surface_pts = extract_surface_points(points) if len(points) > 50 else points
        if len(surface_pts) == 0:
            # 没识别出表面点（纯平面/稀疏点云很常见）：退回全部点。
            # 否则下面 argmin 会在空序列上抛 ValueError，把整条链路打断。
            surface_pts = points
        alpha = self.find_optimal_point(arm_base, surface_pts)
        if alpha is None:
            # 可达域内确实没有表面点：退回离基座最近的表面点，交给节点B判不可达，
            # 不再硬选一个够不到的点当成功结果。
            alpha = surface_pts[np.argmin(np.linalg.norm(surface_pts - arm_base, axis=1))]
            self.stats["unreachable"] += 1
        beta = compute_point_normal(alpha, points)
        self.stats["surface"] += 1
        return alpha, beta, self.strategy_used

    def _create_default_result(self, arm_base):
        cx, cy, cz = arm_base
        # 默认托举点取臂端零位，等于「伸出去 0」，不再用独立的 DEFAULT_HEIGHT
        alpha = np.array([cx, cy, cz + Config.ARM_TIP_HEIGHT_AT_ZERO])
        return alpha, np.array([0, 0, -1]), "default"


# =============== ROS2 节点A ===============
class PointSelectorNode(Node):
    def __init__(self):
        super().__init__('arm_point_selector')

        # 先加载 rob_arm.env，再读话题名/参数（否则 os.environ 里还没有这些键）
        load_env_config(self)
        update_config_from_env()

        # 话题名称强制从环境变量读取（无默认值，缺失直接报错）
        topic_module_arm_task = os.environ['ROS_TOPIC_MODULE_ARM_TASK']
        topic_arm_alpha_beta = os.environ['ROS_TOPIC_ARM_ALPHA_BETA']
        topic_arm_fusion_stats = os.environ['ROS_TOPIC_ARM_FUSION_STATS']

        self.callback_group = ReentrantCallbackGroup()
        self.selector = FusionPointSelector()
        self.executor_pool = ThreadPoolExecutor(max_workers=Config.MAX_WORKERS)

        # ---------- ROS2 订阅/发布（对应 ROS1 的 rospy.Subscriber/Publisher/Timer）----------
        self.create_subscription(String, topic_module_arm_task, self.task_callback, 10,
                                 callback_group=self.callback_group)
        self.pub_alpha_beta = self.create_publisher(String, topic_arm_alpha_beta, 10)
        self.stats_pub = self.create_publisher(String, topic_arm_fusion_stats, 1)
        self.create_timer(10.0, self.publish_stats, callback_group=self.callback_group)

        # 数据库连接
        self.conn = sqlite3.connect(resolve_db_path(), check_same_thread=False)
        self._create_table()
        self.get_logger().info(f"✅ 节点A 数据库已连接，路径: {resolve_db_path()}")
        self.get_logger().info("节点A（最优点选取）ROS2 启动，话题已从 .env 加载")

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
        注意 Unit_id 列的严格含义是 Unit 表自增主键（模块确认流程维护），
        计算侧以 Arm_id 硬件编号标识，可通过 (Module_id, Arm_id) 唯一键回查。"""
        return arm_id + 20 if 1 <= arm_id <= 5 else None

    def task_callback(self, msg):
        """ROS消息回调：提交任务至计算池，立刻返回，不阻塞消息线程"""
        try:
            fut = self.executor_pool.submit(self._task_work, msg.data)
            fut.add_done_callback(self._on_task_done)
        except Exception as e:
            self.get_logger().error(f"task回调异常: {str(e)}")

    @timeit
    def _task_work(self, json_str):
        modules = json.loads(json_str)
        out = []
        futures = [self.executor_pool.submit(self.process_module, mod) for mod in modules]
        for future in futures:
            res = future.result()
            if res:
                out.append(res)
        for mod in out:
            module_id = mod["module_id"]
            coord_dict = {}
            position_dict = {}
            for arm in mod["alpha_beta"]:
                arm_id = arm["arm_id"]
                unit = self.arm_to_unit(arm_id)
                coord_dict[str(unit)] = {
                    "alpha": arm["alpha"],
                    "arm_id": arm_id,
                    "base": arm["base"],
                    "strategy": arm["strategy"]
                }
                position_dict[str(unit)] = arm["beta"]
            self._save_module_record(module_id, coord_dict, position_dict)
        return out

    def _on_task_done(self, future):
        try:
            out = future.result()
            if out:
                msg_out = String()
                msg_out.data = json.dumps(out, ensure_ascii=False)
                self.pub_alpha_beta.publish(msg_out)
                self.get_logger().info(f"节点A 发送 {len(out)} 个模块（αβ结果）")
        except Exception as e:
            self.get_logger().error(f"计算任务完成回调异常 {e}\n{traceback.format_exc()}")

    def _save_module_record(self, module_id, coord_dict, position_dict):
        """记录整模块结果：DB V2.0 规定 Device_id 留空；Unit_id 为模块级记录亦留空（臂信息在 JSON 内）"""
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
                None,             # 整模块记录：Unit_id 留空（DB V2.0）
                None,             # 整模块记录：Device_id 留空（DB V2.0）
                2,
                json.dumps(coord_dict),
                json.dumps(position_dict),
                False,
                ""
            ))
            self.conn.commit()
        except Exception as e:
            self.get_logger().error(f"数据库写入失败: {e}")

    def process_module(self, mod):
        try:
            mid = mod["module_id"]
            pts = np.array(mod["points"])
            # 统一 ID：arms[] 携带 arm_id（21~25）+ base；兼容旧的纯坐标数组格式
            arms_raw = mod["arms"]
            if arms_raw and isinstance(arms_raw[0], dict):
                arm_items = [{"arm_id": int(a["arm_id"]) - 20, "base": np.array(a["base"], dtype=np.float64)}
                             for a in arms_raw]
            else:
                arm_items = [{"arm_id": i + 1, "base": np.array(base, dtype=np.float64)}
                             for i, base in enumerate(arms_raw)]
            # 责任田：按臂间距把模块点云切成条带，每臂只在自己 ±spacing/2 范围内找点。
            # 不切的话五条臂会在同一片点云里各自选最近点，出现抢点或选到别人地盘的情况。
            ys = [float(a["base"][1]) for a in arm_items]
            spacing = (ys[1] - ys[0]) if len(ys) >= 2 else 0.0
            arm_results = []
            tasks = []
            for idx, item in enumerate(arm_items):
                base = item["base"]
                if spacing > 1e-6:
                    lo, hi = base[1] - spacing / 2.0, base[1] + spacing / 2.0
                    if idx == len(arm_items) - 1:
                        # 最后一条臂的条带上界含端点，避免臂间距边缘的点被漏掉
                        seg = pts[(pts[:, 1] >= lo) & (pts[:, 1] <= hi)]
                    else:
                        seg = pts[(pts[:, 1] >= lo) & (pts[:, 1] < hi)]
                else:
                    seg = pts
                tasks.append({
                    "arm_id": item["arm_id"],
                    "base": base,
                    "band_pts": len(seg),
                    "future": None if len(seg) == 0 else
                              self.executor_pool.submit(self.selector.process_arm, base, seg.copy())
                })
            for task in tasks:
                if task["future"] is None:
                    # 本条臂的条带里一个点都没有：按"无料"处理，不再拿全模块点云硬选
                    alpha, beta, _ = self.selector._create_default_result(task["base"])
                    strategy = "no_material"
                else:
                    alpha, beta, strategy = task["future"].result()
                arm_results.append({
                    "arm_id": task["arm_id"],
                    "base": np.round(task["base"], 2).tolist(),
                    "alpha": np.round(alpha, 2).tolist(),
                    "beta": np.round(beta, 4).tolist(),
                    "strategy": strategy,
                    "band_pts": task["band_pts"]
                })
            return {"module_id": mid, "alpha_beta": arm_results}
        except Exception as e:
            self.get_logger().error(f"模块处理异常: {e}\n{traceback.format_exc()}")
            return None

    def publish_stats(self):
        stats = self.selector.stats
        total = sum(stats.values())
        msg = String()
        msg.data = json.dumps({"total": total, **stats})
        self.stats_pub.publish(msg)

    def shutdown_hook(self):
        self.executor_pool.shutdown(wait=True)
        self.conn.close()
        self.get_logger().info("节点A 数据库连接已关闭")


def main(args=None):
    rclpy.init(args=args)
    node = None
    try:
        node = PointSelectorNode()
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
