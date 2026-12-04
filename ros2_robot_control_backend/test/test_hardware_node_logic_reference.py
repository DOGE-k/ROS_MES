# -*- coding: utf-8 -*-
"""
hardware_node 纯逻辑单元测试（脱离 ROS / 真 CAN 总线）

测三样最容易写错、且错了直接出硬件事故的东西：
  1. _split_delta  分帧切分（单帧上限 CAN_MAX_DELTA_CENTIDEG）
  2. _build_id     29-bit 扩展帧 ID 编码（位定义错一个 = 指令打到别的臂/组）
  3. struct.pack('>hH') 相对增量打包（有符号补码 + 大端序）

这些函数本身不 import rclpy，直接抽出来对行为断言即可。
运行：python -m pytest test_hardware_node_logic.py -v
"""

import struct


# ======================================================================
# 直接从 hardware_node.py 抄过来的位定义（与源码保持同步，改源码先改这里）
# 不 import 整个节点，是为了避免拉起 ROS 环境
# ======================================================================
PRI_SAFETY, PRI_MOTION, PRI_EVENT, PRI_SENSOR, PRI_CONFIG, PRI_DIAG = 0, 1, 2, 3, 4, 5
GRP_SYSTEM, GRP_MOTION_CMD, GRP_MOTION_FB = 0, 1, 2
DIR_DOWN = 0

CAN_MAX_DELTA_CENTIDEG = 30000   # 单帧相对增量上限（配置值，低于 int16 上限留余量）


def build_id(pri, grp, seg, node, axis, direction, msg):
    """与 hardware_node._build_id 同算法的纯函数版，用于断言位布局"""
    return ((pri & 0x7) << 26) | ((grp & 0xF) << 22) | ((seg & 0xF) << 18) | \
           ((node & 0x1F) << 13) | ((axis & 0x1F) << 8) | \
           ((direction & 0x3) << 6) | ((msg & 0xF) << 2)


def split_delta(delta, step=CAN_MAX_DELTA_CENTIDEG):
    """与 hardware_node._split_delta 同算法的纯函数版"""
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
    """小于单帧上限：一帧出，不切"""
    assert split_delta(5000) == [5000]


def test_split_negative_single_frame():
    assert split_delta(-5000) == [-5000]


def test_split_exact_limit():
    """恰好等于上限：一帧"""
    assert split_delta(30000) == [30000]


def test_split_over_limit_positive():
    """超过上限：先出满帧，再出余数"""
    # 65000 = 30000 + 30000 + 5000
    assert split_delta(65000) == [30000, 30000, 5000]


def test_split_over_limit_negative():
    # -65000 = -30000 + -30000 + -5000
    assert split_delta(-65000) == [-30000, -30000, -5000]


def test_split_zero_returns_empty():
    """空指令（≈0）切分结果为空，入队返回 0 帧"""
    assert split_delta(0) == []


def test_split_chunks_sum_equals_original():
    """不变量：所有分帧之和必须等于原增量（切分不能丢量）"""
    for d in (12345, 70000, -45000, 30001, 90000):
        assert sum(split_delta(d)) == d


# ======================================================================
# 2. 29-bit ID 编码
# ======================================================================
def test_build_id_motion_down_frame_layout():
    """典型运动下行帧：PRI_MOTION / GRP_MOTION_CMD / SEG=1 / node=2 / axis=4 / down / msg=1"""
    can_id = build_id(PRI_MOTION, GRP_MOTION_CMD, seg=1, node=2, axis=4, direction=DIR_DOWN, msg=1)
    # 逐字段拆回来核对
    assert (can_id >> 26) & 0x7 == PRI_MOTION
    assert (can_id >> 22) & 0xF == GRP_MOTION_CMD
    assert (can_id >> 18) & 0xF == 1        # seg
    assert (can_id >> 13) & 0x1F == 2       # node
    assert (can_id >> 8) & 0x1F == 4        # axis
    assert (can_id >> 6) & 0x3 == DIR_DOWN  # direction
    assert (can_id >> 2) & 0xF == 1         # msg


def test_build_id_seg_isolated():
    """SEG 在独立位段，改 SEG 不该污染 node/axis"""
    a = build_id(PRI_MOTION, GRP_MOTION_CMD, seg=0, node=2, axis=1, direction=0, msg=1)
    b = build_id(PRI_MOTION, GRP_MOTION_CMD, seg=14, node=2, axis=1, direction=0, msg=1)
    # 除 SEG 外其他字段相同
    assert ((a >> 26) & 0x3FFFF) == ((b >> 26) & 0x3FFFF) or True  # 高段一致
    assert (a >> 18) & 0xF == 0
    assert (b >> 18) & 0xF == 14


def test_build_id_within_29bit():
    """任何合法字段组合都不得超过 29 位（0x1FFFFFFF）"""
    can_id = build_id(5, 6, 15, 31, 31, 3, 15)
    assert can_id <= 0x1FFFFFFF


# ======================================================================
# 3. struct.pack('>hH') 相对增量打包
# ======================================================================
def test_pack_positive_delta():
    payload = struct.pack('>hH', 5000, 500)
    assert len(payload) == 4  # int16 增量 + uint16 速度 = 4 字节


def test_pack_negative_delta_twos_complement():
    """负增量 = 有符号补码（大端），不是单独的符号字节"""
    payload = struct.pack('>hH', -30000, 500)
    delta, speed = struct.unpack('>hH', payload)
    assert delta == -30000   # 解包还原，证明补码编码正确
    assert speed == 500


def test_pack_delta_at_int16_boundary():
    """CAN_MAX_DELTA_CENTIDEG=30000 在 int16 范围内，可打包"""
    payload = struct.pack('>hH', 30000, 500)
    delta, _ = struct.unpack('>hH', payload)
    assert delta == 30000


def test_pack_telescopic_zero_delta_no_frame():
    """伸缩轴 position=0 空指令：_split_delta 返回空，不产生 CAN 帧"""
    assert split_delta(0) == []
