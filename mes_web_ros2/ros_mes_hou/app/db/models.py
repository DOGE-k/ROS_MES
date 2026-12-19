"""ROS2 数据库模型，按《数据库设计V2.0（统一ID命名版）》定义。

数据库列和新代码使用 V2 名称。旧 Python 属性通过 synonym 兼容现有接口，
不会额外创建旧列。Unit_id/Sensor_id 是行主键，Arm_id/Device_id 是协议编号。
"""
from sqlalchemy import (
    Boolean, Column, DateTime, ForeignKey, ForeignKeyConstraint, Index,
    Integer, REAL, String, Text, UniqueConstraint, false, text,
)
from sqlalchemy.orm import synonym
from sqlalchemy.sql import func

from app.db.database import Base


class User(Base):
    __tablename__ = "Users"

    # 用户ID号
    User_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 用户登录名
    User_name = Column(Text, nullable=False)
    # 密码，加密存放
    Password = Column(Text, nullable=False)
    # 用户类型id，暂定管理员为1，操作员为2，不单独定义表格
    Type_id = Column(Integer, nullable=False, default=2, server_default=text("2"))
    # 用户创建者ID，来源于用户表，第一个管理员是系统创建的，这里输入自己的ID
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 是否锁定
    Is_lock = Column(Boolean, nullable=False, default=False, server_default=false())
    # 锁定时间
    Lock_time = Column(DateTime(timezone=True), nullable=True)
    # 姓名
    Name = Column(String(20), nullable=True)
    # 头像，存储头像路径
    Head_image = Column(String(255), nullable=True)
    # 出生日期
    Birthday = Column(DateTime(timezone=True), nullable=True)
    # 性别，存放定义如下：0保密；1男；2女
    Sex = Column(Integer, nullable=True)
    # 最新修改时间
    Modify_time = Column(DateTime(timezone=True), nullable=True)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    User_ID = synonym("User_id")
    Username = synonym("User_name")
    Type_ID = synonym("Type_id")
    Creator_ID = synonym("Creator_id")
    Createtime = synonym("Create_time")
    Islock = synonym("Is_lock")
    Locktime = synonym("Lock_time")
    Headimage = synonym("Head_image")
    Modifytime = synonym("Modify_time")
    del_flag = synonym("Del_flag")


class Drawing(Base):
    __tablename__ = "Drawings"

    # 图纸ID号
    Drawing_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 图纸名
    Drawing_name = Column(Text, nullable=False)
    # 图纸描述
    Drawing_descript = Column(Text, nullable=False)
    # 最新图纸文件存放路径
    Drawing_file_address = Column(Text, nullable=False)
    # 图纸创建者ID，来源于用户表
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 最新修改时间
    Modify_time = Column(DateTime(timezone=True), nullable=True)
    # 最新版本号，来源于图纸版本表，该版本必须属于当前图纸
    New_version_id = Column(Integer, nullable=True)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["Drawing_id", "New_version_id"],
            ["Drawings_version.Drawing_id", "Drawings_version.Drawings_version_id"],
            name="fk_drawing_latest_version",
        ),
    )

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    Drawing_ID = synonym("Drawing_id")
    Drawingname = synonym("Drawing_name")
    Drawingdescripte = synonym("Drawing_descript")
    Drawingfile = synonym("Drawing_file_address")
    Creator_ID = synonym("Creator_id")
    Createtime = synonym("Create_time")
    Modifytime = synonym("Modify_time")
    NewVersion_ID = synonym("New_version_id")
    del_flag = synonym("Del_flag")


class DrawingVersion(Base):
    __tablename__ = "Drawings_version"

    # 图纸版本ID号
    Drawings_version_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 图纸ID号，来源于图纸表
    Drawing_id = Column(Integer, ForeignKey("Drawings.Drawing_id"), nullable=False)
    # 当前图纸文件存放路径，当图纸修改，版本表记录图纸的文件，同时更新图纸表中最新的文件存放路径
    Drawing_file_address = Column(Text, nullable=False)
    # 图纸创建者ID，来源于用户表
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 图纸修改者ID，来源于用户表
    Modify_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 最新修改时间
    Modify_time = Column(DateTime(timezone=True), nullable=True)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("Drawing_id", "Drawings_version_id", name="uq_drawing_version_owner"),
    )

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    DrawingsVersion_ID = synonym("Drawings_version_id")
    Drawing_ID = synonym("Drawing_id")
    Drawingfile = synonym("Drawing_file_address")
    Creator_ID = synonym("Creator_id")
    Createtime = synonym("Create_time")
    Modify_ID = synonym("Modify_id")
    Modifytime = synonym("Modify_time")
    del_flag = synonym("Del_flag")


class Task(Base):
    __tablename__ = "Tasks"

    # 任务ID号
    Task_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 任务名
    Task_name = Column(Text, nullable=False)
    # 任务描述
    Task_descript = Column(Text, nullable=True)
    # 工作流ID号，来源于工作流表
    Workflow_id = Column(Integer, ForeignKey("Workflows.Workflow_id"), nullable=True)
    # 图纸ID号，来源于图纸表（放到工作里去绑定）
    Drawing_id = Column(Integer, ForeignKey("Drawings.Drawing_id"), nullable=True)
    # 创建者ID，来源于用户表
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 分配者ID，来源于用户表 （Users.User_id）
    Task_assignment_id = Column(Integer, ForeignKey("Users.User_id"), nullable=True)
    # 当前状态：0待分配，1已分配，2进行中，3已完成，4已暂停
    Status = Column(Integer, nullable=False, default=0, server_default=text("0"))
    # 最新修改时间
    Modify_time = Column(DateTime(timezone=True), nullable=True)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    Task_ID = synonym("Task_id")
    Taskname = synonym("Task_name")
    Taskdescripte = synonym("Task_descript")
    Workflow_ID = synonym("Workflow_id")
    Drawing_ID = synonym("Drawing_id")
    creater_id = synonym("Creator_id")
    Createtime = synonym("Create_time")
    TaskAssignment_id = synonym("Task_assignment_id")
    Modifytime = synonym("Modify_time")
    del_flag = synonym("Del_flag")


class TasksTracing(Base):
    __tablename__ = "Tasks_tracing"

    # 任务跟踪ID号
    Tasks_tracing_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 任务ID号，来源于任务表
    Task_id = Column(Integer, ForeignKey("Tasks.Task_id"), nullable=False)
    # 操作类型：0 启动，1 暂停，2 恢复，3 结束，4 编辑，5 调度入流水线，6 删除
    Operate_type = Column(Integer, nullable=False)
    # 操作发生时的工作流，未绑定时保持 NULL，后续补绑不回填历史。
    Workflow_id = Column(Integer, ForeignKey("Workflows.Workflow_id"), nullable=True)
    # 操作人ID，来源于用户表
    Operator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 操作时间，当状态改变存放这条记录后，Task表中的当前状态需做相应修改
    Operate_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    TasksTracing_ID = synonym("Tasks_tracing_id")
    Task_ID = synonym("Task_id")
    operate_type = synonym("Operate_type")
    Workflow_ID = synonym("Workflow_id")
    operater_ID = synonym("Operator_id")
    operate_time = synonym("Operate_time")


class Work(Base):
    __tablename__ = "Works"

    # 工作ID号
    Work_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 工作名称
    Work_name = Column(Text, nullable=False)
    # 工作描述
    Work_descript = Column(Text, nullable=True)
    # 工作使用的图纸ID，来源于图纸表
    Drawing_id = Column(Integer, ForeignKey("Drawings.Drawing_id"), nullable=True)
    # 工作使用的模块ID，来源于模块表,引用 Module.Module_id（CAN SEG）
    Module_id = Column(Integer, ForeignKey("Module.Module_id"), nullable=True)
    # 工作使用的机械臂数据库主键，来源于Unit.Unit_id
    Unit_id = Column(Integer, ForeignKey("Unit.Unit_id"), nullable=True)
    # 工作使用的传感器数据库主键，来源于Sensors.Sensor_id
    Sensor_id = Column(Integer, ForeignKey("Sensors.Sensor_id"), nullable=True)
    # 工作产生的数据，由于工作数据非结构化，推荐使用json存放
    Data = Column(Text, nullable=True)
    # 创建者ID，来源于用户表
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 最新修改时间
    Modify_time = Column(DateTime(timezone=True), nullable=True)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    Work_ID = synonym("Work_id")
    Workname = synonym("Work_name")
    WorkDescript = synonym("Work_descript")
    Drawing_ID = synonym("Drawing_id")
    Module_ID = synonym("Module_id")
    unit_id = synonym("Unit_id")
    sensor_id = synonym("Sensor_id")
    data = synonym("Data")
    creater_id = synonym("Creator_id")
    Createtime = synonym("Create_time")
    Modifytime = synonym("Modify_time")
    del_flag = synonym("Del_flag")


class Workflow(Base):
    __tablename__ = "Workflows"

    # 工作流ID号
    Workflow_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 工作流名称
    Workflow_name = Column(Text, nullable=False)
    # 工作流描述
    Workflow_descript = Column(Text, nullable=True)
    # 创建者ID，来源于用户表
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 最新修改时间
    Modify_time = Column(DateTime(timezone=True), nullable=True)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    Workflow_ID = synonym("Workflow_id")
    Workflowname = synonym("Workflow_name")
    WorkflowDescript = synonym("Workflow_descript")
    creater_id = synonym("Creator_id")
    Createtime = synonym("Create_time")
    Modifytime = synonym("Modify_time")
    del_flag = synonym("Del_flag")


class WorkFlowRelation(Base):
    __tablename__ = "Work_flow_relations"

    # 工作-工作流关系ID
    Work_flow_relation_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 工作流ID号
    Workflow_id = Column(Integer, ForeignKey("Workflows.Workflow_id"), nullable=False)
    # 工作ID号，来源于工作表
    Work_id = Column(Integer, ForeignKey("Works.Work_id"), nullable=False)
    # 工作流序号
    Flow_seq = Column(Integer, nullable=False)
    # 创建者ID，来源于用户表
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 最新修改时间
    Modify_time = Column(DateTime(timezone=True), nullable=True)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    work_flow_relation_ID = synonym("Work_flow_relation_id")
    Workflow_ID = synonym("Workflow_id")
    Work_ID = synonym("Work_id")
    flow_seq = synonym("Flow_seq")
    creater_id = synonym("Creator_id")
    Createtime = synonym("Create_time")
    Modifytime = synonym("Modify_time")
    del_flag = synonym("Del_flag")


class Type(Base):
    __tablename__ = "Type"

    # 型号ID号
    Type_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 型号名
    Type_name = Column(Text, nullable=False)
    # 型号描述
    Type_descript = Column(Text, nullable=True)
    # 创建者ID，来源于用户表
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    Type_ID = synonym("Type_id")
    Typename = synonym("Type_name")
    Typedescripte = synonym("Type_descript")
    creater_id = synonym("Creator_id")
    Createtime = synonym("Create_time")
    del_flag = synonym("Del_flag")


class Module(Base):
    __tablename__ = "Module"

    # 数据库中的模块记录编号，由数据库自动生成
    Module_row_id = Column(Integer, primary_key=True, autoincrement=True, nullable=False)
    # 模块ID号，延续Can_id中的seg
    Module_id = Column(Integer, index=True, nullable=False, unique=True)
    # 型号ID号，来源于自适应工装型号表
    Type_id = Column(Integer, ForeignKey("Type.Type_id"), nullable=False)
    # 模块描述
    Module_descript = Column(Text, nullable=True)
    # 模块地址高4位表示x,低4位表示y
    Module_address = Column(Text, nullable=False)
    # 创建者ID，来源于用户表
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    Module_ID = synonym("Module_id")
    Type_ID = synonym("Type_id")
    Moduledescript = synonym("Module_descript")
    ModuleAddress = synonym("Module_address")
    creater_id = synonym("Creator_id")
    Createtime = synonym("Create_time")
    del_flag = synonym("Del_flag")


class Unit(Base):
    __tablename__ = "Unit"

    # 机械臂记录数据库主键，内部唯一
    Unit_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 机械臂硬件/协议编号，更改为一号机械臂到五号机械臂为21-25
    Arm_id = Column(Integer, nullable=False)
    # 机械臂单元描述
    Unit_descript = Column(Text, nullable=True)
    # 模块 CAN SEG 编号，外键引用 Module.Module_id
    Module_id = Column(Integer, ForeignKey("Module.Module_id"), nullable=False)
    # 创建者ID，来源于用户表
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("Module_id", "Arm_id", name="uq_unit_module_arm"),
    )

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    id = synonym("Unit_id")
    Unit_ID = synonym("Arm_id")
    UnitDescript = synonym("Unit_descript")
    Module_ID = synonym("Module_id")
    creater_id = synonym("Creator_id")
    Createtime = synonym("Create_time")
    del_flag = synonym("Del_flag")


class Sensor(Base):
    __tablename__ = "Sensors"

    # 传感器记录数据库主键，内部唯一
    Sensor_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 传感器/电机硬件协议编号；值域 0=系统级 / 1~15 轴 (电机/编码器)/ 21~25 机械臂 / 31~35 压力 / 36~40 陀螺（ 0 用于报文和事件日志，`Sensors` 不登记该编号）
    Device_id = Column(Integer, nullable=False)
    # 传感器描述
    Sensor_descript = Column(Text, nullable=True)
    # 读写方式：1上行，2下行，3上行和下行（传感器可能读写的方式）（上行：硬件 → 上位机；下行:上位机 → 硬件）
    Is_read = Column(Integer, nullable=False)
    # 模块ID，与 Arm_id共同外键：Unit(Module_id, Arm_id)
    Module_id = Column(Integer, nullable=False)
    # 机械臂单元ID，与 Module_id 共同外键：Unit(Module_id, Arm_id)
    Arm_id = Column(Integer, nullable=False)
    # 单元中定义的地址
    Unit_address = Column(Integer, nullable=False)
    # 创建者ID，外键：Users.User_id
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["Module_id", "Arm_id"],
            ["Unit.Module_id", "Unit.Arm_id"],
            name="fk_sensor_unit",
        ),
        UniqueConstraint("Module_id", "Device_id", name="uq_sensor_module_device"),
    )

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    id = synonym("Sensor_id")
    sensor_ID = synonym("Device_id")
    sensordescript = synonym("Sensor_descript")
    IsRead = synonym("Is_read")
    Module_ID = synonym("Module_id")
    Unit_ID = synonym("Arm_id")
    creater_id = synonym("Creator_id")
    Createtime = synonym("Create_time")
    del_flag = synonym("Del_flag")


class SensorLog(Base):
    __tablename__ = "Sensor_logs"

    # Create_time和Sensor_id建普通联合索引
    Sensor_log_id = Column(Integer, primary_key=True, autoincrement=True, nullable=False)
    # 创建时间；
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 创建者ID，来源于用户表
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 工作ID，来源于工作表
    Work_id = Column(Integer, ForeignKey("Works.Work_id"), nullable=False)
    # 传感器数据库主键，引用 Sensors.Sensor_id；与 Create_time 建普通联合索引。
    Sensor_id = Column(Integer, ForeignKey("Sensors.Sensor_id"), nullable=False)
    # 读写方式：1上行，2下行（这里是实际读写的方式）
    Is_read = Column(Integer, nullable=False)
    # 数据，以Json格式存储
    Data = Column(Text, nullable=False)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息，长度应很长
    Notes = Column(Text, nullable=True)

    __table_args__ = (
        Index("ix_sensor_logs_sensor_time", "Sensor_id", "Create_time"),
    )

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    Createtime = synonym("Create_time")
    creater_id = synonym("Creator_id")
    Work_ID = synonym("Work_id")
    sensor_id = synonym("Sensor_id")
    isread = synonym("Is_read")
    data = synonym("Data")
    del_flag = synonym("Del_flag")


class Calculation(Base):
    __tablename__ = "Calculation"

    # 计算记录 ID
    Calculation_id = Column(Integer, primary_key=True, autoincrement=True, nullable=False)
    # 计算记录创建时间，允许重复
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 创建者ID，来源于用户表
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 工作ID，来源于工作表
    Work_id = Column(Integer, ForeignKey("Works.Work_id"), nullable=False)
    # 模块id，引用 Module.Module_id（CAN SEG）
    Module_id = Column(Integer, ForeignKey("Module.Module_id"), nullable=True)
    # 机械臂单元ID号，引用 Unit.Unit_id（机械臂表自增主键）
    Unit_id = Column(Integer, ForeignKey("Unit.Unit_id"), nullable=True)
    # 模块内电机轴号。记录单轴结果时填写，与 Module_id 一起定位电机；记录整模块或整臂结果时留空。
    Device_id = Column(Integer, nullable=True)
    # 读写方式：1上行，2下行（这里是实际读写的方式）
    Is_read = Column(Integer, nullable=False)
    # 解析得到的坐标数据，以Json格式存储
    Coordinates = Column(Text, nullable=True)
    # 以 JSON 保存各轴本次计算出的调整量。旋转、摆动用度，伸缩用毫米。
    Axis_result = Column(Text, nullable=True)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息
    Notes = Column(Text, nullable=True)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    Createtime = synonym("Create_time")
    creater_id = synonym("Creator_id")
    Work_ID = synonym("Work_id")
    Module_ID = synonym("Module_id")
    Unit_ID = synonym("Unit_id")
    device_ID = synonym("Device_id")
    isread = synonym("Is_read")
    coord = synonym("Coordinates")
    position = synonym("Axis_result")
    del_flag = synonym("Del_flag")


class PointData(Base):
    __tablename__ = "Point_data"

    # 点云解析记录 ID
    Point_data_id = Column(Integer, primary_key=True, autoincrement=True, nullable=False)
    # 点云记录创建时间，允许重复
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 创建者ID，来源于用户表
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 模块id，来源于模块表,引用 Module.Module_id（CAN SEG）
    Module_id = Column(Integer, ForeignKey("Module.Module_id"), nullable=True)
    # 当前模块范围内所有点云坐标，JSON数据
    Point = Column(Text, nullable=False)
    # 本次参与点云解析的机械臂底座坐标，以 JSON 保存。每组坐标用 Arm_id 标识所属机械臂。
    Arms_address = Column(Text, nullable=False)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 备注信息
    Notes = Column(Text, nullable=True)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    Createtime = synonym("Create_time")
    creater_id = synonym("Creator_id")
    Module_ID = synonym("Module_id")
    point = synonym("Point")
    arms_address = synonym("Arms_address")
    del_flag = synonym("Del_flag")


class FineTuning(Base):
    __tablename__ = "Fine_tuning"

    # 微调记录ID
    Fine_tuning_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 模块ID，与 Arm_id 共同外键：Unit(Module_id, Arm_id)
    Module_id = Column(Integer, nullable=False)
    # 机械臂单元ID，与 Module_id 共同外键：Unit(Module_id, Arm_id)
    Arm_id = Column(Integer, nullable=False)
    # 模块描述冗余字段，便于记录当时调整对象
    Module_descript = Column(Text, nullable=True)
    # 参数名称，例如rotation、swing、telescopic
    Parameter_name = Column(String(100), nullable=False)
    # 本次微调下发前的位置。
    Old_value = Column(REAL, nullable=True)
    # 到位实测绝对位置，来自到位事件 angle/100；未收到到位反馈时为空
    Observed_position = Column(REAL, nullable=True)
    # 创建者ID，外键：Users.User_id
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 备注信息
    Notes = Column(Text, nullable=True)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())
    # 模块通信地址冗余字段，便于历史追溯当时调整对象
    Module_address = Column(Text, nullable=True)
    # 本次微调下发增量（页面输入值），与批次 Progress_json 的 position 同义
    Requested_delta = Column(REAL, nullable=True)
    # 应到值 = Old_value + Requested_delta；缺少初始值时必须为空
    Expected_value = Column(REAL, nullable=True)
    # 到位实测增量：相对 Old_value 的实际位移
    Observed_delta = Column(REAL, nullable=True)
    # 偏差 = Observed_delta - Requested_delta
    Deviation = Column(REAL, nullable=True)
    # 固件自报误差：到位事件 pos_error/100，仅作参考不参与 MES 判定
    Position_error = Column(REAL, nullable=True)
    # 运动结论：moved 已动 / no_motion 人工标记未动 / unknown 无法判定
    Outcome = Column(String(20), nullable=True)
    # 人工判定操作人，外键：Users.User_id
    Outcome_by = Column(Integer, ForeignKey("Users.User_id"), nullable=True)
    # 人工判定时间（UTC）
    Outcome_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["Module_id", "Arm_id"],
            ["Unit.Module_id", "Unit.Arm_id"],
            name="fk_fine_tuning_unit",
        ),
    )

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    id = synonym("Fine_tuning_id")
    module_id = synonym("Module_id")
    unit_id = synonym("Arm_id")
    module_address = synonym("Module_address")
    module_descript = synonym("Module_descript")
    parameter_name = synonym("Parameter_name")
    old_value = synonym("Old_value")
    new_value = synonym("Expected_value")
    requested_delta = synonym("Requested_delta")
    observed_position = synonym("Observed_position")
    observed_delta = synonym("Observed_delta")
    deviation = synonym("Deviation")
    position_error = synonym("Position_error")
    outcome = synonym("Outcome")
    outcome_by = synonym("Outcome_by")
    outcome_at = synonym("Outcome_at")
    creater_id = synonym("Creator_id")
    create_time = synonym("Create_time")
    notes = synonym("Notes")
    del_flag = synonym("Del_flag")


class FineTuningConfig(Base):
    __tablename__ = "Fine_tuning_config"
    __table_args__ = {"sqlite_autoincrement": True}

    # 配置ID
    Fine_tuning_config_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 模块ID，所属模块的 CAN SEG，引用 Module.Module_id
    Module_id = Column(Integer, ForeignKey("Module.Module_id"), index=True, nullable=False)
    # 机械臂单元ID，机械臂的数据库主键，引用 Unit.Unit_id
    Unit_id = Column(Integer, ForeignKey("Unit.Unit_id"), index=True, nullable=False)
    # 压力传感器的数据库主键，引用 Sensors.Sensor_id；未接入或模拟时允许无登记
    Sensor_id = Column(Integer, ForeignKey("Sensors.Sensor_id"), index=True, nullable=True)
    # 配置JSON，保存微调页面参数
    Config_json = Column(Text, nullable=False)
    # 创建者ID，外键：Users.User_id
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # 备注信息
    Notes = Column(Text, nullable=True)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    id = synonym("Fine_tuning_config_id")
    module_id = synonym("Module_id")
    unit_id = synonym("Unit_id")
    sensor_id = synonym("Sensor_id")
    config_json = synonym("Config_json")
    creater_id = synonym("Creator_id")
    create_time = synonym("Create_time")
    notes = synonym("Notes")
    del_flag = synonym("Del_flag")


class CanEventLog(Base):
    __tablename__ = "Can_event_log"

    # 事件发生时间（hardware_node 收到帧时刻），格式`YYYY-MM-DD HH:MM:SS.fff` ，与 sensor_log 一致
    Create_time = Column(DateTime(timezone=True), primary_key=True, nullable=False, server_default=func.now())
    # 寻址单元 AXIS：0 系统级/1~15 轴 / 21~25 臂级
    Device_id = Column(Integer, primary_key=True, nullable=False)
    # 延续Can_id的说法，节点号。0=本模块广播　1=主控节点　2..21=电机驱动节点
    Node = Column(Integer, primary_key=True, nullable=False)
    # 事件类型编码：1=到位，2=停止，3=轴故障，4=回零状态，5=限位，6=命令应答，7=吸盘失压，8=看门狗告警，9=节点故障，10=启动握手
    Event_type = Column(Integer, primary_key=True, nullable=False)
    # 模块编号，取 CAN 帧 SEG 位域（帧自带，不做静态配置）
    Module_id = Column(Integer, primary_key=True, nullable=False)
    # 写入节点标识，hardware_node 固定为 1
    Creator_id = Column(Integer, nullable=False, default=1, server_default=text("1"))
    # 工单号，默认 1
    Work_id = Column(Integer, nullable=False, default=1, server_default=text("1"))
    # 数据方向：1=上行（硬件→ROS）；预留 2=下行（如急停/单轴停止记录）
    Is_read = Column(Integer, nullable=False, default=1, server_default=text("1"))
    # 事件详情 JSON（字段随 event_type 不同，见下表）
    Data = Column(Text, nullable=False)
    # 事件中文描述（如"轴故障""限位触发"），便于直接读表
    Notes = Column(Text, nullable=True)
    # 删除标志
    Del_flag = Column(Boolean, nullable=True, default=False, server_default=false())


class FineTuningBatch(Base):
    __tablename__ = "Fine_tuning_batches"

    # 批次 ID（UUID）
    Batch_id = Column(String(36), primary_key=True, nullable=False)
    # 前端请求 ID，全局唯一，用于幂等防重发
    Request_id = Column(String(80), nullable=False, unique=True)
    # 未完成/待核实批次目标锁；终结后置空（SQLite 允许多个 NULL）
    Target_key = Column(String(80), nullable=True, unique=True)
    # 模块 CAN SEG 编号（引用 Module.Module_id）
    Module_id = Column(Integer, nullable=False)
    # 机械臂协议编号（21~25）
    Arm_id = Column(Integer, nullable=False)
    # 创建者 ID，来源于 Users.User_id
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False)
    # 批次请求 JSON：本次三轴微调量与执行上下文（真机/模拟）
    Request_json = Column(Text, nullable=False)
    # 批次进度 JSON：含 steps[] 逐轴结果、自适应看门狗实时阶段 phase / started_at / last_position 与 outcome 镜像
    Progress_json = Column(Text, nullable=False)
    # 批次状态：queued / checking / executing / completed / uncertain / blocked / closed
    Status = Column(String(30), nullable=False)
    # 批次执行与拒绝原因中文说明（含超位方向）
    Message = Column(Text, nullable=False)
    # 是否已请求提前中止等待（转人工核实）
    Cancel_requested = Column(Boolean, nullable=False, default=False, server_default=false())
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=True, server_default=func.now())
    # 更新时间
    Update_time = Column(DateTime(timezone=True), nullable=True, server_default=func.now(), onupdate=func.now())

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    id = synonym("Batch_id")
    request_id = synonym("Request_id")
    target_key = synonym("Target_key")
    module_id = synonym("Module_id")
    unit_id = synonym("Arm_id")
    creator_id = synonym("Creator_id")
    request_json = synonym("Request_json")
    progress_json = synonym("Progress_json")
    status = synonym("Status")
    message = synonym("Message")
    cancel_requested = synonym("Cancel_requested")
    created_at = synonym("Create_time")
    updated_at = synonym("Update_time")


class ControlSession(Base):
    __tablename__ = "Control_sessions"

    # 会话 ID（UUID）
    Session_id = Column(String(36), primary_key=True, nullable=False)
    # 最近一次绑定的模块 CAN SEG 编号
    Module_id = Column(Integer, index=True, nullable=False)
    # 最近一次绑定的模块数据库主键（Module.Module_row_id）
    Module_row_id = Column(Integer, nullable=True)
    # 模块地址高 4 位
    X = Column(Integer, nullable=True)
    # 模块地址低 4 位
    Y = Column(Integer, nullable=True)
    # 最近绑定模块的机械臂 Arm_id 列表 JSON
    Arm_ids_json = Column(Text, nullable=False)
    # 跨模块已绑机械臂清单 JSON（每项含 module_id/module_row_id/x/y/arm_ids），支持逐台累加绑定与作业级图纸统一下发
    Bindings_json = Column(Text, nullable=True)
    # 建立会话时的后端连接版本号；版本变化则旧会话不可续接
    Connection_revision = Column(Integer, nullable=True)
    # 操作人 ID，来源于 Users.User_id
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False, default=1, server_default=text("1"))
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=True, server_default=func.now())
    # 最后活跃时间
    Last_active_time = Column(DateTime(timezone=True), nullable=True, server_default=func.now())
    # 失效时间
    Invalidated_time = Column(DateTime(timezone=True), nullable=True)
    # 失效原因：closed / superseded / connection_changed / expired / missing / corrupted_bindings
    Invalid_reason = Column(String(60), nullable=True)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    id = synonym("Session_id")
    module_id = synonym("Module_id")
    device_id = synonym("Module_row_id")
    x = synonym("X")
    y = synonym("Y")
    unit_ids_json = synonym("Arm_ids_json")
    connection_revision = synonym("Connection_revision")
    creator_id = synonym("Creator_id")
    created_at = synonym("Create_time")
    last_active_at = synonym("Last_active_time")
    invalidated_at = synonym("Invalidated_time")
    invalid_reason = synonym("Invalid_reason")


class ControlStopHold(Base):
    __tablename__ = "Control_stop_holds"

    # 记录 ID
    Hold_id = Column(Integer, primary_key=True, autoincrement=True, index=True, nullable=False)
    # 执行模式：real 真机 / mock 模拟
    Mode = Column(String(10), nullable=False, default='real', server_default='real')
    # 停止范围：module 整模块 / arm 单臂 / axis 单轴
    Scope = Column(String(10), nullable=False)
    # 目标模块 CAN SEG 编号
    Module_id = Column(Integer, index=True, nullable=False)
    # 目标设备号：scope=axis 为轴号 1~15；scope=arm 为臂号 1~5；scope=module 为空
    Device_id = Column(Integer, nullable=True)
    # 状态：requested 已登记 / sent 已下发 / unknown 发送异常；是否已解除看 Cleared_time
    State = Column(String(30), nullable=False, default='requested', server_default='requested')
    # 说明
    Message = Column(Text, nullable=True)
    # 操作人 ID，来源于 Users.User_id
    Creator_id = Column(Integer, ForeignKey("Users.User_id"), nullable=False, default=1, server_default=text("1"))
    # 创建时间
    Create_time = Column(DateTime(timezone=True), nullable=True, server_default=func.now())
    # 解除时间
    Cleared_time = Column(DateTime(timezone=True), nullable=True)
    # 解除原因
    Cleared_reason = Column(String(40), nullable=True)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    id = synonym("Hold_id")
    mode = synonym("Mode")
    scope = synonym("Scope")
    module_id = synonym("Module_id")
    device_id = synonym("Device_id")
    state = synonym("State")
    message = synonym("Message")
    creator_id = synonym("Creator_id")
    created_at = synonym("Create_time")
    cleared_at = synonym("Cleared_time")
    cleared_reason = synonym("Cleared_reason")


class ControlSafety(Base):
    __tablename__ = "Control_safety"

    # 固定两行：1=真实模式（real），2=模拟模式（mock），两种环境急停状态互不干扰
    Safety_id = Column(Integer, primary_key=True, nullable=False)
    # 全局急停状态：clear 正常 / stop_requested 急停请求中 / stop_sent 急停已发送 / stop_unknown 发送失败状态未知 / release_sent 解除已发送待确认（凡 stop_ 开头均拦截所有运动与图纸下发）
    State = Column(String(30), nullable=False, default='clear', server_default='clear')
    # 状态代次，每次变化递增，用于前端判断状态新鲜度
    Generation = Column(Integer, nullable=False, default=0, server_default=text("0"))

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    id = synonym("Safety_id")
    state = synonym("State")
    generation = synonym("Generation")


class RosDebugSettings(Base):
    __tablename__ = "Ros_debug_settings"

    # 固定单行，Setting_id=1
    Setting_id = Column(Integer, primary_key=True, nullable=False)
    # 配置版本，每次保存递增，用于通知前端刷新并作废旧会话
    Revision = Column(Integer, nullable=False, default=0, server_default=text("0"))
    # 调试设置 JSON：rosbridge 地址、运动/图纸/急停模式、压力反馈（pressure_mode）、微调下发前检查（finetuning_preflight_enabled）等
    Config_json = Column(Text, nullable=False)

    # 兼容现有 Python 调用方的属性名，数据库仅保留上面的 V2 列。
    id = synonym("Setting_id")
    revision = synonym("Revision")
    config_json = synonym("Config_json")
