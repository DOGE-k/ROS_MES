// 本地会话快照中的展示账本。模块下的工程臂编号可重复。
import type { ControlSessionBinding } from './session';

export interface AxisTuningTotals {
  schemaVersion?: 2;
  generation: string;
  origins: Array<number | null>;
  sent: Record<string, number>;
  excludedBatchIds?: string[];
}

export const tuningTotalsKey = (moduleId: number, seg: number | null, unitId: number) => `${moduleId}:${seg}:${unitId}`;

export function legacyTuningTotals(
  snapshot: { initConfig?: { deviceId?: number }; confirmedSeg?: number; tuningTotals?: Record<string, AxisTuningTotals> } | null,
  binding: ControlSessionBinding,
  unitId: number,
  singleModule: boolean,
): AxisTuningTotals | undefined {
  const deviceId = snapshot?.initConfig?.deviceId;
  if (deviceId == null ? !singleModule : Number(deviceId) !== Number(binding.device_id ?? binding.module_id)) return;
  if (snapshot?.confirmedSeg != null && Number(snapshot.confirmedSeg) !== Number(binding.seg)) return;
  return snapshot?.tuningTotals?.[unitId];
}

export const newTuningTotals = (generation: string): AxisTuningTotals => ({
  schemaVersion: 2, generation, origins: [null, null, null], sent: {},
});

export function resetDrawingTuningTotals(generation: string, previous?: AxisTuningTotals, batches: string[] = []): AxisTuningTotals {
  const exclusions = Array.isArray(previous?.excludedBatchIds)
    ? previous.excludedBatchIds.filter(id => typeof id === 'string') : [];
  const counted = Object.keys(previous?.sent ?? {}).map(key => key.slice(0, key.lastIndexOf(':')));
  return { ...newTuningTotals(generation), excludedBatchIds: [...new Set([...exclusions, ...counted, ...batches])] };
}
