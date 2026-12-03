# StopNotification.msg —— V2 CAN 停止通知事件
std_msgs/Header header      # 标准头
uint16 module_id             # 0~14 = CAN SEG
uint16 device_id            # 轴号 1~15（对应 CAN AXIS）
uint8 stop_reason           # 1=到位 2=急停 3=指令停止 4=限位 5=故障 6=看门狗
uint8 output_level          # 停止瞬间输出档位
