# LimitEvent.msg —— V2 限位事件
std_msgs/Header header      # 标准头
uint16 module_id             # 0~14 = CAN SEG
uint16 device_id            # 轴号 1~15（对应 CAN AXIS）
uint8 limit_type            # 1=上限位 2=下限位
uint8 output_level          # 触发时输出档位
