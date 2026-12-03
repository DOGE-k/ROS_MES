# 指令/反馈的数据格式(压力传感器除外)
std_msgs/Header header  # 标准头，用于时间同步和坐标系
uint16 module_id         # 0~14 = CAN SEG
uint16 device_id        # 0=系统级；1~15=轴；21~25=机械臂（臂号=device_id-20）
int32[] position        # 模块确认：[100, seg(0~14), arm(1~5)]；人工校零使用 [device_id]
