import request from '@/utils/request';

export type CanStatusKind = 'connected' | 'failed' | 'ros_disconnected' | 'mock';

export interface CanStatusSnapshot {
  status: CanStatusKind;
  mode: 'real' | 'mock' | string;
  ros_connected: boolean;
  can_state: 'ok' | 'failed' | string | null;
  confirmed_by_event: boolean;
  message: string | null;
  detail: string | null;
  channel: string | number | null;
  timestamp: string | number | null;
  updated_at: number | null;
  connection_revision: number;
}

export interface CanStatusDisplayMeta {
  label: string;
  shortLabel: string;
  tone: 'success' | 'danger' | 'info' | 'primary';
  summary: string;
  sourceNote: string;
}

export function getCanStatusApi() {
  return request<any, { code: number; message: string; data: CanStatusSnapshot }>({
    url: '/control/can_status',
    method: 'get',
  });
}

export function getCanStatusToken(): string {
  try {
    return typeof localStorage !== 'undefined' ? (localStorage.getItem('token') || '').trim() : '';
  } catch {
    return '';
  }
}

export function getCanStatusWsUrl(token = getCanStatusToken()): string | null {
  const trimmed = token.trim();
  if (!trimmed) return null;
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}/api/control/can_status/ws?token=${encodeURIComponent(trimmed)}`;
}

export function formatCanStatusMeta(snapshot: CanStatusSnapshot | null): CanStatusDisplayMeta {
  if (!snapshot) {
    return {
      label: 'CAN 状态检测中',
      shortLabel: '检测中',
      tone: 'info',
      summary: '正在获取后端 CAN 与 rosbridge 连接状态…',
      sourceNote: '尚未获取到后端状态快照',
    };
  }

  switch (snapshot.status) {
    case 'mock':
      return {
        label: 'CAN 模拟模式',
        shortLabel: '模拟模式',
        tone: 'primary',
        summary: '当前运行于模拟模式，未连接真实 ROS 与 CAN 总线。',
        sourceNote: '由个人中心 → 调试设置切换为模拟模式',
      };
    case 'ros_disconnected':
      return {
        label: 'ROS 未连接',
        shortLabel: 'ROS 离线',
        tone: 'info',
        summary: '后端尚未连通 rosbridge，无法监测底层 CAN 总线状态。',
        sourceNote: '请确认 ROS 端与 rosbridge 已启动且地址配置正确',
      };
    case 'failed':
      return {
        label: 'CAN 连接失败',
        shortLabel: 'CAN 断开',
        tone: 'danger',
        summary:
          snapshot.message?.trim() ||
          'CAN 连接失败，请检查 USB 端口或更换一个端口进行重试。',
        sourceNote: snapshot.confirmed_by_event
          ? '已收到 ROS /hardware/can_fault 故障上报'
          : '检测到 CAN 状态异常',
      };
    case 'connected':
    default:
      return {
        label: 'CAN 已连接',
        shortLabel: 'CAN 正常',
        tone: 'success',
        summary: snapshot.confirmed_by_event
          ? snapshot.message?.trim() || 'CAN 总线已连接并运行正常。'
          : 'ROS 已连通，当前无 CAN 故障上报（默认正常）。',
        sourceNote: snapshot.confirmed_by_event
          ? '已收到 ROS CAN 正常/恢复事件确认'
          : 'ROS 已连通，暂未收到 CAN 故障或恢复事件（故障时 5 秒内自动上报）',
      };
  }
}

export function formatCanUpdatedTime(snapshot: CanStatusSnapshot | null): string {
  if (!snapshot) return '—';
  if (snapshot.timestamp !== null && snapshot.timestamp !== undefined && String(snapshot.timestamp).trim()) {
    return String(snapshot.timestamp).trim();
  }
  if (typeof snapshot.updated_at === 'number' && Number.isFinite(snapshot.updated_at)) {
    const date = new Date(snapshot.updated_at * 1000);
    const pad = (value: number) => String(value).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  }
  return '—';
}
