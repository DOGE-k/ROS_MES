import * as THREE from 'three';
import type { PreviewPoint } from '@/api/types';
import {
  ARM_ALIGN_DEG,
  J1_ZERO_AZIMUTH_DEG,
  RAD,
  rotationRadians,
  type ModuleSpec,
  type Pose,
} from './drawingPreviewHelper';

const LINKS = ['base_link', '1_Link', '2_Link', '3_Link'] as const;
type Link = typeof LINKS[number];
type MeshData = { b64: string; nv: number; nf: number; min: PreviewPoint; span: PreviewPoint };
type Asset = {
  meshes: Record<Link, MeshData>;
  arm0: { base: PreviewPoint; mats: Record<Link, number[]> };
};

export type ArmSpecInput = number | Pick<
  ModuleSpec,
  'arm_tip_zero_cm' | 'swing_max_deg' | 'telescopic_min_mm' | 'telescopic_max_mm'
>;

const MIN_PAD_HEIGHT_CM = 0.5;
const HOUSING_PAD_CLEARANCE_CM = 0.2;
const SHAFT_SEATING_MIN_CM = 0.5;
const SHAFT_BOTTOM_CLEARANCE_CM = 0.2;

async function decodeMesh(data: MeshData) {
  const bytes = Uint8Array.from(atob(data.b64), c => c.charCodeAt(0));
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
  const buffer = await new Response(stream).arrayBuffer();
  const indexOffset = data.nv * 3 * 2;
  if (buffer.byteLength !== indexOffset + data.nf * 12) throw new Error('机械臂网格数据不完整');
  const packed = new Uint16Array(buffer, 0, data.nv * 3);
  const positions = Float32Array.from(packed, (n, i) => data.min[i % 3] + data.span[i % 3] * n / 65535);
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  geometry.setIndex(new THREE.BufferAttribute(new Uint32Array(buffer.slice(indexOffset)), 1));
  geometry.computeVertexNormals();
  geometry.computeBoundingBox();
  return geometry;
}

export async function decodeArmAsset(asset: Asset) {
  const geometries = await Promise.all(LINKS.map(key => decodeMesh(asset.meshes[key])));
  const matrices = LINKS.map(key => new THREE.Matrix4().fromArray(asset.arm0.mats[key]));
  const positions = matrices.map(m => new THREE.Vector3().setFromMatrixPosition(m));
  // CAD 基板原点与伸缩杆中心线相差约 1.02 cm。以零位杆轴在托盘上的投影对准算法基座。
  const origin = positions[3].clone();
  origin.z = asset.arm0.base[2];
  const pivotZ = positions[2].z - origin.z;
  const centered = new THREE.Matrix4().makeTranslation(origin.clone().negate());
  const atPivot = new THREE.Matrix4().makeTranslation(0, 0, -pivotZ).multiply(centered);
  const rest = matrices.map((m, i) => (i < 2 ? centered : atPivot).clone().multiply(m));

  // 实测 2_Link 摆动套筒相对铰点的轴向范围（原 CAD 顶部高约 11.48 cm），用于 ROS2 10 cm 零位防穿模缩放。
  const housingBox = new THREE.Box3();
  const housingPos = geometries[2].getAttribute('position');
  const vertex = new THREE.Vector3();
  for (let i = 0; i < housingPos.count; i++) {
    vertex.fromBufferAttribute(housingPos, i).applyMatrix4(rest[2]);
    housingBox.expandByPoint(vertex);
  }
  const housingMinZ = housingBox.min.z;
  const housingMaxZ = housingBox.max.z;
  const housingTopZ = pivotZ + housingMaxZ;

  const shaftBottom = geometries[3].boundingBox!.min.z;
  const shaftTop = geometries[3].boundingBox!.max.z;
  const shaftLength = shaftTop - shaftBottom;
  const topZ = positions[3].z - origin.z + shaftTop;
  return {
    geometries,
    rest,
    pivotZ,
    housingMinZ,
    housingMaxZ,
    housingTopZ,
    shaftBottom,
    shaftTop,
    shaftLength,
    topZ,
  };
}

export type ArmAsset = Awaited<ReturnType<typeof decodeArmAsset>>;
let cached: Promise<ArmAsset> | undefined;

export function loadArmAsset() {
  cached ??= fetch('/sim/arm_meshes.json').then(async response => {
    if (!response.ok) throw new Error('机械臂模型加载失败');
    return decodeArmAsset(await response.json());
  }).catch(error => {
    cached = undefined;
    throw error;
  });
  return cached;
}

function resolveArmSpec(input: ArmSpecInput) {
  if (typeof input === 'number') {
    return {
      arm_tip_zero_cm: input,
      swing_max_deg: 20,
      telescopic_min_mm: -20,
      telescopic_max_mm: 20,
    };
  }
  return input;
}

export function createArm(asset: ArmAsset, base: PreviewPoint, specInput: ArmSpecInput, materials: THREE.Material[]) {
  const { geometries, rest, pivotZ, housingMinZ, housingMaxZ, housingTopZ, shaftTop, shaftLength, topZ } = asset;
  const spec = resolveArmSpec(specInput);
  const tipZero = spec.arm_tip_zero_cm;
  const minReach = tipZero + spec.telescopic_min_mm / 10;
  const maxReach = tipZero + spec.telescopic_max_mm / 10;
  const padHeight = Math.max(MIN_PAD_HEIGHT_CM, tipZero - topZ);

  // 原 arm_meshes.json 针对 ROS1 12.5 cm 零位建模（2_Link 顶部 11.48 cm、杆顶 11.98 cm）。
  // ROS2 零位 10.0 cm（下限 8.0 cm）若仅把 3_Link 下移 -2.48 cm，2_Link 套筒将高于吸盘造成穿模；
  // 按下限可达高度对底座/肩部/套筒等比缩放并匹配杆长，使全行程无穿模、无脱节且吸盘端点精确对齐运动学。
  const maxHousingTopAllowed = Math.max(0.25 * housingTopZ, minReach - padHeight - HOUSING_PAD_CLEARANCE_CM);
  const bodyScale = Math.min(1, maxHousingTopAllowed / housingTopZ);
  const scaledPivotZ = pivotZ * bodyScale;
  const scaledHousingMinZ = housingMinZ * bodyScale;
  const scaledHousingMaxZ = housingMaxZ * bodyScale;

  const swingRad = Math.min(89, Math.max(0, spec.swing_max_deg)) * RAD;
  const minPadBottomRelPivot = minReach - scaledPivotZ - padHeight;
  const maxPadBottomRelPivot = Math.hypot(
    maxReach * Math.sin(swingRad),
    maxReach * Math.cos(swingRad) - scaledPivotZ,
  ) - padHeight;
  const minNeededShaftLen = Math.max(0.5, maxPadBottomRelPivot - scaledHousingMaxZ + SHAFT_SEATING_MIN_CM);
  const maxAllowedShaftLen = Math.max(0.5, minPadBottomRelPivot - scaledHousingMinZ - SHAFT_BOTTOM_CLEARANCE_CM);
  const targetShaftLength = maxAllowedShaftLen >= minNeededShaftLen
    ? Math.min(shaftLength, (minNeededShaftLen + maxAllowedShaftLen) / 2)
    : Math.min(shaftLength, maxAllowedShaftLen);
  const shaftScaleZ = targetShaftLength / shaftLength;

  const root = new THREE.Group();
  root.position.fromArray(base);

  const baseGrp = new THREE.Group();
  const alignGrp = new THREE.Group();
  baseGrp.rotation.z = alignGrp.rotation.z = ARM_ALIGN_DEG * RAD;
  root.add(baseGrp, alignGrp);
  const j1 = new THREE.Group();
  alignGrp.add(j1);
  const j2 = new THREE.Group();
  j2.position.z = scaledPivotZ;
  j1.add(j2);

  const [baseMesh, shoulderMesh, housingMesh] = [baseGrp, j1, j2].map((parent, i) => {
    const body = new THREE.Mesh(geometries[i], materials[i]);
    rest[i].decompose(body.position, body.quaternion, body.scale);
    body.position.multiplyScalar(bodyScale);
    body.scale.multiplyScalar(bodyScale);
    parent.add(body);
    return body;
  });

  // 伸缩组件挂在 j2 轴线上：j3Group 原点位于吸盘底面（与 3_Link 顶面齐平），避免杆长缩放影响吸盘高度。
  const j3Group = new THREE.Group();
  j2.add(j3Group);
  const shaftMesh = new THREE.Mesh(geometries[3], materials[3]);
  shaftMesh.scale.set(bodyScale, bodyScale, shaftScaleZ);
  shaftMesh.position.z = -shaftTop * shaftScaleZ;
  j3Group.add(shaftMesh);

  const pad = new THREE.Mesh(new THREE.CylinderGeometry(0.84, 0.94, padHeight, 32), materials[4]);
  pad.rotation.x = Math.PI / 2;
  pad.position.z = padHeight / 2;
  j3Group.add(pad);

  const tip = new THREE.Object3D();
  tip.position.z = padHeight;
  j3Group.add(tip);

  const azimuth = (J1_ZERO_AZIMUTH_DEG - ARM_ALIGN_DEG) * RAD;
  const axis = new THREE.Vector3(-Math.sin(azimuth), Math.cos(azimuth), 0);

  function applyArmPose(pose: Pose) {
    j1.rotation.z = rotationRadians(pose.j1_deg);
    // 逆解以托盘为球心，CAD 铰点高于托盘。用同一个目标向量换算铰点处的仰角和有效杆长。
    // 只依赖三个关节输入，不读取或吸附 target_cm，手动调角沿用同一套刚体变换。
    const extCm = pose.j3_mm / 10;
    const length = tipZero + extCm;
    const horizontal = length * Math.sin(pose.j2_deg * RAD);
    const vertical = length * Math.cos(pose.j2_deg * RAD) - scaledPivotZ;
    const pivotToTip = Math.hypot(horizontal, vertical);
    j2.quaternion.setFromAxisAngle(axis, Math.atan2(horizontal, vertical));
    j3Group.position.set(0, 0, pivotToTip - padHeight);
  }

  const calibration = {
    tipZero,
    padHeight,
    bodyScale,
    scaledPivotZ,
    housingMinRelPivot: scaledHousingMinZ,
    housingMaxRelPivot: scaledHousingMaxZ,
    shaftLength: targetShaftLength,
    zeroShiftVsNativeCm: tipZero - (topZ + padHeight),
  };

  return {
    root,
    tip,
    pad,
    j2,
    j3Group,
    meshes: { base: baseMesh, shoulder: shoulderMesh, housing: housingMesh, shaft: shaftMesh },
    calibration,
    applyArmPose,
  };
}
