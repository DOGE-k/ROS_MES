import type { ApiResponse, DrawingPreview3D, DrawingPreviewArmItem, DrawingPreviewModuleItem } from '@/api/types';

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

export function inferGridBaseOrigin(
  existingModules: Pick<DrawingPreviewModuleItem, 'grid_x' | 'grid_y' | 'origin_cm'>[],
  sizeX = 10,
  sizeY = 50,
): [number, number] {
  const anchor = existingModules.find(
    m => Array.isArray(m.origin_cm)
      && m.origin_cm.length === 2
      && Number.isFinite(m.origin_cm[0])
      && Number.isFinite(m.origin_cm[1])
      && Number.isFinite(m.grid_x)
      && Number.isFinite(m.grid_y),
  );
  if (!anchor) return [0, 0];
  return [
    Number((anchor.origin_cm[0] - (anchor.grid_x - 1) * sizeX).toFixed(6)),
    Number((anchor.origin_cm[1] - (anchor.grid_y - 1) * sizeY).toFixed(6)),
  ];
}

export function parseGridCoords(
  gridX: unknown,
  gridY: unknown,
  sizeX = 10,
  sizeY = 50,
  baseOrigin: [number, number] = [0, 0],
) {
  const grid_x = coordinate(gridX);
  const grid_y = coordinate(gridY);
  const origin_cm: [number, number] = [
    Number((baseOrigin[0] + (grid_x - 1) * sizeX).toFixed(6)),
    Number((baseOrigin[1] + (grid_y - 1) * sizeY).toFixed(6)),
  ];
  return { grid_x, grid_y, module_id: encodeModuleId(grid_x, grid_y), origin_cm };
}

export function formatModuleLabel(moduleId: number, gridX: number, gridY: number) {
  return `模块 ${moduleId} (${gridX},${gridY})`;
}

// 预览 arm_index 1~5 对应 ROS2 硬件臂号 21~25 的顺序（仅用于语义提示，不下发控制）。
export function ros2ArmNumber(armIndex: number) {
  return 20 + armIndex;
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
  const baseOrigin = inferGridBaseOrigin(existingModules, sx, sy);
  const module = { ...parseGridCoords(gridX, gridY, sx, sy, baseOrigin), point_count: 0 };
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

// 用逻辑网格 module_id + arm_index 组合作为唯一键；unit_id (32/64/96/128/160) 每格重复，不作键使用。
export function armKey(arm: Pick<PreviewArm, 'module_id' | 'arm_index'>) {
  return `M${arm.module_id}-${arm.arm_index}`;
}

export function armTooltip(arm: PreviewArm) {
  const base = `${armKey(arm)}（逻辑格 ${arm.module_id} · 对应 ROS2 臂 ${ros2ArmNumber(arm.arm_index)}）`;
  return arm.unreachable_reason ? `${base}：${arm.unreachable_reason}` : base;
}

export function initialPose(arm: PreviewArm): Pose {
  return { j1_deg: arm.j1_deg ?? 0, j2_deg: arm.j2_deg ?? 0, j3_mm: arm.j3_mm ?? 0 };
}

export function validatePreviewResponse(
  response: ApiResponse<DrawingPreview3D> | null | undefined,
  expectedDrawingId: number,
): DrawingPreview3D {
  const data = response?.data;
  const spec = data?.module_spec;
  const hasValidSpec = Boolean(
    spec
    && Number.isFinite(spec.size_x_cm) && spec.size_x_cm > 0
    && Number.isFinite(spec.size_y_cm) && spec.size_y_cm > 0
    && Number.isFinite(spec.arm_tip_zero_cm) && spec.arm_tip_zero_cm > 0
    && Number.isFinite(spec.swing_max_deg) && spec.swing_max_deg > 0
    && Number.isFinite(spec.telescopic_min_mm) && Number.isFinite(spec.telescopic_max_mm)
    && spec.telescopic_min_mm < spec.telescopic_max_mm,
  );
  const hasValidBbox = Boolean(
    data?.bbox && Array.isArray(data.bbox.min) && data.bbox.min.length === 3
    && Array.isArray(data.bbox.max) && data.bbox.max.length === 3,
  );
  if (
    response?.code !== 200
    || !data
    || data.is_simulated_preview !== true
    || data.drawing_id !== expectedDrawingId
    || !hasValidSpec
    || !hasValidBbox
    || !Array.isArray(data.points)
    || !Array.isArray(data.modules)
    || !Array.isArray(data.arms)
  ) {
    throw new Error('未取得当前图纸的离线预览数据');
  }
  return data;
}

function formatDetailItem(item: unknown): string {
  if (typeof item === 'string') return item.trim();
  if (item && typeof item === 'object') {
    const record = item as { loc?: unknown; msg?: unknown; message?: unknown };
    const msg = typeof record.msg === 'string'
      ? record.msg.trim()
      : typeof record.message === 'string'
        ? record.message.trim()
        : '';
    const loc = Array.isArray(record.loc)
      ? record.loc.filter(part => typeof part === 'string' || typeof part === 'number').join('.')
      : '';
    if (loc && msg) return `${loc}: ${msg}`;
    if (msg) return msg;
  }
  return '';
}

export function isPreviewRequestCanceled(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const record = err as { code?: unknown; name?: unknown };
  return (
    record.code === 'ERR_CANCELED'
    || record.name === 'CanceledError'
    || record.name === 'AbortError'
  );
}

export function formatPreviewError(err: unknown): string {
  const anyErr = err as {
    response?: { data?: { detail?: unknown; message?: unknown } };
    message?: unknown;
  } | null | undefined;
  const detail = anyErr?.response?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) {
    return detail.trim();
  }
  if (Array.isArray(detail)) {
    const parts = detail.map(formatDetailItem).filter(Boolean);
    if (parts.length) return `请求参数校验失败：${parts.join('；')}`;
    return '请求参数校验失败，请检查图纸编号或文件格式';
  }
  if (detail && typeof detail === 'object') {
    const formatted = formatDetailItem(detail);
    if (formatted) return formatted;
  }
  const respMessage = anyErr?.response?.data?.message;
  if (typeof respMessage === 'string' && respMessage.trim()) {
    return respMessage.trim();
  }
  const message = typeof anyErr?.message === 'string' ? anyErr.message.trim() : '';
  if (message.includes('WebGL')) {
    return '无法创建 3D 视图，请检查浏览器的 WebGL 2 与硬件加速设置';
  }
  return message || '加载失败，请重试';
}
