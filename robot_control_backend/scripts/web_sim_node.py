#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
网页仿真渲染节点（标准 ROS 节点，方案 B：订阅话题 + 补逆解）。

这是一个标准 ROS1 节点（与 data_process_node / calculation_node / kinematics_node 同形态），
用 rosrun / roslaunch 启动，生命周期由 rospy 管理（rospy.init_node + rospy.spin）。

职责：订阅三个计算节点「下发」到 ROS 话题的数据，拼成场景 JSON，供前端网页渲染。

订阅话题（从 rob_arm.env 读取，与三节点一致）：
    /module_arm_task   数据节点下发：模块切分结果
                       [{module_id, points, arms}]  arms 为 5 个基座坐标 [x,y,z]
    /arm_alpha_beta    计算节点下发：每臂最优托举点
                       [{module_id, alpha_beta:[{arm_id, base, alpha, beta, strategy}]}]

发布话题：
    /web_sim_scene     渲染节点拼好的场景 JSON（String），供前端网页或其他消费方订阅

关键设计（方案 B）：
    运动学节点把逆解结果转成「增量」发给电机，绝对角度(j1/j2/j3)没有下发到任何话题。
    因此渲染节点订阅到模块/基座/目标点后，自己 import kinematics_node.solve_3dof()
    （纯数学函数，不算重跑三节点）把目标点补算成摆臂角度，用于网页按角度仿真。

产物：
    1. 发布到 /web_sim_scene 话题（String，JSON）
    2. 同时把场景 JSON 写到本地文件 scene.json（默认同目录），前端网页可直接 fetch

启动：
    source devel/setup.bash
    rosrun robot_control_backend web_sim_node.py
"""
import os
import json
import re
import threading
import urllib.parse
import numpy as np
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import rospy
from std_msgs.msg import String
import kinematics_node as kn

# ---------------- 可配置 ----------------
SNAKE_MODE = 'diagonal'   # 'diagonal' 斜蛇形（默认，11→21→12→13）/ 'column' / 'row'
MODULE_SIZE_X = 10
MODULE_SIZE_Y = 50
SCENE_OUTPUT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scene.json')

# 网页服务配置
WEB_PORT = int(os.environ.get('WEB_SIM_PORT', '5001'))
WEBROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'web')   # 前端 index.html + three/
# 机械臂模型 + 演示点云来源（arm3d_ui_fig.html），可选
SCENE_HTML = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'arm3d_ui_fig.html')


def snake_order(nx, ny, mode='diagonal'):
    """蛇形遍历顺序，返回 list of (i, j)。i=列(X), j=行(Y)。
    diagonal 斜蛇形（反对角线，奇数对角线反向）：3x3 → 11,21,12,13,22,31,32,23,33
    """
    order = []
    if mode == 'diagonal':
        for s in range(nx + ny - 1):
            cells = []
            i0 = max(0, s - (ny - 1))
            i1 = min(nx - 1, s)
            for i in range(i0, i1 + 1):
                cells.append((i, s - i))
            if s % 2 == 1:
                cells.reverse()
            order.extend(cells)
    elif mode == 'column':
        for i in range(nx):
            js = range(ny) if i % 2 == 0 else range(ny - 1, -1, -1)
            for j in js:
                order.append((i, j))
    else:  # row
        for j in range(ny):
            ii = range(nx) if j % 2 == 0 else range(nx - 1, -1, -1)
            for i in ii:
                order.append((i, j))
    return order


def module_id_of(i, j):
    """模块编号：十位=列(i+1)，个位=行(j+1) → 11/21/12/13..."""
    return (i + 1) * 10 + (j + 1)


class WebSimRenderNode:
    def __init__(self):
        rospy.init_node('web_sim_render', anonymous=True)

        # 初始化 kinematics_node 的 Config（solve_3dof 依赖 Config 里的限位/臂长零点参数）
        # 与 kinematics_node 主程序入口一致：先 load_env_config 再 update_config_from_env。
        kn.load_env_config()
        kn.update_config_from_env()

        # 话题名从环境变量读取（与三节点一致，rob_arm.env 已加载）
        topic_task = os.environ['ROS_TOPIC_MODULE_ARM_TASK']
        topic_sel = os.environ['ROS_TOPIC_ARM_ALPHA_BETA']
        topic_out = os.environ.get('ROS_TOPIC_WEB_SIM_SCENE', '/web_sim_scene')

        self._lock = threading.Lock()
        self._task_mods = []   # 数据节点下发：{module_id, points, arms}
        self._sel_mods = []    # 计算节点下发：{module_id, alpha_beta}
        self._latest_scene = None   # 最新拼好的场景（含 meshes），供 HTTP /api/scene 返回

        rospy.Subscriber(topic_task, String, self._task_callback)
        rospy.Subscriber(topic_sel, String, self._sel_callback)
        self._pub_scene = rospy.Publisher(topic_out, String, queue_size=10)

        # 预加载机械臂模型 meshes + 零位模板 arm0（前端渲染需要）
        self._asset = self._load_asset()

        rospy.loginfo('网页仿真渲染节点启动，订阅 %s / %s，发布 %s',
                      topic_task, topic_sel, topic_out)

    def _load_asset(self):
        """从 arm3d_ui_fig.html 提取 meshes（机械臂 STL）+ arm0（零位模板）。

        前端 index.html 的 main() 用 D.arm0 作为零位参考（refA.base / refA.mats / refA.alpha），
        缺了 arm0 前端会崩溃（"undefined"）导致 3D 全空白。arm3d_ui_fig.html 里没有独立 arm0，
        但 arms[0] 带有 base/mats/alpha，正好可当零位模板。
        返回 {'meshes': ..., 'arm0': {...}}，任一缺失返回 None。
        """
        if not os.path.isfile(SCENE_HTML):
            rospy.logwarn('未找到机械臂模型 %s，前端将无法渲染机械臂', SCENE_HTML)
            return None
        try:
            s = open(SCENE_HTML, encoding='utf-8').read()
            m = re.search(r'<script id="scenedata" type="application/json">(.*?)</script>', s, re.S)
            d = json.loads(m.group(1))
            meshes = d.get('meshes')
            arm0 = None
            arms = d.get('arms') or []
            if arms:
                a = arms[0]
                arm0 = {
                    'base': a.get('base'),
                    'alpha': a.get('alpha'),
                    'mats': a.get('mats'),
                }
            if not meshes or not arm0 or not arm0.get('mats'):
                rospy.logwarn('机械臂模型缺少 meshes 或 arm0/mats，前端可能无法渲染')
                return None
            return {'meshes': meshes, 'arm0': arm0}
        except Exception as e:
            rospy.logwarn('解析机械臂模型失败: %s', e)
            return None

    # ---------------- 回调 ----------------
    def _task_callback(self, msg):
        try:
            with self._lock:
                self._task_mods = json.loads(msg.data)
            rospy.loginfo('收到模块任务 %d 个', len(self._task_mods))
            self._try_build()
        except Exception as e:
            rospy.logerr('解析模块任务失败: %s', e)

    def _sel_callback(self, msg):
        try:
            with self._lock:
                self._sel_mods = json.loads(msg.data)
            rospy.loginfo('收到选点结果 %d 个模块', len(self._sel_mods))
            self._try_build()
        except Exception as e:
            rospy.logerr('解析选点结果失败: %s', e)

    def _try_build(self):
        """收齐两类数据后拼场景；缺一类就等下一次回调。"""
        with self._lock:
            task = list(self._task_mods)
            sel = list(self._sel_mods)
        if not task or not sel:
            return
        try:
            scene = self._build_scene(task, sel)
            if self._asset:
                scene['meshes'] = self._asset.get('meshes')
                scene['arm0'] = self._asset.get('arm0')
            payload = json.dumps(scene, ensure_ascii=False)
            self._pub_scene.publish(payload)
            with open(SCENE_OUTPUT_FILE, 'w', encoding='utf-8') as f:
                f.write(payload)
            with self._lock:
                self._latest_scene = scene
            rospy.loginfo('场景已发布并写入 %s（模块 %d，臂 %d）',
                          SCENE_OUTPUT_FILE, len(scene['modules']), len(scene['arms']))
        except Exception as e:
            rospy.logerr('拼场景失败: %s', e)

    # ---------------- 拼场景 ----------------
    def _solve_angles(self, base, alpha):
        j1, j2, j3_ext_cm, ok, reason = kn.solve_3dof(np.array(base, float),
                                                      np.array(alpha, float))
        return {'j1': j1, 'j2': j2, 'j3_ext_cm': j3_ext_cm, 'reachable': bool(ok)}

    def _build_scene(self, task_mods, sel_mods):
        sel_by_id = {}
        for m in sel_mods:
            mid = m.get('module_id')
            amap = {}
            for a in m.get('alpha_beta', []):
                amap[a.get('arm_id')] = a
            sel_by_id[mid] = amap

        modules = []
        all_pts = []
        for t in task_mods:
            mid = t.get('module_id')
            pts = np.array(t.get('points', []), float)
            arms_raw = t.get('arms', [])
            if pts.size:
                all_pts.append(pts)
            arm_out = []
            amap = sel_by_id.get(mid, {})
            for k, base in enumerate(arms_raw):
                arm_id = k + 1
                sel = amap.get(arm_id)
                if sel is None:
                    alpha = base
                    strategy = 'no_material'
                else:
                    alpha = sel.get('alpha', base)
                    strategy = sel.get('strategy', 'unknown')
                ang = self._solve_angles(base, alpha)
                arm_out.append({
                    'id': len(arm_out) + 1,
                    'arm_id': arm_id,
                    'base': [round(float(b), 2) for b in base],
                    'alpha': [round(float(v), 2) for v in alpha],
                    'strategy': strategy,
                    'reachable': ang['reachable'] and strategy != 'no_material',
                    'j1': ang['j1'], 'j2': ang['j2'], 'j3_ext_cm': ang['j3_ext_cm'],
                })
            modules.append({'module_id': mid, 'arms': arm_out, 'points': int(len(pts))})

        # 蛇形编号：按模块原点排序
        grid = {}
        for m in modules:
            if m['arms']:
                bx, by = m['arms'][0]['base'][0], m['arms'][0]['base'][1]
                i = int(round((bx - 5.0) / MODULE_SIZE_X))
                j = int(round((by - 5.0) / MODULE_SIZE_Y))
                grid[(i, j)] = m

        pts_all = np.vstack(all_pts) if all_pts else np.zeros((0, 3))
        bbox = {'min': [0, 0, 0], 'max': [0, 0, 0]}
        if pts_all.size:
            bbox = {'min': pts_all.min(0).round(3).tolist(),
                    'max': pts_all.max(0).round(3).tolist()}

        if not grid:
            return {'points': [], 'bbox': bbox,
                    'module': {'size_x': MODULE_SIZE_X, 'size_y': MODULE_SIZE_Y,
                               'arm_tip': 12.5, 'swing_max': 20.0},
                    'modules': [], 'bands': [0, 10, 20, 30, 40, 50], 'arms': [],
                    'view': {'max_x': 50, 'max_y': 50}}

        all_i = [k[0] for k in grid]
        all_j = [k[1] for k in grid]
        imin, imax = min(all_i), max(all_i)
        jmin, jmax = min(all_j), max(all_j)
        nx, ny = imax - imin + 1, jmax - jmin + 1

        ordered = []
        arms_out = []
        for (i, j) in snake_order(nx, ny, SNAKE_MODE):
            key = (i + imin, j + jmin)
            if key in grid:
                m = grid[key]
                mid = module_id_of(i, j)
                for a in m['arms']:
                    a = dict(a)
                    a['module'] = mid
                    a['id'] = len(arms_out) + 1
                    a['j1_alg'] = a['j1']; a['j2_alg'] = a['j2']; a['j3_alg'] = a['j3_ext_cm']
                    a['tip'] = a['alpha']
                    arms_out.append(a)
                ordered.append({'id': mid,
                                'origin': [round((i + imin) * MODULE_SIZE_X, 2),
                                           round((j + jmin) * MODULE_SIZE_Y, 2)]})

        return {
            'points': pts_all.tolist(), 'bbox': bbox,
            'module': {'size_x': MODULE_SIZE_X, 'size_y': MODULE_SIZE_Y,
                       'arm_tip': 12.5, 'swing_max': 20.0},
            'modules': ordered, 'bands': [0, 10, 20, 30, 40, 50],
            'arms': arms_out,
            'view': {'max_x': (imax + 1) * MODULE_SIZE_X, 'max_y': (jmax + 1) * MODULE_SIZE_Y},
        }


# ================================================================ HTTP 网页服务
_MIME = {
    '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
    '.json': 'application/json; charset=utf-8', '.css': 'text/css; charset=utf-8',
    '.png': 'image/png', '.jpg': 'image/jpeg', '.svg': 'image/svg+xml',
}


def _make_http_handler(node_ref):
    class _Handler(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype='application/json; charset=utf-8'):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False)
            if isinstance(body, str):
                body = body.encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path == '/':
                path = '/index.html'
            if path == '/api/scene':
                node = node_ref()
                if node is None:
                    return self._send(200, {'error': '节点尚未初始化'})
                with node._lock:
                    scene = node._latest_scene
                if scene is None:
                    return self._send(200, {'error': '尚未收到三节点数据，请先下发图纸',
                                            'ready': False})
                scene['ready'] = True
                return self._send(200, scene)
            if path == '/api/status':
                node = node_ref()
                if node is None:
                    return self._send(200, {'error': '节点尚未初始化'})
                with node._lock:
                    return self._send(200, {
                        'modules': len(node._task_mods),
                        'sel_modules': len(node._sel_mods),
                        'has_scene': node._latest_scene is not None,
                    })
            # 静态文件（前端 index.html + three/）
            fp = os.path.normpath(os.path.join(WEBROOT, path.lstrip('/')))
            if not fp.startswith(os.path.normpath(WEBROOT)):
                return self._send(403, {'error': 'forbidden'})
            if os.path.isfile(fp):
                ext = os.path.splitext(fp)[1].lower()
                with open(fp, 'rb') as f:
                    return self._send(200, f.read(), _MIME.get(ext, 'application/octet-stream'))
            return self._send(404, {'error': 'not found'})

        def log_message(self, *a):
            pass

    return _Handler


def start_web_server(node):
    """后台线程起 HTTP 服务，返回 (host, port)。"""
    import weakref
    ref = weakref.ref(node)

    def _serve():
        handler = _make_http_handler(lambda: ref())
        srv = ThreadingHTTPServer(('0.0.0.0', WEB_PORT), handler)
        rospy.loginfo('网页服务已启动: http://%s:%d/', srv.server_address[0], WEB_PORT)
        srv.serve_forever()

    t = threading.Thread(target=_serve, daemon=True)
    t.start()
    return '0.0.0.0', WEB_PORT


if __name__ == '__main__':
    rospy.loginfo('加载配置并启动网页仿真渲染节点')
    node = WebSimRenderNode()
    start_web_server(node)
    rospy.loginfo('网页访问地址: http://<本机IP>:%d/  (本机可用 http://127.0.0.1:%d/)', WEB_PORT, WEB_PORT)
    rospy.spin()
