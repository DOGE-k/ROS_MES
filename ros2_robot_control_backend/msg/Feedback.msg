# 反馈的数据格式（压力传感器除外）
std_msgs/Header header  # 标准头，用于时间同步和坐标系
uint16 module_id         # 0~14 = CAN SEG
uint16 device_id        # 轴号 1~15；压力传感器使用 SensorCmd
float64[] position      # V2: 上报的绝对角度（0.01° 换算后的度），不再使用编码器计数
