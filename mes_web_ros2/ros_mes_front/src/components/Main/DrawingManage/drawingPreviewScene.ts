import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import type { DrawingPreview3D, DrawingPreviewModuleItem, PreviewPoint } from '@/api/types';
import { createArm, type ArmAsset } from './drawingPreviewArm';
import { armKey, initialPose, type Pose, type PreviewArm } from './drawingPreviewHelper';

export type View = 'overview' | 'top' | 'side';
export type Layers = Record<'arms' | 'trays' | 'bands' | 'cloud' | 'targets' | 'labels', boolean>;

// 单个远端点可能拉大整个包围盒。在工件主体附近设置中间色，图例同步展示实际分界高度。
export function middleHeight(data: DrawingPreview3D) {
  const heights = data.points.map(p => p[2]).sort((a, b) => a - b);
  const lo = data.bbox.min[2], hi = data.bbox.max[2];
  const middle = heights[Math.floor(heights.length / 2)];
  return middle > lo && middle < hi ? middle : (hi + lo) / 2;
}

function pointCloud(data: DrawingPreview3D, mid: number) {
  const geometry = new THREE.BufferGeometry();
  const pos = new Float32Array(data.points.length * 3);
  const colors = new Float32Array(pos.length);
  const low = new THREE.Color('#368cff'), middle = new THREE.Color('#28ebdd'), high = new THREE.Color('#ffba47');
  const color = new THREE.Color();
  const bottom = data.bbox.min[2], top = data.bbox.max[2];
  data.points.forEach((point, i) => {
    pos.set(point, i * 3);
    const z = point[2];
    if (z <= mid) color.copy(low).lerp(middle, (z - bottom) / (mid - bottom || 1));
    else color.copy(middle).lerp(high, (z - mid) / (top - mid || 1));
    color.toArray(colors, i * 3);
  });
  geometry.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geometry.setAttribute('color', new THREE.BufferAttribute(colors, 3));
  return new THREE.Points(geometry, new THREE.PointsMaterial({
    vertexColors: true, sizeAttenuation: false, transparent: true, opacity: 0.84,
  }));
}

function addTray(trays: THREE.Group, bands: THREE.Group, module: DrawingPreviewModuleItem, sx: number, sy: number) {
  const [x, y] = module.origin_cm;
  const plate = new THREE.Mesh(new THREE.BoxGeometry(sx - 0.08, sy - 0.08, 0.85),
    new THREE.MeshStandardMaterial({ color: 0x344b66, metalness: 0.34, roughness: 0.51 }));
  plate.position.set(x + sx / 2, y + sy / 2, -0.43);
  plate.add(new THREE.LineSegments(new THREE.EdgesGeometry(plate.geometry),
    new THREE.LineBasicMaterial({ color: 0x779abd })));
  trays.add(plate);
  const outline = new THREE.LineDashedMaterial({ color: 0x86c8e1, dashSize: 0.47, gapSize: 0.23 });
  for (let k = 0; k < 5; k++) {
    const y0 = y + sy * k / 5;
    const patch = new THREE.Mesh(new THREE.PlaneGeometry(sx - 0.15, sy / 5),
      new THREE.MeshBasicMaterial({ color: k % 2 ? 0x45c4b9 : 0x649af4, transparent: true, opacity: 0.19, depthWrite: false }));
    patch.position.set(x + sx / 2, y0 + sy / 10, 0.01);
    bands.add(patch);
    if (k) {
      const line = new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(x, y0, 0.03), new THREE.Vector3(x + sx, y0, 0.03),
      ]);
      bands.add(new THREE.Line(line, outline).computeLineDistances());
    }
  }
}

export function createPreviewScene(host: HTMLElement, data: DrawingPreview3D, asset: ArmAsset, mid: number, onLost: () => void) {
  const { size_x_cm: sx, size_y_cm: sy, arm_tip_zero_cm: zero, telescopic_max_mm: maxExtMm } = data.module_spec;
  const maxReachZ = zero + Math.max(2, maxExtMm / 10);
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  const canvas = renderer.domElement;
  host.appendChild(canvas);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(32, 1, 0.08, 5000);
  camera.up.set(0, 0, 1);
  const controls = new OrbitControls(camera, canvas);
  controls.minDistance = 3;
  controls.maxDistance = 3000;
  controls.autoRotateSpeed = 1.2;
  controls.maxPolarAngle = Math.PI * 0.54;
  controls.zoomToCursor = true;
  const trays = new THREE.Group(), bands = new THREE.Group(), arms = new THREE.Group();
  const cloud = pointCloud(data, mid);
  const groups = { trays, bands, arms, cloud };
  scene.add(trays, bands, arms, cloud, new THREE.HemisphereLight(0xe6f4ff, 0xaec9ec, 1.16));
  for (const [x, y, z, color, intensity] of [
    [30, -15, 45, 0xfff4dd, 1.8], [-15, 10, 15, 0x9adfff, 1.65], [0, 20, 3, 0xffe2b1, 0.65],
  ]) {
    const light = new THREE.DirectionalLight(color, intensity);
    light.position.set(x, y, z);
    scene.add(light);
  }
  const grid = new THREE.GridHelper(400, 80, 0x6586ac, 0x628bb4);
  grid.rotation.x = Math.PI / 2;
  grid.position.set(40, 80, -0.92);
  grid.material.transparent = true;
  grid.material.opacity = 0.13;
  grid.material.depthWrite = false;
  scene.add(grid);

  const rigs = new Map<string, ReturnType<typeof createArm>>();
  const labels: { element: HTMLElement; position: THREE.Vector3; target: boolean }[] = [];
  const bounds = new THREE.Box3(new THREE.Vector3(...data.bbox.min), new THREE.Vector3(...data.bbox.max));
  const materials = [0x8fa8c3, 0xd7e3ef, 0xaec5de, 0xe3f1ff, 0x263545, 0x198ce4, 0xffa238].map(color =>
    new THREE.MeshStandardMaterial({ color, roughness: 0.38, metalness: 0.32 }));
  const [base, shoulder, housing, shaft, rubber, active, manual] = materials;
  let isDisposed = false, frame = 0, pointScale = 1;
  const projected = new THREE.Vector3();
  const compass = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  compass.setAttribute('class', 'compass');
  compass.setAttribute('width', '80');
  compass.setAttribute('height', '80');
  host.appendChild(compass);
  const axes = ['#ff8488', '#4ce8bb', '#75b6ff'].map((color, i) => {
    const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
    line.setAttribute('stroke', color);
    line.setAttribute('stroke-width', '2');
    line.setAttribute('x1', '40');
    line.setAttribute('y1', '40');
    const text = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    text.textContent = 'XYZ'[i];
    text.setAttribute('fill', color);
    compass.append(line, text);
    return { line, text };
  });

  function addLabel(text: string, point: PreviewPoint, target = false) {
    const element = document.createElement('span');
    element.className = target ? 'contact-label' : 'arm-label';
    if (target) {
      const caption = document.createElement('span');
      caption.textContent = text;
      element.appendChild(caption);
    } else element.textContent = text;
    host.appendChild(element);
    labels.push({ element, position: new THREE.Vector3(...point), target });
  }

  function render() {
    if (isDisposed) return;
    renderer.render(scene, camera);
    axes.forEach(({ line, text }, i) => {
      projected.setFromMatrixColumn(camera.matrixWorldInverse, i);
      line.setAttribute('x2', String(40 + 25 * projected.x));
      line.setAttribute('y2', String(40 - 25 * projected.y));
      text.setAttribute('x', String(36 + 34 * projected.x));
      text.setAttribute('y', String(44 - 34 * projected.y));
    });
    const w = host.clientWidth, h = host.clientHeight;
    const occupied: [number, number][] = [];
    const captions: [number, number][] = [];
    const isDense = labels.length > 60;
    for (const { element, position, target } of labels) {
      projected.copy(position).project(camera);
      const x = (1 + projected.x) * w / 2, y = (1 - projected.y) * h / 2;
      const hide = projected.z < -1 || projected.z > 1 || x < 0 || x > w || y < 0 || y > h ||
        (!target && occupied.some(([a, b]) => Math.abs(x - a) < 51 && Math.abs(y - b) < 21));
      element.hidden = hide;
      if (hide) continue;
      if (!target) occupied.push([x, y]);
      else {
        // 接触点始终在原始投影处。缩小时标签分层避让，无空间则只保留红点。
        const levels = isDense ? [94] : [63, 96, 129, 162];
        const offset = levels.map(n => n * pointScale).find(dy =>
          y - dy > 16 && x > 60 && x < w - 60 && !captions.some(([a, b]) =>
            Math.abs(x - a) < 123 * pointScale && Math.abs(y - dy - b) < (isDense ? 120 : 31) * pointScale));
        element.classList.toggle('dot-only', !offset);
        if (offset) captions.push([x, y - offset]);
        element.style.setProperty('--lift', `${offset || 45}px`);
      }
      element.style.transform = `translate3d(${Math.round(x)}px,${Math.round(y)}px,0)`;
    }
  }

  function schedule() {
    if (frame || isDisposed) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (isDisposed) return;
      if (controls.autoRotate) controls.update();
      render();
    });
  }

  function addModule(module: DrawingPreviewModuleItem, members: PreviewArm[]) {
    const [x, y] = module.origin_cm;
    bounds.expandByPoint(new THREE.Vector3(x, y, -1));
    bounds.expandByPoint(new THREE.Vector3(x + sx, y + sy, maxReachZ));
    addTray(trays, bands, module, sx, sy);
    members.forEach(arm => {
      const accent = arm.strategy === 'manual' ? manual : arm.is_reachable ? active : housing;
      const rig = createArm(asset, arm.base_cm, data.module_spec, [base, shoulder, accent, shaft, rubber]);
      const key = armKey(arm);
      rigs.set(key, rig);
      rig.applyArmPose(initialPose(arm));
      arms.add(rig.root);
      addLabel(key, [x + sx - 0.3, arm.base_cm[1], 0.1]);
      if (arm.target_cm) addLabel('托举点 ' + key, arm.target_cm, true);
    });
    schedule();
  }

  function fit(view: View, box = bounds) {
    const direction = { overview: [1, -0.56, box === bounds ? 0.77 : 1.08], top: [0.001, 0, 1], side: [1, 0, 0.04] }[view];
    const dir = new THREE.Vector3(...direction).normalize();
    const right = dir.clone().cross(camera.up).normalize();
    const up = right.clone().cross(dir);
    const center = box.getCenter(new THREE.Vector3());
    const tan = Math.tan(camera.fov * Math.PI / 360);
    let distance = 0;
    for (let i = 0; i < 8; i++) {
      const corner = new THREE.Vector3(i & 1 ? box.max.x : box.min.x, i & 2 ? box.max.y : box.min.y,
        i & 4 ? box.max.z : box.min.z).sub(center);
      const depth = corner.dot(dir);
      distance = Math.max(distance, depth + Math.abs(corner.dot(right)) / (tan * camera.aspect),
        depth + Math.abs(corner.dot(up)) / tan);
    }
    camera.position.copy(center).addScaledVector(dir, distance * 1.12);
    controls.target.copy(center);
    controls.update();
    schedule();
  }

  function focus(module: DrawingPreviewModuleItem) {
    const [x, y] = module.origin_cm;
    fit('overview', new THREE.Box3(new THREE.Vector3(x, y, -1), new THREE.Vector3(x + sx, y + sy, maxReachZ + 1)));
  }

  function resize() {
    const w = host.clientWidth, h = host.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    schedule();
  }

  function setStyle(layers: Layers, wireframe: boolean, size: number) {
    for (const key of Object.keys(groups) as (keyof typeof groups)[]) groups[key].visible = layers[key];
    materials.forEach(m => { m.wireframe = wireframe; });
    cloud.material.size = size;
    host.classList.toggle('hide-labels', !layers.labels);
    host.classList.toggle('hide-targets', !layers.targets);
    pointScale = 0.6 + size / 7;
    host.style.setProperty('--point-scale', String(pointScale));
    schedule();
  }

  function updatePose(key: string, pose: Pose) {
    rigs.get(key)?.applyArmPose(pose);
    schedule();
  }

  const observer = new ResizeObserver(resize);
  function dispose() {
    if (isDisposed) return;
    isDisposed = true;
    controls.autoRotate = false;
    cancelAnimationFrame(frame);
    frame = 0;
    observer.disconnect();
    canvas.removeEventListener('webglcontextlost', onLost);
    controls.removeEventListener('change', schedule);
    controls.dispose();
    const resources = new Set<THREE.BufferGeometry | THREE.Material>(materials);
    scene.traverse(obj => {
      if (obj instanceof THREE.Mesh || obj instanceof THREE.Line || obj instanceof THREE.Points) {
        resources.add(obj.geometry);
        if (Array.isArray(obj.material)) obj.material.forEach(m => resources.add(m));
        else resources.add(obj.material);
      }
    });
    // dispose 释放 GPU 缓冲。模块缓存中的 CPU 顶点和索引在下次打开时重新上传。
    resources.forEach(resource => resource.dispose());
    scene.clear();
    renderer.dispose();
    renderer.forceContextLoss();
    canvas.remove();
    compass.remove();
    labels.forEach(label => label.element.remove());
    rigs.clear();
  }

  try {
    resize();
    observer.observe(host);
    canvas.addEventListener('webglcontextlost', onLost);
    controls.addEventListener('change', schedule);
    data.modules.forEach(module => addModule(module, data.arms.filter(a => a.module_id === module.module_id)));
    fit('overview');
    return { dispose, addModule, updatePose, fit, focus, setStyle,
      rotate(enabled: boolean) { controls.autoRotate = enabled; schedule(); },
    };
  } catch (error) {
    dispose();
    throw error;
  }
}
