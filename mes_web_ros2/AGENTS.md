# 前后端开发入口（ROS2 线）

**本目录 `mes_web_ros2/` 是 ROS2 版本的前后端，与 `../mes_web/`（ROS1 线）平行独立。**
两条线的代码互不引用、数据库互不共用、前后端服务端口互不冲突（rosbridge 默认端口见文末「两条线并行时的注意事项」）。本文件只描述 ROS2 线。仓库级路由与跨线登记规则见 [`../AGENTS.md`](../AGENTS.md)。

**记录归属**：本目录的改动写入[本目录的改动记录](docs/ROS_MES_前后端改动记录.md)，不写进 ROS1 线的记录。混合任务分线登记。仅代 ROS1 登记移植清单或补号除外。

## 与 ROS1 线的区别

| 项目 | ROS1 线（`../mes_web/`） | ROS2 线（本目录） |
|---|---|---|
| 后端端口 | 8000（已停用） | **8000**（2026-12-15 统一回 8000） |
| 前端端口 | 5173 | **5173**（2026-12-15 起与 ROS1 一致） |
| 数据库 | 仓库根 `ros_database.db` | 仓库根 **`ros_database_v2.db`** |
| `ROS_VERSION` | 1 | **2** |
| `ROS_SCRIPTS_DIR` | `robot_control_backend/scripts` | **`ros2_robot_control_backend/scripts`** |
| `ROS_MODULE_SEG_MAP` | `{"17": 0}`（业务号→SEG） | 运行时 `module_id` 即 CAN SEG（`rosbridge.resolve_module_seg()` 的 ROS2 分支不查映射，取值 `0~14`）；代码默认值仍是 `{"17": 0}`，仅 ROS1 兼容模式与 ACK 归一化/mock 使用，部署时按需覆盖 |
| 消息类型串 | `pkg/Msg` | `pkg/msg/Msg` |
| `header.stamp` | `secs/nsecs` | `sec/nanosec` |
| 原生 rospy 节点 | 启动 | 不启动 |

库路径与 ROS2 差异项在 `ros_mes_hou/app/core/config.py` 有默认值，可由 `.env` 覆盖（注意 `.env` 未入库，需按部署说明自建并设 `ROS_VERSION=2`）；后端监听端口统一为 **8000**，用 `--port 8000` 启动（`start_server.py` 也监听 8000）；前端端口与 API 代理目标在 `.env.development`（`vite.config.ts` 有 5173 / 8000 兜底）。

> **ROS1 线已停用**（2026-12-15 起）：后续只在本目录开发部署；ROS1 与 ROS2 后端都是 8000，启动本线前确认 ROS1 后端/ROS 端已关闭。

## 工作范围

- `ros_mes_front/` 是 Vue 前端；`ros_mes_hou/` 是 FastAPI 业务后端。后端 `app/ros/` 是本侧维护的 ROS 适配层。
- `../robot_control_backend/`（ROS1）与 `../ros2_robot_control_backend/`（ROS2）中的节点、消息、启动文件、硬件配置**只读**，不修改 ROS 或固件协议。需要 ROS 侧调整的，记录证据、缺口和负责人待确认事项。
- `../docs/` 的共享契约、ROS/CAN 资料、测试报告不因前后端整理而迁移或重写。
- `../deploy/`、根数据库、`../sqlite_create.py`、`../sqlite_create_ros2.py` 是共享资源；**不自动运行建库/种子脚本**，不清理与任务无关的数据或服务。
- 本目录**不修改** `../mes_web/`（ROS1 线）的任何文件。

## 按任务阅读

| 任务 | 先读 | 主要代码入口 |
|---|---|---|
| **ROS1→ROS2 移植进度** | [ROS2 移植清单](docs/ROS2_移植清单.md) | 全量登记 ROS1 来源，按状态列跟踪剩余工作 |
| 业务接口、字段、页面流程 | [前后端接口字段文档](docs/ROS_MES_前后端接口字段文档.md) | `ros_mes_hou/app/api/`、`app/schemas/`；`ros_mes_front/src/api/` |
| 数据库表结构（字段级） | [数据库表结构](docs/ROS_MES_数据库表结构.md) | `ros_mes_hou/app/db/models.py`、`app/db/schema.py` |
| **V2 数据库设计差异** | [ROS2 数据库设计评审](docs/ROS2_数据库设计评审.md) | 2026-11-24 的 CSV 评审，旧基线仅供追溯。现状另查模型、生成文档和移植清单 |
| 微调、反馈、回执、ROS 适配 | [后端与 ROS 接口对接状态清单](docs/后端与ROS接口对接状态清单.md)第 7 节 | 后端 `app/ros/`、`app/ros2_contract/`；前端 `FineTuningPage.vue` |
| 最近改动、遗留事项 | [前后端改动记录](docs/ROS_MES_前后端改动记录.md)的近期条目 | 先以当前工作树和代码复核 |
| 新代码命名 | [前后端命名规范](docs/ROS_MES_前后端命名规范.md) | 沿用现有兼容接口 |
| 部署 | [共享部署指南](../deploy/README_DEPLOY.md) | 注意 ROS2 线的端口与库路径不同 |

## 文档维护

按[总入口](../AGENTS.md)和[实施方案](../docs/ROS_MES_AI文档自动维护实施方案.md)执行以下步骤。

1. **修改前**核对目标 `mes_web_ros2/`、分支和暂存、未暂存、未跟踪项。按页面、事件及接口定位现行说明、设计稿与待办。在仓库外私下保存相关原稿和差异，验证可读。写回前重读，按段合入，保留他人修改。
2. **按差异核对现行说明**，流程与字段写入[本线接口文档](docs/ROS_MES_前后端接口字段文档.md)，发布、订阅和反馈写入[本线对接清单](docs/后端与ROS接口对接状态清单.md)，共享契约引用根 `docs/`。分开说明接口定义、源码、后端、前端、模拟、现场部署与真机验收，未知写待确认及验法。
3. **独立核查关联设计稿**时，部分完成留原位并写明剩余工作。实现有证据、现行说明可接替、未决项有去处才可移入本线 [archive](docs/archive/)。保留原文，标日期、替代入口与验证边界，核对文内路径和全部引用。证据不足或目标同名时不覆盖。ROS1 归档不改变本线[告警设计稿](docs/设备告警事件前端可见化设计.md)状态。
4. **分线登记**时，本线自身变更写入[本线改动记录](docs/ROS_MES_前后端改动记录.md)，新日期在上。对照[移植清单](docs/ROS2_移植清单.md)按状态列处理。全部完成才移入「二」，保留日期、来源号和验证证据。部分完成保留「一」中的剩余项。ROS1 任何改动含配置、测试和文档都要登记，纯文档无需移植者标 ➖。仅代登记或补号不循环生成本线记录。
5. **交付前**在本线目录先执行 `cd ..` 回到仓库根目录，再运行 `python tools/check_docs.py --worktree` 和 `git diff --check`。按任务或整个 PR 手工核对链接、登记、分区和实际路径，简报改过及归档的文档、检查结果与未验事项。未改文档也交代核对范围和原因。

## 数据库结构变更

本目录的 `models.py` 已按用户提供的《数据库设计V2.0（统一ID命名版）》Excel 对齐，共 23 张表、230 个字段。旧 Python 属性以 synonym 兼容，数据库仅使用 V2 列名。

> **硬约束：凡涉及新增数据库表/字段、修改表结构或给接口/持久化 JSON 新增字段，动手前必须先列出字段名、类型、空值/默认值、用途及影响范围交给用户审核，待用户明确通过后再改代码，并提醒同步飞书数据库设计文档。**

旧版 V2 专用拒绝启动护栏已移除，但启动前新增只读防呆 `check_startup_database()`：任何文件型 SQLite 先只读检查旧 ROS1(V1) 结构（口径同 `sqlite_create_ros2.py` 的 `detect_v1_contamination`），即使文件名是 `ros_database_v2.db` 或 `DATABASE_URL` 被指到 `ros_database.db`，命中即拒绝启动且不改写文件哈希或 `journal_mode`；非测试期数据库缺失、0 字节或空库也会拒绝启动并要求先运行 `python sqlite_create_ros2.py`，不偷建 0 字节空文件。未知列保护与事务回滚仍保留。`ensure_schema()` 不负责重命名、主外键语义迁移或历史数据搬迁；已有 V1 库须先备份，再通过专用迁移方案处理，不能靠重启完成 V1→V2。

[后端启动](ros_mes_hou/app/main.py)先执行只读启动防呆，再用 `create_all()` 建缺表，最后由 [ensure_schema()](ros_mes_hou/app/db/schema.py)处理支持的结构差异。它不会自动执行根目录建库脚本。结构获批后，须分别评估模型、生成文档、启动对齐、独立建库和种子数据的影响。

根目录 ROS2 建库入口**只有一个**：[sqlite_create_ros2.py](../sqlite_create_ros2.py)，产物为 `<仓库根>/ros_database_v2.db`（设计文档 V2.0 §6.1）。本入口不自动开库或执行建库。

- `sqlite_create_ros2.py` 按飞书 V2.0 Sheet1 手写建表 SQL + 索引 + 初始数据（幂等）；建表时 `PRAGMA foreign_keys=ON`、`journal_mode=WAL`；目标文件名为 ROS1 主库名（`ros_database.db` 等）或检出 V1 遗留结构时由守卫拦下；建表后自检是否缺 23 张 V2 表，库中多出的非 V2 表只告警不阻断。
- 2026-12-14：原 `sqlite_create_v2.py`（走本线 ORM `create_all`）已删除，两脚本并存口径作废；索引/外键/种子的核对改以 `tools/check_schema_drift.py` + 人工为准。
- **读《数据库表结构》时注意来源差异**：该文档由 `models.py` 生成（21 个 `ix_*`、`Drawings` 复合外键 `fk_drawing_latest_version`、`Control_sessions` 只有 `Creator_id` 一个外键）；`sqlite_create_ros2.py` 建出的库只有 3 个显式 `idx_*`、`Drawings` 为单列 `New_version_id` 外键、`Control_sessions` 多一个 `Module_row_id` 外键。启动后 `ensure_schema()` 会补齐 21 个 `ix_*`，但**不比对、不删除外键**；`check_schema_drift.py` 当前只比列，报“一致”不代表索引/外键一致。实测记录见[移植清单](docs/ROS2_移植清单.md)。
- 历史库迁移与漂移检查范围仍需分别确认，见[移植清单](docs/ROS2_移植清单.md)。根 `sqlite_create.py` 属于 ROS1，不能代替 V2 建库。

改完先看会动哪些表（只读，不改库）：

```bash
cd mes_web_ros2/ros_mes_hou && python tools/check_schema_drift.py
```

**能自动处理**（下方需人工处理的情况除外）：加普通列；加 `NOT NULL` 带默认值的列；加 `UNIQUE` 列；加带 `CURRENT_TIMESTAMP` 默认值的列（以上三种 SQLite 不允许直接 `ADD COLUMN`，会自动改走整表重建）；放宽 `NOT NULL`；收紧 `NOT NULL`（数据无 NULL 时）；加索引；加整张新表。

**不能自动处理，必须人工**：

| 改动 | 现状 | 处理方式 |
|---|---|---|
| 旧版 `Tasks_tracing.Workflow_id` 必填 | 启动在建表前停止，`ensure_schema()` 不自动放宽 | 先备份、核查历史 0 和无效引用，单独审批旧库升级。2026-12-14 仅批准本地实现和隔离验证 |
| 改列名 | 旧列按"库中多出列"对待，数据不迁移 | 手写迁移或先加新列再搬数据 |
| 改列类型 | 不比对不修改（SQLite 动态类型） | 通常无影响，语义变化需人工确认 |
| 改默认值 | 不同步已有列 | 需要时人工 `ALTER` |
| 删列 | 拒绝重建，库中保留 | 确认可丢弃后调 `ensure_schema(allow_drop_columns=True)` |
| 改主键/外键 | 不校验；仅整表重建时按 ORM 重写 | 人工评估 |
| 全新部署的种子数据 | `create_all` 不插数据 | 在仓库根运行 `python sqlite_create_ros2.py`（默认生成 `ros_database_v2.db`）；未确认前不自动运行 |

安全边界（有意为之，不要绕过）：库中存在 ORM 未定义的列时 `ensure_schema()` **报错回滚**，不静默删数据；`NOT NULL` 列已有 NULL 行时**跳过该表**并告警。重建在显式 `BEGIN`/`ROLLBACK` 中进行——pysqlite 默认隔离级别会隐式提交 DDL，`engine.begin()` 挡不住。

## 启动与验证

后端首次使用需自建虚拟环境（`venv/` 未复制过来）：

```powershell
cd mes_web_ros2\ros_mes_hou
python -m venv venv
.\venv\Scripts\pip install -r requirements.txt
.\venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
```

前端首次使用需装依赖（`node_modules/` 未复制过来）：

```powershell
cd mes_web_ros2\ros_mes_front
npm install
npm run dev          # 起在 5173
```

- 升级旧环境也须在 `ros_mes_hou/` 的后端虚拟环境执行 `pip install -r requirements.txt` 安装 NumPy 并重启。3D 预览计算时才导入，缺包时已通过登录与图纸校验的有效预览请求返回 HTTP 503 和中文安装提示，其他接口可独立使用。验收需区分缺包降级测试与完整依赖回归，见[预览契约](docs/ROS2_图纸3D预览与控制日志.md)。
- 前端回归：`npm run test:finetuning`、`npm run test:drawing`；类型及构建：`npm run build`。
- 后端：在 `ros_mes_hou/` 执行 `python -m unittest discover -s tests`。
- 检查 Markdown 引用、`git diff --check` 和实际改动路径；报告通过项、未测项及环境。不要用旧测试总数证明新增场景。
- 默认使用模拟消息、测试替身和隔离数据库验证控制改动，不自动操作真实设备。模拟结果不能写成真实反馈或真机验证。

## 两条线并行时的注意事项（ROS1 线已停用）

- **改代码前先确认在哪个目录。** 两个目录结构相同，容易改错。
- ROS1 线任何改动都按上方全量登记规则处理。
- 两条线的 `docs/` 是各自独立的副本，**不会自动同步**。共享契约以根 `docs/` 为准。
- ROS1 线已定于 2026-12-15 本次测试后停用，后续只在本目录开发。两线端口已完全一致：后端 **8000**、前端 **5173**；`ROSBRIDGE_URL` 默认都指向 `ws://localhost:9010`（ROS1 的 `ros_robot.launch` 也监听 9010）。**启动本线前先关掉 ROS1 的后端、前端与 ROS 端**，不要两条线同时起。

## ROS2 长期维护与接口字段治理规则（2026-12-14 拍板）

1. **ROS1 退场与长期单线收敛**：ROS1（`../mes_web/`）计划在 **ROS2 真机联调通过后打 tag 退场**；后续长期开发与维护统一收敛至 ROS2（`mes_web_ros2/`）。在正式退场前，仍遵守双线隔离与 ROS1 全量登记规则。
2. **禁止在联调与功能移植期间批量重命名对外 HTTP JSON 字段**：
   - 在 ROS2 真机联调通过与 ROS1→ROS2 功能移植完成之前，**禁止**对现有对外 HTTP API 请求/响应 JSON 字段（如 `DeviceAddress`、`Device_ID`、`drawingId`、`Task_ID`、`Workflow_ID` 等）做破坏性批量改名，避免割裂跨页面调用与联调链路。
   - 对外 HTTP 契约收口安排在 **ROS2 真机联调通过之后**，按单个业务域/页面拆分为小 PR 推进：
     - 统一遵循[前后端命名规范](docs/ROS_MES_前后端命名规范.md)的小写 `snake_case` 标准；
     - 严格区分语义：`module_id`（CAN SEG 0~14）、`module_row_id`（数据库行主键）、`module_address`（8-bit 网格坐标 `(x<<4)|y`，绝不与 `device_id` 混用）、`arm_id`（硬件臂号 21~25）、`unit_id`（机械臂表行主键）；
     - 动工前必须先提交**字段映射表与影响范围清单**经负责人审核通过；
     - 同 PR 内一次性对齐后端端点、Schema、前端 `src/api/types.ts` / `rosApi.ts`、全部消费页面与接口文档，同步清理旧字段名，且**前后端自动化测试通过数不得下降**。
