/**
 * V2.1 device_id 编码助手 —— 全前端唯一的 device_id 编码出处
 *
 * 编码规则来源：《ROS_MES_前后端ROS接口清单_三轴版 V2.1》（2026-10-24，ROS 端三轴化）
 *   0           系统级指令（急停/解除/模块停）
 *   1~15  轴级  3轴ID布局 × 5臂：每臂 关节1=旋转 / 关节2=摆动 / 关节3=伸缩
 *         臂1: 1/2/3   臂2: 4/5/6   臂3: 7/8/9   臂4: 10/11/12   臂5: 13/14/15
 *   21~25 ROS2 Arm_id（旧版压力、IMU 共用此段），31~35 ROS2 瞬时压力和失压事件
 */

export const AXES_PER_ARM = 3;
export const ARM_LEVEL_BASE = 20;

export type AxisParameterName = "rotation" | "swing" | "telescopic";

/** 关节1/2/3 在臂内的偏移（旋转 / 摆动 / 伸缩） */
const AXIS_OFFSETS: Record<AxisParameterName, number> = {
  rotation: 1,
  swing: 2,
  telescopic: 3,
};

/** 只接受登记的 SEG 或路由里的十进制编号，空值不能隐式变成模块 0。 */
export function parseSeg(value: unknown): number | null {
  const id = typeof value === 'string' && /^\d+$/.test(value) ? Number(value) : value;
  return typeof id === 'number' && Number.isInteger(id) && id >= 0 && id <= 14 ? id : null;
}

/** V2 Arm_id 为 21~25，兼容旧 Unit_ID 与臂序号。无法定位时不猜一号臂。 */
export function armIndexFromUnitId(unitId: number): number {
  if (!Number.isInteger(unitId)) return 0;
  if (unitId >= 21 && unitId <= 25) return unitId - 20;
  if (unitId >= 1 && unitId <= 5) return unitId;
  return unitId > 0 && unitId <= 160 && unitId % 32 === 0 ? unitId / 32 : 0;
}

/** /unit/by_device 返回 V2 行主键 Unit_id 和臂号 Arm_id，二者不能互换。 */
export function controlUnits(rows: any[], seg: number) {
  return rows.flatMap(item => {
    if (!item || typeof item !== 'object' || item.Del_flag || item.del_flag) return [];
    if ('Module_id' in item && parseSeg(item.Module_id) !== seg) return [];
    const arm = 'Arm_id' in item ? item.Arm_id : item.Unit_ID;
    if ('Arm_id' in item && !(arm >= 21 && arm <= 25)) return [];
    if (!armIndexFromUnitId(arm)) return [];
    return [{ ...item, id: item.Unit_id ?? item.id, Unit_ID: arm }];
  });
}

/** 某臂某轴的 ROS device_id，如 armIndex=3、rotation → 7 */
export function axisDeviceId(armIndex: number, parameter: AxisParameterName): number {
  return (armIndex - 1) * AXES_PER_ARM + AXIS_OFFSETS[parameter];
}

/** 臂级编号，供 IMU 和旧协议压力使用。ROS2 压力另用 31～35。 */
export function armLevelDeviceId(armIndex: number): number {
  return ARM_LEVEL_BASE + armIndex;
}

// 设备管理只在读取边界兼容旧键。Unit_id 和 Sensor_id 始终是行主键。
export function unitFields(row: Record<string, unknown>) {
  const id = row.Unit_id ?? row.id;
  const arm = row.Arm_id ?? row.Unit_ID;
  const seg = parseSeg(row.Module_id ?? row.Module_ID ?? row.Device_ID);
  if (typeof id !== 'number' || !Number.isInteger(id) || id <= 0 ||
      typeof arm !== 'number' || !Number.isInteger(arm) || arm < 21 || arm > 25 || seg === null) {
    throw new Error('机械臂编号或所属模块未知');
  }
  return {
    ...row, id, Unit_ID: arm, Device_ID: seg,
    UnitDescript: row.Unit_descript ?? row.UnitDescript,
    creater_id: row.Creator_id ?? row.creater_id,
    Createtime: row.Create_time ?? row.Createtime,
  };
}

export function sensorFields(row: Record<string, unknown>) {
  return {
    ...row, id: row.Sensor_id ?? row.id, Unit_ID: row.Arm_id ?? row.Unit_ID,
    Device_ID: parseSeg(row.Module_id ?? row.Module_ID ?? row.Device_ID),
    sensor_ID: row.Device_id ?? row.sensor_ID,
    sensordescript: row.Sensor_descript ?? row.sensordescript,
    IsRead: row.Is_read ?? row.IsRead,
    creater_id: row.Creator_id ?? row.creater_id,
    Createtime: row.Create_time ?? row.Createtime,
  };
}

/** 仅旧协议的 Unit_ID=32/64/… 用臂级 21~25；V2 瞬时压力帧一律用 31~35。 */
export function pressureFeedbackDeviceId(unitId: number): number | null {
  const arm = armIndexFromUnitId(unitId);
  if (!arm) return null;
  return unitId === arm * 32 ? armLevelDeviceId(arm) : 30 + arm;
}

/** V2 只认当前模块、臂下登记的协议编号。旧版按单元查询的响应可能省略归属字段。 */
export function registeredPressureId(rows: unknown[], moduleId: number, unitId: number): number | null {
  const arm = armIndexFromUnitId(unitId);
  if (!arm || parseSeg(moduleId) === null) return null;
  const expected = unitId === arm * 32 ? unitId + 17 : pressureFeedbackDeviceId(unitId);
  for (const value of rows) {
    if (!value || typeof value !== 'object') continue;
    const row = value as Record<string, unknown>;
    if (row.Del_flag || row.del_flag) continue;
    const sensor = sensorFields(row);
    if (sensor.sensor_ID !== expected) continue;
    const v2 = 'Device_id' in row;
    if ((v2 || 'Module_ID' in row || 'Module_id' in row || 'Device_ID' in row) && sensor.Device_ID !== moduleId) continue;
    if ((v2 || 'Arm_id' in row || 'Unit_ID' in row) && sensor.Unit_ID !== unitId) continue;
    if ((v2 || 'Unit_address' in row) && row.Unit_address !== 0) continue;
    return expected;
  }
  return null;
}

export function gridAddress(x: number, y: number) {
  return [x, y].every(n => Number.isInteger(n) && n >= 1 && n <= 15) ? (x << 4) | y : null;
}

export function gridCoords(value: unknown) {
  const addr = typeof value === 'string' && /^\d+$/.test(value) ? Number(value) : value;
  if (typeof addr !== 'number' || gridAddress(addr >> 4, addr & 15) !== addr) return null;
  return { x: addr >> 4, y: addr & 15 };
}
