#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
点云处理节点 data_process_node（融合版）

职责
----
接收前端下发的图纸路径/点云 → 统计滤波 → PCA 摆正 → 移到工作原点 → 切分模块 → 存库 → 发布 /module_arm_task

融合来源
--------
以「三节点代码_20261207.zip」版为骨（V2 数据库、参数化臂基座、线程池 + ReentrantCallbackGroup），
吸收另一版的健壮性细节：rob_arm.env 多路径搜索、全链路中文日志、显式 QoS、三视图取景修正。
详见同目录 融合说明.md 第 1 节。
"""

import rclpy
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
from concurrent.futures import ThreadPoolExecutor
from std_msgs.msg import String
from flask import Flask, send_file

import json
import traceback
import threading
import numpy as np
import open3d as o3d
import os
import sqlite3
from datetime import datetime

app = Flask(__name__)
output_dir = "/tmp/ros_pointcloud_output/"
if not os.path.exists(output_dir):
    os.makedirs(output_dir)

# sqlite 连接跨线程共用，写入必须串行化（compute_pool 是多线程的）
_DB_LOCK = threading.Lock()

# ===================== 数据库配置 =====================
def resolve_db_path():
    """解析数据库路径。

    rob_arm.env 里的 DB_PATH 可以写绝对路径，也可以写相对仓库根目录的路径；
    绝对路径的上级目录不存在时（换了电脑），回退到仓库根目录的 ros_database.db。
    这样三个节点（data_process / calculation / kinematics）连的是同一个库。
    """
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
    db_path = os.environ.get('DB_PATH', 'ros_database.db')
    if os.path.isabs(db_path):
        if os.path.isdir(os.path.dirname(db_path)):
            return db_path
        return os.path.join(repo_root, 'ros_database.db')
    return os.path.join(repo_root, db_path)


DEFAULT_CREATER_ID = 1
DEFAULT_DEL_FLAG = 0
DEFAULT_NOTES = None

# ===================== 全局参数（将从 rob_arm.env 强制加载） =====================
MODULE_ORIGIN_X = None
MODULE_ORIGIN_Y = None
MODULE_ORIGIN_Z = None
MODULE_SIZE_X = None
MODULE_SIZE_Y = None
ARM_Y_START = None               # 第一臂基座相对模块 y0 的偏移（cm）
ARM_Y_SPACING = None             # 相邻臂基座间距（cm）
ARM_TIP_HEIGHT_AT_ZERO = None    # 臂端零位高度（替代旧 ARM_MIN_HEIGHT）
WORKPIECE_CLEARANCE = None       # 工件离杆端间隙（替代旧 ARM_SAFE_GAP）
TOPIC_FRONTEND_INPUT = None
TOPIC_MODULE_ARM_TASK = None


# ===================== 数据库初始化 =====================
def init_database():
    """创建 Point_data 表（V2.0：自增主键 + Create_time/Creator_id），并做一次结构自检"""
    db_path = resolve_db_path()
    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS Point_data (
            Point_data_id INTEGER PRIMARY KEY AUTOINCREMENT,
            Create_time   DATETIME NOT NULL,
            Creator_id    INT NOT NULL,
            Module_id     INT,
            Point         TEXT NOT NULL,
            Arms_address  TEXT NOT NULL,
            Del_flag      BOOL DEFAULT false,
            Notes         TEXT
        )
        ''')
        # V2 结构自检：库仍是旧结构时直接报错，避免运行期写入静默失败
        cols = {row[1].lower() for row in cursor.execute("PRAGMA table_info(Point_data)")}
        missing = {'point_data_id', 'create_time', 'creator_id', 'point', 'arms_address'} - cols
        if missing:
            raise RuntimeError(
                f"数据库表 Point_data 仍是旧结构，缺少列 {sorted(missing)}；请先执行 V2 迁移")
        conn.commit()
    finally:
        conn.close()


# ===================== 数据库存储 =====================
def save_modules_to_database(modules, logger=None):
    """将切分出的模块点云与机械臂基座数据存入 Point_data 表，返回写入条数"""
    if not modules:
        return 0
    current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _DB_LOCK:
        conn = sqlite3.connect(resolve_db_path())
        try:
            cursor = conn.cursor()
            for module in modules:
                cursor.execute('''
                INSERT INTO Point_data
                    (Create_time, Creator_id, Module_id, Point, Arms_address, Del_flag, Notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ''', (current_time, DEFAULT_CREATER_ID, module["module_id"],
                      json.dumps(module["points"]), json.dumps(module["arms"]),
                      DEFAULT_DEL_FLAG, DEFAULT_NOTES))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    if logger is not None:
        logger.info(f"✅ 数据库存储完成: {len(modules)} 条记录")
    return len(modules)


# ===================== 配置加载 =====================
def load_env_config(logger=None):
    """从 rob_arm.env 加载配置到环境变量。

    搜索顺序：ROB_ARM_ENV_PATH（显式指定）→ 当前工作目录 → 脚本所在目录逐级向上。
    用 ros2 launch 启动时 cwd 是 ~，只按脚本相对路径找会漏，所以两边都要试。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.environ.get('ROB_ARM_ENV_PATH', ''),
        os.path.join(os.getcwd(), 'rob_arm.env'),
        os.path.join(here, 'rob_arm.env'),
        os.path.join(here, '../rob_arm.env'),
        os.path.join(here, '../../rob_arm.env'),
        os.path.join(here, '../../../rob_arm.env'),
        os.path.join(here, '../../../../rob_arm.env'),
        os.path.join(here, '../../../../../rob_arm.env'),
    ]
    env_path = next((c for c in candidates if c and os.path.exists(c)), None)
    if env_path is None:
        raise FileNotFoundError(f"配置文件 rob_arm.env 未找到，已尝试: {candidates}")

    skipped = []
    with open(env_path, 'r', encoding='utf-8') as f:
        for lineno, line in enumerate(f, 1):
            s = line.strip()
            if not s or s.startswith('#'):
                continue
            # 没有 '=' 的行直接跳过并告警：旧版用 line.split('=', 1) 硬解，遇到这种行整个节点起不来
            if '=' not in s:
                skipped.append(lineno)
                continue
            key, value = s.split('=', 1)
            os.environ[key.strip()] = value.strip()

    if logger is not None:
        logger.info(f"✅ 已从 {env_path} 加载配置")
        if skipped:
            logger.warn(f"⚠️ rob_arm.env 第 {skipped} 行没有 '='，已跳过")
    return env_path


def update_params_from_env():
    """强制从环境变量读取参数，缺失将抛出 KeyError"""
    global MODULE_ORIGIN_X, MODULE_ORIGIN_Y, MODULE_ORIGIN_Z
    global MODULE_SIZE_X, MODULE_SIZE_Y
    global ARM_Y_START, ARM_Y_SPACING
    global ARM_TIP_HEIGHT_AT_ZERO, WORKPIECE_CLEARANCE
    global TOPIC_FRONTEND_INPUT, TOPIC_MODULE_ARM_TASK
    MODULE_ORIGIN_X = float(os.environ['MODULE_ORIGIN_X'])
    MODULE_ORIGIN_Y = float(os.environ['MODULE_ORIGIN_Y'])
    MODULE_ORIGIN_Z = float(os.environ['MODULE_ORIGIN_Z'])
    MODULE_SIZE_X = int(os.environ['MODULE_SIZE_X'])
    MODULE_SIZE_Y = int(os.environ['MODULE_SIZE_Y'])
    ARM_Y_START = float(os.environ.get('ARM_Y_START', '5.0'))
    ARM_Y_SPACING = float(os.environ.get('ARM_Y_SPACING', '10.0'))
    ARM_TIP_HEIGHT_AT_ZERO = float(os.environ['ARM_TIP_HEIGHT_AT_ZERO'])
    WORKPIECE_CLEARANCE = float(os.environ['WORKPIECE_CLEARANCE'])
    TOPIC_FRONTEND_INPUT = os.environ['ROS_TOPIC_FRONTEND_POINTCLOUD']
    TOPIC_MODULE_ARM_TASK = os.environ['ROS_TOPIC_MODULE_ARM_TASK']


# ===================== 点云摆正 =====================
def align_max_face_down(pcd):
    """PCA 摆正：最长轴→Y，次长轴→X，最短轴朝下（Z）"""
    pts = np.asarray(pcd.points)
    center = np.mean(pts, axis=0)
    cov = np.cov((pts - center).T)
    _, eigvecs = np.linalg.eigh(cov)
    v_short = eigvecs[:, 0]
    v_mid = eigvecs[:, 1]
    v_long = eigvecs[:, 2]
    if np.dot(v_short, np.array([0, 0, -1])) < 0:
        v_short = -v_short
    R = np.array([v_mid, v_long, -v_short])
    if np.linalg.det(R) < 0:
        R[1, :] *= -1
    pcd_rotated = o3d.geometry.PointCloud(pcd)
    pcd_rotated.rotate(R, center=center)
    return pcd_rotated


# ===================== 移动到工作原点 =====================
def move_to_origin(points, logger=None):
    min_x, max_x = np.min(points[:, 0]), np.max(points[:, 0])
    min_y, max_y = np.min(points[:, 1]), np.max(points[:, 1])
    min_z = np.min(points[:, 2])
    SAFE_LIMIT_X, SAFE_LIMIT_Y = 15.0, 35.0
    obj_w_x = max_x - min_x
    obj_h_y = max_y - min_y
    if obj_w_x <= SAFE_LIMIT_X:
        cx = (min_x + max_x) / 2.0
        target_cx = MODULE_ORIGIN_X + MODULE_SIZE_X / 2.0
        points[:, 0] += (target_cx - cx)
    else:
        points[:, 0] += (MODULE_ORIGIN_X - min_x)
    if obj_h_y <= SAFE_LIMIT_Y:
        cy = (min_y + max_y) / 2.0
        target_cy = MODULE_ORIGIN_Y + MODULE_SIZE_Y / 2.0
        points[:, 1] += (target_cy - cy)
    else:
        points[:, 1] += (MODULE_ORIGIN_Y - min_y)
    # 最低点落在「臂端零位 + 抬升量」：WORKPIECE_CLEARANCE=0 时工件直接坐在杆端上
    target_z = MODULE_ORIGIN_Z + ARM_TIP_HEIGHT_AT_ZERO + WORKPIECE_CLEARANCE
    points[:, 2] += (target_z - min_z)
    if logger is not None:
        logger.info(f"📍 点云已移动：最低 Z {min_z:.2f} → {target_z:.2f} cm"
                    f"（臂端零位 {ARM_TIP_HEIGHT_AT_ZERO:.2f} + 抬升 {WORKPIECE_CLEARANCE:.2f}）")
    return points


# ===================== 切分为模块 =====================
def split_into_modules(points):
    min_x, max_x = np.min(points[:, 0]), np.max(points[:, 0])
    min_y, max_y = np.min(points[:, 1]), np.max(points[:, 1])
    base_x = np.floor(min_x / MODULE_SIZE_X) * MODULE_SIZE_X
    base_y = np.floor(min_y / MODULE_SIZE_Y) * MODULE_SIZE_Y
    # ceil 在浮点边界上会多切一行（Y 跨度正好 1500mm 时算出 4 行），这里留 1e-6 容差
    nx = max(1, int(np.ceil((max_x - base_x) / MODULE_SIZE_X - 1e-6)))
    ny = max(1, int(np.ceil((max_y - base_y) / MODULE_SIZE_Y - 1e-6)))
    modules = []
    for i in range(nx):
        for j in range(ny):
            x0 = base_x + i * MODULE_SIZE_X
            y0 = base_y + j * MODULE_SIZE_Y
            mask = (points[:, 0] >= x0) & (points[:, 0] < x0 + MODULE_SIZE_X) & \
                   (points[:, 1] >= y0) & (points[:, 1] < y0 + MODULE_SIZE_Y)
            seg = points[mask]
            if len(seg) == 0:
                continue
            arm_x = x0 + MODULE_SIZE_X / 2.0
            module_id = (i + 1) * 16 + (j + 1)
            # 统一 ID：5 臂沿 Y 一条线排开，arm_id 用臂级统一 ID 21~25（臂号 = arm_id - 20），
            # 与 V2.0 Unit 表硬件编号一致；基座间距由 rob_arm.env 的 ARM_Y_START/SPACING 控制
            arms = [{"arm_id": 21 + k,
                     "base": [arm_x, y0 + ARM_Y_START + ARM_Y_SPACING * k, 0]}
                    for k in range(5)]
            modules.append({
                "module_id": module_id,
                "points": seg.tolist(),
                "arms": arms
            })
    return modules


# ===================== Flask 服务 =====================
@app.route('/get_view/<view_name>')
def get_view(view_name):
    img_path = os.path.join(output_dir, f"{view_name}.png")
    if os.path.exists(img_path):
        return send_file(img_path, mimetype='image/png')
    return "图片不存在", 404


def run_flask():
    app.run(host='0.0.0.0', port=5000, debug=False)


# ===================== ROS2 Node =====================
class DataProcessNode(Node):
    def __init__(self):
        super().__init__("pointcloud_processor_node")
        load_env_config(self.get_logger())
        update_params_from_env()
        init_database()

        # 点云预处理是 CPU 密集任务，放进独立线程池，避免阻塞 ROS 消息线程
        self.callback_group = ReentrantCallbackGroup()
        self.compute_pool = ThreadPoolExecutor(max_workers=4)

        qos = QoSProfile(reliability=ReliabilityPolicy.RELIABLE,
                         history=HistoryPolicy.KEEP_LAST, depth=10)

        self.sub_frontend = self.create_subscription(
            String, TOPIC_FRONTEND_INPUT, self.json_callback, qos,
            callback_group=self.callback_group)
        self.pub_module_task = self.create_publisher(String, TOPIC_MODULE_ARM_TASK, qos)

        self.flask_thread = threading.Thread(target=run_flask, daemon=True)
        self.flask_thread.start()

        self.get_logger().info("✅ data_process_node 已启动")
        self.get_logger().info(f"🗄️ 共享数据库: {resolve_db_path()}")
        self.get_logger().info(f"📐 模块 {MODULE_SIZE_X}×{MODULE_SIZE_Y} cm | "
                               f"臂基座 y0+{ARM_Y_START:.1f} 起，间距 {ARM_Y_SPACING:.1f} cm")
        self.get_logger().info("🌐 Flask 图片服务 5000 端口已启动")

    def json_callback(self, msg: String):
        """订阅回调：只提交任务到计算线程池，立刻返回，不阻塞 ROS 线程"""
        try:
            fut = self.compute_pool.submit(self._pointcloud_work, msg.data)
            fut.add_done_callback(self._on_work_done)
        except Exception as e:
            self.get_logger().error(f"订阅回调异常 {e}\n{traceback.format_exc()}")

    def _pointcloud_work(self, json_str):
        """完整业务流水线：读图纸 → 滤波 → 摆正 → 移原点 → 切分 → 出图"""
        log = self.get_logger()
        json_data = json.loads(json_str)
        file_path = json_data.get("file_path")
        pcd = None

        if file_path:
            # 后端下发的是相对 scripts 目录的路径；节点 cwd 不一定是 scripts 目录
            # （ros2 launch 会切到 ~），这里显式按脚本目录解析
            if not os.path.isabs(file_path):
                file_path = os.path.abspath(
                    os.path.join(os.path.dirname(__file__), file_path))
            log.info(f"📂 收到图纸路径: {file_path}")
            if not os.path.exists(file_path):
                log.error(f"❌ 图纸文件不存在: {file_path}")
                return None
            with open(file_path, 'r', encoding='utf-8') as f:
                drawing_json = json.load(f)
            points_list = []
            for part in drawing_json.get("虚拟部件列表", []):
                for coord in part.get("坐标列表", []):
                    points_list.append([coord.get("全局X(mm)", 0),
                                        coord.get("全局Y(mm)", 0),
                                        coord.get("全局Z(mm)", 0)])
            if not points_list:
                log.error("❌ JSON 文件中没有找到坐标数据")
                return None
            # 图纸单位是 mm，本节点全流程用 cm
            point_cloud = np.array(points_list, dtype=np.float64) / 10.0
            pcd = o3d.geometry.PointCloud()
            pcd.points = o3d.utility.Vector3dVector(point_cloud)
        elif "points" in json_data:
            point_cloud = np.array(json_data["points"], dtype=np.float64) / 10.0
            pcd = o3d.geometry.PointCloud()
            pcd.points = o3d.utility.Vector3dVector(point_cloud)
            log.info(f"📂 收到内嵌点云: {len(point_cloud)} 点")
        else:
            log.error("❌ 缺少 points 或 file_path 字段")
            return None

        if len(pcd.points) == 0:
            log.error("❌ 点云为空")
            return None

        # 统计滤波去噪
        n_before = len(pcd.points)
        _, ind = pcd.remove_statistical_outlier(nb_neighbors=50, std_ratio=2.0)
        pcd = pcd.select_by_index(ind)
        log.info(f"🧹 统计滤波后保留 {len(pcd.points)} 个点（原 {n_before}，"
                 f"剔除 {n_before - len(pcd.points)}）")

        # PCA 摆正
        pcd = align_max_face_down(pcd)
        log.info("🔽 最大面已朝下，长轴→Y，次长→X")

        # 移动至工作原点
        points = np.asarray(pcd.points)
        points = move_to_origin(points, log)
        pcd.points = o3d.utility.Vector3dVector(points)

        # 切分模块
        modules = split_into_modules(points)
        log.info(f"📦 已切割出 {len(modules)} 个模块"
                 f"（模块号 {', '.join(str(m['module_id']) for m in modules)}）")

        # 存库（失败不阻断发布：图纸能算，先让臂动起来，库的问题随后查）
        try:
            save_modules_to_database(modules, log)
        except Exception as e:
            log.error(f"❌ 数据库存储失败（继续发布任务）: {e}\n{traceback.format_exc()}")

        # 保存 pcd 文件
        pcd_path = os.path.join(output_dir, "pointcloud.pcd")
        o3d.io.write_point_cloud(pcd_path, pcd)
        log.info(f"💾 已保存处理后的点云: {pcd_path}")

        # 生成三视图（无窗口后台渲染）
        self._render_three_views(pcd, points, log)
        return modules

    @staticmethod
    def _render_three_views(pcd, points, log):
        """三视图取景。

        注意 side 视图的 up 必须是 [0,0,1]：用 [0,1,0] 等于把 Z 轴放平，
        出来的"侧视图"是绕光轴歪的，不是正投影三视图。
        """
        vis = o3d.visualization.Visualizer()
        vis.create_window(visible=False, width=1600, height=1000)
        try:
            vis.add_geometry(pcd)
            ctr = vis.get_view_control()
            center = np.mean(points, axis=0)
            views = [
                ("top",   [0, 0, -1], [0, 1, 0]),   # 俯视：从 +Z 往下看
                ("front", [0, -1, 0], [0, 0, 1]),   # 正视：从 +Y 往 -Y 看
                ("side",  [-1, 0, 0], [0, 0, 1]),   # 侧视：从 +X 往 -X 看
            ]
            for name, front, up in views:
                ctr.set_lookat(center)
                ctr.set_front(front)
                ctr.set_up(up)
                ctr.set_zoom(0.4)
                vis.poll_events()
                vis.update_renderer()
                vis.capture_screen_image(os.path.join(output_dir, f"{name}.png"))
        finally:
            vis.destroy_window()
        log.info("🖼️ 已生成三视图 top/front/side")

    def _on_work_done(self, future):
        try:
            modules = future.result()
            if modules is None:
                return          # 输入问题已在 _pointcloud_work 里记过日志
            msg_out = String()
            msg_out.data = json.dumps(modules)
            self.pub_module_task.publish(msg_out)
            self.get_logger().info(f"📤 已发送 {len(modules)} 个模块任务到 calculation_node")
        except Exception as e:
            self.get_logger().error(f"点云处理任务失败: {e}\n{traceback.format_exc()}")

    def shutdown_hook(self):
        self.compute_pool.shutdown(wait=True)
        self.get_logger().info("✅ data_process_node：计算线程池已关闭")


def main(args=None):
    rclpy.init(args=args)
    node = None
    try:
        node = DataProcessNode()
        executor = MultiThreadedExecutor(num_threads=2)
        executor.add_node(node)
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        if node is not None:
            node.shutdown_hook()
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
