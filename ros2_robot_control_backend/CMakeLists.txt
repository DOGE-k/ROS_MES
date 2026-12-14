cmake_minimum_required(VERSION 3.8)
project(robot_control_backend)

# ============ 1. ament 与消息生成 ============
find_package(ament_cmake REQUIRED)
find_package(std_msgs REQUIRED)
find_package(rosidl_default_generators REQUIRED)

rosidl_generate_interfaces(${PROJECT_NAME}
  "msg/RotationCmd.msg"
  "msg/SwingCmd.msg"
  "msg/TelescopicCmd.msg"
  "msg/Feedback.msg"
  "msg/SensorCmd.msg"
  "msg/Kinematics.msg"
  "msg/IntCmd.msg"
  "msg/GyroFeedback.msg"
  "msg/TuoLuoYi.msg"
  "msg/Heartbeat.msg"
  "msg/AxisStatus.msg"
  "msg/ArriveNotification.msg"
  "msg/StopNotification.msg"
  "msg/CmdAck.msg"
  "msg/HomeStatus.msg"
  "msg/AxisFault.msg"
  "msg/LimitEvent.msg"
  "msg/VacuumLoss.msg"
  "msg/UidAnnounce.msg"
  "msg/SegAssign.msg"
  "msg/SegConfirm.msg"
  "msg/ModuleStatus.msg"
  "msg/AdjustAck.msg"
  DEPENDENCIES std_msgs
)

ament_export_dependencies(rosidl_default_runtime)

# ============ 2. 安装 Python 节点 ============
# 按 scripts/ 实际文件清单安装（2026-12-11 修正）：
# 删除了早已不存在的 control.py / ros_control.py，补齐 V2 栈合并后新增的节点。
install(PROGRAMS
  scripts/axis_status_aggregator.py
  scripts/calculation_node.py
  scripts/control_node.py
  scripts/data_process_node.py
  scripts/feedback_node.py
  scripts/hardware_node.py
  scripts/kinematics_node.py
  scripts/module_confirme_node.py
  scripts/rotation_node.py
  scripts/sensor_average_calculator_node.py
  scripts/sensor_control_node.py
  scripts/softstop_node.py
  scripts/swing_node.py
  scripts/telescopic_node.py
  scripts/tuo_luo_yi.py
  scripts/rosbridge_gateway.py
  # ZLG USBCAN-II 的 python-can 兼容 Bus 封装（hardware_node CAN_INTERFACE=zlg 时
  # 用 sys.path.insert(dirname(__file__)) + from zlg_bus import ZLGBus 加载，
  # 因此必须与节点装在同一目录 lib/${PROJECT_NAME} 下）
  scripts/zlg_bus.py
  DESTINATION lib/${PROJECT_NAME}
)

# db_path.py：数据库路径唯一解析（被 9 个节点 import）。
# 必须与节点同目录才能 import，且它不是可执行程序，所以用 install(FILES)。
# 漏了这一行 → install 后所有节点 ImportError: No module named 'db_path'。
install(FILES scripts/db_path.py DESTINATION lib/${PROJECT_NAME})

# ============ 3. zlg_bus 专用：包内随附的 libusbcan.so（按架构分目录）============
# zlg_bus.py 会按 platform.machine() 自动在 <节点目录>/drivers/usbcan/<x64|x86|aarch64>/
# 下找 libusbcan.so，所以这里必须把这个目录整体装到 lib/${PROJECT_NAME}/drivers。
# 这样换机器不用再改任何绝对路径（可用环境变量 ZLG_LIBUSB_PATH 覆盖）。
install(DIRECTORY drivers/ DESTINATION lib/${PROJECT_NAME}/drivers)

# ============ 4. 配置文件 ============
# 注意：节点内部用 os.path.join(os.path.dirname(__file__), '../rob_arm.env') 找配置，
# 从 install/lib/robot_control_backend/ 往上一级就是 install/lib/，
# 所以 rob_arm.env 必须装在 lib 下，节点才能读到（这一行不能改成 share）。
install(FILES rob_arm.env DESTINATION lib)
# 同时留一份在 share 下，方便日后改成 ament_index 读取
install(FILES rob_arm.env DESTINATION share/${PROJECT_NAME})

# ============ 5. launch ============
install(FILES launch/ros_robot.launch.py
  DESTINATION share/${PROJECT_NAME}/launch)

ament_package()
