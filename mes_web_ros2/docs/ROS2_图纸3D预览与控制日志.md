# ROS2 图纸 3D 预览与控制日志

2026-12-14 后端交接。来源为 ROS1 `a7f230af0b15328ac51d5c4ad376f2179d432c28` 和 `f1d2367`，部署提示见 [#55](https://github.com/DOGE-k/ROS_MES/pull/55)。在 ROS2 后端独立环境按 requirements.txt 重新安装依赖（Python <3.12 用 NumPy 2.2.6，≥3.12 用 2.5.5）。前端另行安装 three、提供 public/sim/arm_meshes.json。后端无静态网格路由。

## 前端契约

`GET /api/drawing/{drawing_id}/preview-3d`，整数路径参数，无请求体、无版本选择参数，发送 `Authorization: Bearer <登录令牌>`。沿用图纸详情的登录访问范围，不按创建者过滤。只查未软删 Drawings 当前文件。有 New_version_id 时要求 Drawings_version 同属本图、未删除且文件地址一致，无版本引用时兼容旧记录。只允许 app/uploads/drawings 和 PROJECT_ROOT/Drawing 下的普通文件，相对地址以项目根为基准。无绑定、下发、落库或图纸写入。

文件按 UTF-8（可带 BOM）读取。支持毫米 N×3 数组、`{"points":[[0,0,0]],"unit":"cm"}`（unit 默认 mm）及虚拟部件列表内坐标列表的全局X(mm)、全局Y(mm)、全局Z(mm)。坐标须为有限数值。PCA 将短轴对齐 Z，长轴对齐 Y，少于三点跳过，退化点云方向可能不唯一。摆正后 X 宽度 ≤15 cm 居中于 5，Y 高度 ≤35 cm 居中于 25，超阈值的轴单独将最小值移到 0。只抽样显示，全量算包围盒、分格、选点及逆解。上限 min(PREVIEW_MAX_RENDER_POINTS, 30000)，超出时种子 42 无放回并保持相对顺序。目标点可能未出现在显示样本。

成功 HTTP 200。下表字段均必返，除明确标记外不可空。XYZ 均为世界坐标 [x,y,z]，单位 cm。

| 层 | 字段和含义 |
|---|---|
| 根 object | code 整数 200，message 字符串，data 对象 |
| data | drawing_id 整数主键，drawing_name 字符串（缺名为空串），is_simulated_preview 布尔恒 true |
| data | point_count_total、point_count_rendered 整数，分别为全部和显示点数。points 为 XYZ 数组，bbox 对象的 min、max 各为全量 XYZ，均取到 0.001 cm |
| data.module_spec 对象 | size_x_cm、size_y_cm、arm_tip_zero_cm 数值 cm，swing_max_deg 数值度，telescopic_min_mm、telescopic_max_mm 数值 mm，表示相对零位的行程 |
| data.modules[] 对象 | module_id、grid_x、grid_y、point_count 均整数。origin_cm 为左下角 [x,y] 数值 cm，仅返回有点格子 |
| data.arms[] 对象 | module_id、arm_index、unit_id 整数，base_cm 为 XYZ，is_reachable 布尔。strategy 字符串 normal（命中）、no_material（空臂区）、unreachable（有点但不可达）。unreachable_reason 字符串，命中为空串 |
| 同一臂 | target_cm 为 XYZ 或 null，j1_deg、j2_deg 为数值度或 null，j3_mm 为数值 mm 或 null。四项在未命中时均为 null，关节量取两位小数 |

失败按 FastAPI 直接返回 detail。401 缺失或无效令牌、用户不存在或软删，403 锁定账号，404 图纸、版本或文件无效，422 JSON、点云、范围或预览参数错误，以上 detail 为字符串。若后端未安装 NumPy，仍可导入 app.main 和访问非预览接口。鉴权、图纸和版本、路径及 JSON 解码通过后才计算，缺包返回 HTTP 503，detail 字符串为“图纸 3D 预览缺少 NumPy，请在后端环境执行 pip install -r requirements.txt”。应在 ros_mes_hou 后端虚拟环境中安装并重启。非整数路径为框架 422，detail 是校验错误数组。

### 隔离 ASGI 实例

内存库图纸 1 的文件为 `[[0,0,0]]`。带合成登录令牌 GET /api/drawing/1/preview-3d 实际响应如下。相同请求去掉令牌得到 401 `{"detail":"Not authenticated"}`，登录后 GET /api/drawing/99/preview-3d 得到 404 `{"detail":"图纸不存在"}`。

```json
{
  "code": 200,
  "message": "获取图纸 3D 预览成功",
  "data": {
    "drawing_id": 1,
    "drawing_name": "工件",
    "is_simulated_preview": true,
    "point_count_total": 1,
    "point_count_rendered": 1,
    "points": [
      [
        5.0,
        25.0,
        11.0
      ]
    ],
    "bbox": {
      "min": [
        5.0,
        25.0,
        11.0
      ],
      "max": [
        5.0,
        25.0,
        11.0
      ]
    },
    "module_spec": {
      "size_x_cm": 10.0,
      "size_y_cm": 50.0,
      "arm_tip_zero_cm": 10.0,
      "swing_max_deg": 20.0,
      "telescopic_min_mm": -20.0,
      "telescopic_max_mm": 20.0
    },
    "modules": [
      {
        "module_id": 17,
        "grid_x": 1,
        "grid_y": 1,
        "origin_cm": [
          0.0,
          0.0
        ],
        "point_count": 1
      }
    ],
    "arms": [
      {
        "module_id": 17,
        "arm_index": 1,
        "unit_id": 32,
        "base_cm": [
          5.0,
          5.0,
          0.0
        ],
        "is_reachable": false,
        "target_cm": null,
        "j1_deg": null,
        "j2_deg": null,
        "j3_mm": null,
        "strategy": "no_material",
        "unreachable_reason": "该臂责任区无工件点云"
      },
      {
        "module_id": 17,
        "arm_index": 2,
        "unit_id": 64,
        "base_cm": [
          5.0,
          15.0,
          0.0
        ],
        "is_reachable": false,
        "target_cm": null,
        "j1_deg": null,
        "j2_deg": null,
        "j3_mm": null,
        "strategy": "no_material",
        "unreachable_reason": "该臂责任区无工件点云"
      },
      {
        "module_id": 17,
        "arm_index": 3,
        "unit_id": 96,
        "base_cm": [
          5.0,
          25.0,
          0.0
        ],
        "is_reachable": true,
        "target_cm": [
          5.0,
          25.0,
          11.0
        ],
        "strategy": "normal",
        "j1_deg": 0.0,
        "j2_deg": 0.0,
        "j3_mm": 10.0,
        "unreachable_reason": ""
      },
      {
        "module_id": 17,
        "arm_index": 4,
        "unit_id": 128,
        "base_cm": [
          5.0,
          35.0,
          0.0
        ],
        "is_reachable": false,
        "target_cm": null,
        "j1_deg": null,
        "j2_deg": null,
        "j3_mm": null,
        "strategy": "no_material",
        "unreachable_reason": "该臂责任区无工件点云"
      },
      {
        "module_id": 17,
        "arm_index": 5,
        "unit_id": 160,
        "base_cm": [
          5.0,
          45.0,
          0.0
        ],
        "is_reachable": false,
        "target_cm": null,
        "j1_deg": null,
        "j2_deg": null,
        "j3_mm": null,
        "strategy": "no_material",
        "unreachable_reason": "该臂责任区无工件点云"
      }
    ]
  }
}
```

## 坐标和编号核对

只读核对 ros2_robot_control_backend/rob_arm.env、scripts/data_process_node.py、calculation_node.py、kinematics_node.py。服务独立使用 PREVIEW_* 配置，不在运行时读取节点文件。以下均为源码和离线计算，现场参数、装配与真机方向待验。

| 来源 | ROS2 预览取值与差异 |
|---|---|
| MODULE_ORIGIN_X/Y/Z、MODULE_SIZE_X/Y | 原点 (0,0,0)，默认 10×50 cm。X 向列、Y 向行，均从 1 起，各限 15。内部左闭右开，预览末格含最外边界，节点掩码上界严格小于，边界点数可不同 |
| data_process_node 分格 | module_id = grid_x×16+grid_y，首格 17。仅表示逻辑位置，不能作 CAN SEG 0～14、Module_row_id 或已有绑定。格数也不代表可用硬件数 |
| ARM_Y_START、ARM_Y_SPACING | 每格沿 Y 五等分，默认基座相对 X=5、Y=5/15/25/35/45 cm，Z=0。arm_index 1～5 对应硬件 Arm_id 21～25 的顺序。预览 unit_id = arm_index×32（32/64/96/128/160），每格重复，联合 module_id 作显示键，严禁当 Unit_id 行主键或控制参数 |
| ARM_TIP_HEIGHT_AT_ZERO、WORKPIECE_CLEARANCE | 10.0 + 1.0 = 最低 Z 11.0 cm。ROS1 默认 12.5 + 0，不能套用。留空已计入坐标，前端不再加 |
| ROTATION_MIN_ANGLE/MAX、SWING_MIN_ANGLE、MAX_SWING_ANGLE | J1 为 atan2(dy,dx)，+X 零位向 +Y 为正，范围 ±180°。J2 从 +Z 朝水平偏转，配置 −20～20°，atan2(水平距离,dz) 对上方点实际 0～20°。节点和预览均在水平距离 ≤0.001 cm 时 J1 取 0 |
| TELESCOPIC_MIN_MM/MAX、TELESCOPIC_MAX_DELTA_MM | J3 相对伸出 ±20 mm，正向沿杆伸长，球半径 8～12 cm。节点内部 cm 转 mm，30 mm 单次变化限制属动态下发，不用于静态预览 |
| calculation_node 与预览选点 | 预览在责任区实点中优先水平距离 ≤0.5 cm，再按归一化行程 0.4 和摆角 0.6 加权。不复刻节点表面提取、策略切换、碰撞及反馈 |
| ROS1 网格与 drawingPreviewArm.ts / drawingPreviewHelper.ts | 只读解码 3_Link，初始轴约 (−0.000001,0.000004,1)，杆轴投影 (5.968203,5.315369) 与底座 (5,5) 偏约 1.02 cm。铰点高 4.04，杆顶 6.02999+5.95=11.97999 cm。原显示对齐 −18.9°，零方位 −4.363°，应在渲染层校正。保留 0.5 cm 垫片时零位杆平移约 −2.48 cm 才能使吸盘接触面落在 10 cm。ROS2 前端已复测 18 组网格求交与 224 组姿态，见[改动记录](ROS_MES_前后端改动记录.md) |

验收吸盘中心用 L=10+j3_mm/10，基座加 L×[sin J2 cos J1, sin J2 sin J1, cos J2]（角转弧度）。单点样例第三臂应到 [5,25,11]，零位 [5,25,10]。另测 J1=90° 正摆指向 +Y、行程两端及空臂。不要直接把模型吸附到 target_cm。预览不证明设备可达。

### ROS2 分格验算与前端坐标

节点 data_process_node.py 从 json_callback 进入点云处理，points 默认 mm 转 cm，先用 50 邻点、标准差比 2.0 统计去噪，再 PCA、move_to_origin、split_into_modules，随后保存、生成三视图并发布。预览按契约保留全量实点，不做统计去噪，少于三点跳过 PCA，不执行后续副作用。以下比较以相同摆正后输入为准。

- SAFE_LIMIT_X=15、SAFE_LIMIT_Y=35 cm 分轴判断，等于阈值仍居中。宽 15、高 35 时左下角 (−2.5,7.5)，15.001×35.001 时 (0,0)，14.998×34.998 时 (−2.499,7.501)。Z 最低 11。
- 默认 base_x=floor(min_x/10)×10，base_y=floor(min_y/50)×50。格数按 (max−base)/尺寸向上取整，至少一格。格内 XY 等于世界 XY 减 origin_cm，逆解相对坐标为世界 XYZ 减 base_cm。世界原点、第一格左下角和工件最小点可能互不重合。
- 离线仅抽取节点两个纯函数，不加载 ROS。宽 12、高 40 的 15 点样本平移后 X 为 −1、0、5、10、11，Y 为 0、20、40 的笛卡尔积，bbox 从 [−1,0,11] 到 [11,40,11]。双方均得到 17/33/49 三格，左下 X=−10/0/10，臂基座 X=−5/5/15，点数 3/6/6。X=0、10 分别只归 33、49。只给四角时中格为空，返回 17 和 49 各两点，不重排。单点示例保持不变。
- 外缘有意保全点数。20×50 cm 的 X=0/5/10/15/20、Y=0/25/50 共 15 点。节点最右与最上界仍用严格小于，17/33 各 4 点，共 8 点。预览末格含外缘，分别 6/9 共 15 点。末臂区同样保留上缘。格数超过 15 返回 422，避免编号冲突。
- #66 已修复 36986f8 以固定 (0,0) 补格导致重叠的问题。drawingPreviewHelper.ts 的 buildManualModule 从已有格按 origin_cm − [(grid_x−1)×sx,(grid_y−1)×sy] 反推公共起点。四角样例补列 2 行 1 得格 33，X=0，五臂基座 X 均为 5 cm。drawingPreviewScene.ts 使用返回的 origin_cm、base_cm。合成验收时先模拟缺 NumPy，确认弹窗仅一次中文提示，再恢复依赖重试、补格、开启自动旋转并在同一弹窗切图，关闭后检查旧画布无离屏绘制。
- rob_arm.env 第 17～21 行区分摆动和伸缩的程序限位 ±20°、±20 mm 与有效工作范围 0～20°、0～20 mm。负段供手动校零。预览的 telescopic_min_mm 是程序下限，不表示负行程可用于工作。默认工件最低高度 11 cm，正常命中伸出量在 10～20 mm 内。deploy/config/rob_arm.env 为 ROS1 旧值，零位 12.5 cm、留空 0、摆动下限 −15°，不得覆盖 ROS2 的 10、1、−20°。测试限定读取节点十个几何键，用 AST 比较 Settings 声明默认值，不执行配置或依据本机覆盖值。

## 控制日志

逐台绑定结果、失败时已确认与待确认清单、会话创建/追加/替代数/续接/关闭/失效、作业级 SEG 与臂清单、模拟成功/视图就绪/发送失败/等待超时、批次拒绝原因按 INFO 或 WARNING 记录。未鉴权调用的操作员上下文不作为身份凭证。新增业务日志不记录令牌、完整会话号、文件路径、原始载荷或异常正文。会话及批次查询成功走 DEBUG，慢请求与错误保留原策略。原控制响应、联锁和下发顺序不变。测试用替身，无 ROS 通信。

## 两项兼容性评估（仅评估）

### 漂移与外键

[#63](https://github.com/DOGE-k/ROS_MES/pull/63) 已防错路径、空库和 V1 污染。tools/check_schema_drift.py → app/db/schema.py inspect_schema → _plan 比较列、可空性及类型等。ensure_schema 的索引名检查仅用于应用阶段，未比对同名异列、唯一性、部分索引谓词或外键目标和动作。内存 ORM 建表后移除 ix_Drawings_Drawing_id，inspect_schema 实测仍返回 missing_tables=[]、tables=[]。

建议另建只读检查 PR，按有序列、唯一性、部分条件区分索引及自动唯一约束，按本地列、目标表列、更新删除动作区分复合外键，忽略纯名称差异并另报命名，覆盖缺失、多余、同名不同定义和反射失败。对照根脚本临时产物与 ORM，不自动修库。

独立内存连接关闭外键时写入 Creator_id=999 的孤立图纸，开启后 foreign_key_check 报 Drawings 行 1 缺 Users，重复写入触发 IntegrityError。历史库未查。

**新图导入风险已复现。** 使用临时 SQLite、ORM create_all、每连接开启外键、先提交自引用 Users(1, Creator_id=1)，在只挂载 drawing.router 的 FastAPI TestClient 以有效 Bearer 和表单 drawing_name、JSON 文件 POST /api/drawing/import，不传 drawing_id，上传目录重定向临时目录。反射确认 ORM 的 fk_drawing_latest_version 为 Drawings(Drawing_id, New_version_id) → Drawings_version(Drawing_id, Drawings_version_id)，未声明延期。drawing.py 新图分支先写文件，NewVersion_ID=1 的首条 INSERT 在第一次 db.flush() 即触发 IntegrityError，尚未 INSERT 版本。关闭 TestClient 异常透传时为 HTTP 500。一次失败后 Users/Drawings/Drawings_version 行数 1/0/0，临时目录残留一个 JSON。根 sqlite_create_ros2.py 声明的是单列 New_version_id 外键，不可把 ORM 实证当成所有旧库结论。建议另案审核先空引用建图、建版本再回填及失败文件清理，未改导入逻辑。

**强开外键的独立负向实验**（Windows PowerShell，在 ros_mes_hou 下用 Python 3.12.7、pytest 9.2.0，独立进程仅跑下列合成夹具）。

```powershell
$env:MES_TESTING='1'
$env:DATABASE_URL='sqlite:///:memory:'
@'
from sqlalchemy import event
from sqlalchemy.engine import Engine
import pytest
@event.listens_for(Engine, "connect")
def fk(con, rec):
    con.execute("PRAGMA foreign_keys=ON")
raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", "--tb=line", "tests/test_coordination_session.py"]))
'@ | python -
```

test_coordination_session.py 共 5 个测试方法，pytest 输出 5 failed、3 passed、1 warning。2 个普通失败为多模块下发与拒绝失效会话，另有坏 JSON、空数组、缺少合法绑定三个 SUBFAILED，来自同一个损坏绑定测试方法。3 passed 包括该父用例的 pytest 计数，不能理解为 5 个方法通过 3 个。将文件名替换为 test_logging_completeness.py，得到 1 failed、6 passed、16 subtests passed、2 warnings，失败项是 test_control_session_emits_lifecycle_logs。两处均未插入 Users 就以默认 Creator_id=1 创建 Control_sessions。以上为强开外键实验，和默认回归分开统计。先在授权副本检查孤儿、0 哨兵、父键唯一性及重建顺序，补测试父记录与事务回滚，再评审逐连接启用及回退。未动运行设置、业务库或表定义。

### 登录与创建者

app/api/api.py 挂载下表路由，现均未依赖 get_current_user。以 ros_mes_front/src/api/rosApi.ts 路径和 utils/request.ts 请求拦截器做 Node 合成令牌试验，只检查 Authorization 是否存在，无网络。白名单按子串匹配，即使已登录也不自动附令牌。

| /api 下的方法与路径 | 已知调用及来源 | 建议 |
|---|---|---|
| GET /finetuning/，POST /finetuning/、/finetuning/config | 均无令牌。列表/历史及创建有封装，页面调用未确认。FineTuningPage.vue → saveFineTuningConfig 别名 → saveFineTuningConfigApi。两处写操作传 creater_id=1，经 CRUD 同义属性写 Creator_id。GET /finetuning/config 只有封装无对应路由 | 先改白名单并联测保存、校零、401 不发命令，再接当前 User_id |
| POST /module/ | ModuleManagement.vue、RosTestPage.vue → createModule 无令牌。_register_session → create 默认 creator_id=1，append 保留原创建者 | 同步前端、会话归属和握手调用方，鉴权必须早于首次确认。追加操作人另议 |
| GET /ros/send_ros、/ros/get_ros_status | RosTestPage.vue 两个封装均无令牌。前者 publish_web_cmd 有副作用，后者读 native_status，均无本地 Creator_id 写入 | 与前端和 ROS 组核实外部脚本、探活和服务身份后加保护，禁止失败自动重发 |
| POST /coordination/send | ModuleManagement.vue、FineTuningPage.vue、RosTestPage.vue → sendCoordination → sendCoordinate。无 get_current_user，白名单不自动带令牌。真实模式 dispatch("drawing_path") 后等待三视图就绪，节点可写模块、生成图像并发布任务。模拟模式不等实际视图。等待超时不代表未发出 | 鉴权应在任何发送前，联测无令牌拒绝且零下发，超时不可自动重发 |
| GET /coordination/views/{view_name} | 无 get_current_user。FineTuningPage.vue 的 img src 直接加载 top/front/side，绕过 Axios。skip 或 revision 不一致拒绝，mock 返回 SVG，真实模式代理 GET /get_view/{view_name}，本路由不触发图纸下发 | 须同步前端改用带鉴权的图片请求及释放对象 URL，不将令牌放入图片地址 |
| GET /sensors/、/sensors/by_unit/{unit_id}、/sensors/{sensor_id}，POST /sensors/，PUT、DELETE /sensors/{sensor_id} | 六个封装均附令牌。HardWorkPage、WorkflowManage、FineTuningPage 有传感器调用。SensorCreate.creater_id 默认 1 且可由客户端传入，CRUD model_dump 保留，更新/删除不重写创建者 | 已知网页兼容，可优先统一 Depends(get_current_user)，创建由服务端覆盖为 User_id，补伪造创建者、锁定、删除账号测试 |

utils/request.ts 的白名单子串为 /module 和 /coordination，匹配 /module/、/coordination/send、/coordination/views/top。即使 localStorage 已有合成令牌，实际拦截器试验三者也没有自动附加 Authorization。正常网页未另传请求头时，RequestLogMiddleware → resolve_operator_from_authorization → bind_operator_name，模块确认与图纸作业的 current_operator_name() 记录 anonymous。直接加载图片同样无应用 Bearer。其他客户端或代理可显式提供 Bearer，日志尽力解析 sub，不能据此认定登录、创建者或实际操作人。

旁路对照：/control/finetuning/batches 显式排除白名单且已登录，旧 /control/finetuning 仍不带令牌。预览路径会带令牌。未发现 ROS2 节点直接调用上述 HTTP 的证据，外部部署脚本和代理注入未知。未改鉴权或创建者逻辑。
