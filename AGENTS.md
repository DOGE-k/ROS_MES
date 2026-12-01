# ROS_MES 仓库 AI 入口

**本仓库的前后端有两条独立的线。动手前先确认改哪一条，改完按规则登记。**

| | `mes_web/`（ROS1 线） | `mes_web_ros2/`（ROS2 线） |
|---|---|---|
| 定位 | **主力开发**，新功能先做这里 | 平行推进，靠清单追平 |
| 后端 / 前端端口 | 8000 / 5173 | 8001 / 5174 |
| 数据库 | 根 `ros_database.db` | 根 `ros_database_v2.db` |
| `ROS_VERSION` | 1 | 2 |
| AI 入口 | [mes_web/AGENTS.md](mes_web/AGENTS.md) | [mes_web_ros2/AGENTS.md](mes_web_ros2/AGENTS.md) |

两条线代码互不引用、数据库互不共用、端口互不冲突，可同时运行。

## 先确认在改哪条线

1. 任务点名了 ROS1 / ROS2 / 目录名 → 按点名的来。
2. 没点名 → **默认 ROS1 线 `mes_web/`**，并在回复里说明这个默认，不要默默选。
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

## 容易踩的坑

- **两个目录结构完全相同**，`grep`、全局搜索会同时命中两份。看到重复结果先分清是哪条线，别在两份里各改一半。
- **端口别撞**：同时启动时 ROS1 用 8000/5173，ROS2 用 8001/5174；`rosbridge` 端口也要区分。
- **库别指错**：两线的 `.env` 各自指向不同的库。ROS2 线的 `models.py` 仍是 V1 结构，别把 `DATABASE_URL` 指到 ROS 方设计的 V2 库后依赖 `ensure_schema()`——它会试图把 V2 改成 V1，已有护栏拦截，别绕过。
- **别跨线复制粘贴当“同步”**：跨线同步走移植清单，逐条确认语义。
