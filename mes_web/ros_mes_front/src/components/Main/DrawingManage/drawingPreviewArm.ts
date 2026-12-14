import * as THREE from 'three';
import type { PreviewPoint } from '@/api/types';
import { ARM_ALIGN_DEG, J1_ZERO_AZIMUTH_DEG, RAD, rotationRadians, type Pose } from './drawingPreviewHelper';

const LINKS = ['base_link', '1_Link', '2_Link', '3_Link'] as const;
type Link = typeof LINKS[number];
type MeshData = { b64: string; nv: number; nf: number; min: PreviewPoint; span: PreviewPoint };
type Asset = {
  meshes: Record<Link, MeshData>;
  arm0: { base: PreviewPoint; mats: Record<Link, number[]> };
};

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
  const shaftTop = geometries[3].boundingBox!.max.z;
  const topZ = positions[3].z - origin.z + shaftTop;
  return { geometries, rest, pivotZ, shaftTop, topZ };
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

export function createArm(asset: ArmAsset, base: PreviewPoint, tipZero: number, materials: THREE.Material[]) {
  const { geometries, rest, pivotZ, shaftTop, topZ } = asset;
  const root = new THREE.Group();
  root.position.fromArray(base);

  const baseGrp = new THREE.Group();
  const alignGrp = new THREE.Group();
  baseGrp.rotation.z = alignGrp.rotation.z = ARM_ALIGN_DEG * RAD;
  root.add(baseGrp, alignGrp);
  const j1 = new THREE.Group();
  alignGrp.add(j1);
  const j2 = new THREE.Group();
  j2.position.z = pivotZ;
  j1.add(j2);
  const links = [baseGrp, j1, j2, j2].map((parent, i) => {
    const body = new THREE.Mesh(geometries[i], materials[i]);
    rest[i].decompose(body.position, body.quaternion, body.scale);
    parent.add(body);
    return body;
  });

  const j3 = links[3];
  const p3 = j3.position.clone();
  const extDir = new THREE.Vector3(0, 0, 1).applyQuaternion(j3.quaternion);
  const padHeight = Math.max(0.5, tipZero - topZ);
  const pad = new THREE.Mesh(new THREE.CylinderGeometry(0.84, 0.94, padHeight, 32), materials[4]);
  pad.rotation.x = Math.PI / 2;
  pad.position.z = shaftTop + padHeight / 2;
  j3.add(pad);
  const tip = new THREE.Object3D();
  tip.position.z = shaftTop + padHeight;
  j3.add(tip);

  const azimuth = (J1_ZERO_AZIMUTH_DEG - ARM_ALIGN_DEG) * RAD;
  const axis = new THREE.Vector3(-Math.sin(azimuth), Math.cos(azimuth), 0);

  function applyArmPose(pose: Pose) {
    j1.rotation.z = rotationRadians(pose.j1_deg);
    // 逆解以托盘为球心，CAD 铰点高于托盘。用同一个目标向量换算铰点处的仰角和有效杆长。
    // 只依赖三个关节输入，不读取或吸附 target_cm，手动调角沿用同一套刚体变换。
    const extCm = pose.j3_mm / 10;
    const length = tipZero + extCm;
    const horizontal = length * Math.sin(pose.j2_deg * RAD);
    const vertical = length * Math.cos(pose.j2_deg * RAD) - pivotZ;
    const pivotCorrection = Math.hypot(horizontal, vertical) - (length - pivotZ);
    j2.quaternion.setFromAxisAngle(axis, Math.atan2(horizontal, vertical));
    j3.position.copy(p3).addScaledVector(extDir, extCm + pivotCorrection + tipZero - topZ - padHeight);
  }

  return { root, tip, applyArmPose };
}
