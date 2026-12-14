import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import test from 'node:test';
import { parse } from '@vue/compiler-sfc';
import ts from 'typescript';
import * as vue from 'vue';
import * as pinia from 'pinia';

function evaluate(source, dependencies, globals = {}, bindings = '') {
  const script = ts.transpileModule(source.replaceAll('import.meta.env', '({})'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText;
  const module = { exports: {} };
  vm.runInNewContext(script + '\n' + bindings, {
    module,
    exports: module.exports,
    ...globals,
    require(name) {
      if (name in dependencies) return dependencies[name];
      throw new Error(`Unexpected dependency: ${name}`);
    },
  });
  return module.exports;
}

const read = (path) => fs.readFileSync(new URL(path, import.meta.url), 'utf8');

const workbenchDescriptor = parse(read('../src/components/Main/ModulePage/ModuleManagement.vue')).descriptor;
const fineTuningDescriptor = parse(read('../src/components/Main/ModulePage/FineTuningPage.vue')).descriptor;
const encoding = evaluate(read('../src/api/deviceEncoding.ts'), {});
const feedbackState = evaluate(read('../src/api/feedbackState.ts'), {});
const drawingBaseline = evaluate(read('../src/api/drawingBaseline.ts'), {});
const tuningTotals = evaluate(read('../src/api/tuningTotals.ts'), {});
const debugModule = evaluate(read('../src/stores/debugSettings.ts'), { vue, pinia });

const WORKBENCH_BINDINGS = `Object.assign(module.exports, {
  activeStep, connectionRevision, drawingMode, skipDrawingMode,
  handleCellClick, selectedCell, selectedStandaloneModuleId, ungriddedDevices, selectStandaloneModule, inputX, inputY, currentModuleId,
  heldSession, sessionAdopted, sessionBusy, activeSessionId, sessionBindings, totalBoundArms,
  selectedUnitId, bindingBusy, handleBindSingleArm,
  drawingOptions, selectedDrawingKey, drawingBusy, drawingDispatchStatus, drawingDispatchError,
  drawingDispatched, drawingSimulated, pointCloudViews, step2WsConnected, step2Baselines, step2ArmRows,
  sessionVerifyError, sessionVerifyBusy, retrySessionVerification,
  goStep1, goStep2, handleDispatchDrawing, enterFineTuningForArm, enterFineTuningStep,
  adoptHeldSession, handleResumeSessionDirect, handleCloseSession, handleConnectionChanged, loadInitialData,
});`;

const FINETUNING_BINDINGS = `Object.assign(module.exports, {
  isReady, busy, initConfig, initDialogVisible,
  armList, armProfiles, armIdList, selectedArmRowId, pointCloudViews,
  confirmInitConfig, handleArmSwitch, switchToBoundArm, confirmAdjustments,
  batchState, applyBatch, applyFeedback, openDrawingDialog,
  confirmedSeg, confirmedUnitIds, feedbackMarks,
  displayAxisTotal, displayAxisActualTotal, tuningTotals,
  drawingBaselines, activeDrawingBaseline,
  activeSession, resumedFromSession, sessionVerifyError, sessionVerifyBusy,
  retrySessionVerification, tryResumeSession, goBack, goToWorkbenchStep, endSession, connectionChanged,
});
Object.defineProperty(module.exports, 'isDebugMode', { get: () => isDebugMode.value });`;

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

function memoryStorage(seed = {}) {
  const map = new Map(Object.entries(seed).map(([k, v]) => [k, String(v)]));
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => { map.set(key, String(value)); },
    removeItem: (key) => { map.delete(key); },
    key: (index) => Array.from(map.keys())[index] ?? null,
    clear: () => map.clear(),
    get length() { return map.size; },
    dump: () => Object.fromEntries(map),
  };
}

function makeSession(overrides = {}) {
  const bindings = overrides.bindings ?? [
    { module_id: 0, module_row_id: 100, device_id: 100, x: 1, y: 1, seg: 0, arm_ids: [21], unit_ids: [21] },
  ];
  // 对齐后端 control_session.py:329-348：顶层主模块按最后追加的绑定更新，bindings 保持追加顺序。
  const primary = bindings[bindings.length - 1];
  return {
    id: 'sess-1',
    module_id: primary.module_id,
    device_id: primary.device_id,
    x: primary.x,
    y: primary.y,
    seg: primary.seg,
    unit_ids: [...primary.unit_ids],
    bindings,
    connection_revision: 1,
    creator_id: 1,
    created_at: '2026-12-09T00:00:00Z',
    last_active_at: '2026-12-09T00:00:00Z',
    expires_at: null,
    invalidated_at: null,
    invalid_reason: null,
    ...overrides,
  };
}

function completedRelativeBatch(payload, startPosition) {
  const params = ['rotation', 'swing', 'telescopic'];
  const armIdx = encoding.armIndexFromUnitId(payload.unit_id) || 1;
  return {
    id: payload.request_id,
    request_id: payload.request_id,
    module_id: payload.module_id,
    unit_id: payload.unit_id,
    seg: payload.module_id,
    status: 'completed',
    message: 'completed',
    target_locked: false,
    steps: payload.adjustments.map((item) => ({
      ...item,
      device_id: (armIdx - 1) * 3 + params.indexOf(item.parameter_name) + 1,
      status: 'completed',
      start_position: startPosition,
      expected_position: startPosition + item.position,
    })),
  };
}

/**
 * 模拟同一个浏览器标签页内的共享 Pinia 容器、Storage、后端状态与挂载/卸载周期（ROS2 V2 契约：SEG 0~14、Arm_id 21~25、无 /module/seg_map）。
 * - 切侧边栏 = 卸载当前页面，再挂载目标页面（复用同一 Pinia 容器）
 * - F5 刷新 = 新建 Pinia 容器（保留 localStorage / sessionStorage）
 */
function createTabEnv(t, options = {}) {
  const container = options.container || pinia.createPinia();
  pinia.setActivePinia(container);

  const localStore = options.localStorage || memoryStorage(
    options.sessionHoldEnabled
      ? { 'mes.finetuning.session.settings': JSON.stringify({ enabled: true, ttlMinutes: 30 }) }
      : {},
  );
  const snapshotStore = options.sessionStorage || memoryStorage(options.initialSnapshots || {});

  const sessionModule = evaluate(
    read('../src/stores/fineTuningSession.ts'),
    { vue, pinia },
    { localStorage: localStore, sessionStorage: snapshotStore },
  );
  const sessionStore = sessionModule.useFineTuningSessionStore(container);
  const debugSettings = debugModule.useDebugSettingsStore(container);
  debugSettings.skipDrawingBinding = Boolean(options.skipDrawingBinding);

  let now = 1000;
  let currentRevision = options.revision ?? 1;
  let currentDrawingMode = options.drawingMode ?? 'real';
  let activeBackendSession = options.initialSession ?? null;
  let resumeBehavior = options.resumeBehavior ?? null;
  let coordinateBehavior = options.coordinateBehavior ?? null;
  let createModuleBehavior = options.createModuleBehavior ?? null;
  let submitBehavior = options.submitBehavior ?? null;
  let getBatchBehavior = options.getBatchBehavior ?? null;
  let byRequestBehavior = options.byRequestBehavior ?? null;
  let activeBatchBehavior = options.activeBatchBehavior ?? null;

  const calls = {
    getControlSession: 0,
    resumeControlSession: [],
    closeControlSession: [],
    createModule: [],
    sendCoordination: [],
    submitFineTuningBatch: [],
    getFineTuningBatch: [],
    getFineTuningBatchByRequest: [],
    getActiveFineTuningBatch: [],
    step2Sockets: [],
    ftSockets: [],
  };

  const drawings = options.drawings ?? [
    { drawingId: 7, drawingName: '图纸 A', drawingSource: 'database' },
    { drawingId: 9, drawingName: '图纸 B', drawingSource: 'database' },
  ];

  const devices = options.devices ?? [
    { Device_ID: 0, Module_ID: 0, DeviceAddress: 17, ModuleAddress: '17' },
    { Device_ID: 1, Module_ID: 1, DeviceAddress: 18, ModuleAddress: '18' },
  ];

  const unitsBySeg = options.unitsBySeg ?? {
    0: [{ Unit_id: 101, Module_id: 0, Arm_id: 21 }, { Unit_id: 105, Module_id: 0, Arm_id: 22 }],
    1: [{ Unit_id: 203, Module_id: 1, Arm_id: 21 }, { Unit_id: 207, Module_id: 1, Arm_id: 22 }],
  };

  const sessionApi = {
    SESSION_REASON_LABELS: {
      closed: '已结束',
      superseded: '已被新的握手取代',
      connection_changed: '连接设置已变更',
      expired: '已超过保持时长',
      missing: '没有可续接的记录',
      corrupted_bindings: '绑定记录已损坏',
    },
    async getControlSession() {
      calls.getControlSession += 1;
      return { data: { session: activeBackendSession, latest: activeBackendSession, reason: null } };
    },
    async resumeControlSession(id) {
      calls.resumeControlSession.push(id);
      if (resumeBehavior) {
        return { data: await resumeBehavior(id) };
      }
      if (activeBackendSession && activeBackendSession.id === id) {
        return { data: { valid: true, reason: null, session: activeBackendSession } };
      }
      return { data: { valid: false, reason: 'missing', session: null } };
    },
    async closeControlSession(id) {
      calls.closeControlSession.push(id);
      if (activeBackendSession?.id === id) activeBackendSession = null;
      return { data: { id } };
    },
  };

  const mountWorkbench = async (initialQuery = {}, mountOpts = {}) => {
    const routeQuery = { ...initialQuery };
    const navigations = [];
    const replacements = [];
    const warnings = [];
    const errors = [];
    const messages = [];
    const mounted = [];
    const unmounted = [];
    const timers = new Map();
    const windowEvents = new Map();
    let timerSeq = 0;

    class Step2Socket {
      static OPEN = 1;
      constructor(url) {
        this.url = url;
        this.readyState = 1;
        this.closed = false;
        calls.step2Sockets.push(this);
      }
      close() {
        this.closed = true;
        this.readyState = 3;
        this.onclose?.();
      }
      receive(data) {
        this.onmessage?.({ data: JSON.stringify(data) });
      }
    }

    const scope = vue.effectScope();
    let didUnmount = false;
    const unmount = () => {
      if (didUnmount) return;
      didUnmount = true;
      while (unmounted.length) unmounted.pop()();
      scope.stop();
    };
    t.after(unmount);

    const page = scope.run(() =>
      evaluate(
        workbenchDescriptor.scriptSetup.content,
        {
          vue: {
            ...vue,
            onMounted: (cb) => mounted.push(cb),
            onBeforeUnmount: (cb) => unmounted.push(cb),
          },
          'vue-router': {
            useRoute: () => ({ query: routeQuery }),
            useRouter: () => ({
              push: (to) => { navigations.push(to); },
              replace: (to) => {
                replacements.push(to);
                if (to && typeof to === 'object' && to.path === '/ModuleManagement') {
                  Object.keys(routeQuery).forEach((k) => delete routeQuery[k]);
                  Object.assign(routeQuery, to.query || {});
                }
              },
            }),
          },
          'element-plus': {
            ElMessageBox: { confirm: async () => {} },
            ElMessage: {
              success: (text) => messages.push(['success', text]),
              info: (text) => messages.push(['info', text]),
              warning: (text) => warnings.push(text),
              error: (text) => errors.push(text),
            },
          },
          '@/api/rosApi': {
            getDeviceListApi: async () => devices,
            getUnitsByDeviceApi: async (seg) => ({ data: unitsBySeg[seg] || [] }),
            createModule: async (payload) => {
              calls.createModule.push(payload);
              if (createModuleBehavior) return createModuleBehavior(payload);
              const existingBindings = activeBackendSession && payload.session_id === activeBackendSession.id
                ? activeBackendSession.bindings.map((b) => ({ ...b, unit_ids: [...b.unit_ids], arm_ids: [...(b.arm_ids ?? b.unit_ids)] }))
                : [];
              const found = existingBindings.find((b) => b.module_id === payload.module_id);
              const seg = payload.module_id;
              if (found) {
                for (const uid of payload.unit_ids) {
                  if (!found.unit_ids.includes(uid)) {
                    found.unit_ids.push(uid);
                    found.arm_ids.push(uid);
                  }
                }
              } else {
                existingBindings.push({
                  module_id: payload.module_id,
                  module_row_id: 100 + payload.module_id,
                  device_id: 100 + payload.module_id,
                  x: payload.x,
                  y: payload.y,
                  seg,
                  arm_ids: [...payload.unit_ids],
                  unit_ids: [...payload.unit_ids],
                });
              }
              const sessionId = payload.session_id || 'sess-1';
              // 对齐后端 control_session.py:329-348：每次追加/合并均以本次绑定模块更新顶层主模块字段。
              const latestBinding = existingBindings.find((b) => b.module_id === payload.module_id)
                || existingBindings[existingBindings.length - 1];
              activeBackendSession = makeSession({
                id: sessionId,
                module_id: latestBinding.module_id,
                device_id: latestBinding.device_id,
                x: latestBinding.x,
                y: latestBinding.y,
                seg: latestBinding.seg,
                unit_ids: [...latestBinding.unit_ids],
                connection_revision: currentRevision,
                bindings: existingBindings,
              });
              return {
                code: 200,
                data: {
                  session_id: activeBackendSession.id,
                  seg,
                  connection_revision: currentRevision,
                  session: activeBackendSession,
                },
              };
            },
            getFineTuningDrawingOptions: async () => ({ data: drawings }),
            sendCoordination: async (payload) => {
              calls.sendCoordination.push(payload);
              if (coordinateBehavior) return coordinateBehavior(payload);
              return {
                code: 200,
                simulated: false,
                views: {
                  top: '/api/coordination/views/top',
                  front: '/api/coordination/views/front',
                  side: '/api/coordination/views/side',
                },
              };
            },
          },
          '@/api/connectionSettings': {
            getConnectionSettings: async () => ({
              data: { revision: currentRevision, drawing_mode: currentDrawingMode },
            }),
          },
          '@/api/deviceEncoding': encoding,
          '@/api/drawingBaseline': drawingBaseline,
          '@/api/tuningTotals': tuningTotals,
          '@/api/session': sessionApi,
          '@/stores/debugSettings': debugModule,
          '@/stores/fineTuningSession': sessionModule,
        },
        {
          window: {
            location: { protocol: 'http:', host: 'localhost:5174' },
            addEventListener: (name, cb) => windowEvents.set(name, cb),
            removeEventListener: (name) => windowEvents.delete(name),
          },
          performance: { now: () => now },
          setInterval: (cb) => {
            const id = ++timerSeq;
            timers.set(id, cb);
            return id;
          },
          clearInterval: (id) => timers.delete(id),
          WebSocket: Step2Socket,
          console: { warn() {}, error() {}, log() {} },
        },
        WORKBENCH_BINDINGS,
      ),
    );

    mounted.forEach((cb) => cb());
    if (mountOpts.waitForInitialLoad !== false) {
      await new Promise((r) => setTimeout(r, 0));
      await new Promise((r) => setTimeout(r, 0));
    }

    return {
      page,
      routeQuery,
      navigations,
      replacements,
      warnings,
      errors,
      messages,
      timers,
      windowEvents,
      unmount,
      tickTimers(ms) {
        now += ms;
        timers.forEach((cb) => cb());
      },
    };
  };

  const mountFineTuning = async (initialQuery = {}, wait = true) => {
    const routeQuery = { ...initialQuery };
    const navigations = [];
    const warnings = [];
    const errors = [];
    const messages = [];
    const mounted = [];
    const unmounted = [];
    const timers = new Map();
    const timeouts = new Map();
    const windowEvents = new Map();
    let timerSeq = 0;
    let timeoutSeq = 0;

    class FtSocket {
      constructor(url) {
        this.url = url;
        this.closed = false;
        calls.ftSockets.push(this);
      }
      close() {
        this.closed = true;
        this.onclose?.();
      }
      receive(data) {
        this.onmessage?.({ data: JSON.stringify(data) });
      }
    }

    const scope = vue.effectScope();
    let didUnmount = false;
    const unmount = () => {
      if (didUnmount) return;
      didUnmount = true;
      while (unmounted.length) unmounted.pop()();
      scope.stop();
    };
    t.after(unmount);

    const page = scope.run(() =>
      evaluate(
        fineTuningDescriptor.scriptSetup.content,
        {
          vue: {
            ...vue,
            onMounted: (cb) => mounted.push(cb),
            onBeforeUnmount: (cb) => unmounted.push(cb),
          },
          'vue-router': {
            useRoute: () => ({ query: routeQuery }),
            useRouter: () => ({
              push: (to) => navigations.push(to),
              replace: (to) => navigations.push(to),
            }),
          },
          'element-plus': {
            ElMessageBox: { confirm: async () => {}, alert: async () => {} },
            ElMessage: {
              success: (text) => messages.push(['success', text]),
              info: (text) => messages.push(['info', text]),
              warning: (text) => warnings.push(text),
              error: (text) => errors.push(text),
            },
          },
          '@element-plus/icons-vue': { ArrowLeft: {} },
          '@/api/rosApi': {
            getUnitsByDeviceApi: async (seg) => ({ data: unitsBySeg[seg] || [] }),
            getFineTuningDrawingOptions: async () => ({ data: drawings }),
            getSensorsByUnitApi: async (rowId) => {
              const allUnits = Object.values(unitsBySeg).flat();
              const matched = allUnits.find((u) => Number(u.Unit_id ?? u.id) === Number(rowId));
              const armIdx = matched ? encoding.armIndexFromUnitId(Number(matched.Arm_id ?? matched.Unit_ID)) : 1;
              return { data: [{ id: 100 + rowId, sensor_ID: 30 + (armIdx || 1), Unit_address: 0 }] };
            },
            createModule: async (payload) => {
              calls.createModule.push(payload);
              return { code: 200, data: { seg: payload.module_id, confirmations: payload.unit_ids.map((uid) => ({ unit_id: uid, confirmed: true })) } };
            },
            sendCoordination: async (payload) => {
              calls.sendCoordination.push(payload);
              return { code: 200, views: { front: '/api/coordination/views/front' } };
            },
            submitFineTuningBatch: async (payload) => {
              calls.submitFineTuningBatch.push(payload);
              if (submitBehavior) return submitBehavior(payload);
              const startPos = Number(page.armList.device[0].current || 0);
              return { code: 200, data: completedRelativeBatch(payload, startPos) };
            },
            getFineTuningBatch: async (id) => {
              calls.getFineTuningBatch.push(id);
              return { data: getBatchBehavior ? await getBatchBehavior(id) : null };
            },
            getFineTuningBatchByRequest: async (reqId) => {
              calls.getFineTuningBatchByRequest.push(reqId);
              return { data: byRequestBehavior ? await byRequestBehavior(reqId) : null };
            },
            getActiveFineTuningBatch: async (modId, unitId) => {
              calls.getActiveFineTuningBatch.push({ modId, unitId });
              return { data: activeBatchBehavior ? await activeBatchBehavior(modId, unitId) : null };
            },
            interruptFineTuningBatch: async () => ({ data: null }),
            acknowledgeFineTuningBatch: async () => ({ data: null }),
            markFineTuningAxisOutcome: async () => ({ data: null }),
            saveFineTuningConfig: async () => ({ code: 200 }),
          },
          '@/api/connectionSettings': {
            getConnectionSettings: async () => ({
              data: {
                revision: currentRevision,
                drawing_mode: debugSettings.skipDrawingBinding ? 'skip' : currentDrawingMode,
                finetuning_preflight_enabled: true,
              },
            }),
          },
          '@/api/noRosDebug': { noRosDebug: false },
          '@/api/session': sessionApi,
          '@/api/localStop': {
            requestLocalStop: async () => ({ code: 200, data: {} }),
            getLocalStopHolds: async () => ({ data: { holds: [] } }),
            clearLocalStopHolds: async () => ({ data: { cleared: 0 } }),
          },
          '@/stores/fineTuningSession': sessionModule,
          '@/stores/debugSettings': debugModule,
          '@/api/deviceEncoding': encoding,
          '@/api/feedbackState': feedbackState,
          '@/api/drawingBaseline': drawingBaseline,
          '@/api/tuningTotals': tuningTotals,
        },
        {
          window: {
            location: { protocol: 'http:', host: 'localhost:5174' },
            addEventListener: (name, cb) => windowEvents.set(name, cb),
            removeEventListener: (name) => windowEvents.delete(name),
          },
          performance: { now: () => now },
          setInterval: (cb) => {
            const id = ++timerSeq;
            timers.set(id, cb);
            return id;
          },
          clearInterval: (id) => timers.delete(id),
          setTimeout: (cb, delay = 0) => {
            const id = ++timeoutSeq;
            timeouts.set(id, { cb, due: now + delay });
            return id;
          },
          clearTimeout: (id) => timeouts.delete(id),
          localStorage: localStore,
          sessionStorage: snapshotStore,
          WebSocket: FtSocket,
          console: { warn() {}, error() {}, log() {} },
        },
        FINETUNING_BINDINGS,
      ),
    );

    const ready = mounted[0]();
    if (wait) await ready;

    return {
      ready, page,
      routeQuery,
      navigations,
      warnings,
      errors,
      messages,
      timers,
      windowEvents,
      unmount,
      tickTimers(ms) {
        now += ms;
        timers.forEach((cb) => cb());
      },
    };
  };

  return {
    container,
    localStore,
    snapshotStore,
    sessionModule,
    sessionApi,
    sessionStore,
    debugSettings,
    calls,
    mountWorkbench,
    mountFineTuning,
    getNow: () => now,
    advanceNow: (ms) => { now += ms; },
    setRevision: (rev) => { currentRevision = rev; },
    setDrawingMode: (mode) => { currentDrawingMode = mode; },
    setBackendSession: (s) => { activeBackendSession = s; },
    setResumeBehavior: (fn) => { resumeBehavior = fn; },
    setCoordinateBehavior: (fn) => { coordinateBehavior = fn; },
    setCreateModuleBehavior: (fn) => { createModuleBehavior = fn; },
    setSubmitBehavior: (fn) => { submitBehavior = fn; },
    setGetBatchBehavior: (fn) => { getBatchBehavior = fn; },
    setByRequestBehavior: (fn) => { byRequestBehavior = fn; },
    setActiveBatchBehavior: (fn) => { activeBatchBehavior = fn; },
  };
}

function sendStep2TriAxis(socket, seg, arm, positions) {
  const kinds = ['rotation_axis_encoder', 'swing_axis_encoder', 'telescope_axis_encoder'];
  positions.forEach((position, idx) => {
    socket.receive({
      module_id: seg,
      module_id_space: 'seg',
      device_id: (arm - 1) * 3 + idx + 1,
      data_type: kinds[idx],
      position,
    });
  });
}

function sendFtTriAxis(page, seg, arm, positions, revision = 1) {
  const kinds = ['rotation_axis_encoder', 'swing_axis_encoder', 'telescope_axis_encoder'];
  positions.forEach((position, idx) => {
    page.applyFeedback({
      module_id: seg,
      module_id_space: 'seg',
      device_id: (arm - 1) * 3 + idx + 1,
      data_type: kinds[idx],
      position,
      connection_revision: revision,
    });
  });
}

// =====================================================================
// 场景 1：02 下发图纸前离页（切侧边栏）再回来（会话保持关 & 开，ROS2 SEG 0 + Arm_id 21）
// =====================================================================
for (const sessionHoldEnabled of [false, true]) {
  test(`step 02 before dispatch restores step 2, bindings and selected drawing after sidebar leave (sessionHold=${sessionHoldEnabled})`, async (t) => {
    const env = createTabEnv(t, { sessionHoldEnabled });
    const wb1 = await env.mountWorkbench();

    // 01 绑定模块 0（SEG 0）臂 21
    assert.equal(wb1.page.currentModuleId.value, 0);
    wb1.page.selectedUnitId.value = 21;
    await wb1.page.handleBindSingleArm();
    assert.equal(wb1.page.activeSessionId.value, 'sess-1');
    assert.equal(wb1.page.totalBoundArms.value, 1);

    // 进入 02 并选定图纸 B（不点下发）
    await wb1.page.goStep2();
    wb1.page.selectedDrawingKey.value = 'database:9';
    await vue.nextTick();
    assert.equal(wb1.page.activeStep.value, 2);
    assert.equal(wb1.page.drawingDispatched.value, false);
    if (sessionHoldEnabled) {
      assert.equal(wb1.routeQuery.step, '2');
      assert.equal(wb1.routeQuery.session, 'sess-1');
    } else {
      assert.equal(wb1.routeQuery.step, undefined);
      assert.equal(wb1.routeQuery.session, undefined);
    }

    // 切侧边栏离页：卸载组件，WS 与定时器必须关闭
    const ws1 = env.calls.step2Sockets.at(-1);
    wb1.unmount();
    assert.equal(ws1.closed, true);
    assert.equal(wb1.timers.size, 0);

    // 再次点击侧边栏进入 /ModuleManagement（无 query）
    const getCallsBeforeReturn = env.calls.getControlSession;
    const wb2 = await env.mountWorkbench({});
    assert.deepEqual(env.calls.resumeControlSession, ['sess-1']);
    assert.equal(env.calls.getControlSession, getCallsBeforeReturn);
    assert.equal(wb2.page.activeStep.value, 2);
    assert.equal(wb2.page.activeSessionId.value, 'sess-1');
    assert.equal(wb2.page.sessionBindings.value.length, 1);
    assert.equal(wb2.page.sessionBindings.value[0].module_id, 0);
    assert.deepEqual(Array.from(wb2.page.sessionBindings.value[0].unit_ids), [21]);
    assert.equal(wb2.page.selectedDrawingKey.value, 'database:9');
    assert.equal(wb2.page.drawingDispatched.value, false);
    assert.equal(wb2.page.drawingDispatchStatus.value, 'idle');
    assert.equal(wb2.page.sessionAdopted.value, true);
    assert.equal(env.calls.sendCoordination.length, 0);
    assert.equal(env.calls.createModule.length, 1);
  });
}

// =====================================================================
// 场景 2：02 下发图纸成功后、从未进过 03 就离页再回来（会话保持关 & 开）
// =====================================================================
for (const sessionHoldEnabled of [false, true]) {
  test(`step 02 after dispatch (never entered step 03) restores dispatched status without counting away gap toward 10s lock (sessionHold=${sessionHoldEnabled})`, async (t) => {
    const env = createTabEnv(t, { sessionHoldEnabled });
    const wb1 = await env.mountWorkbench();

    wb1.page.selectedUnitId.value = 21;
    await wb1.page.handleBindSingleArm();
    await wb1.page.goStep2();
    wb1.page.selectedDrawingKey.value = 'database:7';
    await wb1.page.handleDispatchDrawing();
    assert.equal(env.calls.sendCoordination.length, 1);
    assert.equal(wb1.page.drawingDispatched.value, true);
    assert.equal(wb1.page.pointCloudViews.value.length, 3);

    // 观察到运动 + 连续静止 5 秒（尚未锁定）
    const ws1 = env.calls.step2Sockets.at(-1);
    sendStep2TriAxis(ws1, 0, 1, [10, 4, 8]);
    sendStep2TriAxis(ws1, 0, 1, [47.25, 6, 9]);
    for (let s = 0; s < 5; s += 1) {
      env.advanceNow(1000);
      sendStep2TriAxis(ws1, 0, 1, [47.25, 6, 9]);
      wb1.tickTimers(0);
    }
    const baselineBeforeLeave = wb1.page.step2Baselines['0:21'];
    assert.equal(baselineBeforeLeave.status, 'settling');
    assert.equal(baselineBeforeLeave.motionObserved, true);
    assert.notEqual(baselineBeforeLeave.stableSince, null);

    // 从未进过 03，直接离页并经过 20 秒无反馈时间
    wb1.unmount();
    assert.equal(ws1.closed, true);
    env.advanceNow(20000);

    // 切回 /ModuleManagement
    const wb2 = await env.mountWorkbench({});
    assert.equal(env.calls.resumeControlSession.at(-1), 'sess-1');
    assert.equal(wb2.page.activeStep.value, 2);
    assert.equal(wb2.page.drawingDispatched.value, true);
    assert.equal(wb2.page.drawingDispatchStatus.value, 'dispatched');
    assert.equal(wb2.page.selectedDrawingKey.value, 'database:7');
    assert.equal(wb2.page.pointCloudViews.value.length, 3);
    assert.equal(env.calls.sendCoordination.length, 1);

    // 关键：离页无反馈间隔绝不计入 10 秒静止锁定时长，stableSince 已重置为 null
    const restoredBaseline = wb2.page.step2Baselines['0:21'];
    assert.equal(restoredBaseline.confirmed, true);
    assert.equal(restoredBaseline.motionObserved, true);
    assert.equal(restoredBaseline.status, 'settling');
    assert.equal(restoredBaseline.stableSince, null);

    // 回来后重新开启 WS，只经过 6 秒绝不能秒锁
    const ws2 = env.calls.step2Sockets.at(-1);
    assert.notEqual(ws2, ws1);
    assert.equal(ws2.closed, false);
    sendStep2TriAxis(ws2, 0, 1, [47.25, 6, 9]);
    for (let s = 0; s < 6; s += 1) {
      env.advanceNow(1000);
      sendStep2TriAxis(ws2, 0, 1, [47.25, 6, 9]);
      wb2.tickTimers(0);
    }
    assert.equal(wb2.page.step2Baselines['0:21'].status, 'settling');

    // 再继续 4 秒（凑满回来后的完整 10 秒）后锁定
    for (let s = 0; s < 4; s += 1) {
      env.advanceNow(1000);
      sendStep2TriAxis(ws2, 0, 1, [47.25, 6, 9]);
      wb2.tickTimers(0);
    }
    assert.equal(wb2.page.step2Baselines['0:21'].status, 'locked');
    assert.deepEqual(Array.from(wb2.page.step2Baselines['0:21'].values), [47.25, 6, 9]);

    // 锁定后再次离页并回来，已锁定基准完整保留
    wb2.unmount();
    const wb3 = await env.mountWorkbench({});
    assert.equal(wb3.page.activeStep.value, 2);
    assert.equal(wb3.page.step2Baselines['0:21'].status, 'locked');
    assert.deepEqual(Array.from(wb3.page.step2Baselines['0:21'].values), [47.25, 6, 9]);
    assert.equal(env.calls.sendCoordination.length, 1);
  });
}

// =====================================================================
// 场景 3：02 下发进行中（in-flight）离页再回来（会话保持关 & 开）
// =====================================================================
for (const sessionHoldEnabled of [false, true]) {
  test(`step 02 in-flight dispatch blocks duplicate dispatch on return and reflects completion (sessionHold=${sessionHoldEnabled})`, async (t) => {
    const inflight = deferred();
    const env = createTabEnv(t, {
      sessionHoldEnabled,
      coordinateBehavior: () => inflight.promise,
    });
    const wb1 = await env.mountWorkbench();

    wb1.page.selectedUnitId.value = 21;
    await wb1.page.handleBindSingleArm();
    await wb1.page.goStep2();
    wb1.page.selectedDrawingKey.value = 'database:7';

    const dispatchPromise = wb1.page.handleDispatchDrawing();
    assert.equal(wb1.page.drawingDispatchStatus.value, 'dispatching');
    assert.equal(wb1.page.drawingBusy.value, true);
    assert.equal(env.calls.sendCoordination.length, 1);

    wb1.unmount();

    const wb2 = await env.mountWorkbench({});
    assert.equal(wb2.page.activeStep.value, 2);
    assert.equal(wb2.page.drawingDispatchStatus.value, 'dispatching');
    assert.equal(wb2.page.drawingBusy.value, true);
    assert.equal(wb2.page.drawingDispatched.value, false);

    // 试图重复下发或强行进 03 均被阻止
    await wb2.page.handleDispatchDrawing();
    wb2.page.enterFineTuningStep();
    assert.equal(env.calls.sendCoordination.length, 1);
    assert.equal(wb2.navigations.length, 0);

    inflight.resolve({
      code: 200,
      simulated: false,
      views: { top: '/api/coordination/views/top', front: '/api/coordination/views/front', side: '/api/coordination/views/side' },
    });
    await dispatchPromise;
    await vue.nextTick();
    assert.equal(wb2.page.drawingDispatchStatus.value, 'dispatched');
    assert.equal(wb2.page.drawingDispatched.value, true);
    assert.equal(wb2.page.drawingBusy.value, false);
    assert.equal(wb2.page.pointCloudViews.value.length, 3);
    assert.equal(wb2.page.step2Baselines['0:21'].confirmed, true);
    assert.equal(env.calls.sendCoordination.length, 1);
  });

  test(`step 02 in-flight dispatch settling while away updates tab state before return (sessionHold=${sessionHoldEnabled})`, async (t) => {
    const inflight = deferred();
    const env = createTabEnv(t, {
      sessionHoldEnabled,
      coordinateBehavior: () => inflight.promise,
    });
    const wb1 = await env.mountWorkbench();
    wb1.page.selectedUnitId.value = 21;
    await wb1.page.handleBindSingleArm();
    await wb1.page.goStep2();
    wb1.page.selectedDrawingKey.value = 'database:7';

    const dispatchPromise = wb1.page.handleDispatchDrawing();
    wb1.unmount();

    inflight.reject({ response: { data: { detail: 'ROS 节点无响应' } } });
    await dispatchPromise;

    const wb2 = await env.mountWorkbench({});
    assert.equal(wb2.page.activeStep.value, 2);
    assert.equal(wb2.page.drawingDispatchStatus.value, 'failed');
    assert.equal(wb2.page.drawingDispatched.value, false);
    assert.match(wb2.page.drawingDispatchError.value, /ROS 节点无响应/);
    assert.equal(wb2.page.step2Baselines['0:21'].status, 'failed');
  });
}

// =====================================================================
// 场景 4：03 姿态微调（含微调总量与实测总量）切侧边栏再回来（会话保持关 & 开）
// =====================================================================
for (const sessionHoldEnabled of [false, true]) {
  test(`step 03 preserves requested and actual tuning totals across sidebar leave and return (sessionHold=${sessionHoldEnabled})`, async (t) => {
    const env = createTabEnv(t, { sessionHoldEnabled });
    const wb1 = await env.mountWorkbench();

    wb1.page.selectedUnitId.value = 21;
    await wb1.page.handleBindSingleArm();
    await wb1.page.goStep2();
    wb1.page.selectedDrawingKey.value = 'database:7';
    await wb1.page.handleDispatchDrawing();

    // 在 02 锁定基准后进入 03
    const ws1 = env.calls.step2Sockets.at(-1);
    sendStep2TriAxis(ws1, 0, 1, [10, 4, 8]);
    sendStep2TriAxis(ws1, 0, 1, [47.25, 6, 9]);
    for (let s = 0; s < 10; s += 1) {
      env.advanceNow(1000);
      sendStep2TriAxis(ws1, 0, 1, [47.25, 6, 9]);
      wb1.tickTimers(0);
    }
    assert.equal(wb1.page.step2Baselines['0:21'].status, 'locked');

    wb1.page.enterFineTuningForArm(0, 21);
    const navToFt = wb1.navigations.at(-1);
    assert.equal(navToFt.name, 'FineTuningPage');
    assert.equal(navToFt.query.module_id, 0);
    wb1.unmount();

    // 挂载 03 微调页并执行一次 +10° 微调
    const ft1 = await env.mountFineTuning(navToFt.query);
    sendFtTriAxis(ft1.page, 0, 1, [47.25, 6, 9]);
    ft1.page.armList.device[0].adjust = 10;
    await ft1.page.confirmAdjustments();
    sendFtTriAxis(ft1.page, 0, 1, [57.10, 6, 9]);
    assert.equal(ft1.page.displayAxisTotal(0), '+10.00°');
    assert.equal(ft1.page.displayAxisActualTotal(0), '+9.85°');

    // 切侧边栏离页（卸载 03，未点 goBack / goToWorkbenchStep）
    const ftSocket1 = env.calls.ftSockets.at(-1);
    ft1.unmount();
    assert.equal(ftSocket1.closed, true);

    if (!sessionHoldEnabled) {
      // 关闭会话保持时，sessionStorage 不留微调累计（维持 F5 语义）
      const rawStorage = env.snapshotStore.getItem('mes.finetuning.session.snapshot.sess-1');
      if (rawStorage) {
        assert.equal(JSON.parse(rawStorage).tuningTotals, undefined);
      }
    }

    // 点侧边栏回到 /ModuleManagement → /resume 校验通过并自动跳回 03（保留 SEG 0）
    const wbReturn = await env.mountWorkbench({});
    const autoBackToFt = wbReturn.replacements.find((item) => item?.name === 'FineTuningPage');
    assert.ok(autoBackToFt, 'should auto-redirect back to FineTuningPage');
    assert.equal(autoBackToFt.query.session, 'sess-1');
    assert.equal(Number(autoBackToFt.query.module_id), 0);
    assert.equal(Number(autoBackToFt.query.unit_id), 21);
    wbReturn.unmount();

    // 挂载返回后的 03 微调页：微调总量与实测总量均不归零、不变 —，零额外指令
    const ft2 = await env.mountFineTuning(autoBackToFt.query);
    assert.equal(ft2.page.displayAxisTotal(0), '+10.00°');
    assert.equal(ft2.page.displayAxisActualTotal(0), '+9.85°');
    assert.equal(env.calls.sendCoordination.length, 1);
    assert.equal(env.calls.submitFineTuningBatch.length, 1);
    assert.equal(env.calls.createModule.length, 1);

    // 显式点击步骤条返回 02，不应被弹回 03
    ft2.page.goToWorkbenchStep(2);
    const backToStep2 = ft2.navigations.at(-1);
    assert.equal(backToStep2.path, '/ModuleManagement');
    if (sessionHoldEnabled) {
      assert.equal(backToStep2.query.step, '2');
      assert.equal(backToStep2.query.session, 'sess-1');
    } else {
      assert.equal(backToStep2.query.step, undefined);
      assert.equal(backToStep2.query.session, undefined);
    }
    ft2.unmount();

    const wbStep2 = await env.mountWorkbench(backToStep2.query);
    assert.equal(wbStep2.page.activeStep.value, 2);
    assert.equal(wbStep2.replacements.some((item) => item?.name === 'FineTuningPage'), false);
    assert.equal(wbStep2.page.drawingDispatched.value, true);
  });
}

// =====================================================================
// 场景 5：异常与边界（网络报错、失效/关闭、同 revision 去重、superseded、跳图纸模式、无网格坐标模块）
// =====================================================================
for (const sessionHoldEnabled of [false, true]) {
  test(`temporary /resume network failure preserves workbench state, blocks dispatch and recovers on retry (sessionHold=${sessionHoldEnabled})`, async (t) => {
    const env = createTabEnv(t, { sessionHoldEnabled });
    const wb1 = await env.mountWorkbench();

    wb1.page.selectedUnitId.value = 21;
    await wb1.page.handleBindSingleArm();
    await wb1.page.goStep2();
    wb1.page.selectedDrawingKey.value = 'database:7';
    await wb1.page.handleDispatchDrawing();
    wb1.unmount();

    env.setResumeBehavior(() => {
      throw { response: { status: 503, data: { detail: '后端服务暂时不可用' } } };
    });

    const wb2 = await env.mountWorkbench({});
    assert.match(wb2.page.sessionVerifyError.value, /会话核对失败/);
    assert.equal(wb2.page.activeStep.value, 2);
    assert.equal(wb2.page.activeSessionId.value, 'sess-1');
    assert.equal(wb2.page.drawingDispatched.value, true);
    assert.ok(env.sessionStore.tabWorkflow);

    await wb2.page.handleDispatchDrawing();
    wb2.page.enterFineTuningStep();
    assert.equal(env.calls.sendCoordination.length, 1);
    assert.equal(wb2.navigations.length, 0);

    env.setResumeBehavior(null);
    await wb2.page.retrySessionVerification();
    assert.equal(wb2.page.sessionVerifyError.value, '');
    assert.equal(wb2.page.activeStep.value, 2);
    assert.equal(wb2.page.drawingDispatched.value, true);
    assert.equal(env.calls.sendCoordination.length, 1);
  });

  test(`temporary /resume failure on direct browser-back to step 03 keeps local state until retry succeeds (sessionHold=${sessionHoldEnabled})`, async (t) => {
    const env = createTabEnv(t, { sessionHoldEnabled, drawingMode: 'skip', skipDrawingBinding: true });
    const wb1 = await env.mountWorkbench();
    wb1.page.selectedUnitId.value = 21;
    await wb1.page.handleBindSingleArm();
    wb1.page.enterFineTuningStep();
    const ftQuery = wb1.navigations.at(-1).query;
    wb1.unmount();

    const ft1 = await env.mountFineTuning(ftQuery);
    sendFtTriAxis(ft1.page, 0, 1, [100, 20, 30]);
    ft1.page.armList.device[0].adjust = 5;
    await ft1.page.confirmAdjustments();
    sendFtTriAxis(ft1.page, 0, 1, [105, 20, 30]);
    assert.equal(ft1.page.displayAxisTotal(0), '+5.00°');
    ft1.unmount();

    env.setResumeBehavior(() => { throw new Error('network timeout'); });
    const ft2 = await env.mountFineTuning(ftQuery);
    assert.match(ft2.page.sessionVerifyError.value, /会话核对失败/);
    assert.equal(ft2.navigations.length, 0);
    assert.equal(ft2.page.isReady.value, false);
    assert.ok(env.sessionStore.tabWorkflow);

    ft2.page.armList.device[0].adjust = 2;
    await ft2.page.confirmAdjustments();
    assert.equal(env.calls.submitFineTuningBatch.length, 1);

    env.setResumeBehavior(null);
    await ft2.page.retrySessionVerification();
    assert.equal(ft2.page.sessionVerifyError.value, '');
    assert.equal(ft2.page.isReady.value, true);
    assert.equal(ft2.page.displayAxisTotal(0), '+5.00°');
    assert.equal(ft2.page.displayAxisActualTotal(0), '+5.00°');
  });

  test(`explicit close and /resume valid=false clear workflow with explicit reason and return to step 01 (sessionHold=${sessionHoldEnabled})`, async (t) => {
    const envExpired = createTabEnv(t, { sessionHoldEnabled });
    const wb1 = await envExpired.mountWorkbench();
    wb1.page.selectedUnitId.value = 21;
    await wb1.page.handleBindSingleArm();
    await wb1.page.goStep2();
    wb1.unmount();

    envExpired.setResumeBehavior(() => ({ valid: false, reason: 'expired', session: null }));
    const wb2 = await envExpired.mountWorkbench({});
    assert.equal(wb2.page.activeStep.value, 1);
    assert.equal(wb2.page.activeSessionId.value, null);
    assert.equal(wb2.page.sessionBindings.value.length, 0);
    assert.equal(envExpired.sessionStore.tabWorkflow, null);
    assert.ok(wb2.warnings.some((w) => w.includes('已超过保持时长')));

    const envConn = createTabEnv(t, { sessionHoldEnabled });
    const wbC1 = await envConn.mountWorkbench();
    wbC1.page.selectedUnitId.value = 21;
    await wbC1.page.handleBindSingleArm();
    await wbC1.page.goStep2();
    wbC1.unmount();

    envConn.setResumeBehavior(() => ({ valid: false, reason: 'connection_changed', session: null }));
    const wbC2 = await envConn.mountWorkbench({});
    assert.equal(wbC2.page.activeStep.value, 1);
    assert.equal(envConn.sessionStore.tabWorkflow, null);
    assert.ok(wbC2.warnings.some((w) => w.includes('连接设置已变更')));

    const envClose = createTabEnv(t, { sessionHoldEnabled });
    const wbE1 = await envClose.mountWorkbench();
    wbE1.page.selectedUnitId.value = 21;
    await wbE1.page.handleBindSingleArm();
    await wbE1.page.goStep2();
    await wbE1.page.handleCloseSession();
    assert.equal(wbE1.page.activeStep.value, 1);
    assert.equal(envClose.sessionStore.tabWorkflow, null);
    wbE1.unmount();

    const wbE2 = await envClose.mountWorkbench({});
    assert.equal(wbE2.page.activeStep.value, 1);
    assert.equal(wbE2.page.activeSessionId.value, null);
    assert.equal(envClose.calls.resumeControlSession.length, 0);
  });

  test(`ros-connection-changed ignores duplicate revision and only resets on real revision change (sessionHold=${sessionHoldEnabled})`, async (t) => {
    const env = createTabEnv(t, { sessionHoldEnabled, revision: 3 });
    const wb = await env.mountWorkbench();
    wb.page.selectedUnitId.value = 21;
    await wb.page.handleBindSingleArm();
    await wb.page.goStep2();
    wb.page.selectedDrawingKey.value = 'database:7';
    await wb.page.handleDispatchDrawing();

    wb.windowEvents.get('ros-connection-changed')({
      detail: { revision: 3, drawing_mode: 'real' },
    });
    assert.equal(wb.page.activeStep.value, 2);
    assert.equal(wb.page.activeSessionId.value, 'sess-1');
    assert.equal(wb.page.drawingDispatched.value, true);
    assert.ok(env.sessionStore.tabWorkflow);

    wb.windowEvents.get('ros-connection-changed')({
      detail: { revision: 4, drawing_mode: 'real' },
    });
    assert.equal(wb.page.activeStep.value, 1);
    assert.equal(wb.page.activeSessionId.value, null);
    assert.equal(wb.page.drawingDispatched.value, false);
    assert.equal(env.sessionStore.tabWorkflow, null);
    assert.ok(wb.warnings.some((w) => w.includes('连接设置已变更')));
  });

  test(`skip-drawing mode restores step 03 and never wipes valid session on inapplicable ?step=2 (sessionHold=${sessionHoldEnabled})`, async (t) => {
    const env = createTabEnv(t, { sessionHoldEnabled, drawingMode: 'skip', skipDrawingBinding: true });
    const wb1 = await env.mountWorkbench();
    wb1.page.selectedUnitId.value = 21;
    await wb1.page.handleBindSingleArm();
    wb1.page.enterFineTuningStep();
    const ftQuery = wb1.navigations.at(-1).query;
    wb1.unmount();

    const ft1 = await env.mountFineTuning(ftQuery);
    sendFtTriAxis(ft1.page, 0, 1, [50, 10, 20]);
    ft1.page.armList.device[0].adjust = 3;
    await ft1.page.confirmAdjustments();
    sendFtTriAxis(ft1.page, 0, 1, [53, 10, 20]);
    assert.equal(ft1.page.displayAxisTotal(0), '+3.00°');
    ft1.unmount();

    const wbBack = await env.mountWorkbench({});
    const autoFt = wbBack.replacements.find((item) => item?.name === 'FineTuningPage');
    assert.ok(autoFt);
    assert.equal(Number(autoFt.query.module_id), 0);
    wbBack.unmount();

    const ft2 = await env.mountFineTuning(autoFt.query);
    assert.equal(ft2.page.displayAxisTotal(0), '+3.00°');
    assert.equal(ft2.page.displayAxisActualTotal(0), '+3.00°');
    ft2.unmount();

    const wbStep2 = await env.mountWorkbench({ step: '2', session: 'sess-1' });
    assert.equal(wbStep2.page.activeStep.value, 1);
    assert.equal(wbStep2.page.activeSessionId.value, 'sess-1');
    assert.equal(wbStep2.page.totalBoundArms.value, 1);
    assert.ok(wbStep2.warnings.some((w) => w.includes('跳过图纸模式')));
  });
}

test('rebinding with session hold enabled clears superseded orphan snapshot and never migrates tuningTotals', async (t) => {
  const oldSession = makeSession({ id: 'sess-old', connection_revision: 1 });
  const env = createTabEnv(t, {
    sessionHoldEnabled: true,
    initialSession: oldSession,
    initialSnapshots: {
      'mes.finetuning.session.snapshot.sess-old': JSON.stringify({
        tuningTotals: {
          '0:0:21': { schemaVersion: 2, generation: 'wb-old', origins: [null, null, null], sent: { 'b1:rotation': 12 } },
        },
      }),
    },
    createModuleBehavior: async (payload) => {
      const nextSession = makeSession({
        id: 'sess-new',
        connection_revision: 1,
        bindings: [{ module_id: payload.module_id, module_row_id: 100, device_id: 100, x: payload.x, y: payload.y, seg: 0, arm_ids: [...payload.unit_ids], unit_ids: [...payload.unit_ids] }],
      });
      env.setBackendSession(nextSession);
      return {
        code: 200,
        data: { session_id: 'sess-new', seg: 0, connection_revision: 1, session: nextSession },
      };
    },
  });

  const wb = await env.mountWorkbench();
  assert.equal(wb.page.heldSession.value.id, 'sess-old');
  assert.ok(env.snapshotStore.getItem('mes.finetuning.session.snapshot.sess-old'));

  wb.page.selectedUnitId.value = 21;
  await wb.page.handleBindSingleArm();

  assert.equal(wb.page.activeSessionId.value, 'sess-new');
  assert.equal(env.snapshotStore.getItem('mes.finetuning.session.snapshot.sess-old'), null);
  assert.equal(env.sessionStore.tabWorkflow.sessionId, 'sess-new');
  assert.equal(env.sessionStore.tabWorkflow.fineTuningSnapshot, null);
  assert.ok(wb.messages.some(([level, text]) => level === 'info' && text.includes('新周期')));
});

test('FineTuningPage ignores duplicate ros-connection-changed with same revision and resets on new revision', async (t) => {
  const env = createTabEnv(t, { sessionHoldEnabled: false, revision: 5, drawingMode: 'skip', skipDrawingBinding: true });
  const wb = await env.mountWorkbench();
  wb.page.selectedUnitId.value = 21;
  await wb.page.handleBindSingleArm();
  wb.page.enterFineTuningStep();
  const ftQuery = wb.navigations.at(-1).query;
  wb.unmount();

  const ft = await env.mountFineTuning(ftQuery);
  sendFtTriAxis(ft.page, 0, 1, [80, 10, 20], 5);
  ft.page.armList.device[0].adjust = 4;
  await ft.page.confirmAdjustments();
  assert.equal(ft.page.displayAxisTotal(0), '+4.00°');

  ft.windowEvents.get('ros-connection-changed')({
    detail: { revision: 5, drawing_mode: 'skip', finetuning_preflight_enabled: true },
  });
  assert.equal(ft.page.activeSession.value.id, 'sess-1');
  assert.equal(ft.page.displayAxisTotal(0), '+4.00°');
  assert.ok(env.sessionStore.tabWorkflow);

  ft.windowEvents.get('ros-connection-changed')({
    detail: { revision: 6, drawing_mode: 'skip', finetuning_preflight_enabled: true },
  });
  assert.equal(ft.page.activeSession.value, null);
  assert.equal(env.sessionStore.tabWorkflow, null);
});

test('MainPage does not wrap router-view in keep-alive and F5 reload with session hold off starts fresh at step 01', async (t) => {
  const mainPageSource = read('../src/components/Main/MainPage.vue');
  assert.equal(/<keep-alive\b/i.test(mainPageSource), false);
  assert.match(mainPageSource, /userStore.clearUser\(\)/);
  const settingsSource = read('../src/components/Main/UserManage/FineTuningSessionSettings.vue');
  assert.match(settingsSource, /clearTabWorkflow\(session\.value\.id\)/);

  const envBeforeF5 = createTabEnv(t, { sessionHoldEnabled: false });
  const wb1 = await envBeforeF5.mountWorkbench();
  wb1.page.selectedUnitId.value = 21;
  await wb1.page.handleBindSingleArm();
  await wb1.page.goStep2();
  wb1.unmount();

  const envAfterF5 = createTabEnv(t, {
    sessionHoldEnabled: false,
    localStorage: envBeforeF5.localStore,
    sessionStorage: envBeforeF5.snapshotStore,
    initialSession: makeSession({ id: 'sess-1' }),
  });
  assert.equal(envAfterF5.sessionStore.enabled, false);
  assert.equal(envAfterF5.sessionStore.tabWorkflow, null);
  const wbAfterF5 = await envAfterF5.mountWorkbench({});
  assert.equal(wbAfterF5.page.activeStep.value, 1);
  assert.equal(wbAfterF5.page.heldSession.value, null);
  assert.equal(envAfterF5.calls.getControlSession, 0);
  assert.equal(envAfterF5.calls.resumeControlSession.length, 0);
});

test('ungridded seed module (SEG 0, ModuleAddress=0) restores selected standalone module across sidebar leave and return', async (t) => {
  const env = createTabEnv(t, {
    sessionHoldEnabled: false,
    devices: [{ Device_ID: 0, Module_ID: 0, DeviceAddress: 0, ModuleAddress: '0', Moduledescript: '一号模块' }],
  });
  const wb1 = await env.mountWorkbench();
  assert.equal(wb1.page.selectedStandaloneModuleId.value, 0);
  assert.equal(wb1.page.currentModuleId.value, 0);
  wb1.page.selectedUnitId.value = 21;
  await wb1.page.handleBindSingleArm();
  assert.equal(wb1.page.activeSessionId.value, 'sess-1');
  assert.equal(env.calls.createModule[0].module_id, 0);
  assert.equal(env.calls.createModule[0].x, 0);
  assert.equal(env.calls.createModule[0].y, 0);
  wb1.unmount();

  const wb2 = await env.mountWorkbench({});
  assert.equal(wb2.page.activeStep.value, 1);
  assert.equal(wb2.page.activeSessionId.value, 'sess-1');
  assert.equal(wb2.page.selectedStandaloneModuleId.value, 0);
  assert.equal(wb2.page.currentModuleId.value, 0);
  assert.equal(wb2.page.totalBoundArms.value, 1);
});

// =====================================================================
// 场景 6：PR #65 评审回归（退出/401 不回写、迟到 /resume 丢弃、卸载后不启定时器/WS/路由、F5 关保持带原 URL 不恢复、V2 多模块最后追加主模块）
// =====================================================================
for (const sessionHoldEnabled of [false, true]) {
  test(`P1-1: logout or 401 from step 03 blocks unmount write-back and re-entering workbench stays on step 01 (sessionHold=${sessionHoldEnabled})`, async (t) => {
    const env = createTabEnv(t, { sessionHoldEnabled, drawingMode: 'skip', skipDrawingBinding: true });
    const wb1 = await env.mountWorkbench();
    wb1.page.selectedUnitId.value = 21;
    await wb1.page.handleBindSingleArm();
    wb1.page.enterFineTuningStep();
    const ftQuery = wb1.navigations.at(-1).query;
    wb1.unmount();

    const ft = await env.mountFineTuning(ftQuery);
    sendFtTriAxis(ft.page, 0, 1, [60, 10, 20]);
    ft.page.armList.device[0].adjust = 4;
    await ft.page.confirmAdjustments();
    assert.equal(ft.page.displayAxisTotal(0), '+4.00°');
    assert.ok(env.sessionStore.tabWorkflow);

    // 模拟退出登录或 401：先递增 authEpoch 并清空会话与 tabWorkflow，随后卸载旧组件
    const epochBefore = env.sessionStore.authEpoch;
    env.sessionStore.clearForLogout();
    assert.equal(env.sessionStore.authEpoch, epochBefore + 1);
    assert.equal(env.sessionStore.tabWorkflow, null);
    assert.equal(env.snapshotStore.getItem('mes.finetuning.session.snapshot.sess-1'), null);

    // 旧步骤 03 组件卸载时严禁回写 tabWorkflow 或 sessionStorage 快照
    ft.unmount();
    assert.equal(env.sessionStore.tabWorkflow, null);
    assert.equal(env.snapshotStore.getItem('mes.finetuning.session.snapshot.sess-1'), null);

    // 重新登录后进入 /ModuleManagement：绝不自动跳回旧步骤 03
    const resumesBefore = env.calls.resumeControlSession.length;
    const wbAfterLogin = await env.mountWorkbench({});
    assert.equal(wbAfterLogin.page.activeStep.value, 1);
    assert.equal(wbAfterLogin.replacements.some((item) => item?.name === 'FineTuningPage'), false);
    assert.equal(env.calls.resumeControlSession.length, resumesBefore);
    assert.equal(env.sessionStore.tabWorkflow, null);
  });
}

test('P1-1: logout during in-flight step 02 drawing dispatch prevents late response from writing back into tabWorkflow', async (t) => {
  const inflight = deferred();
  const env = createTabEnv(t, { sessionHoldEnabled: false, coordinateBehavior: () => inflight.promise });
  const wb = await env.mountWorkbench();
  wb.page.selectedUnitId.value = 21;
  await wb.page.handleBindSingleArm();
  await wb.page.goStep2();
  wb.page.selectedDrawingKey.value = 'database:7';

  const dispatchPromise = wb.page.handleDispatchDrawing();
  env.sessionStore.clearForLogout();
  wb.unmount();

  inflight.resolve({
    code: 200,
    simulated: false,
    views: { top: '/api/coordination/views/top' },
  });
  await dispatchPromise;
  assert.equal(env.sessionStore.tabWorkflow, null);
});

for (const staleOutcome of ['valid', 'error']) {
  test(`P1-2: pending /resume disables binding at entry and late ${staleOutcome} /resume cannot overwrite a newer session`, async (t) => {
    const resumeStarted = deferred();
    const resumeResult = deferred();
    const sessionA = makeSession({ id: 'sess-A', connection_revision: 1 });
    const sessionB = makeSession({
      id: 'sess-B',
      connection_revision: 2,
      bindings: [{ module_id: 0, module_row_id: 100, device_id: 100, x: 1, y: 1, seg: 0, arm_ids: [22], unit_ids: [22] }],
    });
    const env = createTabEnv(t, {
      sessionHoldEnabled: false,
      initialSession: sessionA,
      resumeBehavior: async (id) => {
        resumeStarted.resolve(id);
        return resumeResult.promise;
      },
      createModuleBehavior: async () => {
        env.setBackendSession(sessionB);
        return {
          code: 200,
          data: { session_id: 'sess-B', seg: 0, connection_revision: 2, session: sessionB },
        };
      },
    });
    env.sessionStore.upsertTabWorkflow({
      sessionId: 'sess-A',
      connectionRevision: 1,
      bindings: sessionA.bindings,
      step: 1,
    });

    const wb = await env.mountWorkbench({}, { waitForInitialLoad: false });
    await resumeStarted.promise;
    assert.equal(wb.page.sessionVerifyBusy.value, true);

    // 首次恢复校验挂起期间，绑定入口必须被显式拦截
    wb.page.selectedUnitId.value = 22;
    await wb.page.handleBindSingleArm();
    assert.equal(env.calls.createModule.length, 0);

    // 即使连接变更使校验代次递增并随后新建了会话 B，A 的迟到 /resume 响应也必须被丢弃
    wb.windowEvents.get('ros-connection-changed')({ detail: { revision: 2, drawing_mode: 'real' } });
    assert.equal(wb.page.sessionVerifyBusy.value, false);
    wb.page.selectedUnitId.value = 22;
    await wb.page.handleBindSingleArm();
    assert.equal(wb.page.activeSessionId.value, 'sess-B');
    assert.equal(env.sessionStore.tabWorkflow.sessionId, 'sess-B');

    if (staleOutcome === 'valid') {
      resumeResult.resolve({ valid: true, reason: null, session: sessionA });
    } else {
      resumeResult.reject(new Error('late stale resume failure'));
    }
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));

    assert.equal(wb.page.activeSessionId.value, 'sess-B');
    assert.equal(env.sessionStore.tabWorkflow.sessionId, 'sess-B');
    assert.deepEqual(Array.from(wb.page.sessionBindings.value[0].unit_ids), [22]);
    assert.equal(wb.page.sessionVerifyError.value, '');
  });
}

for (const targetStep of [2, 3]) {
  test(`P1-3: unmounting ModuleManagement while /resume for step 0${targetStep} is pending blocks late WS, timer and router.replace`, async (t) => {
    const resumeStarted = deferred();
    const resumeResult = deferred();
    const sessionA = makeSession({ id: 'sess-1', connection_revision: 1 });
    const env = createTabEnv(t, {
      sessionHoldEnabled: false,
      initialSession: sessionA,
      resumeBehavior: async (id) => {
        resumeStarted.resolve(id);
        return resumeResult.promise;
      },
    });
    env.sessionStore.upsertTabWorkflow({
      sessionId: 'sess-1',
      connectionRevision: 1,
      bindings: sessionA.bindings,
      step: targetStep,
    });

    const wb = await env.mountWorkbench({}, { waitForInitialLoad: false });
    await resumeStarted.promise;
    const socketsBefore = env.calls.step2Sockets.length;

    // 校验挂起期间离开页面卸载组件
    wb.unmount();

    // 迟到的 /resume 响应到达：严禁重启 WS、定时器或触发 router.replace
    resumeResult.resolve({ valid: true, reason: null, session: sessionA });
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));

    assert.equal(env.calls.step2Sockets.length, socketsBefore);
    assert.equal(wb.timers.size, 0);
    assert.equal(wb.replacements.length, 0);
  });
}

test('P1-3: unmounting FineTuningPage during pending batch submit blocks late polling timer while handing off request_id without duplicate dispatch', async (t) => {
  const submitPending = deferred();
  const env = createTabEnv(t, {
    sessionHoldEnabled: false,
    drawingMode: 'skip',
    skipDrawingBinding: true,
    submitBehavior: () => submitPending.promise,
  });
  const wb1 = await env.mountWorkbench();
  wb1.page.selectedUnitId.value = 21;
  await wb1.page.handleBindSingleArm();
  wb1.page.enterFineTuningStep();
  const ftQuery = wb1.navigations.at(-1).query;
  wb1.unmount();

  const ft1 = await env.mountFineTuning(ftQuery);
  sendFtTriAxis(ft1.page, 0, 1, [30, 10, 20]);
  ft1.page.armList.device[0].adjust = 5;

  const submitPromise = ft1.page.confirmAdjustments();
  assert.equal(env.calls.submitFineTuningBatch.length, 1);
  const originalRequestId = env.calls.submitFineTuningBatch[0].request_id;
  assert.ok(originalRequestId);

  // 提交尚未返回时离开页面卸载旧 03 组件
  ft1.unmount();
  assert.equal(ft1.timers.size, 0);

  // 迟到响应到达：旧组件已卸载，严禁重新启动 batchTimer 或重开 WS
  const serverBatch = {
    id: 'batch-handoff-1',
    request_id: originalRequestId,
    module_id: 0,
    unit_id: 21,
    seg: 0,
    status: 'executing',
    message: 'executing',
    target_locked: true,
    steps: [{ parameter_name: 'rotation', device_id: 1, position: 5, status: 'sent_unconfirmed', start_position: 30, expected_position: 35 }],
  };
  submitPending.resolve({ code: 200, data: serverBatch });
  await submitPromise;
  assert.equal(ft1.timers.size, 0);

  // 同标签页返回 03：按同一 request_id 轮询交接，绝不重复提交微调请求
  env.setByRequestBehavior((reqId) => (reqId === originalRequestId
    ? { ...serverBatch, status: 'completed', target_locked: false, steps: [{ ...serverBatch.steps[0], status: 'completed' }] }
    : null));
  const ft2 = await env.mountFineTuning(ftQuery);
  assert.equal(ft2.page.batchState.value.request_id, originalRequestId);
  assert.equal(ft2.page.busy.value, true);
  ft2.tickTimers(1000);
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(env.calls.getFineTuningBatchByRequest.includes(originalRequestId), true);
  assert.equal(env.calls.submitFineTuningBatch.length, 1);
  assert.equal(ft2.page.batchState.value.status, 'completed');
  assert.equal(ft2.page.busy.value, false);
});

test('P1-4: cold F5 refresh with original URL and new Pinia does not restore step 02 or 03 when hold is off, restores when hold is on, and keeps explicit batch_id recovery', async (t) => {
  const session = makeSession({
    id: 'sess-f5',
    bindings: [
      { module_id: 0, module_row_id: 100, device_id: 100, x: 1, y: 1, seg: 0, arm_ids: [21, 22], unit_ids: [21, 22] },
      { module_id: 1, module_row_id: 101, device_id: 101, x: 2, y: 1, seg: 1, arm_ids: [21], unit_ids: [21] },
    ],
  });

  // 1) 关闭会话保持 + 全新 Pinia（模拟 F5 刷新保留原 URL）：02 与 03 均不得自动恢复
  const envHoldOff = createTabEnv(t, {
    sessionHoldEnabled: false,
    initialSession: session,
  });
  const wbOff = await envHoldOff.mountWorkbench({ step: '2', session: 'sess-f5' });
  assert.equal(wbOff.page.activeStep.value, 1);
  assert.equal(wbOff.page.activeSessionId.value, null);
  assert.equal(wbOff.page.totalBoundArms.value, 0);
  assert.equal(wbOff.routeQuery.step, undefined);
  assert.equal(wbOff.routeQuery.session, undefined);
  assert.equal(envHoldOff.calls.resumeControlSession.length, 0);
  wbOff.unmount();

  const ftOff = await envHoldOff.mountFineTuning({
    module_id: '0', device_id: '100', x: '1', y: '1', session: 'sess-f5', from_workbench: '1',
  });
  assert.equal(ftOff.page.activeSession.value, null);
  assert.equal(ftOff.page.isReady.value, false);
  assert.equal(envHoldOff.calls.resumeControlSession.length, 0);
  assert.ok(ftOff.navigations.includes('/ModuleManagement'));
  ftOff.unmount();

  // 2) 开启会话保持 + 全新 Pinia（模拟 F5 刷新保留原 URL）：02 与 03 均正常恢复
  const envHoldOn = createTabEnv(t, {
    sessionHoldEnabled: true,
    initialSession: session,
  });
  const wbOn = await envHoldOn.mountWorkbench({ step: '2', session: 'sess-f5' });
  assert.equal(wbOn.page.activeStep.value, 2);
  assert.equal(wbOn.page.activeSessionId.value, 'sess-f5');
  assert.equal(wbOn.page.totalBoundArms.value, 3);
  assert.deepEqual(envHoldOn.calls.resumeControlSession, ['sess-f5']);
  wbOn.unmount();

  const envHoldOnFt = createTabEnv(t, {
    sessionHoldEnabled: true,
    initialSession: session,
  });
  const ftOn = await envHoldOnFt.mountFineTuning({
    module_id: '0', device_id: '100', x: '1', y: '1', session: 'sess-f5', from_workbench: '1',
  });
  assert.equal(ftOn.page.activeSession.value.id, 'sess-f5');
  assert.equal(ftOn.page.confirmedSeg.value, 0);
  assert.deepEqual(envHoldOnFt.calls.resumeControlSession, ['sess-f5']);
  ftOn.unmount();

  // 3) 关闭会话保持但显式携带独立活动批次 batch_id 入口：仍允许恢复待核实/进行中批次
  const activeBatch = {
    id: 'active-b1',
    request_id: 'req-active-b1',
    module_id: 0,
    unit_id: 21,
    seg: 0,
    status: 'uncertain',
    message: '待现场核实',
    target_locked: true,
    steps: [{ parameter_name: 'rotation', device_id: 1, position: 3, status: 'uncertain' }],
  };
  const envStandaloneBatch = createTabEnv(t, {
    sessionHoldEnabled: false,
    getBatchBehavior: (id) => (id === 'active-b1' ? activeBatch : null),
  });
  const ftBatch = await envStandaloneBatch.mountFineTuning({ module_id: '0', batch_id: 'active-b1' });
  assert.equal(ftBatch.page.batchState.value.id, 'active-b1');
  assert.equal(ftBatch.page.busy.value, true);
  assert.equal(ftBatch.navigations.length, 0);
  assert.equal(envStandaloneBatch.calls.resumeControlSession.length, 0);
});

test('P2-5: multi-module append 0 -> 3 -> 14 updates backend primary module to last appended (14) with non-contiguous V2 PKs and Arm_id 21~25', async (t) => {
  const env = createTabEnv(t, {
    sessionHoldEnabled: false,
    drawingMode: 'skip',
    skipDrawingBinding: true,
    devices: [
      { Device_ID: 0, Module_ID: 0, DeviceAddress: 17, ModuleAddress: '17' },
      { Device_ID: 3, Module_ID: 3, DeviceAddress: 20, ModuleAddress: '20' },
      { Device_ID: 14, Module_ID: 14, DeviceAddress: 33, ModuleAddress: '33' },
    ],
    unitsBySeg: {
      0: [{ Unit_id: 101, Module_id: 0, Arm_id: 21 }],
      3: [{ Unit_id: 308, Module_id: 3, Arm_id: 23 }],
      14: [{ Unit_id: 914, Module_id: 14, Arm_id: 25 }],
    },
  });

  const wb1 = await env.mountWorkbench();
  // 1) 绑定 SEG 0 臂 21（address 17 = 0x11 -> (1,1)）
  assert.equal(wb1.page.currentModuleId.value, 0);
  wb1.page.selectedUnitId.value = 21;
  await wb1.page.handleBindSingleArm();
  assert.equal(wb1.page.heldSession.value.module_id, 0);
  assert.equal(wb1.page.heldSession.value.seg, 0);

  // 2) 追加绑定 SEG 3 臂 23（address 20 = 0x14 -> (1,4)）
  wb1.page.selectedCell.value = { x: 1, y: 4 };
  await vue.nextTick();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(wb1.page.currentModuleId.value, 3);
  wb1.page.selectedUnitId.value = 23;
  await wb1.page.handleBindSingleArm();
  assert.equal(wb1.page.heldSession.value.module_id, 3);
  assert.equal(wb1.page.heldSession.value.seg, 3);

  // 3) 追加绑定 SEG 14 臂 25（address 33 = 0x21 -> (2,1)）
  wb1.page.selectedCell.value = { x: 2, y: 1 };
  await vue.nextTick();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(wb1.page.currentModuleId.value, 14);
  wb1.page.selectedUnitId.value = 25;
  await wb1.page.handleBindSingleArm();

  // 对齐 control_session.py:329-348：顶层主模块为最后追加的 14，bindings 保持 [0, 3, 14]
  assert.equal(wb1.page.heldSession.value.module_id, 14);
  assert.equal(wb1.page.heldSession.value.seg, 14);
  assert.deepEqual(Array.from(wb1.page.heldSession.value.unit_ids), [25]);
  assert.deepEqual(wb1.page.sessionBindings.value.map((b) => b.module_id), [0, 3, 14]);
  assert.equal(wb1.page.totalBoundArms.value, 3);

  // 进入步骤 03（指定模块 0 臂 21），离页切回仍精准定位模块 0 臂 21 并可切换到模块 14 臂 25
  wb1.page.enterFineTuningForArm(0, 21);
  const navQuery = wb1.navigations.at(-1).query;
  assert.equal(Number(navQuery.module_id), 0);
  wb1.unmount();

  const ft1 = await env.mountFineTuning(navQuery);
  assert.equal(ft1.page.confirmedSeg.value, 0);
  assert.equal(ft1.page.initConfig.unitRowId, 101);
  assert.equal(ft1.page.initConfig.unitId, 21);
  ft1.unmount();

  const wbBack = await env.mountWorkbench({});
  const autoBack = wbBack.replacements.find((item) => item?.name === 'FineTuningPage');
  assert.ok(autoBack);
  assert.equal(Number(autoBack.query.module_id), 0);
  wbBack.unmount();

  const ft2 = await env.mountFineTuning(autoBack.query);
  assert.equal(ft2.page.confirmedSeg.value, 0);
  const binding14 = ft2.page.activeSession.value.bindings.find((b) => b.module_id === 14);
  await ft2.page.switchToBoundArm(binding14, 25);
  assert.equal(ft2.page.confirmedSeg.value, 14);
  assert.equal(ft2.page.initConfig.unitRowId, 914);
  assert.equal(ft2.page.initConfig.unitId, 25);
});

for (const failure of [false, true]) {
  test(`03 unmount during resume discards late ${failure ? 'failure' : 'success'}`, async t => {
    const pending = deferred();
    const session = makeSession({ id: 'old' });
    const env = createTabEnv(t, { initialSession: session, resumeBehavior: () => pending.promise });
    env.sessionStore.upsertTabWorkflow({ sessionId: 'old', step: 3, bindings: session.bindings });
    const ft = await env.mountFineTuning({ session: 'old', module_id: '0', from_workbench: '1' }, false);
    assert.equal(env.calls.resumeControlSession.length, 1);
    ft.unmount();
    env.sessionStore.upsertTabWorkflow({ sessionId: 'new', step: 1, bindings: [] });
    if (failure) pending.reject(new Error('late'));
    else pending.resolve({ valid: true, session });
    await ft.ready;
    assert.equal(env.sessionStore.tabWorkflow.sessionId, 'new');
    assert.equal(ft.timers.size, 0);
    assert.equal(env.calls.ftSockets.length, 0);
    assert.equal(ft.navigations.length, 0);
    assert.equal(ft.page.sessionVerifyError.value, '');
  });
}

test('mixed grid and standalone modules isolate arm 21, completed +20 and partial +2', async t => {
  const rows = { 0: 101, 3: 308, 14: 914 };
  const env = createTabEnv(t, {
    drawingMode: 'skip', skipDrawingBinding: true,
    devices: [0, 3, 14].map(Module_ID => ({ Module_ID, ModuleAddress: Module_ID === 3 ? '17' : '0' })),
    unitsBySeg: Object.fromEntries(Object.entries(rows).map(([seg, Unit_id]) =>
      [seg, [{ Unit_id, Module_id: Number(seg), Arm_id: 21 }]])),
  });
  const wb = await env.mountWorkbench();
  for (const seg of [0, 3, 14]) {
    if (seg === 3) wb.page.handleCellClick({ x: 1, y: 1 });
    else wb.page.selectStandaloneModule(seg);
    await new Promise(r => setTimeout(r, 0));
    assert.equal(wb.page.currentModuleId.value, seg);
    await wb.page.handleBindSingleArm();
    assert.equal(wb.page.heldSession.value.module_id, seg);
  }
  assert.deepEqual(env.calls.createModule.map(p => [p.module_id, p.x, p.y, ...p.unit_ids]),
    [[0, 0, 0, 21], [3, 1, 1, 21], [14, 0, 0, 21]]);
  wb.page.enterFineTuningForArm(0, 21);
  wb.unmount();
  const { page } = await env.mountFineTuning(wb.navigations.at(-1).query);
  sendFtTriAxis(page, 0, 1, [10, 6, 9]);
  page.armList.device[0].adjust = 20;
  await page.confirmAdjustments();
  assert.equal(env.calls.submitFineTuningBatch.length, 1);
  const partial = completedRelativeBatch({ ...env.calls.submitFineTuningBatch[0], request_id: 'partial',
    adjustments: [{ parameter_name: 'rotation', position: 5 }] }, 30);
  partial.status = partial.steps[0].status = 'uncertain';
  page.applyBatch(partial);
  sendFtTriAxis(page, 0, 1, [32, 6, 9]);
  assert.equal(page.displayAxisTotal(0), '+20.00°');
  assert.equal(page.displayAxisActualTotal(0), '+22.00°');
  for (const seg of [14, 3, 0, 14]) {
    await page.switchToBoundArm(page.activeSession.value.bindings.find(b => b.module_id === seg), 21);
    assert.equal(page.initConfig.unitRowId, rows[seg]);
    assert.equal(page.displayAxisTotal(0), seg === 0 ? '+20.00°' : '+0.00°');
  }
  assert.equal(env.calls.submitFineTuningBatch.length, 1);
});

test('held session direct resume locks binding and releases it on revision change', async t => {
  const pending = deferred();
  const session = makeSession({ id: 'held' });
  const env = createTabEnv(t, { sessionHoldEnabled: true, initialSession: session,
    resumeBehavior: () => pending.promise });
  const wb = await env.mountWorkbench();
  const resume = wb.page.handleResumeSessionDirect();
  await wb.page.adoptHeldSession(1);
  assert.equal(env.calls.resumeControlSession.length, 1);
  await wb.page.handleBindSingleArm();
  assert.equal(env.calls.createModule.length, 0);
  wb.page.handleConnectionChanged({ detail: { revision: 2 } });
  assert.equal(wb.page.sessionBusy.value, false);
  env.setRevision(2);
  await wb.page.handleBindSingleArm();
  assert.equal(env.calls.createModule.length, 1);
  pending.resolve({ valid: true, session });
  await resume;
  assert.equal(wb.navigations.length, 0);
  assert.equal(env.sessionStore.tabWorkflow.sessionId, 'sess-1');
});

for (const sessionHoldEnabled of [false, true]) {
  test(`new login isolates old resume URL, held server state and pending drawing (hold=${sessionHoldEnabled})`, async t => {
    const pending = deferred();
    const env = createTabEnv(t, { sessionHoldEnabled, coordinateBehavior: () => pending.promise });
    const user = evaluate(read('../src/stores/user.ts'), {
      vue, pinia, './debugSettings': debugModule, './fineTuningSession': env.sessionModule,
    }, { localStorage: env.localStore }).useUserStore(env.container);
    const login = account => user.setUserInfo({ account, token: 'synthetic-' + account, typeId: 1, updateTime: '' });
    login('A');
    const requests = [];
    const api = evaluate(read('../src/api/session.ts'), {
      '@/stores/fineTuningSession': env.sessionModule,
      '@/utils/request': { default: async ({ url }) => {
        requests.push([user.account, url]);
        const session = makeSession({ id: 'sess-1' });
        return { data: { session, latest: session, valid: true, reason: null } };
      } },
    });
    Object.assign(env.sessionApi, api);
    const wb = await env.mountWorkbench();
    await wb.page.handleBindSingleArm();
    await wb.page.goStep2();
    wb.page.selectedDrawingKey.value = 'database:7';
    const epoch = user.loginEpoch();
    const dispatch = wb.page.handleDispatchDrawing();
    env.sessionStore.saveSnapshot('sess-1', { old: true });
    assert.equal((await api.resumeControlSession('sess-1', 1800)).data.valid, true);
    login('B');
    assert.equal(user.loginEpoch(), epoch + 1);
    assert.deepEqual(env.snapshotStore.dump(), {});
    wb.unmount();
    const back = await env.mountWorkbench({ step: '2', session: 'sess-1' });
    assert.equal(back.page.activeStep.value, 1);
    assert.equal(back.page.totalBoundArms.value, 0);
    assert.equal(back.page.heldSession.value, null);
    assert.equal(env.sessionStore.tabWorkflow, null);
    const state = (await api.getControlSession(1800)).data;
    assert.equal(state.session, null);
    assert.equal(state.latest, null);
    assert.equal((await api.resumeControlSession('sess-1', 1800)).data.valid, false);
    assert.deepEqual(requests.filter(([,url]) => url.endsWith('/resume')), [['A', '/control/session/sess-1/resume']]);
    env.sessionStore.upsertTabWorkflow({ sessionId: 'new-B', step: 1, bindings: [] });
    pending.resolve({ code: 200, views: { top: '/offline' } });
    await dispatch;
    assert.equal(env.sessionStore.tabWorkflow.sessionId, 'new-B');
    assert.equal(env.sessionStore.tabWorkflow.step, 1);
    assert.equal(wb.timers.size, 0);
    assert.deepEqual(env.snapshotStore.dump(), {});
    user.clearUser();
    assert.equal(env.sessionStore.tabWorkflow, null);
    for (const key of ['account', 'token', 'role', 'nickname', 'avatar', 'updateTime']) {
      assert.equal(env.localStore.getItem(key), null);
    }
  });
}
