# AI 踩坑库（PITFALLS）

> **改代码 / 排错前先翻一遍这里。** 每解决一个新坑，按末尾格式追加一条。
> 目的：同一个地方不踩第二次。团队所有人（含 AI）共享这份记忆。

---

## 硬件 / CAN / 固件

### 绝对角度命令被固件拒绝
- **现象**：下发绝对角度命令，固件返回 Result=2。
- **根因**：下位机固件只接受相对增量命令，不兼容绝对角度。
- **解法**：全部改用相对增量。注意**两级单位**：ROS 话题层是度/mm，只有 CAN 帧字段是 0.01°/0.01mm。
- **预防**：已写入 AI_PROJECT.md 第 4 节。

### 分帧节拍：固定 CAN_CHUNK_PERIOD FIFO 是现行方案，别"修回"等反馈
- **现象**：把每轴 FIFO + CAN_CHUNK_PERIOD 固定节拍"优化"成"等位置反馈再发下一帧"。
- **根因**：2026-11-14 起，等反馈状态机（含 waiting_fb、超时兜底）已被主动废弃并删除。反馈被 50Hz 节流且可能丢帧（512 帧环形上限），若下发受制于上报质量，节拍会被上报质量拖垮。反馈只做上报，不参与下发节拍。
- **解法**：保持固定节拍；_dispatch_axis_feedback 不得反过来驱动下发。
- **预防**：见 AI_PROJECT.md"分帧节拍"条目。历史上"固定间隔判轴忙"是旧固件问题，已不适用。

### 到位判定：收到通知即到位，禁止位过滤
- **现象**：在 cb_arrive 里加 `if not status_bits & 0x04: return`，逆解时序每阶段白等 120s（ARRIVE_TIMEOUT_S）。
- **根因**：到位语义="hardware_node 收到固件到位通知帧才发布话题"。status_bits bit2 只是顺带透传的状态字，固件不保证置位，拿它当条件会吞掉全部到位事件。
- **解法**：cb_arrive 只认"收到 ArriveNotification"这一事实；位字段仅用于日志。
- **预防**：flags bit0 被 hardware_node 强制置 1（fl|0x01）是有意兜底，不是 bug，也别用它判断基准。

### 回零命令被固件返回 Result=3
- **现象**：下发回零命令，固件固定返回 Result=3，不执行回零。
- **根因**：当前固件不支持回零（CAN_HOME_SUPPORTED 台架实测仍回 Result=3）。且 /control/home_cmd 在全仓库没有任何发布方，链路未接通。
- **解法**：`CAN_HOME_SUPPORTED=false` 时 hardware_node 直接拒发并回 CmdAck(Result=3)，不产生 CAN 帧；**当前 env 为 true，会真下发回零帧，固件返回 Result=3**（"收到 Result=3 再拒发"这个分支在代码里不存在，别去找）。启用前先找嵌入式确认固件支持，不确定时把 CAN_HOME_SUPPORTED 改为 false。
- **预防**：AI_PROJECT.md 第 4 节"回零命令"条目。

### 旧版四轴 J3 空置逻辑与三轴硬件不兼容
- **现象**：沿用旧四轴代码，轴 3（伸缩）被拒绝下发。
- **根因**：旧代码把 J3 当空置处理，当前三轴硬件伸缩轴是真轴。
- **解法**：轴数以 env 为准（5 臂×3 轴，无空置）。
- **预防**：轴数/轴号以 AI_PROJECT.md"device_id 编码"为准，勿沿用四轴旧逻辑。

### 单轴停止第二元素必须是 1，否则 0x0C 被当增量
- **现象**：想停某轴，结果轴又动了 12（0.12°）。
- **根因**：position=[0x0C, 1] 才判停止；position[1]≠1 时，0x0C(=12) 走"相对增量"分支。
- **解法**：停止帧必须两元素齐全；停止前 _clear_axis_queue 会丢弃该轴待发分帧。
- **预防**：AI_PROJECT.md 第 4 节"单轴停止帧"。

### 反馈被 50Hz 节流，别拿话题频率反推固件频率
- **现象**：抓包 5.5kHz，前端/话题只有 50Hz，怀疑丢帧。
- **根因**：hardware_node 每轴 20ms 最多发一帧，超出直接丢并计入 fb_throttle_drop；zlg_bus 另有 512 帧环形上限（丢最旧）。
- **解法**：调实时性看 10s 一次的丢帧统计日志。
- **预防**：任何"提高反馈频率"的需求先确认下游消费能力。

### ZLG 后端发送"假成功"与 USB 掉线
- **现象**：VCI_Transmit 返回 1 但帧没上总线；或 USB 重新枚举后 recv() 一直返回 None 却不报错。
- **根因**：zlg_bus 的 VCI 调用非线程安全（已用 _io_lock 串行化）；_bus_alive 对 socketcan 永远 True。
- **解法**：现网靠 _read_can_loop 的 is_alive + 发送失败兜底重建句柄；异常时换 USB 口。
- **预防**：不要在 ZLG 路径绕过 _send_can_frame 直接调库。

### ZLG 后端不实现 can_filters，改过滤器"没生效"不是掩码错
- **现象**：改了 can_id/can_mask，收到的帧范围完全没变，以为掩码算错。
- **根因**：zlg_bus 的 ZLGBus 初始化签名是 `__init__(channel, bitrate, **kwargs)`，连接总线的 zlg 分支**根本没传 can_filters**——是"不接收也不实现"（不是"接收了丢弃"），过滤器只在 socketcan 后端生效（现网 CAN_INTERFACE=zlg）。
- **解法**：现网靠 _parse_can_frame 上层过滤判定；要验证过滤器逻辑得切 socketcan 后端。
- **预防**：AI_PROJECT.md"CAN 过滤"条目。

### 摆动放宽到 MAX_SWING_ANGLE 后属超原设计姿态
- **现象**：端部两臂 17.8° 以上动作有异响/干涉风险。
- **根因**：原 15° 时端臂在工件轮廓外无可达点，2026-11-28 放宽到 MAX_SWING_ANGLE，但机械行程未重新验证。
- **解法**：超过 env 标注的超设计角度阈值只做单步点动验证，不做连续逆解。
- **预防**：AI_PROJECT.md 限位条目（数值见 env）。

### 轴节点重启未校零 → 软限位整体失真
- **现象**：节点重启后没校零就动，软限位看起来"正常"但实际位置早已偏离。
- **根因**：软件基准是内存变量（重启归零），反馈不参与基准（H1）。
- **解法**：上电先校零；怀疑基准时重走 /control/axis_zero。
- **预防**：上电 checklist 第一项就是校零（H1）。

## 数据库 / 后端

### sensor_log 时间戳是微秒，不是秒级
- **现象**：早期秒级方案，同一秒同 sensor_ID 多次写入撞 (Createtime, sensor_ID) 主键。
- **根因**：秒级精度对高频反馈归档必然撞主键。
- **解法**：时间戳已改为微秒（%Y-%m-%d %H:%M:%S.%f）；高频写入走节流/批写。
- **预防**：新增归档一律先节流（写前先确认下游消费频率）。can_event_log 无 ORM、后端不读，别给它建模型。

### 1kHz 周期帧逐帧落库会把 sensor_log 写爆
- **现象**：运行几分钟后 database is locked，后端接口卡死。
- **根因**：逐帧落库每分钟数万行并长期持写锁。
- **解法**：已改为"角度变化或 ≥1s 才写"；新增归档一律先节流。
- **预防**：H9（新写库节点自带 WAL + busy_timeout）。

### ROS2 线 ensure_schema() 把 V2 库改回 V1
- **现象**：把 DATABASE_URL 指到 V2 库，后端启动后表结构被改成 V1。
- **根因**：ROS2 线 models.py 仍是 V1 结构，ensure_schema() 会强制对齐 V1。
- **解法**：两线数据库分开（ros_database.db vs ros_database_v2.db），不要混用。

### /api/ros/send_ros 返回 200 不代表任何节点收到
- **现象**：拿它当联调通道，接口成功但设备没动。
- **根因**：ros.py 无鉴权、直接 publish 到 /web_cmd；全仓库没有任何节点订阅 /web_cmd。
- **解法**：联调只走 /api/module/、/api/control/finetuning*；该接口仅历史测试通道。
- **预防**：不要用它证明"ROS 链路通"。

## 代码组织 / 配置

### data_process 拼写错误（ROS1）
- **现象**：ROS1 节点名写成 date_process_node。
- **解法**：ROS2 迁移时已修正为 data_process_node；ROS1 保留旧名是历史原因，别"顺手统一"改名，会断 launch 和话题。
- **预防**：节点名以 ROS2 线为准，ROS1 改名前先检查 launch/话题引用。

### 改 VITE_DEBUG_NO_ROS 不生效
- **现象**：改 .env.development 里 VITE_DEBUG_NO_ROS 的 true/false，行为不变。
- **根因**：前端源码已无任何引用；模拟模式改由后端 runtime_settings（ros_mode/drawing_mode）控制。
- **解法**：在"个人中心 → 调试设置"切换。
- **预防**：.env.development 里那行是死配置，可删。

### 图纸 JSON 只用中文键，英文键静默丢坐标
- **现象**：改了图纸生成端的键名或单位，后端报"没有找到坐标数据"。
- **根因**：data_process_node 只认 `虚拟部件列表→坐标列表→全局X/Y/Z(mm)`，随后 /10 转 cm。英文键或 cm 单位不报错，直接静默跳过。
- **解法**：保持三个中文键名与 mm 单位不变；臂端零位用 ARM_TIP_HEIGHT_AT_ZERO，别填旧值 10.0。
- **预防**：AI_PROJECT.md H8。

## ROS2 线专属坑

### 改了 scripts_me 的节点，但 launch 起来的是老版，等于白改
- **现象**：在 `ros2_robot_control_backend/scripts_me/` 改了某节点，ros2 launch 后行为没变。
- **根因**：ROS2 包内两代节点并存——`scripts/`（老版）与 `scripts_me/`（V2 统一 ID 栈，装成 `*_v2.py`）。launch 只起老版 3 个节点（data_process/calculation/kinematics），scripts_me 的控制/三轴/模块确认/反馈节点根本没进 launch，需手动 `ros2 run`。
- **解法**：改前先确认改哪一代；要让改动生效，得用对应的 `*_v2` 可执行名手动启动。
- **预防**：AI_PROJECT.md §5 目录导航的 ROS2 行。

### 跨线抄 SQL，踩 "no such column"
- **现象**：把 ROS1 的 sensor_log 查询照搬到 ROS2，报列不存在。
- **根因**：两代归档表 schema 不同——ROS1 是 `sensor_log`/`can_event_log`（snake_case，`Createtime/creater_id/isread/data`）；ROS2 V2 栈是 `Sensor_logs`/`Can_event_log`（CamelCase，`Create_time/Creator_id/Is_read/Data`），且 `Can_event_log` 主键多 `Node`、`Module_id` 两列。
- **解法**：按目标线的表名/字段名写 SQL，别跨线复用。
- **预防**：AI_PROJECT.md §4"归档表"条目。

## 踩坑追加格式

每遇到一个新坑，按下面格式追加到对应分类下：

```markdown
### 坑标题（一句话说清现象）
- **现象**：看到什么 / 报什么错。
- **根因**：为什么会发生。
- **解法**：怎么修的。
- **预防**：写进哪份文档 / 哪条测试 / 哪条注释，保证不复发。
```
