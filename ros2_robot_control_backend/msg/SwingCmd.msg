# 摆动轴的数据格式
std_msgs/Header header  # 标准头，用于时间同步和坐标系
uint16 module_id         # 0~14 = CAN SEG
uint16 device_id        # V2 摆动轴 J2：AXIS=2,5,8,11,14（device_id 即轴号）
float64[] position      # V2: 摆动相对增量角度，单位：度（轴节点累加后按 SWING_MIN_ANGLE~MAX_SWING_ANGLE 检查，超限丢弃）
uint64 request_id       # 应用层回执ID：>0 时 control_node 收到微调后回 /control/adjust_ack；0=不要求回执（图纸逆解等默认0）
