"""图纸管理页的离线预演。仅接收已解析的 JSON 和参数，所有计算使用完整点云。"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

    from app.core.config import Settings


class PreviewDependencyError(RuntimeError):
    """只有预览计算需要 NumPy，缺包不影响其他接口。"""


def _numpy():
    try:
        import numpy as np
    except ModuleNotFoundError as exc:
        if exc.name != "numpy":
            raise
        raise PreviewDependencyError(
            "图纸 3D 预览缺少 NumPy，请在后端环境执行 pip install -r requirements.txt"
        ) from exc
    return np


class DrawingPreviewError(ValueError):
    """可直接展示给用户的图纸校验错误。"""


def parse_drawing_points_cm(payload: object) -> np.ndarray:
    np = _numpy()
    unit = "mm"
    points = payload
    if isinstance(payload, dict):
        if "虚拟部件列表" in payload:
            parts = payload["虚拟部件列表"]
            if not isinstance(parts, list):
                raise DrawingPreviewError("图纸的虚拟部件列表格式不正确")
            points = []
            for part in parts:
                if not isinstance(part, dict) or not isinstance(part.get("坐标列表"), list):
                    raise DrawingPreviewError("虚拟部件缺少有效坐标列表")
                for point in part["坐标列表"]:
                    if not isinstance(point, dict):
                        raise DrawingPreviewError("图纸坐标格式不正确")
                    points.append([point.get(f"全局{axis}(mm)") for axis in "XYZ"])
        else:
            points = payload.get("points")
            unit = payload.get("unit", "mm")
    if unit not in ("cm", "mm"):
        raise DrawingPreviewError("图纸坐标单位仅支持 mm 或 cm")
    if not isinstance(points, list) or not points:
        raise DrawingPreviewError("图纸没有可预览的坐标点")
    for row in points:
        if not isinstance(row, list) or len(row) != 3:
            raise DrawingPreviewError("点云必须为 N×3 坐标数组")
        if any(type(value) not in (float, int) for value in row):
            raise DrawingPreviewError("坐标必须包含 X、Y、Z 三个有限数值")
    try:
        result = np.asarray(points, dtype=np.float64)
    except OverflowError as exc:
        raise DrawingPreviewError("坐标超出计算范围") from exc
    if not np.isfinite(result).all():
        raise DrawingPreviewError("坐标不能包含 NaN 或无穷值")
    if unit == "mm":
        result /= 10.0
    return result


def align_max_face_down(points: np.ndarray) -> np.ndarray:
    np = _numpy()
    if len(points) < 3:
        return points
    center = points.mean(axis=0)
    centered = points - center
    _, axes = np.linalg.eigh(np.cov(centered.T))
    short, mid, long = axes.T
    if short[2] > 0:
        short = -short
    rotation = np.array([mid, long, -short])
    if np.linalg.det(rotation) < 0:
        rotation[1] *= -1
    return centered @ rotation.T + center


def move_to_origin(points: np.ndarray, config: Settings) -> np.ndarray:
    # data_process_node.move_to_origin 分轴判断，阈值与模块尺寸不同。
    low, high = points.min(axis=0), points.max(axis=0)
    moved = points.copy()
    for axis, size, limit in ((0, config.PREVIEW_MODULE_SIZE_X_CM, 15.0),
                              (1, config.PREVIEW_MODULE_SIZE_Y_CM, 35.0)):
        if high[axis] - low[axis] <= limit:
            moved[:, axis] += size / 2 - (low[axis] + high[axis]) / 2
        else:
            moved[:, axis] -= low[axis]
    moved[:, 2] += config.PREVIEW_ARM_TIP_ZERO_CM + config.PREVIEW_WORKPIECE_CLEARANCE_CM - low[2]
    return moved


def solve_3dof(local: np.ndarray, config: Settings) -> tuple[float, float, float]:
    dx, dy, dz = local
    dxy = math.hypot(dx, dy)
    rotation = math.degrees(math.atan2(dy, dx)) if dxy > 1e-3 else 0.0
    rotation = min(config.PREVIEW_ROTATION_MAX_DEG, max(config.PREVIEW_ROTATION_MIN_DEG, rotation))
    swing = math.degrees(math.atan2(dxy, dz))
    swing = min(config.PREVIEW_MAX_SWING_DEG, max(config.PREVIEW_SWING_MIN_DEG, swing))
    reach = float(dz) / math.cos(math.radians(swing))
    extension = (reach - config.PREVIEW_ARM_TIP_ZERO_CM) * 10
    extension = min(config.PREVIEW_TELESCOPIC_MAX_MM, max(config.PREVIEW_TELESCOPIC_MIN_MM, extension))
    return round(rotation, 2), round(swing, 2), round(extension, 2)


def select_target(points: np.ndarray, base: list[float], config: Settings) -> dict:
    np = _numpy()
    empty = dict(is_reachable=False, target_cm=None, j1_deg=None, j2_deg=None, j3_mm=None)
    if not len(points):
        return dict(empty, strategy="no_material", unreachable_reason="该臂责任区无工件点云")

    local = points - base
    dx, dy, dz = local.T
    radius = np.linalg.norm(local, axis=1)
    dxy = np.hypot(dx, dy)
    swing = np.degrees(np.arctan2(dxy, dz))
    swing_max = config.PREVIEW_MAX_SWING_DEG
    near = config.PREVIEW_ARM_TIP_ZERO_CM + config.PREVIEW_TELESCOPIC_MIN_MM / 10
    far = config.PREVIEW_ARM_TIP_ZERO_CM + config.PREVIEW_TELESCOPIC_MAX_MM / 10
    valid = (dz > 0) & (radius >= near) & (radius <= far) & (swing <= swing_max)
    azimuth = np.where(dxy > 1e-3, np.degrees(np.arctan2(dy, dx)), 0.0)
    angles_ok = ((azimuth >= config.PREVIEW_ROTATION_MIN_DEG)
                 & (azimuth <= config.PREVIEW_ROTATION_MAX_DEG)
                 & (swing >= config.PREVIEW_SWING_MIN_DEG))
    valid &= angles_ok
    if not valid.any():
        i = radius.argmin()
        if dz[i] <= 0:
            reason = "最近点不在基座上方"
        elif not angles_ok[i]:
            reason = "最近点超出旋转或摆动角限位"
        elif swing[i] > swing_max:
            reason = f"最近点超出摆动角限位（>{swing_max:g}°）"
        else:
            reason = (f"最近点超出伸缩行程（{config.PREVIEW_TELESCOPIC_MIN_MM:g} 至 "
                      f"{config.PREVIEW_TELESCOPIC_MAX_MM:g} mm）")
        return dict(empty, strategy="unreachable", unreachable_reason=reason)

    vertical = np.flatnonzero(valid & (dxy <= 0.5))
    if len(vertical):
        # 首选靠近中心的实点，等距时取较低的点，避免虚构接触坐标。
        i = vertical[np.lexsort((dz[vertical], dxy[vertical]))[0]]
    else:
        candidates = np.flatnonzero(valid)
        scores = 0.4 * (radius[candidates] - near) / (far - near) + 0.6 * swing[candidates] / swing_max
        i = candidates[scores.argmin()]
    rotation, angle, extension = solve_3dof(local[i], config)
    return dict(is_reachable=True, target_cm=points[i].round(3).tolist(), strategy="normal",
                j1_deg=rotation, j2_deg=angle, j3_mm=extension, unreachable_reason="")


def split_into_modules(points: np.ndarray, config: Settings) -> tuple[list, list]:
    np = _numpy()
    sx, sy = config.PREVIEW_MODULE_SIZE_X_CM, config.PREVIEW_MODULE_SIZE_Y_CM
    size = np.array([sx, sy])
    xy = points[:, :2]
    start = np.floor(xy.min(axis=0) / size) * size
    count = np.maximum(1, np.ceil((xy.max(axis=0) - start) / size))
    # 每个坐标占四位，避免超大坐标触发无界循环或两个模块共用一个编号。
    if np.any(count > 15):
        raise DrawingPreviewError("工件超出模块编号范围（最多 15 列、15 行），请检查尺寸与单位")
    nx, ny = count.astype(int)
    modules, arms = [], []
    for i in range(nx):
        x0 = start[0] + i * sx
        x1 = start[0] + (i + 1) * sx
        column = points[(xy[:, 0] >= x0) & ((xy[:, 0] < x1) | (i == nx - 1))]
        for j in range(ny):
            y0 = start[1] + j * sy
            y = column[:, 1]
            y1 = start[1] + (j + 1) * sy
            segment = column[(y >= y0) & ((y < y1) | (j == ny - 1))]
            if not len(segment):
                continue
            module_id = int((i + 1) * 16 + j + 1)
            modules.append(dict(module_id=module_id, grid_x=i + 1, grid_y=j + 1,
                                origin_cm=[round(float(x0), 3), round(float(y0), 3)],
                                point_count=len(segment)))
            y = segment[:, 1]
            for k in range(5):
                lo, hi = y0 + sy * k / 5, y0 + sy * (k + 1) / 5
                band = segment[(y >= lo) & ((y < hi) | (k == 4))]
                base = [float(x0 + sx / 2), float((lo + hi) / 2), 0.0]
                arms.append(dict(module_id=module_id, arm_index=k + 1, unit_id=(k + 1) * 32,
                                 base_cm=base, **select_target(band, base, config)))
    return modules, arms


def build_drawing_preview(payload: object, config: Settings) -> dict:
    limit = min(30000, config.PREVIEW_MAX_RENDER_POINTS)
    values = (config.PREVIEW_MODULE_SIZE_X_CM, config.PREVIEW_MODULE_SIZE_Y_CM,
              config.PREVIEW_ARM_TIP_ZERO_CM, config.PREVIEW_WORKPIECE_CLEARANCE_CM,
              config.PREVIEW_ROTATION_MIN_DEG, config.PREVIEW_ROTATION_MAX_DEG,
              config.PREVIEW_SWING_MIN_DEG, config.PREVIEW_MAX_SWING_DEG,
              config.PREVIEW_TELESCOPIC_MIN_MM, config.PREVIEW_TELESCOPIC_MAX_MM)
    if (not all(map(math.isfinite, values)) or limit < 1
            or min(config.PREVIEW_MODULE_SIZE_X_CM, config.PREVIEW_MODULE_SIZE_Y_CM) <= 0
            or config.PREVIEW_ROTATION_MIN_DEG >= config.PREVIEW_ROTATION_MAX_DEG
            or not 0 < config.PREVIEW_MAX_SWING_DEG < 90
            or config.PREVIEW_SWING_MIN_DEG > config.PREVIEW_MAX_SWING_DEG
            or config.PREVIEW_TELESCOPIC_MIN_MM >= config.PREVIEW_TELESCOPIC_MAX_MM
            or config.PREVIEW_ARM_TIP_ZERO_CM + config.PREVIEW_TELESCOPIC_MIN_MM / 10 <= 0):
        raise DrawingPreviewError("预览配置无效，请检查模块尺寸、行程、角度和抽稀上限")
    np = _numpy()
    raw = parse_drawing_points_cm(payload)
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            points = move_to_origin(align_max_face_down(raw), config)
            modules, arms = split_into_modules(points, config)
            rendered = points
            if len(points) > limit:
                indices = np.random.default_rng(42).choice(len(points), size=limit, replace=False)
                rendered = points[np.sort(indices)]
            bbox = dict(min=points.min(axis=0).round(3).tolist(), max=points.max(axis=0).round(3).tolist())
            output = rendered.round(3).tolist()
    except (FloatingPointError, np.linalg.LinAlgError) as exc:
        raise DrawingPreviewError("图纸坐标超出计算范围，请检查尺寸与单位") from exc

    return dict(
        point_count_total=len(points), point_count_rendered=len(rendered), points=output, bbox=bbox,
        module_spec=dict(
            size_x_cm=config.PREVIEW_MODULE_SIZE_X_CM, size_y_cm=config.PREVIEW_MODULE_SIZE_Y_CM,
            arm_tip_zero_cm=config.PREVIEW_ARM_TIP_ZERO_CM, swing_max_deg=config.PREVIEW_MAX_SWING_DEG,
            telescopic_min_mm=config.PREVIEW_TELESCOPIC_MIN_MM,
            telescopic_max_mm=config.PREVIEW_TELESCOPIC_MAX_MM,
        ),
        modules=modules, arms=arms,
    )
