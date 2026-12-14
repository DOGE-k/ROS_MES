#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ROS2 线 SQLite 建库脚本（依据飞书《[当前ROS2]数据库设计V2.0（统一ID命名版）》）。

与 sqlite_create.py 的关系
--------------------------
- sqlite_create.py 是 ROS1（ROS_MES v1.0）建库脚本，**冻结不动**；
- 本脚本只服务 ROS2 线，表名/列名/主键语义全部按飞书 V2.0 落地，两者不可混用同一库。

依据来源
--------
飞书表格：https://ecnsz08w18yg.feishu.cn/sheets/PINisYtG5hSR4QtODfic8Zsdnsh
        标题「[当前ROS2]数据库设计V2.0（统一ID命名版）」/ Sheet1
        读取时 revision=519，modified_time=2026-12-04T08:46:18Z
每个建表块上方的 row=(x~y) 即该表在飞书 Sheet1 中的实际行号，便于逐列回溯。

本脚本边界
----------
1. **建表 + 建索引 + 写入初始数据**。初始数据移植自 sqlite_create.py（ROS1 线）那一套：
   管理员 admin/system、Type=1、Module=0（SEG 0）、5 条机械臂及各臂传感器、Work=1。
   只做「等价改写」——按 V2 的列名与编号语义（Module_row_id/Module_id、Unit_id/Arm_id、
   Device_id 五段值域）重新填一遍，**不读旧库、不做 ROS1→ROS2 数据搬运**。
2. 初始数据写入全部幂等：先按业务唯一键（User_id / Type_id / (Module_id,Arm_id) /
   (Module_id,Device_id) / Work_id）查一次，存在则跳过或就地更新，脚本可反复执行。
3. 命名沿用飞书自定规范「首词大写 + 下划线」：User_id / Create_time / Del_flag
   （不是全小写 snake_case，这是用户在飞书表格里明确定下的口径）。

执行
----
    python sqlite_create_ros2.py                  # 生成仓库根目录 ros_database_v2.db（含初始数据）
    python sqlite_create_ros2.py /path/to/x_v2.db # 指定其它路径（V2 库名请保持 *_v2.db）
    python sqlite_create_ros2.py --no-seed        # 只建表建索引，不写初始数据
    python sqlite_create_ros2.py --force          # 目标是 V1 遗留库/ROS1 主库名时仍强行建（不推荐）

库文件名以设计文档 V2.0 §6.1 为准：`<仓库根>/ros_database_v2.db`。
ROS 节点侧不再各自拼路径，统一走 `ros2_robot_control_backend/scripts/db_path.py`
的 `resolve_db_path()`（读 `rob_arm.env` 的 `DB_PATH`，相对路径按仓库根解析）。
"""

import os
import sqlite3
import sys


def _find_project_root(start_dir: str) -> str:
    """与 app/core/config.py 相同的仓库根查找逻辑（本脚本保持独立可运行，故复制一份）。

    判定标记：目录下存在 robot_control_backend（ROS 端包）或 .git。
    """
    current = os.path.abspath(start_dir)
    while True:
        if os.path.isdir(os.path.join(current, "robot_control_backend")) or os.path.isdir(
            os.path.join(current, ".git")
        ):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return current
        current = parent


# 库文件固定在仓库根目录：全项目唯一 <仓库根>/ros_database_v2.db
# 依据：设计文档 V2.0 §6.1「库文件 ros_database_v2.db（仓库根）」、§10.1 分线隔离表。
# 2026-12-14 回退说明：当日「统一数据库读取路径」曾把这里改成 ros_database.db，
#   但那是 ROS1 线的主库名（两线必须物理隔离），与 V2 文档冲突；现按文档恢复。
#   节点侧由 rob_arm.env 的 DB_PATH（改为 ros_database_v2.db）+ scripts/db_path.py 指向同一文件。
V2_DB_NAME = "ros_database_v2.db"
DB_PATH = os.path.join(
    os.getenv("PROJECT_ROOT") or _find_project_root(os.path.dirname(__file__)),
    V2_DB_NAME,
)

# 设计文档 §6.1：V2 库共 23 张表（18 张业务/日志表 + 5 张 MES 控制态表）
EXPECTED_TABLE_COUNT = 23
# 两线物理隔离（§2.1/§10.1）：本脚本绝不允许把 V2 表建到 ROS1 主库上
ROS1_DB_NAMES = frozenset({"ros_database.db", "ros_database.sqlite", "ros_database.sqlite3"})


# ======================================================================
# 初始数据参数（来自 sqlite_create.py，按 V2 语义改写）
#
# 与 ROS1 脚本的对照关系：
#   sqlite_create.py            sqlite_create_ros2.py                        说明
#   --------------------------  -------------------------------------------  ----------------------------
#   Module.Module_ID = 17       Module.Module_id = 0（Module_row_id 自增）    V2 拆成「库内主键 + SEG」
#   Unit.Unit_ID = 32/64/96…    Unit.Arm_id = 21~25                         V2 用协议臂号，Unit_id 自增
#   sensors.sensor_ID = 33…     Sensors.Device_id = 1~15/31~35/36~40         V2 用五段值域（见下）
#   works.unit_id = Unit.id     Works.Unit_id = Unit.Unit_id (自增主键)       引用口径改为库内主键
#   works.sensor_id = sensors.id Works.Sensor_id = Sensors.Sensor_id          同上
# ======================================================================

# 初始模块号 = CAN SEG。V1 的「17」是业务模块号，ROS2 线库里不存业务号：
# 业务号 17 → SEG 0 的换算由后端 ROS_MODULE_SEG_MAP={"17":0} 显式完成，
# 库里只落 SEG（Module.Module_id = 0）。现场若有多个模块，每个 SEG 一行。
INIT_MODULE_ID = 0
INIT_MODULE_DESCRIPT = "一号模块"
# V1 的 ModuleAddress='17' 是拿业务模块号当占位，V2 无对应物，改填 SEG 对应地址 0。
# 若现场有物理地址（(x<<4)|y 口径），按实际 grid 坐标填。
INIT_MODULE_ADDRESS = "0"
INIT_TYPE_ID = 1
INIT_TYPE_NAME = "自适应工装型号"
INIT_TYPE_DESCRIPT = "自适应工装型号描述"

# 5 条机械臂：(Arm_id, 描述)。Arm_id = 21~25，与臂级传感器 device_id 同一编号空间。
INIT_ARMS = (
    (21, "一号机械臂"),
    (22, "二号机械臂"),
    (23, "三号机械臂"),
    (24, "四号机械臂"),
    (25, "五号机械臂"),
)

# 每臂 3 轴在 device_id 1~15 里的臂内偏移：旋转 1 / 摆动 2 / 伸缩 3
INIT_AXES = ((1, "旋转电机"), (2, "摆动电机"), (3, "伸缩电机"))
PRESSURE_DEVICE_BASE = 31           # 臂级压力：device_id = 31 + (臂序-1) → 31~35
GYRO_DEVICE_BASE = 36               # 臂级陀螺：device_id = 36 + (臂序-1) → 36~40

# 默认密码 123456 的 bcrypt 哈希，passlib 不可用时兜底（与 sqlite_create.py 同一串）
FALLBACK_BCRYPT_HASH = "$2b$12$y0tc9zZgA8lEJzhvaJfKL.G0LQPGTZ.9r8e56FOuHg91rPBDlCYni"


# ======================================================================
# 建表语句（顺序 = 依赖顺序：被引用表先建）
# 说明：SQLite 的 CREATE TABLE 不校验外键目标表是否存在，因此
#       Drawings.New_version_id → Drawings_version 这种环状引用也能一次性建出来。
# ======================================================================

TABLES = [
    # ------------------------------------------------------------------
    # 1. Users 用户表  row=5~21
    # ------------------------------------------------------------------
    ("Users", """
        CREATE TABLE IF NOT EXISTS Users (
            User_id         INTEGER PRIMARY KEY,                    -- 用户ID号
            User_name       TEXT    NOT NULL,                       -- 用户登录名
            Password        TEXT    NOT NULL,                       -- 密码，加密存放
            Type_id         INTEGER NOT NULL DEFAULT 2,             -- 1 管理员 / 2 操作员（原表默认值写作 "2."，句点按笔误处理）
            Creator_id      INTEGER NOT NULL,                       -- 用户创建者ID，来源于本表；首个管理员填自己的ID
            Create_time     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Is_lock         BOOLEAN NOT NULL DEFAULT 0,             -- 是否锁定（飞书默认 FALSE）
            Lock_time       DATETIME,                               -- 锁定时间（Is_lock 为真时应非空，本脚本不落 CHECK）
            Name            VARCHAR(20),                            -- 姓名
            Head_image      VARCHAR(255),                           -- 头像路径
            Birthday        DATETIME,                               -- 出生日期
            Sex             INTEGER,                                -- 0 保密 / 1 男 / 2 女
            Modify_time     DATETIME,                               -- 最新修改时间
            Del_flag        BOOLEAN DEFAULT 0,                      -- 删除标志
            Notes           TEXT,                                   -- 备注信息
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 2. Type 自适应工装型号表  row=116~124
    #    注意：表名就叫 Type（飞书原样）。Type_id 同时被 Users.Type_id（用户类型）复用，
    #    二者跨表同名不同义，见文末记录。
    # ------------------------------------------------------------------
    ("Type", """
        CREATE TABLE IF NOT EXISTS "Type" (
            Type_id         INTEGER PRIMARY KEY,                    -- 型号ID号
            Type_name       TEXT    NOT NULL,                       -- 型号名
            Type_descript   TEXT,                                   -- 型号描述
            Creator_id      INTEGER NOT NULL,                       -- 创建者ID
            Create_time     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Del_flag        BOOLEAN DEFAULT 0,
            Notes           TEXT,
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 3. Module 模块表  row=127~137
    #    Module_row_id = 库内自增主键；Module_id = CAN SEG 协议号（唯一键）。
    #    飞书此处把 Module_id 定为「否（非空）+ 唯一键」，即不允许 NULL。
    # ------------------------------------------------------------------
    ("Module", """
        CREATE TABLE IF NOT EXISTS Module (
            Module_row_id   INTEGER PRIMARY KEY AUTOINCREMENT,      -- 库内模块记录编号，自动生成
            Module_id       INTEGER NOT NULL UNIQUE,                -- 协议模块号（CAN SEG），延续 Can_id 中的 seg
            Type_id         INTEGER NOT NULL,                       -- 型号ID
            Module_descript TEXT,                                   -- 模块描述
            Module_address  TEXT    NOT NULL,                       -- 模块地址高4位=x，低4位=y
            Creator_id      INTEGER NOT NULL,
            Create_time     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Del_flag        BOOLEAN DEFAULT 0,
            Notes           TEXT,
            FOREIGN KEY (Type_id)    REFERENCES "Type"(Type_id),
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 4. Unit 机械臂单元表  row=140~150
    #    Unit_id = 库内自增主键；Arm_id = 硬件/协议编号 21~25。
    #    唯一约束 (Module_id, Arm_id)：同一模块下臂号不可重复。
    # ------------------------------------------------------------------
    ("Unit", """
        CREATE TABLE IF NOT EXISTS Unit (
            Unit_id         INTEGER PRIMARY KEY AUTOINCREMENT,      -- 机械臂记录主键，库内唯一
            Arm_id          INTEGER NOT NULL,                       -- 机械臂硬件/协议编号，21~25
            Unit_descript   TEXT,                                   -- 机械臂单元描述
            Module_id       INTEGER NOT NULL,                       -- 模块 CAN SEG（引用 Module.Module_id）
            Creator_id      INTEGER NOT NULL,
            Create_time     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Del_flag        BOOLEAN DEFAULT 0,
            Notes           TEXT,
            FOREIGN KEY (Module_id)  REFERENCES Module(Module_id),
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id),
            UNIQUE (Module_id, Arm_id)
        );
    """),

    # ------------------------------------------------------------------
    # 5. Sensors 传感器表（含电机）  row=153~167
    #    Sensor_id = 库内自增主键；Device_id = 器件协议号。
    #    两条表级约束照飞书原样：组合外键 → Unit(Module_id, Arm_id)、UNIQUE(Module_id, Device_id)。
    # ------------------------------------------------------------------
    ("Sensors", """
        CREATE TABLE IF NOT EXISTS Sensors (
            Sensor_id       INTEGER PRIMARY KEY AUTOINCREMENT,      -- 传感器记录主键，库内唯一
            Device_id       INTEGER NOT NULL,                       -- 协议编号：0 系统级 / 1~15 轴 / 21~25 臂 / 31~35 压力 / 36~40 陀螺
            Sensor_descript TEXT,                                   -- 传感器描述
            Is_read         INTEGER NOT NULL,                       -- 能力声明：1 上行 / 2 下行 / 3 双向
            Module_id       INTEGER NOT NULL,                       -- 模块 CAN SEG
            Arm_id          INTEGER NOT NULL,                       -- 机械臂协议编号 21~25
            Unit_address    INTEGER NOT NULL,                       -- 单元内定义的地址
            Creator_id      INTEGER NOT NULL,
            Create_time     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Del_flag        BOOLEAN DEFAULT 0,
            Notes           TEXT,
            FOREIGN KEY (Module_id, Arm_id) REFERENCES Unit(Module_id, Arm_id),
            FOREIGN KEY (Creator_id)        REFERENCES Users(User_id),
            UNIQUE (Module_id, Device_id)
        );
    """),

    # ------------------------------------------------------------------
    # 6. Drawings 图纸表  row=23~34
    #    New_version_id 与 Drawings_version 互相引用（环），SQLite 允许先建后校验。
    # ------------------------------------------------------------------
    ("Drawings", """
        CREATE TABLE IF NOT EXISTS Drawings (
            Drawing_id            INTEGER PRIMARY KEY,              -- 图纸ID号
            Drawing_name          TEXT    NOT NULL,                 -- 图纸名
            Drawing_descript      TEXT    NOT NULL,                 -- 图纸描述
            Drawing_file_address  TEXT    NOT NULL,                 -- 最新图纸文件存放路径
            Creator_id            INTEGER NOT NULL,
            Create_time           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Modify_time           DATETIME,
            New_version_id        INTEGER,                          -- 最新版本号，必须属于当前图纸（应用层校验）
            Del_flag              BOOLEAN DEFAULT 0,
            Notes                 TEXT,
            FOREIGN KEY (Creator_id)     REFERENCES Users(User_id),
            FOREIGN KEY (New_version_id) REFERENCES Drawings_version(Drawings_version_id)
        );
    """),

    # ------------------------------------------------------------------
    # 7. Drawings_version 图纸版本表  row=36~46
    # ------------------------------------------------------------------
    ("Drawings_version", """
        CREATE TABLE IF NOT EXISTS Drawings_version (
            Drawings_version_id   INTEGER PRIMARY KEY,              -- 图纸版本ID号
            Drawing_id            INTEGER NOT NULL,                 -- 所属图纸
            Drawing_file_address  TEXT    NOT NULL,                 -- 该版本图纸文件路径
            Creator_id            INTEGER NOT NULL,
            Create_time           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Modify_id             INTEGER NOT NULL,                 -- 图纸修改者
            Modify_time           DATETIME,
            Del_flag              BOOLEAN DEFAULT 0,
            Notes                 TEXT,
            FOREIGN KEY (Drawing_id) REFERENCES Drawings(Drawing_id),
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id),
            FOREIGN KEY (Modify_id)  REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 8. Workflows 工作流表  row=92~101
    # ------------------------------------------------------------------
    ("Workflows", """
        CREATE TABLE IF NOT EXISTS Workflows (
            Workflow_id       INTEGER PRIMARY KEY,                  -- 工作流ID号
            Workflow_name     TEXT    NOT NULL,
            Workflow_descript TEXT,
            Creator_id        INTEGER NOT NULL,
            Create_time       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Modify_time       DATETIME,
            Del_flag          BOOLEAN DEFAULT 0,
            Notes             TEXT,
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 9. Works 工作表  row=75~89
    #    Module_id / Unit_id / Sensor_id 三者均可空，指向库内编码，不指向协议号。
    # ------------------------------------------------------------------
    ("Works", """
        CREATE TABLE IF NOT EXISTS Works (
            Work_id         INTEGER PRIMARY KEY,                    -- 工作ID号
            Work_name       TEXT    NOT NULL,
            Work_descript   TEXT,
            Drawing_id      INTEGER,
            Module_id       INTEGER,                                -- 引用 Module.Module_id（CAN SEG）
            Unit_id         INTEGER,                                -- 引用 Unit.Unit_id（库内主键）
            Sensor_id       INTEGER,                                -- 引用 Sensors.Sensor_id（库内主键）
            Data            TEXT,                                   -- 非结构化数据，推荐 json
            Creator_id      INTEGER NOT NULL,
            Create_time     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Modify_time     DATETIME,
            Del_flag        BOOLEAN DEFAULT 0,
            Notes           TEXT,
            FOREIGN KEY (Drawing_id) REFERENCES Drawings(Drawing_id),
            FOREIGN KEY (Module_id)  REFERENCES Module(Module_id),
            FOREIGN KEY (Unit_id)    REFERENCES Unit(Unit_id),
            FOREIGN KEY (Sensor_id)  REFERENCES Sensors(Sensor_id),
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 10. Tasks 任务表  row=49~62
    #     Status 已从 varchar 改为 int（0 待分配 / 1 已分配 / 2 进行中 / 3 已完成 / 4 已暂停）
    # ------------------------------------------------------------------
    ("Tasks", """
        CREATE TABLE IF NOT EXISTS Tasks (
            Task_id            INTEGER PRIMARY KEY,                 -- 任务ID号
            Task_name          TEXT    NOT NULL,
            Task_descript      TEXT,
            Workflow_id        INTEGER,
            Drawing_id         INTEGER,                             -- 图纸在工作里绑定，此处可空
            Creator_id         INTEGER NOT NULL,
            Create_time        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Task_assignment_id INTEGER,                             -- 分配者ID，来源于 Users.User_id
            Status             INTEGER NOT NULL DEFAULT 0,          -- 飞书默认值写作 "0."
            Modify_time        DATETIME,
            Del_flag           BOOLEAN DEFAULT 0,
            Notes              TEXT,
            FOREIGN KEY (Workflow_id)        REFERENCES Workflows(Workflow_id),
            FOREIGN KEY (Drawing_id)         REFERENCES Drawings(Drawing_id),
            FOREIGN KEY (Creator_id)         REFERENCES Users(User_id),
            FOREIGN KEY (Task_assignment_id) REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 11. Tasks_tracing 任务跟踪表  row=65~73
    #     Operate_type：0 启动 / 1 暂停 / 2 恢复 / 3 结束 / 4 编辑 / 5 调度入流水线 / 6 删除
    # ------------------------------------------------------------------
    ("Tasks_tracing", """
        CREATE TABLE IF NOT EXISTS Tasks_tracing (
            Tasks_tracing_id INTEGER PRIMARY KEY,                   -- 任务跟踪ID号
            Task_id          INTEGER NOT NULL,
            Operate_type     INTEGER NOT NULL,
            Workflow_id      INTEGER,                               -- 操作时未绑定工作流则为 NULL
            Operator_id      INTEGER NOT NULL,                      -- 操作人（原拼写 operater 已修正）
            Operate_time     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Notes            TEXT,
            FOREIGN KEY (Task_id)     REFERENCES Tasks(Task_id),
            FOREIGN KEY (Workflow_id) REFERENCES Workflows(Workflow_id),
            FOREIGN KEY (Operator_id) REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 12. Work_flow_relations 工作流关系表  row=104~114
    # ------------------------------------------------------------------
    ("Work_flow_relations", """
        CREATE TABLE IF NOT EXISTS Work_flow_relations (
            Work_flow_relation_id INTEGER PRIMARY KEY,              -- 工作-工作流关系ID
            Workflow_id           INTEGER NOT NULL,
            Work_id               INTEGER NOT NULL,
            Flow_seq              INTEGER NOT NULL,                 -- 工作流序号
            Creator_id            INTEGER NOT NULL,
            Create_time           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Modify_time           DATETIME,
            Del_flag              BOOLEAN DEFAULT 0,
            Notes                 TEXT,
            FOREIGN KEY (Workflow_id) REFERENCES Workflows(Workflow_id),
            FOREIGN KEY (Work_id)     REFERENCES Works(Work_id),
            FOREIGN KEY (Creator_id)  REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 13. Sensor_logs 传感器日志表（含电机）  row=170~181
    #     Sensor_log_id 自增主键 + (Sensor_id, Create_time) 普通联合索引。
    #     注意：飞书 row=176 的说明里还写着「与 Create_time 组成联合主键」，
    #           与 row=172（自增主键）/row=181（普通索引）矛盾，本脚本按后两者落地。
    # ------------------------------------------------------------------
    ("Sensor_logs", """
        CREATE TABLE IF NOT EXISTS Sensor_logs (
            Sensor_log_id INTEGER PRIMARY KEY AUTOINCREMENT,        -- 日志记录ID（飞书 row=172）
            Create_time   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Creator_id    INTEGER NOT NULL,
            Work_id       INTEGER NOT NULL,
            Sensor_id     INTEGER NOT NULL,                         -- 传感器库内主键（引用 Sensors.Sensor_id）
            Is_read       INTEGER NOT NULL,                          -- 实际方向：1 上行 / 2 下行
            Data          TEXT    NOT NULL,                          -- json
            Del_flag      BOOLEAN DEFAULT 0,
            Notes         TEXT,
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id),
            FOREIGN KEY (Work_id)    REFERENCES Works(Work_id),
            FOREIGN KEY (Sensor_id)  REFERENCES Sensors(Sensor_id)
        );
    """),

    # ------------------------------------------------------------------
    # 14. Calculation 计算解析数据日志表  row=184~197
    #     Module_id/Unit_id/Device_id 均可空：整模块记录留空，单轴记录填 Device_id。
    # ------------------------------------------------------------------
    ("Calculation", """
        CREATE TABLE IF NOT EXISTS Calculation (
            Calculation_id INTEGER PRIMARY KEY AUTOINCREMENT,       -- 计算记录ID
            Create_time    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,  -- 允许重复
            Creator_id     INTEGER NOT NULL,
            Work_id        INTEGER NOT NULL,
            Module_id      INTEGER,                                 -- 引用 Module.Module_id（CAN SEG）
            Unit_id        INTEGER,                                 -- 引用 Unit.Unit_id（库内主键）
            Device_id      INTEGER,                                 -- 模块内电机轴号
            Is_read        INTEGER NOT NULL,                        -- 实际方向：1 上行 / 2 下行
            Coordinates    TEXT,                                    -- 坐标 json
            Axis_result    TEXT,                                    -- 各轴调整量 json（旋转/摆动=度，伸缩=mm）
            Del_flag       BOOLEAN DEFAULT 0,
            Notes          TEXT,
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id),
            FOREIGN KEY (Work_id)    REFERENCES Works(Work_id),
            FOREIGN KEY (Module_id)  REFERENCES Module(Module_id),
            FOREIGN KEY (Unit_id)    REFERENCES Unit(Unit_id)
        );
    """),

    # ------------------------------------------------------------------
    # 15. Point_data 点云图解析数据表  row=200~209
    # ------------------------------------------------------------------
    ("Point_data", """
        CREATE TABLE IF NOT EXISTS Point_data (
            Point_data_id INTEGER PRIMARY KEY AUTOINCREMENT,        -- 点云解析记录ID
            Create_time   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,  -- 允许重复
            Creator_id    INTEGER NOT NULL,
            Module_id     INTEGER,                                  -- 引用 Module.Module_id（CAN SEG）
            Point         TEXT    NOT NULL,                         -- 模块范围内全部点云坐标 json
            Arms_address  TEXT    NOT NULL,                         -- 参与解析的机械臂底座坐标 json（每组以 Arm_id 标识）
            Del_flag      BOOLEAN DEFAULT 0,
            Notes         TEXT,
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id),
            FOREIGN KEY (Module_id)  REFERENCES Module(Module_id)
        );
    """),

    # ------------------------------------------------------------------
    # 16. Fine_tuning 微调记录表  row=212~234
    #     Module_id + Arm_id 组合外键 → Unit(Module_id, Arm_id)。
    #     Module_descript / Module_address 为飞书保留的冗余快照列（row=217、225）。
    # ------------------------------------------------------------------
    ("Fine_tuning", """
        CREATE TABLE IF NOT EXISTS Fine_tuning (
            Fine_tuning_id     INTEGER PRIMARY KEY AUTOINCREMENT,   -- 微调记录ID
            Module_id          INTEGER NOT NULL,
            Arm_id             INTEGER NOT NULL,
            Module_descript    TEXT,                                -- 模块描述冗余快照
            Parameter_name     VARCHAR(100) NOT NULL,               -- rotation / swing / telescopic
            Old_value          REAL,                                -- 下发前位置
            Observed_position  REAL,                                -- 到位实测绝对位置（angle/100）
            Creator_id         INTEGER NOT NULL,
            Create_time        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Notes              TEXT,
            Del_flag           BOOLEAN DEFAULT 0,
            Module_address     TEXT,                                -- 模块通信地址冗余快照
            Requested_delta    REAL,                                -- 本次下发增量（页面输入值）
            Expected_value     REAL,                                -- 应到值 = Old_value + Requested_delta
            Observed_delta     REAL,                                -- 实测增量
            Deviation          REAL,                                -- 偏差 = Observed_delta - Requested_delta
            Position_error     REAL,                                -- 固件自报误差（pos_error/100），仅参考
            Outcome            VARCHAR(20),                         -- moved / no_motion / unknown
            Outcome_by         INTEGER,                             -- 人工判定操作人
            Outcome_at         DATETIME,                            -- 人工判定时间（UTC）
            FOREIGN KEY (Module_id, Arm_id) REFERENCES Unit(Module_id, Arm_id),
            FOREIGN KEY (Creator_id)        REFERENCES Users(User_id),
            FOREIGN KEY (Outcome_by)        REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 17. Fine_tuning_config 微调配置表  row=237~247
    #     三条单列外键：Module_id→Module.Module_id、Unit_id→Unit.Unit_id、Sensor_id→Sensors.Sensor_id
    # ------------------------------------------------------------------
    ("Fine_tuning_config", """
        CREATE TABLE IF NOT EXISTS Fine_tuning_config (
            Fine_tuning_config_id INTEGER PRIMARY KEY AUTOINCREMENT,  -- 配置ID
            Module_id             INTEGER NOT NULL,                  -- 所属模块 CAN SEG
            Unit_id               INTEGER NOT NULL,                  -- 机械臂库内主键
            Sensor_id             INTEGER NOT NULL,                  -- 传感器库内主键
            Config_json           TEXT    NOT NULL,                  -- 微调页面参数 json
            Creator_id            INTEGER NOT NULL,
            Create_time           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            Notes                 TEXT,
            Del_flag              BOOLEAN DEFAULT 0,
            FOREIGN KEY (Module_id)  REFERENCES Module(Module_id),
            FOREIGN KEY (Unit_id)    REFERENCES Unit(Unit_id),
            FOREIGN KEY (Sensor_id)  REFERENCES Sensors(Sensor_id),
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 18. Can_event_log CAN 回传事件记录表  row=250~262
    #     组合主键 (Create_time, Module_id, Device_id, Node, Event_type)。
    #     Creator_id 在此表语义是「写入节点标识，hardware_node 固定 1」，**不是** Users 外键，
    #     故不建 FK（飞书 row=257 只写默认值 1，未标外键）。
    # ------------------------------------------------------------------
    ("Can_event_log", """
        CREATE TABLE IF NOT EXISTS Can_event_log (
            Create_time  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,  -- 微秒级 YYYY-MM-DD HH:MM:SS.fff
            Device_id    INTEGER NOT NULL,                          -- AXIS：0 系统级 / 1~15 轴 / 21~25 臂级
            Node         INTEGER NOT NULL,                          -- CAN 节点：0 本模块广播 / 1 主控 / 2~21 驱动
            Event_type   INTEGER NOT NULL,                          -- 1 到位 …… 10 启动握手
            Module_id    INTEGER NOT NULL,                          -- CAN 帧 SEG
            Creator_id   INTEGER NOT NULL DEFAULT 1,                -- 写入节点标识（非用户ID）
            Work_id      INTEGER NOT NULL DEFAULT 1,                -- 工单号，默认 1
            Is_read      INTEGER NOT NULL DEFAULT 1,                -- 1 上行 / 预留 2 下行
            Data         TEXT    NOT NULL,                          -- 事件详情 json
            Notes        TEXT,                                      -- 事件中文描述
            Del_flag     BOOLEAN DEFAULT 0,
            PRIMARY KEY (Create_time, Module_id, Device_id, Node, Event_type)
        );
    """),

    # ------------------------------------------------------------------
    # 19. Fine_tuning_batches 微调批次表  row=265~279
    #     Batch_id = UUID 字符串主键；Request_id 唯一（幂等）；Target_key 唯一但可空。
    # ------------------------------------------------------------------
    ("Fine_tuning_batches", """
        CREATE TABLE IF NOT EXISTS Fine_tuning_batches (
            Batch_id         VARCHAR(36) PRIMARY KEY,               -- 批次ID（UUID）
            Request_id       VARCHAR(80) NOT NULL UNIQUE,           -- 前端请求ID，全局唯一（幂等）
            Target_key       VARCHAR(80) UNIQUE,                    -- 未完成批次目标锁，终结后置空
            Module_id        INTEGER NOT NULL,                      -- 引用 Module.Module_id（CAN SEG）
            Arm_id           INTEGER NOT NULL,                      -- 机械臂协议编号 21~25
            Creator_id       INTEGER NOT NULL,
            Request_json     TEXT    NOT NULL,                      -- 批次请求 json
            Progress_json    TEXT    NOT NULL,                      -- 批次进度 json
            Status           VARCHAR(30) NOT NULL,                  -- queued/checking/executing/completed/uncertain/blocked/closed
            Message          TEXT    NOT NULL,                      -- 执行与拒绝原因中文说明
            Cancel_requested BOOLEAN NOT NULL DEFAULT 0,
            Create_time      DATETIME DEFAULT CURRENT_TIMESTAMP,
            Update_time      DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 20. Control_sessions 模块握手会话表  row=282~296
    # ------------------------------------------------------------------
    ("Control_sessions", """
        CREATE TABLE IF NOT EXISTS Control_sessions (
            Session_id          VARCHAR(36) PRIMARY KEY,            -- 会话ID（UUID）
            Module_id           INTEGER NOT NULL,                   -- 最近绑定的模块 CAN SEG
            Module_row_id       INTEGER,                            -- 最近绑定的模块库内主键
            X                   INTEGER,                            -- 模块地址高 4 位
            Y                   INTEGER,                            -- 模块地址低 4 位
            Arm_ids_json        TEXT    NOT NULL,                   -- 最近绑定模块的 Arm_id 列表 json
            Bindings_json       TEXT,                               -- 跨模块已绑机械臂清单 json
            Connection_revision INTEGER,                            -- 建立会话时的后端连接版本号
            Creator_id          INTEGER NOT NULL DEFAULT 1,
            Create_time         DATETIME DEFAULT CURRENT_TIMESTAMP,
            Last_active_time    DATETIME DEFAULT CURRENT_TIMESTAMP,
            Invalidated_time    DATETIME,
            Invalid_reason      VARCHAR(60),                        -- closed/superseded/connection_changed/expired/missing
            FOREIGN KEY (Creator_id)    REFERENCES Users(User_id),
            FOREIGN KEY (Module_row_id) REFERENCES Module(Module_row_id)
        );
    """),

    # ------------------------------------------------------------------
    # 21. Control_stop_holds 分级局部停记录表  row=299~311
    # ------------------------------------------------------------------
    ("Control_stop_holds", """
        CREATE TABLE IF NOT EXISTS Control_stop_holds (
            Hold_id        INTEGER PRIMARY KEY AUTOINCREMENT,       -- 记录ID
            Mode           VARCHAR(10) NOT NULL DEFAULT 'real',     -- real 真机 / mock 模拟
            Scope          VARCHAR(10) NOT NULL,                    -- module 整模块 / arm 单臂 / axis 单轴
            Module_id      INTEGER NOT NULL,                        -- 目标模块 CAN SEG
            Device_id      INTEGER,                                 -- axis=1~15 / arm=21~25 / module=空
            State          VARCHAR(30) NOT NULL DEFAULT 'requested',-- requested / held / cleared
            Message        TEXT,
            Creator_id     INTEGER NOT NULL DEFAULT 1,
            Create_time    DATETIME DEFAULT CURRENT_TIMESTAMP,
            Cleared_time   DATETIME,
            Cleared_reason VARCHAR(40),
            FOREIGN KEY (Creator_id) REFERENCES Users(User_id)
        );
    """),

    # ------------------------------------------------------------------
    # 22. Control_safety 全局安全状态表  row=314~318
    #     固定两行：1=real、2=mock，两种环境急停状态互不干扰。
    # ------------------------------------------------------------------
    ("Control_safety", """
        CREATE TABLE IF NOT EXISTS Control_safety (
            Safety_id  INTEGER PRIMARY KEY,                         -- 1 real / 2 mock
            State      VARCHAR(30) NOT NULL DEFAULT 'clear',        -- clear/stop_requested/stop_sent/stop_unknown/release_sent
            Generation INTEGER NOT NULL DEFAULT 0                   -- 状态代次，每次变化递增
        );
    """),

    # ------------------------------------------------------------------
    # 23. Ros_debug_settings ROS 连接与调试设置表  row=321~325
    #     固定单行 Setting_id=1。
    # ------------------------------------------------------------------
    ("Ros_debug_settings", """
        CREATE TABLE IF NOT EXISTS Ros_debug_settings (
            Setting_id  INTEGER PRIMARY KEY,                        -- 固定单行 =1
            Revision    INTEGER NOT NULL DEFAULT 0,                 -- 配置版本，每次保存递增
            Config_json TEXT    NOT NULL                            -- 调试设置 json
        );
    """),
]


# ======================================================================
# 索引
# 1) 飞书显式声明的索引：Sensor_logs(Sensor_id, Create_time)
# 2) ROS2 节点建表语句里自带的 Can_event_log 索引，为让脚本建出的库与节点运行时一致，一并建上
# ======================================================================

INDEXES = [
    # row=181 表级索引：加速按传感器与时间查询
    ("idx_sensor_logs_sensor_time",
     "CREATE INDEX IF NOT EXISTS idx_sensor_logs_sensor_time ON Sensor_logs(Sensor_id, Create_time);"),
    # 以下两条来自 ros2_robot_control_backend/scripts_me/hardware_node.py 的建表语句（飞书未列）
    ("idx_event_time",
     "CREATE INDEX IF NOT EXISTS idx_event_time ON Can_event_log(Create_time);"),
    ("idx_event_device",
     "CREATE INDEX IF NOT EXISTS idx_event_device ON Can_event_log(Device_id, Event_type);"),
]


def _one(cursor, sql, params=()):
    """取单行单列，无行返回 None（查重用）。"""
    row = cursor.execute(sql, params).fetchone()
    return None if row is None else row[0]


def _hash_default_password(verbose=True, plain="123456"):
    """默认密码哈希：优先 passlib(bcrypt)，不可用时回退预置哈希。

    与 sqlite_create.py 的差别：那边在模块顶层 `from passlib.context import ...`，
    无 passlib 的环境（如 ROS2 线的裸解释器）连脚本都 import 不进来；
    这里改为延迟导入，缺依赖也能照常建库。
    """
    try:
        from passlib.context import CryptContext

        return CryptContext(schemes=["bcrypt"], deprecated="auto").hash(plain)
    except Exception as exc:  # ModuleNotFoundError / bcrypt 版本不兼容等
        if verbose:
            print(f"  passlib/bcrypt 不可用（{type(exc).__name__}），改用预置哈希值")
        return FALLBACK_BCRYPT_HASH


def _initial_sensors(arm_index):
    """某条机械臂的传感器编号表：[(Device_id, 描述, Is_read, Unit_address), ...]

    Device_id 按 V2 五段值域落位：
        1~15   轴     每臂 3 轴，臂内偏移 旋转=1 / 摆动=2 / 伸缩=3
        31~35  压力   device_id = 31 + (臂序-1)
        36~40  陀螺   device_id = 36 + (臂序-1)

    V1（sqlite_create.py）每臂还有 3 行独立编码器（41/42/43，unit_addr 1~3）。
    V2 的 Device_id 值域没有编码器段，且 UNIQUE(Module_id, Device_id) 不允许与电机重复，
    而 ROS2 节点本来就是把位置反馈挂在同一轴设备上（angle/pos_error 同帧上报），
    因此编码器并入对应的电机行，不再单列——这是本移植唯一的「减行」处。
    """
    axis_base = (arm_index - 1) * 3
    return [
        # (device_id, 描述, Is_read, Unit_address)
        (axis_base + 1, "旋转电机", 3, 1),   # 3=双向：下发指令 + 上报位置
        (axis_base + 2, "摆动电机", 3, 2),
        (axis_base + 3, "伸缩电机", 3, 3),
        (PRESSURE_DEVICE_BASE + arm_index - 1, "压力传感器", 1, 0),   # 1=上行
        (GYRO_DEVICE_BASE + arm_index - 1, "陀螺仪传感器", 1, 4),
    ]


def seed_initial_data(conn, cursor, verbose=True):
    """写入初始数据（移植 sqlite_create.py 的初始信息，按 V2 列名与编号语义改写）。

    幂等：每次 INSERT 前先按业务唯一键查一次，重复执行不产生重复行。
    返回各表本次实际新增的行数。
    """
    created = {"Users": 0, "Type": 0, "Module": 0, "Unit": 0, "Sensors": 0, "Works": 0}
    password_hash = _hash_default_password(verbose)

    # ---- 1. 系统账号：admin 管理员 + system 系统内置（默认密码 123456）----
    # Creator_id 指向本表：首个管理员以自己为创建者，故 User_id=1 自引用即可通过外键
    for user_id, user_name in ((1, "admin"), (2, "system")):
        if _one(cursor, "SELECT User_id FROM Users WHERE User_id = ?", (user_id,)) is None:
            cursor.execute(
                """
                INSERT INTO Users
                    (User_id, User_name, Password, Type_id, Creator_id,
                     Create_time, Is_lock, Del_flag)
                VALUES (?, ?, ?, 1, 1, CURRENT_TIMESTAMP, 0, 0)
                """,
                (user_id, user_name, password_hash),
            )
            created["Users"] += 1
    conn.commit()

    # ---- 2. 自适应工装型号 Type ----
    if _one(cursor, 'SELECT Type_id FROM "Type" WHERE Type_id = ?', (INIT_TYPE_ID,)) is None:
        cursor.execute(
            """
            INSERT INTO "Type"
                (Type_id, Type_name, Type_descript, Creator_id, Create_time, Del_flag)
            VALUES (?, ?, ?, 1, CURRENT_TIMESTAMP, 0)
            """,
            (INIT_TYPE_ID, INIT_TYPE_NAME, INIT_TYPE_DESCRIPT),
        )
        created["Type"] += 1
    conn.commit()

    # ---- 3. 模块 Module ----
    # V1 的 Module_ID 一列在 V2 拆成两列：Module_row_id（库内自增主键，不填）
    # + Module_id（CAN SEG，填 0）。Unit/Works 等外键一律引用 Module_id，故下行据此查重。
    if _one(cursor, "SELECT Module_row_id FROM Module WHERE Module_id = ?", (INIT_MODULE_ID,)) is None:
        cursor.execute(
            """
            INSERT INTO Module
                (Module_id, Type_id, Module_descript, Module_address,
                 Creator_id, Create_time, Del_flag)
            VALUES (?, ?, ?, ?, 1, CURRENT_TIMESTAMP, 0)
            """,
            (INIT_MODULE_ID, INIT_TYPE_ID, INIT_MODULE_DESCRIPT, INIT_MODULE_ADDRESS),
        )
        created["Module"] += 1
    conn.commit()

    # ---- 4. 机械臂 Unit + 各臂传感器 Sensors ----
    for arm_index, (arm_id, arm_name) in enumerate(INIT_ARMS, start=1):
        unit_pk = _one(
            cursor,
            "SELECT Unit_id FROM Unit WHERE Module_id = ? AND Arm_id = ?",
            (INIT_MODULE_ID, arm_id),
        )
        if unit_pk is None:
            # V1 Unit_ID（32/64/96/128/160）是业务臂号，V2 改由 Arm_id(21~25) 承担，
            # Unit_id 让给自增主键，因此不再指定 Unit_id
            cursor.execute(
                """
                INSERT INTO Unit
                    (Arm_id, Unit_descript, Module_id, Creator_id, Create_time, Del_flag)
                VALUES (?, ?, ?, 1, CURRENT_TIMESTAMP, 0)
                """,
                (arm_id, arm_name, INIT_MODULE_ID),
            )
            unit_pk = cursor.lastrowid
            created["Unit"] += 1
        conn.commit()

        for device_id, sensor_desc, is_read, unit_address in _initial_sensors(arm_index):
            sensor_pk = _one(
                cursor,
                "SELECT Sensor_id FROM Sensors WHERE Module_id = ? AND Device_id = ?",
                (INIT_MODULE_ID, device_id),
            )
            if sensor_pk is None:
                cursor.execute(
                    """
                    INSERT INTO Sensors
                        (Device_id, Sensor_descript, Is_read, Module_id, Arm_id,
                         Unit_address, Creator_id, Create_time, Del_flag)
                    VALUES (?, ?, ?, ?, ?, ?, 1, CURRENT_TIMESTAMP, 0)
                    """,
                    (device_id, sensor_desc, is_read, INIT_MODULE_ID, arm_id, unit_address),
                )
                created["Sensors"] += 1
            else:
                # 已登记则就地校正，避免历史行的描述/方向/挂载臂与本次编号表不一致
                cursor.execute(
                    """
                    UPDATE Sensors
                       SET Sensor_descript = ?, Is_read = ?, Arm_id = ?,
                           Unit_address = ?, Del_flag = 0
                     WHERE Sensor_id = ?
                    """,
                    (sensor_desc, is_read, arm_id, unit_address, sensor_pk),
                )
        conn.commit()

    # ---- 5. 初始工作 Works ----
    # V1 的 works.unit_id/sensor_id 存的是 Unit.id / sensors.id（行主键），V2 保持同一口径，
    # 因此这里必须按 (Module_id, Arm_id) / (Module_id, Device_id) 反查自增主键，不能填 32/33。
    if _one(cursor, "SELECT Work_id FROM Works WHERE Work_id = 1") is None:
        unit_pk = _one(
            cursor,
            "SELECT Unit_id FROM Unit WHERE Module_id = ? AND Arm_id = ?",
            (INIT_MODULE_ID, INIT_ARMS[0][0]),
        )
        sensor_pk = _one(
            cursor,
            "SELECT Sensor_id FROM Sensors WHERE Module_id = ? AND Device_id = ?",
            (INIT_MODULE_ID, 1),
        )
        if unit_pk is None or sensor_pk is None:
            raise RuntimeError("初始工作引用的机械臂或传感器不存在")
        cursor.execute(
            """
            INSERT INTO Works
                (Work_id, Work_name, Module_id, Unit_id, Sensor_id,
                 Creator_id, Create_time, Del_flag)
            VALUES (1, '初始工作', ?, ?, ?, 1, CURRENT_TIMESTAMP, 0)
            """,
            (INIT_MODULE_ID, unit_pk, sensor_pk),
        )
        created["Works"] += 1
    conn.commit()

    # ---- 6. V2 设计要求的结构性固定行（非业务数据，建库即须就位）----
    # Control_safety：固定两行 1=real / 2=mock，两种环境的急停状态互不干扰
    for safety_id in (1, 2):
        cursor.execute(
            "INSERT OR IGNORE INTO Control_safety (Safety_id, State, Generation) "
            "VALUES (?, 'clear', 0)",
            (safety_id,),
        )
    # Ros_debug_settings：固定单行 Setting_id=1
    cursor.execute(
        "INSERT OR IGNORE INTO Ros_debug_settings (Setting_id, Revision, Config_json) "
        "VALUES (1, 0, '{}')"
    )
    conn.commit()

    # ---- 7. 向后兼容：修复可能存在的 Del_flag=NULL 数据（与 sqlite_create.py 同一处理）----
    # 语句全部预构建为字面常量，不含任何动态拼接（表名不可参数化，故逐表列出）；
    # 只列真正带 Del_flag 列的表——Tasks_tracing/Fine_tuning_batches/Control_* 无此列
    del_flag_fix_statements = (
        "UPDATE Users SET Del_flag = 0 WHERE Del_flag IS NULL",
        'UPDATE "Type" SET Del_flag = 0 WHERE Del_flag IS NULL',
        "UPDATE Module SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Unit SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Sensors SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Drawings SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Drawings_version SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Workflows SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Works SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Tasks SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Work_flow_relations SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Sensor_logs SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Can_event_log SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Calculation SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Point_data SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Fine_tuning SET Del_flag = 0 WHERE Del_flag IS NULL",
        "UPDATE Fine_tuning_config SET Del_flag = 0 WHERE Del_flag IS NULL",
    )
    for stmt in del_flag_fix_statements:
        cursor.execute(stmt)
    conn.commit()

    return created


# ---- V1 遗留库识别 ----
# SQLite 表名大小写不敏感：V1 的 sensors / point_data 会被
# CREATE TABLE IF NOT EXISTS Sensors / Point_data 当成「已存在」直接复用，
# 于是 V2 代码去读 V1 的列（如 Sensors.Arm_id 不存在）→ 运行期全是 no such column。
_V1_ONLY_TABLES = ("sensor_log", "device", "model")
_V2_REQUIRED_COLUMNS = {"sensors": ("Sensor_id", "Device_id", "Arm_id")}


def detect_v1_contamination(cursor):
    """返回"疑似 V1 遗留库"的证据列表；空列表 = 干净（含全新空文件）"""
    names = {
        r[0].lower()
        for r in cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    hits = [f"存在 V1 专有表 {t}" for t in _V1_ONLY_TABLES if t in names]
    for table, required in _V2_REQUIRED_COLUMNS.items():
        if table in names:
            cols = {r[1] for r in cursor.execute(f'PRAGMA table_info("{table}")')}
            missing = [c for c in required if c not in cols]
            if missing:
                hits.append(f"表 {table} 缺 V2 列 {missing}（旧 V1 结构）")
    return hits


def create_ros2_database(db_path=DB_PATH, verbose=True, seed=True, force=False):
    """按飞书 V2.0 建表并创建索引；已存在的表/索引不重建（IF NOT EXISTS，可重复执行）。

    seed=True（默认）时在建表后写入初始数据，见 seed_initial_data()。
    force=False（默认）时有两道守卫：
      1) 目标是 ROS1 主库名（ros_database.db 等）→ 直接拒绝：两线必须物理隔离；
      2) 目标文件是 V1 遗留库 → 拒绝，避免 V1/V2 同名表混建。
    """
    if not force and os.path.basename(db_path).lower() in ROS1_DB_NAMES:
        raise SystemExit(
            f"❌ 拒绝把 V2 表建到 ROS1 主库上：{os.path.abspath(db_path)}\n"
            f"   V2 库固定为 <仓库根>/{V2_DB_NAME}（设计文档 §6.1），换路径重跑；"
            "确实要覆盖 ROS1 主库才加 --force"
        )

    db_dir = os.path.dirname(db_path)
    if db_dir and not os.path.exists(db_dir):
        os.makedirs(db_dir)

    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    # ---- 建库前守卫：拒绝往 V1 遗留库里建 V2 表 ----
    if not force:
        hits = detect_v1_contamination(cursor)
        if hits:
            conn.close()
            raise SystemExit(
                f"❌ 目标文件疑似 ROS1(V1) 遗留库，已中止：{db_path}\n   "
                + "\n   ".join(hits)
                + "\n   V1 与 V2 的 sensors/point_data 同名不同结构（表名大小写不敏感），"
                  "混建后 V2 代码读不到 Arm_id 等列。\n"
                  "   处理：把旧文件改名备份（或换一个路径）后重跑；确实要混用请加 --force"
            )

    # 建库阶段开启外键校验，顺带验证每条 FK 的目标键（主键/唯一键）确实存在
    cursor.execute("PRAGMA foreign_keys = ON;")
    # WAL 是库级持久属性，节点侧也都在用，建库时统一设上
    cursor.execute("PRAGMA journal_mode = WAL;")

    for name, ddl in TABLES:
        cursor.execute(ddl)
        if verbose:
            print(f"  建表 {name}")

    for name, ddl in INDEXES:
        cursor.execute(ddl)
        if verbose:
            print(f"  建索引 {name}")

    conn.commit()

    if seed:
        if verbose:
            print("\n写入初始数据：")
        seeded = seed_initial_data(conn, cursor, verbose)
        if verbose:
            detail = "、".join(f"{k}+{v}" for k, v in seeded.items() if v)
            print(f"  完成（本次新增：{detail or '无，均已存在'}）")
    else:
        if verbose:
            print("\n已跳过初始数据（--no-seed）")

    # ---- 建库后自检：表数、外键完整性、每表列数 ----
    created = [
        r[0]
        for r in cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    missing = [n for n, _ in TABLES if n not in created]
    if missing:
        conn.close()
        raise RuntimeError(f"建表后自检失败，缺表：{missing}")
    # 设计文档 §6.1 定为 23 张：少一张就是脚本漏声明（上面已拦），多出来的表说明
    # 库被别的线的 DDL 混入了（典型是 V1 节点建的 sensor_log），只告警不阻断，
    # 否则库里一旦混入 V1 表就再也跑不了本脚本。
    if verbose:
        print(f"\n共 {len(created)} 张表（设计文档期望 {EXPECTED_TABLE_COUNT}）：{', '.join(created)}")
    if len(created) > EXPECTED_TABLE_COUNT:
        extra = [n for n in created if n not in {t for t, _ in TABLES}]
        print(
            f"  ⚠️ 多出 {len(created) - EXPECTED_TABLE_COUNT} 张不属于 V2 的表：{', '.join(extra)}"
            "（疑似 V1 线 DDL 混入；V2 库应只含设计文档 §6.1 的 23 张）"
        )
        for table in created:
            col_count = len(cursor.execute(f'PRAGMA table_info("{table}")').fetchall())
            fk_count = len(cursor.execute(f'PRAGMA foreign_key_list("{table}")').fetchall())
            print(f"  {table:<22} 列={col_count:<3} 外键={fk_count}")

    conn.close()
    return created


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    do_seed = "--no-seed" not in sys.argv[1:]
    force = "--force" in sys.argv[1:]
    target = args[0] if args else DB_PATH
    print(f"按飞书《数据库设计V2.0（统一ID命名版）》建库：{os.path.abspath(target)}")
    create_ros2_database(target, seed=do_seed, force=force)
    print(f"\n完成，数据库位于：{os.path.abspath(target)}")
