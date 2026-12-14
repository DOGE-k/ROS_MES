import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import { parse } from '@vue/compiler-sfc';
import axios from 'axios';
import qs from 'qs';
import ts from 'typescript';
import * as THREE from 'three';
import * as vue from 'vue';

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

function createRequestHarness(initialToken = null) {
  const requestSource = fs.readFileSync(new URL('../src/utils/request.ts', import.meta.url), 'utf8');
  const script = ts.transpileModule(requestSource, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const storage = new Map();
  if (initialToken !== null) storage.set('token', initialToken);
  const redirects = [];
  const errors = [];
  // 模拟 useUserStore：本标签页登录后内存令牌与 localStorage 同步，loginEpoch 固定。
  const userStub = () => ({
    get token() { return storage.get('token') ?? ''; },
    matchesStorage: () => true,
    loginEpoch: () => 1,
    clearUser: () => {
      storage.delete('token');
      storage.delete('account');
      storage.delete('updateTime');
    },
  });
  const module = { exports: {} };
  vm.runInNewContext(script, {
    module,
    exports: module.exports,
    FormData,
    localStorage: {
      getItem: key => (storage.has(key) ? storage.get(key) : null),
      setItem: (key, value) => storage.set(key, String(value)),
      removeItem: key => storage.delete(key),
    },
    console: { error() {} },
    require(name) {
      if (name === 'axios') return { default: axios };
      if (name === 'qs') return { default: qs };
      if (name === '@/router') return { default: { replace: path => redirects.push(path) } };
      if (name === 'element-plus') return { ElMessage: { error: msg => errors.push(msg) } };
      if (name === '@/stores/user') return { useUserStore: userStub };
      throw new Error(`Unexpected dependency: ${name}`);
    },
  });
  return { service: module.exports.default, storage, redirects, errors };
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

// 3D 线段-三角形相交与三角形-三角形相交，用于真实变换后网格的干涉回归测试。
function segTriIntersect(p0, p1, v0, v1, v2) {
  const eps = 1e-9;
  const dir = [p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]];
  const e1 = [v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]];
  const e2 = [v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]];
  const hv = [
    dir[1] * e2[2] - dir[2] * e2[1],
    dir[2] * e2[0] - dir[0] * e2[2],
    dir[0] * e2[1] - dir[1] * e2[0],
  ];
  const a = e1[0] * hv[0] + e1[1] * hv[1] + e1[2] * hv[2];
  if (Math.abs(a) < eps) return false;
  const f = 1 / a;
  const s = [p0[0] - v0[0], p0[1] - v0[1], p0[2] - v0[2]];
  const u = f * (s[0] * hv[0] + s[1] * hv[1] + s[2] * hv[2]);
  if (u < -eps || u > 1 + eps) return false;
  const q = [
    s[1] * e1[2] - s[2] * e1[1],
    s[2] * e1[0] - s[0] * e1[2],
    s[0] * e1[1] - s[1] * e1[0],
  ];
  const v = f * (dir[0] * q[0] + dir[1] * q[1] + dir[2] * q[2]);
  if (v < -eps || u + v > 1 + eps) return false;
  const t = f * (e2[0] * q[0] + e2[1] * q[1] + e2[2] * q[2]);
  return t >= -eps && t <= 1 + eps;
}

function triTriIntersect(a0, a1, a2, b0, b1, b2) {
  for (let c = 0; c < 3; c++) {
    const amin = Math.min(a0[c], a1[c], a2[c]);
    const amax = Math.max(a0[c], a1[c], a2[c]);
    const bmin = Math.min(b0[c], b1[c], b2[c]);
    const bmax = Math.max(b0[c], b1[c], b2[c]);
    if (amax < bmin - 1e-9 || bmax < amin - 1e-9) return false;
  }
  return (
    segTriIntersect(a0, a1, b0, b1, b2)
    || segTriIntersect(a1, a2, b0, b1, b2)
    || segTriIntersect(a2, a0, b0, b1, b2)
    || segTriIntersect(b0, b1, a0, a1, a2)
    || segTriIntersect(b1, b2, a0, a1, a2)
    || segTriIntersect(b2, b0, a0, a1, a2)
  );
}

function extractWorldMesh(mesh, base) {
  const pos = mesh.geometry.getAttribute('position');
  const idx = mesh.geometry.getIndex();
  const verts = new Array(pos.count);
  const v = new THREE.Vector3();
  let minZ = Infinity;
  let maxZ = -Infinity;
  let maxRadial = 0;
  for (let i = 0; i < pos.count; i++) {
    v.fromBufferAttribute(pos, i).applyMatrix4(mesh.matrixWorld);
    verts[i] = [v.x, v.y, v.z];
    if (v.z < minZ) minZ = v.z;
    if (v.z > maxZ) maxZ = v.z;
    const radial = Math.hypot(v.x - base[0], v.y - base[1]);
    if (radial > maxRadial) maxRadial = radial;
  }
  const tris = [];
  if (idx) {
    for (let i = 0; i < idx.count; i += 3) {
      tris.push([verts[idx.getX(i)], verts[idx.getX(i + 1)], verts[idx.getX(i + 2)]]);
    }
  } else {
    for (let i = 0; i < pos.count; i += 3) {
      tris.push([verts[i], verts[i + 1], verts[i + 2]]);
    }
  }
  return { verts, tris, minZ, maxZ, maxRadial };
}

function countTriangleIntersections(meshDataA, meshDataB) {
  let count = 0;
  for (const ta of meshDataA.tris) {
    for (const tb of meshDataB.tris) {
      if (triTriIntersect(ta[0], ta[1], ta[2], tb[0], tb[1], tb[2])) count++;
    }
  }
  return count;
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

test('#64 12×40 cm 四角补格与密集 15 点共享首格坐标，单点仍从零开始', () => {
  const grid = (x, count) => ({
    module_id: x * 16 + 1, grid_x: x, grid_y: 1, origin_cm: [(x - 2) * 10, 0], point_count: count,
  });
  const sparse = [grid(3, 2), grid(1, 2)];
  const { module, arms } = h.buildManualModule(2, 1, sparse, ros2Spec);
  assert.deepEqual(module, grid(2, 0));
  assert.deepEqual(arms.map(a => a.base_cm), [5, 15, 25, 35, 45].map(y => [5, y, 0]));
  const dense = [grid(1, 3), grid(2, 6), grid(3, 6)];
  assert.throws(() => h.buildManualModule(2, 1, dense, ros2Spec), /已存在/);
  assert.deepEqual(h.buildManualModule(4, 1, dense, ros2Spec).module, grid(4, 0));
  assert.deepEqual(h.buildManualModule(2, 1, [{ ...grid(1, 1), origin_cm: [0, 0] }], ros2Spec).module.origin_cm, [10, 0]);
  const offset = [{ ...grid(3, 2), grid_y: 2, module_id: 50, origin_cm: [10, 0] }];
  assert.deepEqual(h.buildManualModule(1, 1, offset, ros2Spec).module.origin_cm, [-10, -50]);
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

  assert.throws(() => h.validatePreviewResponse({ ...pr64Response, data: { ...pr64Response.data, is_simulated_preview: false } }, 1));
  assert.throws(() => h.validatePreviewResponse(pr64Response, 2));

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
  assert.equal(h.isPreviewRequestCanceled({ code: 'ERR_CANCELED' }), true);
  assert.equal(h.isPreviewRequestCanceled({ name: 'CanceledError' }), true);
  assert.equal(h.isPreviewRequestCanceled({ name: 'AbortError' }), true);
  assert.equal(h.isPreviewRequestCanceled(new Error('boom')), false);
});

test('过期请求迟到 401 不注销新令牌，活跃会话 401 正常退出，且 3D 预览不触发重复/空全局弹窗', async () => {
  // 1. 过期令牌请求发出后挂起，期间用户换用新令牌登录；旧请求迟到 401 不得清空新令牌或跳转登录
  const harness = createRequestHarness('old-session-token');
  const firstEntered = deferred();
  const firstPending = deferred();
  let callIndex = 0;
  harness.service.defaults.adapter = config => {
    const idx = ++callIndex;
    if (idx === 1) {
      assert.equal(config.headers.Authorization, 'Bearer old-session-token');
      firstEntered.resolve();
      return firstPending.promise.then(() => {
        const err = new axios.AxiosError('Unauthorized', 'ERR_BAD_REQUEST', config, null, {
          status: 401,
          statusText: 'Unauthorized',
          headers: {},
          config,
          data: { detail: 'Not authenticated' },
        });
        return Promise.reject(err);
      });
    }
    assert.equal(config.headers.Authorization, 'Bearer new-session-token');
    return Promise.resolve({
      data: { code: 200, data: { ok: true } },
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
    });
  };

  const staleReq = harness.service({ url: '/drawing/1/preview-3d', method: 'get', suppressErrorMessage: true });
  await firstEntered.promise;
  // 模拟旧请求已在途后，用户替换为新令牌并成功发起新请求
  harness.storage.set('token', 'new-session-token');
  const freshRes = await harness.service({ url: '/drawing/1/preview-3d', method: 'get', suppressErrorMessage: true });
  assert.equal(freshRes.code, 200);

  // 释放旧请求的迟到 401
  firstPending.resolve();
  await assert.rejects(staleReq, /Unauthorized/);
  assert.equal(harness.storage.get('token'), 'new-session-token', '过期请求迟到 401 不得清空新会话令牌');
  assert.deepEqual(harness.redirects, [], '过期请求迟到 401 不得跳转登录页');
  assert.deepEqual(harness.errors, [], '过期请求迟到 401 不得弹出登录过期提示');

  // 2. 当前活跃会话自身的有效 401 仍正常清空令牌并跳回登录页
  harness.service.defaults.adapter = config => Promise.reject(
    new axios.AxiosError('Unauthorized', 'ERR_BAD_REQUEST', config, null, {
      status: 401,
      statusText: 'Unauthorized',
      headers: {},
      config,
      data: { detail: 'Not authenticated' },
    }),
  );
  await assert.rejects(
    harness.service({ url: '/drawing/1/preview-3d', method: 'get', suppressErrorMessage: true }),
    /Unauthorized/,
  );
  assert.equal(harness.storage.get('token'), undefined, '当前活跃会话 401 应清空令牌');
  assert.deepEqual(harness.redirects, ['/login'], '当前活跃会话 401 应跳回登录页');
  assert.deepEqual(harness.errors, ['登录已过期，请重新登录']);

  // 3. suppressErrorMessage=true 时 422（数组/字符串 detail）不在全局拦截器弹出空/重复提示；取消请求静默放行
  const errHarness = createRequestHarness('active-token');
  errHarness.service.defaults.adapter = config => {
    if (config.signal?.aborted) {
      return Promise.reject(new axios.CanceledError('canceled', 'ERR_CANCELED', config));
    }
    const detail = config.url.includes('array')
      ? [{ type: 'int_parsing', loc: ['path', 'drawing_id'], msg: 'Input should be a valid integer' }]
      : '图纸坐标格式不正确';
    return Promise.reject(
      new axios.AxiosError('Unprocessable', 'ERR_BAD_REQUEST', config, null, {
        status: 422,
        statusText: 'Unprocessable Entity',
        headers: {},
        config,
        data: { detail },
      }),
    );
  };

  await assert.rejects(errHarness.service({ url: '/drawing/array/preview-3d', method: 'get', suppressErrorMessage: true }));
  await assert.rejects(errHarness.service({ url: '/drawing/str/preview-3d', method: 'get', suppressErrorMessage: true }));
  assert.deepEqual(errHarness.errors, [], '3D 预览请求启用 suppressErrorMessage 后不应触发全局重复/空 toast');

  const ac = new AbortController();
  ac.abort();
  await assert.rejects(
    errHarness.service({ url: '/drawing/1/preview-3d', method: 'get', signal: ac.signal, suppressErrorMessage: true }),
  );
  assert.deepEqual(errHarness.errors, [], '取消请求不得触发全局错误提示');
  assert.deepEqual(errHarness.redirects, [], '取消请求不得跳转登录');

  // 非静默接口的 422 数组 detail 也应格式化为非空字符串而非裸数组
  await assert.rejects(errHarness.service({ url: '/drawing/array', method: 'get' }));
  assert.equal(errHarness.errors.length, 1);
  assert.equal(typeof errHarness.errors[0], 'string');
  assert.match(errHarness.errors[0], /path\.drawing_id.*valid integer/);
});

test('3D 预览弹窗关闭或重开时通过 AbortController 中止旧请求，且忽略取消错误', async t => {
  const source = fs.readFileSync(
    new URL('../src/components/Main/DrawingManage/Drawing3DPreviewDialog.vue', import.meta.url),
    'utf8',
  );
  const { descriptor } = parse(source);
  const script = ts.transpileModule(descriptor.scriptSetup.content, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText;

  const calls = [];
  const props = vue.reactive({ drawingId: 1, drawingName: '测试工件' });
  const module = { exports: {} };
  const scenes = [];
  const bindings = 'Object.assign(module.exports, { loadPreview, dispose, error, preview, host, toggleRotation, isRotating });';
  const scope = vue.effectScope();
  t.after(() => scope.stop());

  scope.run(() => vm.runInNewContext(script + '\n' + bindings, {
    module,
    exports: module.exports,
    AbortController,
    cancelAnimationFrame() {},
    requestAnimationFrame() { return 0; },
    performance: { now: () => 0 },
    defineProps: () => props,
    defineEmits: () => () => {},
    require(name) {
      if (name === 'vue') return { ...vue, onBeforeUnmount() {} };
      if (name === '@element-plus/icons-vue') return { Aim: {}, Box: {}, FullScreen: {}, Plus: {}, WarningFilled: {} };
      if (name === './drawingPreviewHelper') return h;
      if (name === './drawingPreviewArm') return { loadArmAsset: () => Promise.resolve({}) };
      if (name === './drawingPreviewScene') return {
        createPreviewScene() {
          const state = { disposed: 0, rotating: false };
          scenes.push(state);
          return {
            dispose() { state.disposed++; },
            rotate(value) { state.rotating = value; },
            setStyle() {},
          };
        },
        middleHeight: () => 11,
      };
      if (name === '@/api/rosApi') {
        return {
          getDrawingPreview3DApi(drawingId, options) {
            const p = deferred();
            const entry = { drawingId, signal: options?.signal, ...p };
            options?.signal?.addEventListener('abort', () => {
              p.reject(new axios.CanceledError('canceled', 'ERR_CANCELED'));
            });
            calls.push(entry);
            return p.promise;
          },
        };
      }
      throw new Error(`Unexpected dependency: ${name}`);
    },
  }));

  const dialog = module.exports;
  // 发起首次请求后立即关闭弹窗，旧请求应收到 abort 且不写入错误状态
  const firstRun = dialog.loadPreview();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].signal.aborted, false);
  dialog.dispose();
  assert.equal(calls[0].signal.aborted, true, '关闭弹窗时应中止在途预览请求');
  await firstRun;
  assert.equal(dialog.error.value, '', '主动取消的旧请求不得展示报错');

  // 连续重开/重载两次：第一次应被第二次中止，第二次成功加载且无报错
  const secondRun = dialog.loadPreview();
  const thirdRun = dialog.loadPreview();
  assert.equal(calls.length, 3);
  assert.equal(calls[1].signal.aborted, true, '重新加载应中止上一次未完成请求');
  assert.equal(calls[2].signal.aborted, false);
  dialog.host.value = {};
  const success = {
    code: 200,
    message: 'ok',
    data: {
      drawing_id: 1,
      drawing_name: '测试工件',
      is_simulated_preview: true,
      point_count_total: 1,
      point_count_rendered: 1,
      points: [[5, 25, 11]],
      bbox: { min: [5, 25, 11], max: [5, 25, 11] },
      module_spec: { ...ros2Spec },
      modules: [{ module_id: 17, grid_x: 1, grid_y: 1, origin_cm: [0, 0], point_count: 1 }],
      arms: [{
        module_id: 17, arm_index: 3, unit_id: 96, base_cm: [5, 25, 0],
        is_reachable: true, target_cm: [5, 25, 11], j1_deg: 0, j2_deg: 0, j3_mm: 10,
        strategy: 'normal', unreachable_reason: '',
      }],
    },
  };
  calls[2].resolve(success);
  await Promise.all([secondRun, thirdRun]);
  assert.equal(dialog.error.value, '');
  assert.equal(dialog.preview.value?.drawing_id, 1);
  dialog.toggleRotation();
  assert.equal(scenes[0].rotating, true);
  props.drawingId = 2;
  await vue.nextTick();
  assert.equal(calls[3].drawingId, 2);
  assert.equal(scenes[0].disposed, 1);
  assert.equal(dialog.isRotating.value, false);
  const detail = '图纸 3D 预览缺少 NumPy，请在后端环境执行 pip install -r requirements.txt';
  calls[3].reject({ response: { status: 503, data: { detail } } });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(dialog.error.value, detail);
  const retry = dialog.loadPreview();
  calls[4].resolve({ ...success, data: { ...success.data, drawing_id: 2 } });
  await retry;
  assert.equal(dialog.error.value, '');
  assert.equal(dialog.preview.value.drawing_id, 2);
  dialog.dispose();
  assert.deepEqual(scenes.map(s => s.disposed), [1, 1]);
});

test('预览接口走 Bearer 鉴权路径、带静默错误与 AbortSignal，且前端组件保持纯只读离线预演', () => {
  const rosApiSrc = fs.readFileSync(new URL('../src/api/rosApi.ts', import.meta.url), 'utf8');
  assert.match(rosApiSrc, /export function getDrawingPreview3DApi\(/);
  assert.match(rosApiSrc, /url:\s*`\/drawing\/\$\{drawingId\}\/preview-3d`/);
  assert.match(rosApiSrc, /signal:\s*options\?\.signal/);
  assert.match(rosApiSrc, /suppressErrorMessage:\s*true/);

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

test('短行程与极限摆动下 1_Link 肩部与 3_Link 伸缩杆（及 2_Link 与垫片）真实网格 0 三角形相交', async () => {
  const asset = await arm.decodeArmAsset(raw);
  const base = [5, 25, 0];
  const model = arm.createArm(asset, base, ros2Spec, Array(5).fill(new THREE.MeshBasicMaterial()));

  let checkedPoses = 0;
  let totalShoulderShaftHits = 0;
  let totalHousingPadHits = 0;
  let minShaftToShoulderGapZ = Infinity;

  for (const j2 of [-20, 0, 20]) {
    for (const j3 of [-20, -19, -18, -17, 0, 20]) {
      model.applyArmPose({ j1_deg: 0, j2_deg: j2, j3_mm: j3 });
      model.root.updateMatrixWorld(true);

      const shoulder = extractWorldMesh(model.meshes.shoulder, base);
      const shaft = extractWorldMesh(model.meshes.shaft, base);
      const housing = extractWorldMesh(model.meshes.housing, base);
      const pad = extractWorldMesh(model.pad, base);

      const ssHits = countTriangleIntersections(shoulder, shaft);
      const hpHits = countTriangleIntersections(housing, pad);
      assert.equal(ssHits, 0, `J2=${j2}°, J3=${j3}mm 时 1_Link 与 3_Link 不得相交，实测 ${ssHits} 对`);
      assert.equal(hpHits, 0, `J2=${j2}°, J3=${j3}mm 时 2_Link 与吸盘垫片不得相交，实测 ${hpHits} 对`);

      totalShoulderShaftHits += ssHits;
      totalHousingPadHits += hpHits;
      minShaftToShoulderGapZ = Math.min(minShaftToShoulderGapZ, shaft.minZ - shoulder.maxZ);
      checkedPoses++;
    }
  }

  console.log({
    intersectionPoses: checkedPoses,
    totalShoulderShaftHits,
    totalHousingPadHits,
    minShaftToShoulderGapZ: +minShaftToShoulderGapZ.toFixed(6),
  });
  assert.equal(checkedPoses, 18);
  assert.equal(totalShoulderShaftHits, 0);
  assert.equal(totalHousingPadHits, 0);
  assert.ok(minShaftToShoulderGapZ >= 0.15, `伸缩杆底面应严格高于 1_Link 顶面，实测净空 ${minShaftToShoulderGapZ} cm`);
});

test('ROS2 10.0 cm 零位校准、单点 [[0,0,0]] 对齐与 224 姿态真实顶点（含垫片）几何校验', async () => {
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

  // c. 极限行程两端 j3=-20mm (8.0 cm) / j3=+20mm (12.0 cm) 精度校验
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
  let minHousingVertexZ = Infinity;
  let minShaftVertexZ = Infinity;
  let minPadVertexZ = Infinity;
  let maxShoulderVertexZ = -Infinity;
  let maxHousingRadial = 0;
  let maxShaftRadial = 0;
  let maxPadRadial = 0;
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

        // 在 j2 轴系检查套筒、动态伸缩杆与吸盘垫片的轴向间隙与咬合
        const padBottomRelPivot = model.j3Group.position.z;
        const shaftBottomRelPivot = padBottomRelPivot - model.calibration.currentShaftLength;
        minPadAboveHousing = Math.min(minPadAboveHousing, padBottomRelPivot - model.calibration.housingMaxRelPivot);
        minShaftInHousing = Math.min(minShaftInHousing, model.calibration.housingMaxRelPivot - shaftBottomRelPivot);
        minShaftAboveHousingBottom = Math.min(
          minShaftAboveHousingBottom,
          shaftBottomRelPivot - model.calibration.housingMinRelPivot,
        );

        // 使用真实变换后的全部网格顶点（含吸盘垫片）验算最低世界 Z 与真实欧氏径向半径 hypot(dx, dy)
        const housingV = extractWorldMesh(model.meshes.housing, base);
        const shaftV = extractWorldMesh(model.meshes.shaft, base);
        const padV = extractWorldMesh(model.pad, base);
        const shoulderV = extractWorldMesh(model.meshes.shoulder, base);

        minHousingVertexZ = Math.min(minHousingVertexZ, housingV.minZ);
        minShaftVertexZ = Math.min(minShaftVertexZ, shaftV.minZ);
        minPadVertexZ = Math.min(minPadVertexZ, padV.minZ);
        maxShoulderVertexZ = Math.max(maxShoulderVertexZ, shoulderV.maxZ);
        maxHousingRadial = Math.max(maxHousingRadial, housingV.maxRadial);
        maxShaftRadial = Math.max(maxShaftRadial, shaftV.maxRadial);
        maxPadRadial = Math.max(maxPadRadial, padV.maxRadial);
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
    minHousingVertexZ: +minHousingVertexZ.toFixed(4),
    minShaftVertexZ: +minShaftVertexZ.toFixed(4),
    minPadVertexZ: +minPadVertexZ.toFixed(4),
    maxShoulderVertexZ: +maxShoulderVertexZ.toFixed(4),
    maxHousingRadial: +maxHousingRadial.toFixed(4),
    maxShaftRadial: +maxShaftRadial.toFixed(4),
    maxPadRadial: +maxPadRadial.toFixed(4),
  });

  assert.ok(maxXY < 0.001 && maxZ < 0.001, `运动学误差超限: maxXY=${maxXY}, maxZ=${maxZ}`);
  assert.ok(minPadAboveHousing >= 0.19, `套筒顶不得穿入吸盘垫片，实测最小净空 ${minPadAboveHousing} cm`);
  assert.ok(minShaftInHousing >= 0.5, `伸缩杆在最大行程不得脱离套筒，实测最小咬合 ${minShaftInHousing} cm`);
  assert.ok(minShaftAboveHousingBottom >= 1.0, `伸缩杆底端应始终高于套筒底端，实测余量 ${minShaftAboveHousingBottom} cm`);
  assert.ok(minShaftVertexZ > maxShoulderVertexZ + 0.15, `伸缩杆真实顶点最低 Z (${minShaftVertexZ}) 须严格高于肩部最高 Z (${maxShoulderVertexZ})`);
  assert.ok(minHousingVertexZ > 1.9 && minPadVertexZ > 6.5, `连杆与垫片真实顶点不得穿入托盘`);
  assert.ok(maxHousingRadial < 5.0 && maxShaftRadial < 5.0 && maxPadRadial < 5.0, `连杆与垫片真实径向半径不得越过相邻臂中线 (5 cm)`);
});
