import request from '@/utils/request';

export type ConnectionMode = 'real' | 'mock';
export type PressureMode = 'off' | ConnectionMode;
export interface ConnectionSettings {
  revision: number;
  ros_mode: ConnectionMode;
  pressure_mode: PressureMode;
  drawing_mode: ConnectionMode | 'skip';
  emergency_mode: ConnectionMode;
  finetuning_preflight_enabled: boolean;
  ros_url: string;
  drawing_ros_url: string;
  emergency_ros_url: string;
  pointcloud_url: string;
}

export const getConnectionSettings = () => request<any, { data: ConnectionSettings }>({ url: '/control/debug-settings', method: 'get' });
export const changeConnectionSettings = (expected_revision: number, changes: Partial<ConnectionSettings>) =>
  request<any, { data: ConnectionSettings }>({ url: '/control/debug-settings', method: 'patch', data: { expected_revision, changes } });
