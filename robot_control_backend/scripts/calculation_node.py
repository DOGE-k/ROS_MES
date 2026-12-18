#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
节点A：最优托举点计算（含数据库记录）
所有算法参数可从 .env 覆盖，未定义则使用内置默认值。
话题等关键配置强制从 .env 读取，缺失则报错。
"""

import rospy
import json
import numpy as np
import time
import sqlite3
import open3d as o3d
import os
from datetime import datetime, timedelta
from itertools import count
from concurrent.futures import ThreadPoolExecutor
from scipy.spatial import KDTree
from std_msgs.msg import String

# Createtime 是 calculation 表的主键，同一批模块在毫秒内连续写库时，
# datetime.now() 有可能落在同一微秒（Windows 的时钟分辨率更粗），导致唯一约束冲突。
# 这里给每次取时间戳叠加一个单调递增的微秒偏移，保证进程内绝不重复。
_TS_SEQ = count(1)


def next_createtime():
    """生成进程内唯一的 Createtime（单调递增，保留微秒 6 位）。"""
    return (datetime.now() + timedelta(microseconds=next(_TS_SEQ))).strftime("%Y-%m-%d %H:%M:%S.%f")


# =============== 性能监控装饰器 ===============
def timeit(func):
    def wrapper(*args, **kwargs):
        start = time.time()
        result = func(*args, **kwargs)
        duration = round((time.time() - start) * 1000, 2)
        wrapper.total_time = getattr(wrapper, 'total_time', 0) + duration
        wrapper.call_count = getattr(wrapper, 'call_count', 0) + 1
        return result
    return wrapper


# =============== 配置类（属性由 update_config_from_env 动态设置） ===============
class Config:
    pass


def load_env_config():
    """从 .env 文件加载所有配置到环境变量"""
    env_path = os.path.join(os.path.dirname(__file__), '../rob_arm.env')
    if not os.path.exists(env_path):
        raise FileNotFoundError(f"配置文件 {env_path} 未找到")
    with open(env_path, 'r') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                os.environ[key] = value
    rospy.loginfo("✅ 节点A 已从 rob_arm.env 加载配置")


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

        旧的判定只有 r ∈ [1, 60]cm，与伸缩轴 ±20mm 的实际行程差 30 倍，
        会把 22° 的摆动目标选出来，下游再裁到 15°，臂实际够不到还照常下发。
        """
        d = np.asarray(alpha) - np.asarray(arm_base)
        r = float(np.linalg.norm(d))
        if r < 1e-6:
            return False
        dxy = float(np.linalg.norm(d[:2]))
        # 摆动角 = 与竖直方向的夹角，正确口径是 atan2(水平投影, 竖直分量)，取值 0~180°。
        # arcsin(dxy/r) 只在目标高于基座（dz>0）时与它等价；目标落到基座下方时
        # 会把 168.69° 算成 11.31°，于是够不到的点被判成合法候选。
        phi = np.degrees(np.arctan2(dxy, d[2]))
        return (Config.ARM_MIN_EXTEND <= r <= Config.ARM_MAX_EXTEND) and (phi <= Config.MAX_SWING_ANGLE)

    def find_optimal_point(self, base, points):
        if len(points) == 0:
            return None
        local = points - base
        r = np.linalg.norm(local, axis=1)
        dxy = np.linalg.norm(local[:, :2], axis=1)
        # 同上：atan2 口径在目标低于基座时才算得对（返回弧度，与下面 radians 比较一致）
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
        alpha = self.find_optimal_point(arm_base, surface_pts)
        if alpha is None:
            # 可达域内确实没有表面点：退回离基座最近的表面点，交给节点B判不可达，
            # 不再硬选一个够不到的点当成功结果。
            alpha = surface_pts[np.argmin(np.linalg.norm(surface_pts - arm_base, axis=1))]
            self.stats["unreachable"] += 1
            rospy.logwarn("⚠️ 基座 %s 的可达域内没有表面点，退回最近点 %s（节点B将判不可达）",
                          np.round(arm_base, 2).tolist(), np.round(alpha, 2).tolist())
        beta = compute_point_normal(alpha, points)
        self.stats["surface"] += 1
        return alpha, beta, self.strategy_used

    def _create_default_result(self, arm_base):
        cx, cy, cz = arm_base
        # 默认托举点取臂端零位，等于「伸出去 0」，不再用独立的 DEFAULT_HEIGHT
        alpha = np.array([cx, cy, cz + Config.ARM_TIP_HEIGHT_AT_ZERO])
        return alpha, np.array([0, 0, -1]), "default"


# =============== ROS 节点A ===============
class PointSelectorNode:
    def __init__(self):
        # 话题名称强制从环境变量读取（无默认值，缺失直接报错）
        topic_module_arm_task = os.environ['ROS_TOPIC_MODULE_ARM_TASK']
        topic_arm_alpha_beta = os.environ['ROS_TOPIC_ARM_ALPHA_BETA']
        topic_arm_fusion_stats = os.environ['ROS_TOPIC_ARM_FUSION_STATS']

        rospy.init_node("arm_point_selector")
        self.selector = FusionPointSelector()
        self.executor = ThreadPoolExecutor(max_workers=Config.MAX_WORKERS)

        rospy.Subscriber(topic_module_arm_task, String, self.task_callback)
        self.pub_alpha_beta = rospy.Publisher(topic_arm_alpha_beta, String, queue_size=10)
        self.stats_pub = rospy.Publisher(topic_arm_fusion_stats, String, queue_size=1)
        rospy.Timer(rospy.Duration(10), self.publish_stats)

        # 数据库连接
        self.conn = sqlite3.connect(Config.DB_PATH, check_same_thread=False)
        self._create_table()
        rospy.loginfo("✅ 节点A 数据库已连接，路径: %s", Config.DB_PATH)

        rospy.loginfo("节点A（最优点选取）启动，话题已从 .env 加载，算法参数可使用默认值")

    def _create_table(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS calculation (
                Createtime DATETIME NOT NULL PRIMARY KEY,
                creater_id INTEGER NOT NULL,
                Work_ID    INTEGER NOT NULL,
                Module_ID  INTEGER NOT NULL,
                Unit_ID    INTEGER NOT NULL,
                device_ID  INTEGER NOT NULL,
                isread     INTEGER NOT NULL,
                coord      TEXT NOT NULL,
                position   TEXT NOT NULL,
                del_flag   BOOL NOT NULL DEFAULT false,
                Notes      TEXT NOT NULL
            )
        """)
        self.conn.commit()

    @staticmethod
    def arm_to_ids(arm_id):
        # V2 是 5 臂系统，单元号即臂号，必须与 kinematics_node.arm_to_unit 保持一致。
        # 旧映射 {1:32, 2:64, 3:96} 是 3 臂时代的编号，5 臂下臂4/臂5 都取到默认值 0，
        # coord_dict 的 key 互相覆盖，落库只剩 3 条。
        return arm_id if 1 <= arm_id <= 5 else 0

    def task_callback(self, msg):
        try:
            start_time = time.time()
            modules = json.loads(msg.data)
            out = []
            futures = [self.executor.submit(self.process_module, mod) for mod in modules]
            for future in futures:
                res = future.result()
                if res:
                    out.append(res)

            if out:
                self.pub_alpha_beta.publish(json.dumps(out, ensure_ascii=False))
                for mod in out:
                    module_id = mod["module_id"]
                    coord_dict = {}
                    position_dict = {}
                    for arm in mod["alpha_beta"]:
                        arm_id = arm["arm_id"]
                        unit = self.arm_to_ids(arm_id)
                        coord_dict[str(unit)] = {
                            "alpha": arm["alpha"],
                            "arm_id": arm_id,
                            "base": arm["base"],
                            "strategy": arm["strategy"]
                        }
                        position_dict[str(unit)] = arm["beta"]
                    self._save_module_record(module_id, coord_dict, position_dict)

            rospy.loginfo(f"节点A 发送 {len(out)} 个模块，写入 {len(out)} 条记录 | 耗时 {round((time.time()-start_time)*1000,2)}ms")
        except Exception as e:
            rospy.logerr(f"节点A处理异常: {str(e)}", exc_info=True)

    def _save_module_record(self, module_id, coord_dict, position_dict):
        createtime = next_createtime()
        try:
            self.conn.execute("""
                INSERT INTO calculation
                (Createtime, creater_id, Work_ID, Module_ID, Unit_ID, device_ID, isread, coord, position, del_flag, Notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                createtime,
                1,
                1,
                module_id,
                0,
                0,
                2,
                json.dumps(coord_dict),
                json.dumps(position_dict),
                False,
                ""
            ))
            self.conn.commit()
        except Exception as e:
            rospy.logerr(f"数据库写入失败: {e}")

    def process_module(self, mod):
        try:
            mid = mod["module_id"]
            pts = np.array(mod["points"])
            arms = np.array(mod["arms"])
            arm_results = []

            # 分带（田）：每个臂只在自己基座两侧各半个臂间距的条带里选点。
            # 不分带时 5 个臂看到的是同一整块点云，会各自独立选出同一个最优点
            # （实测臂1/臂2 目标点完全重合、臂4/臂5 只差 1.68cm），
            # 全靠摆动限位把越界的臂拉回来才没撞，属于侥幸而不是设计保证。
            # 条带以基座为中心、宽度 = 臂间距（模块 Y 尺寸 / 臂数），相邻不重叠。
            spacing = float(arms[1][1] - arms[0][1]) if len(arms) >= 2 else 0.0

            # 刻意用串行循环，不再往 self.executor 里 submit：
            # process_module 本身已经跑在线程池里，内层再 submit 到同一个池，
            # 池满（MAX_WORKERS=4 且模块数 ≥4）时外层任务等内层、内层等空位，永久死锁。
            for i, base in enumerate(arms):
                if spacing > 1e-6:
                    lo = base[1] - spacing / 2.0
                    hi = base[1] + spacing / 2.0
                    # 最后一条带闭右端，避免模块最外侧的点被漏掉
                    if i == len(arms) - 1:
                        seg = pts[(pts[:, 1] >= lo) & (pts[:, 1] <= hi)]
                    else:
                        seg = pts[(pts[:, 1] >= lo) & (pts[:, 1] < hi)]
                else:
                    seg = pts

                if len(seg) == 0:
                    # 本条带内没有工件：本臂不动作，绝不退回别的臂的料
                    alpha, beta, _ = self.selector._create_default_result(base)
                    strategy = "no_material"
                else:
                    alpha, beta, strategy = self.selector.process_arm(base, seg)

                arm_results.append({
                    "arm_id": i + 1,
                    "base": np.round(base, 2).tolist(),
                    "alpha": np.round(alpha, 2).tolist(),
                    "beta": np.round(beta, 4).tolist(),
                    "strategy": strategy
                })
            return {"module_id": mid, "alpha_beta": arm_results}
        except Exception as e:
            rospy.logerr(f"模块处理异常: {str(e)}", exc_info=True)
            return None

    def publish_stats(self, event):
        stats = self.selector.stats
        total = sum(stats.values())
        self.stats_pub.publish(json.dumps({"total": total, **stats}))

    def shutdown_hook(self):
        self.conn.close()
        rospy.loginfo("节点A 数据库连接已关闭")


if __name__ == "__main__":
    load_env_config()
    update_config_from_env()
    node = PointSelectorNode()
    rospy.on_shutdown(node.shutdown_hook)
    rospy.spin()