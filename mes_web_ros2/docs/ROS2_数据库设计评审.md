# ROS2 数据库设计评审（V2.0 统一 ID 命名版）

> **历史评审（2026-11-24 基线），仅供追溯**：本文结论反映评审当时的状态。此后 `models.py` 已按 V2 Excel 落地 23 表 230 字段、`DATABASE_URL` 默认指向 `ros_database_v2.db`、编号适配（`resolve_arm_from_unit_id` 等）与 SEG 语义均已完成；现行状态请看 [ROS2 入口](../AGENTS.md)、[数据库表结构](ROS_MES_数据库表结构.md) 与 [移植清单](ROS2_移植清单.md)。

**评审对象**：ROS 方提供的《数据库设计V2.0（统一ID命名版） - Sheet1.csv》
**评审日期**：2026-11-24
**评审范围**：MES 前后端视角的可用性、与 ROS1 现网库的冲突、字段缺失。不含 ROS 侧硬件协议设计。
**对照基线**（评审当时）：`ros_mes_hou/app/db/models.py`（当时 22 张 ORM 表，与 ROS1 线相同）+ ROS1 线现网库 `ros_database.db` 实际结构（23 张表，含 `can_event_log`）。

---

## 一、结论摘要

| 类别 | 数量 | 严重度 |
|---|---|---|
| 硬错误（建表即错） | 7 | 高，须 ROS 方修正 |
| 缺失字段（功能回退） | 13 | 高，影响微调与任务跟踪 |
| 缺失表 | 5 | 高，后端依赖 |
| 语义冲突（不报错但算错） | 4 | 高，最危险 |
| 与 ROS1 命名冲突（会混库） | 30+ | 中，靠分库规避 |
| 设计改进 | 5 | 低，值得肯定 |

**总体判断**：V2 在「业务编号与协议编号分离」上比 V1 有明显进步（`Module.Module_id` 拆 SEG、`Unit` 拆 `Unit_id`+`Arm_id`），但**字段级覆盖不完整**，直接按此建库会导致微调偏差分析、任务跟踪、控制会话等功能失效。

---

## 二、硬错误（须 ROS 方修正后才能建表）

| # | 位置 | 问题 | 影响 |
|---|---|---|---|
| 1 | `Users` 第 13 行 | 字段名写成 `Is_lock(是否锁定)`，**中文括号会进列名** | 建出的列名非法，ORM 无法映射 |
| 2 | `Calculation` 第 185 行 | `Axis_result ` **末尾有空格** | 列名带空格，SQL 必须加引号才能引用 |
| 3 | `Can_event_log` 第 235 行 | 默认值写成 `1.`（多个点） | 非法默认值，建表报错 |
| 4 | `Can_event_log` 第 236 行 | 默认值写成 `1.`（多个点） | 同上 |
| 5 | `Tasks` 第 59 行 | `Status` 声明 `varchar(20)`，但值是 `0/1/2/3/4` 整数 | 类型与语义不符；SQLite 会容忍，但语义混乱 |
| 6 | `Module` 第 125~126 行 | 有 `Module_row_id`(PK) 和 `Module_id`(唯一) 两列，但 `Unit.Module_id`（第 140 行）只说"来源于模块表"，**未指明引用哪一列** | 外键会建错；必须明确指向 `Module.Module_id`（SEG）还是 `Module_row_id` |
| 7 | `Calculation` 第 181 行、`Fine_tuning_config` 第 219 行 | `Unit_id` 同样未说明引用路径 | 同上 |

**第 6、7 条最需要澄清**：V2 里 `Module` 和 `Unit` 都拆成了「内部主键 + 业务编号」两列，这是好设计，但**引用方没写明走哪条路径**。同一份设计里 `Fine_tuning` 用 `(Module_id, Arm_id)` 组合外键，`Fine_tuning_config` 用 `Unit_id` 单列外键——两种路径并存，必须统一说明。

---

## 三、语义冲突（不报错但会算错，最危险）

| 字段 | V1 现网含义 | V2 含义 | 风险 |
|---|---|---|---|
| `Unit_id` | 业务编号 `32/64/96/128/160` | **数据库自增主键 `1..N`** | 同名不同义。代码 `unit_id % 32 == 0` 在 V2 下静默算错臂号 |
| `Module_id` | 业务模块号（如 `17`） | **CAN SEG `0~14`** | 同上。`resolve_module_seg()` 的映射逻辑失效 |
| `Arm_id` | 不存在 | `21~25` | 新增概念，需与业务臂位 `1~5` 区分 |
| `Device_id` | 不存在 | `0/1~15/21~25/31~35/36~40` | 值域混合了系统级、轴、臂、压力、IMU 五类 |

**实测证据**：现网库 `Unit.Unit_ID = [32, 64, 96, 128, 160]`（5 行）；V2 设计里 `Arm_id = 21~25`，`Unit_id` 变成自增主键。**中间没有映射表就接不上**。

**建议**：V2 库必须配一张显式映射表（或配置），把 `V1 Unit_ID` ↔ `V2 Arm_id` ↔ `V2 Unit_id` 固定下来，不能靠算术推导。

---

## 四、缺失字段（功能回退）

### 4.1 `Fine_tuning` 缺 9 个字段 —— 最严重

V1 有 20 列，V2 只有 11 列。缺失的是**之前专门修复过的语义字段**：

| 缺失字段 | 用途 | 丢失后果 |
|---|---|---|
| `requested_delta` | 本次微调量 | 无法区分「下发量」与「应到值」 |
| `observed_position` | 到位实测位置 | 无法记录实测 |
| `observed_delta` | 实际位移 | 无法算实际移动量 |
| `deviation` | 偏差（实测 − 应到） | **偏差分析失效** |
| `position_error` | 固件上报误差 | 无法区分 MES 自算与固件来源 |
| `outcome` | 运动结论 `moved`/`unknown`/`no_motion` | 无法记录「发了没动」 |
| `outcome_by` | 判定人 | 无法追溯人工判定 |
| `outcome_at` | 判定时间 | 同上 |
| `module_address` | 模块地址冗余 | 历史记录无法还原当时地址 |

**背景**：V1 曾有 `new_value` 存「应到值」却被当「实测值」读取的缺陷，因此拆成了上述字段。V2 压回 `Old_value` + `Arrive_value` 两列，**等于退回修复前的设计**。

**建议**：V2 至少补 `requested_delta`、`observed_position`、`deviation`、`outcome`、`outcome_by`、`outcome_at` 六个；`observed_delta`、`position_error`、`module_address` 可视需要。

### 4.2 `Tasks_tracing.Operate_type` 少 4 个值

| 值 | V1 | V2 |
|---|---|---|
| 0 启动 | ✅ | ✅ |
| 1 暂停 | ✅ | ✅ |
| 2 唤醒/恢复 | ✅ | ✅ |
| 3 结束 | ✅ | ❌ |
| 4 编辑 | ✅ | ❌ |
| 5 调度入流水线 | ✅ | ❌ |
| 6 删除 | ✅ | ❌ |

**后果**：前端任务跟踪页会缺事件类型，无法展示结束/编辑/调度/删除记录。

### 4.3 `Tasks.Status` 语义整体变更

| V1（4 态） | V2（5 态） |
|---|---|
| 0 就绪 | 0 待分配 |
| 1 运行中 | 1 已分配 |
| 2 已暂停 | 2 进行中 |
| 3 已结束 | 3 已完成 |
| — | 4 已暂停 |

**这不是加一个值，是整套语义换了。** 前端状态映射、颜色、按钮可用性都要重写。

---

## 五、缺失的 5 张 MES 专用表

V2 设计 CSV 完全没有这 5 张，但后端代码依赖它们：

| 表名 | 列数 | 用途 | 缺失后果 |
|---|---|---|---|
| `control_safety`（V2 建议：`Control_safety`） | 3 | 全局急停安全状态（`id=1` 真机 / `id=2` 模拟，双行隔离） | 后端启动后相关接口 500 |
| `control_sessions`（V2 建议：`Control_sessions`） | 14（含 ROS1 新增 `Bindings_json`） | 跨模块握手会话、已绑模块清单与失效原因 | 跨模块绑定与连接版本校验失效 |
| `control_stop_holds`（V2 建议：`Control_stop_holds`） | 11（`Scope` 含 `module/arm/axis`） | 分级局部停保持锁 | 局部停逻辑失效 |
| `fine_tuning_batches`（V2 建议：`Fine_tuning_batches`） | 14（`Progress_json` 含实时 `phase/started_at/last_position`） | 微调批次、自适应看门狗与恢复 | 批次执行/恢复失效 |
| `ros_debug_settings`（V2 建议：`Ros_debug_settings`） | 3 | 连接与调试设置（含 `finetuning_preflight_enabled`） | 个人中心调试页失效 |

**缓解**：后端启动的 `create_all()` 会自动补建缺失表（按 `models.py`），所以不会崩。但**这些表的字段是 MES 侧设计的，ROS 方不了解**，V2 设计文档里应有说明，避免以后被误删。

---

## 六、与 ROS1 的命名冲突（会混库）

### 6.1 表名差异（同库会变成两张表）

| V1 | V2 | SQLite 行为 |
|---|---|---|
| `DrawingsVersion` | `Drawings_version` | **两张独立表** |
| `TasksTracing` | `Tasks_tracing` | **两张独立表** |
| `sensor_log` | `Sensor_logs` | **两张独立表**（单/复数） |

其余表名只差大小写（`Users`/`Works`/`Sensors`/`Calculation`/`Point_data`/`Fine_tuning`/`Module`/`Unit`/`Type`/`Workflows`/`Work_flow_relations`/`Fine_tuning_config`/`Can_event_log`），SQLite 大小写不敏感，不会分裂。

### 6.2 列名差异（同表会长出两套列）

**`creater_id` → `Creator_id`**：影响 13 张表。V1 是拼写错误（"creater"），V2 修正为 "Creator"。

`Users` 表 6 处：

| V1 | V2 |
|---|---|
| `Username` | `User_name` |
| `Islock` | `Is_lock` |
| `Locktime` | `Lock_time` |
| `Headimage` | `Head_image` |
| `Createtime` | `Create_time` |
| `Modifytime` | `Modify_time` |

其他表：

| 表 | V1 | V2 |
|---|---|---|
| `Tasks` | `TaskAssignment_id` | `Task_assignment_id` |
| `sensors` | `sensordescript` | `Sensor_descript` |
| `sensors` | `IsRead` | `Is_read` |
| `calculation` | `coord` / `position` | `Coordinates` / `Axis_result` |
| `Drawings` | `Drawingname` / `Drawingdescripte` / `Drawingfile` | `Drawing_name` / `Drawing_descripte` / `Drawing_file_address` |
| `DrawingsVersion` | `DrawingsVersion_ID` | `Drawings_version_id` |

**V2 用对的名字是对的**（统一下划线法），但要有一份对照清单，跨库查询/迁移时用。

---

## 七、其他建议

### 7.1 日志表主键设计

`sensor_log` 和 `can_event_log` 的主键都是 `(Create_time, ...)`：

```sql
-- V2 Can_event_log
PRIMARY KEY (Create_time, Device_id, Node, Event_type, Module_id)
```

**风险**：同一秒内同一设备同类事件两次，主键冲突丢数据。高频 CAN 事件（如限位抖动）容易触发。

**建议**：加自增 `Id` 作主键，时间字段加索引。

### 7.2 `Can_event_log.Node` 值域对不上

V2 第 231 行写「2..21=电机驱动节点」（20 个），但 `ros2_robot_control_backend/rob_arm.env` 里：

```
CAN_NODE_COUNT=16
CAN_AXIS_COUNT=15
```

**节点数 16、轴数 15，与「2..21」不匹配。** 需 ROS 方确认实际值域。

### 7.3 索引缺失

V2 设计完全没有索引定义。建议至少：

- `Fine_tuning(Module_id, Arm_id, Create_time)` —— 微调记录按模块+臂查询
- `Sensor_logs(Sensor_id, Create_time)` —— 日志按传感器+时间查询
- `Can_event_log(Module_id, Device_id, Create_time)` —— 事件按模块+设备+时间查询
- `Tasks(Status)` —— 任务列表按状态筛选

---

## 八、值得肯定的设计改进

不是全盘否定，这几条比 V1 明显好：

| 改进 | 说明 |
|---|---|
| `Module` 拆 `Module_row_id` + `Module_id`(SEG) | 业务号与协议号分离，V1 混在一起是最大缺陷 |
| `Unit` 拆 `Unit_id`(内部主键) + `Arm_id`(21~25) | 同上，且支持同一模块下多臂 |
| `Sensors` 用 `(Module_id, Arm_id)` 组合外键 + `UNIQUE(Module_id, Device_id)` | 正确表达「同一模块下轴号唯一」 |
| `Device_id` 值域统一 | `0` 系统 / `1~15` 轴 / `21~25` 臂 / `31~35` 压力 / `36~40` IMU，与文档 7.2 契约一致 |
| `Del_flag` / `Notes` 全表统一 | 软删除和备注规范一致 |
| `Calculation.Device_id` 语义明确 | 注明「记录单轴结果时填写，整模块/整臂时留空」 |

---

## 九、给 ROS 方的修正清单（可直接转发）

**必须修正（否则建表出错）**

1. `Users.Is_lock(是否锁定)` → `Is_lock`（去掉中文括号）
2. `Calculation.Axis_result ` → `Axis_result`（去掉末尾空格）
3. `Can_event_log` 两处默认值 `1.` → `1`
4. `Tasks.Status` 类型 `varchar(20)` → `int`
5. 明确 `Unit.Module_id`、`Calculation.Unit_id`、`Fine_tuning_config.Unit_id` 各自引用 `Module`/`Unit` 的哪一列

**必须补充（否则功能缺失）**

6. `Fine_tuning` 补 6 个字段：`requested_delta`、`observed_position`、`deviation`、`outcome`、`outcome_by`、`outcome_at`
7. `Tasks_tracing.Operate_type` 补 `3结束`、`4编辑`、`5调度入流水线`、`6删除`
8. 确认 5 张 MES 专用表（`control_safety`、`control_sessions`、`control_stop_holds`、`fine_tuning_batches`、`ros_debug_settings`）是否纳入 V2 库

**建议修正**

9. `sensor_log` / `can_event_log` 加自增主键，避免同秒冲突
10. 确认 `Can_event_log.Node` 值域（16 个节点还是 2~21）
11. 补索引定义
12. 提供 `V1 Unit_ID ↔ V2 Arm_id/Unit_id` 的显式映射表

---

## 十、MES 侧的应对（2026-11-24 当时的决定，已作废）

以下三条是评审当时的临时决定，**均已被后续实现取代**，保留仅作历史记录：

1. ~~`models.py` 暂不改为 V2 结构~~ → 已按用户提供的 V2 Excel 落地 23 表 230 字段（旧 Python 属性用 synonym 兼容）。
2. ~~`DATABASE_URL` 暂不指向 `ros_database_v2.db`~~ → 现默认即 `ros_database_v2.db`，建库入口为 `sqlite_create_ros2.py`。
3. ~~编号适配等 V2 库定稿再改~~ → `resolve_arm_from_unit_id`（支持 21~25）、`resolve_module_seg`（ROS2 下 `module_id` 即 SEG）等均已完成。
4. 相关进度登记在 [ROS2 移植清单](ROS2_移植清单.md)。
