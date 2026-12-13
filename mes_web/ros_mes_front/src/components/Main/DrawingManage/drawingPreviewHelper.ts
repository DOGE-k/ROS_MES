import type { DrawingPreview3D, DrawingPreviewArmItem, DrawingPreviewModuleItem } from '@/api/types';

export type ModuleSpec = DrawingPreview3D['module_spec'];
export type PreviewArm = Omit<DrawingPreviewArmItem, 'strategy'> & {
  strategy: DrawingPreviewArmItem['strategy'] | 'manual';
};
export type Pose = { j1_deg: number; j2_deg: number; j3_mm: number };

export function encodeModuleId(gridX: number, gridY: number) {
  return gridX * 16 + gridY;
}

export function decodeModuleId(moduleId: number) {
  return { grid_x: Math.floor(moduleId / 16), grid_y: moduleId % 16 };
}

function coordinate(value: unknown) {
  if (typeof value === 'string' && /^[1-8]$/.test(value.trim())) return Number(value);
  if (typeof value === 'number' && Number.isInteger(value) && value >= 1 && value <= 8) return value;
  throw new Error('列、行均需填写 1 至 8 的整数');
}

export function parseGridCoords(gridX: unknown, gridY: unknown, sizeX = 10, sizeY = 50) {
  const grid_x = coordinate(gridX);
  const grid_y = coordinate(gridY);
  const origin_cm: [number, number] = [(grid_x - 1) * sizeX, (grid_y - 1) * sizeY];
  return { grid_x, grid_y, module_id: encodeModuleId(grid_x, grid_y), origin_cm };
}

export function formatModuleLabel(moduleId: number, gridX: number, gridY: number) {
  return `模块 ${moduleId} (${gridX},${gridY})`;
}

export function groupArmsByModule(arms: PreviewArm[], modules: DrawingPreviewModuleItem[]) {
  return modules.map(module => ({
    ...module,
    label: formatModuleLabel(module.module_id, module.grid_x, module.grid_y),
    arms: arms.filter(a => a.module_id === module.module_id).sort((a, b) => a.arm_index - b.arm_index),
  }));
}

export function buildManualModule(
  gridX: unknown, gridY: unknown, existingModules: DrawingPreviewModuleItem[], spec: ModuleSpec,
) {
  const { size_x_cm: sx, size_y_cm: sy } = spec;
  const module = { ...parseGridCoords(gridX, gridY, sx, sy), point_count: 0 };
  if (existingModules.some(m => m.module_id === module.module_id)) {
    throw new Error(`${formatModuleLabel(module.module_id, module.grid_x, module.grid_y)} 已存在`);
  }
  const [x, y] = module.origin_cm;
  const arms = Array.from({ length: 5 }, (_, i): PreviewArm => ({
    module_id: module.module_id, arm_index: i + 1, unit_id: (i + 1) * 32,
    base_cm: [x + sx / 2, y + sy * (i + 0.5) / 5, 0], target_cm: null,
    strategy: 'manual', is_reachable: false, unreachable_reason: '',
    j1_deg: 0, j2_deg: 0, j3_mm: 0,
  }));
  return { module, arms };
}

export const ARM_ALIGN_DEG = -18.9;
export const J1_ZERO_AZIMUTH_DEG = -4.363;
export const RAD = Math.PI / 180;

export function rotationRadians(rotationDeg: number) {
  const adjusted = rotationDeg - J1_ZERO_AZIMUTH_DEG;
  return (((adjusted + 180) % 360 + 360) % 360 - 180) * RAD;
}

export function armKey(arm: PreviewArm) {
  return `M${arm.module_id}-${arm.arm_index}`;
}

export function initialPose(arm: PreviewArm): Pose {
  return { j1_deg: arm.j1_deg ?? 0, j2_deg: arm.j2_deg ?? 0, j3_mm: arm.j3_mm ?? 0 };
}
