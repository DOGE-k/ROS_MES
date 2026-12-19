# ROS2 移植清单

本清单登记 `mes_web/` 的全部变化，跟踪 ROS2 剩余工作，保留已完成及无需移植的依据。ROS2 专项与 ROS1 来源分开标明。

**维护规则**

1. **全量登记（硬约束）**覆盖 ROS1 线的全部改动，包括功能、修复、字段、接口、页面、配置、脚本、工程、测试及文档。同一事项沿用一条记录，单纯登记或补号不再触发新登记。
2. **按状态列分区**时，以「一、待移植」的首列为准，不能凭功能名或正文的「后端已完成」移走整行。全部完成后将该行移入「二、已完成」，功能列标 ✅，日期填完成日，在说明保留原登记日、完成范围、验证证据和移植提交，来源列保留 ROS1 提交号。只完成一部分时，剩余工作、依赖和待验项留在「一」，已完成部分可在「二」单列并注明边界。不删除历史。纯文档等无需移植的事项直接在「二」标 ➖，写日期、来源和理由。
3. **保留来源**时，待办的「ROS1 位置」或「移植要点」可写 ROS1 来源号，已完成表写在「ROS1 提交」列。未提交先标「工作区未提交」，来源提交后单独补号，按整个 PR 核对。ROS2 专项说明来源性质，不虚构 ROS1 提交号。

**状态图例**

| 标记 | 含义 |
|---|---|
| ⬜ | 未开始 |
| 🔄 | 进行中，保留未完成范围 |
| 🟨 | 历史部分完成标记，仍有待办 |
| ⚠️ | 有阻塞（缺 ROS 侧支持 / 缺 V2 库字段） |
| ✅ | 已完成 |
| ➖ | 无需移植，注明原因（如仅整理文档） |

---

## 一、待移植（⬜ / 🔄 / 🟨 / ⚠️）

| 状态 | 日期 | 功能 | ROS1 位置 | 移植要点 |
|---|---|---|---|---|
| 🔄 | 2026-12-13 | 图纸管理 3D 离线预览 | `mes_web/ros_mes_hou/app/services/drawing_preview.py`、图纸端点与配置、`ros_mes_front/src/components/Main/DrawingManage/`、本地网格、依赖与测试 | ROS1 提交 `a7f230af0b15328ac51d5c4ad376f2179d432c28`。2026-12-14 后端已合入（登录只读预览、全量计算、抽样、NumPy 缺包 503、15/35 cm 分轴阈值与负首格验算），前端 3D 离线预览、本地网格与 `10.0 cm` 零位校准已在分支 `feat/ros2-frontend-3d-preview` 落地（见下方「二、已完成」单列条目）；仍待浏览器真图联调与现场验收。[预览契约、几何与兼容评估](ROS2_图纸3D预览与控制日志.md)，校准见[设计方案](../../mes_web/docs/图纸管理3D预览功能设计方案.md)。 |
| 🟨 | 2026-12-03 | **ROS2 数据库模型 V2.0 改造（模型、五态与 SEG 已适配；旧库升级待处理）** | `ros_mes_hou/app/db/models.py`、`schema.py`、`task.py`、`HardWorkPage.vue`、`TaskManage.vue`、相关测试 | 按用户提供 Excel 落地23表230字段，移除V2护栏；配置外键改存行主键，ROS2模块号直接作为SEG，臂号支持21~25；数据库文档已生成。2026-12-14 已补齐任务五态（`0~4`）+ `Tasks_tracing`（`0~6`）前后端适配与 `HardWorkPage.vue` 模块 `Module_id`（`0~14`）录入；ROS2 专项 #61 复核修复见[改动记录](ROS_MES_前后端改动记录.md)。旧版追踪列必填时禁止自动重建，部署前单独核查历史 0、外键和升级方案。历史四态按[接口文档](ROS_MES_前后端接口字段文档.md)只读核查后另审，历史 V1 数据迁移待独立方案处理。 |
| ⬜ | 2026-12-12 | **`check_schema_drift.py` 补齐索引/外键比对 + 明确运行期 `PRAGMA foreign_keys` 策略** | `mes_web_ros2/ros_mes_hou/app/db/schema.py`、`tools/check_schema_drift.py`、`app/db/database.py` | 现有 `_plan()` 只比列不比索引和外键，无法发现索引/外键漂移；当前脚本与 ORM 的索引/外键现状见已完成区「ROS2 建库脚本收口」行的实测记录；且运行期 SQLite `PRAGMA foreign_keys` 默认为 OFF（不拦截无效外键写入）。需补全索引/外键漂移检测并评估开启 `foreign_keys=ON` 的兼容影响。2026-12-14 仅完成[预览契约、几何与兼容评估](ROS2_图纸3D预览与控制日志.md)，另拆实施（补新图导入复合外键与夹具实证） |
| ⬜ | 2026-12-12 | **微调/模块等端点补齐 `get_current_user` 鉴权与真实操作员入库** | `mes_web_ros2/ros_mes_hou/app/api/endpoints/finetuning.py`、`module.py`、`ros.py`、`sensors_api.py` | 主线既有安全缺口：`finetuning.py` 等接口无登录鉴权且两处硬编码 `creater_id=1`，审计无法追溯真实操作员；需统一补鉴权、落库真实 `current_user.User_id` 并同步前端/测试。2026-12-14 仅完成[预览契约、几何与兼容评估](ROS2_图纸3D预览与控制日志.md)，另拆实施（含 coordination 下发与三视图） |
| ⬜ | 2026-12-12 | **ROS2 前端全面适配 V2 模块/臂/轴编号与新版接口** | `mes_web_ros2/ros_mes_front/src/api/deviceEncoding.ts`、`ModuleManagement.vue`、`FineTuningPage.vue`；`mes_web_ros2/ros_mes_hou/app/api/endpoints/device_api.py`、`unit_api.py` | 局部停、三步工作台、CAN 鉴权 WS、多模块 `bindings[]`、SEG 0、V2 `Unit_id`/`Arm_id`（21~25）与无网格坐标/矩阵外模块可见入口前端适配已在软件侧落地。2026-12-19 微调页已适配 V2 压力登记及 31～35 瞬时压力，见 [ROS2 自身改动记录](ROS_MES_前后端改动记录.md)。仍需核对其余业务页 V2 字段、其余传感器遥测及现场网关消息类型，并纳入真机联调 |
| ⬜ | 2026-12-14 | **【联调通过后】对外 HTTP JSON 字段名按业务域小 PR 收口 + ROS1 打 tag 退场** | `mes_web_ros2/AGENTS.md`、`mes_web_ros2/ros_mes_hou/app/`、`mes_web_ros2/ros_mes_front/src/`、`mes_web/` | 2026-12-14 拍板治理路线：ROS2 联调与功能移植期间**禁止**批量重命名现有对外 HTTP JSON 字段；待 ROS2 真机联调通过后：① 按单业务域/页面拆小 PR 将对外 HTTP 字段收口为[命名规范](ROS_MES_前后端命名规范.md)的小写 `snake_case`（严格区分 `module_id`/`module_row_id`/`module_address`/`arm_id`/`unit_id`，动工前交字段映射表审批、同 PR 清旧名且测试数不降）；② 为 ROS1（`mes_web/`）打 tag 退场，长期维护统一收敛至 `mes_web_ros2/`。 |
| ⚠️ | 2026-12-12 | **【验证边界】PR #45/#47 后端与 2026-12-14 ROS2 前端全链路真实 ROS/真机现场联调待验证** | `mes_web_ros2/ros_mes_hou/app/ros/`、`app/api/endpoints/`；`mes_web_ros2/ros_mes_front/src/`（`canStatus.ts`、`ModuleManagement.vue`、`FineTuningPage.vue`、`MainPage.vue`） | 后端安全加固与前端三步工作台/CAN 监控/局部停/失压归属均仅完成离线软件回归。现场仍需验证 SEG 0 与 14 定向停机、固件锁存与恢复、五臂失压和跨模块隔离，以及 CAN 鉴权 WS 推送、逐台绑定、作业级图纸下发、看门狗进度条与拒收提示。未接入真实 ROS2 节点、`rosbridge` 或设备 |

**登记模板**（新行照这个格式追加，不要另创列）：

```markdown
| ⬜ | YYYY-MM-DD | 功能一句话 | `mes_web/ros_mes_hou/app/...`、`mes_web/ros_mes_front/src/...` | ROS1 提交：工作区未提交。写明剩余工作、依赖和验收条件 |
```

已有行的来源如「ROS1 提交 `0c489f4`」可沿用，移入已完成区时带上来源，勿将 ROS2 实施号当作 ROS1 提交号。

---

## 二、已完成（✅ / ➖）

| 日期 | 功能 | ROS1 提交 | 说明 |
|---|---|---|---|
| 2026-12-14 | ✅ 图纸管理 3D 离线预览前端与 ROS2 `10.0 cm` 零位网格校准（本地软件） | `a7f230af0b15328ac51d5c4ad376f2179d432c28` | 原登记 2026-12-13。对照 ROS1 PR #54 与 ROS2 后端 PR #64（主线 `308fd388`）完成前端移植并经 PR #66 复核加固：新增 `Drawing3DPreviewDialog.vue`、`drawingPreviewHelper.ts`、`drawingPreviewArm.ts`、`drawingPreviewScene.ts`、`drawingPreview.css`、`public/sim/arm_meshes.json`，更新 `DrawingManage.vue`、`rosApi.ts`、`types.ts`、`utils/request.ts`、`package.json`/`package-lock.json`（`three@^0.187.0`、`@types/three@^0.187.0`）与 `tests/drawing-preview.test.mjs`。严格对齐 `GET /api/drawing/{drawing_id}/preview-3d`（Bearer 鉴权只读、无 rosbridge/指令下发、AbortController 取消在途请求、过期令牌迟到 401 不注销新会话、422 字符串/数组 `detail` 仅弹窗单次格式化展示、以 `module_id + arm_index` 组合键区分重复 `unit_id` 并提示逻辑格 17 非硬件 SEG 0~14、臂 1~5 对应 ROS2 21~25）。`drawingPreviewArm.ts` 按行程下限等比缩放底座/肩部/套筒（`bodyScale=0.6359`）并使 `3_Link` 短行程沿套筒内腔分节收短（`minShaftBottomRelPivot=0.5652 cm`），18 组短行程/极限摆动真实网格求交 `1_Link`/`3_Link` 与 `2_Link`/垫片均 0 相交（最小净空 `+0.1516 cm`）；224 组姿态运动学误差 `maxXY=5.96e-15 cm`、`maxZ=1.78e-15 cm`，真实顶点最低 `Z`（套筒 `1.9487`/杆 `2.9113`/垫片 `6.6259 cm`）与真实径向半径（套筒 `3.7744`/杆 `4.1759`/垫片 `4.8631 cm < 5.0 cm`）全过。负首格补格、旋转切图释放与缺 NumPy 503 单次提示经合成数据验证。`test:drawing` 23/23、`test:device-task` 5/5、`test:finetuning` 186/186 与 `npm run build` 均 0 错误通过；浏览器真图联调仍留在「一、待移植」。 |
| 2026-12-14 | ✅ 联调与微调页面离页自动恢复原步骤（同标签页内存工作流 + `/resume` 返回核对，软件） | `d82fe4e4557fa20eed41960df8a48613028863ff` | 原登记 2026-12-09；纯前端改动，无后端/DB 新增字段。移植 `stores/fineTuningSession.ts` 的同标签页内存 `tabWorkflow`（含登录周期 `authEpoch` / `clearForLogout()`）、`ModuleManagement.vue` 02 四态下发/在途防重复/`step2Baselines` 重置 `stableSince`、`FineTuningPage.vue` 03 快照同步与网络异常重试核对、`MainPage.vue` 登出与 `utils/request.ts` 401 清理、`FineTuningSessionSettings.vue` 关闭会话清理（不套 `<keep-alive>`，保持 F5 会话保持默认关闭）；加固 `/resume` 并发代次拦截、卸载后阻断迟到定时器/WS/路由与 `request_id` 交接、关保持带原 URL 冷刷新回归步骤 01（保留显式 `batch_id` 独立活动批次入口）；保留 ROS2 `SEG 0~14`、`parseSeg()`、`controlUnits()`、V2 `Unit_id`/`Arm_id (21~25)` 与无 `/module/seg_map` 语义，并补齐无网格坐标/矩阵外模块可见入口。2026-12-15 补登录切换隔离及用户管理权限失败重试，刷新恢复限本账号、本标签有依据的会话，见[接口说明](ROS_MES_前后端接口字段文档.md)。离线单测 `test:finetuning` 251/251（含 `workbench-nav-restore.test.mjs`）、`test:drawing` 12/12、`test:device-task` 5/5（共 268/268）、`npm run build` 0 错误；真实设备待验。 |
| 2026-12-14 | ✅ 微调进度条与同轴实时位置同步（软件） | `1f559e212838a59ddd9e33231235eee058e05ba9` | 原登记 2026-12-09。移植 `FineTuningPage.vue` 同轴实时位置反馈同步（`batchPositionFeedback`、`applyAxisPositionFeedback`、`batchAxisMatches`、`batchSteps`），严格核对批次/SEG（含 `SEG 0`）/V2 `Arm_id (21~25)`/轴归属与坐标系方向，保留 ROS2 ISO 8601 `started_at` 解析、每秒批次轮询、等待起步与待核实历史采样。`finetuning-debug.test.mjs`（V2 非连续主键与 `Arm_id 21~25`）与 `can-and-overlimit.test.mjs` 离线全通，`npm run build` 0 错误；真实设备待验。 |
| 2026-12-14 | ✅ 微调总量按已完成且未标记未动的轴累计，支持跨模块累计与固定实测原点（软件） | `4c4274118f58415b69dac84aec0929b81c3f3a83` | 原登记 2026-12-08。新增 `src/api/tuningTotals.ts` 并移植 `FineTuningPage.vue` 与 `ModuleManagement.vue` 的 `schemaVersion: 2` 浏览器会话账本（仅本机缓存，无后端/DB 字段改动）：只按 `step.status === 'completed' && step.outcome !== 'no_motion'` 累计、键覆盖 `moduleId:seg:unitId`（含 `SEG 0` 与 V2 `Arm_id 21~25`）、支持跨模块与多臂往返、重下图纸 `excludedBatchIds` 排除旧批次及调试实测固定原点证据链。离线单测 `test:finetuning` 251/251、`npm run build` 0 错误；真实设备待验。 |
| 2026-12-14 | 控制侧结构化业务日志 | `f1d2367` | 逐台绑定、会话生命周期、作业图纸、批次拒绝与轮询降噪。#64 补会话、批次轮询与慢请求、错误级别回归。test_logging_completeness.py 7 项通过，替身覆盖，真机待验。见[预览契约、几何与兼容评估](ROS2_图纸3D预览与控制日志.md) |
| 2026-12-14 | ✅ ROS2 建库脚本收口：唯一入口 `sqlite_create_ros2.py`（默认产物 `<仓库根>/ros_database_v2.db`，本地软件） | ➖ ROS2 专项 | 原登记 2026-12-12。按设计文档 V2.0 §6.1 保留唯一入口 `sqlite_create_ros2.py`，`sqlite_create_v2.py` 已删除；脚本新增守卫：拒绝写入 ROS1 主库名 `ros_database.db`/`ros_database.sqlite`/`ros_database.sqlite3`（除非 `--force`），并以 `EXPECTED_TABLE_COUNT=23` 校验表数。后端启动前新增只读防呆（旧 V1 结构库与缺库/0 字节/空库拦截）与跨组契约测试。**索引/外键现状以 2026-12-14 临时库实测为准**：脚本显式建 3 个索引（`idx_sensor_logs_sensor_time`、`idx_event_time`、`idx_event_device`），ORM 声明 21 个 `ix_*` 索引（启动 `ensure_schema()` 会全部补齐，其中 `ix_sensor_logs_sensor_time` 与脚本 `idx_sensor_logs_sensor_time` 同列不同名）；`Drawings` 脚本为单列 `New_version_id→Drawings_version_id` 外键，ORM 为复合外键 `fk_drawing_latest_version(Drawing_id, New_version_id)`；`Control_sessions` 脚本有 `Creator_id` 与 `Module_row_id` 两个外键，ORM 仅 `Creator_id`；其余表外键口径一致。上述索引/外键差异仍由上方「`check_schema_drift.py` 补齐索引/外键比对」待办跟踪。默认环境 `pytest tests -q` 428 passed + 824 subtests、`python -m unittest discover -s tests` 426 OK；`deploy/` 仍指 `ros_database.db` 的口径另行处理，不在本 PR 范围。 |
| 2026-12-14 | ✅ PR #62 追加修复：工作流删除与任务绑定/改绑的 SQLite 并发 TOCTOU（本地软件） | ➖ ROS2 专项 | `task.py` 提取 `begin_sqlite_write_lock`（`BEGIN IMMEDIATE`，与 `dispatch_task` 一致），`create_task`、`update_task` 与 `workflow.py` 的 `delete_workflow` 在首次业务查询前取得写锁、锁内复核后提交，异常回滚；不改表结构。修复前文件型 SQLite 双连接 4 组交错（删除先到/绑定先到 × 新建/改绑）双方均 200 并残留 `Status=0` 指向软删工作流的任务；修复后均一方 200、另一方 409，外键检查为空。新增 `tests/test_task_workflow_concurrency.py` 4 项；默认环境 pytest 419 passed + 811 subtests、unittest 417 OK，前端未改动未重跑；同步接口文档与改动记录。 |
| 2026-12-14 | ✅ PR #62 复核修复：软删工作流后的任务生命周期与在用工作流删除拦截（本地软件） | ➖ ROS2 专项 | `task.py` 拆分活跃工作流校验与追踪引用校验：新建/改绑只接受活跃工作流（409），已绑定任务在工作流软删后启动/暂停/恢复/结束/调度抢占照常成功并写入原工作流编号，悬空外键仍拒绝（409）。`workflow.py` 删除前拦截被未删除且状态 0/1/2/4 任务引用的工作流（409，已完成 3 或解绑不阻断），已软删工作流走原 404 路径。同步接口文档与 `test_task_lifecycle.py` 新增 4 项；不改表结构。隔离合成 SQLite 外键开启 + HTTP 验证，默认环境 pytest 415 passed + 811 subtests、unittest 413 OK，前端未改动未重跑。 |
| 2026-12-14 | ✅ 修复前端在完整锁定依赖下的类型构建（软件） | `e527e606` | 原登记 2026-12-09。在 ROS2 独立锁定依赖下清零 8 条既有 `vue-tsc` 错误：`DrawingManage.vue` 上传组件公开接口、`Hardwork/AddItem.vue` 类型导入与响应体类型、`UserManage/UserManagement.vue` 响应体类型、`router/routes.ts` 路由记录类型；`npm run build` 完整构建通过。 |
| 2026-12-14 | ✅ 任务五态生命周期（`0~4`）与 `Tasks_tracing` 操作码（`0~6`）有无工作流路径（本地软件） | ➖ ROS2 专项 | 对齐 V2 `models.py`：`task.py` 落地整数五态（0待分配/1已分配/2进行中/3已完成/4已暂停）、`update_task` 写入 `Operate_type=4`、禁止删除运行中任务（2）、数字 `status` 过滤及遗留字符串状态防御性归一化，保持原有 HTTP JSON 字段名向后兼容；同步 `TaskManage.vue`、`types.ts`、`rosApi.ts` 及 `test_task_lifecycle.py`。复核已补负责人清空、全量调度回滚及工件识别。工作流快照允许为空，补绑与清空均不回填。旧库升级及旧语义辨识另审。 |
| 2026-12-14 | ✅ 设备信息管理 `Module_id`（CAN SEG `0~14`）录入提交与 SEG 0 边界修复（软件） | ➖ ROS2 专项 | 对齐 `origin/main` `POST /device/` 的 `Module_id`（0~14）契约：`HardWorkPage.vue` 补齐新增模块弹窗 `Module_id` 录入/自动建议空闲 SEG/唯一性与越界校验、`submitAdd()` 透传 `Module_id` 并保持 `DeviceAddress` 不变；复核已补 V2 行键/业务号适配、归属保护、保留号、坐标及焦点；扩充 `test_legacy_model_device_api_maps_to_new_schema.py` 覆盖 `0/14`、越界与重复冲突。 |
| 2026-12-14 | ✅ 全局 CAN 连接状态前端：顶栏胶囊与断线全站弹窗（软件） | `0c489f4` | 原登记 2026-11-30。基于 PR #57（`2c0422fd`）移植 `canStatus.ts`、`stores/canStatus.ts`、`MainPage.vue` 顶栏状态胶囊/详情/断线弹窗并替换旧串口测试按钮；补齐 ROS2 `/api/control/can_status/ws?token=` 鉴权参数、缺令牌跳过建连与 `1008` 拒绝停连。`can-and-overlimit.test.mjs` 6/6、`vite build` 通过；真实 ROS2/CAN 现场待验。 |
| 2026-12-14 | ✅ 超位与拒绝回执（`cmd_ack`）前端居中弹窗与故障/停止字典展示（软件） | `0c489f4` | 原登记 2026-11-30。基于 PR #57 移植 `ElMessageBox.alert` 超位弹窗、7 位故障码与 6 种停止原因中文翻译；保留 ROS2 失压传感器 `31~35`→臂 1~5 与按 SEG 独立去重。离线单测 186/186 通过；真实设备待验。 |
| 2026-12-14 | ✅ 跨模块三步式联调微调工作台前端（软件，不含 `d82fe4e` 离页自动恢复） | `0c489f4` | 原登记 2026-11-30。基于 PR #57 移植三步工作台、逐台绑定与作业级图纸下发界面；移除 ROS1 `/module/seg_map`、恢复 SEG 0、`parseSeg()`、`controlUnits()` 与 V2 `Unit_id`/`Arm_id`（21~25）适配并按 SEG 查询机械臂。同标签页切页自动恢复（`d82fe4e`）仍留在上方独立待办行。离线单测 186/186、`vite build` 通过；真实设备待验。 |
| 2026-12-14 | ✅ 微调前端基础实时进度条（软件，不含 `1f559e21` 同轴实时同步） | `0c489f4` | 原登记 2026-11-30。基于 PR #57 移植 `stepProgressInfo` 实时阶段与进度条，并兼容 ROS2 后端 ISO 8601 `started_at` 字符串解析。同轴实时位置同步（`1f559e21`）仍留在上方独立待办行。离线单测通过；真实设备待验。 |
| 2026-12-14 | ✅ 全站 UI 精修（仪表盘 3×2 + ECharts、设备树徽章、任务/工作流/用户/个人中心统一排版） | `0c489f4` | 原登记 2026-11-30。基于 PR #57 完成 `style.css`、`DashboardPage.vue`、`HardWorkPage.vue`、`TaskManage.vue`、`WorkflowManage.vue`、`UserManagement.vue`、`Profile.vue` 纯前端布局与样式升级；`vue-tsc` 零新增错误、`vite build` 通过。 |
| 2026-12-14 | ✅ 三步工作台绑定准入收紧、会话恢复显式报错与彻底收口微调页旧版 0/5 弹窗（软件） | `f1d2367` | 原登记 2026-12-01。基于 PR #57 落地关闭会话保持隐藏旧横幅、「直接进入微调」先 `/resume` 校验、`router/index.ts` 准入守卫（保留登录、SEG 0 会话与显式 SEG 活动批次恢复）及微调页恢复失败显式提示并跳转 `/ModuleManagement`。`d82fe4e` 离页自动恢复留在上方独立待办行。离线单测通过。 |
| 2026-12-14 | ✅ 前端请求超时与断联提示区分及 3s 同类去重（软件） | `f1d2367` | 原登记 2026-12-01。基于 PR #57 落地 `utils/request.ts` 超时/断联区分与 3s 同类错误去重，移除 ROS2 不存在的 `/module/seg_map` 鉴权特例。`control-auth.test.mjs` 4/4 与全量前端测试通过。 |
| 2026-12-13 | ➖ ROS1 检查入口与多行提交标记 | `65eb594cbfa5a90e597b74baef972ef720c8b7d6` | [ROS1 规则](../../mes_web/AGENTS.md)仅补充运行和标记说明，ROS2 入口已单独更新，无业务功能需移植。 |
| 2026-12-13 | ➖ ROS1 文档维护 V1.1 第 0、1 阶段 | `12a0fff834b3c2d3462c6a30ee91b75ec82a8b7d` | [ROS1 规则](../../mes_web/AGENTS.md)和记录更新，ROS2 入口已单独核对，无业务功能需要移植。 |
| 2026-12-13 | ➖ ROS1 图纸管理 3D 预览设计稿入库 | `12a0fff834b3c2d3462c6a30ee91b75ec82a8b7d` | [设计稿](../../mes_web/docs/图纸管理3D预览功能设计方案.md)尚未实施，本次无功能移植。后续如实施，按实际改动另行登记。 |
| 2026-12-13 | ➖ 归档 ROS1 设备告警设计稿 | `12a0fff834b3c2d3462c6a30ee91b75ec82a8b7d` | [原稿](../../mes_web/docs/archive/设备告警事件前端可见化设计.md)归档并校正 ROS1 现行 CAN 与告警卡片说明。无功能变更，无需移植。ROS2 同名文档保留原位；其 CAN 前端（顶栏胶囊/断线弹窗）已于 2026-12-14 完成，见上方「全局 CAN 连接状态前端」条目。 |
| 2026-12-12 | ✅ 【上真机前 P0】`SEG 0` 局部停 422 修复（软件） | ➖ ROS2 专项 | `stop_holds.py` 与 `control.py` 统一停机和清锁的 SEG 0～14 校验，15 保留。侧栏、已登记坐标入口及微调页保留 0，按臂号定位轴。隔离 API 验证读取、拦截、清除、失败留锁、权限和目标隔离，现场待验。 |
| 2026-12-12 | ✅ 【上真机前 P0】失压传感器编号归属修复（软件） | ➖ ROS2 专项 | `normalizer.py` 与 `finetuning_batch.py` 使用 ROS2 契约，将压力 31～35 分别对应机械臂 21～25。按发布格式模拟验证五臂、同 SEG 中止、跨臂与跨 SEG 隔离，真实报文及设备保护待验。 |
| 2026-11-24 | **前后端分线（`mes_web` / `mes_web_ros2`）** | 本次 | 整目录复制 186 文件；端口 8000/5173 → 8001/5174；独立库 `ros_database_v2.db`；`ROS_VERSION=2`；`vite.config.ts` 支持 `VITE_DEV_PORT` |
| 2026-11-24 | 数据库结构自动对齐 `ensure_schema()` | `d4d23f0` | 从 `models.py` 推导，两条线代码相同 |
| 2026-11-24 | 数据库表结构文档 + 防漂移测试 | `d4d23f0` | `docs/ROS_MES_数据库表结构.md` 已随目录复制 |
| 2026-11-24 | 测试环境与 `.env` 解耦 | 本次 | `config.py` 增 `_running_under_tests()`：测试期不读 `.env`，避免本机配置改变测试结论 |
| 2026-11-24 | `test_local_stop` 用例自包含 | 本次 | 补丁 `batch_manager.sessions`，不再依赖真实库文件存在 |
| 2026-11-24 | **飞书接入模块**（云文档读取 + 多维表格镜像同步 + 知识库整体导出） | 未提交（工作区） | `app/integrations/feishu/`（client/fields/docs/sync/cli）、`tools/feishu_oauth.py`、`tests/test_feishu_integration.py`、`docs/飞书接入权限自查.md`、`docs/lark-cli安装与授权.md` 全部同步，含 `cli.py` 的 `mirror` 子命令（ROS1 522 行 / ROS2 522 行）。与 ROS 版本无关，纯标准库，不涉及 `models.py`；ROS2 线 18/18 测试通过。**剩余**：`.env` 里填飞书凭据后实测真实调用。`tools/lark_mcp_bundle/` 为可选官方 MCP 配置，按需再复制 |
| 2026-11-24 | 飞书镜像库路径不再写死 ROS1 库名 | 未提交（工作区） | `app/integrations/feishu/sync.py` 的 `default_sqlite_path()`：原来兜底 `os.getcwd()/ros_database.db`，配置不可用时会静默写进 ROS1 的库。改为取不到 `DATABASE_URL` 就报错并提示用 `--db`。两条线同步改，`sync.py` 两边完全一致 |
| 2026-11-30 | 清理未启用的飞书接入模块 | 未提交（工作区） | 两条线同步移除 `app/integrations/`、`tools/feishu_oauth.py`、`tools/lark_mcp_bundle/`、`tests/test_feishu_integration.py`、`.env.example`、两份飞书文档及 ROS1 线 3 个废弃 `_selftest_*.py` |
| 2026-12-12 | 后端 SQLite `NullPool` 防连接池 inode 分裂 + 微调批次空记录保护与未预期异常堆栈落盘 | `f1d2367` | ROS2 提交 `e079837` / `49bfb9b`（Track A）+ `0574b96` / `fdaf8c3`（Track B）；① `app/db/database.py` 仅对文件型 SQLite 启用 `NullPool`（排除 `:memory:` 及共享内存 URI），避免运行中替换 `.db` 导致新旧 inode 混用；② `app/ros/finetuning_batch.py` 的 `_check()`/`_save()` 补 `row is None` 保护，`_execute()` 对非 `Halt` 异常打完整 `logger.exception` 堆栈并输出中文提示 |
| 2026-12-12 | 伸缩轴自适应看门狗总上限调整为 3 分钟（120s → 180s） | `2f86daa` | ROS2 提交 `0574b96` / `fdaf8c3`；`mes_web_ros2/ros_mes_hou/app/ros/finetuning_batch.py` 已落地 `DEFAULT_MOTION_LIMITS["telescopic"].max_timeout = 180.0` 并补齐回归测试 |
| 2026-12-12 | **【大一练手待办】编写 ROS2 专用自建库脚本（对应 ROS1 `sqlite_create.py`）** | `0c489f4`（参考 ROS1） | ROS2 提交 `e079837` / `49bfb9b` / `7d85070`；仓库根 `sqlite_create_v2.py` → `ros_database_v2.db` 已落地并加固（强制 `ROS_VERSION=2`、23 表 + 默认管理员/支持 `MES_ADMIN_PASSWORD` + V2 初始设备 `Module_id=0` / `Arm_id=21~25`、`--force` 临时库原子替换与 WAL/SHM 清理、隔离临时库 `check_schema_drift.py` 列层面零漂移）；该脚本已于 2026-12-14 删除（收口到 `sqlite_create_ros2.py`，见上表收口条目），退出码/口令覆盖等能力未随之迁移 |
| 2026-12-12 | 全局 CAN 连接状态后端常驻监听与鉴权推送（前端待移植） | `0c489f4` | ROS2 提交 `0574b96` / `fdaf8c3`（Track B）；后端 `can_status.py`、`rosbridge.py`、`control.py` 已移植并加固（含 `/can_status/ws` 登录态鉴权、握手日志前清空 ASGI `query_string` 与状态刷新）；前端顶栏胶囊与断线弹窗留在待办表，真实 ROS/真机现场联调待验证 |
| 2026-12-12 | 超位与拒绝回执（`cmd_ack`）后端中文化翻译（前端待移植） | `0c489f4` | ROS2 提交 `0574b96` / `fdaf8c3`（Track B）；后端 `finetuning_batch.py` 已移植并加固 `rejection_message()` 与拒绝回执中文提示；前端弹窗与字典展示留在待办表，真实 ROS/真机现场联调待验证 |
| 2026-12-12 | 跨模块逐台绑定、控制会话与作业级图纸下发后端（前端待移植） | `0c489f4` | ROS2 提交 `192279d` / `051ba25`（Track C）；后端 `module.py`（物理臂归一化去重与 ROS2 `21~25` 规范化）、`control_session.py`（同 SEG 冲突判定、损坏 `Bindings_json` 显式拒绝、统一 8 键 `bindings[]` 契约）、`coordination.py`（单模块/会话双路径作业级图纸下发）已完成并加固；前端三步工作台留在待办表，真实 ROS/真机现场联调待验证 |
| 2026-12-12 | 按轴自适应进展看门狗后端（旋转/摆动 6/8/30s、伸缩 10/12/180s；前端进度条待移植） | `0c489f4` | ROS2 提交 `0574b96` / `fdaf8c3`（Track B）；后端 `finetuning_batch.py` 已落地并加固按轴自适应看门狗与回归测试；前端实时进度条留在待办表，真实 ROS/真机现场联调待验证 |
| 2026-12-12 | 机械臂运动期防后端事件循环阻塞（SQLite WAL + 批次异步落库与检查节流；前端 `request.ts` 待移植） | `f1d2367` | ROS2 提交 `e079837` / `49bfb9b`（Track A）+ `0574b96` / `fdaf8c3`（Track B）；① `app/db/database.py` 仅对文件型 SQLite 启用 `WAL / synchronous=NORMAL / busy_timeout=30000`；② `BatchManager._execute()` 全部 DB 读写改走 `asyncio.to_thread` 且 `_check()` 结合 `_state_epoch` 按 `0.25s` 节流；前端 `request.ts` 超时/断联提示去重留在待办表，真实 ROS/真机现场联调待验证 |
| 2026-12-12 | 后端请求日志取消截断、query 脱敏、操作员上下文与微调保存/校零日志（控制侧日志见 2026-12-14） | `f1d2367` | ROS2 提交 `e079837` / `49bfb9b`（Track A）；已完成 `RouterFormatter` 取消 34 字符截断、`request_log.py` query 敏感参数脱敏与超长截断、操作员 `ContextVar`（下沉 `app/core/auth_context.py` 解开分层倒置）、`finetuning.py` 保存/校零日志与 `test_logging_completeness`；控制侧业务日志已于 2026-12-14 补齐 |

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

> **2026-12-15 变更**：ROS1 线停用后，ROS2 端口已与 ROS1 完全统一为后端 **8000**、前端 **5173**（前后端都不能与 ROS1 同时起）；本表及下方残留审计是分线当时（2026-11-24）的记录，端口两行为历史值。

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
| **V2 数据库模型** | ✅ | 已按用户提供 Excel 对齐23表230字段，见本线数据库表结构文档；源表第176行存在日志主键描述冲突，按172/181行明确键定义执行 |
| **编号语义适配** | ✅ | ROS2设备目录使用21~25及V2轴/压力/陀螺编号；配置外键解析为行主键；保留ROS1协议兼容测试 |
| **`resolve_module_seg()`** | ✅ | ROS2 下 Module_id 直接作为 SEG（0~14）；ROS1 协议兼容测试仍保留显式映射 |
| **5 张 MES 专用表** | ✅ | 用户提供的定稿Excel已包含，全部纳入ORM，含Bindings_json及真机/模拟安全双行结构 |
| **`Fine_tuning` 9 个字段** | ✅ | 用户提供Excel已包含，含Expected_value及完整实测/偏差/结论字段，已对齐 |
| **`Tasks_tracing.operate_type`** | ✅ | 用户提供Excel已列出0~6操作码，模型字段类型及说明已对齐 |
| **`Tasks.Status` 语义** | ✅ | 2026-12-14 已完成 V2 整数五态（0待分配/1已分配/2进行中/3已完成/4已暂停）及 `Tasks_tracing` `Operate_type`（0~6）前后端适配与单元测试（保留原 JSON 键。追踪工作流列可空性单独获批，旧四态升级仍需核查） |
| **V2 库防误对齐** | ✅ | 模型已为V2，专用拒绝护栏已移除；未知列拒绝重建和事务回滚保留。V1历史库的数据迁移仍需独立方案 |
| **ROS 侧 15 个业务节点** | ⚠️ | 属 ROS 团队范围。ROS1 `ros_robot.launch` 共 17 个 `<node>`（15 个业务节点 + `rosbridge_websocket` + `rosapi`）；ROS2 `ros_robot.launch.py` 已拉起同样的 15 个业务节点：`pointcloud_processor_node`（`data_process_node.py`）、`arm_point_selector`（`calculation_node.py`）、`arm_kinematics`（`kinematics_node.py`）、`arm_sequence_controller`（`control_node.py`）、`hardware_node`、`feedback_node`、`axis_status_aggregator`、`pressure_sensor_control_node`（`sensor_control_node.py`）、`pressure_average_calculator`（`sensor_average_calculator_node.py`）、`imu_angle_publisher`（`tuo_luo_yi.py`）、`rotation_simple_node`、`swing_simple_node`、`telescope_simple_node`、`module_confirme_node`、`softstop_node`。脚本目录另有 `rosbridge_gateway.py`（后端侧网关，非 ROS 节点）、`zlg_bus.py`、`db_path.py`；`ros2_robot_control_backend/launch/` 仍留有未安装的旧 ROS1 XML launch。已知缺口：`module_confirme_node` 仍是简化两阶段旧实现，未对接 V2.2 领号/SEG/ARM 会话握手；`sensor_control_node` 发 21~25 与 `hardware_node` 期望 31~40 不一致 |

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

本清单由开发者或负责改动的 AI 维护。仓库根的 [只读脚本](../../tools/check_docs.py)辅助核对新增结构问题、来源号和登记遗漏。PR 试行只提醒文档问题，功能对应关系和剩余验收仍须按三个入口复核。

- 仓库级 [`../../AGENTS.md`](../../AGENTS.md)「交付前的文档核查」。
- ROS1 线 [`../../mes_web/AGENTS.md`](../../mes_web/AGENTS.md)「文档维护」一节。
- 本目录 [`../AGENTS.md`](../AGENTS.md)「文档维护」一节。

ROS1 来源提交的首行标题末尾或完整说明末尾加 `[需移植ROS2]` 标记，单独补号的提交无需再加。

```bash
# 查带标记的 ROS1 来源，是否需要功能移植以清单为准
git log --grep="\[需移植ROS2\]" --oneline
```
