# 坐标的数据格式
std_msgs/Header header  # 标准头，用于时间同步和坐标系
uint16 module_id         # 0~14 = CAN SEG（目标模块）
uint16 device_id        # 0=整模块；21~25=指定机械臂
float64[] position      # 坐标数组，单位为mm
