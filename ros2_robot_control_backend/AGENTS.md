# ROS2 节点开发入口（新人主战场）

> 本目录是 ROS2 线的 ROS 节点包。**新人只改本目录的 `scripts/`，前后端不负责。**
> 全局规则见根 `../AGENTS.md`；项目框架与硬约束见根 `../AI_PROJECT.md`；踩坑查 `../docs/AI_PITFALLS.md`。

---

## 这个目录里两代节点，别改错

| 目录 | 是什么 | 新人能动吗 |
|------|--------|-----------|
| `scripts/` | **新人交付主栈**（11 个 .py，其中 10 个可执行 ROS 节点；另 1 个非节点：`rosbridge_gateway.py` 是后端 websocket 网关） | ✅ 主战场，改这里 |
| `scripts_me/` | **组长对照参考栈**（V2 统一 ID 版，16 个 .py 含 zlg_bus 驱动，装成 `*_v2.py`） | ❌ 别碰，后续会撤 |
| `test/` | 手写测试脚本（test_c/test_d/test_pub…） | 可参考，别当正式测试 |
| `test_me/` | scripts_me 配套的上下游模拟节点 | ❌ 别碰 |

**新人的世界里只有 `scripts/`。** 看到 `scripts_me/` 或 `test_me/` 跳过，那是组长的东西。

⚠️ **launch 只起 3 个**：`ros2 launch` 目前只拉起 `data_process / calculation / kinematics`。hardware / feedback / module_confirme / 三轴 / softstop **都不在 launch 里**，要手动 `ros2 run` 逐个起。别以为 `ros2 launch` 起来就万事大吉了。

---

## AI 动手前的三步汇报（硬规矩）

AI 改代码前**必须先输出这三步，人确认了才动 Edit**：

1. **范围确认**："这次要改 `scripts/xxx_node.py` 对吗？要不要连带改 launch？"——范围不清**先问，禁止自己猜**。
2. **改动清单**：列出计划改哪几个文件、每个文件改什么。
3. **改动预览**：每个文件给出"原来 → 改成"的对比，人说"可以"才落地。

---

## 能改 / 不能改

| 区域 | 规则 |
|------|------|
| `scripts/*.py` | ✅ 主战场 |
| `msg/*.msg` | ✅ **按设计文档可以改**，但发现设计有问题**先提出来**（飞书 ROS2 重构开发文档），不许自己拍脑袋改 |
| `launch/` | **只认 `ros_robot.launch.py`**（ROS2 正式版）。`ros_robot.launch`、`sim_ros_robot.launch` 是 ROS1 XML 残留（CMake 不安装），**别改** |
| `CMakeLists.txt` | ⚠️ 只在**删/加 .py 节点或新增 launch 文件**时碰。删文件忘了同步这里会编译报 file not found；改已有 launch 的内容不用动 CMake |
| `rob_arm.env` | ⚠️ 限位/话题/地址配置，**改前问组长**（见下） |
| `mes_web/`、`mes_web_ros2/`（前后端） | ❌ 新人不负责，别动 |
| `../robot_control_backend/`（ROS1 现网） | ❌ 别动 |
| `docs/`、`deploy/`、根数据库 | ❌ 只读 |

---

## 限位：程序限位 ≠ 物理限位

**现在人工做限位。** `rob_arm.env` 里的程序限位是软件累计值，和物理实际限位**不一样**——程序限位只是软件兜底，真限位靠人工在机械上定。

- 改程序限位值**要经过组长**，不许新人自己在 env 里调。
- 发现"程序限位和实际对不上"是正常现象，不是 bug，**提出来让组长判断**。

---

## 改完怎么自测（两步，不要求 pytest）

| 步骤 | 命令 | 合格标准 |
|------|------|---------|
| 1. 语法检查 | `python -m py_compile scripts/改的文件.py` | 无报错 |
| 2. 能起来 | `ros2 run 包名 节点名`（或 ros2 launch） | 启动日志无 Traceback，话题正常收发 |

**两步过了 = 这次改动合格。** 只有改了两线共用的话题/接口契约（msg 定义、话题名）时，才需要跑根 `../mes_web_ros2/` 下的 `test_ros2_contract_*.py`。

---

## 禁改常量（想动就先停下问组长）

| 常量 | 位置 | 为什么不能乱动 |
|------|------|---------------|
| 轴号映射（旋转 1/4/7/10/13…） | 各轴节点 | 错一个号指令打到别的臂 |
| CAN 领号段 `0x15BC00xx` | hardware_node.py | 与运动帧地址空间隔离 |
| `CAN_HOME_SUPPORTED`、`CAN_INTERFACE` | rob_arm.env | 涉及真硬件行为 |
| 到位判定逻辑（收到通知即到位，不加位过滤） | control 相关节点 | 固件不保证 status_bits 置位 |

**看到这些想改，唯一动作：停下来问组长。AI 不许自己动。**
