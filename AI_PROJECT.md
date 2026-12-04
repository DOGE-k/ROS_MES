# AI 项目总览（给 AI 读的一页版）

> 本文件是 AI 进入本仓库后的第一份读物：只讲"为什么"和"红线"。
> 操作步骤看 README.md，分线规则看 AGENTS.md，踩坑记录看 docs/AI_PITFALLS.md。
> **改动涉及设计决策或硬约束时，必须同步更新本文件。**
> **数值参数（限位/位号/节拍）的唯一权威来源是 `robot_control_backend/rob_arm.env`，本文件不抄数值，只写不可推导的规则。**

---

## 1. 这是什么项目

面向自适应工装产线的 MES 系统：Web 前端下发任务与微调指令，FastAPI 后端经 rosbridge 与 ROS 节点通信，实现图纸管理、工作流编排、机械臂姿态微调，压力/陀螺仪实时监控归档。

## 2. 架构压缩图

```
[浏览器 5173/5174]
      │ HTTP / WebSocket /api
      ▼
[FastAPI 8000/8001]  ← SQLite + SQLAlchemy
      │ rosbridge (9010)
      ▼
[ROS 节点群]
      │ control → rotation/swing/telescopic → hardware_node
      ▼
[hardware_node]  ← 只有 hardware_node 及其 CAN 驱动 zlg_bus 直接使用 python-can
      │ CAN 2.0B 29-bit 扩展帧, 500 kbps
      ▼
[下位机固件] → 5 机械臂 × 3 轴（旋转/摆动/伸缩）

反向链路：压力/IMU 传感器(臂级) → CAN → ROS 节点直写归档库（后端不消费）；
         实时值经 rosbridge 上前端看板。
```

## 3. 关键设计决策（为什么这么定）

| 决策 | 为什么 |
|------|--------|
| ROS1 / ROS2 双线并行 | 现网跑 ROS1 是主力，答辩要 ROS2；两线**前后端 + 数据库隔离**，但 ROS 节点**不是共用一套**（见下"ROS2 两代节点"） |
| 只有 hardware_node 能碰 python-can | CAN 是单点硬件资源；其他节点一律走 ROS 话题 |
| 运动命令统一相对增量（话题层度/mm，CAN 层 0.01） | 固件不接受绝对角度（历史教训）；两级单位分层 |
| 分帧用固定节拍 FIFO，不等反馈 | 2026-11-14 起废弃"等反馈再发下一帧"状态机，改 CAN_CHUNK_PERIOD 固定节拍 |
| 软限位是软件累计开环值 | 节点内存变量，反馈不参与基准；上电必须人工校零（见 H1） |

## 4. 硬约束（违反必出事故/硬件损坏）

> 数值一律以 `robot_control_backend/rob_arm.env` 为准，下面只列规则，不抄数值。

### 协议与单位
- **两级单位**：ROS 话题层 = **度 / mm**（前端、后端、轴节点都在这层）；只有 CAN 帧字段 = **0.01° / 0.01mm**（下行 `int(round(x*100))` 四舍五入取整，禁止用 int() 截断；上行 ÷100）。**伸缩轴是直线位移，不存在角度↔长度换算，MM_PER_REV 已废弃，切勿引入换算系数。** ⚠️ 注意：ROS2 `scripts/telescopic_node.py`（新人主栈）仍用 MM_PER_REV 换算，与 `scripts_me/`（组长参考栈）版语义相反——**改伸缩前先确认改的是哪个文件，别照另一套的写法抄**。
- **单帧 CAN 增量上限**：见 env 中 `CAN_MAX_DELTA_CENTIDEG`（配置值，低于 int16 上限留余量），超限由轴节点 _split_delta 切帧。
- **分帧节拍**：每轴 FIFO 队列 + `CAN_CHUNK_PERIOD` 固定节拍，每周期每轴一帧，**不等位置反馈**（2026-11-14 起）。位置反馈只做上报与归档，**禁止反过来驱动下发**；历史上的"等反馈状态机"已废弃，不要恢复。

### 限位（唯一来源 rob_arm.env，勿在代码/文档另抄数值）
- 旋转轴范围：`ROTATION_MIN_ANGLE ~ ROTATION_MAX_ANGLE`。
- 摆动轴：**非对称** `SWING_MIN_ANGLE ~ MAX_SWING_ANGLE`。
- 伸缩轴范围：`TELESCOPIC_MIN_MM ~ TELESCOPIC_MAX_MM`（对称）。
- **程序限位 ≠ 物理限位**：现在由人工在机械上做真限位，env 里的程序限位只是软件兜底，两者数值不必一致。改程序限位值须经组长。
- 限位是"软件累计值 + 增量"判定，不是实测位置（见 H1）。

### device_id 编码（协议常量，可写死）
- `0` = 系统级（急停/解除/模块停）。
- `1~15` = 轴级：轴号 = `(臂号-1)*3 + 关节序号`，其中关节序号 1=旋转、2=摆动、3=伸缩。
- `21~25` = 臂级传感器（压力/IMU 共用，臂号 = `device_id - 20`）。
- 业务侧用 `Unit_ID`（32/64/96/128/160）映射臂号；Unit_ID 1~5 只是前端调试兜底（见 H10）。

### CAN 过滤
- socketcan 后端用 5 组过滤（系统组 / 运动反馈 / 事件 / 传感器 / 领号段），can_mask 必须含 CAN_RTR_FLAG(0x20000000) 滤远程帧；运动/事件/传感器组掩码**不含 SEG 位**（否则多工位收不到）。
- **现网 CAN_INTERFACE=zlg 时过滤器不生效**（ZLG VCI 后端未实现 can_filters），判定一律以 hardware_node 的 _parse_can_frame 为准，不要靠过滤器排除帧。

### 到位与停止
- **到位判定**：只认"收到 `/hardware/arrive_notification`"这一事实，**禁止再用 status_bits/flags 做位过滤**（固件不保证置位；flags bit0 被 hardware_node 强制置 1 是有意兜底，不是 bug）。位字段仅用于日志排查。
- **单轴停止帧**：`position=[0x0C, 1]` 两个元素齐全才判停止；`position[1]` 不等于 1 时，0x0C(=12) 会被当相对增量执行。停止前会丢弃该轴待发分帧。
- **回零命令**：**链路未接通**——`/control/home_cmd` 在全仓库没有任何发布方。当前 `CAN_HOME_SUPPORTED=true`（rob_arm.env），此时 hardware_node 会真下发回零帧，但台架实测固件返回 Result=3。**启用回零前必须先和嵌入式确认固件是否支持**；不确定时把 CAN_HOME_SUPPORTED 改为 false 让 hardware_node 拒发。
- **空指令**：整阶段五臂 position 均 ≈0（判据 `abs(x) < EMPTY_CMD_EPS`，1e-6）才跳过整个阶段；单臂 ≈0 仍会 publish，但 _split_delta(0) 不产生 CAN 帧。

### 模块确认（领号）
- `/control/module_cmd`：`position=[100, seg, arm]` 三元素。`seg`=下位机组号 **0~14**；`arm`=组内臂槽位 **1~5**。**禁止把业务 module_id 直接当 seg**（H5）。
- 领号段 `0x15BC00xx` 独立于运动帧地址空间。

### 归档表（两线不是同一套 schema，跨线抄 SQL 必踩 no such column）
- **ROS1 线**：`sensor_log`（全节点共用，isread=1 上行/2 下行）与 `can_event_log`（ROS 侧专用，无 ORM、后端不读）同在 ros_database.db。时间戳是**微秒**（早期秒级方案撞过主键，已改）。物理表无外键，ORM 声明的外键 ensure_schema() 也不迁移。
- **ROS2 V2 栈**：表名变了——`Sensor_logs`/`Can_event_log`（CamelCase），字段也变（`Create_time`/`Creator_id`/`Is_read`/`Data`），`Can_event_log` 主键多 `Node`、`Module_id` 两列。
- **别给 ROS1 的 `can_event_log` 建 ORM 模型**：一旦建了，ensure_schema() 会拿模型去对齐这张由 ROS 侧建的表——库中多出列会报错回滚，需重建时会整表重建丢历史事件。没有模型时它不会被任何启动逻辑碰到。

## 5. 目录导航（每目录一句话）

| 目录 | 是什么 |
|------|--------|
| `mes_web/` | ROS1 线前后端（主力，8000/5173） |
| `mes_web_ros2/` | ROS2 线前后端（8001/5174） |
| `robot_control_backend/` | ROS1 节点群（现网入口） |
| `ros2_robot_control_backend/` | ROS2 节点群。⚠️ **两代节点并存**：`scripts/`（**新人交付主栈**，launch 起这套）与 `scripts_me/`（**组长对照参考栈**，V2 统一 ID 版，装成 `*_v2.py`，后续会撤）。新人只改 `scripts/`，别动 `scripts_me/`。详细规则见该目录 `AGENTS.md`。 |
| `docs/` | 共享契约：三轴版接口清单、ROS/CAN 资料、测试报告 |
| `deploy/` | 部署脚本与配置 |

详细路由、分线规则、禁改清单 → 见 AGENTS.md。

---

## 6. 边界与证据等级（H1~H12）

> 这些是"不违反硬约束、但踩了照样出事"的边界规则。

- **H1 上电必须人工校零**：轴节点软件基准是内存变量（重启归零），反馈不参与基准。**每次上电/重启轴节点后必须先走人工校零（/control/axis_zero）再发运动指令**；任何"让反馈自动重建基准"的改动属改安全策略，须单独评审。
- **H2 rob_arm.env 是配置唯一来源**：节点启动自行解析 `dirname(__file__)/../rob_arm.env`（**与 cwd 无关**，不用 cd 到 scripts 目录）并写入 os.environ。新增配置项**必须同时写进 rob_arm.env**——缺文件时节点 `raise FileNotFoundError`、缺键时 `os.environ[key]` 直接 KeyError 崩节点；export 或 launch 传参都不生效。
- **H3 两线 ROS 不能同时启动**：rosbridge 都是 9010。两线同时跑只允许"前端+后端"，且只有一个后端接 ROS。
- **H4 后端无 .env 默认就是 ROS1+V1 库**：.env 被 gitignore，两后端目录都没有预置 .env。起 ROS2 线前必须从 deploy/config/backend.env 复制并**改三项**：`ROS_VERSION=2`、`DATABASE_URL=.../ros_database_v2.db`、`PORT=8001`（否则抢 8000）；`ROS_MODULE_SEG_MAP` 是模板示例值（如 `{"17":0}`），必须换成真实映射。**不能假设"目录叫 ros2 就自动走 ROS2"**。
- **H5 module_id→SEG 必须显式配置**：ROS_MODULE_SEG_MAP 缺失时**只能 422 拒绝下发**，禁止回退"module_id 当 seg"或取模。
- **H6 局部停"清除记录"≠"解除设备"**：清除只恢复 MES 下发能力，不发解除指令；协议里只有全局 [0x04] 解除。禁止把清除实现成同时下发解除，禁止无操作员确认自动清除。
- **H7 任务/工作流不驱动 ROS**：/task/{id}/dispatch 只改状态不发 ROS。**能驱动运动的只有**：/api/module/、/api/control/finetuning*、/api/control/emergency_stop*、/api/coordination/send。不要把任务调度接进 ROS。
- **H8 图纸 JSON 键名是中文**：只认 `虚拟部件列表→坐标列表→全局X/Y/Z(mm)`，随后 /10 转 cm。英文键或 cm 会静默"没找到坐标"。臂端零位 `ARM_TIP_HEIGHT_AT_ZERO` 见 env，别填旧值 10.0。
- **H9 新增写库节点必须自带 WAL + busy_timeout**：多个节点同写一个 db 文件。**ROS1 线只有 hardware_node 设了 journal_mode=WAL**；ROS2 `scripts_me` 已有 6 个节点设 WAL 但**均未设 busy_timeout**——两者都缺，新增/改造写库节点必须两个都设，否则与后端/归档争锁报 database is locked。
- **H10 前端非法 Unit_ID 兜底成 1 号臂**：禁止依赖前端兜底值，轴号/臂号以后端 resolve_arm_from_unit_id 判定为准。
- **H11 根目录 ros_mes_hou/、ros_mes_front/ 是未纳管残留**：未进 git，分线时留下的。只在 mes_web/ 与 mes_web_ros2/ 下改代码，根目录这两份别改别当参考。
- **H12 HTTP 200 只代表"发到 rosbridge"**：结论必须区分"已下发/已回执/已运动/已到位"四级。无回执不得推断成功，**禁止自动重发增量运动指令**。
