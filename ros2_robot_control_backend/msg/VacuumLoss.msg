# VacuumLoss.msg —— V2 吸盘失压事件（高优先级 PRI=0）
std_msgs/Header header      # 标准头
uint16 module_id             # 0~14 = CAN SEG
uint16 device_id            # 压力传感器 31~35（臂号=device_id-30）
int32 pressure_raw          # 失压时压力原始值
uint16 loss_threshold       # 失压判定阈值
