import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import ts from 'typescript';
import * as THREE from 'three';

// 与图纸页回归一样直接编译源文件，同时加载交付的 CAD 网格，不依赖浏览器或后端。
function load(name, imports = {}) {
  const source = fs.readFileSync(new URL('../src/components/Main/DrawingManage/' + name + '.ts', import.meta.url), 'utf8');
  const script = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText;
  const exports = {};
  new Function('exports', 'require', script)(exports, key => {
    assert.ok(Object.hasOwn(imports, key), '意外依赖 ' + key);
    return imports[key];
  });
  return exports;
}

const h = load('drawingPreviewHelper');
const arm = load('drawingPreviewArm', { three: THREE, './drawingPreviewHelper': h });
const spec = { size_x_cm: 10, size_y_cm: 50, arm_tip_zero_cm: 12.5 };
const raw = JSON.parse(fs.readFileSync(new URL('../public/sim/arm_meshes.json', import.meta.url), 'utf8'));

test('网格编码、坐标、文案和参数化尺寸', () => {
  for (let x = 1; x <= 8; x++) {
    for (let y = 1; y <= 8; y++) {
      const id = h.encodeModuleId(x, y);
      assert.deepEqual(h.decodeModuleId(id), { grid_x: x, grid_y: y });
      assert.equal(id, x * 16 + y);
    }
  }
  assert.deepEqual(h.parseGridCoords('2', 1), { grid_x: 2, grid_y: 1, module_id: 33, origin_cm: [10, 0] });
  assert.deepEqual(h.parseGridCoords(3, 2, 8, 40).origin_cm, [16, 40]);
  assert.equal(h.formatModuleLabel(17, 1, 1), '模块 17 (1,1)');
});

test('防重及无效行列不产生局部模块', () => {
  for (const bad of [0, -1, 9, null, true, 1.2, '', ' ', '1e0', '0x2', NaN, Infinity]) {
    assert.throws(() => h.parseGridCoords(1, bad), /整数/);
    assert.throws(() => h.parseGridCoords(bad, 1), /整数/);
  }
  assert.throws(() => h.buildManualModule(1, 2, [{ module_id: 18 }], spec), /已存在/);
});

test('分组维持模块顺序，臂号仅在模块内递增，补入的五臂全为零位', () => {
  const a = h.buildManualModule(2, 1, [], spec);
  const b = h.buildManualModule(1, 2, [], spec);
  const groups = h.groupArmsByModule([...a.arms, ...b.arms].reverse(), [a.module, b.module]);
  assert.deepEqual(groups.map(g => g.label), ['模块 33 (2,1)', '模块 18 (1,2)']);
  assert.deepEqual(groups[1].arms.map(row => row.base_cm), [55, 65, 75, 85, 95].map(y => [5, y, 0]));
  assert.deepEqual(groups[1].arms.map(h.armKey), [1, 2, 3, 4, 5].map(i => 'M18-' + i));
  for (const g of groups) {
    assert.deepEqual(g.arms.map(row => row.unit_id), [32, 64, 96, 128, 160]);
    for (const row of g.arms) {
      assert.equal(row.strategy, 'manual');
      assert.equal(row.target_cm, null);
      assert.deepEqual(h.initialPose(row), { j1_deg: 0, j2_deg: 0, j3_mm: 0 });
    }
  }
});

test('方位角仅在渲染时补偿并归一化', () => {
  for (const [angle, expected] of [[0, 4.363], [-180, -175.637], [180, -175.637], [90, 94.363]]) {
    assert.ok(Math.abs(h.rotationRadians(angle) / h.RAD - expected) < 1e-8);
  }
});

test('四个实物网格装配后，固定基板不跟转，按吸盘接触面验算三轴正运动学', async () => {
  const asset = await arm.decodeArmAsset(raw);
  assert.deepEqual(asset.geometries.map(g => g.getIndex().count / 3), [12760, 1314, 25778, 124]);
  assert.ok(Math.abs(asset.topZ - 11.98) < 0.001);
  const base = [15, 25, 0];
  const model = arm.createArm(asset, base, 12.5, Array(5).fill(new THREE.MeshBasicMaterial()));
  const plate = model.root.children[0].children[0];
  model.root.updateMatrixWorld(true);
  const fixed = plate.matrixWorld.clone();
  let maxXY = 0, maxZ = 0, n = 0;
  for (const rotation of [-180, -137, -90, 0, 45, 90, 127.54, 180]) {
    for (const swing of [0, 0.18, 0.75, 5, 15, 20]) {
      for (const mm of [-20, 0, 15.08, 20]) {
        model.applyArmPose({ j1_deg: rotation, j2_deg: swing, j3_mm: mm });
        model.root.updateMatrixWorld(true);
        assert.ok(fixed.equals(plate.matrixWorld));
        const p = model.tip.getWorldPosition(new THREE.Vector3());
        const length = 12.5 + mm / 10;
        const r = length * Math.sin(swing * Math.PI / 180);
        maxXY = Math.max(maxXY, Math.hypot(p.x - base[0] - r * Math.cos(rotation * Math.PI / 180),
          p.y - base[1] - r * Math.sin(rotation * Math.PI / 180)));
        maxZ = Math.max(maxZ, Math.abs(p.z - length * Math.cos(swing * Math.PI / 180)));
        n++;
      }
    }
  }
  console.log({ n, maxXY, maxZ });
  assert.ok(maxXY < 0.001 && maxZ < 0.001);
});
