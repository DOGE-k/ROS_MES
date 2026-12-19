# ROS_MES 数据库表结构

> 本文件由 `ros_mes_hou/tools/dump_schema_md.py` 从 `app/db/models.py` **自动生成**，不要手工编辑。
> 改字段时改 `models.py`（含字段上方注释），再在 `ros_mes_hou/` 下执行
> `python tools/dump_schema_md.py --write` 重新生成；
> `tests/test_db_schema_doc_in_sync.py` 会校验两者是否一致，不一致即测试失败。

## 总览

| # | 表 | 中文名 | 字段数 | 归属 |
|---|---|---|---|---|
| 1 | `Users` | 用户表 | 15 | MES 前后端 |
| 2 | `Drawings` | 图纸表 | 10 | MES 前后端 |
| 3 | `Drawings_version` | 图纸版本表 | 9 | MES 前后端 |
| 4 | `Tasks` | 任务表 | 12 | MES 前后端 |
| 5 | `Tasks_tracing` | 任务跟踪表 | 7 | MES 前后端 |
| 6 | `Works` | 工作表 | 13 | MES 前后端 |
| 7 | `Workflows` | 工作流表 | 8 | MES 前后端 |
| 8 | `Work_flow_relations` | 工作流关系表 | 9 | MES 前后端 |
| 9 | `Type` | 自适应工装型号表 | 7 | MES 前后端 |
| 10 | `Module` | 模块表 | 9 | MES 前后端 |
| 11 | `Unit` | 机械臂单元表 | 8 | MES 前后端 |
| 12 | `Sensors` | 传感器表 | 11 | MES 前后端 |
| 13 | `Sensor_logs` | 传感器日志表 | 9 | ROS 归档（后端不消费） |
| 14 | `Calculation` | 计算解析数据日志表 | 12 | ROS 归档（后端不消费） |
| 15 | `Point_data` | 点云图解析数据表 | 8 | ROS 归档（后端不消费） |
| 16 | `Fine_tuning` | 微调记录表 | 20 | MES 前后端 |
| 17 | `Fine_tuning_config` | 微调配置表 | 9 | MES 前后端 |
| 18 | `Can_event_log` | can回传事件记录表 | 11 | ROS 归档（后端不消费） |
| 19 | `Fine_tuning_batches` | 微调批次表 | 13 | MES 前后端 |
| 20 | `Control_sessions` | 模块握手会话表 —— 含 ROS1 跨模块累加绑定扩展 | 13 | MES 前后端 |
| 21 | `Control_stop_holds` | 分级局部停记录表 | 11 | MES 前后端 |
| 22 | `Control_safety` | 全局安全状态表 | 3 | MES 前后端 |
| 23 | `Ros_debug_settings` | ROS 连接与调试设置表 | 3 | MES 前后端 |

合计 **23** 张 ORM 表，按《数据库设计V2.0（统一ID命名版）》对齐；历史库的数据迁移需另行执行。

---

## `Users`　用户表

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `User_id` | INTEGER | 否 | 主键 |  | 用户ID号 |
| `User_name` | TEXT | 否 |  |  | 用户登录名 |
| `Password` | TEXT | 否 |  |  | 密码，加密存放 |
| `Type_id` | INTEGER | 否 |  | 2 | 用户类型id，暂定管理员为1，操作员为2，不单独定义表格 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 用户创建者ID，来源于用户表，第一个管理员是系统创建的，这里输入自己的ID |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Is_lock` | BOOLEAN | 否 |  | false | 是否锁定 |
| `Lock_time` | DATETIME | 是 |  |  | 锁定时间 |
| `Name` | VARCHAR(20) | 是 |  |  | 姓名 |
| `Head_image` | VARCHAR(255) | 是 |  |  | 头像，存储头像路径 |
| `Birthday` | DATETIME | 是 |  |  | 出生日期 |
| `Sex` | INTEGER | 是 |  |  | 性别，存放定义如下：0保密；1男；2女 |
| `Modify_time` | DATETIME | 是 |  |  | 最新修改时间 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 索引 `ix_Users_User_id`：`(User_id)`

## `Drawings`　图纸表

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Drawing_id` | INTEGER | 否 | 主键，外键→`Drawings_version.Drawing_id` |  | 图纸ID号 |
| `Drawing_name` | TEXT | 否 |  |  | 图纸名 |
| `Drawing_descript` | TEXT | 否 |  |  | 图纸描述 |
| `Drawing_file_address` | TEXT | 否 |  |  | 最新图纸文件存放路径 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 图纸创建者ID，来源于用户表 |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Modify_time` | DATETIME | 是 |  |  | 最新修改时间 |
| `New_version_id` | INTEGER | 是 | 外键→`Drawings_version.Drawings_version_id` |  | 最新版本号，来源于图纸版本表，该版本必须属于当前图纸 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `fk_drawing_latest_version`：`(Drawing_id, New_version_id)` → `Drawings_version(Drawing_id, Drawings_version_id)`
- 索引 `ix_Drawings_Drawing_id`：`(Drawing_id)`

## `Drawings_version`　图纸版本表

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Drawings_version_id` | INTEGER | 否 | 主键 |  | 图纸版本ID号 |
| `Drawing_id` | INTEGER | 否 | 外键→`Drawings.Drawing_id` |  | 图纸ID号，来源于图纸表 |
| `Drawing_file_address` | TEXT | 否 |  |  | 当前图纸文件存放路径，当图纸修改，版本表记录图纸的文件，同时更新图纸表中最新的文件存放路径 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 图纸创建者ID，来源于用户表 |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Modify_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 图纸修改者ID，来源于用户表 |
| `Modify_time` | DATETIME | 是 |  |  | 最新修改时间 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 唯一约束 `uq_drawing_version_owner`：`(Drawing_id, Drawings_version_id)`
- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `-`：`(Drawing_id)` → `Drawings(Drawing_id)`
- 外键 `-`：`(Modify_id)` → `Users(User_id)`
- 索引 `ix_Drawings_version_Drawings_version_id`：`(Drawings_version_id)`

## `Tasks`　任务表

Status 为整数：0待分配 / 1已分配 / 2进行中 / 3已完成 / 4已暂停。网页已按 V2 五态适配。旧四态 1/2 升级前须核对数据来源与追踪；任务可不绑流程。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Task_id` | INTEGER | 否 | 主键 |  | 任务ID号 |
| `Task_name` | TEXT | 否 |  |  | 任务名 |
| `Task_descript` | TEXT | 是 |  |  | 任务描述 |
| `Workflow_id` | INTEGER | 是 | 外键→`Workflows.Workflow_id` |  | 工作流ID号，来源于工作流表 |
| `Drawing_id` | INTEGER | 是 | 外键→`Drawings.Drawing_id` |  | 图纸ID号，来源于图纸表（放到工作里去绑定） |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，来源于用户表 |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Task_assignment_id` | INTEGER | 是 | 外键→`Users.User_id` |  | 分配者ID，来源于用户表 （Users.User_id） |
| `Status` | INTEGER | 否 |  | 0 | 当前状态：0待分配，1已分配，2进行中，3已完成，4已暂停 |
| `Modify_time` | DATETIME | 是 |  |  | 最新修改时间 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `-`：`(Drawing_id)` → `Drawings(Drawing_id)`
- 外键 `-`：`(Task_assignment_id)` → `Users(User_id)`
- 外键 `-`：`(Workflow_id)` → `Workflows(Workflow_id)`
- 索引 `ix_Tasks_Task_id`：`(Task_id)`

## `Tasks_tracing`　任务跟踪表

2026-12-14 本地获批调整 Excel 第 70 行。Workflow_id 可空，无默认值，外键保留。旧版必填列禁止自动重建，旧值 0 须核查。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Tasks_tracing_id` | INTEGER | 否 | 主键 |  | 任务跟踪ID号 |
| `Task_id` | INTEGER | 否 | 外键→`Tasks.Task_id` |  | 任务ID号，来源于任务表 |
| `Operate_type` | INTEGER | 否 |  |  | 操作类型：0 启动，1 暂停，2 恢复，3 结束，4 编辑，5 调度入流水线，6 删除 |
| `Workflow_id` | INTEGER | 是 | 外键→`Workflows.Workflow_id` |  | 操作发生时的工作流，未绑定时保持 NULL，后续补绑不回填历史。 |
| `Operator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 操作人ID，来源于用户表 |
| `Operate_time` | DATETIME | 否 |  | 当前时间 | 操作时间，当状态改变存放这条记录后，Task表中的当前状态需做相应修改 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 外键 `-`：`(Operator_id)` → `Users(User_id)`
- 外键 `-`：`(Task_id)` → `Tasks(Task_id)`
- 外键 `-`：`(Workflow_id)` → `Workflows(Workflow_id)`
- 索引 `ix_Tasks_tracing_Tasks_tracing_id`：`(Tasks_tracing_id)`

## `Works`　工作表

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Work_id` | INTEGER | 否 | 主键 |  | 工作ID号 |
| `Work_name` | TEXT | 否 |  |  | 工作名称 |
| `Work_descript` | TEXT | 是 |  |  | 工作描述 |
| `Drawing_id` | INTEGER | 是 | 外键→`Drawings.Drawing_id` |  | 工作使用的图纸ID，来源于图纸表 |
| `Module_id` | INTEGER | 是 | 外键→`Module.Module_id` |  | 工作使用的模块ID，来源于模块表,引用 Module.Module_id（CAN SEG） |
| `Unit_id` | INTEGER | 是 | 外键→`Unit.Unit_id` |  | 工作使用的机械臂数据库主键，来源于Unit.Unit_id |
| `Sensor_id` | INTEGER | 是 | 外键→`Sensors.Sensor_id` |  | 工作使用的传感器数据库主键，来源于Sensors.Sensor_id |
| `Data` | TEXT | 是 |  |  | 工作产生的数据，由于工作数据非结构化，推荐使用json存放 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，来源于用户表 |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Modify_time` | DATETIME | 是 |  |  | 最新修改时间 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `-`：`(Drawing_id)` → `Drawings(Drawing_id)`
- 外键 `-`：`(Module_id)` → `Module(Module_id)`
- 外键 `-`：`(Sensor_id)` → `Sensors(Sensor_id)`
- 外键 `-`：`(Unit_id)` → `Unit(Unit_id)`
- 索引 `ix_Works_Work_id`：`(Work_id)`

## `Workflows`　工作流表

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Workflow_id` | INTEGER | 否 | 主键 |  | 工作流ID号 |
| `Workflow_name` | TEXT | 否 |  |  | 工作流名称 |
| `Workflow_descript` | TEXT | 是 |  |  | 工作流描述 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，来源于用户表 |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Modify_time` | DATETIME | 是 |  |  | 最新修改时间 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 索引 `ix_Workflows_Workflow_id`：`(Workflow_id)`

## `Work_flow_relations`　工作流关系表

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Work_flow_relation_id` | INTEGER | 否 | 主键 |  | 工作-工作流关系ID |
| `Workflow_id` | INTEGER | 否 | 外键→`Workflows.Workflow_id` |  | 工作流ID号 |
| `Work_id` | INTEGER | 否 | 外键→`Works.Work_id` |  | 工作ID号，来源于工作表 |
| `Flow_seq` | INTEGER | 否 |  |  | 工作流序号 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，来源于用户表 |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Modify_time` | DATETIME | 是 |  |  | 最新修改时间 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `-`：`(Work_id)` → `Works(Work_id)`
- 外键 `-`：`(Workflow_id)` → `Workflows(Workflow_id)`
- 索引 `ix_Work_flow_relations_Work_flow_relation_id`：`(Work_flow_relation_id)`

## `Type`　自适应工装型号表

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Type_id` | INTEGER | 否 | 主键 |  | 型号ID号 |
| `Type_name` | TEXT | 否 |  |  | 型号名 |
| `Type_descript` | TEXT | 是 |  |  | 型号描述 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，来源于用户表 |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 索引 `ix_Type_Type_id`：`(Type_id)`

## `Module`　模块表

Module_row_id 为数据库自增主键；Module_id 为显式指定且唯一的 CAN SEG（0~14），两者不可混用。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Module_row_id` | INTEGER | 否 | 主键 |  | 数据库中的模块记录编号，由数据库自动生成 |
| `Module_id` | INTEGER | 否 | 唯一 |  | 模块ID号，延续Can_id中的seg |
| `Type_id` | INTEGER | 否 | 外键→`Type.Type_id` |  | 型号ID号，来源于自适应工装型号表 |
| `Module_descript` | TEXT | 是 |  |  | 模块描述 |
| `Module_address` | TEXT | 否 |  |  | 模块地址高4位表示x,低4位表示y |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，来源于用户表 |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `-`：`(Type_id)` → `Type(Type_id)`
- 索引 `ix_Module_Module_id`：`(Module_id)`

## `Unit`　机械臂单元表

Unit_id 为数据库主键；Arm_id 为硬件臂号 21~25；(Module_id, Arm_id) 唯一。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Unit_id` | INTEGER | 否 | 主键 |  | 机械臂记录数据库主键，内部唯一 |
| `Arm_id` | INTEGER | 否 |  |  | 机械臂硬件/协议编号，更改为一号机械臂到五号机械臂为21-25 |
| `Unit_descript` | TEXT | 是 |  |  | 机械臂单元描述 |
| `Module_id` | INTEGER | 否 | 外键→`Module.Module_id` |  | 模块 CAN SEG 编号，外键引用 Module.Module_id |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，来源于用户表 |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 唯一约束 `uq_unit_module_arm`：`(Module_id, Arm_id)`
- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `-`：`(Module_id)` → `Module(Module_id)`
- 索引 `ix_Unit_Unit_id`：`(Unit_id)`

## `Sensors`　传感器表

Sensor_id 为数据库主键；Device_id 为硬件编号；同一模块的 Device_id 唯一。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Sensor_id` | INTEGER | 否 | 主键 |  | 传感器记录数据库主键，内部唯一 |
| `Device_id` | INTEGER | 否 |  |  | 传感器/电机硬件协议编号；值域 0=系统级 / 1~15 轴 (电机/编码器)/ 21~25 机械臂 / 31~35 压力 / 36~40 陀螺（ 0 用于报文和事件日志，`Sensors` 不登记该编号） |
| `Sensor_descript` | TEXT | 是 |  |  | 传感器描述 |
| `Is_read` | INTEGER | 否 |  |  | 读写方式：1上行，2下行，3上行和下行（传感器可能读写的方式）（上行：硬件 → 上位机；下行:上位机 → 硬件） |
| `Module_id` | INTEGER | 否 | 外键→`Unit.Module_id` |  | 模块ID，与 Arm_id共同外键：Unit(Module_id, Arm_id) |
| `Arm_id` | INTEGER | 否 | 外键→`Unit.Arm_id` |  | 机械臂单元ID，与 Module_id 共同外键：Unit(Module_id, Arm_id) |
| `Unit_address` | INTEGER | 否 |  |  | 单元中定义的地址 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，外键：Users.User_id |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 唯一约束 `uq_sensor_module_device`：`(Module_id, Device_id)`
- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `fk_sensor_unit`：`(Module_id, Arm_id)` → `Unit(Module_id, Arm_id)`
- 索引 `ix_Sensors_Sensor_id`：`(Sensor_id)`

## `Sensor_logs`　传感器日志表

采用 Excel 第172/181行的自增主键和普通联合索引；第176行描述仍写联合主键，与明确键定义冲突。未修改源文件。

> **归属**：ROS 传感器归档，Sensor_id 引用 Sensors.Sensor_id 数据库主键。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Sensor_log_id` | INTEGER | 否 | 主键 |  | Create_time和Sensor_id建普通联合索引 |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间； |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，来源于用户表 |
| `Work_id` | INTEGER | 否 | 外键→`Works.Work_id` |  | 工作ID，来源于工作表 |
| `Sensor_id` | INTEGER | 否 | 外键→`Sensors.Sensor_id` |  | 传感器数据库主键，引用 Sensors.Sensor_id；与 Create_time 建普通联合索引。 |
| `Is_read` | INTEGER | 否 |  |  | 读写方式：1上行，2下行（这里是实际读写的方式） |
| `Data` | TEXT | 否 |  |  | 数据，以Json格式存储 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息，长度应很长 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `-`：`(Sensor_id)` → `Sensors(Sensor_id)`
- 外键 `-`：`(Work_id)` → `Works(Work_id)`
- 索引 `ix_sensor_logs_sensor_time`：`(Sensor_id, Create_time)`

## `Calculation`　计算解析数据日志表

> **归属**：ROS 计算解析归档；Calculation_id 自增，时间允许重复。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Calculation_id` | INTEGER | 否 | 主键 |  | 计算记录 ID |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 计算记录创建时间，允许重复 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，来源于用户表 |
| `Work_id` | INTEGER | 否 | 外键→`Works.Work_id` |  | 工作ID，来源于工作表 |
| `Module_id` | INTEGER | 是 | 外键→`Module.Module_id` |  | 模块id，引用 Module.Module_id（CAN SEG） |
| `Unit_id` | INTEGER | 是 | 外键→`Unit.Unit_id` |  | 机械臂单元ID号，引用 Unit.Unit_id（机械臂表自增主键） |
| `Device_id` | INTEGER | 是 |  |  | 模块内电机轴号。记录单轴结果时填写，与 Module_id 一起定位电机；记录整模块或整臂结果时留空。 |
| `Is_read` | INTEGER | 否 |  |  | 读写方式：1上行，2下行（这里是实际读写的方式） |
| `Coordinates` | TEXT | 是 |  |  | 解析得到的坐标数据，以Json格式存储 |
| `Axis_result` | TEXT | 是 |  |  | 以 JSON 保存各轴本次计算出的调整量。旋转、摆动用度，伸缩用毫米。 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `-`：`(Module_id)` → `Module(Module_id)`
- 外键 `-`：`(Unit_id)` → `Unit(Unit_id)`
- 外键 `-`：`(Work_id)` → `Works(Work_id)`

## `Point_data`　点云图解析数据表

> **归属**：ROS 点云解析归档；Point_data_id 自增，时间允许重复。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Point_data_id` | INTEGER | 否 | 主键 |  | 点云解析记录 ID |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 点云记录创建时间，允许重复 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，来源于用户表 |
| `Module_id` | INTEGER | 是 | 外键→`Module.Module_id` |  | 模块id，来源于模块表,引用 Module.Module_id（CAN SEG） |
| `Point` | TEXT | 否 |  |  | 当前模块范围内所有点云坐标，JSON数据 |
| `Arms_address` | TEXT | 否 |  |  | 本次参与点云解析的机械臂底座坐标，以 JSON 保存。每组坐标用 Arm_id 标识所属机械臂。 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Notes` | TEXT | 是 |  |  | 备注信息 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `-`：`(Module_id)` → `Module(Module_id)`

## `Fine_tuning`　微调记录表

Expected_value 为应到值，缺少初始位置时为空；Module_address 按设计为 TEXT。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Fine_tuning_id` | INTEGER | 否 | 主键 |  | 微调记录ID |
| `Module_id` | INTEGER | 否 | 外键→`Unit.Module_id` |  | 模块ID，与 Arm_id 共同外键：Unit(Module_id, Arm_id) |
| `Arm_id` | INTEGER | 否 | 外键→`Unit.Arm_id` |  | 机械臂单元ID，与 Module_id 共同外键：Unit(Module_id, Arm_id) |
| `Module_descript` | TEXT | 是 |  |  | 模块描述冗余字段，便于记录当时调整对象 |
| `Parameter_name` | VARCHAR(100) | 否 |  |  | 参数名称，例如rotation、swing、telescopic |
| `Old_value` | REAL | 是 |  |  | 本次微调下发前的位置。 |
| `Observed_position` | REAL | 是 |  |  | 到位实测绝对位置，来自到位事件 angle/100；未收到到位反馈时为空 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，外键：Users.User_id |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Notes` | TEXT | 是 |  |  | 备注信息 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |
| `Module_address` | TEXT | 是 |  |  | 模块通信地址冗余字段，便于历史追溯当时调整对象 |
| `Requested_delta` | REAL | 是 |  |  | 本次微调下发增量（页面输入值），与批次 Progress_json 的 position 同义 |
| `Expected_value` | REAL | 是 |  |  | 应到值 = Old_value + Requested_delta；缺少初始值时必须为空 |
| `Observed_delta` | REAL | 是 |  |  | 到位实测增量：相对 Old_value 的实际位移 |
| `Deviation` | REAL | 是 |  |  | 偏差 = Observed_delta - Requested_delta |
| `Position_error` | REAL | 是 |  |  | 固件自报误差：到位事件 pos_error/100，仅作参考不参与 MES 判定 |
| `Outcome` | VARCHAR(20) | 是 |  |  | 运动结论：moved 已动 / no_motion 人工标记未动 / unknown 无法判定 |
| `Outcome_by` | INTEGER | 是 | 外键→`Users.User_id` |  | 人工判定操作人，外键：Users.User_id |
| `Outcome_at` | DATETIME | 是 |  |  | 人工判定时间（UTC） |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `-`：`(Outcome_by)` → `Users(User_id)`
- 外键 `fk_fine_tuning_unit`：`(Module_id, Arm_id)` → `Unit(Module_id, Arm_id)`
- 索引 `ix_Fine_tuning_Fine_tuning_id`：`(Fine_tuning_id)`

## `Fine_tuning_config`　微调配置表

Unit_id / Sensor_id 存数据库行主键；兼容接口仍收发硬件臂号/传感器编号，写入前按模块解析。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Fine_tuning_config_id` | INTEGER | 否 | 主键 |  | 配置ID |
| `Module_id` | INTEGER | 否 | 外键→`Module.Module_id` |  | 模块ID，所属模块的 CAN SEG，引用 Module.Module_id |
| `Unit_id` | INTEGER | 否 | 外键→`Unit.Unit_id` |  | 机械臂单元ID，机械臂的数据库主键，引用 Unit.Unit_id |
| `Sensor_id` | INTEGER | 是 | 外键→`Sensors.Sensor_id` |  | 压力传感器的数据库主键，引用 Sensors.Sensor_id；未接入或模拟时允许无登记 |
| `Config_json` | TEXT | 否 |  |  | 配置JSON，保存微调页面参数 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者ID，外键：Users.User_id |
| `Create_time` | DATETIME | 否 |  | 当前时间 | 创建时间 |
| `Notes` | TEXT | 是 |  |  | 备注信息 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 外键 `-`：`(Module_id)` → `Module(Module_id)`
- 外键 `-`：`(Sensor_id)` → `Sensors(Sensor_id)`
- 外键 `-`：`(Unit_id)` → `Unit(Unit_id)`
- 索引 `ix_Fine_tuning_config_Fine_tuning_config_id`：`(Fine_tuning_config_id)`
- 索引 `ix_Fine_tuning_config_Module_id`：`(Module_id)`
- 索引 `ix_Fine_tuning_config_Sensor_id`：`(Sensor_id)`
- 索引 `ix_Fine_tuning_config_Unit_id`：`(Unit_id)`

## `Can_event_log`　can回传事件记录表

> **归属**：ROS CAN 事件归档；现已纳入 ORM，使用五列联合主键。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Create_time` | DATETIME | 否 | 主键 | 当前时间 | 事件发生时间（hardware_node 收到帧时刻），格式`YYYY-MM-DD HH:MM:SS.fff` ，与 sensor_log 一致 |
| `Device_id` | INTEGER | 否 | 主键 |  | 寻址单元 AXIS：0 系统级/1~15 轴 / 21~25 臂级 |
| `Node` | INTEGER | 否 | 主键 |  | 延续Can_id的说法，节点号。0=本模块广播　1=主控节点　2..21=电机驱动节点 |
| `Event_type` | INTEGER | 否 | 主键 |  | 事件类型编码：1=到位，2=停止，3=轴故障，4=回零状态，5=限位，6=命令应答，7=吸盘失压，8=看门狗告警，9=节点故障，10=启动握手 |
| `Module_id` | INTEGER | 否 | 主键 |  | 模块编号，取 CAN 帧 SEG 位域（帧自带，不做静态配置） |
| `Creator_id` | INTEGER | 否 |  | 1 | 写入节点标识，hardware_node 固定为 1 |
| `Work_id` | INTEGER | 否 |  | 1 | 工单号，默认 1 |
| `Is_read` | INTEGER | 否 |  | 1 | 数据方向：1=上行（硬件→ROS）；预留 2=下行（如急停/单轴停止记录） |
| `Data` | TEXT | 否 |  |  | 事件详情 JSON（字段随 event_type 不同，见下表） |
| `Notes` | TEXT | 是 |  |  | 事件中文描述（如"轴故障""限位触发"），便于直接读表 |
| `Del_flag` | BOOLEAN | 是 |  | false | 删除标志 |

## `Fine_tuning_batches`　微调批次表

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Batch_id` | VARCHAR(36) | 否 | 主键 |  | 批次 ID（UUID） |
| `Request_id` | VARCHAR(80) | 否 | 唯一 |  | 前端请求 ID，全局唯一，用于幂等防重发 |
| `Target_key` | VARCHAR(80) | 是 | 唯一 |  | 未完成/待核实批次目标锁；终结后置空（SQLite 允许多个 NULL） |
| `Module_id` | INTEGER | 否 |  |  | 模块 CAN SEG 编号（引用 Module.Module_id） |
| `Arm_id` | INTEGER | 否 |  |  | 机械臂协议编号（21~25） |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` |  | 创建者 ID，来源于 Users.User_id |
| `Request_json` | TEXT | 否 |  |  | 批次请求 JSON：本次三轴微调量与执行上下文（真机/模拟） |
| `Progress_json` | TEXT | 否 |  |  | 批次进度 JSON：含 steps[] 逐轴结果、自适应看门狗实时阶段 phase / started_at / last_position 与 outcome 镜像 |
| `Status` | VARCHAR(30) | 否 |  |  | 批次状态：queued / checking / executing / completed / uncertain / blocked / closed |
| `Message` | TEXT | 否 |  |  | 批次执行与拒绝原因中文说明（含超位方向） |
| `Cancel_requested` | BOOLEAN | 否 |  | false | 是否已请求提前中止等待（转人工核实） |
| `Create_time` | DATETIME | 是 |  | 当前时间 | 创建时间 |
| `Update_time` | DATETIME | 是 |  | 当前时间 | 更新时间 |

- 唯一约束 `-`：`(Request_id)`
- 唯一约束 `-`：`(Target_key)`
- 外键 `-`：`(Creator_id)` → `Users(User_id)`

## `Control_sessions`　模块握手会话表 —— 含 ROS1 跨模块累加绑定扩展

Module_id 即 SEG，Module_row_id 是模块行主键；Bindings_json 为可空绑定快照。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Session_id` | VARCHAR(36) | 否 | 主键 |  | 会话 ID（UUID） |
| `Module_id` | INTEGER | 否 |  |  | 最近一次绑定的模块 CAN SEG 编号 |
| `Module_row_id` | INTEGER | 是 |  |  | 最近一次绑定的模块数据库主键（Module.Module_row_id） |
| `X` | INTEGER | 是 |  |  | 模块地址高 4 位 |
| `Y` | INTEGER | 是 |  |  | 模块地址低 4 位 |
| `Arm_ids_json` | TEXT | 否 |  |  | 最近绑定模块的机械臂 Arm_id 列表 JSON |
| `Bindings_json` | TEXT | 是 |  |  | 跨模块已绑机械臂清单 JSON（每项含 module_id/module_row_id/x/y/arm_ids），支持逐台累加绑定与作业级图纸统一下发 |
| `Connection_revision` | INTEGER | 是 |  |  | 建立会话时的后端连接版本号；版本变化则旧会话不可续接 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` | 1 | 操作人 ID，来源于 Users.User_id |
| `Create_time` | DATETIME | 是 |  | 当前时间 | 创建时间 |
| `Last_active_time` | DATETIME | 是 |  | 当前时间 | 最后活跃时间 |
| `Invalidated_time` | DATETIME | 是 |  |  | 失效时间 |
| `Invalid_reason` | VARCHAR(60) | 是 |  |  | 失效原因：closed / superseded / connection_changed / expired / missing / corrupted_bindings |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 索引 `ix_Control_sessions_Module_id`：`(Module_id)`

## `Control_stop_holds`　分级局部停记录表

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Hold_id` | INTEGER | 否 | 主键 |  | 记录 ID |
| `Mode` | VARCHAR(10) | 否 |  | real | 执行模式：real 真机 / mock 模拟 |
| `Scope` | VARCHAR(10) | 否 |  |  | 停止范围：module 整模块 / arm 单臂 / axis 单轴 |
| `Module_id` | INTEGER | 否 |  |  | 目标模块 CAN SEG 编号 |
| `Device_id` | INTEGER | 是 |  |  | 目标设备号：scope=axis 为轴号 1~15；scope=arm 为臂号 1~5；scope=module 为空 |
| `State` | VARCHAR(30) | 否 |  | requested | 状态：requested 已登记 / sent 已下发 / unknown 发送异常；是否已解除看 Cleared_time |
| `Message` | TEXT | 是 |  |  | 说明 |
| `Creator_id` | INTEGER | 否 | 外键→`Users.User_id` | 1 | 操作人 ID，来源于 Users.User_id |
| `Create_time` | DATETIME | 是 |  | 当前时间 | 创建时间 |
| `Cleared_time` | DATETIME | 是 |  |  | 解除时间 |
| `Cleared_reason` | VARCHAR(40) | 是 |  |  | 解除原因 |

- 外键 `-`：`(Creator_id)` → `Users(User_id)`
- 索引 `ix_Control_stop_holds_Hold_id`：`(Hold_id)`
- 索引 `ix_Control_stop_holds_Module_id`：`(Module_id)`

## `Control_safety`　全局安全状态表

Safety_id=1 为真机，2 为模拟；不能视为固定单行。

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Safety_id` | INTEGER | 否 | 主键 |  | 固定两行：1=真实模式（real），2=模拟模式（mock），两种环境急停状态互不干扰 |
| `State` | VARCHAR(30) | 否 |  | clear | 全局急停状态：clear 正常 / stop_requested 急停请求中 / stop_sent 急停已发送 / stop_unknown 发送失败状态未知 / release_sent 解除已发送待确认（凡 stop_ 开头均拦截所有运动与图纸下发） |
| `Generation` | INTEGER | 否 |  | 0 | 状态代次，每次变化递增，用于前端判断状态新鲜度 |

## `Ros_debug_settings`　ROS 连接与调试设置表

| 字段名 | 数据类型 | 允许为空 | 键 | 默认值 | 说明 |
|---|---|---|---|---|---|
| `Setting_id` | INTEGER | 否 | 主键 |  | 固定单行，Setting_id=1 |
| `Revision` | INTEGER | 否 |  | 0 | 配置版本，每次保存递增，用于通知前端刷新并作废旧会话 |
| `Config_json` | TEXT | 否 |  |  | 调试设置 JSON：rosbridge 地址、运动/图纸/急停模式、压力反馈（pressure_mode）、微调下发前检查（finetuning_preflight_enabled）等 |

