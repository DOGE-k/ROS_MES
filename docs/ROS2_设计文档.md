# ROS2 机械臂控制系统设计文档

> ROS2 是 ROS1 的逻辑重构版本，核心架构、数据流、业务逻辑与 ROS1 完全一致
> 差异仅在 msg 统一、数据库 ID 统一、ROS API 适配三个层面
> 基于 `ros2_robot_control_backend/scripts/` 主栈代码梳理
> 生成日期：2026-12-05

---

## 1. 系统定位

| 项目 | 说明 |
|------|------|
| 系统名称 | ROS MES 机械臂控制系统 |
| 包名 | `robot_control_backend`（ROS1/ROS2 同名） |
| ROS1 版本 | ROS1 Noetic（现网运行） |
| ROS2 版本 | ROS2 Jazzy（重构目标） |
| 硬件平台 | 5 臂 × 3 轴（J1 旋转 / J2 摆动 / J3 伸缩），共 15 轴 |
| 总线协议 | CAN 2.0B，29 位扩展帧，500 kbps |
| 数据库 | SQLite（ROS1: `ros_database.db` / ROS2: `ros_database_v2.db`） |
| Web 桥接 | rosbridge_websocket 端口 9010（两线共用，不可同启） |

**核心结论：ROS2 重构不改变业务逻辑，只解决三件事：**
1. **msg 统一**：ROS1 各轴消息字段不一致（有/无 request_id、压力 device_id 范围不同），ROS2 统一为标准格式
2. **数据库 ID 统一**：ROS1 数据库表名 snake_case（`sensor_log`），ROS2 改为 CamelCase（`Sensor_logs`）；V2 归档表 `Sensor_logs`/`Calculation`/`Point_data` 用自增 `*_id` 主键，`Can_event_log` 仍为五列联合主键，`Fine_tuning_batches`/`Control_sessions` 用 UUID 主键；`Sensor_logs`/`Can_event_log`/轴节点归档为微秒级时间，`Calculation`/`Point_data` 仍写秒级时间
3. **ROS API 适配**：rospy → rclpy，rospy.Publisher → create_publisher，rospy.Subscriber → create_subscription 等机械替换

---

## 2. 系统架构（ROS1/ROS2 完全一致）

```
┌─────────────┐     ┌──────────────┐     ┌──────────────┐
│  前端 Vue   │────▶│  后端 FastAPI │────▶│ rosbridge_gw │
└─────────────┘     └──────────────┘     └──────┬───────┘
                                                │ ws://localhost:9010
                    ┌───────────────────────────┘
                    │
     ┌──────────────┼──────────────────────────────────────────┐
     │              │              │              │              │
┌────▼────┐  ┌─────▼─────┐  ┌────▼─────┐  ┌─────▼─────┐  ┌────▼─────┐
│data_    │  │calculation│  │kinematics│  │ control   │  │ 轴节点×3  │
│process  │─▶│  _node    │─▶│  _node   │─▶│  _node   │─▶│rotation/  │
│(点云)    │  │(αβ选点)   │  │(逆解下发) │  │(时序转发) │  │swing/tel  │
└─────────┘  └───────────┘  └──────────┘  └─────┬─────┘  └─────┬─────┘
                                                  │              │
                    ┌─────────────────────────────┘              │
                    │                                            │
┌───────────────┐  ┌────▼────────┐                        ┌───▼────────┐
│module_        │  │   feedback  │◀──── /arm/cmd_vel ─────│ hardware   │
│confirme_node  │  │    _node    │                        │   _node    │──▶ CAN
│(会话领号)      │  │(反馈换算转发)│                        │ (CAN桥接)  │◀── CAN
└───────────────┘  └─────────────┘                        └────────────┘
```

**与 ROS1 launch 的对应关系：**

ROS1 `ros_robot.launch` 共 15 个业务节点（另含 `rosbridge_websocket`、`rosapi`，合计 17 个 `<node>`）；ROS2 `ros_robot.launch.py` 已拉起同样的 15 个业务节点（含 control/三轴/传感器/模块确认/急停），`rosbridge` 需另行启动。节点数量和职责一一对应：

| # | ROS1 launch 节点 | ROS2 对应节点 | 备注 |
|---|-----------------|--------------|------|
| 1 | `module_confirme_node` | `module_confirme_node.py` | 模块确认 |
| 2 | `feedback_node` | `feedback_node.py` | 反馈换算 |
| 2.1 | `axis_status_aggregator` | `axis_status_aggregator.py` | 轴状态聚合，已迁移并纳入 launch（旧描述过时） |
| 3 | `stm32_bridge` | `hardware_node.py` | CAN 桥接 |
| 5 | `pointcloud_processor_node` | `data_process_node.py` | 点云处理 |
| 6 | `arm_point_selector` | `calculation_node.py` | αβ 选点 |
| 7 | `arm_kinematics` | `kinematics_node.py` | 逆解 |
| 8 | `arm_sequence_controller` | `control_node.py` | 已迁移并纳入 launch（旧描述过时） |
| 9 | `rotation_simple_node` | `rotation_node.py` | 旋转轴 |
| 9 | `swing_simple_node` | `swing_node.py` | 摆动轴 |
| 9 | `telescope_simple_node` | `telescopic_node.py` | 伸缩轴 |
| 9 | `pressure_sensor_control_node` | `sensor_control_node.py` | 已迁移并纳入 launch（旧描述过时）；其命令 `device_id` 用 21~25，与 `hardware_node` 期望的 31~40 不一致，待修 |
| 10 | `softstop_node` | `softstop_node.py` | 急停 |
| 11 | `imu_angle_publisher` | `tuo_luo_yi.py` | 已迁移并纳入 launch（旧描述过时） |
| 12 | `pressure_average_calculator_node` | `sensor_average_calculator_node.py` | 已迁移并纳入 launch（旧描述过时） |
| 12 | `rosbridge_websocket` | `rosbridge_gateway.py`（非节点，后端侧） | 后端网关 |

---

## 3. 节点职责（与 ROS1 完全一致）

### 3.1 数据处理层（3 节点，ROS2 已迁移）

| 节点 | 职责 | ROS1 同名？ |
|------|------|------------|
| `data_process_node` | 接收前端点云/图纸 → 统计滤波去噪 → PCA 摆正 → 移动到工作原点 → 按模块切分 → 发布 `module_arm_task`；含 Flask 5000 三视图服务 | ✅ 同名同逻辑 |
| `calculation_node` | 策略链选点：垂直区域 → 水平平面 → 曲面自适应；计算每臂最优托举点 α/β 法向量；发布 `arm_alpha_beta` | ✅ 同名同逻辑 |
| `kinematics_node` | 3 自由度逆运动学解算；接收 αβ → 求解 J1/J2/J3 → 按增量限幅 → 发布三轴指令 | ✅ 同名同逻辑 |

### 3.2 运动控制层（5 节点，均已迁移；control_node 的运行缺口见 10.3 节）

| 节点 | 职责 | ROS1 同名？ |
|------|------|------------|
| `control_node` | **时序转发**：逆解指令按模块缓冲集齐 → 等待到位事件 → 逐阶段下发；前端微调转发；压力传感器触发管理 | ✅ 同名，已迁移并纳入 launch（`control_node.py`） |
| `rotation_node` | 旋转轴增量校验：累加位置变量 → 编码器限位检查 → 度换算为 0.01° 计数 → 转发到 `/hardware/rotation_output` | ✅ 同名同逻辑 |
| `swing_node` | 摆动轴增量校验：累加位置变量 → 角度限位 → 度换算为 0.01° → 转发到 `/hardware/swing_output` | ✅ 同名同逻辑 |
| `telescopic_node` | 伸缩轴增量校验：累加长度变量 → 行程限位 → mm 换算为 0.01° 计数 → 转发到 `/hardware/telescope_output` | ✅ 同名同逻辑 |
| `softstop_node` | 系统级急停：订阅 `/control/softstop` → 发布 `device_id=0, position=[0x01]` 到 `/arm/cmd_vel` | ✅ 同名同逻辑 |

### 3.3 硬件桥接层（2 节点，ROS2 已迁移）

| 节点 | 职责 | ROS1 同名？ |
|------|------|------------|
| `hardware_node` | **唯一 CAN 出入口**：ROS 话题 ↔ CAN 帧双向桥接；29 位扩展帧构造与解析；相对增量分帧下发（50ms FIFO 节拍）；CAN 断线自动重连；数据库归档 | ✅ 同名（type 均为 `hardware_node.py`），**ROS1 launch 节点名 `stm32_bridge`，ROS2 节点名 `hardware_node`** |
| `feedback_node` | 反馈分发：订阅 `/hardware/all_feedback` → 按 device_id 分发到旋转/摆动/伸缩/压力反馈话题；将各轴 `/hardware/*_output` 汇聚转发到 `/arm/cmd_vel`；单位换算已由 `hardware_node` 完成 | ✅ 同名同逻辑 |

### 3.4 模块确认层（1 节点，ROS2 已迁移）

| 节点 | 职责 | ROS1 同名？ |
|------|------|------------|
| `module_confirme_node` | 当前为简化两阶段旧实现（只读 `position[0]==100` 触发，发 `/hardware/module_cmd`，等 `/hardware/module_feedback`）；**尚未对接 V2.2 领号/SEG/ARM 会话握手，与 ROS1 V2.2 协议不一致** | ⚠ 同名，协议待对齐 |

---

## 4. 话题接口（ROS1/ROS2 话题名完全一致）

> 话题命名规则来自 `rob_arm.env`，ROS1 和 ROS2 共用同一套话题名，前后端无感知差异。现行完整话题以 `ros2_robot_control_backend/rob_arm.env`（ROS 侧）与 `mes_web_ros2/ros_mes_hou/app/ros/profile.py`（后端侧）为准；V2 新增话题包括 `imu_angles`、`pressure_avg`、`vacuum_loss`、`axis_fault`、`limit_event`、`can_fault`、`home_status`、`position_packed`、`module_status`、`seg_confirm` 等（见 `rob_arm.env` 第 167~179、293~295 行）。

### 4.1 下行指令链

```
kinematics_node
  → /control/kinematics_rotation_cmd     (RotationCmd, 度)
  → /control/kinematics_swing_cmd       (SwingCmd, 度)
  → /control/kinematics_telescopic_cmd (TelescopicCmd, mm)

control_node（时序转发）
  → /control/kinematics_rotation_cmd_sequenced     (RotationCmd, 度)
  → /control/kinematics_swing_cmd_sequenced       (SwingCmd, 度)
  → /control/kinematics_telescopic_cmd_sequenced  (TelescopicCmd, mm)

轴节点（rotation/swing/telescopic_node）
  → /hardware/rotation_output    (IntCmd, 0.01° 计数)
  → /hardware/swing_output        (IntCmd, 0.01° 计数)
  → /hardware/telescope_output    (IntCmd, 0.01° 计数)

feedback_node（汇聚）
  → /arm/cmd_vel                 (IntCmd, hardware_node 最终入口)

softstop_node（急停）
  → /control/softstop            (IntCmd) → /arm/cmd_vel (device_id=0)
```

### 4.2 上行反馈链

```
CAN 帧 → hardware_node
  → /hardware/all_feedback       (Feedback, 0.01° 原始计数)
  → /hardware/sensor_raw         (SensorCmd, 原始压力值)
  → /hardware/gyroscope_feedback (GyroFeedback, IMU 六轴)
  → /hardware/cmd_ack            (CmdAck)
  → /hardware/arrive_notification (ArriveNotification)
  → /hardware/stop_notification   (StopNotification)
  → /hardware/axis_status        (AxisStatus)
  → /hardware/heartbeat          (Heartbeat)

feedback_node（分发；换算已由 hardware_node 完成）
  → /hardware/rotation_feedback   (RotationCmd, 度)
  → /hardware/swing_feedback       (SwingCmd, 度)
  → /hardware/telescope_feedback   (TelescopicCmd, mm)
  → /hardware/sensor_feedback      (SensorCmd, N，源自 /hardware/sensor_raw 的 31~35 N 值)
```

### 4.3 业务流水线

```
前端 → `/frontend_pointcloud_topic`（`std_msgs/String`，内容为 JSON 文本 `{"file_path": "<路径>"}`）
  → data_process_node → /module_arm_task (String, 模块切分)
  → calculation_node → /arm_alpha_beta (String, αβ 选点结果)
  → kinematics_node → 三轴指令（进入下行链）
```

---

## 5. ROS1 vs ROS2 差异对照（核心）

### 5.1 差异一：msg 消息定义统一

| 消息 | ROS1 状态 | ROS2 状态 | 差异说明 |
|------|----------|----------|---------|
| `RotationCmd` | 有 `request_id` 字段 | 保留 `request_id` | 统一：ROS1 部分旧版本无此字段，ROS2 全部统一加上 |
| `SwingCmd` | 同上 | 同上 | 同上 |
| `TelescopicCmd` | 同上 | 同上 | 同上 |
| `SensorCmd` | `device_id` 为 31~35（压力） | 保留 31~35 | 统一：ROS1 部分版本用 21~25，ROS2 固定 31~35 |
| `GyroFeedback` | `device_id` 为 36~40 | 保留 36~40 | 统一：ROS1 部分版本用 21~25 混合，ROS2 拆分压力/IMU |
| `IntCmd` | `position` 为 `int32[]` | 保留 `int32[]` | 无变化 |
| `AdjustAck` | 存在 | 保留 | 微调回执，前后端契约 |

> **本质**：ROS1 不同时期版本 msg 字段不统一（有的加了 request_id 有的没加，压力 device_id 有的用 21~25 有的用 31~35），ROS2 一次性拉齐为统一标准。

### 5.2 差异二：数据库 ID 统一

| 项目 | ROS1 | ROS2 | 差异说明 |
|------|------|------|---------|
| 数据库文件 | `ros_database.db` | `ros_database_v2.db` | 两线独立，不共用 |
| 表名命名 | snake_case（`sensor_log`, `can_event_log`） | CamelCase（`Sensor_logs`, `Can_event_log`） | 跨线抄 SQL 需注意表名 |
| 主键 | 部分表联合主键 | V2 归档表 `Sensor_logs`/`Calculation`/`Point_data` 用自增 `*_id` 主键；`Can_event_log` 仍为五列联合主键，`Fine_tuning_batches`/`Control_sessions` 用 UUID 主键 | 见《ROS_MES_数据库表结构》 |
| 时间精度 | 秒级 `YYYY-MM-DD HH:MM:SS` | `Sensor_logs`/`Can_event_log`/轴节点归档为微秒级 `YYYY-MM-DD HH:MM:SS.ffffff`；`Calculation`/`Point_data` 仍写秒级 | 避免同秒同 sensor_ID 主键冲突 |
| `isread` 含义 | 1=上行, 2=下行 | 1=上行, 2=下行 | 无变化 |
| DB_PATH 读取 | 硬编码或环境变量 | 统一从 `DB_PATH` 环境变量读取 | 换电脑不用改代码 |
| WAL 模式 | 需手动配置 | 节点启动自动配置 + busy_timeout | 避免锁等待 |

### 5.3 差异三：ROS API 机械替换

| ROS1 (rospy) | ROS2 (rclpy) | 说明 |
|--------------|--------------|------|
| `rospy.init_node("name")` | `rclpy.init(args=args)` + `Node("name")` | 初始化分离 |
| `rospy.Publisher(topic, Msg, queue_size=10)` | `node.create_publisher(Msg, topic, 10)` | 发布者 |
| `rospy.Subscriber(topic, Msg, callback)` | `node.create_subscription(Msg, topic, callback, 10)` | 订阅者 |
| `rospy.loginfo("...")` | `node.get_logger().info("...")` | 日志 |
| `rospy.spin()` | `rclpy.spin(node)` | 自旋 |
| `rospy.Rate(10)` | `node.create_timer(0.1, callback)` | 定时器 |
| `std_msgs.msg.Header()` | `std_msgs.msg.Header()` | 无变化 |
| `Time.now().to_sec()` | `node.get_clock().now().nanoseconds / 1e9` | 时间获取 |
| 回调组 | 无概念 | `ReentrantCallbackGroup` + `MultiThreadedExecutor` | 并发模型 |
| launch 文件 | XML (`.launch`) | Python (`.launch.py`) | 启动脚本格式 |

### 5.4 差异四：并发模型（ROS2 新增）

ROS1 是单线程回调，ROS2 重构时引入了显式并发模型：

| 节点 | ROS2 并发配置 | 目的 |
|------|-------------|------|
| `data_process_node` | `MultiThreadedExecutor(2)` + `ReentrantCallbackGroup` + `ThreadPoolExecutor(4)` | 点云预处理不阻塞 ROS 消息 |
| `calculation_node` | 同上 | αβ 选点计算不阻塞 ROS 消息 |
| `kinematics_node` | 同上 | 逆解计算不阻塞 ROS 消息 |
| `hardware_node` | 独立读线程 + 定时器线程 | CAN 接收不阻塞 ROS 回调 |
| 其余节点 | `rclpy.spin(node)` 单线程 | 与 ROS1 行为一致 |

> **本质**：ROS1 靠 Python GIL + rospy 单线程隐式处理，ROS2 显式声明线程池，逻辑等价但实现方式不同。

---

## 6. CAN 协议（ROS1/ROS2 完全一致）

### 6.1 29 位扩展帧 ID 位域

```
Bit 28~26: PRI（优先级）     0=安全 1=运动 2=事件 3=传感器 4=配置 5=诊断
Bit 25~22: GRP（功能组）     0=系统 1=运动命令 2=运动反馈 3=事件 4=传感器 5=配置 6=诊断
Bit 21~18: SEG（组号）       0~14（工位编号，模块确认后绑定）
Bit 17~13: NODE（节点号）    0=广播 1=主控 2~21=驱动
Bit 12~8:  AXIS（轴号）      0=节点级 1~15=轴 21~25=臂级传感器
Bit 7~6:   DIR（方向）      0=下行 1=周期 2=事件
Bit 5~2:   MSG（消息号）     功能子类型
```

### 6.2 关键 CAN ID

| 帧类型 | CAN ID | 说明 |
|--------|--------|------|
| 全局急停 | `0x00000000` | 广播，data=[0x01] |
| 急停解除 | `0x00000004` | 广播，data=[0x01] |
| 模块安全停 | `0x00000008 + (SEG<<18)` | 指定模块 |
| 单轴停止 | `0x0440210C + (AXIS-1)*0x100` | PRI=1/GRP=1/MSG=3 |
| 运动命令 | PRI=1/GRP=1/MSG=1 动态构造 | data=`struct.pack('>hH', delta, speed)` |
| 领号段宣告 | `0x15BC0080 ~ 0x15BC00BC` | 模块确认上行 |
| 领号段绑定 | `0x15BC0020` | 模块确认下行 |

### 6.3 数据编码

| 方向 | 单位 | 编码 |
|------|------|------|
| 下行运动 | 0.01° / 0.01mm | `struct.pack('>hH', int16_delta, uint16_speed)`，大端 |
| 上行位置 | 0.01° / 0.01mm | int16 原始值，feedback_node 换算后发布 |
| IMU 原始 | int16 | hardware_node 按标定系数换算 |

### 6.4 分帧下发机制

| 参数 | 值 | 说明 |
|------|-----|------|
| 单帧上限 | 30000（0.01°） | int16 范围内 |
| FIFO 节拍 | 50ms | 每周期从每轴队列取一帧 |
| ACK 超时 | 2.0s | 超时标记为 `uncertain` |
| 全局在途 | 仅 1 条 | 收到 ACK + 到位/停止后才发下一帧 |

---

## 7. 轴号映射（ROS1/ROS2 完全一致）

| 臂号 | 旋转轴 J1 | 摆动轴 J2 | 伸缩轴 J3 | CAN AXIS |
|------|-----------|-----------|-----------|----------|
| 臂 1 | 1 | 2 | 3 | 1~3 |
| 臂 2 | 4 | 5 | 6 | 4~6 |
| 臂 3 | 7 | 8 | 9 | 7~9 |
| 臂 4 | 10 | 11 | 12 | 10~12 |
| 臂 5 | 13 | 14 | 15 | 13~15 |

- CAN AXIS：0 系统 / 1~15 轴 / 21~25 臂级传感器（总线寻址）
- ROS 消息与 `Sensors.Device_id`：臂级压力 31~35（臂号 = device_id - 30）、臂级 IMU 36~40（臂号 = device_id - 35）
- 数据库 `Arm_id`：21~25（硬件臂号）
- `hardware_node` 在 31~40 与总线 21~25 之间换算
- ⚠ `sensor_control_node` 当前发送 21~25，与 `hardware_node` 的 31~40 约定不一致，待修
- 系统级：device_id=0（急停/解除/模块停）

---

## 8. 软件限位（以各线 `rob_arm.env` 为准）

| 轴类型 | 限位范围 | 配置键 |
|--------|----------|--------|
| 旋转轴 | -180° ~ +180°（两线一致） | `ROTATION_MIN_ANGLE` / `ROTATION_MAX_ANGLE` |
| 摆动轴 | ROS1 `-15° ~ +20°`；ROS2 `-20° ~ +20°`（有效工作范围 0~20°，负段供手动校零） | `SWING_MIN_ANGLE` / `MAX_SWING_ANGLE` |
| 伸缩轴 | -20mm ~ +20mm（两线一致） | `TELESCOPIC_MIN_MM` / `TELESCOPIC_MAX_MM` |

> 程序限位 ≠ 物理限位，程序限位仅为软件兜底，真限位靠人工在机械上设定。

---

## 9. 数据库表结构

### 9.1 Point_data（点云模块切分）

| 字段 | 类型 | 说明 |
|------|------|------|
| Point_data_id | INTEGER PK | 自增主键（ROS2） |
| Create_time | DATETIME | 创建时间 |
| Creator_id | INTEGER | 创建者 |
| Module_id | INTEGER | 模块编号 |
| Point | TEXT | 点云 JSON |
| Arms_address | TEXT | 机械臂基座坐标 JSON |
| Del_flag | BOOL | 删除标记 |
| Notes | TEXT | 备注 |

### 9.2 Calculation（逆解计算）

| 字段 | 类型 | 说明 |
|------|------|------|
| Calculation_id | INTEGER PK | 自增主键（ROS2） |
| Create_time | DATETIME | 创建时间 |
| Creator_id | INTEGER | 创建者 |
| Work_id | INTEGER | 工单编号 |
| Module_id | INTEGER | 模块编号 |
| Unit_id | INTEGER | `Unit` 表自增主键（V2；硬件臂号另见 `Arm_id` 21~25；`kinematics_node` 当前写入 21~25 的差异待代码侧修复） |
| Device_id | INTEGER | 设备编号 |
| Is_read | INTEGER | 读取标记 |
| Coordinates | TEXT | 坐标 JSON |
| Axis_result | TEXT | 轴增量结果 JSON |
| Del_flag | BOOL | 删除标记 |
| Notes | TEXT | 备注 |

### 9.3 Sensor_logs（传感器/运动归档）

| 项目 | ROS1 | ROS2 |
|------|------|------|
| 表名 | `sensor_log` | `Sensor_logs` |
| 主键 | (Createtime, sensor_ID) 联合主键 | 自增主键 `Sensor_log_id`，普通联合索引 `(Sensor_id, Create_time)` |
| 时间精度 | 秒级 | **微秒级**（`Create_time`） |
| WAL 模式 | 需手动配置 | 节点自动配置 |

---

## 10. 启动流程

### 10.1 ROS1（15 个业务节点 + rosbridge + rosapi）

```bash
roslaunch robot_control_backend ros_robot.launch
# 一键启动 15 个业务节点 + rosbridge_websocket + rosapi（共 17 个 <node>）
```

### 10.2 ROS2（一条 launch 拉起全部业务节点）

```bash
ros2 launch robot_control_backend ros_robot.launch.py
# → pointcloud_processor_node(data_process_node)、arm_point_selector(calculation_node)、
#   arm_kinematics(kinematics_node)、arm_sequence_controller(control_node)、
#   hardware_node、feedback_node、axis_status_aggregator、
#   pressure_sensor_control_node(sensor_control_node)、
#   pressure_average_calculator(sensor_average_calculator_node)、
#   imu_angle_publisher(tuo_luo_yi)、rotation_simple_node、swing_simple_node、
#   telescope_simple_node、module_confirme_node、softstop_node
# rosbridge 需另行启动（rosbridge_gateway.py 是后端侧网关，不是 ROS 节点）
```

### 10.3 正常工作流（ROS1/ROS2 一致）

1. **模块确认**：后端下发 `position=[100, seg, arm]` → module_confirme_node → hardware_node CAN 领号段握手 → 绑定 SEG（该流程目前仅 ROS1 V2.2 实现；ROS2 的 `module_confirme_node` 仍是简化两阶段旧实现，需先移植 ROS1 的 seg_assign/seg_bind 会话握手，见[移植清单](../mes_web_ros2/docs/ROS2_移植清单.md)）
2. **图纸下发**：后端通过 rosbridge 发布 `/frontend_pointcloud_topic` → data_process_node 切分模块
3. **αβ 选点**：calculation_node 接收模块任务 → 策略链选点
4. **逆解下发**：kinematics_node 接收 αβ → 求解 → 发布三轴增量指令
5. **轴校验**：rotation/swing/telescopic_node 校验限位 → 换算单位 → 转发
6. **CAN 桥接**：hardware_node 收到 `/arm/cmd_vel` → 分帧 → CAN 发送
7. **反馈上行**：CAN 帧 → hardware_node（换算）→ feedback_node 分发 → 各反馈话题

---

## 11. 关键配置参数（ROS2 线 `ros2_robot_control_backend/rob_arm.env`；ROS1 见 `robot_control_backend/rob_arm.env`）

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `CAN_INTERFACE` | zlg | CAN 后端（zlg / socketcan） |
| `CAN_BITRATE` | 500000 | 波特率 500kbps |
| `CAN_AXIS_COUNT` | 15 | 总轴数 |
| `CAN_MAX_DELTA_CENTIDEG` | 30000 | 单帧增量上限 |
| `CAN_CHUNK_PERIOD` | 0.05 | 分帧周期 50ms |
| `CAN_HOME_SUPPORTED` | true | 固件是否支持回零 |
| `DB_PATH` | `ros_database_v2.db` | SQLite 数据库路径（相对仓库根，由 `scripts/db_path.py` 解析；ROS1 同名文件写的是 ROS1 库路径，两文件不可混用） |
| `CYCLE_INTERVAL` | 8.0 | 逆解指令周期间隔（秒） |
| `SENSOR_DELAY` | 7.0 | 传感器延迟 |
| `MAX_WORKERS` | 4 | 计算线程池大小 |

---

## 12. 已知约束与注意事项（ROS1/ROS2 共用）

1. **ROS1 与 ROS2 不能同时启动**，rosbridge 端口统一为 9010
2. **hardware_node 是唯一 CAN 出入口**，其他节点禁止直接使用 python-can
3. **回零受 `CAN_HOME_SUPPORTED` 开关控制**：置 `false` 时 ROS 侧直接拒发、不产生 CAN 帧（当前固件会返回 Result=3）；两线 `rob_arm.env` 现均为 `true`，若要避免下发需改为 `false`（该配置待与 ROS/固件方确认后统一）
4. **ZLG 后端 CAN 过滤器不生效**，依赖软件层二次过滤
5. **到位检查收到通知即视为到位**，不使用 status_bits 位过滤
6. **运动命令统一使用相对增量**，单位 0.01°，不再使用绝对角度命令
7. **轴节点维护独立位置变量**，收到增量后先校验超限，超限则丢弃指令
8. **CAN 断线自动重连**，USB 掉线后读线程检测句柄失效并重建
9. **模块确认仅在会话期间占用总线**，同一时间仅确认一组
10. **禁止随意修改的常量**：轴号映射、CAN 领号段 `0x15BC00xx`、CAN_HOME_SUPPORTED、到位判定逻辑、限位值
