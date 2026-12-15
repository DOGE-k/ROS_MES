# ROS_MES 智能制造执行系统

面向自适应工装产线的 MES 系统：Web 前端下发任务与微调指令，FastAPI 后端经 rosbridge 与 ROS 机器人控制节点通信，实现图纸管理、工作流编排、任务调度、机械臂姿态微调与压力/陀螺仪实时监控。

设计文档与团队规范见飞书知识库 https://ecnsz08w18yg.feishu.cn/wiki/FhgDwMNOFi0nosk1n8WcjPranlc

## 系统架构

```
┌────────────────────┐   HTTP / WebSocket (/api/*)   ┌──────────────────┐   rosbridge (:9010)   ┌───────────────────────┐
│  ros_mes_front     │ ────────────────────────────► │   ros_mes_hou    │ ────────────────────► │ robot_control_backend │
│  Vue3 + TS + EP    │ ◄──────────────────────────── │  FastAPI + SQLite│ ◄──────────────────── │  ROS 机器人控制节点   │
│  dev 端口 5173     │                               │   端口 8000      │                       │  机械臂 CAN 控制      │
└────────────────────┘                               └──────────────────┘                       └───────────────────────┘
```

| 目录 | 说明 | 技术栈 |
|---|---|---|
| **`mes_web/`** | **ROS1 主线**前后端（当前主力开发） | — |
| **`mes_web_ros2/`** | **ROS2 线**前后端（后续唯一开发/部署线），与 `mes_web/` 代码/库独立 | — |
| `mes_web/docs/` | ROS1 线接口、更新记录与接入状态；入口见 `mes_web/AGENTS.md` | — |
| `mes_web_ros2/docs/` | ROS2 线文档；含 [ROS2 移植清单](mes_web_ros2/docs/ROS2_移植清单.md) 与 [数据库设计评审](mes_web_ros2/docs/ROS2_数据库设计评审.md) | — |
| `mes_web/ros_mes_front/` | ROS1 线 Web 前端（5173） | Vue 3 · TypeScript · Vite · Element Plus · Pinia |
| `mes_web/ros_mes_hou/` | ROS1 线业务后端（8000） | FastAPI · SQLAlchemy · SQLite · rosbridge-websocket |
| `mes_web_ros2/ros_mes_front/` | ROS2 线 Web 前端（5173） | 同上 |
| `mes_web_ros2/ros_mes_hou/` | ROS2 线业务后端（8000） | 同上 |
| `robot_control_backend/` | ROS 机器人控制节点（现场运行入口） | ROS1 Noetic · Python |
| `ros2_robot_control_backend/` | ROS2（rclpy）实现，当前 `ros_robot.launch.py` 可拉起 15 个业务节点；`launch/` 目录另保留未安装的旧 ROS1 XML launch 文件；尚未作为现网入口 | ROS2 · rclpy（迁移中） |
| `docs/` | 双方共享的接口契约、ROS/CAN 资料、跨系统报告及整仓历史归档 | — |
| `deploy/` | 部署配置与说明（V1.1 指南见 `deploy/README_DEPLOY.md`；Ubuntu 一键安装 `install_all.sh`、自检 `check_deploy.sh`） | — |
| `sqlite_create.py` | ROS1 线首次部署的数据库初始化脚本（建表 23 张 + 种子数据，生成仓库根 `ros_database.db`）；启动时 `ensure_schema()` 再按 `models.py` 对齐结构差异 | Python · SQLite |
| `sqlite_create_ros2.py` | ROS2 线唯一建库入口（V2 手写 DDL 23 张 + 种子数据，生成仓库根 `ros_database_v2.db`；拒绝写入 ROS1 主库名）；详见 [ROS2 入口](mes_web_ros2/AGENTS.md) | Python · SQLite |

### 两条前后端线

ROS1 与 ROS2 的前后端已拆成两个独立目录，代码互不引用、数据库互不共用。**ROS1 线已定于本次测试结束后停用**，后续只在 `mes_web_ros2/` 开发部署；因此 ROS2 端口已与 ROS1 完全统一为后端 **8000**、前端 **5173**（不再保留原来的 8001 / 5174），两条线的前后端不能同时运行。

| 项目 | `mes_web/`（ROS1 线，已停用） | `mes_web_ros2/`（ROS2 线） |
|---|---|---|
| 后端端口 | 8000 | 8000（2026-12-15 统一） |
| 前端端口 | 5173 | 5173 |
| 数据库 | 根 `ros_database.db` | 根 `ros_database_v2.db` |
| `ROS_VERSION` | 1 | 2 |
| `ROS_SCRIPTS_DIR` | `robot_control_backend/scripts` | `ros2_robot_control_backend/scripts` |
| 定位 | 本次测试后停用，保留备查 | 后续唯一开发线，进度见移植清单 |

**开发约定**：在 ROS1 线新增功能后，须登记到 [ROS2 移植清单](mes_web_ros2/docs/ROS2_移植清单.md)。按根 [AGENTS.md](AGENTS.md) 的硬约束，获准提交时 ROS1 来源提交的首行标题末尾或完整说明末尾加 `[需移植ROS2]`，再单独补真实来源号；纯文档无需功能移植时在清单「二、已完成」标 ➖ 并说明原因。

> 后端内置 ROS1/ROS2 适配层：`.env` 中 `ROS_VERSION=1`（默认）或 `2` 切换，协议差异集中在各线的 `app/ros/profile.py`。ROS2 线的后端 `.env` 未入库（被 `.gitignore` 忽略），首次启动前须按部署说明创建并写入 `ROS_VERSION=2`，否则代码默认按 ROS1 profile 运行。

## 快速启动

Windows 本地已验证环境：标准 Python 3.12、Node.js 20。创建虚拟环境时使用 `py -3.12`，避免 PATH 中的 MSYS2 Python 被选中。

**1. 首次准备后端环境**（项目根目录执行；已有可用虚拟环境时无需重复创建）

```powershell
cd mes_web\ros_mes_hou
py -3.12 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
cd ..\..
```

**2. 首次初始化数据库**（项目根目录执行，含种子数据；已有数据库时无需重复执行）

```powershell
.\mes_web\ros_mes_hou\venv\Scripts\python.exe .\sqlite_create.py
```

后端启动时会创建缺失的表，并把已存在的表结构对齐到 `mes_web/ros_mes_hou/app/db/models.py`（见 `ensure_schema()`）；初始数据由仓库根的 `sqlite_create.py` 插入（数据库固定生成在仓库根，与后端 `DATABASE_URL` 默认值一致）。

改字段时：ROS1 线由启动时的 `ensure_schema()` 自动把已有库对齐到 `models.py`，无需同步修改 `sqlite_create.py`；但**两线新增或修改表/字段都必须先按根 [AGENTS.md](AGENTS.md) 的硬约束经用户审核**。ROS2 线的 `sqlite_create_ros2.py` 是独立手写的 V2 DDL，新增字段还须评估并同步该脚本、种子数据与生成文档。能自动处理的改动、必须人工的改动（改列名/改类型/删列等）见 [mes_web/AGENTS.md](mes_web/AGENTS.md) 的「数据库结构变更」章节；重启前可用 `python mes_web/ros_mes_hou/tools/check_schema_drift.py` 只读查看会动哪些表。

**3. 日常启动后端**（终端一，端口 8000）

```powershell
cd mes_web\ros_mes_hou
.\venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --reload --port 8000
```

**4. 日常启动前端**（终端二，从项目根目录执行；端口 5173，`/api` 自动代理到 127.0.0.1:8000）

```bash
cd mes_web/ros_mes_front
npm install                   # 首次安装或依赖变更后执行
npm run dev
```

**5. 登录**：浏览器访问 http://localhost:5173 ，默认管理员 `admin / 123456`（⚠ 比赛部署前务必修改密码）。

> 无 ROS 环境调试：在「个人中心 → 调试设置 → ROS 通信与微调」中选择模拟连接（`ros_mode=mock`、`drawing_mode=mock`），由后端运行期配置控制；历史 `VITE_DEBUG_NO_ROS` 已不再绕过后端。

### ROS2 线启动（后端 8000 / 前端 5173）

ROS2 线的 `venv/`、`node_modules/` 未随目录复制，首次需自行安装。前端 `.env.development` 已预置 ROS2 配置（5173 / 代理到 8000）；后端 `.env` 未入库，需按部署说明创建并设置 `ROS_VERSION=2` 等差异项（仅改代码无效）。

```powershell
# 后端：首次先建 venv 并装依赖
cd mes_web_ros2\ros_mes_hou
py -3.12 -m venv venv
.\venv\Scripts\python -m pip install -r requirements.txt
cd ..\..
```

**首次初始化 V2 数据库**（仓库根执行，含种子数据；已有 `ros_database_v2.db` 时无需重复）：

```powershell
.\mes_web_ros2\ros_mes_hou\venv\Scripts\python.exe .\sqlite_create_ros2.py
```

不要用 `sqlite_create.py`（ROS1 线的库名与结构不同）。后端启动只做 `create_all()` / `ensure_schema()`，**不会插入种子数据**，跳过这一步将无法用默认管理员登录。

```powershell
# 后端：日常启动
cd mes_web_ros2\ros_mes_hou
.\venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
```

> 也可以用 `.\venv\Scripts\python start_server.py`，它同样监听 8000。

```bash
# 前端（另开终端）
cd mes_web_ros2/ros_mes_front
npm install
npm run dev          # 起在 5173
```

ROS1 线已停用，日常只起 ROS2 线即可；若要接本机 rosbridge，两线 `ROSBRIDGE_URL` 默认都是 `ws://localhost:9010`（ROS1 的 launch 也监听 9010），**不要同时起 ROS1 的 ROS 端**。ROS2 线当前进度与阻塞项见 [ROS2 移植清单](mes_web_ros2/docs/ROS2_移植清单.md)。

## 文档索引

| 文档 | 说明 |
|---|---|
| [AGENTS.md](AGENTS.md) | **仓库级 AI/新人入口**：两条线怎么区分、改完必须登记什么、哪些目录只读 |
| [mes_web/AGENTS.md](mes_web/AGENTS.md) | **ROS1 线开发入口**：任务定位、维护范围、按需阅读与验证 |
| [mes_web_ros2/AGENTS.md](mes_web_ros2/AGENTS.md) | **ROS2 线开发入口**：与 ROS1 线的差异、端口/库配置、移植约定 |
| [ROS2 移植清单](mes_web_ros2/docs/ROS2_移植清单.md) | **两线一致性主要手段**：ROS1 已做但 ROS2 未同步的功能，逐条登记与移植 |
| [ROS2 数据库设计评审](mes_web_ros2/docs/ROS2_数据库设计评审.md) | V2 设计 CSV 的硬错误、缺失字段、与 ROS1 的命名冲突；含可直接转发 ROS 方的修正清单 |
| [前端图纸到微调下发全流程说明](docs/前端图纸到微调下发全流程说明.md) | **推荐先读**：图纸下发 → 微调录入 → 预检 → 逐轴下发 → 完成判定的端到端流程、话题/参数与真机缺口 |
| [前后端接口字段文档](mes_web/docs/ROS_MES_前后端接口字段文档.md) | REST、前后端 WebSocket、数据库、鉴权与页面流程 |
| [数据库表结构](mes_web/docs/ROS_MES_数据库表结构.md) | 字段级表结构（由 `models.py` 自动生成，勿手工编辑）；改字段后重新生成 |
| [前后端改动记录](mes_web/docs/ROS_MES_前后端改动记录.md) | ROS1 线更新和验证结果的日志 |
| [后端与 ROS 接口对接状态清单](mes_web/docs/后端与ROS接口对接状态清单.md) | 本侧接入/使用状态、证据、缺口；不替代共享协议 |
| [前后端命名规范](mes_web/docs/ROS_MES_前后端命名规范.md) | 前后端新代码的兼容及命名约定 |
| [三轴版 V2.1 共享契约](docs/ROS_MES_前后端ROS接口清单_三轴版_V2.1.md) | 双方对接的话题、消息、编号和握手约定 |
| [模块确认命令](docs/机械臂模块确认命令.md)、[保护事件说明](docs/模块确认与保护事件技术说明.md) | ROS/固件及 CAN 协议资料 |
| [全流程测试报告](docs/ROS_MES_全流程测试报告.md)、[真机 CAN 联调记录](docs/can_real_device_debug_report.md) | 跨系统历史证据，保留各自测试日期与环境 |
| `mes_web/docs/archive/` | 前后端历史适配、审查和 UI 原型 |
| `docs/archive/` | 整仓 V1.0 代码快照（包含 ROS 与部署内容），继续保留共享归档 |

## 团队分工

本仓库由团队共同维护，按模块分工协作：

- **前后端开发**：负责 `mes_web/`（ROS1 线）与 `mes_web_ros2/`（ROS2 线）的页面交互、业务接口、数据库及与 ROS 的通信对接。ROS1 线为当前主力，ROS2 线并行推进，两线一致性靠 [ROS2 移植清单](mes_web_ros2/docs/ROS2_移植清单.md) 维护。
- **机器人控制开发**：负责 `robot_control_backend/`（ROS1）与 `ros2_robot_control_backend/`（ROS2）的 ROS 节点、机械臂控制、CAN 通信与消息定义。
- **联调与接口约定**：双方共用根 `docs/` 的三轴版契约及 ROS/CAN 资料；前后端业务接口和本侧接入状态维护在各自的 `docs/`。涉及共享话题、消息字段或协议的变更，由相关模块负责人协同确认。各模块入口说明其任务范围，不替代其他团队的开发规则。
