# ROS_MES 前后端改动记录（交接日志）

> 参照 ROS 侧的记录方式：**边改边记录，一事一条**，状态标注、未定事项打 `???`、详情交叉引用到对应文档，便于随时交接。
>
> **记录规则：**
> - 每次改动前后端代码/文档，在本文件新增一条（新日期写在最上面）
> - 状态标注：（已完成）/（进行中）/（未做）/（暂缓，写明理由）
> - 未定事项、待确认事项用 `???` 开头
> - 具体内容不在这里展开的，注明"见《文档名》章节"
> - 涉及 robot_control_backend（队友侧）的条目只作背景记录，不由本侧修改

> **本文件的历史条目**：分线（2026-11-24）之前的记录是从 ROS1 线整份复制过来的，其中的 `mes_web/...` 路径指的是**当时的 ROS1 线位置**，保留原样以存史，不要按它去找本线文件。分线之后的条目才描述本线。

---

## 2026-12-19（ROS2 微调压力来源与无回传保存，软件侧已完成）

- 个人中心 → 调试设置 → 压力传感器反馈，新增未接入、模拟、真实三档。配置对当前服务生效，切换后重新确认机械臂。未接入和模拟允许无登记保存，分别显示空值与标明模拟的 0.5 N，均不用于判断吸附。控制、急停与真实失压处理沿用原逻辑。
- 修复微调页用旧字段查找 V2 传感器的问题。真实档按当前 SEG 和臂核对 `Device_id` 31～35。登记有效但无回传时可保存三轴，压力为空。登记缺失或查询失败时禁用保存，显示一条可重试的页内提示。接口校验在校零前完成。页面打开后若登记被移除，保存时回到同一条提示，重查不会自动触发保存或校零。见[接口字段 §2.6](ROS_MES_前后端接口字段文档.md)。
- 经审核，`Ros_debug_settings.Config_json` 增加 `pressure_mode`，`Fine_tuning_config.Sensor_id` 允许为空。同步 ORM、启动对齐、独立建库脚本和[数据库表结构](ROS_MES_数据库表结构.md)。本机 V2 库仅放宽该外键的非空限制，核对迁移前后用户、设置、行数、索引和外键一致。隔离测试另覆盖已有快照、自增编号与重复执行。
- 前端全量 293 项、后端 472 项及 927 个子用例通过，前端类型检查及构建通过。隔离浏览器验证无登记时模拟和未接入均可绑定并保存。隔离 API 验证真实档未登记或错臂返回 422，登记后无回传保存为 `waiting` 和空值。本机正常服务核实调试页保留真实档、5 台臂登记可查，未向设备下发命令。
- ??? 现场未验 ROS2 网关、CAN 和真机回传。核对 `SensorCmd` 与网关登记类型、无样本及真实零值，再分臂验证读数和失压告警。见[后端与 ROS 对接清单](后端与ROS接口对接状态清单.md)。涉及传感器的其余工作保留在[移植清单](ROS2_移植清单.md)。

---

## 2026-12-15（批次整改：坐标范围校验、start_server 精简、前端端口回 5173、deploy 适用范围说明，已完成）

本批是「七个问题逐个讨论」后用户逐项拍板的改动，只包含他批准的部分；端口 PR #68 经他复核后**保留**。

- **坐标范围校验（A′）**：`ros_mes_hou/app/api/endpoints/module.py` 在 `int()` 转换后增加 `0 <= x,y <= 8` 检查，越界返回 422（`x/y 坐标必须在 0~8 之间（0 表示无网格坐标）`）。**0 是合法值**——侧栏/已登记坐标入口与 SEG 0 模块都用 0 表示无网格坐标，因此不做 1~8 的严格限制；校验在 `resolve_module_seg()` 与任何下发之前。`tests/test_module_confirm_dispatch.py` 新增 2 个用例：越界（x=-1、y=9）必须 422 且零下发；(0,0) 与 (8,8) 正常放行。
- **start_server.py 精简（G2）**：删除 ROS1 时代针对 Python 3.8 / 旧 OpenSSL 的约 90 行 cryptography 兼容补丁（本线 `requirements.txt` 已固定 cryptography 48.0.0、pydantic 2.x，不存在该场景），只保留 `uvicorn.run("app.main:app", host="0.0.0.0", port=8000)`，95 行 → 13 行；启动方式与端口不变。
- **前端开发端口回 5173**（用户「跟 ROS1 的一致」）：`.env.development` `VITE_DEV_PORT=5174` → `5173`，`vite.config.ts` 端口兜底同步；`app/main.py` CORS 注释、前端 3 个测试文件里伪 `window.location.host` 的 5174 一并改为 5173（仅测试夹具，不影响断言语义）。
- **deploy 适用范围说明（F1）**：`deploy/README_DEPLOY.md` 顶部注明本目录脚本与配置只适用于已停用的 ROS1 线，ROS2 暂按 README 手工启动，ROS2 版部署脚本另立任务。
- 文档同步：根 `README.md`、根 `AGENTS.md`、`mes_web_ros2/AGENTS.md`、接口字段文档 §1 端口、移植清单分线审计表的 2026-12-15 标注。
- 验证：后端 `python -m unittest discover -s tests` **454 项全部通过**（Python 3.12.7，含新增 2 例；Python 3.11 下 `tests/test_finetuning_batch.py:605` 的 f-string 语法本就不可导入，与本次无关，环境须用 3.12）；前端 `node --test tests/*.test.mjs` **279/279 通过**；`npm run build` 0 错误（仅大分块提示）；`start_server.py` 通过 `py_compile`；`tools/check_docs.py --worktree` 0 错误 1 提醒；`git diff --check` 通过。未起真实服务、ROS 或真机。
- ??? 未做、待办：压力传感器 `sensor_control_node`(21~25) 与 `hardware_node`(31~40) 口径不一致——先真机确认日志（R2）再交 ROS 团队（R1），MES 侧不改；`check_schema_drift.py` 只读补比索引/外键（E2）；ROS2 部署脚本（F2）；`mes_web/`（停用线）入口文档仍写「ROS2 后端 8001 / 前端 5174」。

---

## 2026-12-15（ROS2 后端端口统一回 8000，ROS1 线停用，已完成）

- 背景：用户 2026-12-15 拍板 ROS1 线本次测试后停用、后续只用 ROS2，两线并存才需要的 8001 分工因此取消（ROS2 启动时 ROS1 后端与 ROS 端均已关闭）。
- 代码/配置：`ros_mes_front/.env.development` 的 `VITE_API_TARGET` 由 `http://127.0.0.1:8001` 改为 `http://127.0.0.1:8000`（连带改说明注释）；`ros_mes_front/vite.config.ts` 代理兜底 `8001` → `8000`（端口兜底仍 5174）。`start_server.py` 本来就是 8000，未改；前端开发端口 `VITE_DEV_PORT=5174` 未改。
- 文档：根 `README.md`（目录表、端口表、ROS2 启动段、并行说明）、根 `AGENTS.md`（定位表、默认线由 ROS1 改为 ROS2、端口注意）、`mes_web_ros2/AGENTS.md`（端口表、启动命令、并行注意）、[接口字段文档](ROS_MES_前后端接口字段文档.md) §1 端口与 `VITE_API_TARGET`、[移植清单](ROS2_移植清单.md) 分线审计表加 2026-12-15 标注。
- 验证：`node --test tests/*.test.mjs` 279/279 通过；`npm run build`（两份 `vue-tsc` + Vite）0 错误，仅大分块提示；`tools/check_docs.py --worktree` 0 错误 1 提醒（仅提示 `.env.development` 需自行核对验收证据，即本条）。未起真实服务、ROS 或真机。
- ??? 未动、待用户定：`mes_web/`（ROS1 停用线）入口文档里仍写「ROS2 后端 8001」；`deploy/` 的启动脚本/部署指南仍指向 `mes_web/` 且写 5173/8000；ROS2 `start_server.py` 上半段老 Python 3.8 cryptography 补丁是否删除。

---

## 2026-12-15（文档与代码一致性同步：按基线 `f0fb452` 全量核查修复 63 处，已完成，文档为主）

- 基线 `origin/main` `2a35d30`（含 #64/#65/#66）。逐条对照源码核对后修复 13 个文件，均为**文档口径纠错**，不改接口、字段、数据库结构与运行行为。
- 根 [README](../../README.md)：ROS2 后端节点数与旧 XML launch 说明、补齐 `sqlite_create_ros2.py` 与 `sqlite_create.py`（23 表）职责、两条线 rosbridge 9010 冲突注意、`[需移植ROS2]` 标记与根 `AGENTS.md` 对齐、`.env` 未入库须设 `ROS_VERSION=2`、ROS2 启动顺序（venv → 建库 → `--port 8001` → 前端 5174）。根 [AGENTS.md](../../AGENTS.md)：9010 端口冲突与并行注意事项。
- [ROS2 入口](../AGENTS.md)：`ROS_MODULE_SEG_MAP` 行改为运行时 SEG 语义（代码默认 `{"17": 0}` 仅兼容/ACK/mock 使用）、库路径与端口真实来源、建库守卫与 23 表自检口径、**新增《数据库表结构》与 `sqlite_create_ros2.py` 建库结果的索引/外键差异提示**、两线 rosbridge 默认端口说明。
- [设计文档](../../docs/ROS2_设计文档.md)：ROS1 发行版本、逐表主键/时间字段、launch 15 节点映射表（含 `sensor_control_node` 21~25 与 `hardware_node` 31~40 不一致标注）、§3.2 节点数、`hardware_node`/`feedback_node` 分工、`module_confirme_node` 两阶段简化、话题与 V2 话题来源、`{"file_path": ...}` JSON、§5.2/§7/§9.2/§9.3 编号与主键、§8 逐线限位表、§10 启动命令与模块确认注意、§11 `DB_PATH`、§12 `CAN_HOME_SUPPORTED`。
- [接口字段文档](ROS_MES_前后端接口字段文档.md)：ROS2 端口与 `DATABASE_URL`/`ROS_VERSION` 默认值、`x/y` 后端不校验 1~8、`module_id` ROS2 必填 `0~14` 与 `resolve_module_seg`、模块确认示例编号、微调 `dispatch` 的 `request_id`/`ack`/`confirmed`/`confirmation_status` 语义与 `FineTuningResponse` 新增字段、`unit_id` 21~25 映射、§3.1 反馈话题 13→14、**新增 §3.3 `/control/can_status/ws`**、§4 `ROS_MODULE_SEG_MAP` 仅 ROS1 兼容、接口 10/11 真实与模拟实现、接口 13i/13j、§11 认证矩阵补 CAN 与急停解除/清锁端点、`ros2_contract` 已部分接入运行路径。
- [对接状态清单](后端与ROS接口对接状态清单.md)：§2 新增 CAN 状态接口行并修正串口测试/实时硬件现状、§3 话题数 14、`sent`/`confirmed` 语义、图纸要求值的 `DB_PATH` 逐线说明、`deploy/config/rob_arm.env` 配置差异改为 `DB_PATH` 而非已消除的话题前缀、§7.7 标题与接入现状（失压解析/局部停 SEG/压力寻址已接入）。
- [移植清单](ROS2_移植清单.md)：ROS 侧节点由「13 个/ROS2 只有 8 个」改为实测 15 个业务节点及已知缺口；CAN 前端待办已完成的表述对齐。
- [命名规范](ROS_MES_前后端命名规范.md)：坐标编码按 ROS2 SEG 语义拆开、`data_type` 枚举补全 5 类轴事件与 `can_fault`、`Works` V2 无 `Device_id` 列、V2 表名/列名「首词大写+下划线」口径（原 snake_case 示例与 V2 库不符）与速查卡同步。
- [设备告警设计](设备告警事件前端可见化设计.md)：状态改为已实施并标注历史核查表；`vacuum_loss_event` 的 `device_id` 由 21~25 更正为 31~35（`arm_of()` 映射 `Arm_id` 21~25）。
- [数据库设计评审](ROS2_数据库设计评审.md)：补「历史评审」标记与现行状态入口，§十 三条已被取代的决定标注作废。
- [数据库表结构](ROS_MES_数据库表结构.md)：由 `models.py` 注释修正后重新生成（`Invalid_reason` 补 `corrupted_bindings`、`Control_stop_holds.Device_id` 臂号为 1~5、`State` 为 `requested/sent/unknown` + 以 `Cleared_time` 判解除）。`models.py` 仅改这 3 行注释，**无字段、类型、约束或行为变更**，生成结果与 `dump_schema_md.py` 逐行一致。
- 验证：`python tools/check_docs.py --worktree` 0 错误 1 提醒（`models.py` 变更需复核验收证据，见本条目）；`git diff --check` 通过；`dump_schema_md.py` 输出与文档逐行比对 0 差异。
- ??? 本次**未改**、但仍与代码不符的项，已交维护方定夺：`ros_mes_hou/start_server.py` 仍硬编码 `port=8000`；`module.py` 未校验 `x/y` 1~8 范围；`sensor_control_node` 发 21~25 与 `hardware_node` 期望 31~40 不一致；`Drawings` 缺 ORM 复合外键 `fk_drawing_latest_version`；`check_schema_drift.py` 只比列不比索引/外键；`deploy/config/rob_arm.env` 的 `DB_PATH` 仍是 ROS1 库名。文档只如实描述现状，未按缺陷改写口径。
- ??? 未接真实 ROS2 节点、rosbridge 或真机；本次无代码行为变更，不需要真机复验。

---

## 2026-12-15（PR #66 汇合 #65 后的整合验证，前端已完成，未合并）

- 汇合基线 `main` `69c7fff`（含 #64 后端与 #65 微调前端）。`src/utils/request.ts` 两侧改动合成一份：保留 #65 的登录代次 `epochs`/`stale()` 判定与 `useUserStore().clearUser()` 统一清理，同时保留 #66 的 `_authToken` 发出快照、401 令牌比对（已登录但未带认证的白名单请求收到 401 只拒绝请求、不注销当前会话）、主动取消静默放行、`suppressErrorMessage` 与数组型 422 `detail` 格式化展示。
- `tests/drawing-preview.test.mjs` 的 `createRequestHarness` 补 `@/stores/user` 替身（令牌跟随 localStorage、`loginEpoch` 固定、`clearUser` 清三项本地存储），断言未改。
- 离线验证：`node --test tests/*.test.mjs` 279/279 通过（#65 的 268 项 + #66 的 11 项），`npm run build`（两份 `vue-tsc` + Vite）0 错误，`tools/check_docs.py` 0 错误。未接真实服务、ROS 或真机。

---

## 2026-12-15（PR #65 登录身份变更后的工作台隔离，前端已完成，未合并）

- 复核基线 `9e9ca8c`。新登录、显式退出和当前 401 统一清理工作流与快照，隔离旧组件、旧请求及跨标签身份变化。用户管理先核对管理员权限，资料失败可重试，不加载未授权列表。见[接口说明 §2.8、§9.1](ROS_MES_前后端接口字段文档.md)和[移植清单](ROS2_移植清单.md)。
- 仅用本次登录的内存进度或本账号在当前标签页登记的快照核对会话。首次绑定快照用 null 避免误判为旧版累计。无新增接口、持久化数据字段或 ROS 契约变更。
- 离线微调 251/251、图纸 12/12、设备任务 5/5，两个 vue-tsc 和 Vite 通过，有大分块提示。Chrome 使用拦截请求和替身 WS 验证 500、断网、401、显式退出、直接登录、跨标签登录、同账号返回及保持开关。B 无旧绑定，未发 A 的恢复请求。
- ??? 后端会话归属与真实多账号鉴权待独立验证。#66 汇合时保留请求发出前身份检查、登录代次与旧令牌过滤、当前 401 清理和预览错误处理。未接真实服务或硬件。

## 2026-12-14（PR #65 合入 #64 基线后复核，软件已完成，未合并）

- 合入 main `308fd388`，保留两侧登记。会话卡片直接恢复与绑定互斥，连接切换释放旧操作，旧登录的带令牌请求迟到 401 不再清除新登录。同步[接口说明](ROS_MES_前后端接口字段文档.md)、[反馈边界](后端与ROS接口对接状态清单.md)和[移植清单](ROS2_移植清单.md)。
- 离线真实组件脚本覆盖 03 恢复中卸载、无坐标 0/14 与网格 3 混绑、同臂 21 不连续行号、完成 +20° 后未完成轴再移动 +2°，累计 +20°、实测 +22°。Chrome 离线拦截全部请求，模拟绑定进入 02/03 后刷新均回 01，旧 02 地址也回 01。
- 锁文件安装后微调 247/247、图纸 12/12、设备任务 5/5，两份 vue-tsc 和 Vite 通过，有大分块提示。
- ??? 未接真实认证、ROS、硬件或生产服务。#66 合入时需复验共享 request.ts 的登录清理与预览请求。

---

## 2026-12-14（PR #65 复核修复：退出/401 防卸载回写、`/resume` 并发代次、卸载异步守卫、关保持 F5 语义与 V2 测试替身对齐，已完成，未合并）

- **基线与边界**：基于 `feat/ros2-frontend-workbench-port`（`9c3902fe`）完成 GPT 复核定位的 4 项 P1 并发/生命周期缺陷与 1 项 P2 测试替身对齐；仅改动 `mes_web_ros2/ros_mes_front/` 与本线两份文档（[移植清单](ROS2_移植清单.md)与本记录），未触碰 `mes_web/`、ROS2 后端 `ros_mes_hou/`、ROS 侧包或任何数据库/配置文件，无新增接口或数据库字段。
- **1. [P1] 退出登录 / 401 防卸载与异步回写**：在 `stores/fineTuningSession.ts` 新增登录周期代次 `authEpoch`、`clearForLogout()` 及导出助手 `clearFineTuningSessionForLogout()`，为 `saveSnapshot`/`upsertTabWorkflow`/`updateTabStep`/`updateTabStep2`/`finishTabStep2Dispatch`/`saveTabFineTuningSnapshot` 增加 `expectedEpoch` 校验；`MainPage.vue` 的 `handleLogout()` 与 `utils/request.ts` 的 401/缺令牌路径在路由跳 `/login` 前先递增 `authEpoch` 并清空 `tabWorkflow` 与 `sessionStorage` 快照；`ModuleManagement.vue` 与 `FineTuningPage.vue` 在卸载及全部异步回调前核对 `authEpoch`，严禁注销/401 后回写进度或快照。
- **2. [P1] `/resume` 迟到响应不覆盖新绑定会话**：`ModuleManagement.vue` 在首次需要恢复校验的 `loadInitialData()` 阶段于首个 `await` 前即置位 `sessionVerifyBusy`，模板同步禁用绑定按钮、臂卡片、步骤条与下一步按钮，`handleBindSingleArm()` 入口显式拦截 `sessionVerifyBusy || sessionVerifyError`；引入递增 `sessionOpSeq` 与 `initLoadSeq`，`verifyAndRestoreSession()` 与 `handleBindSingleArm()`/`handleResumeSessionDirect()`/`handleCloseSession()`/`handleConnectionChanged()` 在所有 `await` 后及异常分支严格比对代次与序号，丢弃迟到成功或报错响应。
- **3. [P1] 离页卸载后阻断迟到定时器/WS/路由与重复下发**：`ModuleManagement.vue` 与 `FineTuningPage.vue` 统一维护 `isComponentUnmounted`、`mountedAuthEpoch` 与请求/配置代次；卸载后迟到的 `/resume` 绝不再启 `step2TickTimer`、开 WS 或触发 `router.replace`；`FineTuningPage.vue` 的 `confirmAdjustments()` 在提交前即以同一 `request_id` 写入活动档案与 `tabWorkflow` 实现同标签页返回轮询交接（不重复下发），卸载或代次失效后迟到返回立即中止且绝不再启 `batchTimer`、建 WS 或写回已清空 store。
- **4. [P1] 关闭「会话保持」后 F5 冷刷新回归干净初始态**：明确区分同标签页内存交接（`tabWorkflow`）与冷刷新（全新 Pinia）；关闭会话保持时 `ModuleManagement.vue` 不向 URL 写 `step`/`session`（并清理残留 query），`FineTuningPage.vue` 退出步骤条也不拼写 `step`/`session`；冷刷新即使保留原 URL（如 `?step=2&session=...` 或 `/FineTuningPage?module_id=0&session=...&from_workbench=1`）在关保持时一律回到干净步骤 01，开启保持时正常恢复 02/03，并保留显式独立活动批次入口（如 `?batch_id=...` 或无 `session`/`from_workbench` 的直接模块入口）。
- **5. [P2] 测试替身对齐 ROS2 V2 实际语义**：`tests/finetuning-debug.test.mjs` 默认夹具改用非连续行主键（`Unit_id: 101/105`）、臂号 `Arm_id: 21~25` 与失压/压力传感器 `31~35`（清除 ROS1 `32/64` 单位编号残留）；`tests/workbench-nav-restore.test.mjs` 对齐后端 `control_session.py:329-348` 的「最后追加模块作为顶层主模块」规则（`0 -> 3 -> 14` 主模块依次更新为 `14`，`bindings` 保持 `[0, 3, 14]`）。
- **离线验证结果**（隔离单测与模拟替身，未接真实 ROS2 / 真机）：
  - `npm run test:finetuning`：242/242 通过（含 `control-auth.test.mjs` 401 清理回归与 `workbench-nav-restore.test.mjs` 新增 10 项针对 P1-1~P1-4、P2-5 回归用例）。
  - `npm run test:drawing`：12/12 通过；`npm run test:device-task`：5/5 通过（前端全量 10 份测试共 259/259 通过）。
  - `npm run build`：`vue-tsc --noEmit -p tsconfig.app.json` 与 `tsconfig.node.json` 均 0 错误，`vite build` 成功（2355 modules）。
  - `python tools/check_docs.py --worktree` 与 `--base origin/main --head HEAD` 0 错误、`git diff --check` 通过。
- **??? 待验边界**：未接入真实 ROS2 / `rosbridge` / 物理设备现场验证；PR #65 仅推送更新不合并，待复核。

---

## 2026-12-14（ROS2 前端移植：微调总量累计、同轴实时位置同步、离页自动恢复与无网格坐标模块入口，已完成，未合并）

- **基线与边界**：基于含 PR #63 的 `origin/main`（`8a73264`）在独立分支 `feat/ros2-frontend-workbench-port` 完成纯前端移植与适配，仅修改 `mes_web_ros2/ros_mes_front/` 与本线两份文档（[移植清单](ROS2_移植清单.md)与本记录）；未触碰 `mes_web/`、ROS2 后端 `ros_mes_hou/`、ROS 侧包及任何 `.db`/`.env` 文件，无新增后端接口字段或数据库表/字段（`tuningTotals` `schemaVersion: 2` 仅浏览器会话缓存）。完整保留 ROS2 V2 适配（`SEG 0~14` 防假值、`Unit_id`/`Arm_id (21~25)` 区分、失压 `31~35` 归属、CAN 鉴权 WS、无 `/module/seg_map`、后端 ISO 8601 `started_at` 兼容与 `vue-tsc` 零错误）。
- **1. 微调总量累计升级（对照 ROS1 `4c4274118f58415b69dac84aec0929b81c3f3a83`）**：新增 `src/api/tuningTotals.ts`，更新 `FineTuningPage.vue` 与 `ModuleManagement.vue`；`recordTuningTotals()` 严格按 `step.status === 'completed' && step.outcome !== 'no_motion'` 逐轴累计，浏览器会话账本使用 `schemaVersion: 2` 与 `moduleId:seg:unitId` 键（含 `SEG 0` 与 V2 `Arm_id 21~25`），支持跨模块及多臂往返、重下图纸 `excludedBatchIds` 排除旧批次、中断半路失败轴撤销「未动」不虚加及调试实测固定原点证据链。
- **2. 微调进度条同轴实时位置同步（对照 ROS1 `1f559e212838a59ddd9e33231235eee058e05ba9`）**：更新 `FineTuningPage.vue` 的 `batchPositionFeedback`、`applyAxisPositionFeedback()`、`batchAxisMatches()`、`stepProgressInfo()` 与 `batchSteps`，严格核对批次、SEG（含 0）、V2 臂号与轴归属及坐标系方向，两处 `started_at` 均沿用 ROS2 `parseStepStartedAtSeconds()` 兼容 ISO 8601 字符串，保留每秒批次轮询、等待起步、实时过期回退与待核实历史采样。
- **3. 联调与微调离页自动恢复原步骤（对照 ROS1 `d82fe4e4557fa20eed41960df8a48613028863ff` / PR #44）**：更新 `stores/fineTuningSession.ts`、`ModuleManagement.vue`、`FineTuningPage.vue`、`MainPage.vue` 与 `FineTuningSessionSettings.vue`；落地同标签页内存 `tabWorkflow`（不套 `<keep-alive>`，F5 会话保持保持默认关闭），切侧边栏/浏览器后退返回先调 `POST /control/session/{id}/resume` 核对并按步骤自动恢复 02（含选图、四态下发、在途防重复与 `step2Baselines` 重置 `stableSince`）或 03（保留微调总量与实测总量），网络异常保留现场并支持重试核对，同 `revision` 事件不误清、`superseded` 清理旧孤儿快照且不跨会话迁移累计。
- **4. 无网格坐标 / 矩阵外模块可见入口**：复核发现 `ModuleManagement.vue` 原 `loadInitialData()` 按 `gridCoords()` 过滤掉了无网格坐标模块（例如 `sqlite_create_ros2.py` 默认建库种子 `Module_id=0, Module_address='0'`）且 8×8 矩阵无法直选 `9~15` 坐标模块。现已保留全部未删模块，在左侧模块卡片下方新增「无网格坐标 / 矩阵外模块」可见入口并支持无网格模块自动默认选中、手动切换、绑定提交（无网格坐标传 `x: 0, y: 0` 与真实 `module_id` 对齐当前后端 `POST /module/` 的 `x/y` 必填整数校验；矩阵外 `9~15` 保留真实坐标）及同标签页离页恢复。
- **离线验证结果**（均使用模拟消息与隔离测试替身，未连接真实 ROS2 / `rosbridge` / 真机设备）：
  - `npm run test:finetuning`：231/231 通过（8 个文件，含新增 `tests/workbench-nav-restore.test.mjs` 与扩充后的 `finetuning-debug.test.mjs`、`can-and-overlimit.test.mjs`，已挂入 `package.json`）。
  - `npm run test:drawing`：12/12 通过；`npm run test:device-task`：5/5 通过（前端全量 10 份测试共 248/248 通过）。
  - `npm run build`：`vue-tsc --noEmit -p tsconfig.app.json`、`vue-tsc --noEmit -p tsconfig.node.json` 均 0 错误，`vite build` 通过（2355 modules）。
  - 文档与卫生：`python tools/check_docs.py` 与 `python tools/check_docs.py --worktree` 0 错误、`git diff --check` 通过。
- **??? 待验与契约备注**：未接入真实 ROS2 节点、硬件或真机现场联调；另备注后端 `POST /module/` 当前仍强制要求 `x`/`y` 非空整数，前端对无网格坐标模块按 `x=0, y=0` + 显式 `module_id` 兼容提交（已与后端 `module.py` / `control_session.py` 核对），后续如后端放宽无坐标模块 `x`/`y` 可空可再同步精简。

## 2026-12-14（ROS2 图纸管理 3D 离线预览前端移植、10.0 cm 零位网格校准及 PR #66 复核修复，已完成，未合并）

- 基线 `origin/main` `308fd388a36755b467f150131772078609470905`（独立分支 `feat/ros2-frontend-3d-preview`，PR #66 待复核，不合并）。来源为 ROS1 `a7f230af0b15328ac51d5c4ad376f2179d432c28`（PR #54），接口契约与几何参数严格对齐 ROS2 后端 PR #64（已合入主线）。本次未触碰 `mes_web/`、`mes_web_ros2/ros_mes_hou/`、ROS 侧目录、任何 `.db`/`.env` 以及并行移植中的 `FineTuningPage.vue`、`ModuleManagement.vue`、`MainPage.vue`、`stores/fineTuningSession.ts`。
- **契约与界面移植**：
  - `src/api/types.ts`、`src/api/rosApi.ts` 与 `src/utils/request.ts`：新增 `DrawingPreview3D` 系列类型与 `getDrawingPreview3DApi(drawingId, { signal })`（调用 `GET /api/drawing/{drawing_id}/preview-3d`，走 Bearer 鉴权，无请求体、无写入，并启用 `suppressErrorMessage: true` 由弹窗统一展示错误）。`utils/request.ts` 记录发出时 `_authToken` 快照：收到 401 仅在请求令牌与当前活跃 `localStorage.token` 一致（或当前无新令牌）时才清理登录态并跳登录，防止旧请求迟到 401 注销新会话；主动取消（`ERR_CANCELED`/`CanceledError`/`AbortError`）静默放行；非静默接口收到数组型 422 `detail` 格式化为可读文本，不弹空提示。
  - `src/components/Main/DrawingManage/DrawingManage.vue`：操作列放宽至 `348px` 并异步懒加载 `Drawing3DPreviewDialog.vue`（「3D 预览」按钮）。
  - `Drawing3DPreviewDialog.vue`、`drawingPreviewHelper.ts`、`drawingPreviewScene.ts`、`drawingPreview.css`：纯只读离线仿真预演（不引入 `rosbridge`、不下发任何指令，顶部固定离线仿真提示）；关闭、卸载、切换图纸或重试时通过 `AbortController.abort()` 取消旧请求并静默忽略取消错误；统一使用 `module_id + arm_index`（`M{module_id}-{arm_index}`）作为渲染与姿态键，避免跨格重复 `unit_id`（`32/64/96/128/160`）冲突；界面显式区分逻辑网格编号（首格 `17` 非硬件 SEG `0~14`）与 ROS2 臂序号对应关系（`arm_index 1~5` → ROS2 臂 `21~25`）；兼容 `no_material`/`unreachable` 的 `null` 目标与三轴角；手动调参支持 ROS2 摆动范围 `-swing_max_deg ~ +swing_max_deg`（`±20°`）；`formatPreviewError()` 统一解析字符串及 FastAPI 422 数组型 `detail` 报错，不与全局拦截器重复提示。
- **本地网格与 ROS2 `10.0 cm` 零位/极限行程无穿模校准**：
  - 移植 `public/sim/arm_meshes.json` 至 `mes_web_ros2/ros_mes_front/public/sim/arm_meshes.json`，安装 `three@^0.187.0` 与 `@types/three@^0.187.0` 并更新 `package-lock.json`。
  - 实测解包原 CAD 网格发现：`3_Link` 原杆顶 `11.98 cm`（加 `0.5 cm` 垫片为 `12.48 cm`，相对 ROS2 `10.0 cm` 零位差 `-2.48 cm`），`2_Link` 外套筒顶高达 `11.48 cm`，且固定杆长在短行程 `J3=-20 mm` 时杆底会落入 `1_Link` 肩部（原初版复核检出 `1_Link`/`3_Link` 最多 128 对三角形相交）。
  - `drawingPreviewArm.ts` 改为按 `module_spec` 极限下限（`8.0 cm`）自适应等比缩放底座/肩部/套筒（`bodyScale = 0.6359`，`scaledPivotZ = 2.5690 cm`，`1_Link` 顶 `2.7597 cm`，套筒顶 `7.3000 cm`），并使 `3_Link` 在短行程时沿套筒内腔分节收短（底端不低于 `minShaftBottomRelPivot = 0.5652 cm`），名义杆长 `5.0516 cm` 保证最大伸出时在 `2_Link` 内保持充分搭接；吸盘底面挂于 `j3Group` 原点、不吸附 `target_cm`，仅由 `(j1_deg, j2_deg, j3_mm)` 刚体正运动学驱动。
- **离线验证结果**（Node + Three.js 离线单测与 TypeScript/Vite 构建）：
  - `tests/drawing-preview.test.mjs` 实测（11 项）：
    - 真实变换后三角形求交回归（`J3 ∈ [-20,-19,-18,-17,0,+20] mm × J2 ∈ [-20,0,+20]°` 共 18 组）：`1_Link` 与 `3_Link` **0 对三角形相交**，`2_Link` 与吸盘垫片 **0 对三角形相交**，伸缩杆底与肩部顶真实顶点最小净空 `+0.1516 cm`；
    - 224 组 `j1×j2×j3` 全包络运动学与真实顶点（含吸盘垫片）校验：零位 `[5, 25, 10]`、单点 `[[0,0,0]]` `j3=+10 mm` `[5, 25, 11]`、极限 `j3=-20/+20 mm`（`8.0/12.0 cm`）及 `j2=±20°` 运动学最大误差 `maxXY = 5.96e-15 cm`、`maxZ = 1.78e-15 cm`；套筒顶距吸盘底最小净空 `+0.2000 cm`、杆底在套筒内最小咬合 `+0.6564 cm`、杆底距套筒底最小余量 `+1.0422 cm`；真实变换顶点最低世界 `Z` 分别为 `2_Link` 套筒 `1.9487 cm`、`3_Link` 伸缩杆 `2.9113 cm`（高于 `1_Link` 顶 `2.7597 cm`）、吸盘垫片 `6.6259 cm`；真实欧氏径向半径 `max(hypot(dx, dy))` 分别为 `2_Link` `3.7744 cm`、`3_Link` `4.1759 cm`、吸盘垫片 `4.8631 cm`（全部 `< 5.0 cm` 半臂距，无相邻臂干涉）；
    - 401/取消/422 回归：验证过期令牌迟到 401 不清空新会话或跳登录、活跃会话 401 正常退出并跳 `/login`、关闭/重开弹窗通过 `AbortController` 中止旧请求且静默忽略取消错误、3D 预览 422 字符串/数组 `detail` 仅在弹窗内单次格式化展示（全局拦截器 0 重复/空弹窗）。
  - 全量前端测试与构建：`npm run test:drawing` 23/23 通过、`npm run test:device-task` 5/5 通过、`npm run test:finetuning` 186/186 通过（总计 214/214，0 失败）；`npm run build`（`vue-tsc` 两份配置 + `vite build`）0 错误通过。
  - 仓库文档核查：`tools/check_docs.py`（含 `--worktree` 与 `--base origin/main --head HEAD`）0 错误、`git diff --check` 通过。同步更新[ROS2 移植清单](ROS2_移植清单.md)。
- **#64 合入后的追加复核**：按已有格反推两轴公共起点，四角补 33 的 X 为 0，五臂 X 均为 5 cm。切图和重试前执行 dispose，释放旋转、归零回调、场景和在途请求。Chrome 加载 dist，拦截预览 GET 转入隔离 FastAPI TestClient（抽取原端点函数和预览服务，替身鉴权与数据），验证合成 Bearer、缺 NumPy 503 单次中文提示、重试及四角、15 点、单点。两次旋转切图后关闭，三个 WebGL 上下文均释放，离屏 drawElements 为 0。构建有大分块提示。
- ??? 待验证项：完整服务与真实账号、实际图纸及现场浏览器显示仍待验收。未连接业务库、ROS 节点或真机。

---

## 2026-12-14（PR #64 交叉复核追加修复，后端已完成，未合并）

- NumPy 延迟导入，缺包时 app.main 可导入，普通图纸详情 200、未登录预览 401、删除图纸 404、有效图预览 503。按节点 15/35 cm 阈值分轴摆放，覆盖负首格和边界，保留最外缘。核对十个几何默认值、会话与批次轮询日志级别。见[预览契约与两项评估](ROS2_图纸3D预览与控制日志.md)。
- Python 3.12.7 隔离验证。缺 NumPy 时 unittest 452 项含 12 跳过，pytest 442 通过、12 跳过、844 子项、40 警告。完整依赖 unittest 452 通过，pytest 首轮旧微调记录夹具超时 1 项，文件重跑 14 通过，未改代码全量复跑 454 通过、858 子项、41 警告。ROS_VERSION=2 六文件 78 通过、58 子项、22 警告，含固定旧协议夹具。
- ??? #66 需验负起点手动补格，吸盘和现场方向待验。coordination 鉴权与强开外键下首次新图 flush、缺父用户夹具失败仅评估，另拆。无 ROS 接口变更或归档。

## 2026-12-14（ROS2 图纸 3D 预览后端与控制日志，软件侧已完成，未合并）

- ROS1 `a7f230a`、`f1d2367`。登录只读当前 V2 图纸，校验版本归属、文件边界及点云。新增 NumPy 依赖，预览零位 10 cm，留空 1 cm，显示上限 30000。逐台确认、会话、作业图纸和批次拦截补日志。详见[预览契约、几何与兼容评估](ROS2_图纸3D预览与控制日志.md)。
- #63 合入后隔离回归，默认 unittest 448 OK，pytest 450 passed + 842 subtests。ROS_VERSION=2 对预览、日志、模块、会话、作业和启动契约运行 74 passed + 42 subtests，其中 6 个旧协议用例显式固定 ROS1 夹具。未接 ROS 或实库。
- ??? 前端静态资产、吸盘端点和现场方向待验。漂移比对、运行期外键和旧接口鉴权仅评估，另拆。无新增 ROS 消息、数据库字段、设计稿归档。

---

## 2026-12-14（ROS2 启动防呆、根路径识别与 v2 建库契约测试，已完成，未合并）

- 基线 `f0fb452`（已含 Ryan 删除 `sqlite_create_v2.py`、`sqlite_create_ros2.py` 回退 `<仓库根>/ros_database_v2.db` 与 ROS1 库名/23 表守卫；PR 未合并，本任务不合并）。本分支按用户拍板的 v2 口径重做，未改库名，未修改 `sqlite_create_ros2.py`、`sqlite_create.py`、ROS 侧、`deploy/`、`mes_web/` 或真实数据库。
- `app/core/config.py`：默认库名保持 `ros_database_v2.db`，保留 `PROJECT_ROOT` / `DATABASE_URL` 环境变量覆盖；`_find_project_root()` 改用 `os.path.exists` 识别 `ros2_robot_control_backend`、`mes_web_ros2`、`sqlite_create_ros2.py`、`robot_control_backend`、`.git`（同时识别目录与 worktree 的 `.git` 文件），全部未命中时安全回退到 `start_dir` 向上两级，不落盘符根。
- `app/db/schema.py` + `app/main.py`：新增只读 `check_startup_database()` 并在 `on_startup()` 的 `check_trace_workflow_schema()` 与 `create_all()` 之前调用；文件型 SQLite 先以 `mode=ro` 按 `sqlite_create_ros2.py` 的 `detect_v1_contamination` 同口径检查旧 ROS1(V1) 结构（即使文件名是 `ros_database_v2.db` 也拦截；抛 `RuntimeError`，不改写文件哈希 / `journal_mode` / 表清单），非测试期缺失、0 字节或 0 张业务表拒绝启动且不创建 0 字节空文件，提示先在仓库根运行 `python sqlite_create_ros2.py`；内存库、共享内存 URI 与非 SQLite 跳过。
- 测试：保留 `test_pr47_hardening.py` 现有 5 个加固测试类及 main 删除 8 条旧脚本测试的结果；新增 `tests/test_ros2_db_startup_contract.py` 17 条（默认 `ros_database_v2.db` 路径、五个根标记含 worktree `.git` 文件、无标记安全兜底、`PROJECT_ROOT`/`DATABASE_URL` 覆盖；V1 只读拦截且哈希/journal_mode/表清单不变、缺库/0 字节/空表拦截且不建空文件、内存库与正常 V2 库放行；`TemporaryDirectory` 中以 `ros_database_v2.db` 调 `sqlite_create_ros2.py` 验证 23 表与 `EXPECTED_TABLE_COUNT=23`、`ROS1_DB_NAMES` 守卫指向 `ros_database.db` 等抛 `SystemExit` 且不创建文件、`check_schema_drift.py` 只读列级零漂移且哈希不变、防呆 + `check_trace_workflow_schema` + `ensure_schema` 全链路、默认管理员与 `Module_id=0`/`Arm_id=21~25`/25 条传感器兼容 ORM）。默认环境实测：`pytest tests -q` 428 passed + 824 subtests、`python -m unittest discover -s tests` 426 OK、`python -m unittest discover -s tools/tests` 34 OK、`python tools/check_docs.py --worktree` 0 错误、`python tools/check_docs.py --base origin/main --head HEAD` 0 错误、`git diff --check` 通过。
- 跨组实测现状（以实测为准）：`sqlite_create_ros2.py` 显式建 3 个索引（`idx_sensor_logs_sensor_time`、`idx_event_time`、`idx_event_device`），ORM 声明 21 个 `ix_*` 索引（启动 `ensure_schema()` 会全部补齐，其中 `ix_sensor_logs_sensor_time` 与脚本索引同列不同名）；`Drawings` 脚本为单列 `New_version_id→Drawings_version_id` 外键，ORM 为复合 `fk_drawing_latest_version(Drawing_id, New_version_id)`；`Control_sessions` 脚本有 `Creator_id` 与 `Module_row_id` 两个外键，ORM 仅 `Creator_id`；其余表外键口径一致。索引/外键差异继续由[移植清单](ROS2_移植清单.md)待办跟踪。
- 文档同步：[移植清单](ROS2_移植清单.md)把「ROS2 建库脚本收口」行移入「二、已完成」并按实测记录、更新索引/外键比对待办引用；`AGENTS.md` 与 [本线入口](../AGENTS.md) 清理「两份 ROS2 脚本」过时表述并补启动防呆；`tools/tests/test_check_docs.py` 虚拟路径样本由 `sqlite_create_v2.py` 更新为 `sqlite_create_ros2.py`。`deploy/` 仍指 `ros_database.db` 的口径另行处理，本 PR 未触碰。
- ??? 未操作真实数据库，未接真实 ROS / 硬件（无真机验证）；未验证现场部署。PR 待 gemini 独立复核后由用户拍板合并。

---

## 2026-12-14（PR #62 追加修复：工作流删除与任务绑定/改绑的 SQLite 并发 TOCTOU，已完成，未合并）

- 基线 `de01ea1`（PR #62 未合并，本任务不合并）。文件型 SQLite 开启外键 + 两个独立连接/HTTP 请求交错复现（`probe.py` 删除先到、`reverse.py` 绑定先到）：修复前 4 组（删除先到×新建 14、删除先到×改绑 15、新建先到×删除 14、改绑先到×删除 15）双方均返回 200，终态留下 `Status=0` 任务指向 `Del_flag=1` 工作流，外键检查为空。
- 修复：在 `task.py` 提取 `begin_sqlite_write_lock(db)`（与 `dispatch_task` 同一套 `BEGIN IMMEDIATE`），并让 `create_task`、`update_task` 与 `workflow.py` 的 `delete_workflow` 在首次业务查询前取得写锁，锁内重新读取/校验后提交，异常回滚；`dispatch_task` 复用同一助手。不改数据库结构、不加字段/表。修复后同脚本复现：删除先到场景删除 200、迟到新建/改绑 409；绑定先到场景新建/改绑 200、迟到删除 409，`PRAGMA foreign_key_check` 为空，不再残留孤儿任务。
- 新增 `tests/test_task_workflow_concurrency.py`（文件型 SQLite + 真实双连接/HTTP，4 项）：`test_delete_first_then_create_rejects_late_binding`、`test_create_first_then_delete_rejects_late_deletion`、`test_delete_first_then_rebind_rejects_late_update`、`test_rebind_first_then_delete_rejects_late_deletion`，均断言不存在 `Status=0` 且指向软删工作流的任务。默认环境实测：`pytest tests -q` 419 passed + 811 subtests、`python -m unittest discover -s tests` 417 OK；前端未改动未重跑（基线 203）；`python tools/check_docs.py --worktree` 0 错误；`git diff --check` 通过。同步[接口文档](ROS_MES_前后端接口字段文档.md) §9.2 并发说明与[移植清单](ROS2_移植清单.md)。未测项：未操作真实数据库、未接真实 ROS/硬件、未合并 PR。

## 2026-12-14（PR #62 复核修复：软删工作流后的任务生命周期与在用工作流删除拦截，已完成，未合并）

- 基线 `51a81ae`（PR #62 未合并，本任务不合并）。隔离合成 SQLite（`PRAGMA foreign_keys=ON`）+ FastAPI `TestClient` 真实 HTTP 复现：创建任务 A→10、B→11，启动 A 后 `DELETE /api/workflow/10` 返回 200，随后暂停 A、调度 B、结束 A 全部 409，终态 A=2、B=0；对照 `main` `e3c2f91` 同一序列暂停/调度/结束均 200，终态 A=3、B=2，追踪写入原编号 10/11。确认该阻塞为 PR #62 引入的回归。
- 修复 `app/api/endpoints/task.py`：拆分「新建/改绑校验活跃工作流」与「追踪记录校验外键行存在」。新建任务、改绑到其他工作流只接受未软删活跃工作流（409）；已绑定任务在工作流被软删（`del_flag=True` 但外键行仍在）后，启动/暂停/恢复/结束/调度抢占照常成功并写入原工作流编号（不写 `null` 或 `0`）；外键行不存在的悬空引用仍拒绝（409）；编辑时原样回传当前编号不视为改绑。`app/api/endpoints/workflow.py` 删除前拦截被未删除且状态 `0/1/2/4`（待分配/已分配/进行中/已暂停）任务引用的工作流，返回 409 并列出占用任务；已完成 `3` 或已解绑任务不阻断，已软删工作流仍走原有 404 路径，不受新拦截永久卡住。不改数据库结构，仅动 `mes_web_ros2/` 后端、测试和文档。
- 回归测试 `tests/test_task_lifecycle.py` 新增 4 项：`test_soft_deleted_workflow_keeps_bound_task_lifecycle_and_original_ids`、`test_delete_workflow_rejected_while_active_task_references_it`、`test_binding_or_rebinding_to_soft_deleted_workflow_rejected`、`test_dangling_workflow_reference_still_rejected_on_task_operations`。默认环境验证：`pytest tests -q` 415 passed + 811 subtests、`python -m unittest discover -s tests` 413 OK；前端未改动未重跑（基线 203）；`python tools/check_docs.py --worktree` 0 错误；`git diff --check` 通过。补齐[接口文档](ROS_MES_前后端接口字段文档.md) §9.2 工作流删除与任务工作流快照语义，并登记[移植清单](ROS2_移植清单.md)。未测项：未操作真实数据库、未接真实 ROS/硬件、未合并 PR。

## 2026-12-14（ROS2 #61 合并后复核修复，工作区未提交，部分完成）

- 基线 `eb51b5b`。设备页分开读取模块号、臂号、设备号和行主键，未知禁止提交。后端校验目标与关联，拒绝有依赖的错迁。补坐标校验、软删保留号复核、树与详情同步。未改变现有请求键。
- 负责人与绑定图纸清空显式传 null。调度独立查询全部运行项，写事务内逐条暂停追踪并整体回滚，普通启动和恢复不变。区分工件与编辑，首页保留当日微调次数。修复上传、表单、请求及路由类型错误。详见[接口文档](ROS_MES_前后端接口字段文档.md)第 9 节。
- 隔离验收使用真实 Chrome、Vite 构建产物、FastAPI HTTP 及合成 SQLite，禁启动钩子与外围连接。14/22 保存和 0/21 换臂、同号选项、清坐标、删除 0 后推荐 1、筛选调度及失败回滚通过，样本外键检查为空。unittest 405、pytest 407（811 子测试）、前端 202 项及完整构建通过。
- 本地批准放宽 `Tasks_tracing.Workflow_id` 必填限制，保留整数类型、外键及无默认值。两种建库入口、结构文档、追踪及进度响应、任务页和测试同步。旧库必填列启动前拦截，未授权实际升级。原 Excel 快照保留，第 70 行差异单列验证。
- Chrome 与全新临时库实测未绑定时启动、暂停、记进度，补绑 10 再清空。接口与库按记录顺序均为 `null / null / null / 10 / null`，外键检查无异常。临时旧表验证启动保护及事务重建、回滚，未操作现有数据库。最终默认环境 unittest 409、pytest 411（811 子测试）、V2 任务和表结构专项 20、前端 203 及完整构建通过。全量强制 V2 仍有既有旧协议夹具不兼容。
- ??? 旧库升级及历史 0 引用待独立核查。旧四态仅验证只读核查样例，未迁移、未修复既有孤儿。未验证现场部署、真实 ROS、硬件或高并发。`e527e606` 前端类型构建已随本轮清零 8 条 `vue-tsc` 错误移入[移植清单](ROS2_移植清单.md)「二、已完成」，其余移植项状态不变。

## 2026-12-14（ROS2 任务五态、模块 SEG 0~14 录入及治理规则，原 #61 验证记录，边界以上方复核为准）

- **任务五态生命周期（`0~4`）与 `Tasks_tracing` 操作码（`0~6`）**：
  - 后端 `app/api/endpoints/task.py` 严格对齐 V2 `models.py` 整数五态（`0` 待分配 / `1` 已分配 / `2` 进行中 / `3` 已完成 / `4` 已暂停）与操作码（`0` 启动 / `1` 暂停 / `2` 恢复 / `3` 结束 / `4` 编辑 / `5` 调度入流水线 / `6` 删除），保持原有 HTTP JSON 字段名（`Task_ID`/`Workflow_ID`/`Drawing_ID`/`Status`/`Createtime` 等）100% 向后兼容。
  - 新建任务按是否指定 `TaskAssignment_id` 自动进入 `0` 或 `1`；编辑任务写 `Operate_type=4` 且在 `0`/`1` 态随 `TaskAssignment_id` 设值或清空自动切换；启动允许 `0/1→2`、暂停 `2→4`、恢复 `4→2`、结束允许 `2/4→3`（拒绝 `0/1`）、调度允许 `0/1/4→2`（自动暂停原运行中任务 `2→4` 并记 `Operate_type=1`）、删除拒绝运行中任务（`2`）；列表查询接受整数 `status`（`0~4`，越界返回 422）并对遗留数字字符串状态（`'0'..'4'`）做防御性归一化。
  - 前端同步更新 `src/api/types.ts`、`src/api/rosApi.ts` 与 `TaskManage.vue`（保留 PR #58 样式，全部状态筛选、徽章、KPI 统计、操作按钮与 `Operate_type 0~6` 译文对齐整数五态）。
- **设备信息管理 `Module_id`（CAN SEG `0~14`）录入与 SEG 0 修复**：
  - 对齐主线 `POST /device/` 契约（保留 `DeviceAddress` 与 `ModuleManagement.vue` 兼容不动）：`HardWorkPage.vue` 在新增模块弹窗加入 `Module_id`（`0~14` 整数）录入、空闲 SEG 自动建议、全库唯一性/越界校验并透传 `Module_id`；模块详情以只读方式展示 `Module_ID`；修复模块 0（SEG 0）下机械臂可选过滤与传感器编辑的假值判断。
- **治理规则与文档同步**：
  - 在[本线入口](../AGENTS.md)与[移植清单](ROS2_移植清单.md)正式写入两项既定治理规则：① ROS1（`mes_web/`）计划在 ROS2 真机联调通过后打 tag 退场，长期维护收敛到 ROS2；② 联调与移植期间禁止批量重命名对外 HTTP JSON 字段，统一安排在联调通过后按单业务域小 PR 收口为小写 `snake_case`（严格区分 `module_id`/`module_row_id`/`module_address`/`arm_id`/`unit_id`，动工前交映射表审批、同 PR 清旧名且测试数不降）。
  - 同步更新[前后端接口字段文档](ROS_MES_前后端接口字段文档.md)（§9.2、§9.3、§10）。
- **离线验证结果**（隔离 SQLite 与离线单测，未接入真实 ROS2 / 真机）：
  - 后端：`python -c "import app.main"` 通过；`python -m unittest discover -s tests` 401/401 通过（新增 `tests/test_task_lifecycle.py` 4 项与 `test_legacy_model_device_api_maps_to_new_schema.py` 1 项）；`pytest tests -q` 403 passed / 811 subtests passed；隔离临时库 `check_schema_drift.py` 零漂移（未改动 `models.py` 与建库脚本）。
  - 前端：`npm run test:finetuning` 186/186、`npm run test:drawing` 12/12（8 份测试共 198/198 通过）；`vue-tsc --noEmit -p tsconfig.app.json` 保持 8 条既有错误（新增 0 条），`tsconfig.node.json` 0 错误；`npx vite build` 通过（2353 modules）。
  - 文档与卫生：`python -I -B tools/check_docs.py` 0 错误、`git diff --check` 通过。
- **??? 待验边界**：未连接真实 ROS2 节点与物理设备，线上真机联调与历史 V1 库数据迁移仍按[移植清单](ROS2_移植清单.md)跟踪。

---

## 2026-12-14（ROS2 前端全站样式、三步工作台与 CAN 监控移植及 V2 适配加固，软件已完成）

- **来源与保留范围**：基于 PR #57（提交 `2c0422fd`）保留 ROS1 全站 UI 精修（`style.css`、`DashboardPage.vue` 3×2 卡片与 ECharts、`HardWorkPage.vue` 设备树徽章、`TaskManage.vue`、`WorkflowManage.vue`、`UserManagement.vue`、`Profile.vue`）、顶栏 CAN 状态胶囊与断线弹窗（`MainPage.vue`、`canStatus.ts`、`stores/canStatus.ts`）、超位 `ElMessageBox.alert` 与 7 位故障/6 种停止字典、跨模块三步联调工作台（`ModuleManagement.vue`、`FineTuningPage.vue`）、微调实时进度条、路由准入收紧（`router/index.ts`）以及 `utils/request.ts` 超时/断联区分与 3s 同类去重。未修改后端、数据库模型与建库脚本，未新增数据库表/字段或后端持久化 JSON 字段。
- **ROS2 V2 兼容性与安全回归修复**：
  1. 移除 ROS2 后端不存在的 `GET /module/seg_map` 调用（`rosApi.ts`、`request.ts`、`ModuleManagement.vue`），改为按登记模块的 V2 `Module_id`（`parseSeg()`，0~14）直接解析 CAN SEG；冲突或未登记坐标不猜目标。
  2. 恢复并加固 PR #52 的 SEG 0 与 V2 编号语义：`ModuleManagement.vue` 消除 `x*16+y` 作为 `module_id` 下发以及 `Device_ID === 0` / `targetModuleId === 0` 假值判断，修复矩阵已绑计数与跳回模块 0 路由；`ModuleManagement.vue` 与 `FineTuningPage.vue` 统一经 `controlUnits()` 归一化 `/unit/by_device` 返回的 V2 列名（`Unit_id`/`Arm_id`/`Module_id`/`Unit_descript`）且始终传 `Module_id`（SEG）而非行主键 `Module_row_id`。
  3. 恢复 `FineTuningPage.vue` 的 SEG 0 单轴停与空/非法路由保护（`moduleId` 保持 `number | null`）、V2 臂号展示（`armIndexFromUnitId`，21~25→1~5）与失压告警归属（压力 `31~35`→臂 1~5，按 `SEG:device_id` 独立去重）。
  4. 修复 `/api/control/can_status/ws` 鉴权对接（`canStatus.ts` 从 `localStorage` 附带 `?token=`，缺令牌时跳过建连；`stores/canStatus.ts` 收到 `1008` 鉴权拒绝时停止无限重连）。
  5. 修复 `FineTuningPage.vue` `stepProgressInfo()` 对 ROS2 后端 ISO 8601 `started_at` 字符串的解析以正确显示已耗时；补齐 `session.ts` 的 `corrupted_bindings` 与 `module_row_id`/`arm_ids` 类型、移除 `ModuleManagement.vue` 无 `session_id` 时向 `/coordination/send` 发送 `{ bindings }` 的 422 兜底；`router/index.ts` 守卫在拦截无会话直达的同时保留登录页、SEG 0 会话与显式 SEG 活动批次恢复入口。
- **离线验证结果**（均使用模拟消息与隔离测试替身，未连接真实 ROS2 / `rosbridge` / 真机设备）：
  - `npm run test:finetuning`：186/186 通过（7 个文件，其中 `finetuning-debug.test.mjs` 117/117 恢复全部 5 条 PR #52 用例并新增跨模块 V2 切换用例；`can-and-overlimit.test.mjs` 6/6 全量切换 ROS2 V2 夹具并覆盖 WS 鉴权/1008/ISO `started_at`/SEG 0 绑定与路由守卫）。
  - `npm run test:drawing`：12/12 通过（全仓前端 8 份测试共 198/198 通过）。
  - `npx vue-tsc --noEmit -p tsconfig.app.json`：8 条既有错误（较主线 10 条减少 2 条旧串口测试错误，新增 0 条）；`-p tsconfig.node.json` 0 错误；`npx vite build` 通过（2353 modules）。
- **??? 待验与未移植边界**：未接入真实 ROS2 节点、`rosbridge` 与物理设备，顶栏 CAN 鉴权推送、三步工作台跨模块绑定/图纸下发与真机微调进度仍待现场联调；ROS1 PR #41（`4c427411`）、#42（`1f559e21` 同轴实时位置同步）、#43（`e527e606` 既有 8 条 TS 错误修复）、#44（`d82fe4e4` 同标签页离页自动恢复）与 #54（`a7f230af` 图纸 3D 离线预览）当时留在[移植清单](ROS2_移植清单.md)待移植（**2026-12-14 更新：以上 5 项均已移入移植清单「二、已完成」**）。

---

## 2026-12-13（ROS2 文档检查入口复核，已完成）

- [本线入口](../AGENTS.md)补齐回到仓库根执行检查和人工核对的步骤。[清单](ROS2_移植清单.md)同步提交标记规则，前端待办与硬件验证状态保持不变。
- 从本线目录验证命令。检查器选择和目录联接使用独立 Git 夹具验证，未操作真机。实际 fork 运行仍待验，见[实施方案](../../docs/ROS_MES_AI文档自动维护实施方案.md)第 6 至 7 节。

---

## 2026-12-13（ROS2 移植清单检查说明，第 2 阶段试行）

- [移植清单](ROS2_移植清单.md)第 5 节接入[仓库级检查说明](../../docs/ROS_MES_AI文档自动维护实施方案.md)，未改待办和已完成表。临时仓库与历史 PR 回放验证了分区和分线登记，#47 的旧错区可检出，#51 的部分完成项仍保留。
- ??? 真实 fork 的工作流执行待验证。未改业务或数据库，未运行应用或连接设备。

---

## 2026-12-13（ROS2 文档维护 V1.1 第 0、1 阶段，已完成）

- [本线入口](../AGENTS.md)明确文档核查、关联设计稿和验收边界，补充 V2 模型、启动对齐与根目录两份独立建库脚本的区别。未指定唯一建库入口，未开库。
- [移植清单](ROS2_移植清单.md)按状态列分区，补齐部分完成图例、来源号位置和无需移植的登记方法。手工比对基线，18 条待办原样保留，其中 6 条 🔄 仍有前端或日志工作，旧 🟨 行继续跟踪 V2 流程。检查入口与链接，未启用自动校验。
- ??? 本线微调页仍渲染 CAN 横幅，全站顶栏和弹窗待移植。[告警设计稿](设备告警事件前端可见化设计.md)留在原位，按[首次清点](../../docs/ROS_MES_AI文档自动维护实施方案.md)独立跟踪。现场状态未验证。

---

## 2026-12-12（ROS2 默认模块局部停与五臂失压归属，软件已完成）

- 基线 `9af23ad9` 的隔离 FastAPI 请求复现了默认模块停机 422 和按模块清锁拒绝 0 的校验问题。停机与按模块清锁现均接受 SEG 0～14。发送异常仍留锁，生效记录按环境和目标隔离，清除不改变全局急停代次或待核实批次。侧栏、已登记坐标入口、微调页区分零值和未选择，使用 V2 臂号计算停机轴号。
- 按 [ROS2 失压消息](../../ros2_robot_control_backend/msg/VacuumLoss.msg) 模拟五臂。修前压力 31～35 被归为 `unknown`，首轴失压仍会发送第二轴。修后按连接协议验证报文，用 SEG 和压力设备号匹配批次。首轴前阻断，已下发后转待核实并阻断后续下发。告警按 SEG 与传感器分别去重。详见[接口文档](ROS_MES_前后端接口字段文档.md)及[对接状态清单](后端与ROS接口对接状态清单.md)。
- 离线验证使用隔离 SQLite、模拟消息和传输替身。Python 3.12.7 下 `unittest` 396 项、`pytest` 398 项通过，新增专项 8 项及 37 个子测试通过。Node 24 下微调 179 项、图纸 12 项通过，Vite 打包通过。`npm run build` 在基线与本次均因其他 5 个文件的同一组 10 条类型错误失败，保留原构建待办。
- ??? 未接真实 ROS 或设备。默认种子地址 `0x00` 未对应 1～8 网格，侧栏可直接按登记模块选择，不推导现场坐标。固件锁存与恢复、真实失压联锁和其余前端 V2 适配仍见[移植清单](ROS2_移植清单.md)。

## 2026-12-12（ROS2 PR #45 / #47 联合审核加固，已完成）

- **Track A（PR #47 数据库与日志加固）**：收紧 `app/db/database.py` 的 `NullPool` 与 WAL/synchronous/busy_timeout PRAGMA 判定为仅文件型 SQLite（排除内存及共享内存 URI）；`app/core/request_log.py` 增加 `sanitize_query()` 对敏感 query 参数（`token`/`password`/`session_id` 等）脱敏与超长截断；`tools/check_schema_drift.py` 改为只读 URI 检查不修改库文件；补充 `tests/test_pr47_hardening.py`，明确 `sqlite_create_v2.py` 与 `sqlite_create_ros2.py` 共存边界。
- **Track B（PR #45 控制安全、CAN 状态与回归修复）**：`control.py` 为 `/can_status/ws` 补齐登录态鉴权（复用 `get_current_user`、支持 `Authorization` 与 `token` query）并在握手/访问日志前清空 ASGI `query_string` 防令牌泄漏；`can_status.py`、`rosbridge.py`、`finetuning_batch.py` 加固控制联锁/看门狗/拒绝回执翻译与异步落库边界并修复相关回归测试。
- **Track C（PR #45 会话管理、多模块绑定与作业图纸契约修复）**：`control_session.py` 修复 `_mark_conflicts` 同 SEG 作用域判定（不同模块复用 `Arm_id=21~25` 互不误作废，仅显式 `seg=None` 才按全局 `arm_ids` 交集匹配）；非空 `Bindings_json` 损坏/空数组显式拒绝（仅 `None` 兼容旧行回退主绑定，`snapshot()` 安全返回 `bindings: []` 不崩溃）；统一 `bindings[]` 8 字段契约并修复 `append()` 在模块表缺行时的 `device_id` 兜底；`module.py` 按物理臂（1~5）归一化去重与 ROS2 规范化（`21~25`）防同请求别名重复握手；`coordination.py` 规范 `_drawing_targets` 双路径校验（单模块必填 `unit_row_id`，会话模式显式 `unit_row_id=None`）并同步更新《ROS_MES_前后端接口字段文档》。
- **三路联合验证**：在 `fix/ros2-pr45-pr47-integrated` 合并全部改动后，后端 `unittest`、`pytest`、`sqlite_create_v2.py` 临时库建库及 `check_schema_drift.py` 只读零漂移检查全量通过（仅软件/模拟验证，未做真机确认）。

---

## 2026-12-09（微调运动期间数据库访问异步化，已完成）

- 任务二第 6 小项：ROS2 `finetuning_batch.py` 将运动期间的批次读取/检查/状态写回、每轴微调记录写入与结果回填移到工作线程，急停或中止代次变化立即检查，常规检查间隔为 0.25 秒。
- 批次记录在执行中丢失时停止后续下发并进入待核实处理；状态写回找不到记录时记录错误并跳过。模拟延迟数据库测试确认事件循环仍能运行，另有空记录回归测试。

## 2026-12-09（微调按轴超时看门狗，已完成）

- 任务二第 5 小项：ROS2 `finetuning_batch.py` 增加按轴启动、停滞和最大运动时长检测。旋转与摆动为 6/8/30 秒，伸缩为 10/12/180 秒；有效位置变化刷新停滞期限，持续前进仍受最大期限限制。
- 使用模拟时钟测试启动超时、停滞超时、伸缩慢速进展和最大时限，并覆盖默认值及环境配置覆盖。详见《ROS_MES_前后端接口字段文档》2.4 节。

## 2026-12-09（微调拒绝回执中文提示，已完成）

- 任务二第 4 小项：在 ROS2 `finetuning_batch.py` 移植 ROS1 `rejection_message()` 及 ACK 结果码、超位方向翻译，模拟 `cmd_ack` 会在批次消息中显示轴名称、中文原因、归属不确定提示和原始码值，并停止后续轴下发。
- 新增模拟反馈测试覆盖轴忙、未绑定/基准无效、上限/下限/未知超位明细、轴故障、急停锁存及未知拒绝码。详细语义见《ROS_MES_前后端接口字段文档》2.4 节。

## 2026-12-09（作业级多模块图纸下发，已完成）

- 任务二第 3 小项：`POST /coordination/send` 接受有效 `session_id`，从会话绑定快照读取全部模块及机械臂，将完整清单随图纸业务数据一次提交给 ROS dispatch；无效或连接版本不一致的会话拒绝下发。
- 新增模拟测试：两个模块的 `Module_id=0` 与 `Module_id=3` 均包含在一次 dispatch；结束会话后返回 409 且不 dispatch。仅模拟验证，未做真机确认。
- 详细请求与响应字段见《ROS_MES_前后端接口字段文档》2.3 节。

## 2026-12-09（跨模块逐台绑定会话，已完成）

- 任务二第 2 小项：ROS2 `module.py` 接受已有 `session_id`，确认新模块后将机械臂并入同一会话；`control_session.py` 将各模块绑定保存到现有 `Control_sessions.Bindings_json`，同模块追加机械臂时合并列表。
- 会话状态查询和 `/resume` 快照返回完整 `bindings`，旧会话没有绑定 JSON 时按原有顶层字段生成单模块快照；V2 `Module_id=0` 按有效值处理。
- 未修改数据库结构和前端。测试覆盖 `Module_id=0` 与第二模块写入、重开数据库会话查询及 `/resume` 恢复。

---

## 2026-12-08（招志锋：V2 数据库与日志底层 + 建库脚本 + 用户/微调接口字段名统一，已完成）

- **数据库连接（对照 ROS1 `f1d2367`）**：`app/db/database.py` 文件型 SQLite 改用 `NullPool`（避免运行中替换 `.db` 时新旧 inode 混用），连接事件统一开启 `PRAGMA journal_mode=WAL / synchronous=NORMAL / busy_timeout=30000`。
- **建库脚本（新建）**：仓库根目录新增 `sqlite_create_v2.py`，一键生成 `ros_database_v2.db`（23 张表 + 默认管理员 `admin/123456` + V2 初始设备 `Module_id=0`、`Arm_id=21~25`、`Device_id` 轴 1~15 / 压力 31~35 / 陀螺 36~40 + `Control_safety` 双行）。表结构由 `app/db/models.py` 建表，与 `tools/check_schema_drift.py` 天然零漂移；不触碰 ROS1 的 `sqlite_create.py` 与 `ros_database.db`。
- **日志完整度（对照 ROS1 `f1d2367`）**：`app/core/logging_setup.py` 取消 `RouterFormatter` 的 34 字符路径截断、新增操作员 `OPERATOR_NAME` ContextVar；`app/core/request_log.py` + `app/api/deps.py` 从 Authorization 头解析操作员名并绑定到日志上下文（只记用户名，不记 Token）；`app/api/endpoints/finetuning.py` 补齐保存配置/校零的 `INFO/WARNING` 业务日志；新增 `tests/test_logging_completeness.py`（控制侧两条用例待核心控制后端合并后启用）。
- **用户/微调接口字段名统一**：`login.py`、`register.py`、`user.py`、`crud/finetuning.py`、`api/endpoints/finetuning.py` 中对 `User`/`FineTuning`/`FineTuning_config` 的 ORM 属性访问，由旧 synonym（`Username`/`User_ID`/`Type_ID`/`del_flag`/`unit_id` 等）改为 V2 列名（`User_name`/`User_id`/`Type_id`/`Del_flag`/`Arm_id` 等），共 101 处；返回前端的 camelCase 键与 Pydantic 入参不变，接口契约未动。
- **验证**：`cd mes_web_ros2/ros_mes_hou && python -m unittest discover -s tests` → 326 项通过；`tools/check_schema_drift.py` 对新库零漂移。
- **未包含**：控制侧（`module.py`、`control.py`、`coordination.py`、`ros/control_session.py`、`ros/finetuning_batch.py`）的日志与批次保护，等彭思锦合并核心控制后端后补；任务状态五态、前端页面不在本次范围。

---

## 2026-12-04（修复仪表盘微调表名大小写识别，已完成）

- 合并 PR #39 后顺手修复 `ros_mes_hou/app/api/endpoints/dashboard.py` 中 `get_recent_fine_tuning_count()` 硬编码检查小写 `"fine_tuning"` 表名的问题：改为优先使用 `models.FineTuning.__tablename__`（`"Fine_tuning"`）并兼容旧 `"fine_tuning"` 表名，避免 SQLite 区分大小写导致首页今日微调次数恒为 0。

---

## 2026-12-03（ROS2 数据库 V2 模型对齐与护栏移除，已完成）

- 依据用户提供的只读《数据库设计V2.0（统一ID命名版）.xlsx》Sheet1，对齐 `app/db/models.py` 的23张表、230个字段；源文件 SHA256：`0B0A3716B55DE01BFD9A59F37824EC07E58AA0472222C34A6593C7D2EE22BFA9`。飞书与Excel均未改写。
- 数据库统一使用V2列名，旧Python属性使用synonym；区分Module_row_id/Module_id、Unit_id/Arm_id、Sensor_id/Device_id。补齐Can_event_log、MES专用表、外键、组合唯一和传感器时间索引。
- 删除 `_v2_schema_guard()` 及调用；保留未知列拒绝重建、NULL保护与事务回滚。没有迁移或改写现有业务库。
- 必要调用适配：配置外键存行主键，保存前验证归属；批次/会话统一模块与SEG语义；ROS2支持SEG 0及21~25臂号；设备目录返回V2编号；仪表盘识别Create_time。模块新增接口必须显式传Module_id，不能依赖旧自增行为。
- 生成数据库表结构文档，更新接口字段文档、ROS2开发入口与移植清单。新增来源契约夹具、全字段核对与启用SQLite外键的写入测试。
- 验证：后端323项测试通过（含10项V2专项测试）；前端微调172项、图纸12项回归通过。前端构建被原有TypeScript错误阻断（上传组件、Axios响应类型、路由等），网页源码未修改。
- 范围：任务五态仅对齐数据库列，网页及任务业务流程、跨模块绑定工作台、历史V1数据迁移、ROS节点与真机验证不属于本次实现。
- 源表差异：第176行描述仍称Sensor_id/Create_time联合主键；按第172/181行明确的自增Sensor_log_id主键与普通联合索引执行，未修改源文档。

---

## 2026-11-30（清理未启用的飞书接入模块，已完成）

- 背景：与 ROS1 线同步清理未配置凭据、未接入 MES 主流程的飞书接入模块。
- 删除文件：`app/integrations/`、`tools/feishu_oauth.py`、`tools/lark_mcp_bundle/`、`tests/test_feishu_integration.py`、`.env.example`、`docs/飞书接入权限自查.md`、`docs/lark-cli安装与授权.md`。
- 更新 [ROS2 移植清单](ROS2_移植清单.md) 第一节，移除飞书环境变量待办条目。

---

## 2026-11-24（分线完整性审计：修复 5 类残留，已完成）

从零逐文件比对两条线，确认隔离是否彻底。比对口径：全部 190 个文件 MD5 逐个比对，排除 `venv/ node_modules/ dist/ __pycache__/ logs/ uploads/`、`*.db`、`*.pyc`。

**结论**：代码、配置、数据库、端口、日志五个维度均已隔离；两线互不 import、无 `sys.path` 跨线；两条线全量测试各 331/331 `OK`；各自启动横幅分别为 `ROS_VERSION=1 / ros_database.db` 与 `ROS_VERSION=2 / ros_database_v2.db`，日志各写各的目录。

**本线发现并修复的残留**：

1. **飞书模块是旧版本** —— `feishu/cli.py` 425 行（ROS1 522 行），缺 `mirror` 子命令（知识库整体导出成 Markdown 文件树）。同步 `cli.py`、`feishu/README.md`、`docs/飞书接入权限自查.md`，并补上本线没有的 `docs/lark-cli安装与授权.md`。18/18 飞书测试通过，`--help` 已能看到 `mirror`。
2. **镜像库路径写死 ROS1 库名** —— `app/integrations/feishu/sync.py` 的 `default_sqlite_path()` 兜底 `os.getcwd()/ros_database.db`。配置不可用时会**静默把镜像表写进 ROS1 的库**。改为取不到 `DATABASE_URL` 即抛错并提示用 `--db`。两条线同改，现在 `sync.py` 两边完全一致。验证：本线解析到 `ros_database_v2.db`，ROS1 线解析到 `ros_database.db`。
3. **日志会被提交** —— `.gitignore` 只有 `mes_web/ros_mes_hou/logs/`，本线日志未被忽略；且分线时 `logs` 目录没被排除，ROS1 的旧日志被复制过来了。改为 `mes_web*/ros_mes_hou/logs/`，并删除带过来的旧日志。
4. **注释/文档字符串写死 ROS1 路径** —— 7 个文件（`feishu/cli.py`、`feishu/README.md`、`tools/feishu_oauth.py`、`tools/dump_schema_md.py`、`.env.example`、`app/ros2_contract/__init__.py`、`tests/test_coordination_payload.py`、`tests/test_db_schema_doc_in_sync.py`）里的 `mes_web/ros_mes_hou`、`mes_web/docs/` 改为本线路径，避免照抄命令跑到 ROS1 目录。
5. **文档里的可执行命令与前端标题** —— `docs/lark-cli安装与授权.md`、`docs/飞书接入权限自查.md`、`docs/ROS_MES_前后端命名规范.md`、`docs/ROS_MES_前后端接口字段文档.md`、`docs/ROS2_数据库设计评审.md` 的路径指向本线；`index.html` 标题加「（ROS2 线）」，两个开发服务器同时开时标签页可区分。

**有意保留的差异**：`_selftest_*.py` 仅在 ROS1 线（已废弃）；两份 `ROS2_*` 文档仅在本线；`.env` 仅本线有；`app/uploads/` 下的用户数据未复制，本线从空开始；改动记录里分线前的历史条目保留 ROS1 路径存史。

完整对照表见[移植清单](ROS2_移植清单.md) §二·六。

---

## 2026-11-24（入口文件调整：AGENTS.md 开头声明线归属，已完成）

- 本目录 [`../AGENTS.md`](../AGENTS.md) 开头补两句：仓库级路由见 [`../../AGENTS.md`](../../AGENTS.md)；**记录归属**——本目录改动写本目录记录，不写进 ROS1 线的记录，同时涉及两线时各写一条。
- 新增的仓库根 [`../../AGENTS.md`](../../AGENTS.md) 是本仓库 AI/新人第一层入口：两条线怎么区分、改完必须登记什么、哪些目录只读。
- 完整说明见 ROS1 线改动记录「2026-11-24（补齐 AI/新人读取入口）」一条。
- 纯文档改动，按约定不登记[移植清单](ROS2_移植清单.md)。

---

## 2026-11-24（ROS2 线从 ROS1 线拆分建立，已完成）

- 背景：ROS2 推进较慢但两条线都要继续。共用一套代码时，改 `models.py`、改 `resolve_arm_from_unit_id()` 这类动作为了兼容两边要反复权衡，V2 库结构又未定稿。决定物理拆开：`../mes_web/` 为 ROS1 主线（主力开发），本目录为 ROS2 平行线。
- 复制方式：`robocopy` 排除 `venv`/`node_modules`/`dist`/`__pycache__`/`uploads` 与已废弃的 `_selftest_*.py`。两边 `venv`、`node_modules` 需各自安装（见本目录 `AGENTS.md`）。
- 本线专属配置：
  - `ros_mes_hou/.env`：`ROS_VERSION=2`、`ROS_MODULE_SEG_MAP={}`、`ROSBRIDGE_URL=ws://127.0.0.1:9090`。**不写 `DATABASE_URL`/`ROS_SCRIPTS_DIR` 相对路径**，改由 `config.py` 默认值给绝对路径，换工作目录启动也不会指错库。
  - `ros_mes_front/.env.development`：`VITE_API_TARGET=http://127.0.0.1:8001`、`VITE_DEV_PORT=5174`。
  - `vite.config.ts`：端口改为读 `VITE_DEV_PORT`，缺省 5174；代理回退 8001。
- `AGENTS.md` 重写为本线专用入口：差异对照表、范围、任务→文档表、文档维护、DB 变更规则（含「`models.py` 仍是 V1」警告）、首启命令、两线并行注意事项。
- **V2 库防误对齐**：`app/db/schema.py` 增 `_v2_schema_guard()`。本线 `models.py` 仍是 V1 结构，若 `DATABASE_URL` 指向 ROS 方设计的 V2 库，`ensure_schema()` 会试图改写成 V1。护栏识别 V2 特有表名（`Drawings_version`/`Tasks_tracing`/`Sensor_logs`）与列名（`Creator_id`/`User_name`/`Arm_id`/`Is_lock`/`Drawing_name`）后拒绝并抛出证据；确需覆盖时设 `SCHEMA_ALIGN_V2=1`。
- **测试与 `.env` 解耦**：`app/core/config.py` 增 `_running_under_tests()`，测试期跳过 `load_dotenv()`。否则本目录 `.env` 的 `ROS_VERSION=2` 会让按 ROS1 默认值写的用例成片失败（曾导致 4 失败 + 17 错误）——测试结果不该取决于本机有没有 `.env`。也可用 `MES_TESTING=1` 显式指定。
- **`test_local_stop` 用例自包含**：`batch_manager` 是模块级单例、内部用全局 `SessionLocal`，用例未隔离它时会连真实库文件，纯内存环境下报 `no such table: fine_tuning_batches`。补丁 `batch_manager.sessions` 指到测试库。
- 新增两份本线专属文档：[ROS2 移植清单](ROS2_移植清单.md)（两线保持一致的主要手段）、[ROS2 数据库设计评审](ROS2_数据库设计评审.md)（V2.0 设计 CSV 逐字段评审，7 处硬错误 + 13 个缺失字段 + 5 张缺失表，附可转发 ROS 方的修正清单）。
- 验证：
  - 后端启动 `HTTP 200`，启动横幅确认 `ROS_VERSION=2`、库指向 `ros_database_v2.db`。
  - profile 解析出 `robot_control_backend/msg`、`std_msgs/msg`、`(sec, nanosec)`、`native_node=False`。
  - 本线全量测试 331 条通过。
  - 与 ROS1 线文件级比对：仅差 `_selftest_docs.py`/`_selftest_feishu.py`（ROS1 独有，已废弃）与本目录 3 个专属文件，无源码遗漏。
- `???` 本线 `venv` / `node_modules` 尚未安装，首启需按 `AGENTS.md` 命令自建。
- `???` rosbridge 端口未实测：两条线同时跑需给 ROS2 侧另配端口，当前两者都写 9090。
- `???` `test_finetuning_record_semantics.test_snapshot_marks_uncertain_axis_as_unknown` 偶发失败（约 1/3~1/2 概率 `KeyError: 'outcome'`）。已确认**分线前就存在**（暂存改动回基线 `7f7fdde` 后 4 次里失败 2 次），单文件跑 10 次全通过，根因是批次状态机依赖超时产生 `unknown` 结论，与分线无关。详见[移植清单](ROS2_移植清单.md)「二·五」。

---

## 2026-11-24（新增飞书接入模块：多维表格镜像同步 + 云文档改动巡检，已完成）

- 背景：开发文档集中在飞书（云文档 / 知识库），逐篇下载再交给 AI 成本过高，需要一条能直接读「文档正文 + 大纲 + 最近改动 diff」的通道。
- 新增 `ros_mes_hou/app/integrations/feishu/`（**纯标准库，未新增任何第三方依赖**）：
  - `client.py`：tenant/user 双身份 token 获取与缓存、失效自动重取、分页遍历、批量增改删、Sheets 区间读写
  - `fields.py`：多维表格字段值编解码（文本 / 日期毫秒 / 人员 / 多选 / 附件 / 超链接 / 关联 / 公式 / 自动编号）
  - `sync.py`：飞书表 → 本地 SQLite 镜像（digest 判变化、幂等 upsert、`prune` 对齐远端删除、同步日志）
  - `docs.py`：知识库节点递归遍历、docx 正文与块读取、标题大纲抽取、快照与 unified diff、Markdown 巡检报告
  - `cli.py`：`ping / tables / fields / pull / export / push / watch / spaces / nodes / doc / files / scan` 共 12 个子命令
  - `README.md`：权限点清单、协作者与文档授权坑、频控与常见错误码、接进 MES 的三种形态
- 镜像表 `feishu_record_mirror` / `feishu_table_meta` / `feishu_sync_log` **不写入 `models.py`**：已核对 `app/db/schema.py` 的 `_all_tables()` 只遍历 ORM 元数据，镜像表在 ORM 外不会参与 `ensure_schema()` 的整表重建判断，现有 22 张业务表零影响。
- 新增 `ros_mes_hou/tests/test_feishu_integration.py`（18 条用例，假客户端，不联网、不落盘）：字段编解码往返、同步幂等 / 部分更新 / prune / dry-run / 日志、大纲抽取、快照 diff 与报告渲染。
- 新增 `ros_mes_hou/.env.example`（`FEISHU_APP_ID` / `FEISHU_APP_SECRET` / `FEISHU_BASE_TOKEN` 等；`.env` 已在 `.gitignore`）。
- 验证：`python -m unittest tests.test_feishu_integration` **18/18 通过**；`python -m app.integrations.feishu.cli --help` 12 个子命令正常注册。
- `???` 真实接口调用未验证：本机无 `FEISHU_APP_ID` / `FEISHU_APP_SECRET`。授权后按 `app/integrations/feishu/README.md` 自检；`scan` 首次运行只会把全部文档记为「新增」，第二次起才有 diff 价值。
- `???` 飞书侧待用户确认：开发文档在**知识库**还是个人云盘。知识库需把应用加为知识库成员（应用身份可读）；个人云盘需 `user_access_token`（OAuth）或逐篇「添加文档应用」。

---

## 2026-11-24（补 README 数据库说明，已完成）

- 首次提交（`4bd9d1f` 前身 `d4d23f0`）只更新了 `mes_web/` 内的文档，根 `README.md` 漏改。本次补齐三处：
  - 第 49 行原写“后端启动时会创建缺失的表”，未提结构对齐。改为说明 `create_all()` 建缺失表 + `ensure_schema()` 对齐已有表，并补“改字段只需改 `models.py`，重启即自动对齐”及指向 `AGENTS.md`「数据库结构变更」章节和 `check_schema_drift.py`。
  - 第 25 行原写 `sqlite_create.py` 是“建表 + 种子数据”，与实际不符：它只建 18 张表，ORM 有 22 张，缺的 6 张（`Module`、`control_safety`、`control_sessions`、`control_stop_holds`、`fine_tuning_batches`、`ros_debug_settings`）由 `create_all` 补。改为“种子数据 + 部分建表，表结构以 `models.py` 为准”。
  - 文档索引补 [数据库表结构](ROS_MES_数据库表结构.md) 一行。
- 核查其他文档是否需要同步：`后端与ROS接口对接状态清单.md` 是 ROS 对接状态记录，不涉及表结构定义，无需改；`设备告警事件前端可见化设计.md`、`前后端命名规范.md` 与本次改动无关。全仓搜索确认无指向已删除的 `build_db_design*` / `数据库设计v1.2*` 的残留引用。
- 验证：README 相对链接 13 个全部有效；`mes_web/docs/` 链接 189 个全部有效；`git diff --check` 无空白错误。

---

## 2026-11-24（ensure_schema 改为从 models.py 自动推导，不再手维护建表 DDL，已完成）

**背景**：`app/db/schema.py` 原先只处理 `fine_tuning` 一张表，且把 8 个新列和整表重建 DDL **手抄**成两个常量（`FINE_TUNING_ADDED_COLUMNS`、`_FINE_TUNING_REBUILD_DDL`）。这等于在 `models.py` 之外又维护一份结构描述，改字段时忘同步就永远补不上。本次改成全部从 ORM 现算。

- 重写 [schema.py](../ros_mes_hou/app/db/schema.py)：删除两个手抄常量，改为对比 `Base.metadata` 与实际库结构后按需补列或重建。**改完 `models.py` 直接重启即自动对齐**，不再需要手工改建表脚本。
- 处理能力：缺失列（含 `NOT NULL` 带默认值、`UNIQUE` 等无法直接 `ADD COLUMN` 的情况，自动改走重建）、放宽 `NOT NULL`、收紧 `NOT NULL`、缺失索引。
- 安全性（逐条有测试）：库中存在 ORM 未定义的列时**拒绝重建**并回滚，避免静默删数据；`NOT NULL` 列存在 NULL 行时跳过重建而非让 `INSERT` 失败；`allow_drop_columns=True` 才允许丢弃多出的列。
- 事务：实测 `engine.begin()` 在 pysqlite 下**不会回滚 DDL**（默认隔离级别会隐式提交），改用原生连接 + 显式 `BEGIN`/`ROLLBACK`，失败时库保持原状。重建中途被 kill 的残骸由 `recover_interrupted_rebuild()` 在下次启动时收拾。
- 新增 [check_schema_drift.py](../ros_mes_hou/tools/check_schema_drift.py)：只读对比，重启前可先看这次改动会动哪些表；`--quiet` 有差异时返回码 1，可接 CI。
- 新增 [test_schema_auto_sync.py](../ros_mes_hou/tests/test_schema_auto_sync.py)：15 条用例覆盖幂等、重建、索引恢复、拒绝删列、NULL 保护、残骸恢复、dry_run。
- 顺带修复：旧实现重建后**索引永久丢失**（`DROP TABLE` 带走索引且不补建），实测线上库 `fine_tuning` 等 8 张表的索引已丢失；新实现按 ORM 定义补回。
- 顺带修复：`Base.metadata.sorted_tables` 因 `Drawings`/`DrawingsVersion` 循环外键持续刷 `SAWarning`，改用按表名排序的 `_all_tables()`。
- 验证：库副本演练 `ensure_schema`，`workflows`/`works`/`work_flow_relations`/`calculation` 四表重建、`fine_tuning` 21 行、`Unit` 5 行、`sensors` 40 行**数据零丢失**，8 个索引补回，事后 `inspect_schema` 报告完全一致。后端全量 `python -m unittest discover -s tests` **313/313 通过**。
- `???` 本次只改结构对齐逻辑，**未在线上库执行**（`ros_database.db` 仍是旧结构，下次启动后端时才会对齐）；对齐前建议先备份该库。当前 `check_schema_drift.py` 报告 4 张表待重建，均为放宽 `Createtime`/`isread` 的 `NOT NULL`，四表合计仅 3 行数据。

---


## 2026-11-24（数据库表结构文档：改为从 models.py 自动生成 + 防漂移测试，已完成）

**背景**：数据库设计原先只有一份 xlsx（`数据库设计v1.1`），存在仓库根且未被 git 跟踪，字段级信息与 `models.py` 反复漂移；接手时无法从仓库内判断"有哪些表、各表有哪些字段"。本次把它落进 `mes_web/docs/` 并改为代码生成。

- 新增 [数据库表结构](ROS_MES_数据库表结构.md)：由 `models.py` 生成的字段级清单，含 22 张 ORM 表的全部字段（类型 / 可空 / 主键 / 外键 / 默认值 / 说明），并按 `ROS_ARCHIVE` 标注 4 张 ROS 侧归档表（`sensor_log`、`can_event_log`、`calculation`、`point_data`）"后端不消费"。同时说明 `can_event_log` 无 ORM 定义、由 ROS 侧建表。
- 新增 [dump_schema_md.py](../ros_mes_hou/tools/dump_schema_md.py)：从 `models.py` 生成上述文档。字段说明取 `Column` 赋值上方紧邻的 `#` 注释，因此改字段时改注释即可同步。用法 `python tools/dump_schema_md.py --write`。
- 新增 [test_db_schema_doc_in_sync.py](../ros_mes_hou/tests/test_db_schema_doc_in_sync.py)：文档与 `models.py` 不一致即测试失败，并打印前 8 处差异行号，直接给出修复命令。**这条测试是"改代码时能分清有哪些表"的实际保障**。
- 生成过程做了确定性处理：SQLAlchemy 的 `table.constraints`、`table.indexes`、`column.foreign_keys` 都是 set，迭代顺序不稳定，会让同一份代码生成不同文本。已对约束、索引、外键显式排序；连续 3 次生成 SHA256 一致。
- 更新 [AGENTS.md](../AGENTS.md) 「按任务阅读」拆出独立的「数据库表结构（字段级）」一行；原"业务接口、字段、页面流程、数据库"行去掉数据库，避免两处都是入口。
- 更新 [前后端接口字段文档](ROS_MES_前后端接口字段文档.md) §10：表数 20 → 22；开头指向自动生成文档并声明"字段级以表结构文档为准"；关键字段表补 `control_stop_holds`、`control_sessions` 两行（原先漏登），`sensor_log` 补 ROS 归档归属与 `sensor_id` 语义，新增 `can_event_log` 一行。
- 验证：`python -m unittest tests.test_db_schema_doc_in_sync` **3/3 通过**；手动篡改文档一列可空性后测试按预期 FAILED 并定位到具体行，还原后恢复 OK。未改前后端业务代码，未跑全量测试与前端构建，未连接 ROS/串口/真实设备。
- 删除仓库根目录 4 个未被 git 跟踪的数据库设计产物：`build_db_design_v12_annotated.py`、`数据库设计v1.2_ROS1修正版.xlsx`、`数据库设计v1.2_前后端新增标注.xlsx`、`数据库设计v1.2_前后端新增标注_final.xlsx`（合计约 96 KB）。理由：这些是手工维护的第二份表结构描述，与 `models.py` 无任何联动，留着必然再次漂移；字段级信息已由自动生成的表结构文档覆盖，彩色标注版仅是一次性评审用图，需要时可再生成。
- 验证：删除后仓库根目录无 `数据库设计*` / `build_db_design*` 残留；上述 4 个文件删除前经 `git ls-files` 确认为未跟踪，删除不影响任何提交历史。

---

## 2026-11-24（补 pytest 测试依赖、清理数据库备份文件，已完成）

- [requirements.txt](../ros_mes_hou/requirements.txt) 补 `pytest==9.2.0`。原因：`tests/test_adjust_command_link.py` 是 ROS 侧新增的 pytest 风格用例（用 `monkeypatch` fixture 与裸 `assert`），依赖不在原 requirements 里，新建虚拟环境后跑后端测试会直接报 `ModuleNotFoundError: No module named 'pytest'`。补入后 `pip install -r requirements.txt --dry-run` 可解析，`pip check` 无冲突。
- 删除根目录 `ros_database.db.bak-20261114`（0.16 MB，2026-11-13 的旧库备份，未被 git 跟踪）。该文件名匹配不到 `.gitignore` 里的 `*.db` 规则，长期以未跟踪状态出现在 `git status` 中，易被误提交。
- 验证：后端 `python -m unittest discover -s tests` **295/295** 通过；`python -m pytest tests/test_adjust_command_link.py` **2/2** 通过。未改前后端业务代码，未跑前端构建/测试；未连接 ROS/串口/真实设备。
- `???` CI 若只用 `python -m unittest discover` 采集，pytest 风格用例会被当作导入失败计入 error（不是 pass），需要同时跑 `python -m pytest tests/`；当前 CI 配置未核实。

---

## 2026-11-23（设备告警事件前端可见化 + can_fault 通道接通，已完成）

- 设计依据见[设备告警事件前端可见化设计](设备告警事件前端可见化设计.md)。
- 核查结论：`axis_fault`/`limit_event`/`vacuum_loss_event` 后端早已归一化并订阅，前端无分支；`can_fault` 三端全缺（全仓 0 命中）。三类事件不是"没写分支所以忽略"，而是在 `applyFeedback` 的 `module_id_space !== 'seg'` 与 `module_id !== confirmedSeg` 过滤处被提前 return，`vacuum_loss_event` 走臂级编号（21~25）必然被丢弃。
- 后端新增 `can_fault`（3 处）：[profile.py](../ros_mes_hou/app/ros/profile.py) 加 `feedback_can_fault` 话题（可用 `ROS_TOPIC_FEEDBACK_CAN_FAULT` 覆盖）；[rosbridge.py](../ros_mes_hou/app/ros/rosbridge.py) 加入 `feedback_topics` 订阅列表；[normalizer.py](../ros_mes_hou/app/ros/normalizer.py) 加独立分支——`std_msgs/String` 的 `data` 内嵌 JSON，与数值事件不同构，不能套 `event_fields`；解析 `state`/`message`/`detail`/`channel`/`timestamp`，解析失败或缺失保留 None 不猜字段，并显式清空 `position`/`position_valid` 防止异常帧污染实测值。`module_id_space=system`（不复用 `mixed`，避免与 `cmd_ack` 归属语义混淆）。
- 前端调整过滤顺序（关键）：[FineTuningPage.vue](../ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue) 把告警判断提到 `cmd_ack` 同层、seg 与 unitId 过滤之前。副作用是**其他臂的故障也能看到**，这是有意为之——别的臂出故障操作员同样需要知道。
- 前端新增：CAN 故障常驻横幅（`state=ok` 自动消失、5 秒内重发只刷新不追加）；「设备告警事件」卡片（`axis_fault` 按轴+故障位 2 秒去重、`limit_event` 按轴+限位类型 2 秒去重、`vacuum_loss_event` 按臂 5 秒去重）；`deviceEvents` 类型补 `error` 级。文案保留固件原始值。
- `fault_bits` 位定义只用仓库已有依据（[批次判定](../ros_mes_hou/app/ros/finetuning_batch.py) bit3 限位/bit4 急停/bit5、bit7 故障；到位事件判据 bit5、bit7），未定义位显示 `bit N` 并保留十六进制原值，不自行发明含义。
- 明确不做：不自动急停、不自动重发、不改变批次判定（判定仍在 `finetuning_batch.py` 独立实现）、不解除联锁、不给 `axis_fault` 加"已恢复"（协议无恢复事件）、不新增独立告警页。
- 验证：后端 `python -m unittest discover -s tests` **295/295** 通过（新增 `CanFaultFeedbackTest` 6 条，覆盖正常 error/恢复 ok/坏 JSON/缺 data/游离 position/话题覆盖）；前端 `npm run build` 类型检查与构建通过，`npm run test:finetuning` **172/172** 通过；临时脚本验证四类事件在新顺序下均到达前端分支（`applyCanFault`/`applyDeviceFault`），验证后已删除。未连接 ROS/串口/真实设备，未下发运动指令，未做真机验证。
- `???` `/hardware/can_fault` 的 JSON 字段名按需求表实现，`docs/后端与ROS接口对接状态清单.md` 中该话题 ROS 侧发布实现仍为"待确认"；`???` `fault_bits` 完整位定义、`local_action`/`detail` 取值含义、`limit_type` 枚举均未在仓库找到，按原始数值显示不翻译，需 ROS/固件侧确认。

---

## 2026-11-23（后端日志规范化：请求关联 ID、滚动文件、轮询降噪，已完成）

- 新增 [app/core/logging_setup.py](../ros_mes_hou/app/core/logging_setup.py)：唯一日志配置入口（`setup_logging()`）。root 同时挂控制台（stderr）与 `logs/backend.log`（RotatingFileHandler，UTF-8，10MB×5）。两种行样式：**请求行** `时:分:秒.毫秒  200 OK  GET  路径  耗时  rid=xxxxxxxx`（状态码固定在第 14 列起、定宽对齐，窄终端折行时 200/409/422/500 仍在行首可见）；**业务行** `日期 时间.毫秒 级别 [模块] req=<8位> 消息`。`uvicorn.*` 交给 root 统一格式，`uvicorn.access` 关到 WARNING（请求行改由中间件输出），websockets/sqlalchemy/asyncio 降到 WARNING。环境变量：`LOG_LEVEL`、`LOG_FILE_LEVEL`、`LOG_DIR`、`LOG_FILE_MAX_BYTES`、`LOG_FILE_BACKUP_COUNT`、`LOG_SLOW_REQUEST_MS`、`LOG_POLLING`（1=轮询也按 INFO 打出）、`LOG_COLOR`（auto/1/0，仅控制台上色，文件永不写 ANSI）、`LOG_TO_FILE`。
- 新增 [app/core/request_log.py](../ros_mes_hou/app/core/request_log.py)：纯 ASGI 请求日志中间件，按路由分级——轮询 GET（急停状态、局部停列表、批次 active、hardware/realtime、WS、静态）成功时降 DEBUG；写操作 INFO；4xx INFO（409 重复下发、422 参数不合法可直接看到）；慢请求（默认 >1000ms）WARNING；5xx/未处理异常 ERROR 带栈。响应回写 `X-Request-ID`，客户端带了就沿用。
- 请求关联 ID 用 `contextvars` 传递，批次 `_execute`/反馈任务继承创建它的请求 ID，因此一次微调的「HTTP 请求 → 📋 登记 → 📤 发送 → 🎯 到位 → 📝 结论」可用同一个 `req=` 串起来。
- 启动横幅：`app/main.py` 启动时打印 pid、ROS_VERSION、执行模式（mock/real）、连接 revision、数据库路径、日志目标，便于确认"当前跑的是哪套配置"，避免拿旧进程日志判断新代码。
- 补日志点（此前一行都没有或只有 `print`）：旧单轴接口 `POST /api/control/finetuning`（明确标注"不经批次、无到位判定"）、急停触发/解除/人工解除、局部停及其清除、连接设置更新（打印字段变更与 revision 前后值）、WebSocket 连接与断开、会话登记失败、rosbridge 急停/局部停发送结果。
- 全后端 20 处 `print(` 统一改为 logger（`app/ros/base.py`、`rosbridge.py`、`ros1/native.py`、`api/endpoints/module.py`、`ws_stream.py`），日志不再绕过级别、格式与落盘。
- 测试隔离：检测到 `unittest`/`pytest` 在跑时默认不写文件，避免用例日志混入现场日志（需要时 `LOG_TO_FILE=1`）。`.gitignore` 增加 `mes_web/ros_mes_hou/logs/`。
- 验证：后端 `python -m unittest discover -s tests` **289/289** 通过；实际启动 uvicorn 后确认启动横幅落盘、`GET /api/device/ -> 200` 记 INFO、轮询 401 记 INFO（联锁/登录态变化可见）、轮询 200 只在 `LOG_FILE_LEVEL=DEBUG` 时落盘（另起 8011 实例验证后已清理）；`X-Request-ID` 回显生效（自带 `test1234` 原样返回）。未跑前端构建/测试（未改前端），未连接 ROS/串口/真实设备，执行模式为 real 时也未下发任何运动指令。
- `???` 前端 `rosApi.ts` 里仍保留旧单轴接口 `/control/finetuning` 的封装，若后续确认无页面调用，可连同该接口一并下线；下线前旧接口日志仍需保留。

---

## 2026-11-23（ROS 端日志定期清理，已完成）

- 范围：仅新增 ROS 端日志清理工具与启动包装，不改节点业务逻辑、不碰前后端业务日志。
- 新增 [clean_ros_logs.sh](../../robot_control_backend/scripts/clean_ros_logs.sh)：按文件 mtime 删除 N 天前的 ROS 日志（默认 30 天），覆盖 `robot_control_backend/ros_logs/`、`robot_control_backend/logs/` 与 `~/.ros/log/`；保护 `latest` 指针与 `roscore-*.pid`，正在运行的节点日志因 mtime 较新不会被误删；支持 `--days N`、`--dry-run`、`--quiet`。
- 新增 [start_ros.sh](../../robot_control_backend/start_ros.sh)：ROS 启动包装，自动 source 环境与工作空间后先跑一次清理再 `roslaunch`，清理失败不阻断启动。
- 部署指南 [README_DEPLOY.md](../../deploy/README_DEPLOY.md) 第 7 节推荐用 `start_ros.sh` 启动，第 12.1 节补充日志清理用法与 cron 每日定时配置示例；文件索引新增两个脚本。
- 验证：两个脚本通过 `bash -n`；`clean_ros_logs.sh --dry-run` 已实际运行，正确识别项目内 10 月旧日志（默认 30 天阈值下不删，`--days 20` 下预览删除）与 `~/.ros/log/` 中过期日志；未实际执行删除。

---

## 2026-11-19（ROS2 独立消息模块及离线验证，已完成、未运行接入）

- 新增 [app/ros2_contract](../ros_mes_hou/app/ros2_contract/__init__.py)：只依赖标准库的编号/字段校验、物理身份、绑定身份检查、三轴增量及人工软件校零消息生成、12 类反馈解析。按文档已确定规则实现，原始值、单位和未确认项分别保留；不导入旧 ROS 适配层，不查询数据库、不内置话题或 ROS 包名、没有发送或重试能力。
- 隔离：分支 `codex/ros2-contract-offline`；新包尚未接入现有工厂、ROS1/ROS2 dispatcher、API/WS、批次、模拟器或前端。原代码、数据库和配置不变，用户已有前端配置修改及数据库备份保留。详见[对接状态清单 7.7](后端与ROS接口对接状态清单.md#ros2-msg-migration-preparation)。
- 新增检查：ROS2 **60/60**（编号/类型/Header、消息生成、反馈解析、阻断应用/数据库/网络依赖的独立进程隔离）；ROS1 固定报文基线 **6/6**。Python 3.12.7 后端 venv 的完整后端回归在已建表的临时内存库中 **289/289** 通过。未跑前端构建/测试（未改前端），未启动服务或连接 ROS/串口/设备。
- 测试环境说明：首次把全后端直接指向空内存库时，9 项旧局部停检查因全局批次管理器查询的表尚未创建而报错；随后只在内存初始化现有表结构后全过。未修改旧测试/业务逻辑或正式数据库来规避错误；复现命令见 7.7。
- `???` 仍待外部定义及后续接入：新版数据库/业务映射、最终包名/话题、模块确认/停止/解除等入口、绑定状态时效/查询匹配、伸缩与失压单位、传感器下行双表达；普通 ACK 仍无逐请求关联。离线通过不表示真实 ROS2 收发或设备动作通过。

---

## 2026-11-19（ROS2 新消息契约对照与代码隔离规划，文档已完成）

- 范围：依据用户提供的《msg消息格式设计.md》及当前源码，整理新旧编号/消息/状态语义、受影响入口、ROS1 保留边界和 ROS2 独立消息模块的后续验收条件。详见[对接状态清单第 7 节](后端与ROS接口对接状态清单.md#ros2-msg-migration-preparation)；接口文档第 7 节增加规划入口，未改现行接口契约。
- 关键发现：两版不只共享 profile/传输，多个 API 和批次管理器还直接调用旧消息构造器；反馈解释、模拟器及前端也依赖旧编号。后续只增加 ROS2 适配器子类不足以完成新契约隔离。
- 状态：对照与隔离范围已记录；ROS2 新消息模块、运行接入、数据库设计/迁移、联调和切换均未实施。现有 ROS1、源代码、配置、数据库及用户原有未提交内容保持原样；未启动应用或连接设备。
- `???` 等 ROS 方补齐：版本化 `.msg` 和新话题/入口、伸缩反馈/到位/回零单位、模块确认与状态查询契约、停止/解除完整格式、传感器下发双表达及压力均值规则、公共字段例外；新数据库由 ROS 方设计后再对接。
- 验证：新增/更新章节的本地引用与锚点、表格列数、代码围栏及差异格式检查通过，变更范围为上述三份文档。不运行应用/前后端测试，不重复引用历史测试数量，不据文档规划宣称 ROS2 或真机已通过。

---


## 2026-11-20（部署指南升级 V1.1，已完成）

- 范围：只更新部署文档与部署模板，不改业务代码。
- [部署指南](../../deploy/README_DEPLOY.md) 重写为 V1.1：串口/CH340 → ZLG USBCAN-II CAN；模块 `module_id → SEG/ARM` 会话绑定；轴状态聚合节点；`/control/axis_zero` 校零；批次接口与五段值；13 路反馈；rosbridge 9010 已内置 launch；后端 Python 3.10+ 与 ROS 3.8 隔离；补充跨机网络、验证清单和故障表。
- 模板同步：[rob_arm.env](../../deploy/config/rob_arm.env) 以现场配置为基准并改为 `DB_PATH`、`ZLG_LIBUSB_PATH` 占位；[frontend.env](../../deploy/config/frontend.env) 移除废弃的 `VITE_DEBUG_NO_ROS`；[ros_requirements.txt](../../deploy/config/ros_requirements.txt) 增加 `cryptography` 和 open3d 版本区分。
- 修正 [deploy_windows.ps1](../../deploy/deploy_windows.ps1) 的项目根路径双重嵌套、Python 3.10+ 检查，以及“先建 venv 装依赖、再用 venv Python 建库”的顺序。
- 新增 [零基础部署手册](../../deploy/BEGINNER_DEPLOY_GUIDE_V1.1.md)：按“先路线 A 跑页面、再路线 B 接真机”组织，补齐 Ubuntu/ROS/Node/Python 安装、项目放置、逐步成功标志、停止条件和 Windows 演示路径；并在部署指南顶部与文件索引中互相链接。
- 新增 [ZLG 驱动安装脚本](../../deploy/install_zlg_can.sh)：自动识别 x64/x86/aarch64、校验架构、安装 libusb 运行库、复制 `libusbcan.so`、写入 0471:1200 udev 规则并校验加载；支持 `--dry-run` 预览。同步修正文档中“需要手动获取/编译 libusbcan.so”的表述：该库是 ZLG 预编译库，驱动包 `Makefile` 只编译 test 示例。
- 将 ZLG 官方驱动包 `usbcan_ii_libusb_251028` 收入 [deploy/drivers/](../../deploy/drivers/)（约 2.9MB，含 x64/x86/aarch64），安装脚本默认优先使用仓库内驱动包，clone 后可直接运行；部署指南、零基础手册和检查清单均已补充“驱动包已内置、无需额外下载”的说明，并注明公开仓库前需确认 ZLG 再分发授权。
- 新增 [一键部署脚本](../../deploy/install_all.sh)：自动安装系统依赖、Python 3.10+、Node.js、ROS Noetic/rosbridge、ROS Python 依赖，编译 catkin 工作空间，创建后端 venv 与前端 npm 依赖，初始化数据库，补齐 `DB_PATH`/`ZLG_LIBUSB_PATH`/CAN 配置并调用驱动安装脚本；支持 `--mock-only`、`--skip-ros-install`、`--mirror`、`--dry-run`，修改配置前自动备份。
- 新增 [部署检查脚本](../../deploy/check_deploy.sh)：只读检查系统版本、ROS/消息、Python/Node 依赖、后端与 ROS 配置、前后端数据库一致性、CAN 库与 udev/设备、端口与服务、文件属主；输出 PASS/WARN/FAIL，支持 `--mock-only` 和 `--strict`。
- 验证：两个脚本通过 `bash -n`；`install_all.sh` 的完整与 `--mock-only` 预览均通过；`check_deploy.sh --mock-only` 已实际运行并正确输出 PASS/WARN/FAIL。未在干净新机器上执行完整安装。
- 修正 [一键部署脚本](../../deploy/install_all.sh) 在 Ubuntu 20.04 上安装 Python 失败的问题：deadsnakes PPA 已停止为 focal 构建包（索引为空），`apt install python3.11` 会报 `Unable to locate package` 并因 `set -e` 直接中断。改为源码编译 Python 3.11.9 + `make altinstall` 安装到 `/opt/python3.11`（不影响 ROS 依赖的系统 3.8，已安装则复用），并补充编译依赖、`apt-get update` 容错与安装后 venv 校验；部署文档中 deadsnakes 相关命令同步替换。
- 加固 [一键部署脚本](../../deploy/install_all.sh) 的其余中断点：ROS 节点 pip 依赖（open3d 体积大）和 ZLG 驱动安装失败改为告警继续；后端 pip 与前端 npm 失败时自动改用清华/npmmirror 镜像重试；venv 缺 pip、`catkin_make` 失败给出可执行的排错提示。同时把 [backend.env](../../deploy/config/backend.env) 中相对的 `DATABASE_URL` 改为注释，交给后端按仓库根目录解析绝对路径，避免从其他目录启动时连到另一个数据库。
- 调整逆解结果与限位的关系：`kinematics_node.solve_3dof()` 不再把摆动/伸缩结果 `clip` 到限位，直接返回理想解；`publish_cmd()` 取消绝对限位与单次伸缩增量裁剪，超限只告警，最终由三轴节点做安全校验并丢弃。微调继续作为机械误差补偿，不再被解算阶段的限位改写覆盖。
- 验证：`kinematics_node.py` 通过 `py_compile`；用 `(30,0,30)` 等目标点实测，摆动解算值保持 45°，未被裁剪到 15°；伸缩结果使用目标点到臂座的真实距离。未在真机执行运动验证。

---

## 2026-11-15（应到右侧增加理论与实际微调总量，已完成）

- 范围：按用户确认仅新增展示，不改变原有输入框、当前位置、应到算法、下发请求、结果五段式、校准保存和人工未动判定。三轴在「应到」后依次显示「微调总量」「实际微调总量」，窄屏在同一展示组内自动换行。
- 微调总量：同一基准周期中，后端步骤已进入发送阶段的带符号增量累计；未下发输入和 pending 步骤不计，按批次 ID + 轴幂等记录，反向微调抵减而不是按路程相加。人工未动/待核实不扣掉下发要求，发送不明也不能视为实际运动。
- 实际微调总量：图纸模式为有效实测原始位置减已锁定的图纸基准；调试模式使用本轮首次动作的有效原始起点（发令前可先用首次有效位置展示），不随每批起点改变。没有原点或有效反馈显示 —；历史/过期状态在提示文字中可查看，模拟来源保持原有页面标识。
- 生命周期：各臂隔离、切臂保留；新初始化/重发图纸建立新累计周期，旧批次回填不再混入；连接变更清除。随现有本机会话快照保存累计及去重信息，仅同标签开启会话保持可恢复，不新增后端跨端统计；旧快照缺累计时显示未知而不是伪造零。普通保存不清零。
- 源码及接口说明：[微调页面](../ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue)、[回归测试](../ros_mes_front/tests/finetuning-debug.test.mjs)、[接口字段文档 2.4.3](ROS_MES_前后端接口字段文档.md)。
- 验证：前端 test:finetuning **172/172**（新增 8 项，覆盖多轮正负增量/三轴单位、未发不计、重复轮询/人工结论去重、实际反馈动态变化、切臂隔离/重发图纸/旧批次排除、调试固定原点、快照恢复及未知历史、模板字段）；test:drawing **12/12**；含 vue-tsc 的生产构建通过（仍有既有大包体积警告）。后端回归 **223/223**（未改后端）。本次为隔离状态及模拟反馈验证，未连接真机操作。

---

## 2026-11-15（连 ROS 实测发现：下发后「应到」跟着实际位置漂，已修正）

- 现象（现场/连 ROS 实测提出）：图纸模式点「确认下发三轴调整」后，ROS 回传的实际位置一直在变，输入区的「应到」也跟着一起变，看起来目标值在漂、不知道到底要走到哪。
- 原因：`displayAxisTarget()` 一直用 `当前位置 + 输入框微调量` 现算，而“当前位置”取的是实时反馈。批次一登记，机械臂开始动，实际位置每秒刷新，应到就跟着走；批次跑完输入框归零后更明显——应到直接等于当前位置，等于把“到位实测”当成“应到”显示。
- 修正：批次登记即冻结起点。新增 `axisBatchStep()` / `stepExpectedPosition()`，优先取后端 `expected_position`，缺失时按 `start_position + position` 兜底。本轴还没跑完，或跑完但输入框已归零时，应到显示批次冻结值；操作员输入新一轮增量时才回到“当前位置 + 增量”的实时预览。后端没取到起点（`expected_position` 为 null）时显示 `—`，与结果行五段式一致。调试模式不变（起点固定 `0.00`，相对量，不参与冻结）。
- 同一处收敛：结果行 `stepChain()` 改为复用 `stepExpectedPosition()`，应到的兜底算法只保留一份。
- 后端已核实冻结时机：`app/ros/finetuning_batch.py` 在发送每条增量时写入 `start_position` 与 `expected_position`，之后不再重算——实测提交一次模拟批次后，`expected_position` 在 executing/completed 两个阶段都保持 `0 → 1.0` 不变。因此前端不需要另存快照，直接读批次字段即可。
- 验证：前端 `npm run test:finetuning` 164/164（新增 1 项：执行中实际位置 47.25 → 50.00 → 55.40 时「应到」稳定为 `57.25°`；完成后归零仍为 `57.25°`；输入 +2 才变 `59.30°`）、`npm run test:drawing` 12/12、`npm run build` 通过。后端 `expected_position` 冻结行为用模拟批次的真实 HTTP 请求核对。
- `???` 尚未真机验证：真机上“实际位置到达目标后是否还有残余漂移”未测；若固件到位后仍有小幅爬行，「到位实测」与「应到」的差值（偏差）会体现出来，属预期。

---

## 2026-11-15（微调输入区标签去重与图纸基准未锁定拦截，已完成）

- 起因：端到端自测后确认两处显示/放行逻辑问题。① 图纸模式静止时输入区 `初始值` 与 `当前实测` 恒为同一个数（都取 `drawingAxisActual()`，是同一句代码），且 `初始值` 一词在输入区和结果行分别指“现在的实际位置”和“这一批冻结的 start_position”，容易被读成打架。② 图纸模式下基准尚未锁定（`waiting_motion`/`settling`/`failed`）时，`初始值`/`应到` 显示 `—`，但「确认下发三轴调整」仍可点，等于看不到应到就盲发。
- 前端 [FineTuningPage.vue](../ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue)：新增 `axisInitialVisible` / `axisCurrentLabel`，调试模式保留 `初始值: 0.00` + `当前实测`（两个数不同，都有意义），图纸模式只显示 `当前位置` + `应到`，去掉重复行。
- 前端新增 `axisBaselineLocked`：图纸模式下基准未锁定时「确认下发三轴调整」置灰，`confirmAdjustments()` 里再拦一次并提示“图纸基准尚未锁定，暂时算不出应到”。作用域刻意限定为“图纸模式且下发前检查开启”——调试模式起点是固定 `0.00` 不依赖基准；下发前检查关闭时页面本就不显示应到、已有警示条，不应再拿本地观测去拦下发（后端仍自行取起点），否则会变成新的隐性拦截。
- 图纸模式按钮下方的说明同步改写为“图纸下发后需等三轴连续静止 10 秒锁定基准，锁定时「当前位置」与「应到」才有数，未锁定前按钮不可用”。
- 验证：前端 `npm run test:finetuning` 163/163（新增 1 项：未锁定/静止中不可下发、锁定后可下发；图纸模式用例补 `axisInitialVisible=false`、`axisCurrentLabel=当前位置`；调试模式用例补 `axisInitialVisible=true`、`axisCurrentLabel=当前实测`；原有“新会话换图纸后换臂下发”用例改为先锁定基准再下发）、`npm run test:drawing` 12/12、`npm run build` 通过。仅前端渲染与状态机验证，未接真机。
- `???` 真机上“静止满 10 秒”与现场实际停机节拍是否匹配待核实；若现场图纸下发后机械臂长期不停（持续调整），基准可能迟迟锁不上，届时按钮会一直置灰，需要现场确认是否放宽判定窗口。

---

## 2026-11-14（微调页面端到端自测：结论回填与停止说明两处修正，已完成）

- 自测方式：按使用者路径走完全流程——登录 → 连接设置/会话 → 机械臂确认 → 三轴微调下发 → 轮询终态 → 人工判定 → 待核实关闭 → 保存配置/校零保存。对象是本机模拟连接（`ros_mode=mock`、`drawing_mode=mock`、`finetuning_preflight_enabled=true`、连接 revision 25），未接真机。
- 实测覆盖与结果（全部符合预期）：三轴一次下发 `初始 0.00/0.00/0.00 → 微调 +0.50/-0.30/+1.00 → 应到 0.50/-0.30/1.00 → 到位实测同值 → 偏差 0.00`，终态 `completed`；同 `request_id` 重发返回同一批次、改内容 409、同臂在途再下发 409；标记未动写 `outcome=no_motion`+`outcome_by=1`+`outcome_at`、撤销回 `moved`；未发送的轴标记返回 404（没有记录可标）、非法轴名 422、批次不存在 404、缺 `operator_confirmed` 422；`interrupt` 后转 `uncertain` 且保留目标锁，`acknowledge` 后 `active` 查询为空；普通保存配置 200、校零保存 200、旧 `connection_revision` 保存 409、调试模式绑内置模拟图纸 422。
- 修正 1（结论只写进记录表，没写进批次快照）：`_record_outcome()` 原来只更新 `fine_tuning` 行，没有回写 `fine_tuning_batches.progress_json`；而查询接口返回的是快照，于是自动判定的轴 `steps[].outcome` 为空，前端只能落到默认值“已动”——超时或中断的轴会被显示成已动，正好违背“没有到位证据就写待核实”的约定。现在回填结论后一并把 `steps` 写回快照；前端新增 `outcomeLabelOf()` 再按 `status` 兜底（只有 `completed` 才说已动，其余一律待核实），刷新后读旧批次也不会误显示。
- 修正 2（操作者停止被报成急停）：`_check()` 原来把“操作者点了停止后续下发”和“急停/联锁代次真的变化”抛成同一句 `控制联锁或急停状态已变化，结果待核实`，实测点停止后批次说明就是这样，会让人去现场找一个根本没发生的急停。现在 `cancel_requested` 单独说明 `操作者已停止后续下发；已发送动作的结果仍需核实`，只有安全代次变化才报急停/联锁。
- 验证：后端 `python -m unittest discover -s tests` 223/223（新增 3 项：快照带 `moved`、中断轴快照为 `unknown`、停止说明不含“急停”）；前端 `npm run test:finetuning` 162/162（新增 1 项：缺结论按状态兜底）、`npm run test:drawing` 12/12、`npm run build` 通过。以上均为隔离库、测试替身与模拟连接，真机与真实 rosbridge 未验证。
- `???` 自测发现、本次未改的三项：① 页面刷新后 `batchState` 不恢复（会话快照里没有它），批次结果区和「标记未动」按钮一起消失，只能在刷新前补判；要留就得加“查最近一批”接口。② 图纸模式下若基准尚未锁定（`确认并下发` 的锁定窗口内，或下发失败后刷新会话），初始值/应到显示 `—` 而「确认下发三轴调整」仍可点，属于盲发；可把该按钮的可用条件和应到同源。③ 图纸模式静止时初始值与当前实测同值，已在另一条记录说明。

---

## 2026-11-14（修正图纸模式“应到”跳回图纸基准，已完成）

- 现象：图纸下发后（基准已锁定）做微调，下发完成、输入框微调量自动归零时，「应到」立刻跳回图纸固定基准值。截图实测基准 `0.02 / 0.02 / 0.00`，实际 `0.02 / 0.02 / 7.00mm`，伸缩「应到」显示 `0.00mm`，而机械臂实际在 `7.00mm`。
- 原因：[FineTuningPage.vue](../ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue) 的 `displayAxisInitial` / `displayAxisTarget` 在图纸模式下把「初始值」取成 `axisReferencePosition()`（图纸固定基准），应到 = 基准 + 微调量。微调是相对**当前位置**的增量，起点只能是实际位置；微调归零后应到自然等于基准，看起来就是“变回基准值”。
- 修正：图纸模式下初始值与应到的基准改为 ROS 返回的实际位置（新增 `drawingAxisActual()`，基准未锁定时显示 `—`），应到 = 实际位置 + 微调量，与批次结果里的 `初始 → 微调 → 应到` 保持同一坐标。调试模式仍是虚拟起点 `0.00`，未改动。
- 顺带修正横幅文案：`图纸固定基准已锁定，后续微调沿用这组基准` 改为 `图纸固定基准已锁定，微调以实际位置为起点`，不再暗示微调以基准为起点。
- 已知表现：图纸模式下静止时「初始值」与「当前实测」数值相同（起点就是现在的实际位置），只有下发过程中才会分开；如需去掉冗余标签另行确认。
- 验证：前端 `npm run test:finetuning` 161/161（图纸模式用例改为断言基准 47.25、实际 57.30 时初始值 `57.30`，微调归零后应到 `57.30°`、-0.3 时 `57.00°`，基准仍为 `47.25`）、`npm run test:drawing` 12/12、`npm run build` 通过。

---

## 2026-11-14（微调控制台中文标注，已完成）

- 起因：测试微调时后端控制台只有 uvicorn 的英文访问日志（`POST /api/control/finetuning/batches HTTP/1.1" 200 OK`），看不出批次发了哪根轴、起点和应到多少、到没到位，只能回头翻数据库。ROS 节点侧一直是中文标注日志（`📤 模块{mid} 臂{arm_id} | 旋转增量:{...}`），本侧对齐同一风格。
- 后端 [main.py](../ros_mes_hou/app/main.py)：新增 `logging.basicConfig(level=INFO, ...)`。uvicorn 只配置自己的 logger，业务代码走 root，不给 root 加 handler 时 `logger.info` 不输出。同时把 `sys.stdout`/`sys.stderr` 重设为 UTF-8 且 `errors="replace"`：Windows 控制台默认 GBK，日志里的表情会 `UnicodeEncodeError`，足以打断发送流程。
- 后端 [finetuning_batch.py](../ros_mes_hou/app/ros/finetuning_batch.py)：按状态机打点，每行带批次短号——`📋 登记`（模块/臂/各轴增量/模式）、`⏳ 发送前检查`、`📤 发送`（轴号/轴名/增量/起点→应到/记录 id）、`🎯 到位实测`（到位值/偏差/固件自报误差/是否超差）、`📝 结论`（已动或待核实）、`🖊️ 人工判定`（标记未动或撤销，注明只改库不发令）、`✅/⚠️/🚫` 批次终态；异常分支额外打一条 `logger.warning`。
- 日志只加标注，不改判定：放行条件、容差、证据路径、写库时机均未变动。
- 验证：后端 `python -m unittest discover -s tests` 220/220 通过（`logger` 在测试路径里被真实调用，无 `NameError`）；单独验证 UTF-8 重设后表情与中文在管道输出下正常显示。控制台日志不落盘、随进程消失，事后追溯仍以 `fine_tuning` / `fine_tuning_batches` 表为准。
- `???` 未加滚动文件日志，当前只有控制台输出；需要持久化日志时另开一条。

---

## 2026-11-14（微调记录语义重做：应到值 / 到位实测 / 人工未动标记，已完成）

- 起因：与 ROS 侧对齐术语时发现 MES 的“实际值”和 ROS 的“到位实测”不是一回事。旧实现把 `new_value` 当成“实测值”写库，实际写的是 `old_value + position`（发令前推算的应到值），同一行既没有存微调量也没有存到位实测，`id=18 telescopic old=2.0 new=2.0` 就是被读成“没动”的典型：批次数说 `start=2.0 / position=+2.0 / expected=4.0`。前端也因此把“本次增量 / 到位实际增量 / 本次实际转动 / 相差”混着显示，同一个数字出现两三次。
- 术语统一（新老叫法对照，见[接口字段文档](ROS_MES_前后端接口字段文档.md)）：`初始值`=`start_position`（发令前 ≤3 秒的新鲜实测）；`微调量`=`requested_delta`=`position`（输入框值，批次 `progress_json` 同名）；`应到`=`expected_position`=`start_position + position`；`到位实测`=`observed_angle`（到位事件 `angle/100`）；`偏差`=`deviation`=`observed_delta - position`（MES 自算）；`固件自报误差`=`position_error`（固件 `pos_error/100`）。偏差与固件误差来源不同，两个都留。
- 数据库（[models.py](../ros_mes_hou/app/db/models.py)）：`fine_tuning` 表 `new_value` 去掉 NOT NULL 并改存“应到值”，新增 `requested_delta`、`observed_position`、`observed_delta`、`deviation`、`position_error`、`outcome`、`outcome_by`、`outcome_at` 八列。迁移用新增的 [schema.py](../ros_mes_hou/app/db/schema.py)：`ensure_schema()` 在 `create_all` 之后调用，检测到 `new_value` 仍为 NOT NULL 时整表重建（DROP→CREATE→INSERT SELECT→RENAME），否则只补缺失列；可重复执行。启动顺序 `create_all` → `ensure_schema` → `runtime_settings.load()`。
- 记录语义（[finetuning_batch.py](../ros_mes_hou/app/ros/finetuning_batch.py)）：每轴下发仍在 `publish()` 之前写一行（保留 CAN 帧审计），`old_value=start_position`、`requested_delta=position`、`new_value=expected_position`、`notes=batch=<id>; mode=<execution_mode>`（去掉了原来的免责声明）；批次结束时 `_record_outcome()` 按 `record_id` 回填 `observed_position/observed_delta/deviation/position_error`，并把 `outcome` 置为 `moved`（收到到位）或 `unknown`（无到位证据）。`unknown` 覆盖运动超时、中断（`stop_sent`/反馈掉线）、发令前被拦（前置检查失败、`cmd_ack` 拒绝）、反馈断连——没有到位证据就不写“动了”。
- 人工判定（新增 `POST /api/control/finetuning/batches/{batch_id}/axes/{parameter_name}/outcome`）：运动与否需要人看现场，默认按“已动”处理，只有操作员确认没动才点「标记未动」，写 `outcome=no_motion` + `outcome_by` + `outcome_at`，可「撤销」回 `moved`。接口只改数据库，不发送任何运动指令；批次仍在 `queued/checking/executing` 等非终态时返回 409，参数名不在三轴内返回 422。选择标记而不删行，是为了保留“发过这条 CAN 帧”的证据。
- 前端（[FineTuningPage.vue](../ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue)）：输入区三个标签改为`初始值`/`当前实测`/`应到`（应到=初始值+输入框微调量，随输入实时变）；批次结果每轴一行五段式 `初始 → 微调 → 应到 → 到位实测 → 偏差`，每个数只出现一次，缺项显示 `—` 不编造；`step.warning` 收成行尾 ⚠（悬停看原文），固件自报误差、容差、完成证据收进可折叠的“固件自报误差与判定依据”；每轴按终态显示「已动 / 未动（人工） / 待核实」+「标记未动」/「撤销」。
- 图纸模式按 C 方案：图纸下发只显示“实际到位”（锁定基准 + 实际位置），不显示“图纸要求值”——MES 侧拿不到 `calculation_node` 的目标角，而 `kinematics_node` 会给未参与臂写 `[0,0,0]` 占位，与真实 0° 目标不可区分，读它就是编数据。调试模式仍从 0 开始计。
- 偏差算法确认：偏差必须用 `start_position`（本次发令前实测），不能用图纸基准。连续批次本来就该各自收敛，实测 `baseline 47.25° / start 48.60° / +10° → 应到 58.60° / 到位 58.66° / 偏差 +0.06°` 正确；用基准算会假报 +1.41°。
- 验证：后端 `python -m unittest discover -s tests` 220/220（新增 `test_finetuning_record_semantics.py` 12 项，覆盖记录语义、`moved`/`unknown` 回填、标记未动与撤销、非终态 409、非法轴 422、批次不存在 404、迁移重建保数据且可重复执行）；前端 `npm run test:finetuning` 161/161（新增 5 项：五段式只出现一次且缺项不编造、应到=初始+微调、标记未动/撤销且不发运动指令、非终态不显示按钮、图纸模式不出现图纸要求值）、`npm run test:drawing` 12/12、`npm run build` 通过（仅既有包体积提示）。全部为隔离库与测试替身，未接真机。
- `???` 现场需重启后端让 `ensure_schema` 跑一次；`fine_tuning` 与 `fine_tuning_batches` 现有数据已按约定清空（纯开发库），旧行没有 `desired`/`observed` 语义，不要拿旧数据反推结论。`outcome` 的“已动”默认值只是操作便利，不等于设备真的动了——真机验证仍需到位事件或人工确认。

---
## 2026-11-14（人工校零同步 ROS 软件基准，已完成）

- 前端点亮「校准」后再保存配置，后端新增 `axis_zero` 分发，向 `/control/axis_zero` 发布 `IntCmd(module_id=业务模块号, device_id=0, position=[arm])`。业务 `unit_id` 支持 1～5 及 32/64/96/128/160 映射，仅复位目标臂，不影响其他臂；普通配置保存不发布该话题。
- 校零命令先于数据库保存发送，失败返回 HTTP 503 且不保存配置；成功响应增加 `data.ros_zero`。前端提示已同步改为“ROS 校零命令已发送，配置和备注已保存”。接口契约见[接口文档 2.4.2 节](ROS_MES_前后端接口字段文档.md)。
- ROS 旋转、摆动、伸缩节点分别清零目标臂软件位置变量，状态聚合节点清零该臂三轴缓存并恢复基准有效、空闲。该命令只同步 ROS 软件状态，不下发 CAN 运动，也不冒充设备校零回执。
- 四个 ROS 文件及后端适配文件 `py_compile` 通过；模拟 `IntCmd` 验证目标臂归零、其他臂不变、错误设备号及非法臂号不改变状态。校零相关后端 22/22 项、前端微调 155/155 项通过，覆盖消息映射、发布成功、普通保存不发布和发布失败不落库。
- 全量后端运行 205 项，仅旧 `test_runtime_settings` 在当前 Python 3.8 环境因内置 `anext` 不存在报错；前端生产构建仍被其他页面的既有 TypeScript 错误阻塞，本次修改文件未出现在错误列表。
- `???` 现场使用前需重启三轴节点、各臂状态聚合节点及后端服务；真实 rosbridge 接收和真机校零效果待现场核实。

---

## 2026-11-14（批次状态帧缺失快速失败与设备事件证据，已完成）

- 起因：梳理微调链路时确认批次状态机的地基是「周期轴状态帧 + 静止周期位置帧」，而[实测报告](../../docs/机械臂物理状态实测报告_2026-11-07.md)记载运动结束后静默采集 5 秒未观测到任何周期位置帧、轴状态帧或事件帧。若现场固件确实不上报，开启发送前检查的批次会卡满 60 秒才报一句“超时”，无法区分“设备没上报”和“上报了但内容不合格”。
- 后端[批次管理器](../ros_mes_hou/app/ros/finetuning_batch.py)：新增 `status_grace=5.0`。发送前检查开启时，若 5 秒内一帧轴状态帧都收不到，立即以 `blocked` 结束，消息包含状态帧话题名、本批次已收各类帧数、缺新鲜状态/位置的轴号，并提示可关闭“发送前检查”。该快速失败不改变任何放行条件，且未发送任何运动指令。
- 完成判定改为两条证据路径：仍优先“运行→到位→空闲”；当整批从未收到任何轴状态帧时，接受“同轴发送后的有效到位事件 + `stop_reason=1` 正常停止事件”。步骤记录 `completion_evidence`（`run_arrive_idle`/`arrive_stop`）、`run_observed`、`idle_observed`、`stop_observed`，批次消息与逐轴消息明确说明按设备事件判定、未收到运行/空闲状态帧。发送前清空已收旧事件，事件仍要求发生在本次发送之后。
- 超时消息附带本批次已收帧统计（轴状态/位置/到位/停止/回执/故障/限位/压力/陀螺仪各多少帧）与缺失项，用于现场定位“到底缺哪种帧”。
- 前端[微调页](../ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue)：新增“到位 / 停止事件”卡片（最多 20 条、仅本会话、切换机械臂或重新配置时清空），显示 `angle/pos_error/status_bits/flags` 与停止原因；到位事件角度按 0.01°/0.01mm 换算后补全该轴实测值，因此静止无位置帧时“到位后值不更新”的现象可消除。该展示不参与批次判定；`flags` 基准无效或故障/急停位为 1 时降级为警告。
- 对接状态清单更新：ROS 侧口述确认固件会周期上报 `0x0480xx4C`，该行“下位机支持”由“待确认”改为“ROS 侧已确认、MES 真机链路待复核”，并注明[硬件节点](../../robot_control_backend/scripts/hardware_node.py)是纯转发（仅在收到 `GRP=2/DIR=PERIODIC/MSG=3` 时发布，本侧无周期生成）。核对结论：[全流程测试报告](../../docs/ROS_MES_全流程测试报告.md) 的“2Hz 周期位置上报通过”来自 `sim_lower_machine.py` 仿真（该模拟器只发位置/压力/IMU，不发轴状态、到位、停止事件），不能作为固件已上报的证明；[11-07 实测报告](../../docs/机械臂物理状态实测报告_2026-11-07.md) 的 CAN 层静默结论与 ROS 侧反馈不一致，暂按固件版本差异存疑，待真机 `candump`/`rostopic hz` 复核。
- 验证：后端 `python -m unittest discover -s tests` 206/206 通过（新增 3 项：无状态帧快速失败、仅到位+停止事件完成、有状态帧时保持严格证据）；前端 `npm run test:finetuning` 156/156（新增 1 项：到位/停止事件展示与实测值补全）、`npm run test:drawing` 12/12、`npm run build` 通过（仅既有包体积提示）。全部为隔离数据库与测试替身，未接真机。
- `???` 固件是否周期上报 `/hardware/axis_status` 与静止位置帧仍待 ROS/固件方确认；确认前“事件证据”路径只是让现场能继续操作，不能当作固件已支持状态帧的证明。`stop_reason` 取值与作用域、到位 `flags bit0` 由硬件节点强制置位的现状同样待确认。


---

## 2026-11-13（图纸运动后静止十秒锁定固定基准，已完成）

- 用户要求图纸运动结束后连续有效静止 10 秒，将当时三轴当前有效原始值锁为本轮固定基准。普通图纸模式主反馈使用 `raw_current - 固定基准`，保存 `initial/reference_position` 为固定原始值，`reference_source="drawing_settled"`。`requested_delta` 继续保存最近一次命令，批次 `start_position/observed_delta` 继续记录单次动作起点和实测增量。
- 前端按连接版本、SEG、Unit_ID 和图纸 generation 为全部已确认臂分别采集。观测在图纸 POST 前启动，全部相关 POST 成功后可锁定。先观测到位置变化或有效 RUN，再要求三轴连续有效稳定 10 秒，最大采样间隔 3 秒，窗口最大值与最小值之差暂按 0.01°/0.01mm 容差处理。锁定前断链、缺样和坏样重新计时，缺失读数保持未知。
- 真实 ROS 图纸消息只带文件路径，同一会话重新下发图纸时全部已确认臂重新观测。下发成功后，全部已确认臂已有配置中的图纸关联和共享默认图纸同步为本次图纸，使各臂新基准与本轮图纸对应。开启既有会话保持后，固定值与观测状态存入本机快照，已锁定基准刷新续接保留，未锁定状态刷新后重新观察 10 秒，跨端缺少本机快照时基准未知。高频反馈下每约 500ms 保存一次快照，`pagehide` 时立即保存。观测范围为微调页面运行及反馈连接有效期间。
- 整次配置操作通过 generation 与连接版本核验模块确认及图纸响应，连接变更使原操作失效，页面仅接纳当前操作的有效响应。基准观测状态由当前反馈连接的消息及连接事件更新。
- 无图纸调试模式采用 `reference_source="command_start"`，旧配置缺省来源沿该口径。基准采集用于显示及配置保存，微调发送继续沿既有预检开关和联锁流程。详细字段见[接口文档 2.4.3 节](ROS_MES_前后端接口字段文档.md)。
- 本轮前端 `npm run test:finetuning` 155/155 项通过，新增 34 项，包括基准采集逻辑 20 项及实际组件 14 项。图纸测试 12/12 项、全部后端 203/203 项通过，后端新增 4 项，包括基准来源 3 项和校准备注 1 项。类型检查、生产构建通过，构建仅有既有资源包体积提示。
- 软件回归覆盖连续两次 +10° 时相对固定基准累计为 +10°、+20°，HTTP 等待期间及初选非活动臂采样、多臂隔离、失联重新计时、图纸失败、连接变更后的迟到模块确认/图纸响应、新图纸关联已访问与未访问臂，以及固定/未固定快照恢复。验证使用隔离数据与测试替身。
- `???` 固定基准来自本页观测，固件及真机运动范围、连续反馈采样与固定基准效果待现场核实。

---

## 2026-11-13（三轴反馈过期时间调整至一分钟，已完成）

- 微调页三轴从最后一次有效反馈起计时，默认 60 秒后显示「数据已过期」。压力和 IMU 的默认过期时间分别为 10 秒和 5 秒。反馈连接断开时立即标记过期。见[接口文档](ROS_MES_前后端接口字段文档.md)。
- 前端微调回归 121/121 项，生产构建通过。测试覆盖一分钟前后的状态、无效样本和浏览器计时器暂停时保存的反馈状态。

---

## 2026-11-13（配置快照移除未下发草稿，已完成）

- 「保存当前配置」在 `config_json.devices[]` 保存指令增量 `requested_delta` 与相对实测值 `current`。输入框草稿 `adjust` 仅用于页面输入和会话续接，旧客户端传入时由保存接口忽略。已保存快照按原内容读取。
- 微调前端回归 121/121 项、后端配置保存回归 11/11 项通过，验证草稿仍可编辑、新快照省略 `adjust`、旧请求继续保存。

---

## 2026-11-13（微调下发前检查开关，已完成）

- 用户要求关闭微调第一阶段的发送前检查。新增后端持久化布尔配置 `finetuning_preflight_enabled`，默认 true，旧配置缺少字段时补默认值。开关位于“个人中心 → 调试设置 → ROS 通信与微调 → 微调下发前检查”，切换后自动保存，沿用配置版本校验及会话失效流程，需要重新确认机械臂。
- 开启时等待当前机械臂实时有效轴状态与位置。关闭时跳过反馈订阅就绪及发送前状态准备，进入当前轴相对增量发送。批次记录本次开关快照，后续查询按快照解释执行条件。
- 缺少有效同轴起点时，`start_position/expected_position/observed_delta/deviation/current` 相对实测字段保存为 null，原始位置按实际有效反馈记录。发送后完成确认依据同轴运行、有效到位事件和空闲组合推进，等待上限 60 秒。缺少完成证据时转 `uncertain`，暂停后续轴并保留目标锁。
- 字段、默认值及两阶段处理见[接口文档 2.4.1 与 2.6 节](ROS_MES_前后端接口字段文档.md)。前端微调相关测试 121/121 项通过，本次新增 10 项，覆盖设置 7 项及微调页 3 项。图纸测试 12/12 项、全部后端 199/199 项通过，后端本次新增 12 项。类型检查、生产构建及差异检查通过，软件验证使用隔离数据库与测试替身。
- 已按用户要求通过既有 `RuntimeSettings.update` 将本机运行配置设为 `finetuning_preflight_enabled=false`，配置版本由 19 更新为 20，应用时当前无锁定批次。后端重启后 HTTP 200，实际反馈 WebSocket 的 `connection_revision=20` 与落库配置一致。新安装及缺少该字段的旧配置默认值为 true。
- 本轮实际操作范围为配置更新、服务加载及隔离软件验证。
- `???` 真机执行及现场反馈结果待核实。

---

## 2026-11-13（配置快照保存指令增量，已完成）

- 「保存当前配置」在 `config_json.devices[]` 写入各轴最近一次进入下发流程的 `requested_delta`，与保存时的相对实测值 `current` 同行记录。各轴数据随切臂和会话快照保存。旧客户端可省略该字段，SQLite 表结构沿用现有配置快照。见[接口文档 2.4.3 节](ROS_MES_前后端接口字段文档.md)。
- 微调前端回归 111/111 项、后端回归 187/187 项，前端类型检查与生产构建通过。回归使用测试替身与隔离数据库，验证输入清零或填入新草稿后仍保存原指令增量，以及旧请求省略字段时保存为 null。

---

## 2026-11-13（微调等待超时延长至一分钟，已完成）

- 微调每轴发送前的状态准备等待上限调整为 60 秒，单轴动作完成等待上限为 60 秒。首轴的反馈订阅就绪与有效状态准备共用一个截止时间，后续每轴重新建立状态准备窗口。
- 超时后由既有批次状态记录发送前受阻或发送后待核实，已尝试发送的动作保留目标锁。计时验证使用隔离数据库、模拟反馈和受控业务时钟。
- 新增 4 项回归，覆盖默认 60 秒、模拟经过 11 秒后继续执行、状态准备累计超过 60 秒即超时，以及通道就绪超时提示。批次相关 28/28 项、全部后端 187/187 项测试通过，差异检查通过。本机后端已重启，接口健康检查 HTTP 200；源代码默认状态准备与运动完成等待均为 60 秒。真机等待过程待现场验证。

---

## 2026-11-13（相对角度显示与到位提示，已完成）

- 用户确认每次输入代表从当前位置继续转动指定角度。例如原始位置 12° 连续两次下发 +10°，原始位置依次为 22°、32°，每次实际相对转动均为 +10°。
- 后端 [finetuning_batch.py](../ros_mes_hou/app/ros/finetuning_batch.py) 为各轴记录发令前 `start_position`，以 `observed_angle - start_position` 生成 `observed_delta`，并以实际增量减指令增量记录 `deviation`。到位提示采用本次实际转动/移动、指令增量、差值和对应 °/mm 单位。历史批次查询响应通过既有 `expected_position/position/observed_angle` 恢复相对字段及提示。原始位置字段继续用于兼容与排查。
- 前端 [FineTuningPage.vue](../ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue) 将三轴主反馈改为本次实际转动/移动，按各轴最近指令起点换算。新请求仅重建参与轴参考点，后端起点首次建立后等待下一条有效同轴遥测再显示相对值。切臂与会话续接保留各轴参考点及历史/过期标记，快照合并当前机械臂最新读数、IMU 与接收标记。缺少可恢复参考点的旧快照显示 `—` 和“等待本次下发”。
- 旧版本机已完成批次缓存恢复时自动只读查询相对结果，查询期间移除旧位置提示，保留未提交草稿。
- 配置保存通过 [finetuning.py](../ros_mes_hou/app/schemas/finetuning.py) 新增可选的 `position_mode/reference_position/raw_current`，新页面三轴按 `relative` 保存相对 `current` 及原始反馈，旧客户端省略模式时默认 `raw`。字段和公式见[接口文档 2.4.3 节](ROS_MES_前后端接口字段文档.md)。
- 2026-11-13 本机软件验证通过。前端 `npm run test:finetuning` 111/111 项，新增 11 项，图纸 `npm run test:drawing` 12/12 项。全后端 183/183 项，新增 10 项。类型检查及生产构建通过，构建仅有现有资源包体积提示。验证使用内存数据库和测试替身。
- 本机 `127.0.0.1:8000` 后端已重启，HTTP 200 且新相对配置字段 schema 已确认加载，前端 5173 开发服务运行。
- `???` 现场原始反馈 5/0 跳变来源待确认。真机版本、反馈基准与实际相对运动结果待现场核实。

---

## 2026-11-11（到位误差容差改为“只提示、不阻止”，已完成）

- 背景：另一侧排查到批次 `expected_position=3.15` 而实际到位 3.60°，差 0.45° 超出 0.2° 容差，60 秒后转 `uncertain` 并保留 `target_locked`，导致前端一直警告、下发按钮禁用。用户决定：**去掉到位容差这个判定条件，误差过大可以弹警告，但不能限制下发**。
- 后端 [finetuning_batch.py](../ros_mes_hou/app/ros/finetuning_batch.py)：`arrived` 只保留硬条件（收到到位事件、`status_bits & 4`、`flags & 1`、无超位/故障、带 angle 与 pos_error）；角度差与 `pos_error` 超阈值时写入 `steps[].deviation / observed_angle / position_error / warning`，该轴仍记 `completed`，继续下一轴；批次完成消息追加“N 个轴到位误差超出容差，已记录提示但未阻止下发”，`unlock=True` 照常解锁。
- 前端 [FineTuningPage.vue](../ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue)：批次面板在对应轴后面用琥珀色显示 warning 文案；有 warning 时完成提示条改为黄色；每个批次只弹一次「到位误差超出容差，不影响后续下发」的 toast（`warnedDeviationBatches` 去重，避免每秒轮询重复）。`FineTuningBatch.steps` 类型补 `expected_position/observed_angle/deviation/position_error/warning`。
- 保留的硬判定（未放松）：没观测到 RUN → 仍按待核实；完全没收到到位事件 → 60 秒超时转 `uncertain` 并保留锁；限位/故障/失压/并行运动 → 停止后续下发。
- 验证（2026-11-11 21:24，本机 Windows）：
  - 后端 `test_finetuning_batch.py` **16 条 OK**（新增 2 条：到位超差 0.45° 仍记 completed 且带 warning；超差批次 completed + 解锁且可立刻开下一批）；全量 **Ran 173, OK**。
  - 前端 `npm run test:finetuning` **100 pass / 0 fail**（新增 1 条：超差完成后 busy=false、状态 completed、弹一次 warning）；`vue-tsc` 与 `npm run build` 通过。
  - 运行中的后端已重启（`--reload` 实测未生效，改为不带 reload 启动；启动时把旧 worker 进程一并清理）。
- `???` 风险与未验证：容差不再拦截后，**真机"实际没到位"也会被记成完成**，只剩提示；是否接受由现场按 `warning` 判断。真机未验证超差场景的实际表现。

---

## 2026-11-11（微调页「刷新执行状态」补回执，已完成）

- 用户反馈走查：微调页点「刷新执行状态」像没反应。查后端日志确认按钮**确实在调接口**：`GET /api/control/finetuning/batches/{id}` 连续 5 次 200。原因是批次已 `completed`，返回内容与页面完全一致，前端既无重绘差异也无任何提示，属于纯反馈缺失。
- 前端 [FineTuningPage.vue](../ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue)：`pollBatch` 增加 `silent` 参数（自动轮询默认静默），模板改为 `@click="pollBatch(false)"`；手动点击后按批次状态弹一次「已刷新 · 本批次各轴已完成 · 21:13:05」。另补四种提示：正在刷新、当前没有批次、无 ROS 模拟批次、查询失败（并保留“未重发任何指令”的措辞）。后端未改动。
- 验证：`npm run test:finetuning` **99 pass / 0 fail**（新增 1 条：手动刷新会弹出状态回执）；`vue-tsc` 与 `npm run build` 通过。

---

## 2026-11-11（局部停新增“臂停”一级 + 侧栏弹窗下拉不可选修复，已完成）

- 用户反馈两点：① 侧栏弹窗里「模块 / 机械臂」下拉点不开；② 现场只需要“停一整台机械臂”，不需要轴级选择。
- 下拉打不开的根因：`LocalStopPanel` 的 `el-dialog` 写了 `:z-index="100002"`，Element Plus 的 Select 面板按 2000 段分配层级，被压在弹窗下面（DOM 存在但看不见、点不到）。移除自定义 `z-index`、交回组件库分配后正常。
- 后端新增 `scope=arm`（臂停）：`LocalStopRequest.scope` 增加 `arm`，`device_id` 传臂号 1~5；[rosbridge.publish_local_stop](../ros_mes_hou/app/ros/rosbridge.py) 对该臂 3 个轴号各发一帧 `position=[0x0C, 1]`；`validate_target` 增加 1~5 校验；`stop_holds.blocked` 用 `(axis-1)//3+1` 反推臂号匹配；`BatchManager.hold_target` 新增 `axes` 参数，臂停只命中该臂自己的批次，不再误伤同模块其他臂。
- 前端：侧栏弹窗「停哪一级」改为 **整模块 / 整个机械臂**，去掉轴下拉；`scope=arm` 时 `device_id = armIndexFromUnitId(unitId)`（臂号，不是 V2 轴号）。微调页姿态卡片内的「单轴停」三个按钮保留，现场调单轴仍在原地。
- 验证（2026-11-11 20:58，本机 Windows）：
  - 后端 `test_local_stop.py`：**Ran 20, OK**（新增 5 条：臂停记录与报文、臂号 0/6/15 拒发 422、臂锁只锁该臂 3 轴、臂停发 3 帧 4/5/6、臂停不误伤其他臂批次）；全量 `Ran 171, OK`。
  - 前端 `npm run test:finetuning`：**98 pass / 0 fail**（面板用例改为断言 `scope=arm` 且 `device_id` 是臂号）。
  - 运行中的后端已热重载，`/api/control/stop/holds` 401（需登录）、`/docs` 200，服务正常。
- `???` 未验证：真机未验证 3 帧 `0x0C` 能否整体停住、固件是否按轴锁存；下拉层级只在代码层修正，未在浏览器实际点选确认。
- 21:15 界面微调（仅侧栏底部急停区）：两行按钮统一 42px 高、13px 字号、10px 圆角、10px 间距，中间加 1px 细分隔线；修正 Element Plus 相邻 `el-button` 默认 `margin-left: 12px` 把第二个按钮顶出侧栏的问题；局部停数量角标改为按钮右上角绝对定位，不再把按钮文字挤偏；「停模块」按钮补一个琥珀色小圆点，与整机急停的白色脉冲点形成层级区分。前端 98 项测试与 `npm run build` 仍通过。

---

## 2026-11-11（局部停入口上移到侧栏，已完成）

- 用户反馈：模块停藏在微调页，「在别的页面想要马上停止模块还得跑到微调页面去」，分级急停失去意义。按确认口径改为：入口并入侧栏底部急停区、弹窗默认预选当前微调会话模块、模块停与单轴停都搬上去、微调页工具栏「停本模块」删除。
- 新增 [LocalStopPanel.vue](../ros_mes_front/src/components/Main/LocalStopPanel.vue)：弹窗内选模块（`GET /device/`）→ 整模块 / 单轴（再选机械臂 `GET /unit/by_device/{id}` 与轴）→ 二次确认后调 `POST /control/stop`；轴号由 `armIndexFromUnitId` + `axisDeviceId` 换算，不在前端硬编码。打开时读 `GET /control/session` 预选会话模块（无会话则手动选），并读 `GET /control/stop/holds` 列出生效记录、支持逐条清除（`POST /control/stop/clear?module_id=`）。轮询 8 秒，记录数通过 `count` 事件回传给侧栏做角标。
- 侧栏 [AsidePage.vue](../ros_mes_front/src/components/Main/AsidePage.vue)：底部改为上下两块——上「停模块 / 停轴」（橙描边，有记录时显示红色数量角标；侧栏折叠显示「停」），下仍是长按两秒的全局急停；弹窗组件挂在侧栏，跨页面可用。
- 微调页 [FineTuningPage.vue](../ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue)：删除工具栏「停本模块」及 `stopModule`，模块停统一走侧栏；姿态卡片内的「单轴停」和局部停红色横幅/清除按钮保留（现场调单轴时仍在原地，且页面需要显示为何下发被禁用）。
- 连接版本：弹窗不带会虚构版本号，改为使用 `GET /control/stop/holds` 返回的 `connection_revision` 随停指令提交，版本漂移时后端仍会 409。
- 后端未重启时的表现：`/control/stop/holds` 或 `/control/session` 返回 404 时，弹窗内直接提示“后端没有加载局部停接口，请用最新代码重启后端”，不再只剩一个空列表加两条 `Not Found` 提示；模块列表仍正常可用。已用 19:36 启动的旧进程复现并定位（新进程代码里路由齐全）。
- 验证（2026-11-11 20:40，本机 Windows，Node 22.22.2）：
  - 前端 `npm run test:finetuning`：**98 pass / 0 fail**（新增 `tests/local-stop-panel.test.mjs` 7 条：会话模块预选与机械臂加载、模块停报文、单轴停轴号换算、无模块/机械臂时拒发、记录回传与按模块清除、发送失败仍刷新记录、后端缺接口时提示重启）；微调页用例改为断言「本页不再有停本模块、单轴停与横幅仍在」，原模块停用例移入新文件。
  - `npm run build`：两套 `vue-tsc` 通过，vite 构建成功（仅既有包体积提示）。
  - 后端未改动，未重跑后端套件；`POST /control/stop` 报文形态与既有用例一致。
- `???` 未验证：未做浏览器实际点击；弹窗在真实数据（多模块、多臂、无会话）下的预选表现未现场确认；从任务管理页停模块后，微调页横幅依赖下一次 8 秒轮询才更新。

---

## 2026-11-11（基准初始值固定 0 + 校准标记，已完成）

- 需求口径（用户确认）：下位机与 ROS 都不回传轴初始值，三轴基准初始值统一按 **0**；「校准」**不是**下发归零动作，而是"点亮后影响下一次保存"的标记，用来在数据库备注里区分"校零值"和"微调值"。下发按钮保持原样，不拆成逐轴按钮。
- 前端 [FineTuningPage.vue](../ros_mes_front/src/components/Main/ModulePage/FineTuningPage.vue)：三轴 `initialLocked` 恒 true、`initial` 恒 0，`updateAxisCurrent` 只更新 `current` 不覆盖基准；文案「初始值: —」→「基准初始值: 0.00」；卡片头 `保存当前配置` 左侧新增「校准」切换按钮（`warning`/`info` 两态），点亮时显示「保存时备注记为校零」；保存请求新增 `calibrated`、`notes`，备注含机械臂号、三轴基准值、保存时间；保存成功自动熄灭，保存失败保持点亮以便重试；`resetControlState`（换臂/重新配置）清零，不串到别的臂。
- 后端：`FineTuningConfigCreate` 新增 `calibrated: bool = False`、`notes: Optional[str]`（≤1000 字）；[crud/finetuning.py](../ros_mes_hou/app/crud/finetuning.py) 把 `notes` 写入 `fine_tuning_config.notes`（该列此前一直为 NULL），`calibrated=true` 且未给备注时补默认校零文案。**未改表结构、未加端点、未动下发/ROS 链路**。字段说明见[接口字段文档 2.4.2](ROS_MES_前后端接口字段文档.md#242-基准初始值与校准标记2026-11-11)。
- 与 20:05 那版的口径差异：上一版曾计划"逐轴下发 + 校准按钮自动下发归零 + 新增 `GET /finetuning/config/latest` + 批次 `purpose` 字段"，经用户确认全部作废，代码已还原，工作树不留残留。
- 验证（2026-11-11 20:24，本机 Windows，后端 venv + Node 22.22.2）：
  - 前端 `npm run test:finetuning`：92 pass / 0 fail（新增 1 条校准用例；改 2 处 `initial` 断言：反馈不再写基准、无反馈时保存写 0 而非 null）。
  - 后端 `PYTHONPATH=. python -m unittest discover -s tests`：**Ran 166 tests，OK**（上一轮 163 + 新增 3 条：指定备注落库、只给 `calibrated` 补默认备注、普通保存 notes 为空）。
  - `npx vue-tsc --noEmit -p tsconfig.app.json` 通过；`git diff --check` 无空白问题。
- `???` 未验证/边界：未做浏览器实际点击与真机验证；历史快照的 `notes` 仍为 NULL，只有本轮之后"点亮校准保存"的记录才有校零备注；校准状态不跨刷新保留（刷新后按钮回到未点亮，数据库记录不受影响）。

---

## 2026-11-11（局部停：模块停/单轴停，已完成）

- 用户提出“急停是全部一起急停，想做分级急停”。按范围确认三档：单轴 / 本模块 / 全局。协议早有定义，本轮把模块停与单轴停接到 MES。
- 只读核查 ROS 侧：`softstop_node.py` 只订阅 `/control/softstop`、`/control/softstop_release`，`stop_callback` 固定发 `[0x01]`，因此把局部停发给它会升级成整机全停；而 `hardware_node.py:345` 已实现 `0x08` 模块停（按 `_seg_for(module_id)` 组 `0x08|SEG<<18`）与 `0x0C` 单轴停（先清该轴增量队列）。**未修改 `robot_control_backend`**，后端改为直发 `/arm/cmd_vel`，等价于省掉 softstop_node 一跳。
- 后端：新增 `control_stop_holds` 表与 [局部停管理](../ros_mes_hou/app/ros/stop_holds.py)；`/arm/cmd_vel` 话题键 `arm_cmd`（可用 `ROS_TOPIC_ARM_CMD` 覆盖）；新增 `publish_local_stop`（rosbridge）、`trigger_local_stop`（适配层，基类默认拒绝而不降级为全停）、模拟实现；端点 `POST /control/stop`、`GET /control/stop/holds`、`POST /control/stop/clear`、`POST /control/stop/{id}/clear`。
- 锁定规则：`assert_available` 增加 scope 判断——模块停拦该模块全部下发，轴停只拦 `(arm-1)*3+轴序` 命中的轴，轴号无法判定时按整模块拦截；`BatchManager.hold_target` 把命中的在途批次停止后续下发并转 `uncertain`，沿用既有“已现场核实”关闭流程。全局急停仍写 `control_safety`，与局部停互不影响。
- 先落记录再发送：发送失败（502 或 `state=unknown`）保留 MES 锁，避免操作员以为已停住继续下发。scope 非法、轴号不在 1~15、模块缺少 SEG 映射返回 422；连接版本不符返回 409。
- 前端：微调页工具栏「停本模块」、姿态控制卡片内「单轴停 · 停旋转/停摆动/停伸缩」（轴号来自 `armList.device[i].deviceId`）、局部停红色横幅 + 「清除局部停记录」；受限时「确认下发三轴调整」禁用；进入页面与每 8 秒读取记录，连接配置变更时重新读取。侧栏长按两秒仍是全局急停，未改动。
- 明确边界：协议只有全局 `[0x04]` 解除。清除局部停记录**只恢复 MES 下发能力，不发送解除或运动指令**；设备侧是否锁存由固件决定，恢复运动需现场确认后清除记录并重新下发，界面与文档均写明，不自动重发。
- 验证（2026-11-11，本机 Windows，后端 venv + Node 22.22.2）：
  - 后端 `python -m unittest discover -s tests`：Ran 163 tests，OK（新增 15 项：模块/轴停记录与报文、发送失败保留锁、非法轴号与未映射模块 422、版本不符 409、模块锁只影响本模块、轴锁只影响该轴、轴号换算、清除恢复、记录查询、在途批次命中与否、`/arm/cmd_vel` 报文形态、未知 scope 不发布）。
  - 前端 `npm run test:finetuning`：91 pass / 0 fail（新增 6 项：控件存在、模块停报文、轴停轴号、局部停阻止下发、清除后恢复、其他模块不受影响）。`npm run test:drawing`：12/12 通过。
  - `npm run build`：两套 `vue-tsc` 类型检查通过，vite 生产构建成功，仅有既有资源包体积提示。
- `???` 未测项：真机未验证模块停/单轴停是否真的停住、是否锁存、断电或重新上电后的状态；`0x0C` 与普通增量 12 的区分仅在源码层面核对。多模块并行时“解除只对某个模块生效”在协议层无支持，需固件扩展。
- 过程记录：本轮期间另一会话曾在 `FineTuningPage.vue`、`rosApi.ts` 并发加入“逐轴下发 + 基准校准”，因缺少 `canDispatch/dispatchAxis/baseline*` 实现导致构建失败；对方已自行回退，本次构建在上述回退后通过，本侧未删除任何他人代码。

---

## 2026-11-11（微调会话保持与续接，已完成）

- 用户现场复现：绑定模块后在微调页做一半、切到任务管理等页面再回来，组件状态全部丢失，只能重新走握手弹窗，返回即退回模块选择；而 `module_confirme_node` 的握手要等目标臂重新上电宣告 UID，已绑定的臂不会再次宣告，因此必须断电才能重绑。本轮把“握手结果”升级为可续接的会话记录，避免为了继续微调去断电。
- 后端新增 `control_sessions` 表（`id/module_id/device_id/x/y/seg/unit_ids/connection_revision/creator_id/created_at/last_active_at/invalidated_at/invalid_reason`）与 [会话管理器](../ros_mes_hou/app/ros/control_session.py)。`POST /module/` 握手成功后登记会话并在响应中返回 `session_id`/`session`；登记失败只返回 `session_id=null` 与 `session_error`，不把已完成的物理握手判为失败。新增 `GET /control/session`、`POST /control/session/{id}/resume`、`POST /control/session/{id}/close`。有效期由前端偏好按请求传入（15/30/60 分钟或不限），从最后一次续接滑动，服务端不落库。
- 失效口径：同组号或机械臂有交集的新握手把旧记录标 `superseded`；`runtime_settings.update` 在连接配置变更时批量作废（`connection_changed`）；超过偏好时长 `expired`（判定时落终态）；手动结束 `closed`。急停不使会话失效，下发仍受既有联锁与批次检查。
- 前端新增 [会话 store](../ros_mes_front/src/stores/fineTuningSession.ts)（开关、时长、`sessionStorage` 界面快照）与 [会话接口](../ros_mes_front/src/api/session.ts)。个人中心“调试设置”新增“微调会话保持”面板（开关+时长+当前会话+结束会话）；模块管理页顶部显示进行中会话卡片（模块坐标、机械臂、剩余时间）与“继续微调/结束会话”，**不自动跳转**，避免阻断换模块；微调页挂载时先尝试续接（同一模块、`session` 参数直连），成功后跳过初始化弹窗、用后端返回的 `seg` 恢复反馈归属、有在途批次时恢复轮询，顶部显示“已续接会话 · 未重新握手”。
- 跨端或本机快照丢失时按绑定重建最小状态：机械臂行以当前 `Unit` 数据为准，图纸置空并加载可选列表；为让该状态下可以补发图纸，“下发图纸”按钮的启用条件由 `isReady` 改为“该臂已配置”，`openDrawingDialog` 同步改为检查已配置，避免续接后卡在不能选图也不能下发的死锁。真实模式仍未下发图纸前不能提交调整。
- 验证（2026-11-11，本机 Windows，后端 venv + Node 22.22.2）：
  - 后端 `python -m unittest discover -s tests`：Ran 148 tests，OK（新增 11 项：登记、同组号/同机械臂抢占、连接版本失效、过期落终态、续接滑动有效期、不限时、手动结束、未知会话、空记录、批量作废）。
  - 前端 `npm run test:finetuning`：85 pass / 0 fail（新增 7 项：有效会话续接不发模块确认、快照还原各臂数值、跨模块拒绝续接、显式链接失效告警并回落握手、关闭开关不访问会话接口、握手登记并写快照、结束会话清记录）。`npm run test:drawing`：12/12 通过。
  - `npm run build`：两套 `vue-tsc` 类型检查通过，vite 生产构建成功，仅有既有资源包体积提示。
- `???` 未测项与边界：续接只读 MES 记录，**未经设备复核**；ROS 侧无“查询当前绑定”的对外入口，若节点重启或机械臂断电，MES 无法自动感知，需现场核对。真机续接、断电后状态、刷新/换端恢复均未做设备验证；页面交互只经脚本检查与构建，未做浏览器实际点击。
- 与需求 B（分级急停）无关：本轮未改急停链路，仍只有全局 `0x01`，`0x08` 模块停与 `0x0C` 单轴停仍无入口。

---

## 2026-11-11（角度微调步长与人工解除急停，已完成）

- 按用户确认，底座旋转、摆动输入框采用 0.01° 步长与两位小数，提交增量继续按度传递。单位仍为度（伸缩为 mm），前后端不做单位换算，底层整数编码仍由 ROS 轴节点处理。
- 急停全屏新增“人工解除急停”，操作员现场处理完成后可清除当前环境的 MES 急停记录，成功后关闭全屏。新增登录鉴权业务接口 `POST /api/control/emergency_stop/manual_release`，校验操作员确认、连接版本及急停版本，清除结果持久化。模拟环境同步清除模拟锁存，中断批次继续使用已有现场核实流程。
- 批次闭环沿用既有流程，未新增接口：急停时后端把当前环境在执行批次置 `uncertain` 并保留目标锁，微调页继续显示“已现场核实，关闭待确认批次”；人工解除急停只清联锁记录，不关闭批次、不重发指令，操作者核实并关闭批次后目标锁才释放，新批次重新走实时空闲/无急停检查。
- 验证结果（2026-11-11，本机 Windows，后端 venv + Node 22.22.2）：
  - 后端 `python -m unittest discover -s tests`：Ran 137 tests，OK（含人工解除的持久化、重复清除幂等、迟到确认不清新急停、连接版本变更 409、在途控制 409、真实/模拟隔离、中断批次保留至人工核实、鉴权与字段校验）。
  - 前端 `npm run test:finetuning`：78 pass / 0 fail（含 0.01° 步长与两位小数、小数增量提交不截断，以及人工解除的按钮、防止重复点击、迟到响应、连接变更失效、刷新恢复）。
  - `npm run build`：两套 `vue-tsc` 类型检查通过，vite 生产构建成功，仅有既有资源包体积提示。
  - 实际应用 `app.main:app` 已注册 `/api/control/emergency_stop/manual_release`，与前端 `baseURL=/api` 拼接结果一致。
- `???` 未测项：真实 ROS/CAN 与机械臂急停、解除、到位反馈仍未做真机验证；本地页面按钮与文案只经脚本检查和生产构建，未做浏览器实际点击。上述结果只证明代码路径与模拟行为，不能当作设备已停或急停已解除的证据。
- 本机 `.env.development`（`VITE_DEBUG_NO_ROS=true`）属上一轮本地调试改动，未纳入本次提交；真机验证前需改回 `false`。

---

## 2026-11-07（急停按钮对齐与发布检查，已完成）

- 急停全屏的两个操作按钮改为同一居中布局，统一高度、字号、内边距和间距，去掉解除按钮独有的顶部外边距；窄屏改为上下等宽排列，并限制内容宽度。
- 类型检查及生产构建通过，仅有现有资源包体积提示。自动页面截图检查因无法确认 Windows 浏览器地址而停止，本次排版尚未完成截图复核；不影响此前隔离浏览器已验证的控制流程。
- 发布核查保留本机 `.env.development` 修改，不提交运行数据库、构建输出或临时测试产物；提交范围限于本轮 `mes_web/` 前后端代码、测试及配套文档。真实 ROS/CAN/设备联调仍未验证。

---

## 2026-11-07（空库模拟、图纸设置与历史急停修正，已完成）

- 用户复现空图纸库被要求导入、未点击急停却出现全屏。只读核查：当前运行日志新急停 POST 为 0，真实联锁保留旧 stop_unknown；前端轮询把历史记录直接当作全屏触发，未再次发送急停。
- 已修正历史状态显示：历史/其他窗口状态只显示持续提示，不清除真实锁、不自动发送任何控制；全屏仅由主动长按或手动查看打开，并可返回页面保留联锁。已关闭全屏时，解除失败或状态轮询不会再次弹出遮罩；真实解除发送成功仍为设备状态待确认。
- 图纸设置合并为“不使用图纸/模拟下发/真实下发”，去掉独立跳过开关；三者由后端持久化配置统一管理，刷新不再恢复另一套前端临时开关。不使用图纸时仍须确认机械臂，但跳过图纸选择、下发和三视图。
- 新增 GET `/drawing/?for_tuning=true` 的微调选择用途。mock 模式提供后端内置示例，正式图纸库为零条也可完整调试；普通图纸管理不显示此项，不向正式图纸表写入假记录。图纸下发及配置保存明确传 `drawing_source=builtin_mock/drawing_id=null`，只允许当前 mock 模式；真实空库仍要求导入正式图纸。配置保存与图纸请求均核验会话连接版本。
- 后端补充来源参数类型校验：`drawing_source` 为对象/数组等非法值时返回 422，避免集合判断触发 500。来源组合、过期版本、skip 模式禁发和真实/模拟急停隔离加入回归。
- 隔离浏览器已从真实登录、零条正式图纸、真实历史 stop_unknown 开始验证：刷新和切换到真实环境仅显示提示，没有自动发送新急停；mock 下双机械臂内置图纸确认、三轴编辑时零批次请求、一次确认登记一个批次并完成三轴、保存内置来源及 null 图纸编号通过。无图纸模式不下发图纸且可保存；主动模拟急停后刷新只显示提示，手动查看并解除成功；真实空库仍提示导入且不展示模拟示例。
- 浏览器另发现切换机械臂后残留上一臂批次详情，已增加批次和 ACK 提示的按臂保存/恢复及旧查询结果身份保护；新会话清除旧臂缓存，防止迟到响应覆盖新批次或其他机械臂。最终浏览器复测通过：切至 B 不显示 A 记录，切回 A 恢复其记录；另确认一次单轴调整用于切臂回归，整轮共两个完成的模拟批次，没有刷新重发。
- 本轮急停请求核对：仅主动长按一次产生一次急停 POST，手动解除一次产生一次解除 POST；刷新及切到真实环境没有新急停请求。真实联锁 id=1 始终保留 stop_unknown/generation=8，模拟联锁 id=2 解除后为 clear，未用模拟成功清除真实记录。
- 最终自动检查通过：前端微调/急停/请求/连接配置 68/68 项（原 55 项加切臂、新会话和竞态/ACK 回归 13 项）、图纸 12/12 项、后端 129/129 项；类型检查及生产构建通过，仅有现有资源包体积提示。
- 自测使用隔离 SQLite、真实业务路由/JWT 和禁止真实设备调用的测试环境；正式图纸表保持零条，未写运行库业务记录，未连接真实 ROS/串口，不以模拟结果宣称真机通过。临时测试进程、脚本及 SQLite 已清理，截图和诊断 JSON 留在外部任务产物目录。
- 本地后端已重启，8000 后端与 5173 前端均正常，新接口描述中的 for_tuning 和 drawing_source 可读取；服务保留供用户继续测试。代码仍在本地，未提交或上传 GitHub。

---

## 2026-11-06（页面配置真实/模拟连接，本地实现已完成）

- 根据用户确认，在现有调试设置中增加 ROS 通信/微调、图纸下发、急停及解除的手动模式选择和地址输入；不增加批量切换、测试连接或保存按钮，逐项自动应用。
- 先记录接口文档 §2.6，再实现后端统一配置、模拟传输及来源隔离。保留跳过图纸绑定；前端业务请求走后端，逐轴模拟运行/到位，模拟急停解除成功可退出遮罩，真实模式不伪造成功。
- 急停遮罩可打开同一配置面板；模拟与真实状态隔离，真实下发要求真实急停，存在执行/待核实批次时禁止更改连接。不操作真实设备，不修改 ROS 节点或消息。
- 已实现 GET/PATCH `/control/debug-settings`，登录后逐项自动应用模式与地址；版本冲突/在途操作/目标锁定时拒绝覆盖。增加 `ros_debug_settings` 表保存当前服务配置；模式/连接快照复用批次 JSON，控制联锁 id=1/2 分别存真实/模拟，不对既有业务表追加列。首次无保存配置时沿用真实连接，用户在页面手动选择模拟，不自动切换或降级。
- 后端模拟覆盖模块确认、图纸与三视图预览、三轴 RUN/目标到位/空闲、压力、急停及解除；批次与配置保存均经过后端数据库。模拟源显式标记，未生成的 IMU 分量仍等待；重启不恢复动作。ROS 模拟时，串口/硬件/底层数据工具也不执行真实 ROS/串口脚本。
- 模块确认返回连接版本，微调/图纸可核验版本；连接变更使前端旧确认与缓存失效，三视图 URL 也带版本。图纸等待视图期间保持配置快照，真实图纸/微调要求真实急停；两个真实入口分别核验模块确认。急停联锁同时阻止后续模块/图纸下发，模拟解除保留真实联锁。
- 当前自动检查通过：前端微调/急停/请求/连接配置 50 项、图纸 12 项，后端 117 项；Vue/TypeScript 与生产构建通过，仅有现有资源包体积提示。新增覆盖手动自动应用、地址校验、版本冲突、在途锁定、真实/模拟路由、完整后端模拟批次、急停中断不恢复、模拟解除隔离、真实拒绝不伪造成功、旧确认/视图失效及模拟工具不拉真实脚本。
- 隔离浏览器使用本次生产构建、真实业务路由/JWT、独立测试 SQLite 和禁用真实设备调用的模拟适配层。逐项选择/地址移出输入框自动应用、刷新恢复设置通过；模拟急停遮罩能打开同一设置面板，模拟解除成功后正常退出；图纸/三视图模拟、三轴逐轴完成与来源标记、实际配置保存通过。预览期间未连接真实 ROS/串口，未写运行库业务记录；临时服务/数据库/脚本已清理，截图随任务交付。
- 前后端本地服务保留供用户继续测试。运行后端正常启动会补建缺失配置表，未运行根初始化/种子脚本；用户现有环境文件保留，但历史 `VITE_DEBUG_NO_ROS` 已不再截走 API。详细现行契约见接口文档 §2.6；代码仍在本地，未提交或推送 GitHub，真实 ROS/CAN/设备联调未验证。

---

## 2026-11-06（三轴统一确认与急停解除，前后端本地实现已完成）

- 用户已确认三个轴共用一个确认按钮；先在接口文档 §2.4.1 和 §2.5 记录交互、顺序执行、幂等、异常和重启处理，再实施前后端。
- 已接入轴状态、到位、停止、故障/限位五类反馈，反馈订阅从 8 路增至 13 路。后端维护持久化批次和 SEG+arm 目标锁，取得新鲜实测及有效空闲状态后逐轴发送；仅接受 ACK 不推进。故障/限位/非正常停止/失压、断线、急停或超时停止后续下发，结果不明保留锁，不自动重试。普通单轴接口保留兼容，并校验轴号、参数、机械臂及批次锁。
- 前端三轴输入仅修改草稿，一个按钮统一提交非零项；执行中禁止切臂、重配、保存或重复下发。刷新先恢复后端批次，提交响应丢失只按请求号查询；后台重启不恢复旧动作。现场核实关闭仅释放 MES 锁，不解除故障/急停；已发送项不自动重做。
- 解除操作对接已有真实接口，删除遮罩五秒自动恢复；发送与设备确认分开显示。现有 `.env.development` 的用户模拟设置保留，自动验证不访问设备。
- ROS 节点/消息/硬件配置只读；压力均值混样为 ROS 侧待确认问题，本次不把其显示接通冒充计算正确。无设备请求序号时，MES 幂等号不能提供固件级精确回执关联，真机启用需核实反馈及独占条件。
- 新增 `fine_tuning_batches` 和 `control_safety` 表；重启后端由现有 `create_all` 创建缺失表，不重建/清空库，不运行根初始化/种子脚本。批次执行限定单后端 worker；真机使用前必须保证本控制会话独占目标，其他 ROS 流程不能同时运动。接口、字段、默认等待/容差及升级边界见接口文档 §2.4.1、§2.5、§3.1、§10。
- 请求层补充批次接口的登录凭据处理，避免被历史 `/finetuning` 子串白名单误判为免认证；原单轴/配置接口兼容保留。实际 Axios 拦截器测试覆盖批次提交/查询/中止/人工关闭带凭据，缺凭据在发出请求前阻断。
- 自动检查已通过：`npm run test:finetuning` 39 项（微调 31 + 急停侧栏 5 + 请求鉴权 3）、原图纸回归 12 项、后端 `unittest discover -s tests` 99 项。新增覆盖草稿不发、统一提交、锁定/刷新恢复、响应丢失只查询、人工关闭/重配、急停解除失败与成功未确认、顺序完成、ACK 不推进、缺运行/缺状态、错误归属、超时/幂等、故障事件、急停/重启及旧接口/物理编号别名绕锁防护。Vue/TypeScript 检查及生产构建通过，保留既有资源包体积提示。
- 隔离浏览器使用本次生产构建、真实控制路由/批次管理器、内存 SQLite 和模拟设备消息：三个输入调整期间运动发送 0 次；确认后按 1/2/3 轴各发送一次；执行中刷新恢复进度且不重复下发。恢复批次结束后重新加载图纸建立新会话通过；急停解除首次模拟失败时遮罩保留，随后发送成功仍显示设备状态待确认，刷新继续保留提示。页面预览截图随任务交付。
- 证据范围限前后端软件及模拟 ROS 消息，未操作真实 ROS/CAN/设备；到位字段单位、反馈时序、短动作 RUN 可观测性、固件状态及独占条件仍待现场确认。未自动运行现有库初始化或种子脚本。临时预览服务/脚本已清理；本次修改保持本地，未提交或推送 GitHub。

---

## 2026-11-05（微调控件对齐，已完成）

- 仅调整微调页 CSS：三轴标签和输入框使用统一列宽，输入框起始位置与宽度一致；初始值/实际反馈也按固定列对齐，统一垂直居中和行间距。窄屏将控件和反馈分行，避免长反馈状态挤压输入。
- 不改变控制事件、增量语义、调试开关或数据接口；保留用户当前环境配置。
- 验证：`npm run build`（含 Vue/TypeScript 检查）通过；隔离静态预览使用测试接口检查 1280px 和 1024px 窗口，三行输入框均为 150px 宽、左边缘一致，窄窗口反馈自动分行，页面无横向溢出。未调用实际服务的设备控制接口或写入业务数据。构建仍有现有的大体积资源包提示。

---

## 2026-11-05（当前运行库五臂登记补齐，已完成）

- 用户确认模块 17 的既定配置已扩展为五臂；当前代码和设备配置已支持五臂，但运行库仍只有 Unit_ID=32/64/96，缺少现有库的增量补齐步骤。
- 已先对正在使用的仓库根 `ros_database.db` 做 SQLite 在线一致性备份并通过完整性检查。只通过现有设备登记 API 补齐模块 17 的 Unit_ID=128/160 和各八类传感器，已有三臂及其他业务数据保留；不重建数据库、不运行初始化/种子脚本、不下发 ROS 指令。
- 已完成：通过现有 `/api/unit/`、`/api/sensors/` 登记接口新增两臂及 16 条传感器；编号和臂内地址由后端配置生成。模块 17 当前为 Unit_ID=32/64/96/128/160，每臂八条传感器，共 40 条。该结果只说明本地业务登记完成，不代表设备在线、ROS 已绑定或真机已验证。
- 验证：设备树返回一至五号臂，微调使用的 `/api/unit/by_device/17`（含前端 5173 代理）返回五台；四、五号臂的压力业务编号分别为 145、177。与补齐前一致性备份逐表比较，所有原有记录及其他业务表保持不变，仅 Unit/sensors 新增目标记录；数据库 `PRAGMA integrity_check` 为 `ok`。未触发机械臂确认或运动接口。
- 备份：`C:\Users\DOGE\.codex\backups\ROS_MES\20261105_222127_five_arms\ros_database.before_five_arms.db`；同目录保留 `manifest.json`（含备份 SHA-256）及 `repair_result.json`。此次为已确认五臂配置补做现有库增量登记，不改变新模块的登记规则，不自动给其他模块填充设备。

---

## 2026-11-05（文档归属整理与手动微调反馈修正，已完成）

- 已确认计划：仅迁移前后端专属文档至 `mes_web/docs/`，共享三轴契约、ROS/CAN 资料、跨系统报告和整仓历史 ZIP 保持原位置；不新建根 AGENTS，全项目 README 只调整中立导航。前后端任务的代码边界及阅读入口写入 `mes_web/AGENTS.md`。
- 代码修正范围：普通发布结果区分已发送与设备确认；有效反馈按已确认 SEG 和当前机械臂核验，逐轴/压力/IMU记录接收时间并区分等待、更新、历史和过期；坏样本不补零、不终止反馈流；仅展示可可靠归属的 CmdAck 事件，不推断某次请求完成、不自动重发。
- 保留上次未提交的调试模式及保存工作、已完成的 HTTP 回显隔离、模块确认和急停/解除；ROS 执行代码只读。未接入能力和来源/固件不确定性记入前后端对接状态清单。
- 验证计划：实际组件脚本、模拟消息与测试替身覆盖错误确认、跨模块/跨臂、无效零值、等待/过期/断线/缓存、回执归属和原有流程；不自动操作设备或改写现有数据库。完成后补充结果与证据边界。
- 文档整理已完成：接口字段、命名规范、更新日志迁至 `mes_web/docs/`，V1.1 历史适配清单及旧优化报告/UI 原型归入该目录的 `archive/`；旧常用入口保留简短迁移指引。共享三轴契约、两份 CAN 资料、跨系统报告、整仓 ZIP 与部署指南保持原位置，根 README 仅调整中立导航，不新建根 AGENTS；前后端入口及任务边界由 `mes_web/AGENTS.md` 维护。
- 合并重复调试文档：现行流程/配置字段及显示语义归接口文档，原调试测试证据保留在下一条历史日志；移除重复的单功能设计文档，并撤回上次仅由本侧新增到共享三轴清单的调试页面长段，不重写 ROS 协议正文。接口文档移除旧四轴消息/编码大段，改为引用共享契约。
- 本次自动检查已通过：`test:finetuning` 24 项（原 14 项加新增 10 项）、`test:drawing` 12 项、后端 85 项。新增覆盖模块确认缺 SEG、跨模块/臂/类型隔离、非法及非有限样本、逐分量时效、缓存历史/断线、未知实测 null 及快照状态、ACK 归属/不推断完成/不重发、阈值及原无 ROS 模拟。测试使用实际组件逻辑和后端处理函数、模拟连接及隔离数据，不能证明现场固件或设备行为。
- 类型检查和生产构建通过，仅保留既有产物体积提示。CmdAck 只保留页面会话内最多 20 条事件，尚未实现逐请求指令追踪。
- 浏览器复查使用本次生产构建、真实 FastAPI 配置端点和内存 SQLite，ROS 确认与反馈为隔离替身。验证无图纸进入、已确认 SEG 遥测隔离（同号轴的 SEG 7 样本不覆盖模块 17/SEG 0 的 12.5）、逐项等待/更新、暂停消息后过期、切回缓存显示历史、接受及归属待确认的拒绝回执提示。两次配置保存成功，历史状态正确落库，未收到的压力和 IMU y 保存为 null；整个浏览器流程图纸请求 0 次、运动下发 0 次。
- 现行入口/文档的 88 个本地链接及章节锚点检查通过；`git diff --check` 通过。ROS 执行代码、部署配置、共享协议/报告与整仓 ZIP 无变更；未操作真实设备、未写项目现有数据库。临时测试服务与脚本已在验证后清理，截图随任务交付。

---

## 2026-11-05（个人中心调试开关与无图纸微调）

- 按先文档、后代码的顺序新增《微调调试模式设计与验收.md》，明确入口、正常/调试两种流程、配置保存字段和验收边界；同步接口字段文档与三轴版页面流程说明。
- 在现有“个人中心”增加“调试设置”页签，提供“跳过图纸绑定”开关；独立 Pinia 状态跨页共享，刷新、登录或退出后关闭，进入微调时固定模式。模块页及公共页头显示状态，不新增独立设置页。
- 调试模式继续真实模块确认，成功后无需图纸进入微调，不加载图纸列表、不下发图纸、不依赖点云服务；控制、反馈、多臂切换及保存配置继续可用。正常模式仍要求完成图纸下发；`VITE_DEBUG_NO_ROS` 模拟模式保持独立。
- 配置请求模型增加 `is_debug=false` 和可空正整数 `drawing_id`，实际写入既有 `config_json` 并随保存响应返回；调试配置携带图纸编号返回 422。旧客户端不传新增字段仍兼容，不改数据库结构、不补写现有数据。
- 修正相关微调状态：无图纸也可缓存已确认臂，切换恢复正确的压力传感器业务编号；缺少登记传感器时明确提示。微调及保存统一阻止重复提交和请求中切换；发送回显不再覆盖设备实测反馈，成功提示明确为指令发送。保存增加当前 IMU x/y/z，原无 ROS 模拟保存提示未写数据库。
- 验证：新增 `npm run test:finetuning` 14 项、原 `test:drawing` 12 项、后端 69 项测试、前端构建（含 TypeScript 检查）和 `git diff --check` 通过。浏览器使用生产构建、真实配置保存端点及内存数据库，验证个人中心入口、两臂确认与分别保存、调试阶段无图纸请求和刷新恢复正常流程。
- 验证边界：ROS 确认与反馈为隔离替身，未连接真实 rosbridge/ROS/CAN 或操作设备；未写入项目现有数据库，未运行建库脚本。构建仅有既有大包体积提示。

---

## 2026-11-04（图纸分页复查与页面状态修正）

- 在 PR #7 合并版本上完善连续查询处理：仅最新请求可更新列表及加载状态；编辑/删除/导入后的刷新使用最后一次已提交的筛选条件，不采用输入框里尚未查询的文字。
- 复查同页既有导入逻辑，修复“重导某图纸 → 取消 → 新导入”仍携带旧 `drawing_id`、误追加旧图纸版本的问题。显式声明导入目标并在重置时清空，导入中拦截重复提交和切换目标；新图纸导入成功回到第一页，重导保留当前页。
- 新增可重复运行的 `npm run test:drawing`：直接运行实际 Vue 组件脚本、使用模拟 API，覆盖分页、查询乱序、加载状态、错误保留、草稿筛选与已提交筛选分离、导入目标清理及重复提交，共 12 项。修复前测试确认相关问题，修复后全部通过。
- 验证：`npm run test:drawing` 的 12 项回归检查、`npm run build`（含 TypeScript 检查）与 `git diff --check` 全部通过。保留现有列表接口和前端分页方式；测试使用模拟 API，未调用真实后端写接口，未进行浏览器交互验证。构建仅有产物体积提示。

---

## 2026-11-04（合并 PR #7：图纸列表分页）

- 接入 PR #7 的图纸列表分页，默认每页 10 条，可切换 20/50 条；分页总数从当前查询结果计算。
- 合并时补齐查询/重置回到第一页、删除末页最后一项及调整每页条数后的页码回退；导入/编辑/删除后的列表刷新保留当前查询条件。
- 保留主分支真实接口配置（`VITE_USE_MOCK=false`、`VITE_DEBUG_NO_ROS=false`），不采用 PR 中与分页无关的模拟数据开关变更；保留贡献者提交历史。
- 验证：前端 `npm run build`（含 TypeScript 检查）与 `git diff --check` 通过；以实际组件脚本和模拟 API 检查 7 个分页场景（25 条数据分 10/10/5、查询回首页、重置、删除末页最后一项、调整每页条数、编辑/删除刷新保留查询、空列表），全部通过。未进行浏览器交互或真实后端联调。

---

## 2026-11-04（设备管理配置集中到后端）

- 后端 `app/core/device_catalog.py` 集中维护五臂选项、八类传感器及数据库业务编号规则，新增只读接口 `GET /api/device/config`（已完成，本地待审阅）。配置给出可登记范围，不代表数据库已登记相应设备。
- 设备信息管理页删除 `ARM_OPTIONS`、`SENSOR_OPTIONS` 和 `getSensorId` 的本地规则，改读配置生成选项；新增/编辑传感器时由后端生成业务编号及地址。配置失败时提示重试，禁止依赖缺失配置继续操作；新增前等待已登记列表加载，过滤重复选项。
- 写接口校验机械臂是否在配置范围、模块/机械臂归属、传感器类型和显式传入的编号/地址；错误返回 422，重复返回 409。保留旧客户端显式传值的兼容，但数值须与配置一致。软删除后重新新增复用原记录，避免唯一约束冲突。
- `sensor_ID = Unit_ID + offset` 规则留在后端，不属于 ROS 编码；ROS `device_id` 继续由 `deviceEncoding.ts` 按三轴规则生成。修正相关过期注释，未修改机器人控制代码。
- 未修改数据库结构，未运行建库脚本、未补写现有数据。微调页继续使用接口实际返回的已登记机械臂；接口详情见《前后端接口字段文档》§9.3。
- 验证：前端 `npm run build`（含 TypeScript 检查）、后端 `python -m unittest discover -s tests`（64 项，含新增 12 项配置及写接口测试）、`git diff --check` 全部通过。测试对照五臂全部 40 条传感器种子，覆盖编号/地址/类型错误、归属错误、重复登记、跨臂编辑、软删除后重新登记等；测试使用内存数据库，未执行页面交互或真机联调。前端构建仅提示产物体积较大。

---

## 2026-10-30（建库脚本 sqlite_create.py 移回仓库根）

- `mes_web/ros_mes_hou/sqlite_create.py` → 仓库根 `sqlite_create.py`（已完成，`git mv` 重命名追踪，脚本内容未改）
  - 理由：该脚本建的是仓库根的 `ros_database.db`（后端 `DATABASE_URL` 默认 `sqlite:///../../ros_database.db` 指向它），属于整个项目的库初始化，不是后端应用代码；`e1bfe9e` 目录重构前它本来就在仓库根，重构时被一并扫进了 `mes_web/ros_mes_hou/`
  - 脚本内 `_find_project_root()` 未改：从新位置向上第一层即命中 `.git`，`DB_PATH` 仍解析为仓库根，与后端 `app/core/config.py` 的 `PROJECT_ROOT` 判定一致；脚本仍独立可运行，只依赖后端 venv 里的 `passlib`，所以运行时继续用后端 venv 的 Python
  - 同步更新引用：`README.md`（目录表新增脚本一行、第 2 步命令改为 `.\mes_web\ros_mes_hou\venv\Scripts\python.exe .\sqlite_create.py`）、`deploy/deploy_windows.ps1:80`（`$dbScript` 改为 `ROS_MES\sqlite_create.py`）、`deploy/README_DEPLOY.md`（§2 改为在 `ROS_MES` 根执行）、《接口字段文档》§10 注明脚本在仓库根
- `???` 作废提示：2026-10-29 条目里"脚本方式可直接在 `mes_web/ros_mes_hou` 下执行 `python sqlite_create.py`"已不适用，改为在仓库根执行 `python sqlite_create.py`
- 验证：`py_compile sqlite_create.py` 通过；用后端 venv 导入脚本打印 `DB_PATH = D:\...\ROS_MES\ros_database.db`（存在，110,592 B，未被写入）；`git grep sqlite_create` 确认后端 `app/`、`tests/` 无引用，用例不受影响；`git diff --check` 通过（本地 venv 未装 pytest，未跑测试套件）

---

## 2026-10-29（部署文档数据库路径修正 + 工作区残留清理）

- 修正 `deploy/README_DEPLOY.md` §6 配置表中 `DATABASE_URL` 默认值：`sqlite:///../ros_database.db` → `sqlite:///../../ros_database.db`，与 `deploy/config/backend.env` 对齐；并在说明列注明该相对路径按**后端启动时的工作目录**解析，必须在 `mes_web/ros_mes_hou` 下启动 uvicorn（已完成）
  - 背景：旧值少一级，照表格手填 `mes_web/ros_mes_hou/.env` 时会连到 `mes_web/ros_database.db`（空库），`/api/device/` 返回空数组，模块管理页随即报"该坐标模块尚未在设备信息管理中登记，请先添加模块"——ROS 侧联调遇到的就是这个现象，不是前端代码未更新
  - 判别依据：`ModuleManagement.vue:128-134` 用 `DeviceAddress === x*16+y` 匹配设备（(1,1) → 17），卡片徽标显示"等待选择已登记模块"即表示设备列表无此行；`crud/device.py:6-7` 只返回 `del_flag=0` 的行
- 清理工作区残留（两者均被 `.gitignore` 忽略，不产生提交内容）：删除 `e1bfe9e` 目录重构后遗留的空目录 `ROS_MES/ros_mes_hou/`，以及旧 `DATABASE_URL` 相对路径误连产生的 0 字节空库 `mes_web/ros_database.db`；正式库仍为仓库根 `ros_database.db`（110,592 B，`Module_ID=17`、`Unit_ID=32/64/96`）（已完成）
- ??? ROS 侧若已按旧表格生成过 `mes_web/ros_database.db`，需自行删除该空文件并把 `.env` 的 `DATABASE_URL` 改为 `sqlite:///../../ros_database.db`，否则后端仍连空库；脚本方式可直接在 `mes_web/ros_mes_hou` 下执行 `python sqlite_create.py`（幂等，会补 `Module_ID=17` 与各臂 Unit/传感器）
- 验证：仅文档修改与工作区清理，无代码改动；`git diff --check` 通过

---

## 2026-10-28（模块选择与微调切换流程调整）

- 图纸重发及基准的现行规则见 2026-11-13“图纸运动后静止十秒锁定固定基准”条目。重发成功后本会话全部已确认臂共享本次图纸关联，并逐臂重新观测基准。
- 模块管理页恢复为只选择模块坐标，检查登记信息后导航；机械臂选择、握手和图纸下发统一放到微调页弹窗中。
- 首次弹窗可多选 1~5 台机械臂和一张图纸，先以 `unit_ids` 数组调用 `/module/` 完成批量确认，再为确认成功的每台机械臂调用 `/coordination/send` 下发同一张图纸。失败保留弹窗；重新下发当前机械臂图纸时不重复本次已成功的模块确认。
- 微调主页面常驻机械臂切换入口和图纸下发入口，只在本次确认成功的机械臂之间切换；切换机械臂不会再次弹出选择框，页面会恢复当前会话内各自的图纸、三视图和微调状态。请求中禁止切换目标，压力/IMU 与轴反馈按当前机械臂匹配。
- 业务命名、ROS `[100, seg, arm]` 及成功/失败回执不变；后端批量确认能力保留。此前“模块页多选机械臂”的界面安排作为历史记录，由本条取代。
- 验证：前端 `npm run build` 与 `git diff --check` 已通过；无 ROS 模拟不能证明 rosbridge、ROS 节点或真机/CAN 已联调。操作顺序见《ROS_MES_前后端ROS接口清单_三轴版_V2.1》§6.3。

---

## 2026-10-28（SQLite 启动数据库修复）

- 修复后端启动时报 `sqlite3.DatabaseError: database disk image is malformed`：仓库误跟踪的 `ros_database.db-wal`、`ros_database.db-shm` 与本地数据库主文件不一致，已移除版本控制并加入 `.gitignore`。
- 保留并核验主数据库 `ros_database.db`，`PRAGMA integrity_check` 返回 `ok`；当前本地数据为 `Module_ID=17`、`Unit_ID=32/64/96`。
- 修正部署模板 `DATABASE_URL`，从 `mes_web/ros_mes_hou/.env` 使用 `sqlite:///../../ros_database.db` 指向仓库根数据库。

---

## 2026-10-28（模块确认协议分层调整）

- 模块确认前后端业务层与 ROS 下行层分离（已完成）
  - 业务接口继续使用现有 `module_id`、`device_id`、`unit_id/unit_ids` 字段，移除现场不使用的 `station`；当时页面为先选模块和多个机械臂、后端逐个确认（该页面安排已被同日“模块选择与微调切换流程调整”取代）。
  - 后端新增显式 `ROS_MODULE_SEG_MAP` 配置，用于 `module_id → seg`；禁止把业务模块号直接猜作 ROS `seg`，缺少映射时拒绝下发。
  - 后端根据机械臂 `Unit_ID` 映射 ROS `arm=1~5`，向 `/control/module_cmd` 发送 `IntCmd`：`module_id` 原样透传、ROS `device_id=0`、`position=[100, seg, arm]`。
  - 成功/失败回执契约保持不变：成功 `/hardware/module_confirm_success` 的 `position=[100]`，失败 `/hardware/web_module_cmd` 的 `position=[1]`；模块号按业务 `module_id` 匹配。
  - 默认种子代码包含五臂 `Unit_ID=32/64/96/128/160`，部署数据库仍需实际核对；详见《ROS_MES_前后端ROS接口清单_三轴版_V2.1》§6、§7.2。

## 2026-10-25（八）

- 伸缩轴单位契约定稿：**话题边界两向均为 mm，后端零换算**（51 passed 全绿）
  - 经过：ROS 端负责人先口头说"单位 0.01mm"，前端一度按"话题线上 0.01mm"实现（下发 ×100 / 反馈 position_mm）；随后 ROS 端推送 3ed42f3《更新伸缩杆执行层逻辑》，核实 `TelescopicCmd.msg` 注释与节点源码后确认：**0.01mm 是 CAN/下位机层字段单位，ROS 节点内部完成换算，话题边界（下发 /control/adjust_telescopic_cmd、反馈 /hardware/telescope_feedback）两向均为 mm**
  - 结论：与前后端既有语义（伸缩 mm）天然一致，撤销 ×100 / position_mm 预实现；**MM_PER_REV 参数废弃**（ROS 节点不再做 mm↔角度换算）；前端 FineTuningPage 的 position_mm 优先逻辑保留为无害兼容（字段暂无则回退 position）
  - ROS 端同步变化：telescopic_node 增加基准保护（首帧反馈到达前拒绝增量累加）；0~30mm 软限位节点侧执行；超位回执 CmdAck（后端已订阅转发）
  - 交接：伸缩下发/显示今晚联调直接按 mm，无需任何换算

## 2026-10-25（七）

- 测试页通道统一走 rosbridge（ROS1/ROS2 行为一致）+ 同机部署 Python 指南（已完成，**51 passed 全绿**，双模式端到端冒烟通过）
  - 起因：ROS 端负责人将把前后端部署到 ROS 机器上同机自测（不走虚拟网络），而后端锁版依赖要求 Python ≥3.10，干净 venv 里没有 rospy——ROS1 模式的测试页 `send_ros` 原走 rospy 会 503
  - 修正：`_RosbridgeStatusWatcher` 迁入共用层，`/ros/**` 测试通道在 **ROS1/ROS2 两版统一经 rosbridge**（publish_web_cmd + /robot_status 状态订阅），rospy 原生通道降级为 ROS1 历史兼容（随 start_native_node 附带启动）；两份差异表同步更新（测试通道不再是差异项）
  - 冒烟：ROS1 模式（无 rospy 的 venv）send_ros 200 且 bridge 收到 /web_cmd、状态 ros_ready=true；ROS2 模式同通过
  - **同机部署 Python 指南**（已写入 deploy/README_DEPLOY.md）：Ubuntu 24.04（ROS2 机器）系统 Python 3.12 直接可用；Ubuntu 20.04（ROS1 机器）系统 Python 3.8 **不可用**，用 Miniconda/deadsnakes 建独立 3.10+ 环境，勿动系统 Python（Noetic 依赖）
  - 前端：RosTestPage 补工位号输入（station 必传契约的测试页落地），build 通过

## 2026-10-25（六）

- ROS2 测试页通道完成 + 前后端 ROS2 适配全面收口（已完成，**50 passed 全绿**，前端 build 通过，端到端冒烟通过）
  - **新增**：ROS2 适配器补齐测试通道（原任务收窄项）——`/api/ros/send_ros` 在 `ROS_VERSION=2` 下经 rosbridge 发布 `/web_cmd`（std_msgs/String JSON，与 ROS1 rospy 同契约）；`/api/ros/get_ros_status` 由后台常驻线程订阅 `/robot_status` 维护（断线 5s 自动重连，`test_data=true` 标记测试数据，无数据显示 unknown）；`main.py` 增加 shutdown 钩子结束后台连接；rosbridge 不可达时发送接口返回 503（ros.py 同时捕获 RosbridgeError）
  - **前端**：ModuleManagement 增加"工位号"选择（1~15，station 必传契约的 UI 落地），payload 随 `/module/` 下发
  - **端到端冒烟**（本机假 rosbridge，ROS_VERSION=2）：send_ros 200 且 bridge 收到 /web_cmd advertise+publish；连接中 get_ros_status 返回 `ros_ready=true` + 推送状态；杀掉 bridge 后 7s 内 `ros_ready=false`。三种场景全部符合"ROS 测试页接 ROS2"任务验收标准
  - **ROS2 适配就绪清单**：类型串 `pkg/msg/X`、stamp `sec/nanosec`、8 路反馈话题、模块确认握手（station）、急停/解除、测试页通道——全部走 `ROS_VERSION=2` 一键切换，前端除三轴编码外零改动
  - 挂起项不变：MM_PER_REV（等下位机）、大屏 robot_status 数据流（web_data_node 在 ROS 端 launch 中被注释）

## 2026-10-25（五）

- 与 ROS 端负责人确认最后两个待决项（沟通完成，结论已写入三轴版清单）
  - **图纸话题前缀**：ROS 端答复"按接口的来"——话题定为无前缀 `/frontend_pointcloud_topic`，ROS 端自行修正其 `rob_arm.env`；后端零改动，协议不一致②正式闭环。**联调时验证一次"图纸下发 → 三视图"链路**
  - **MM_PER_REV=0.7**：ROS 端确认换算还没测完、真实系数等下位机提供——前端"度→mm"反馈换算**挂起**。拿到真值后的动作（勿忘）：ROS 端改 `rob_arm.env` + `deploy/config/rob_arm.env` 两处，前端用同一系数加换算（三轴版清单 §7.5 已标注状态）

## 2026-10-25（四）

- 确认《三轴版 V2.1 接口清单》为 ROS 对接唯一权威，按文档收尾（已完成，**46 passed 全绿**）
  - **修正**：模块确认 station 改为 **`/module/` 请求体必传**（操作员选组 1~15，缺省 422），删除上一条目里"默认 station=module_id+1"的推导——文档 §7.2 明确由前端选择确认第几组，且 §7.6 确认 module_id 为业务模块号（与 SEG 不同空间），无 0~14 限制
  - **闭环**：协议不一致②（图纸话题）按清单定为无前缀 `/frontend_pointcloud_topic`，后端无需改；ROS 端 rob_arm.env 的 `/control` 前缀值与清单矛盾，待 ROS 端修正
  - **从 ROS 源码补全**（清单未给全的部分）：cmd_ack 枚举=仅超位拒绝（`ack_msg=1, result=3, detail=1上限/2下限`，无成功回执，三轴版清单 §4 已标注）；解除急停契约=发 `/control/softstop_release`（softstop_node 转发 [0x04]）
  - **新增**：`POST /api/control/emergency_stop/release`（急停解除，登录态）；种子数据补齐 5 臂（Unit_ID 128/160，延续每臂 +32；sensor_ID 同规律），`armIndexFromUnitId` 的 3 臂限制随之解除
  - **前端待办**：① 模块锁定页加"确认第几组"选择并把 `station` 带进 `/module/` 请求；② FineTuningPage 按 `cmd_ack`（result=3）提示超位拒绝；③ 伸缩 °→mm 换算（系数待 ROS 确认）
  - **仍待 ROS 端**：① rob_arm.env 图纸话题前缀修正；② MM_PER_REV 真实值（0.7 为假设值）；③（低优先）ROS2 移植时间表/包名/是否继续走 rosbridge
  - 文档结构决定：**不按 ROS1/ROS2 拆两份接口文档**（契约版本无关，双份必然漂移）；三轴版清单末尾新增"§8 ROS1/ROS2 差异速查表"（类型串/stamp 字段/原生通道/部署四项差异 + 对 ROS2 移植的契约要求），代码层差异真相在 `app/ros/profile.py`；部署文档等 ROS2 动工时再在 `deploy/` 单独成文

## 2026-10-25（三）

- 对齐《三轴版 V2.1 接口清单》（ROS 端三轴化，每臂 3 轴，轴号 1~15）（已完成，**45 passed 全绿**，前端 build 通过）
  - 文档已收录进 `docs/ROS_MES_前后端ROS接口清单_三轴版_V2.1.md`（取代旧接口文档的 ROS 部分，旧文档已加横幅）；清单 §7 各项处理状态见该文档标注
  - P0 模块确认：回执等待超时与普通超时分离，默认 35s（`ROS_MODULE_CONFIRM_ACK_WAIT_S`，对齐 ROS 端 30s 等宣告窗口，否则必然 502）
  - P0 三轴化：后端反馈标签表 `(臂-1)*3+关节`（臂1=1/2/3 … 臂5=13/14/15）、微调校验 1~15；前端 `deviceEncoding.ts` 同步（`AXES_PER_ARM=3`、偏移 `{1,2,3}`、臂级 21~25 不变）
  - P1 `/hardware/cmd_ack` 加入反馈流（`data_type=cmd_ack`，透传 `ack_msg/result/detail`）——超位拒绝不再静默丢失
  - **待办交接**：① 前端 ModuleManagement 需让操作员选"确认第几组"并传 `station`（7.2，后端已支持）；② 伸缩反馈 °→mm 换算（7.5，MM_PER_REV=0.7 是假设值，待 ROS 确认）；③ 种子数据仅 3 臂，`armIndexFromUnitId` 无法识别臂 4/5（7.3，需补种子或改映射）；④ 反馈 `module_id` 是 SEG 不是业务模块号（7.6，按 module_id 关联的逻辑会错）
  - **`???` 与 ROS 端核对**：图纸路径话题——三轴版清单写 `/frontend_pointcloud_topic`（无前缀），但已推送的 `rob_arm.env` 仍是 `/control/frontend_pointcloud_topic`，文档与源码矛盾，以哪边为准需 ROS 端确认（此前记录的协议不一致②仍未闭环）

## 2026-10-25（二）

- 整合远端 main（ROS 端 V2.1 更新）并适配新协议（已完成，**全套 40 passed 全绿**）
  - 远端新增：ROS 端会话式模块确认（`module_confirme_node.py` V2.1 + `UidAnnounce/SegAssign/SegConfirm.msg`）、`pressure_avg`/`vacuum_loss` 两路反馈话题、`can_event_log` 表（`sqlite_create.py`，合并时经重命名追踪自动落到 `mes_web/ros_mes_hou/`）
  - 旧路径 `rosbridge_gateway.py` 的远端改动（两路新话题）已移植进 `app/ros/`（profile 话题表 + normalizer 分支 + 反馈流订阅列表）
  - **模块确认契约变更（前端需配合）**：ROS 端 V2.1 要求 `position=[100, station]`，station=工位号 1~15，模块号=SEG=工位-1；后端默认 `station = module_id + 1`（module_id 须在 0~14），前端可在 `/module/` 请求体显式传 `station` 覆盖；`module_id=18` 这类越界值现在构造期就报 422。**前端 ModuleManagement 若下发 x*16+y 的大模块号会被拒，需和 ROS 端对齐模块号→工位映射**（`???` 待确认：前端 x*16+y 编码与 SEG 0~14 的对应关系）
  - 好消息：改动记录 2026-10-25（一）里的协议不一致①（失败码 -1 vs 1）**ROS 端已在 V2.1 修复**（`RESULT_FAILED = 1`）；不一致②（图纸话题 `/control` 前缀）仍未解决
- PR 评审与合并（已完成，合并后全套 43 passed 全绿）
  - **PR #4**（fulan0721：急停地址配置化 + 测试去盘符依赖）→ **已合并**（本地 merge 解决冲突后推送，GitHub 自动标记 merged，队友署名保留）：急停地址修复已被适配层等价实现（保持旧文件删除）；3 个急停新用例移植到 `RosbridgeClient`；`tools/verify_emergency_stop_config.py` 移入 `mes_web/ros_mes_hou/tools/` 并改用适配层接口；`test_coordination_payload` 去盘符改动自动应用、路径按新布局修正为向上 3 级
  - **PR #6**（czyhelp：ROS2 消息通道原型）→ **暂不合并**，已留评审意见：文件放错位置（根目录 vs `robot_control_backend/scripts/` 与 `mes_web/ros_mes_front/`）、个人 ZeroTier IP 硬编码、需基于最新 main（mes_web 重构 + V2.1 握手协议）重做；已向其说明 ROS2 接入后端侧已就绪（`ROS_VERSION=2` 切换即可）
  - 合并远端 main 时发现 ROS 端 V2.1 更新（见上一条），PR 评审基于新结构完成

## 2026-10-25（一）

- 仓库结构调整：前后端归入 `mes_web/`（已完成，全套 27 passed 全绿）
  - `ros_mes_front/`、`ros_mes_hou/` 整目录移入 `mes_web/`，与 `robot_control_backend/`（队友侧，未动）平级；`sqlite_create.py` 移入 `mes_web/ros_mes_hou/`；`ros_database.db` 仍在仓库根（本地文件，git 忽略）
  - 路径逻辑收敛到 `mes_web/ros_mes_hou/app/core/config.py`：新增 `BACKEND_ROOT` / `PROJECT_ROOT`（向上自动查找含 `robot_control_backend` 或 `.git` 的目录，可用环境变量 `PROJECT_ROOT` 覆盖）/ `ROS_SCRIPTS_DIR`（可用环境变量覆盖）；`ros_control.py`、`coordination.py`、`sqlite_create.py` 原先各自向上数层级拼路径的代码统一改为读配置
  - README / deploy 三份文件 / 接口字段文档 / 命名规范中的路径同步更新；`.gitignore` 增加 `.zcode/`
  - `???` 提醒：队友 pull 后需重新 `cd mes_web\ros_mes_hou` 激活 venv；deploy_windows.ps1 的路径约定是"仓库文件夹的上一级 + 显式 `ROS_MES\` 前缀"，未改变
- ROS1/ROS2 适配层拆分（已完成，**全套 35 passed 全绿**，原 27 + 新增 8）
  - 新建 `mes_web/ros_mes_hou/app/ros/`：`profile.py`（ROS1/ROS2 协议差异表：消息类型串 `pkg/X` vs `pkg/msg/X`、stamp 字段 `secs/nsecs` vs `sec/nanosec`、话题表支持 `ROS_TOPIC_<键名>` 环境变量覆盖）、`rosbridge.py`（共用传输层，原 `rosbridge_gateway.py` 泛化 + 急停收编，顺带消灭 `ros_control.py` 硬编码的 `ws://localhost:9010`）、`base.py`（适配器接口 + 子进程工具）、`normalizer.py`（原反馈归一化）、`ros1/`（rospy 原生通道由 `ros_service.py` 迁入）、`ros2/`（预设实现，ROS 端定稿后微调 profile 即可）
  - 工厂 `get_ros_dispatcher()` 读环境变量 `ROS_VERSION`（1/ros1/2/ros2，默认 1）返回适配器单例；端点默认参数改为 `dispatcher=None` 惰性解析，测试注入 DummyDispatcher 的方式不变；对外 API 路径/请求/响应零变化
  - 删除：`app/services/ros_dispatcher.py`（死代码）、`app/services/` 目录整体移除；`WEBSOCKET_URI` 死常量
  - 配置收口：`ROSBRIDGE_URL` 进入 `core/config.py`；`deploy/config/backend.env` 新增 `ROS_VERSION=1`
  - 文档：《接口字段文档》新增"第 12 节 ROS1/ROS2 适配说明"（差异表 + 附录文件索引更新）；README 增适配层说明
  - **记录未修的协议不一致（用户决定本次不修，待与 ROS 端确认）**：① 模块确认失败码——ROS 端 `module_confirme_node` 实际发布 `-1`（`RESULT_FAILED = -1`），后端沿用文档值只识别 `1`，真失败时会等超时而非立即报错；② 图纸路径话题——后端发 `/frontend_pointcloud_topic`，ROS 端 `rob_arm.env` 里 `ROS_TOPIC_FRONTEND_POINTCLOUD=/control/frontend_pointcloud_topic`（`data_process_node` 实际订阅值），文档写的也是无前缀版；两处不一致，需 ROS 端确认现网实际生效的话题后统一

## 2026-10-05（七）

- 文档目录整理（已完成）
  - 新建 `docs/`：4 份活文档移入（接口字段 / 命名规范 / 改动记录 / V1.1 修改清单）；`docs/archive/`：3 份归档（优化建议报告、UI改版预览.html、ROS_MES-v1.0版本代码.zip），均用 `git mv` 保留历史
  - 新增根 `README.md`（项目简介 / 启动方式 / 文档索引 / 分工说明）；`.gitignore` 补充 `.mimosa/`、`.zcodeignore`
  - 归档前已把《优化建议报告》全部未完成 📌 待办搬迁至本文件"后面版本考虑"，未丢项
  - `???` 提醒：交接日志位置变更为 `docs/ROS_MES_前后端改动记录.md`，此后在此更新

## 2026-10-05（六）

- 修复 4 个陈旧测试文件至 V1.1 预期（已完成，**全套 27 passed + 6 subtests 全绿**，此前 13 failed）
  - `test_rosbridge_gateway.py`：喂旧编码 33/41/42/43/49/50 → 改 V2 轴号（臂1 旋转=1/臂2 摆动=6/臂3 伸缩=12、臂级 21），标签断言加"臂N"前缀；新增 1 条用例覆盖"IMU 话题遇非臂级 device_id 回退 FEEDBACK_LABELS"分支
  - `test_control_finetuning_endpoint.py`：旧"请求 2 → 消息 33"换算断言 → V2 透传语义（请求 device_id 原样进消息），三参数分别用规范轴号 1/2/4
  - `test_finetuning_device_fields.py`：payload 补上 V1.1 必填的 module_id/unit_id；crud 签名 username → creater_id；自动参数名断言更新为 `module_18_unit_32_position`
  - `test_emergency_stop_payload.py`：旧载荷（module_id=17/device_id=1/position=[]）→ V2 系统级急停（module_id=0/device_id=0/position=[0x01]）
  - 结论：4 个文件均为断言过期，**未发现 v1.1 后端真 bug**；仅动 tests/，业务代码零改动

## 2026-10-05（五）

- 安全整改：修复 Mimosa 扫描 8 个高危中用户批准的 5 项（已完成，py_compile + 冒烟通过，pytest 无回归）
  - ① 命令注入 `ros_dispatcher.py:53`：`shell=True` → `shlex.split` + `shell=False`。⚠ 行为变化：`ROS_DISPATCH_COMMAND` 现按 shell 词法拆分后直连执行，Windows 路径需用正斜杠/引号（默认未配置该变量，现网不受影响）
  - ② SSRF `coordination.py`：请求点云视图前校验目标 URL 的协议与主机必须与 `POINTCLOUD_VIEW_BASE_URL` 配置完全一致
  - ③④ 路径穿越 `drawing.py` / `user.py`：上传文件写入前增加 `realpath` 包含性断言（最终路径必须仍在上传/头像目录内）
  - ⑥ SQL 拼接 `sqlite_create.py:484`：f-string 循环 → 14 条预构建字面语句（表名无法参数化，逐表列出）
  - **未修（用户决定）**：⑤ `sqlite_create.py:351` 默认密码种子；⑦⑧ robot_control_backend 两处 exec（队友侧，已需转告）
- 发现：后端 13 个测试为 v1.1 之前的陈旧用例（仍在断言旧编码 41/42/43 等），修复前后对照实验确认与本侧改动无关（均 13 failed / 19 passed）
  - `???` 待办：把 `tests/` 更新到 V1.1 预期（FEEDBACK_LABELS 1~20/21~25 等），否则测试套件长期红着失去回归价值
- Mimosa 门禁当晚已失效（插件缓存清空），本次修复后若插件恢复，剩余高危为 ⑤⑦⑧ 三项

## 2026-10-05（四）

- 全部积压改动已提交并推送 GitHub（已完成）
  - `9f2c36b` docs：命名规范 + 交接日志 + 接口文档基准重构版 + V1.1 修改清单执行版
  - `405f888` feat(front)：V1.1 适配（device_id 编码动态化、sensor_id 体系分离、UserInfo 类型对齐接口文档）
  - 推送前队友推入 `b9bc2b7`（仅 robot_control_backend 12 个文件小调整，与本侧零冲突），已 rebase 整合
  - 注：Mimosa 提交门禁当晚不再拦截（插件缓存被清空，疑似插件更新/重装）；`.mimosa/`、`.zcodeignore` 等工具产物仍未提交
- `???` 若门禁恢复：8 个既有高危仍未修复，提交会再次被拦——修复项见 2026-10-05（一）记录

## 2026-10-05（三）

- 修复 `types.ts` 类型与后端实际响应不一致问题（已完成，vue-tsc 通过）
  - `UserInfo`（含 email/phone/status 等后端不存在的字段，模板遗留）删除 → 新增 `UserItem`，字段逐字对齐文档 9.1 的 `user_to_dict`
  - `LoginResponse` 原为 `access_token/token_type`（FastAPI 默认形状，本系统并非如此）→ 改为文档 5.1 的 `account/name/typeId/token/tokenType/headImage/updateTime`
  - `rosApi.ts`：`getUserInfoApi`/`getUserListApi` 返回类型改用 `UserItem`
  - `stores/user.ts`：删除局部假 `UserInfo` 接口，`setUserInfo` 入参改用 `LoginResponse`；去掉对 `data.nickname/data.role/data.avatar`（登录响应中不存在）的兜底
  - **约定：前端类型字段名必须与《接口字段文档》记录的后端字段逐字一致，不允许自行新增/改名**（已存为持久记忆）
- 遗留说明：`profile/me` 编辑提交的字段（name/birthday/sex）与文档一致，未受影响；UserManagement/Profile 字段访问经类型检查验证全部兼容

## 2026-10-05（二）

- 按《前端V1.0到V1.1修改清单》完成前端 V1.1 适配（已完成，vue-tsc 通过）
  - 逐项先核对 V1.1 事实再改：26 项中**已修改 10 项、无需修改 9 项（附证据）、暂缓 7 项**，执行版清单落库见《ROS_MES_前端V1.0到V1.1修改清单.md》
  - 新增 `src/api/deviceEncoding.ts`：V2 轴号编码唯一出处（臂号由 Unit_ID 32/64/96 推算，轴号 = (臂-1)*4+偏移，臂级 21~25）
  - FineTuningPage：三轴 deviceId 动态化、微调下发改用各轴自身 device_id（原 bug：三轴都发模块级 ID）、反馈映射动态构建（删 33/34/35、41/42/43 硬编码）、IMU 判断改按 type、保存配置的 device_id/sensor_id 两套编码分离、sensorId 改从传感器列表获取（原 bug：误取轴 deviceId）
  - noRosDebug：模拟反馈改用 V2 编码（1/2/4、臂级 21）
  - RosTestPage：测试 ID 输入框化，修正 coordination/finetuning 测试 payload 与后端契约不符问题
  - AsidePage：启用急停遮罩（"解除急停(仅调试)"保留，注明生产需权限控制）
  - 单位显示统一：度→°；mm/cm 与 V2 消息定义一致保留
- 清单中暂缓项的依赖条件（后续触发点）：
  - 心跳/急停通知/限位故障处理（P1-08/P1-09/P2-07）→ 等后端 `rosbridge_gateway.py` 订阅 Heartbeat / StopNotification / LimitEvent / AxisFault 话题后在 `applyFeedback` 补分支
  - 轴数动态化（P2-02）、真空吸盘（P2-08）→ 等 V2 规范变更或后端支持

## 2026-10-05

- 同步远端 v1.1（commit `b03b57a`）：拉取队友更新——robot_control_backend 新增 9 个消息定义（Heartbeat、CmdAck、AxisStatus 等）、hardware_node.py 大幅重构（队友侧，背景记录）
  - `???` 后端 `rosbridge_gateway.py` 是否需要适配新增消息类型（如订阅 Heartbeat/CmdAck 用于链路健康监测）——未评估
- 新增《ROS_MES_前后端接口字段文档.md》，并按团队基准《ROS_MES_前后端ROS接口清单》重构（已完成）
  - 基准文档逐项对照代码核验，3 处修正见该文档 8.9 节：finetuning 系列实际免认证；`/hardware/imu_angles` 消息类型实为 TuoLuoYi；web_data_node.py 整文件被注释导致大屏 WS 无数据
- 新增《ROS_MES_前后端命名规范.md》（已完成）
  - 规则从现有代码提炼，含 10 条历史遗留不一致清单；新代码按规范执行，旧代码保持兼容
- Mimosa 深度安全扫描完成（scanId `scan-2026-10-05T08-41-29...`，封印 sha256:2727...）＋ 未修复
  - 前后端范围 6 个高危：`ros_dispatcher.py:53` 命令注入、`coordination.py:39` SSRF、`drawing.py:209` / `user.py:167` 路径穿越、`sqlite_create.py:351` 硬编码凭据、`sqlite_create.py:484` SQL 拼接
  - 队友侧 2 个（需转告）：`robot_control_backend/scripts/rosbridge_wrapper.py:91`、`test/fix_rosbridge.py:23` 代码注入
- git 提交被 Mimosa 门禁拦截：门禁在代理层实现（非 git 钩子，`--no-verify` 无效），存在高危即阻断一切 commit（进行中，阻塞项）
  - 《接口字段文档》重构版已暂存未提交，《命名规范》未跟踪
  - `???` 待决定：手动在终端提交 / 先修复 6 个范围内部高危再重扫
- 已写入持久记忆：分工范围（只动前后端）、基准文档约定、门禁机制

## 遗留问题清单（跨日期跟踪）

- `???` 大屏 WebSocket `/api/ws/ws/robot_status`：数据源 `web_data_node.py` 被整文件注释，前端大屏当前无实时数据。恢复脚本后前端是否需要改动待确认（队友侧脚本）
- ~~FineTuningPage 硬编码 `deviceId: 41/42/43`~~：历史问题已由动态三轴编码解决，2026-11-05 整理时移出当前待办；旧四轴编号不再作为现行依据。
- `???` `/control/finetuning` 免认证路径下写库 `creater_id=1` 写死，无法区分实际操作人
- ~~`types.ts` 登录类型与实际响应不一致~~：当前使用已对齐的 `LoginResponse`，2026-11-05 复核，不再按旧 `UserInfo` 描述重复修改。
- 前后端交互接口已总结完毕 → 见《ROS_MES_前后端接口字段文档.md》（对应 ROS 侧"总结与前端交互的接口"条目）

## 后面版本考虑的事情

> 2026-10-05（七）：《优化建议报告》归档，历史待办曾并入本清单。原报告现位于 [archive/ROS_MES_优化建议报告.md](archive/ROS_MES_优化建议报告.md)，以下仍须以当前代码复核，不能直接视为全部尚未完成。

**安全 / 接口**

- 认证缺口整改（前后端一起改，约半小时）：后端给 `/module`、`/coordination`、`/finetuning`、四层 CRUD、`/dashboard/stats` 等裸奔接口加鉴权；前端 `request.ts` 白名单缩减为 `/login`、`/register`；`/RosTestPage` 仅开发模式开放（原报告 待办1）
- 种子账号 `admin/123456`：部署前改密码（用户决定暂不修 `sqlite_create.py` 的默认密码种子）

**性能**

- 路由懒加载：12 个页面静态 import 打成 1.24MB 单包，改 `() => import(...)` 按路由分包，收益最大（原报告 性能1）
- 同步接口阻塞等待（原报告 性能5，报告认为最值得改）：`coordination /send` 的 5 秒 `time.sleep` 轮询 + `rosbridge_gateway.dispatch()` 每次 `asyncio.run()` 新建连接，并发图纸下发会占满 FastAPI 线程池；改 `async def` + `httpx.AsyncClient` + rosbridge 长连接复用
- 列表分页：图纸列表已于 2026-11-04 完成前端分页及查询状态回归；任务/工作流的数据规模与分页需求另行核查（原报告 性能4），不要重复执行图纸分页旧待办。
- Element Plus 按需引入：`unplugin-vue-components` + `unplugin-auto-import`，产物可减 50%+（原报告 性能3）
- SQLite 并发写入：`create_engine` 加 `timeout: 15` + 开 WAL；多工位部署时迁 MySQL/PostgreSQL（原报告 性能6）

**代码质量**

- 遗留死代码清理：`AddItem.vue`（调用不存在的 `/hardware` 接口）、未被页面调用的 API 封装（`GET /finetuning/`、`GET /drawing/{id}`、`GET /task/{id}` 等）
- work/workflow 写接口参数迁移到 JSON body（现走 query string，与其它模块不一致）
- `on_event("startup")` 已弃用 → 改 FastAPI lifespan 写法（原报告 质量7）
- `datetime.utcnow()` 已弃用 + 时区混用：`security.py`(utcnow) / `user.py`(now+utc) / `login.py`(now 本地) 三处统一为 `datetime.now(timezone.utc)`（原报告 质量8）
- crud 层被绕过：`user.py`/`task.py`/`workflow.py` 在 endpoint 里直接写查询，与 device/unit/sensor 走 crud 层的风格不统一（原报告 质量5）
- 响应格式手工拼接：每接口手写 `{code, message, data}`，建议抽 `ok(data, message)` 帮助函数（原报告 质量6）
- 命名不一致集中重命名（`Modeldescripte`/`Taskdescripte` 拼写、Module↔device 双命名等）：《命名规范》已管住新增代码，存量重命名比赛后统一做（原报告 质量3）
- echarts 依赖：package.json 有 `echarts@^6` 但全项目零 import；要么删掉，要么仪表盘加趋势图（比赛演示加分项，数据源 `/dashboard/stats` 现成）（原报告 性能2）

**已解决（备查）**

- ~~`ros_dispatcher.py` shell=True~~ → 2026-10-05（五）已修
- ~~venv/__pycache__/dist 未忽略~~ → `.gitignore` 已覆盖
