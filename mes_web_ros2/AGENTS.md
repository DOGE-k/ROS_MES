# 前后端开发入口（ROS2 线）

**本目录 `mes_web_ros2/` 是 ROS2 版本的前后端，与 `../mes_web/`（ROS1 线）平行独立。**
两条线的代码互不引用、数据库互不共用、端口互不冲突。本文件只描述 ROS2 线。仓库级路由与跨线登记规则见 [`../AGENTS.md`](../AGENTS.md)。

**记录归属**：本目录的改动写入[本目录的改动记录](docs/ROS_MES_前后端改动记录.md)，不写进 ROS1 线的记录。若改动同时涉及 ROS1 线，两边的记录各写一条。

## 与 ROS1 线的区别

| 项目 | ROS1 线（`../mes_web/`） | ROS2 线（本目录） |
|---|---|---|
| 后端端口 | 8000 | **8001** |
| 前端端口 | 5173 | **5174** |
| 数据库 | 仓库根 `ros_database.db` | 仓库根 **`ros_database_v2.db`** |
| `ROS_VERSION` | 1 | **2** |
| `ROS_SCRIPTS_DIR` | `robot_control_backend/scripts` | 本侧代码未使用该键；ROS2 节点分两代（`scripts/` 老版 + `scripts_me/` V2 栈），见根 `AI_PROJECT.md` §5 |
| `ROS_MODULE_SEG_MAP` | `{"17": 0}`（必填，业务号→SEG） | 同左，**必须显式配置；`{}` 会导致所有下发 422** |
| 消息类型串 | `pkg/Msg` | `pkg/msg/Msg` |
| `header.stamp` | `secs/nsecs` | `sec/nanosec` |
| 原生 rospy 节点 | 启动 | 不启动 |

前端 `.env.development` 已预置 ROS2 配置；**后端 `.env` 需自行从 `deploy/config/backend.env` 复制**（仓库无预置，缺省即 ROS1 profile + V1 库，`load_dotenv()` 找不到文件会静默用默认值）。

## 工作范围

- `ros_mes_front/` 是 Vue 前端；`ros_mes_hou/` 是 FastAPI 业务后端。后端 `app/ros/` 是本侧维护的 ROS 适配层。
- `../robot_control_backend/`（ROS1）与 `../ros2_robot_control_backend/`（ROS2）中的节点、消息、启动文件、硬件配置**只读**，不修改 ROS 或固件协议。需要 ROS 侧调整的，记录证据、缺口和负责人待确认事项。
- `../docs/` 的共享契约、ROS/CAN 资料、测试报告不因前后端整理而迁移或重写。
- `../deploy/`、根数据库、`../sqlite_create.py` 是共享资源；**不自动运行建库/种子脚本**，不清理与任务无关的数据或服务。
- 本目录**不修改** `../mes_web/`（ROS1 线）的任何文件。

## 按任务阅读

| 任务 | 先读 | 主要代码入口 |
|---|---|---|
| **ROS1→ROS2 移植进度** | [ROS2 移植清单](docs/ROS2_移植清单.md) | 记录 ROS1 已做但 ROS2 尚未同步的功能，逐条对照移植 |
| 业务接口、字段、页面流程 | [前后端接口字段文档](docs/ROS_MES_前后端接口字段文档.md) | `ros_mes_hou/app/api/`、`app/schemas/`；`ros_mes_front/src/api/` |
| 数据库表结构（字段级） | [数据库表结构](docs/ROS_MES_数据库表结构.md) | `ros_mes_hou/app/db/models.py`、`app/db/schema.py` |
| **V2 数据库设计差异** | [ROS2 数据库设计评审](docs/ROS2_数据库设计评审.md) | 与 ROS 方 V2 设计 CSV 的逐字段对照、硬错误与缺失项 |
| 微调、反馈、回执、ROS 适配 | [后端与 ROS 接口对接状态清单](docs/后端与ROS接口对接状态清单.md)第 7 节 | 后端 `app/ros/`、`app/ros2_contract/`；前端 `FineTuningPage.vue` |
| 最近改动、遗留事项 | [前后端改动记录](docs/ROS_MES_前后端改动记录.md)的近期条目 | 先以当前工作树和代码复核 |
| 新代码命名 | [前后端命名规范](docs/ROS_MES_前后端命名规范.md) | 沿用现有兼容接口 |
| 部署 | [共享部署指南](../deploy/README_DEPLOY.md) | 注意 ROS2 线的端口与库路径不同 |

## 文档维护

- 本目录的改动写入本目录的 [前后端改动记录](docs/ROS_MES_前后端改动记录.md)，**不要写进 ROS1 线的记录**。
- 在 ROS1 线新增的功能，如果 ROS2 线还没同步，**必须同时登记到 [ROS2 移植清单](docs/ROS2_移植清单.md)**。这是两条线保持一致的主要手段。
- 当前接口/流程写入接口字段文档；对接状态、证据和缺口写入对接状态清单。
- 共享 ROS 消息、话题和编号契约引用根 `docs/`，不在本侧复制另一套协议。文档与代码不一致时记录差异。
- 清楚区分：接口已定义、仓库源码已实现、现场部署版本已核实、后端已接入、前端已使用、模拟验证、真机验证。未知写"待确认"。

## 数据库结构变更

本目录的 `models.py` **目前仍是 V1 结构**（从 `../mes_web/` 复制而来），与 V2 设计 CSV 不一致。

> **硬约束：凡涉及新增数据库表/字段、修改表结构或给接口/持久化 JSON 新增字段，动手前必须先列出字段名、类型、空值/默认值、用途及影响范围交给用户审核，待用户明确通过后再改代码，并提醒同步飞书数据库设计文档。**

在 `models_v2.py` 落地前：

- **不要把 `DATABASE_URL` 指向 `ros_database_v2.db` 后直接依赖 `ensure_schema()`**。它会把 V2 库对齐成 V1 结构，破坏 ROS 方设计的表。
- 改字段仍按 V1 规则走（见下），但 V2 专用字段要等 `models_v2.py`。

改字段只需改 `ros_mes_hou/app/db/models.py`，**不用改任何建表脚本**。后端启动顺序为 `create_all()` → `ensure_schema()`：前者建缺失的表，后者把已存在的表对齐到 `models.py`。

改完先看会动哪些表（只读，不改库）：

```bash
cd mes_web_ros2/ros_mes_hou && python tools/check_schema_drift.py
```

**能自动处理**（改 `models.py` 后重启即可）：加普通列；加 `NOT NULL` 带默认值的列；加 `UNIQUE` 列；加带 `CURRENT_TIMESTAMP` 默认值的列（以上三种 SQLite 不允许直接 `ADD COLUMN`，会自动改走整表重建）；放宽 `NOT NULL`；收紧 `NOT NULL`（数据无 NULL 时）；加索引；加整张新表。

**不能自动处理，必须人工**：

| 改动 | 现状 | 处理方式 |
|---|---|---|
| 改列名 | 旧列按"库中多出列"对待，数据不迁移 | 手写迁移或先加新列再搬数据 |
| 改列类型 | 不比对不修改（SQLite 动态类型） | 通常无影响，语义变化需人工确认 |
| 改默认值 | 不同步已有列 | 需要时人工 `ALTER` |
| 删列 | 拒绝重建，库中保留 | 确认可丢弃后调 `ensure_schema(allow_drop_columns=True)` |
| 改主键/外键 | 不校验；仅整表重建时按 ORM 重写 | 人工评估 |
| 全新部署的种子数据 | `create_all` 不插数据 | 首次部署仍需跑 `../sqlite_create.py` |

安全边界（有意为之，不要绕过）：库中存在 ORM 未定义的列时 `ensure_schema()` **报错回滚**，不静默删数据；`NOT NULL` 列已有 NULL 行时**跳过该表**并告警。重建在显式 `BEGIN`/`ROLLBACK` 中进行——pysqlite 默认隔离级别会隐式提交 DDL，`engine.begin()` 挡不住。

## 启动与验证

后端首次使用需自建虚拟环境（`venv/` 未复制过来）：

```powershell
cd mes_web_ros2\ros_mes_hou
python -m venv venv
.\venv\Scripts\pip install -r requirements.txt
.\venv\Scripts\python -m uvicorn app.main:app --reload --port 8001
```

前端首次使用需装依赖（`node_modules/` 未复制过来）：

```powershell
cd mes_web_ros2\ros_mes_front
npm install
npm run dev          # 起在 5174
```

- 前端回归：`npm run test:finetuning`、`npm run test:drawing`；类型及构建：`npm run build`。
- 后端：在 `ros_mes_hou/` 执行 `python -m unittest discover -s tests`。
- 检查 Markdown 引用、`git diff --check` 和实际改动路径；报告通过项、未测项及环境。不要用旧测试总数证明新增场景。
- 默认使用模拟消息、测试替身和隔离数据库验证控制改动，不自动操作真实设备。模拟结果不能写成真实反馈或真机验证。

## 两条线并行时的注意事项

- **改代码前先确认在哪个目录。** 两个目录结构相同，容易改错。
- ROS1 线新增功能后，记得登记到 [ROS2 移植清单](docs/ROS2_移植清单.md)。
- 两条线的 `docs/` 是各自独立的副本，**不会自动同步**。共享契约以根 `docs/` 为准。
- 同时启动时：ROS1 用 8000/5173，ROS2 用 8001/5174（前后端端口不冲突，前端+后端可同时跑）；**但两线 rosbridge 都是 9010**，ROS1/ROS2 **不能同时启动**，同时跑时只有一个后端接 ROS。
