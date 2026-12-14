import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import ts from 'typescript';
import * as THREE from 'three';

// 直接编译前端源文件并加载交付的本地 CAD 网格，不依赖浏览器、rosbridge 或真实后端。
function load(name, imports = {}) {
  const source = fs.readFileSync(
    new URL('../src/components/Main/DrawingManage/' + name + '.ts', import.meta.url),
    'utf8',
  );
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
const ros2Spec = {
  size_x_cm: 10,
  size_y_cm: 50,
  arm_tip_zero_cm: 10.0,
  swing_max_deg: 20.0,
  telescopic_min_mm: -20.0,
  telescopic_max_mm: 20.0,
};
const raw = JSON.parse(fs.readFileSync(new URL('../public/sim/arm_meshes.json', import.meta.url), 'utf8'));

test('网格编码、坐标、文案与 ROS2 臂序号语义映射', () => {
  for (let x = 1; x <= 8; x++) {
    for (let y = 1; y <= 8; y++) {
      const id = h.encodeModuleId(x, y);
      assert.deepEqual(h.decodeModuleId(id), { grid_x: x, grid_y: y });
      assert.equal(id, x * 16 + y);
    }
  }
  assert.equal(h.encodeModuleId(1, 1), 17);
  assert.deepEqual(h.parseGridCoords('2', 1), { grid_x: 2, grid_y: 1, module_id: 33, origin_cm: [10, 0] });
  assert.deepEqual(h.parseGridCoords(3, 2, 8, 40).origin_cm, [16, 40]);
  assert.equal(h.formatModuleLabel(17, 1, 1), '模块 17 (1,1)');
  assert.deepEqual([1, 2, 3, 4, 5].map(h.ros2ArmNumber), [21, 22, 23, 24, 25]);
});

test('防重及无效行列不产生局部模块', () => {
  for (const bad of [0, -1, 9, null, true, 1.2, '', ' ', '1e0', '0x2', NaN, Infinity]) {
    assert.throws(() => h.parseGridCoords(1, bad), /整数/);
    assert.throws(() => h.parseGridCoords(bad, 1), /整数/);
  }
  assert.throws(() => h.buildManualModule(1, 2, [{ module_id: 18 }], ros2Spec), /已存在/);
});

test('分组维持模块顺序，使用 module_id+arm_index 组合键，unit_id 跨格重复不冲突', () => {
  const a = h.buildManualModule(2, 1, [], ros2Spec);
  const b = h.buildManualModule(1, 2, [], ros2Spec);
  const groups = h.groupArmsByModule([...a.arms, ...b.arms].reverse(), [a.module, b.module]);
  assert.deepEqual(groups.map(g => g.label), ['模块 33 (2,1)', '模块 18 (1,2)']);
  assert.deepEqual(groups[1].arms.map(row => row.base_cm), [55, 65, 75, 85, 95].map(y => [5, y, 0]));
  assert.deepEqual(groups[0].arms.map(h.armKey), [1, 2, 3, 4, 5].map(i => 'M33-' + i));
  assert.deepEqual(groups[1].arms.map(h.armKey), [1, 2, 3, 4, 5].map(i => 'M18-' + i));
  const allKeys = new Set([...groups[0].arms, ...groups[1].arms].map(h.armKey));
  assert.equal(allKeys.size, 10);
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

test('对齐 ROS2 PR #64 后端契约与单点 [[0,0,0]] 响应结构，妥善处理 null 关节与数组 detail 错误', () => {
  const pr64Response = {
    code: 200,
    message: '获取图纸 3D 预览成功',
    data: {
      drawing_id: 1,
      drawing_name: '工件',
      is_simulated_preview: true,
      point_count_total: 1,
      point_count_rendered: 1,
      points: [[5.0, 25.0, 11.0]],
      bbox: { min: [5.0, 25.0, 11.0], max: [5.0, 25.0, 11.0] },
      module_spec: { ...ros2Spec },
      modules: [{ module_id: 17, grid_x: 1, grid_y: 1, origin_cm: [0.0, 0.0], point_count: 1 }],
      arms: [
        {
          module_id: 17, arm_index: 1, unit_id: 32, base_cm: [5.0, 5.0, 0.0],
          is_reachable: false, target_cm: null, j1_deg: null, j2_deg: null, j3_mm: null,
          strategy: 'no_material', unreachable_reason: '该臂责任区无工件点云',
        },
        {
          module_id: 17, arm_index: 2, unit_id: 64, base_cm: [5.0, 15.0, 0.0],
          is_reachable: false, target_cm: null, j1_deg: null, j2_deg: null, j3_mm: null,
          strategy: 'unreachable', unreachable_reason: '点云超出摆动角限位(>20°)',
        },
        {
          module_id: 17, arm_index: 3, unit_id: 96, base_cm: [5.0, 25.0, 0.0],
          is_reachable: true, target_cm: [5.0, 25.0, 11.0], j1_deg: 0.0, j2_deg: 0.0, j3_mm: 10.0,
          strategy: 'normal', unreachable_reason: '',
        },
        {
          module_id: 17, arm_index: 4, unit_id: 128, base_cm: [5.0, 35.0, 0.0],
          is_reachable: false, target_cm: null, j1_deg: null, j2_deg: null, j3_mm: null,
          strategy: 'no_material', unreachable_reason: '该臂责任区无工件点云',
        },
        {
          module_id: 17, arm_index: 5, unit_id: 160, base_cm: [5.0, 45.0, 0.0],
          is_reachable: false, target_cm: null, j1_deg: null, j2_deg: null, j3_mm: null,
          strategy: 'no_material', unreachable_reason: '该臂责任区无工件点云',
        },
      ],
    },
  };

  const validated = h.validatePreviewResponse(pr64Response, 1);
  assert.equal(validated.module_spec.arm_tip_zero_cm, 10.0);
  assert.deepEqual(h.initialPose(validated.arms[0]), { j1_deg: 0, j2_deg: 0, j3_mm: 0 });
  assert.deepEqual(h.initialPose(validated.arms[1]), { j1_deg: 0, j2_deg: 0, j3_mm: 0 });
  assert.deepEqual(h.initialPose(validated.arms[2]), { j1_deg: 0, j2_deg: 0, j3_mm: 10.0 });
  assert.match(h.armTooltip(validated.arms[2]), /M17-3.*逻辑格 17.*ROS2 臂 23/);
  assert.match(h.armTooltip(validated.arms[1]), /摆动角限位/);

  // 拒绝非模拟响应或 drawing_id 不一致
  assert.throws(() => h.validatePreviewResponse({ ...pr64Response, data: { ...pr64Response.data, is_simulated_preview: false } }, 1));
  assert.throws(() => h.validatePreviewResponse(pr64Response, 2));

  // 稳健处理字符串 detail、FastAPI 422 数组 detail、WebGL 错误与空异常
  assert.equal(h.formatPreviewError({ response: { data: { detail: '图纸不存在' } } }), '图纸不存在');
  const arrMsg = h.formatPreviewError({
    response: {
      data: {
        detail: [
          { type: 'int_parsing', loc: ['path', 'drawing_id'], msg: 'Input should be a valid integer' },
        ],
      },
    },
  });
  assert.match(arrMsg, /path\.drawing_id/);
  assert.match(arrMsg, /valid integer/);
  assert.equal(h.formatPreviewError({ response: { data: { detail: [] } } }), '请求参数校验失败，请检查图纸编号或文件格式');
  assert.match(h.formatPreviewError(new Error('Error creating WebGL context')), /WebGL 2/);
  assert.equal(h.formatPreviewError(null), '加载失败，请重试');
});

test('预览接口走 Bearer 鉴权路径，且前端组件保持纯只读离线预演', () => {
  const rosApiSrc = fs.readFileSync(new URL('../src/api/rosApi.ts', import.meta.url), 'utf8');
  assert.match(rosApiSrc, /export function getDrawingPreview3DApi\(drawingId: number\)/);
  assert.match(rosApiSrc, /url:\s*`\/drawing\/\$\{drawingId\}\/preview-3d`/);

  const requestSrc = fs.readFileSync(new URL('../src/utils/request.ts', import.meta.url), 'utf8');
  const whiteListMatch = requestSrc.match(/const whiteList\s*=\s*\[([\s\S]*?)\];/);
  assert.ok(whiteListMatch, '应存在白名单定义');
  assert.ok(!whiteListMatch[1].includes('/drawing'), '/drawing/*/preview-3d 必须经过 Bearer 鉴权，不能落入白名单');

  const dialogSrc = fs.readFileSync(
    new URL('../src/components/Main/DrawingManage/Drawing3DPreviewDialog.vue', import.meta.url),
    'utf8',
  );
  assert.match(dialogSrc, /离线仿真预览/);
  assert.ok(!/rosbridge|WebSocket|sendCoordinate|publish/i.test(dialogSrc), '3D 预览组件不得引入 rosbridge 或下发指令');
  assert.ok(!dialogSrc.includes(':key="arm.unit_id"'), '不得以重复的 unit_id 作为跨格渲染 key');
  assert.ok(dialogSrc.includes(':key="armKey(arm)"'), '应使用 module_id + arm_index 组合键');
});

test('ROS2 10.0 cm 零位校准、单点 [[0,0,0]] 对齐与极限行程/摆动无穿模几何校验', async () => {
  const asset = await arm.decodeArmAsset(raw);
  assert.deepEqual(asset.geometries.map(g => g.getIndex().count / 3), [12760, 1314, 25778, 124]);
  assert.ok(Math.abs(asset.topZ - 11.98) < 0.001, `原 CAD 杆顶应约 11.98 cm，实测 ${asset.topZ}`);
  assert.ok(Math.abs(asset.housingTopZ - 11.48) < 0.001, `原 CAD 套筒顶应约 11.48 cm，实测 ${asset.housingTopZ}`);

  const base = [5, 25, 0];
  const model = arm.createArm(asset, base, ros2Spec, Array(5).fill(new THREE.MeshBasicMaterial()));
  assert.equal(model.calibration.tipZero, 10.0);
  assert.equal(model.calibration.padHeight, 0.5);
  assert.ok(
    Math.abs(model.calibration.zeroShiftVsNativeCm - (-2.48)) < 0.001,
    `相对原 CAD 12.48 cm 的零位偏移应约 -2.48 cm，实测 ${model.calibration.zeroShiftVsNativeCm}`,
  );

  const plate = model.meshes.base;
  model.root.updateMatrixWorld(true);
  const fixedPlate = plate.matrixWorld.clone();

  // a. 零位 j1=0, j2=0, j3=0 时吸盘端点精确落在 z = 10.0 cm（非 ROS1 的 12.48 / 12.5 cm）
  model.applyArmPose({ j1_deg: 0, j2_deg: 0, j3_mm: 0 });
  model.root.updateMatrixWorld(true);
  const zeroTip = model.tip.getWorldPosition(new THREE.Vector3());
  assert.ok(Math.hypot(zeroTip.x - 5, zeroTip.y - 25) < 1e-4, `零位 XY 偏移过大: ${zeroTip.toArray()}`);
  assert.ok(Math.abs(zeroTip.z - 10.0) < 1e-4, `ROS2 零位 Z 应为 10.0 cm，实测 ${zeroTip.z}`);

  // b. 单点 [[0,0,0]] 第三臂 j1=0°, j2=0°, j3=+10 mm 精确对齐目标 [5, 25, 11] cm
  model.applyArmPose({ j1_deg: 0, j2_deg: 0, j3_mm: 10 });
  model.root.updateMatrixWorld(true);
  const singleTip = model.tip.getWorldPosition(new THREE.Vector3());
  assert.ok(
    Math.hypot(singleTip.x - 5, singleTip.y - 25, singleTip.z - 11) < 1e-4,
    `单点目标应为 [5,25,11]，实测 ${singleTip.toArray()}`,
  );

  // J1=90° 正摆指向 +Y，负摆指向 -Y
  model.applyArmPose({ j1_deg: 90, j2_deg: 20, j3_mm: 0 });
  model.root.updateMatrixWorld(true);
  const swingPosY = model.tip.getWorldPosition(new THREE.Vector3());
  assert.ok(Math.abs(swingPosY.x - 5) < 1e-4 && swingPosY.y > 28.4 && Math.abs(swingPosY.z - 10 * Math.cos(20 * Math.PI / 180)) < 1e-4);

  model.applyArmPose({ j1_deg: 90, j2_deg: -20, j3_mm: 0 });
  model.root.updateMatrixWorld(true);
  const swingNegY = model.tip.getWorldPosition(new THREE.Vector3());
  assert.ok(Math.abs(swingNegY.x - 5) < 1e-4 && swingNegY.y < 21.6 && Math.abs(swingNegY.z - 10 * Math.cos(20 * Math.PI / 180)) < 1e-4);

  // c. 极限行程两端 j3=-20mm (8.0 cm) / j3=+20mm (12.0 cm) 与摆动 j2=-20°/+20° 精度及无穿模/无脱节/无干涉全检
  for (const [mm, expectedZ] of [[-20, 8.0], [20, 12.0]]) {
    model.applyArmPose({ j1_deg: 0, j2_deg: 0, j3_mm: mm });
    model.root.updateMatrixWorld(true);
    const p = model.tip.getWorldPosition(new THREE.Vector3());
    assert.ok(Math.hypot(p.x - 5, p.y - 25) < 1e-4 && Math.abs(p.z - expectedZ) < 1e-4);
  }

  let maxXY = 0;
  let maxZ = 0;
  let minPadAboveHousing = Infinity;
  let minShaftInHousing = Infinity;
  let minShaftAboveHousingBottom = Infinity;
  let minHousingWorldZ = Infinity;
  let minShaftWorldZ = Infinity;
  let maxHousingRadiusXY = 0;
  let n = 0;

  for (const rotation of [-180, -137, -90, 0, 45, 90, 127.54, 180]) {
    for (const swing of [-20, -10, 0, 0.18, 5, 15, 20]) {
      for (const mm of [-20, 0, 10, 20]) {
        model.applyArmPose({ j1_deg: rotation, j2_deg: swing, j3_mm: mm });
        model.root.updateMatrixWorld(true);
        assert.ok(fixedPlate.equals(plate.matrixWorld), '固定基板不得随关节转动');

        const p = model.tip.getWorldPosition(new THREE.Vector3());
        const length = 10.0 + mm / 10;
        const r = length * Math.sin(swing * Math.PI / 180);
        maxXY = Math.max(
          maxXY,
          Math.hypot(
            p.x - base[0] - r * Math.cos(rotation * Math.PI / 180),
            p.y - base[1] - r * Math.sin(rotation * Math.PI / 180),
          ),
        );
        maxZ = Math.max(maxZ, Math.abs(p.z - length * Math.cos(swing * Math.PI / 180)));

        // 在 j2 轴系检查套筒、伸缩杆与吸盘垫片的轴向间隙与咬合
        const padBottomRelPivot = model.j3Group.position.z;
        const shaftBottomRelPivot = padBottomRelPivot - model.calibration.shaftLength;
        minPadAboveHousing = Math.min(minPadAboveHousing, padBottomRelPivot - model.calibration.housingMaxRelPivot);
        minShaftInHousing = Math.min(minShaftInHousing, model.calibration.housingMaxRelPivot - shaftBottomRelPivot);
        minShaftAboveHousingBottom = Math.min(
          minShaftAboveHousingBottom,
          shaftBottomRelPivot - model.calibration.housingMinRelPivot,
        );

        // 在世界系检查套筒与伸缩杆不穿底板、不侵入相邻臂空间（臂间距 10 cm，半距 5 cm）
        const housingBox = new THREE.Box3().setFromObject(model.meshes.housing);
        const shaftBox = new THREE.Box3().setFromObject(model.meshes.shaft);
        minHousingWorldZ = Math.min(minHousingWorldZ, housingBox.min.z);
        minShaftWorldZ = Math.min(minShaftWorldZ, shaftBox.min.z);
        maxHousingRadiusXY = Math.max(
          maxHousingRadiusXY,
          Math.abs(housingBox.max.x - base[0]),
          Math.abs(housingBox.min.x - base[0]),
          Math.abs(housingBox.max.y - base[1]),
          Math.abs(housingBox.min.y - base[1]),
        );
        n++;
      }
    }
  }

  console.log({
    n,
    maxXY,
    maxZ,
    minPadAboveHousing: +minPadAboveHousing.toFixed(4),
    minShaftInHousing: +minShaftInHousing.toFixed(4),
    minShaftAboveHousingBottom: +minShaftAboveHousingBottom.toFixed(4),
    minHousingWorldZ: +minHousingWorldZ.toFixed(4),
    minShaftWorldZ: +minShaftWorldZ.toFixed(4),
    maxHousingRadiusXY: +maxHousingRadiusXY.toFixed(4),
  });

  assert.ok(maxXY < 0.001 && maxZ < 0.001, `运动学误差超限: maxXY=${maxXY}, maxZ=${maxZ}`);
  assert.ok(minPadAboveHousing >= 0.19, `套筒顶不得穿入吸盘垫片，实测最小净空 ${minPadAboveHousing} cm`);
  assert.ok(minShaftInHousing >= 0.5, `伸缩杆在最大行程不得脱离套筒，实测最小咬合 ${minShaftInHousing} cm`);
  assert.ok(minShaftAboveHousingBottom >= 0.2, `伸缩杆在最小行程不得穿出套筒底部，实测余量 ${minShaftAboveHousingBottom} cm`);
  assert.ok(minHousingWorldZ > 1.0 && minShaftWorldZ > 2.0, `连杆不得穿入托盘，实测 housingZ=${minHousingWorldZ}, shaftZ=${minShaftWorldZ}`);
  assert.ok(maxHousingRadiusXY < 5.0, `套筒横向包络不得越过相邻臂中线 (5 cm)，实测 ${maxHousingRadiusXY} cm`);
});
