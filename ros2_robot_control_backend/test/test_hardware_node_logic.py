# -*- coding: utf-8 -*-
"""
hardware_node 纯逻辑单元测试【骨架版 · 新人自填】

★ 这是给新人练手的：函数体里的断言都留空了（标了 TODO）。
★ 你的任务：读懂每个 TODO 上面的【判据】，写出 assert 语句把它填满。
★ 写完跑：python -m pytest test_hardware_node_logic.py -v —— 全绿才算掌握。
★ 写完想对照：看同目录 test_hardware_node_logic_reference.py（参考答案）。

测三样最容易写错、且错了直接出硬件事故的东西：
  1. _split_delta  分帧切分（单帧上限 CAN_MAX_DELTA_CENTIDEG）
  2. _build_id     29-bit 扩展帧 ID 编码（位定义错一个 = 指令打到别的臂/组）
  3. struct.pack('>hH') 相对增量打包（有符号补码 + 大端序）

这些函数不 import rclpy，脱离 ROS / 真 CAN 总线也能测。
"""

import struct


# ======================================================================
# 位定义与纯函数（已给出，不用改；与 hardware_node.py 保持同步）
# 改源码前先改这里
# ======================================================================
PRI_SAFETY, PRI_MOTION, PRI_EVENT, PRI_SENSOR, PRI_CONFIG, PRI_DIAG = 0, 1, 2, 3, 4, 5
GRP_SYSTEM, GRP_MOTION_CMD, GRP_MOTION_FB = 0, 1, 2
DIR_DOWN = 0

CAN_MAX_DELTA_CENTIDEG = 30000   # 单帧相对增量上限（配置值，低于 int16 上限留余量）


def build_id(pri, grp, seg, node, axis, direction, msg):
    """与 hardware_node._build_id 同算法。位布局：
       pri[26:28] grp[22:26] seg[18:22] node[13:18] axis[8:13] dir[6:8] msg[2:6]"""
    return ((pri & 0x7) << 26) | ((grp & 0xF) << 22) | ((seg & 0xF) << 18) | \
           ((node & 0x1F) << 13) | ((axis & 0x1F) << 8) | \
           ((direction & 0x3) << 6) | ((msg & 0xF) << 2)


def split_delta(delta, step=CAN_MAX_DELTA_CENTIDEG):
    """与 hardware_node._split_delta 同算法：超上限切满帧 + 余数"""
    chunks = []
    while abs(delta) > step:
        chunks.append(step if delta > 0 else -step)
        delta -= step if delta > 0 else -step
    if delta != 0:
        chunks.append(delta)
    return chunks


# ======================================================================
# 1. 分帧切分
# ======================================================================
def test_split_small_delta_single_frame():
    """【判据】小于单帧上限的增量：只产生 1 帧，值不变。"""
    # TODO: 断言 split_delta(5000) 只有一帧 == 5000
    raise NotImplementedError("TODO: 填断言")


def test_split_negative_single_frame():
    """【判据】负的小增量：单帧，带负号。"""
    # TODO: 断言 split_delta(-5000) == [-5000]
    raise NotImplementedError("TODO: 填断言")


def test_split_exact_limit():
    """【判据】恰好等于上限（30000）：不切，单帧。"""
    # TODO: 断言 split_delta(30000) == [30000]
    raise NotImplementedError("TODO: 填断言")


def test_split_over_limit_positive():
    """【判据】65000 = 30000 + 30000 + 5000，先满帧后余数。"""
    # TODO: 断言 split_delta(65000) == [30000, 30000, 5000]
    raise NotImplementedError("TODO: 填断言")


def test_split_over_limit_negative():
    """【判据】负的超限：-65000 = -30000 + -30000 + -5000。"""
    # TODO: 断言 split_delta(-65000) == [-30000, -30000, -5000]
    raise NotImplementedError("TODO: 填断言")


def test_split_zero_returns_empty():
    """【判据】0 增量（空指令）：切分结果为空列表，不产 CAN 帧。"""
    # TODO: 断言 split_delta(0) == []
    raise NotImplementedError("TODO: 填断言")


def test_split_chunks_sum_equals_original():
    """【判据·不变量】任意增量切分后，所有帧之和必须等于原增量（切分不能丢量）。
       用 for 循环对 (12345, 70000, -45000, 30001, 90000) 逐个断言 sum(split_delta(d)) == d。"""
    # TODO: for d in (...): assert sum(split_delta(d)) == d
    raise NotImplementedError("TODO: 填断言")


# ======================================================================
# 2. 29-bit ID 编码
# ======================================================================
def test_build_id_motion_down_frame_layout():
    """【判据】构造运动下行帧：PRI_MOTION / GRP_MOTION_CMD / seg=1 / node=2 / axis=4 / down / msg=1，
       再把 can_id 按位拆回，逐字段断言等于传入值。位偏移见 build_id 注释。"""
    can_id = build_id(PRI_MOTION, GRP_MOTION_CMD, seg=1, node=2, axis=4, direction=DIR_DOWN, msg=1)
    # TODO: 逐字段拆回断言，例如 assert (can_id >> 26) & 0x7 == PRI_MOTION ……共 7 个字段
    raise NotImplementedError("TODO: 填断言")


def test_build_id_seg_isolated():
    """【判据】SEG 在独立位段：改 seg（0→14）不该污染 node/axis。
       构造 seg=0 与 seg=14 两个 can_id，断言它们的 seg 段分别是 0 和 14，其余字段相同。"""
    a = build_id(PRI_MOTION, GRP_MOTION_CMD, seg=0, node=2, axis=1, direction=0, msg=1)
    b = build_id(PRI_MOTION, GRP_MOTION_CMD, seg=14, node=2, axis=1, direction=0, msg=1)
    # TODO: 断言 (a>>18)&0xF==0 且 (b>>18)&0xF==14
    raise NotImplementedError("TODO: 填断言")


def test_build_id_within_29bit():
    """【判据】字段全取最大值（5,6,15,31,31,3,15）时，can_id 不得超过 29 位上限 0x1FFFFFFF。"""
    can_id = build_id(5, 6, 15, 31, 31, 3, 15)
    # TODO: 断言 can_id <= 0x1FFFFFFF
    raise NotImplementedError("TODO: 填断言")


# ======================================================================
# 3. struct.pack('>hH') 相对增量打包
# ======================================================================
def test_pack_positive_delta():
    """【判据】pack('>hH', 5000, 500) 出来是 4 字节（int16 增量 + uint16 速度）。"""
    payload = struct.pack('>hH', 5000, 500)
    # TODO: 断言 len(payload) == 4
    raise NotImplementedError("TODO: 填断言")


def test_pack_negative_delta_twos_complement():
    """【判据】负增量用有符号补码（>h）：pack 后再 unpack('>hH') 能还原成 -30000 和 500。"""
    payload = struct.pack('>hH', -30000, 500)
    delta, speed = struct.unpack('>hH', payload)
    # TODO: 断言 delta == -30000 且 speed == 500
    raise NotImplementedError("TODO: 填断言")


def test_pack_delta_at_int16_boundary():
    """【判据】CAN_MAX_DELTA_CENTIDEG=30000 在 int16 范围内，可打包且解包还原。"""
    payload = struct.pack('>hH', 30000, 500)
    delta, _ = struct.unpack('>hH', payload)
    # TODO: 断言 delta == 30000
    raise NotImplementedError("TODO: 填断言")


def test_pack_telescopic_zero_delta_no_frame():
    """【判据】伸缩轴 position=0 空指令：split_delta(0) 返回空，不产生 CAN 帧。"""
    # TODO: 断言 split_delta(0) == []
    raise NotImplementedError("TODO: 填断言")
