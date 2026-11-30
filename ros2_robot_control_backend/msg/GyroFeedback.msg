# GyroFeedback.msg —— V2 臂级 IMU 六轴反馈（device_id=36~40）
std_msgs/Header header
uint16 module_id         # 0~14 = CAN SEG
uint16 device_id        # IMU 36~40（臂号=device_id-35；总线 AXIS=device_id-15）

# 线性加速度 (单位: m/s^2，由 hardware_node 按标定系数从 int16 换算)
float32 accel_x
float32 accel_y
float32 accel_z

# 角速度 (单位: °/s，由 hardware_node 按标定系数从 int16 换算)
float32 gyro_x
float32 gyro_y
float32 gyro_z
