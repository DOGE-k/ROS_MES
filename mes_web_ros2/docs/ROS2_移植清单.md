# ROS2 移植清单

**用途**：ROS1 线（`../mes_web/`）新增或修改的功能，ROS2 线（本目录）尚未同步时登记在此。做 ROS2 时按本清单逐条移植，移植完勾掉。

**维护规则**

1. **全量登记（硬约束）**：在 ROS1 线（`mes_web/`）做的**任何改动——不论是功能新增、字段/接口/页面行为变更，还是缺陷修复、防呆加固、配置/脚本/工程优化等非功能改动**——均须立即在本清单加一行，交由 ROS2 侧跟进移植。
2. 移植完成后，把状态改为 `✅` 并填完成日期，不要删除该行——留作历史。
3. 每行必须写清 **ROS1 的提交号**（工作区未提交时先标「工作区未提交」，提交后补齐），方便直接 `git show` 查看原始改动。

**状态图例**

| 标记 | 含义 |
|---|---|
| ⬜ | 未开始 |
| 🔄 | 进行中 |
| ⚠️ | 有阻塞（缺 ROS 侧支持 / 缺 V2 库字段） |
| ✅ | 已完成 |
| ➖ | 不适用（ROS2 下语义不同，无需移植） |

---

## 一、待移植（⬜ / 🔄 / ⚠️）

| 状态 | 日期 | 功能 | ROS1 位置 | 移植要点 |
|---|---|---|---|---|
| ⬜ | 2026-11-30 | 全局 CAN 连接状态常驻监听、顶栏胶囊与断线全站弹窗 | `mes_web/ros_mes_hou/app/ros/can_status.py`、`rosbridge.py`、`control.py`；`mes_web/ros_mes_front/src/stores/canStatus.ts`、`MainPage.vue`、`FineTuningPage.vue` | ROS1 提交 `0c489f4`；ROS2 线 `rosbridge.py` 与前端同步迁移，替换顶栏旧串口测试按钮 |
| ⬜ | 2026-11-30 | 超位与拒绝回执（`cmd_ack`）中文化、居中弹窗与完整故障/停止字典 | `mes_web/ros_mes_hou/app/ros/finetuning_batch.py`；`mes_web/ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue` | ROS1 提交 `0c489f4`；移植 `rejection_message()`、`ElMessageBox.alert` 超位弹窗及 7 位故障码/6 种停止原因翻译 |
| ⬜ | 2026-11-30 | 跨模块逐台绑定、作业级图纸下发与三步式联调微调工作台 | `mes_web/ros_mes_hou/app/api/endpoints/module.py`、`coordination.py`、`control_session.py`、`models.py`；`mes_web/ros_mes_front/src/components/Main/ModulePage/ModuleManagement.vue`、`FineTuningPage.vue` | ROS1 提交 `0c489f4`；注意 ROS2 线 `ROS_MODULE_SEG_MAP` 为 `{}`（模块号即 SEG），移植时无需照搬 ROS1 的业务号→SEG 静态表；`control_sessions.bindings_json` 需与 V2 数据库评审对齐 |
| ⬜ | 2026-11-30 | 按轴自适应进展看门狗（旋转/摆动 6/8/30s、伸缩 10/12/180s）与前端实时进度条 | `mes_web/ros_mes_hou/app/ros/finetuning_batch.py`；`mes_web/ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue` | ROS1 提交 `0c489f4`（2026-12-01 将伸缩总上限由 120s 调整为 180s/3 分钟）；与 ROS 版本无关，可直接按 ROS1 逻辑移植 |
| ⬜ | 2026-11-30 | 全站 UI 精修（仪表盘 3×2 + ECharts、设备树徽章、任务/工作流/用户/个人中心统一排版） | `mes_web/ros_mes_front/src/style.css`、`DashboardPage.vue`、`HardWorkPage.vue`、`TaskManage.vue`、`WorkflowManage.vue`、`UserManagement.vue`、`Profile.vue` | ROS1 提交 `0c489f4`；纯前端视觉与布局升级，可直接移植 |
| ⬜ | 2026-12-01 | 三步工作台绑定准入收紧、会话恢复显式报错与彻底收口微调页旧版 0/5 弹窗 | `mes_web/ros_mes_front/src/components/Main/ModulePage/ModuleManagement.vue`、`FineTuningPage.vue`、`src/router/index.ts` | ROS1 提交 `f1d2367`；移植三步工作台时一并合入：关闭会话保持不显示旧会话横幅、「直接进入微调」先 `/resume` 校验、路由守卫拦截无 `session` 直达、微调页恢复失败显式提示并重定向回 `/ModuleManagement` |
| ⬜ | 2026-12-01 | 后端 SQLite `NullPool` 防连接池 inode 分裂 + 微调批次空记录保护与未预期异常堆栈落盘 | `mes_web/ros_mes_hou/app/db/database.py`、`app/ros/finetuning_batch.py`、`tests/test_finetuning_batch.py` | ROS1 提交 `f1d2367`；与 ROS 版本无关，可直接移植：① 文件型 SQLite（非 `:memory:`）改用 `NullPool`，避免后端运行中替换 `.db` 导致新旧 inode 混用（200/404 闪烁、`Could not refresh`/`ObjectDeletedError`）；② `_check()` 与 `_save()` 补 `row is None` 保护，`_execute()` 对非 `Halt` 异常打完整 `logger.exception` 堆栈并输出中文提示 |
| ⬜ | 2026-12-01 | 机械臂运动期防后端事件循环阻塞（SQLite WAL + 批次异步落库与检查节流）+ 前端超时提示区分与去重 | `mes_web/ros_mes_hou/app/db/database.py`、`app/ros/finetuning_batch.py`；`mes_web/ros_mes_front/src/utils/request.ts` | ROS1 提交 `f1d2367`；与 ROS 版本无关，可直接移植：① 文件型 SQLite 连接启用 `WAL / synchronous=NORMAL / busy_timeout=30000`；② `BatchManager._execute()` 全部 DB 读写改为 `asyncio.to_thread` 且 `_check()` 结合 `_state_epoch` 按 `0.25s` 节流；③ `request.ts` 区分请求超时与服务未启动并对 3s 内同类错误去重防刷屏 |
| ⬜ | 2026-12-01 | 后端业务日志完整度增强：取消请求路径截断 + 补齐绑定/会话/图纸/校零/批次拦截日志 | `mes_web/ros_mes_hou/app/core/logging_setup.py`、`request_log.py`、`app/api/deps.py`、`endpoints/module.py`、`control.py`、`coordination.py`、`finetuning.py`、`app/ros/control_session.py`、`finetuning_batch.py`、`tests/test_logging_completeness.py` | ROS1 提交 `f1d2367`；与 ROS 版本无关，可直接移植：① `RouterFormatter` 取消 34 字符截断以完整打印 UUID 与 query；② 中间件补充操作员 `ContextVar`（不打 Token）；③ 逐台绑定、会话创建/续接/结束/失效、作业级图纸下发、保存/校零及批次拦截补齐结构化 `INFO/WARNING` 日志，同时保持高频轮询默认 `DEBUG` 降噪 |
| ⬜ | 2026-12-01 | 伸缩轴自适应看门狗总上限调整为 3 分钟（120s → 180s） | `mes_web/ros_mes_hou/app/ros/finetuning_batch.py`、`tests/test_finetuning_batch.py` | 工作区未提交（随本次提交入库）；`DEFAULT_MOTION_LIMITS["telescopic"].max_timeout = 180.0`，移植看门狗时直接按 180s 落库 |
| ⬜ | 2026-11-30 | **【大一练手待办】ROS2 数据库模型 V2.0 改造（含对齐 ROS1 新功能字段）** | 参考 `mes_web/ros_mes_hou/app/db/models.py` 与本目录 [ROS2 数据库设计评审](ROS2_数据库设计评审.md) | **代码暂未动**；等飞书《数据库设计 V2.0（统一 ID 命名版）》按评审修正定稿后：① 按 V2.0 下划线规范重写 `mes_web_ros2/ros_mes_hou/app/db/models.py`；② 补齐 5 张 MES 专用表并同步 ROS1 新功能字段（含 `Control_sessions.Bindings_json`、`Control_stop_holds.Scope` 支持 `module/arm/axis`、`Control_safety` 双行真机/模拟隔离、`Fine_tuning` 20 列、`Fine_tuning_batches` 进度 JSON）；③ 适配 `resolve_arm_from_unit_id()`、`resolve_module_seg()` 与 `Tasks.Status` 五态；④ 重跑 `dump_schema_md.py --write` 及全量单测 |
| ⬜ | 2026-11-30 | **【大一练手待办】编写 ROS2 专用自建库脚本（对应 ROS1 `sqlite_create.py`）** | 参考仓库根 `sqlite_create.py`（ROS1 版已于 2026-11-30 对齐 22 ORM 表 + `can_event_log`） | **代码暂未动**；新建 ROS2 专用建库脚本（如 `sqlite_create_v2.py` 指向 `ros_database_v2.db`，勿改动 ROS1 的 `sqlite_create.py`）：按 V2.0 定稿表结构建全量表（业务表 + 5 张 MES 专用表 + `Can_event_log`）、插入默认管理员与 V2.0 编号规则初始设备（`Module_id=0`、`Arm_id=21~25`、`Device_id` 1~15/31~35/36~40），并用隔离临时库跑 `tools/check_schema_drift.py` 验证零漂移 |

**登记模板**（新行照这个格式追加，不要另创列）：

```markdown
| ⬜ | YYYY-MM-DD | 功能一句话 | `mes_web/ros_mes_hou/app/...`、`mes_web/ros_mes_front/src/...` | 改哪里、为什么需要单独处理、依赖 ROS 侧还是 V2 库的什么 |
```

ROS1 提交号填在「二、已完成」对应的行里；若该功能已提交，也可在「移植要点」开头直接写 `ROS1 提交 abc1234`。

---

## 二、已完成（✅）

| 日期 | 功能 | ROS1 提交 | 说明 |
|---|---|---|---|
| 2026-11-24 | **前后端分线（`mes_web` / `mes_web_ros2`）** | 本次 | 整目录复制 186 文件；端口 8000/5173 → 8001/5174；独立库 `ros_database_v2.db`；`ROS_VERSION=2`；`vite.config.ts` 支持 `VITE_DEV_PORT` |
| 2026-11-24 | 数据库结构自动对齐 `ensure_schema()` | `d4d23f0` | 从 `models.py` 推导，两条线代码相同 |
| 2026-11-24 | 数据库表结构文档 + 防漂移测试 | `d4d23f0` | `docs/ROS_MES_数据库表结构.md` 已随目录复制 |
| 2026-11-24 | 测试环境与 `.env` 解耦 | 本次 | `config.py` 增 `_running_under_tests()`：测试期不读 `.env`，避免本机配置改变测试结论 |
| 2026-11-24 | `test_local_stop` 用例自包含 | 本次 | 补丁 `batch_manager.sessions`，不再依赖真实库文件存在 |
| 2026-11-24 | **飞书接入模块**（云文档读取 + 多维表格镜像同步 + 知识库整体导出） | 未提交（工作区） | `app/integrations/feishu/`（client/fields/docs/sync/cli）、`tools/feishu_oauth.py`、`tests/test_feishu_integration.py`、`docs/飞书接入权限自查.md`、`docs/lark-cli安装与授权.md` 全部同步，含 `cli.py` 的 `mirror` 子命令（ROS1 522 行 / ROS2 522 行）。与 ROS 版本无关，纯标准库，不涉及 `models.py`；ROS2 线 18/18 测试通过。**剩余**：`.env` 里填飞书凭据后实测真实调用。`tools/lark_mcp_bundle/` 为可选官方 MCP 配置，按需再复制 |
| 2026-11-24 | 飞书镜像库路径不再写死 ROS1 库名 | 未提交（工作区） | `app/integrations/feishu/sync.py` 的 `default_sqlite_path()`：原来兜底 `os.getcwd()/ros_database.db`，配置不可用时会静默写进 ROS1 的库。改为取不到 `DATABASE_URL` 就报错并提示用 `--db`。两条线同步改，`sync.py` 两边完全一致 |
| 2026-11-30 | 清理未启用的飞书接入模块 | 未提交（工作区） | 两条线同步移除 `app/integrations/`、`tools/feishu_oauth.py`、`tools/lark_mcp_bundle/`、`tests/test_feishu_integration.py`、`.env.example`、两份飞书文档及 ROS1 线 3 个废弃 `_selftest_*.py` |

---

## 二·五、已知问题（非本次引入）

| 问题 | 影响 | 现状 |
|---|---|---|
| `test_finetuning_record_semantics.test_snapshot_marks_uncertain_axis_as_unknown` 偶发失败 | 全量跑约 1/3~1/2 概率报 `KeyError: 'outcome'` | **分线前就存在**。已用 `git stash` 暂存本次全部改动、回到基线 `7f7fdde` 验证：4 次里失败 2 次。单文件跑 10 次全通过。根因是批次状态机依赖超时产生 `unknown` 结论，全量运行时受时序影响。与 ROS1/ROS2 分线无关，两条线都会出现 |

---

## 二·六、分线完整性审计（2026-11-24）

从零逐文件比对两条线，确认"是否真的完全分成两个版本"。结论：**代码、配置、数据库、端口、日志五个维度均已隔离**，审计中发现 5 处残留并已修复。

**比对口径**：`mes_web/` 与 `mes_web_ros2/` 全部 190 个文件逐个 MD5 比对，排除 `venv/ node_modules/ dist/ __pycache__/ logs/ uploads/` 与 `*.db *.pyc`。

| 维度 | ROS1 线 | ROS2 线 | 隔离方式 |
|---|---|---|---|
| 后端端口 | 8000 | 8001 | `.env` / 启动参数 |
| 前端端口 | 5173 | 5174 | `VITE_DEV_PORT` |
| 数据库 | 根 `ros_database.db` | 根 `ros_database_v2.db` | `config.py` 默认值 |
| ROS 脚本目录 | `robot_control_backend/scripts` | `ros2_robot_control_backend/scripts` | `ROS_SCRIPTS_DIR` |
| 协议 profile | `ros1`（`pkg/Msg`、`secs/nsecs`、启原生节点） | `ros2`（`pkg/msg/Msg`、`sec/nanosec`、不启原生节点） | `.env` 的 `ROS_VERSION` |
| 后端日志 | `mes_web/.../logs/` | `mes_web_ros2/.../logs/` | 各自 `BACKEND_ROOT` |
| 代码 | 互不 import | 互不 import | 物理复制，无 `sys.path` 跨线 |

**审计中发现并修复的残留**：

| # | 问题 | 风险 | 修复 |
|---|---|---|---|
| 1 | `feishu/cli.py` 等 4 个文件 ROS2 线是旧版本，缺 `mirror` 子命令 | ROS2 线功能不全 | 同步 `cli.py`（425→522 行）、`README.md`、`docs/飞书接入权限自查.md`、`docs/lark-cli安装与授权.md` |
| 2 | `sync.py` 兜底路径写死 `ros_database.db` | 配置异常时镜像表静默写进 **ROS1 的库** | 改为取不到 `DATABASE_URL` 即报错，并提示用 `--db` |
| 3 | `.gitignore` 只忽略 `mes_web/ros_mes_hou/logs/` | ROS2 线日志会被提交进仓库 | 改为 `mes_web*/ros_mes_hou/logs/`，并清掉分线时带过来的旧日志 |
| 4 | 7 个文件的注释/文档字符串写死 `mes_web/...` 路径 | 在 ROS2 线照抄命令会跑到 ROS1 目录 | 改为 `mes_web_ros2/...`（`cli.py`、`feishu_oauth.py`、`dump_schema_md.py`、`.env.example`、`ros2_contract/__init__.py`、`test_coordination_payload.py`、`test_db_schema_doc_in_sync.py`） |
| 5 | 6 份文档里的可执行命令写死 ROS1 路径；前端标题两线相同 | 照抄命令会跑错目录；两个标签页分不清 | 文档路径改为本线；ROS2 线 `index.html` 标题加「（ROS2 线）」 |

**验证结果**：两条线全量测试各 331/331 `OK`；两条线各自启动正常，横幅分别打印 `ROS_VERSION=1 / ros_database.db` 与 `ROS_VERSION=2 / ros_database_v2.db`，日志文件各写各的目录。

**保留的差异（有意为之，不是遗漏）**：

| 项目 | 说明 |
|---|---|
| `_selftest_docs.py`、`_selftest_feishu.py`、`_selftest_mirror.py` | 只在 ROS1 线，已废弃，验证逻辑并入 `tests/`，不复制 |
| `docs/ROS2_移植清单.md`、`docs/ROS2_数据库设计评审.md` | 只在 ROS2 线，是本线专属文档 |
| `ros_mes_hou/.env` | 只在 ROS2 线入库前存在于工作区（`.gitignore` 已忽略 `.env`） |
| `app/uploads/` 下的头像与图纸 | 未复制，属运行期用户数据；ROS2 线从空开始 |
| 改动记录里的历史条目 | 分线前的记录整份复制，路径按当时 ROS1 线位置写，保留存史 |
| 20 处内容差异 | 全部是端口、库名、脚本目录、profile、日志标题、V2 护栏、路径指向，无未预期的逻辑分叉 |

---

## 三、建立分线时的既有差异（➖ / ⚠️）

这些不是"ROS1 新增"，而是**分线当时两条线的固有差异**，ROS2 线需要单独处理。

### 3.1 已有实现，无需移植

| 项目 | 状态 | 说明 |
|---|---|---|
| ROS 版本抽象层 | ✅ | `app/ros/profile.py` 已支持 `ROS_VERSION=1/2` |
| ROS2 消息契约模块 | ✅ | `app/ros2_contract/`（670 行），离线可用，不依赖 ROS |
| rosbridge 传输层 | ✅ | ROS1/ROS2 共用 `app/ros/rosbridge.py`，差异在 profile |
| 前端页面与业务逻辑 | ✅ | 完全不感知 ROS 版本，无需移植 |

### 3.2 需要 ROS2 线单独处理

| 项目 | 状态 | 阻塞原因 |
|---|---|---|
| **V2 数据库模型** | ⚠️ | `models.py` 仍是 V1 结构；V2 设计 CSV 有 7 处硬错误待 ROS 方修正，见 [ROS2 数据库设计评审](ROS2_数据库设计评审.md) |
| **编号语义适配** | ⚠️ | `resolve_arm_from_unit_id()` 目前只认 `1~5` 和 `32/64/96/128/160`；V2 用 `Arm_id=21~25`、`Unit_id` 变自增主键，需改函数体 |
| **`resolve_module_seg()`** | ⚠️ | V1 读 `ROS_MODULE_SEG_MAP`（业务号→SEG）；V2 下 `Module_id` 本身就是 SEG，映射逻辑要改 |
| **5 张 MES 专用表** | ⚠️ | `control_safety`、`control_sessions`、`control_stop_holds`、`fine_tuning_batches`、`ros_debug_settings` 在 V2 设计 CSV 中缺失，需确认是否补进 V2 库 |
| **`Fine_tuning` 9 个字段** | ⚠️ | V2 CSV 只有 11 列，缺 `requested_delta`/`observed_position`/`observed_delta`/`deviation`/`position_error`/`outcome`/`outcome_by`/`outcome_at`/`module_address`，微调偏差分析会失效 |
| **`Tasks_tracing.operate_type`** | ⚠️ | V2 只定义 `0启动/1暂停/2恢复`，缺 `3结束/4编辑/5调度入流水线/6删除` |
| **`Tasks.Status` 语义** | ⚠️ | V1 四态（0就绪/1运行中/2已暂停/3已结束）→ V2 五态（0待分配/1已分配/2进行中/3已完成/4已暂停），前端状态映射需重写 |
| **V2 库防误对齐** | ⚠️ | `ensure_schema()` 会把库对齐到 `models.py`（V1 结构）。`models_v2.py` 落地前，`DATABASE_URL` 指向 `ros_database_v2.db` 有风险，需加 `SCHEMA_VERSION` 保护 |
| **ROS 侧 13 个节点** | ⚠️ | 属 ROS 团队范围。ROS1 有 18 个节点，ROS2 只有 8 个（launch 里仅 3 个）：`control_node`、`rotation_node`、`swing_node`、`telescopic_node`、`module_confirme_node`、`sensor_control_node`、`softstop_node`、`axis_status_aggregator`、`imu_average_calculator_node`、`web_data_node`、`zlg_bus`、`tuo_luo_yi`、`rosbridge_wrapper` |

---

## 四、移植时的检查步骤

每条功能移植后，至少过一遍：

1. **后端测试**：`cd mes_web_ros2/ros_mes_hou && python -m unittest discover -s tests`
2. **前端测试**：`cd mes_web_ros2/ros_mes_front && npm run test:finetuning && npm run test:drawing`
3. **类型检查**：`npm run build`
4. **双版本 profile**：确认 `ROS_VERSION=1` 和 `2` 都能加载（ROS1 线的 `test_ros_factory.py` 可参照）
5. **库结构**：`python tools/check_schema_drift.py` 确认无意外差异

---

## 五、清单本身的同步

本清单是**手动维护**的，没有自动化校验。为防止遗漏，登记义务写在三个入口：

- 仓库级 [`../AGENTS.md`](../AGENTS.md)「改完必须做的两件事」——AI/新人进仓库最先读到的位置。
- ROS1 线 [`../../mes_web/AGENTS.md`](../../mes_web/AGENTS.md)「与 ROS2 线的关系」一节。
- 本目录 [`../AGENTS.md`](../AGENTS.md)「文档维护」一节。

建议在 ROS1 线提交时，commit message 末尾加 `[需移植ROS2]` 标记，方便 `git log --grep` 检索。

```bash
# 查所有需要移植的提交
git log --grep="\[需移植ROS2\]" --oneline
```
