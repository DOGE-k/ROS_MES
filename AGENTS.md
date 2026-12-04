# ROS_MES 仓库 AI 入口

**先读两份 AI 文档再动手：**
1. [AI_PROJECT.md](AI_PROJECT.md) — 项目压缩框架、设计决策、硬约束（违反必出事故）
2. [docs/AI_PITFALLS.md](docs/AI_PITFALLS.md) — 踩坑库，排错前先查，避免重复踩坑

**本仓库的前后端有两条独立的线。动手前先确认改哪一条，改完按规则登记。**

| | `mes_web/`（ROS1 线） | `mes_web_ros2/`（ROS2 线） |
|---|---|---|
| 定位 | **主力开发**，新功能先做这里 | 平行推进，靠清单追平 |
| 后端 / 前端端口 | 8000 / 5173 | 8001 / 5174 |
| 数据库 | 根 `ros_database.db` | 根 `ros_database_v2.db` |
| `ROS_VERSION` | 1 | 2 |
| AI 入口 | [mes_web/AGENTS.md](mes_web/AGENTS.md) | [mes_web_ros2/AGENTS.md](mes_web_ros2/AGENTS.md) |

两条线代码互不引用、数据库互不共用、前后端端口互不冲突（8000/5173 vs 8001/5174），**前后端可同时跑**；但 ROS 只有一套（rosbridge 都是 9010），**同时跑时只有一个后端能接 ROS，ROS1/ROS2 不能同时启动**。

## 先确认在改哪条线

1. 任务点名了 ROS1 / ROS2 / 目录名 → 按点名的来。
2. 没点名 / 范围不清 → **先问人，禁止自己猜**（不要默认任何一条线）。AI 动手前必须先报"改哪些文件、改什么内容"，人确认了才动 Edit。
3. 进目录后**先读该目录的 `AGENTS.md`**，它才是这条线的完整规则。

## 目录路由

| 要改什么 | 去哪个目录 | 先读 |
|---|---|---|
| ROS1 前端 / 后端 | `mes_web/ros_mes_front/`、`mes_web/ros_mes_hou/` | [mes_web/AGENTS.md](mes_web/AGENTS.md) |
| ROS2 前端 / 后端 | `mes_web_ros2/ros_mes_front/`、`mes_web_ros2/ros_mes_hou/` | [mes_web_ros2/AGENTS.md](mes_web_ros2/AGENTS.md) |
| 两线差异与移植进度 | — | [ROS2 移植清单](mes_web_ros2/docs/ROS2_移植清单.md) |
| V2 数据库设计 | — | [ROS2 数据库设计评审](mes_web_ros2/docs/ROS2_数据库设计评审.md) |
| 全团队导航 | — | [README.md](README.md) |

## 不属于前后端，只读

`robot_control_backend/`、`ros2_robot_control_backend/` 是 ROS 团队维护的节点、消息、launch 和硬件配置，**不由前后端修改**。发现协议不一致，先核查本侧适配层能否兼容；确实需要 ROS 侧调整的，记录证据与缺口，交回 ROS 团队。

`docs/`（共享契约、ROS/CAN 资料、跨系统报告）、`deploy/`、根数据库、`sqlite_create.py` 是共享资源，按任务明确范围处理，不擅自重写、不自动跑建库/种子脚本、不清理无关数据。

## 新增字段前必须先经用户审核（硬约束）

无论改动 `mes_web/` 还是 `mes_web_ros2/`，只要涉及**新增数据库表/字段、修改表结构，或在接口/持久化 JSON 中新增字段**：

1. **禁止擅自直接修改代码**，必须先向用户列出**表名/接口、字段名、数据类型、是否允许为空、默认值、用途与影响范围**；
2. 必须等用户**明确审核通过**后，才能修改 `models.py`、建库脚本和前后端相关代码；
3. 通过并落地后，同步更新对应的 `docs/ROS_MES_数据库表结构.md` 并提醒用户同步飞书文档（供老师审阅）。

## 改完必须做的两件事

**1. 写改动记录** —— 改哪条线就写哪条线的，不要混写：

| 改了 | 写进 |
|---|---|
| `mes_web/` | [mes_web/docs/ROS_MES_前后端改动记录.md](mes_web/docs/ROS_MES_前后端改动记录.md) |
| `mes_web_ros2/` | [mes_web_ros2/docs/ROS_MES_前后端改动记录.md](mes_web_ros2/docs/ROS_MES_前后端改动记录.md) |

**2. 登记 ROS2 移植清单（全量登记，硬约束）** —— 只要在 **ROS1 线（`mes_web/`）**做了**任何改动——不论是功能、字段、接口、页面行为改动，还是缺陷修复、稳定性/防呆加固、配置、测试、工程或其他改动**——都必须在 [ROS2 移植清单](mes_web_ros2/docs/ROS2_移植清单.md) 加一行，交由 ROS2 侧跟进移植，并写清 ROS1 提交号（未提交时标「工作区未提交」）。

commit message 末尾加 `[需移植ROS2]`，之后可一次捞全：

```bash
git log --grep="\[需移植ROS2\]" --oneline
```

**两线一致性只靠这份清单维持。** 不在 ROS1 改完就顺手把 ROS2 也改了——ROS2 侧要等清单驱动、按自己的节奏移植，否则两边会以不同的假设各改一半。

**3. 同步 AI 文档（视改动类型）** ——
- 改动涉及**设计决策**（如换通信方式、换库、改双线策略）→ 更新 [AI_PROJECT.md](AI_PROJECT.md) 第 3 节；
- 改动涉及**硬约束**（限位、轴号、CAN 协议、命令格式）→ 更新 [AI_PROJECT.md](AI_PROJECT.md) 第 4 节；
- 解决了一个**新坑**（排错过程、根因、解法）→ 按末尾格式追加到 [docs/AI_PITFALLS.md](docs/AI_PITFALLS.md)；
- 普通功能开发、字段新增、页面改动 → 不用动这两份，只写改动记录。

## 改完跑什么测试（对照表）

**测试全绿才能提交。红的不许过夜。** 按你改了哪条线、哪层，对号跑：

| 改了什么 | 跑什么 |
|----------|--------|
| `mes_web/` 后端 Python | `cd mes_web/ros_mes_hou && pytest tests/ -x` |
| `mes_web/` 前端 Vue | `cd mes_web/ros_mes_front && npm test` |
| `mes_web_ros2/` 后端 | `cd mes_web_ros2/ros_mes_hou && pytest tests/ -x` |
| 任一线 `models.py` | 先跑 `python tools/check_schema_drift.py` 看会动哪些表 |
| **ROS 节点纯逻辑**（分帧/编码/打包，不依赖 ROS） | 新人任务：填 `test_hardware_node_logic.py` 骨架里的 TODO 断言，填完 `pytest test_hardware_node_logic.py -v` 全绿；不确定对照 `test_hardware_node_logic_reference.py`（参考答案） |
| **ROS 节点改动**（无 ROS 环境） | 至少 `python -m py_compile 改的文件.py` + 手动 `ros2 run` 起来无 Traceback |
| 改了两线共用契约（msg 定义 / 话题名 / 接口） | 跑对应线 `test_ros1_contract_baseline.py` 或 `test_ros2_contract_*.py` |

**分级 diff 审查**：
- 改动 < 50 行：自己读一遍 `git diff` 再提交；
- 改动 > 50 行 或 动共享资源（robot_control_backend / docs / deploy）：**组长过 diff**；
- 任何涉及 CAN / 协议 / 硬件的改动：**无条件组长过 diff**。

## 容易踩的坑

- **两个目录结构完全相同**，`grep`、全局搜索会同时命中两份。看到重复结果先分清是哪条线，别在两份里各改一半。
- **ROS 只有一套**：两线 rosbridge 都是 9010，ROS1/ROS2 **不能同时启动**；同时跑只允许"前端+后端"，且只有一个后端接 ROS。
- **库别指错**：`.env` 被 gitignore，仓库里没有预置。不复制 `deploy/config/backend.env` 并改 **三项**（`ROS_VERSION=2`、`DATABASE_URL=.../ros_database_v2.db`、`PORT=8001`——漏了 PORT 会抢 8000），两线都会连到根 `ros_database.db`（V1）。模板里的 `ROS_MODULE_SEG_MAP` 是示例值，必须换成真实映射。ROS2 线的 `models.py` 仍是 V1 结构，别把 `DATABASE_URL` 指到 ROS 方设计的 V2 库后依赖 `ensure_schema()`——它会试图把 V2 改成 V1，已有护栏拦截，别绕过。
- **别跨线复制粘贴当“同步”**：跨线同步走移植清单，逐条确认语义。
