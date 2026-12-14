#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
点云处理节点 data_process_node ROS2版本
接收前端点云/图纸路径；预处理、PCA摆正、模块切分，发布module_arm_task给calculation_node
原有业务逻辑全部原样保留；并发：MultiThreadedExecutor + ReentrantCallbackGroup；独立计算线程池
"""
import rclpy
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor
from rclpy.callback_groups import ReentrantCallbackGroup
from concurrent.futures import ThreadPoolExecutor
import json
import traceback
import numpy as np
import open3d as o3d
from std_msgs.msg import String
from flask import Flask, send_file
import threading
import os
import sqlite3
from datetime import datetime

app = Flask(__name__)
output_dir = "/tmp/ros_pointcloud_output/"
if not os.path.exists(output_dir):
    os.makedirs(output_dir)

# ===================== 数据库配置 =====================
def resolve_db_path():
    """解析数据库路径（V2 改造新增）。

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

# ===================== 全局参数（将从 .env 强制加载） =====================
MODULE_ORIGIN_X = None
MODULE_ORIGIN_Y = None
MODULE_ORIGIN_Z = None
MODULE_SIZE_X = None
MODULE_SIZE_Y = None
ARM_Y_START = None       # 第一臂基座相对模块 y0 的偏移（cm）
ARM_Y_SPACING = None     # 相邻臂基座间距（cm）
ARM_TIP_HEIGHT_AT_ZERO = None   # 臂端零位高度（替代旧 ARM_MIN_HEIGHT）
WORKPIECE_CLEARANCE = None      # 工件离杆端间隙（替代旧 ARM_SAFE_GAP）
TOPIC_FRONTEND_INPUT = None
TOPIC_MODULE_ARM_TASK = None

# ===================== 数据库初始化 =====================
def init_database():
    """创建 Point_data 表（V2.0：自增主键 + Create_time/Creator_id），并做结构自检"""
    try:
        db_path = resolve_db_path()
        conn = sqlite3.connect(db_path)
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
        # V2 结构自检：库仍是旧结构时直接报错，避免运行期写入静默失败
        cols = {row[1].lower() for row in conn.execute("PRAGMA table_info(Point_data)")}
        missing = {'point_data_id', 'create_time', 'creator_id', 'point', 'arms_address'} - cols
        if missing:
            raise RuntimeError(
                f"数据库表 Point_data 仍是旧结构，缺少列 {sorted(missing)}；请先执行 V2 迁移")
        conn.close()
    except Exception as e:
        raise

# ===================== 数据库存储 =====================
def save_modules_to_database(modules):
    """将切分出的模块点云与机械臂基座数据存入 Point_data 表"""
    if not modules:
        return
    try:
        db_path = resolve_db_path()
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        success_count = 0
        for module in modules:
            point_json = json.dumps(module["points"])
            arms_json = json.dumps(module["arms"])
            cursor.execute('''
            INSERT INTO Point_data (Create_time, Creator_id, Module_id, Point, Arms_address, Del_flag, Notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (current_time, DEFAULT_CREATER_ID, module["module_id"], point_json, arms_json, DEFAULT_DEL_FLAG, DEFAULT_NOTES))
            success_count += 1
        conn.commit()
        conn.close()
    except Exception as e:
        if 'conn' in locals():
            conn.rollback()
            conn.close()
        raise

# ===================== 配置加载 =====================
def load_env_config():
    """从 rob_arm.env 加载所有配置到环境变量，文件必须存在"""
    env_path = os.path.join(os.path.dirname(__file__), '../rob_arm.env')
    if not os.path.exists(env_path):
        raise FileNotFoundError(f"配置文件 {env_path} 未找到")
    with open(env_path, 'r', encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#'):
                key, value = line.split('=', 1)
                os.environ[key] = value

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

# ===================== 点云摆正（原样拷贝ROS1） =====================
def align_max_face_down(pcd):
    """PCA 摆正：最长轴→Y，次长轴→X，最短轴朝下（Z）"""
    pts = np.asarray(pcd.points)
    center = np.mean(pts, axis=0)
    cov = np.cov((pts - center).T)
    _, eigvecs = np.linalg.eigh(cov)
    v_short = eigvecs[:, 0]
    v_mid   = eigvecs[:, 1]
    v_long  = eigvecs[:, 2]
    if np.dot(v_short, np.array([0, 0, -1])) < 0:
        v_short = -v_short
    R = np.array([v_mid, v_long, -v_short])
    if np.linalg.det(R) < 0:
        R[1, :] *= -1
    pcd_rotated = o3d.geometry.PointCloud(pcd)
    pcd_rotated.rotate(R, center=center)
    return pcd_rotated

# ===================== 移动到工作原点（原样拷贝ROS1） =====================
def move_to_origin(points):
    min_x, max_x = np.min(points[:,0]), np.max(points[:,0])
    min_y, max_y = np.min(points[:,1]), np.max(points[:,1])
    min_z = np.min(points[:,2])
    SAFE_LIMIT_X, SAFE_LIMIT_Y = 15.0, 35.0
    obj_w_x = max_x - min_x
    obj_h_y = max_y - min_y
    if obj_w_x <= SAFE_LIMIT_X:
        cx = (min_x + max_x) / 2.0
        target_cx = MODULE_ORIGIN_X + MODULE_SIZE_X / 2.0
        points[:,0] += (target_cx - cx)
    else:
        points[:,0] += (MODULE_ORIGIN_X - min_x)
    if obj_h_y <= SAFE_LIMIT_Y:
        cy = (min_y + max_y) / 2.0
        target_cy = MODULE_ORIGIN_Y + MODULE_SIZE_Y / 2.0
        points[:,1] += (target_cy - cy)
    else:
        points[:,1] += (MODULE_ORIGIN_Y - min_y)
    # 最低点落在「臂端零位 + 抬升量」：WORKPIECE_CLEARANCE=0 时工件直接坐在杆端上
    target_z = MODULE_ORIGIN_Z + ARM_TIP_HEIGHT_AT_ZERO + WORKPIECE_CLEARANCE
    dz = target_z - min_z
    points[:,2] += dz
    return points

# ===================== 切分为模块（原样拷贝ROS1） =====================
def split_into_modules(points):
    min_x, max_x = np.min(points[:,0]), np.max(points[:,0])
    min_y, max_y = np.min(points[:,1]), np.max(points[:,1])
    base_x = np.floor(min_x / MODULE_SIZE_X) * MODULE_SIZE_X
    base_y = np.floor(min_y / MODULE_SIZE_Y) * MODULE_SIZE_Y
    nx = max(1, int(np.ceil((max_x - base_x) / MODULE_SIZE_X)))
    ny = max(1, int(np.ceil((max_y - base_y) / MODULE_SIZE_Y)))
    modules = []
    for i in range(nx):
        for j in range(ny):
            x0 = base_x + i * MODULE_SIZE_X
            y0 = base_y + j * MODULE_SIZE_Y
            mask = (points[:,0] >= x0) & (points[:,0] < x0 + MODULE_SIZE_X) & \
                   (points[:,1] >= y0) & (points[:,1] < y0 + MODULE_SIZE_Y)
            seg = points[mask]
            if len(seg) == 0:
                continue
            arm_x = x0 + MODULE_SIZE_X / 2.0
            module_id = (i + 1) * 16 + (j + 1)
            # 统一 ID：5 臂沿 Y 一条线排开（实测间距 10cm、首臂距模块边 5cm），
            # arm_id 用臂级统一 ID 21~25（臂号 = arm_id - 20），与 V2.0 Unit 表硬件编号一致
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
        load_env_config()
        update_params_from_env()
        init_database()

        # 图片任务要求：ROS消息回调组
        self.callback_group = ReentrantCallbackGroup()
        # 独立计算线程池，点云预处理CPU密集任务，不阻塞ROS消息
        self.compute_pool = ThreadPoolExecutor(max_workers=4)

        # 订阅前端输入
        self.sub_frontend = self.create_subscription(
            String,
            TOPIC_FRONTEND_INPUT,
            self.json_callback,
            10,
            callback_group=self.callback_group
        )
        # 发布模块任务给calculation_node
        self.pub_module_task = self.create_publisher(String, TOPIC_MODULE_ARM_TASK, 10)

        # 启动flask守护线程
        self.flask_thread = threading.Thread(target=run_flask, daemon=True)
        self.flask_thread.start()

        self.get_logger().info("✅ data_process_node ROS2启动")
        self.get_logger().info(f"🗄️ 共享数据库: {resolve_db_path()}")
        self.get_logger().info("🌐 Flask图片服务 5000端口已启动")

    def json_callback(self, msg: String):
        """订阅回调：只提交任务到计算线程池，立刻返回，不阻塞ROS线程（图片任务强制要求）"""
        try:
            payload = msg.data
            fut = self.compute_pool.submit(self._pointcloud_work, payload)
            fut.add_done_callback(self._on_work_done)
        except Exception as e:
            self.get_logger().error(f"订阅回调异常 {e}\n{traceback.format_exc()}")

    def _pointcloud_work(self, json_str):
        """【完整复用ROS1业务流水线，一行业务逻辑不改】"""
        json_data = json.loads(json_str)
        file_path = json_data.get("file_path")
        pcd = None
        if file_path:
            # 从图纸文件读取点云；后端下发的是相对 scripts 目录的路径，
            # 节点 cwd 不一定是 scripts 目录（ros2 launch 会切到 ~），这里显式按 scripts 目录解析
            if not os.path.isabs(file_path):
                file_path = os.path.abspath(
                    os.path.join(os.path.dirname(__file__), file_path))
            self.get_logger().info(f"📂 收到图纸路径: {file_path}")
            if not os.path.exists(file_path):
                self.get_logger().error(f"❌ 图纸文件不存在: {file_path}")
                return None
            with open(file_path, 'r', encoding='utf-8') as f:
                drawing_json = json.load(f)
            parts = drawing_json.get("虚拟部件列表", [])
            points_list = []
            for part in parts:
                for coord in part.get("坐标列表", []):
                    x = coord.get("全局X(mm)", 0)
                    y = coord.get("全局Y(mm)", 0)
                    z = coord.get("全局Z(mm)", 0)
                    points_list.append([x, y, z])
            if not points_list:
                self.get_logger().error("❌ JSON文件中没有找到坐标数据")
                return None
            point_cloud = np.array(points_list, dtype=np.float64) / 10.0
            pcd = o3d.geometry.PointCloud()
            pcd.points = o3d.utility.Vector3dVector(point_cloud)
        elif "points" in json_data:
            point_cloud = np.array(json_data["points"], dtype=np.float64) / 10.0
            pcd = o3d.geometry.PointCloud()
            pcd.points = o3d.utility.Vector3dVector(point_cloud)
        else:
            self.get_logger().error("❌ 缺少 points 或 file_path 字段")
            return None

        if len(pcd.points) == 0:
            self.get_logger().error("❌ 点云为空")
            return None

        # 统计滤波去噪
        cl, ind = pcd.remove_statistical_outlier(nb_neighbors=50, std_ratio=2.0)
        pcd = pcd.select_by_index(ind)

        # PCA摆正
        pcd = align_max_face_down(pcd)

        # 移动至工作原点
        points = np.asarray(pcd.points)
        points = move_to_origin(points)
        pcd.points = o3d.utility.Vector3dVector(points)

        # 切分模块
        modules = split_into_modules(points)

        # 存入数据库
        save_modules_to_database(modules)

        # 保存pcd文件
        o3d.io.write_point_cloud(os.path.join(output_dir, "pointcloud.pcd"), pcd)

        # 生成三视图（无窗口后台渲染）
        vis = o3d.visualization.Visualizer()
        vis.create_window(visible=False, width=1600, height=1000)
        vis.add_geometry(pcd)
        ctr = vis.get_view_control()
        center = np.mean(points, axis=0)
        zoom = 0.4
        ctr.set_lookat(center); ctr.set_front([0,0,-1]); ctr.set_up([0,1,0])
        ctr.set_zoom(zoom); vis.poll_events(); vis.update_renderer()
        vis.capture_screen_image(os.path.join(output_dir, "top.png"))

        ctr.set_lookat(center); ctr.set_front([0,-1,0]); ctr.set_up([0,0,1])
        vis.poll_events(); vis.update_renderer()
        vis.capture_screen_image(os.path.join(output_dir, "front.png"))

        ctr.set_lookat(center); ctr.set_front([-1,0,0]); ctr.set_up([0,1,0])
        vis.poll_events(); vis.update_renderer()
        vis.capture_screen_image(os.path.join(output_dir, "side.png"))
        vis.destroy_window()

        return modules

    def _on_work_done(self, future):
        try:
            modules = future.result()
            # 图纸不存在 / 无坐标等输入问题已在 _pointcloud_work 里记日志并返回 None
            if modules is None:
                return
            # 发布模块任务
            msg_out = String()
            msg_out.data = json.dumps(modules)
            self.pub_module_task.publish(msg_out)
            self.get_logger().info(f"📤 已发送 {len(modules)} 个模块任务到calculation_node")
        except Exception as e:
            self.get_logger().error(f"点云处理任务失败: {e}\n{traceback.format_exc()}")

    def shutdown_hook(self):
        """优雅关闭计算线程池"""
        self.compute_pool.shutdown(wait=True)
        self.get_logger().info("✅ data_process_node：计算线程池已关闭")


def main(args=None):
    rclpy.init(args=args)
    node = DataProcessNode()
    executor = MultiThreadedExecutor(num_threads=2)
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.shutdown_hook()
        node.destroy_node()
        rclpy.shutdown()

if __name__ == '__main__':
    main()
