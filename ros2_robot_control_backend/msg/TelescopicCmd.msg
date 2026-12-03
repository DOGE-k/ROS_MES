# 伸长轴的数据格式
std_msgs/Header header  # 标准头，用于时间同步和坐标系
uint16 module_id         # 0~14 = CAN SEG
uint16 device_id        # V2 伸缩轴 J3：AXIS=3,6,9,12,15（device_id 即轴号）
float64[] position      # 伸缩相对增量，单位：mm（限位 -10~20mm，正方向向上）
                        # 反馈话题中本字段为实测长度，单位：mm（CAN 字段为 0.01mm，由 hardware_node 换算，feedback_node 原样转发）
uint64 request_id       # 应用层回执ID：>0 时 control_node 收到微调后回 /control/adjust_ack；0=不要求回执（图纸逆解等默认0）
