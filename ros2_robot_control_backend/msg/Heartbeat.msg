# Heartbeat.msg —— V2 CAN 节点心跳（DLC=8，节点级报文 AXIS=0）
std_msgs/Header header      # 标准头
uint16 module_id             # 0~14 = CAN SEG
uint16 device_id            # 节点级消息恒为 0
uint8 node                  # CAN NODE：0=广播，1=主控，2~21=驱动
uint8 state                 # 0=BOOT 1=IDLE 2=RUN 3=FAULT
uint32 run_axis_mask        # 运行轴掩码（bit0..bit14 对应轴1~轴15）
uint32 base_valid_mask      # 基准有效掩码（bit0..bit14 对应轴1~轴15）
