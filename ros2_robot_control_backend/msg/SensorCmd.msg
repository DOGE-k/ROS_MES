# 压力传感器的数据格式
std_msgs/Header header  # 标准头，用于时间同步和坐标系
uint16 module_id         # 0~14 = CAN SEG
uint16 device_id        # 压力传感器 31~35（臂号=device_id-30）
uint8 id                # 用于自增，防止重复
float64[] position      # 压力传感器数据，单位：N
