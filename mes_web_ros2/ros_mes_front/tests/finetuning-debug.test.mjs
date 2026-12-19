import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import test from 'node:test';
import { parse } from '@vue/compiler-sfc';
import ts from 'typescript';
import * as vue from 'vue';
import * as pinia from 'pinia';

// 执行实际组件和状态仓库；API/浏览器连接使用替身，不访问设备或项目数据库。
function evaluate(source, dependencies, globals = {}, bindings = '') {
  const script = ts.transpileModule(source.replaceAll('import.meta.env', '({})'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText;
  const module = { exports: {} };
  vm.runInNewContext(script + '\n' + bindings, {
    module, exports: module.exports, ...globals,
    require(name) {
      if (name in dependencies) return dependencies[name];
      throw new Error(`Unexpected dependency: ${name}`);
    },
  });
  return module.exports;
}

const read = path => fs.readFileSync(new URL(path, import.meta.url), 'utf8');
const debugModule = evaluate(read('../src/stores/debugSettings.ts'), { vue, pinia });
const encoding = evaluate(read('../src/api/deviceEncoding.ts'), {});
const feedbackState = evaluate(read('../src/api/feedbackState.ts'), {});
const drawingBaseline = evaluate(read('../src/api/drawingBaseline.ts'), {});
const tuningTotals = evaluate(read('../src/api/tuningTotals.ts'), {});
const { descriptor } = parse(read('../src/components/Main/ModulePage/FineTuningPage.vue'));
const bindings = `Object.assign(module.exports, {
  isReady, busy, loading, initConfig, draftInitConfig, initDialogVisible,
  pressureMode, pressureRegistration, pressureNotice, pressureSaveBlocked, retryPressureRegistration,
  feedbackSimulated,
  armList, armProfiles, armIdList, selectedArmRowId, imuFeedback, pointCloudViews,
  confirmInitConfig, handleArmSwitch, handleSaveConfig, confirmAdjustments, calibrateMode,
  batchState, pollBatch, interruptBatch, acknowledgeBatch, openConfiguration, connectionChanged, resetControlState,
  applyFeedback, deviceFaults, openDrawingDialog, togglePointCloudViews, switchToBoundArm, stepProgressInfo,
  confirmedSeg, feedbackMarks, feedbackClock, feedbackConnected, fieldStatus, displayFeedback, ackEvents, deviceEvents,
  relativeAxisValue, displayAxisFeedback, axisFeedbackLabel, finetuningPreflightEnabled,
  displayAxisInitial, displayAxisTarget, displayAxisCurrent, axisInitialVisible, axisCurrentLabel, axisBaselineLocked,
  stepChain, canMarkOutcome, markOutcome, batchDetailLines, outcomeLabels, outcomeLabelOf, outcomeBusy,
  displayAxisTotal, displayAxisActualTotal, tuningTotals, applyBatch,
  drawingBaselines, activeDrawingBaseline, drawingBaselineLabel, displayDrawingReference,
  endSession, activeSession, resumedFromSession, tryResumeSession, persistSnapshot, drawingList, confirmedUnitIds,
  stopAxis, clearLocalStops, hasLocalStop, moduleHolds, localStopText, stopHolds, loadStopHolds, axisStopOptions,
});
Object.defineProperty(module.exports, 'isDebugMode', { get: () => isDebugMode.value });`;

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

// 内存版 Storage：lib.dom 的实现不参与测试，行为需与浏览器一致（含 key/index/length）
function memoryStorage(seed = {}) {
  const map = new Map(Object.entries(seed).map(([key, value]) => [key, String(value)]));
  return {
    getItem: key => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => { map.set(key, String(value)); },
    removeItem: key => { map.delete(key); },
    key: index => Array.from(map.keys())[index] ?? null,
    clear: () => map.clear(),
    get length() { return map.size; },
    dump: () => Object.fromEntries(map),
  };
}

const ARM1_ROW_ID = 101;
const ARM2_ROW_ID = 105;
const ARM1_ID = 21;
const ARM2_ID = 22;
const DEFAULT_V2_UNITS = [
  { Unit_id: ARM1_ROW_ID, Module_id: 0, Arm_id: ARM1_ID },
  { Unit_id: ARM2_ROW_ID, Module_id: 0, Arm_id: ARM2_ID },
];

const pressureRow = (overrides = {}) => ({
  Sensor_id: 106, Module_id: 0, Arm_id: 21, Device_id: 31, Unit_address: 0,
  Sensor_descript: '压力传感器', Is_read: 1, Del_flag: false, ...overrides,
});
const pressureFrame = (overrides = {}) => ({
  data_type: 'pressure_sensor', module_id_space: 'seg', module_id: 0, device_id: 31,
  position: 1.2, position_valid: true, simulated: false, ...overrides,
});

function batch(overrides = {}) {
  return { id: 'batch-test', request_id: 'request-test', module_id: 0, unit_id: ARM1_ID, seg: 0,
    status: 'executing', target_locked: true, message: 'waiting', steps: [
      { parameter_name: 'rotation', device_id: 1, position: 2, status: 'sent_unconfirmed' },
      { parameter_name: 'swing', device_id: 2, position: 1, status: 'pending' },
    ], ...overrides };
}

function completedBatch(overrides = {}) {
  const response = batch({ ...overrides, status: 'completed', target_locked: false });
  return { ...response, steps: response.steps.map(step => ({ ...step, status: 'completed' })) };
}

function setup(t, options = {}) {
  const container = options.container || pinia.createPinia();
  pinia.setActivePinia(container);
  const settings = debugModule.useDebugSettingsStore(container);
  if (options.debug !== undefined) settings.skipDrawingBinding = options.debug;
  const calls = { drawings: 0, confirms: [], coordinates: [], saves: [], adjusts: [], events: [], sockets: [], polls: 0, interrupts: 0, acknowledgements: 0, sessions: 0, resumes: 0, closes: 0, stops: [], holdReads: 0, holdClears: [] };
  let latestBatch;
  const warnings = [], errors = [], messages = [], navigations = [], mounted = [], unmounted = [];
  let now = 1000;
  const timers = new Map();
  const timeouts = new Map(), windowEvents = new Map();
  let timeoutSequence = 0;
  const units = options.units || DEFAULT_V2_UNITS;
  const api = {
    async getUnitsByDeviceApi(seg) {
      calls.unitsFor = seg;
      calls.unitsHistory = calls.unitsHistory || [];
      calls.unitsHistory.push(seg);
      return { data: typeof options.unitsBySeg === 'function' ? options.unitsBySeg(seg) : (options.unitsByDevice?.[seg] ?? units) };
    },
    async getDrawingListApi() {
      calls.drawings++;
      if (options.failDrawings) throw new Error('drawing service unavailable');
      return { data: options.noDrawings ? [] : options.drawings || [{ drawingId: 7, drawingName: 'drawing' }] };
    },
    async getSensorsByUnitApi(rowId, suppressErrorMessage) {
      (calls.sensorRequests ??= []).push({ rowId, suppressErrorMessage });
      if (options.sensors) return options.sensors(rowId);
      if (options.noSensors) return { data: [] };
      const allUnits = options.unitsByDevice ? Object.values(options.unitsByDevice).flat() : units;
      const matched = allUnits.find(u => Number(u.Unit_id ?? u.id) === Number(rowId));
      if (!matched) return { data: [] };
      const armId = Number(matched.Arm_id ?? matched.Unit_ID);
      return { code: 200, data: [pressureRow({
        Sensor_id: 100 + rowId, Module_id: matched.Module_id ?? 0, Arm_id: armId,
        Device_id: 30 + encoding.armIndexFromUnitId(armId),
      })] };
    },
    async createModule(payload) {
      calls.confirms.push(payload);
      calls.events.push('confirm');
      if (options.confirm) return options.confirm(payload);
      return { code: 200, data: { seg: options.seg ?? 0, confirmations: payload.unit_ids.map(unit_id => ({ unit_id, confirmed: true })) } };
    },
    async sendCoordination(payload) {
      calls.coordinates.push(payload);
      calls.events.push('drawing');
      if (options.coordinate) return options.coordinate(payload);
      return { code: 200, views: { front: '/api/coordination/views/front' } };
    },
    async submitFineTuningBatch(payload) {
      calls.adjusts.push(payload);
      if (options.adjust) return options.adjust(payload);
      latestBatch = { ...payload, id: 'test-batch', seg: 0, status: 'completed', message: 'completed', target_locked: false,
        simulated: Boolean(options.noRosDebug), steps: payload.adjustments.map(item => ({ ...item, device_id: 1, status: 'completed' })) };
      return { code: 200, data: latestBatch };
    },
    async getActiveFineTuningBatch(moduleId, unitId) { return { data: options.active ? await options.active(moduleId, unitId) : null }; },
    async getFineTuningBatch(id) { calls.polls++; return { data: options.poll ? await options.poll(id) : latestBatch }; },
    async getFineTuningBatchByRequest(id) { calls.polls++; return { data: options.byRequest ? await options.byRequest(id) : latestBatch }; },
    async interruptFineTuningBatch() { calls.interrupts++; return { data: { ...latestBatch, ...options.batch, status: 'uncertain', target_locked: true, message: 'stopped' } }; },
    async acknowledgeFineTuningBatch() { calls.acknowledgements++; return { data: { ...latestBatch, ...options.batch, status: 'closed', target_locked: false, message: 'closed' } }; },
    async markFineTuningAxisOutcome(id, parameterName, noMotion) {
      calls.outcomes = calls.outcomes || [];
      calls.outcomes.push({ id, parameterName, noMotion });
      if (options.outcome) return options.outcome(id, parameterName, noMotion);
      return { code: 200, message: 'ok', data: { ...latestBatch, ...options.batch, status: 'completed', target_locked: false,
        steps: (latestBatch?.steps || []).map(step => step.parameter_name === parameterName
          ? { ...step, outcome: noMotion ? 'no_motion' : 'moved' } : step) } };
    },
    async saveFineTuningConfig(payload) {
      calls.saves.push(payload);
      if (options.save) return options.save(payload);
      return { code: 200, data: { config: payload } };
    },
  };
  class FeedbackSocket {
    constructor(url) { this.url = url; calls.sockets.push(this); }
    close() { this.onclose?.(); }
    receive(data) { this.onmessage({ data: JSON.stringify(data) }); }
  }
  // localStorage 存会话保持偏好，sessionStorage 存各臂界面快照
  const storage = () => {
    const map = new Map();
    return {
      getItem: key => (map.has(key) ? map.get(key) : null),
      setItem: (key, value) => { map.set(key, String(value)); },
      removeItem: key => { map.delete(key); },
      key: index => Array.from(map.keys())[index] ?? null,
      clear: () => map.clear(),
      get length() { return map.size; },
    };
  };
  const localStore = options.localStorage || storage();
  const snapshotStore = options.sessionStorage || storage();
  // 会话保持偏好从 localStorage 读取，因此 store 必须在本例的 Storage 上下文中求值
  const sessionModule = evaluate(read('../src/stores/fineTuningSession.ts'), { vue, pinia },
    { localStorage: localStore, sessionStorage: snapshotStore });
  if (options.tabWorkflow) {
    sessionModule.useFineTuningSessionStore(container).upsertTabWorkflow(options.tabWorkflow);
  }
  const scope = vue.effectScope();
  t.after(() => { unmounted.forEach(callback => callback()); scope.stop(); });
  const routeQuery = { ...(options.query || { module_id: 0, device_id: 0, x: 1, y: 1 }) };
  let workbenchResume = null;
  const page = scope.run(() => evaluate(descriptor.scriptSetup.content, {
    vue: { ...vue, onMounted(callback) { mounted.push(callback); }, onBeforeUnmount(callback) { unmounted.push(callback); } },
    'vue-router': {
      useRoute: () => ({ query: routeQuery }),
      useRouter: () => ({ push: target => navigations.push(target), replace: target => navigations.push(target) }),
    },
    'element-plus': { ElMessageBox: { confirm: async () => { if (options.cancelAcknowledge) throw new Error('cancel'); } }, ElMessage: { success: text => messages.push(['success', text]), info: text => messages.push(['info', text]), warning: text => warnings.push(text), error: text => errors.push(text) } },
    '@element-plus/icons-vue': { ArrowLeft: {} },
    '@/api/rosApi': { ...api, async getFineTuningDrawingOptions() {
      const result = await api.getDrawingListApi();
      return { data: options.drawingMode === 'mock' ? [{ drawingId: null, drawingName: '内置模拟图纸', drawingSource: 'builtin_mock' }, ...result.data] : result.data };
    } },
    '@/api/connectionSettings': { async getConnectionSettings() { return { data: {
      revision: options.connectionRevision ?? 0, drawing_mode: settings.skipDrawingBinding ? 'skip' : options.drawingMode || 'real',
      ros_mode: options.rosMode ?? 'real', pressure_mode: options.pressureMode,
      finetuning_preflight_enabled: options.preflightEnabled,
    } }; } },
    '@/api/noRosDebug': { noRosDebug: Boolean(options.noRosDebug) },
    '@/api/session': {
      SESSION_REASON_LABELS: { closed: '已结束', superseded: '已被新的握手取代', connection_changed: '连接设置已变更', expired: '已超过保持时长', missing: '没有可续接的记录' },
      async getControlSession() {
        calls.sessions++;
        return { data: options.sessionState ? options.sessionState() : { session: null, latest: null, reason: null } };
      },
      async resumeControlSession(id) {
        calls.resumes++;
        if (options.resume) return { data: options.resume(id) };
        if (workbenchResume) return { data: workbenchResume(id) };
        return { data: { valid: false, reason: 'missing', session: null } };
      },
      async closeControlSession(id) { calls.closes++; return { data: { id } }; },
    },
    '@/api/localStop': {
      async requestLocalStop(payload) {
        calls.stops.push(payload);
        if (options.stop) return options.stop(payload);
        return { code: 200, message: '局部停指令已发送；设备是否停止待确认', data: {
          id: 1, mode: 'real', scope: payload.scope, module_id: payload.module_id,
          device_id: payload.device_id ?? null, state: 'sent', message: null,
          created_at: null, cleared_at: null, cleared_reason: null, active: true, simulated: false } };
      },
      async getLocalStopHolds() {
        calls.holdReads++;
        return { data: { mode: 'real', holds: options.holds ? options.holds() : [] } };
      },
      async clearLocalStopHolds(moduleId) {
        calls.holdClears.push(moduleId);
        return { data: { module_id: moduleId, cleared: 1 } };
      },
    },
    '@/stores/fineTuningSession': sessionModule,
    '@/api/deviceEncoding': encoding,
    '@/api/feedbackState': feedbackState,
    '@/api/drawingBaseline': drawingBaseline,
    '@/api/tuningTotals': tuningTotals,
    '@/stores/debugSettings': debugModule,
  }, {
    window: { location: { protocol: 'http:', host: 'localhost' },
      addEventListener(name, callback) { windowEvents.set(name, callback); },
      removeEventListener(name) { windowEvents.delete(name); },
    },
    performance: { now: () => now },
    setInterval(callback) { const id = timers.size + 1; timers.set(id, callback); return id; },
    clearInterval(id) { timers.delete(id); },
    setTimeout(callback, delay = 0) {
      const id = ++timeoutSequence;
      timeouts.set(id, { callback, due: now + delay });
      return id;
    },
    clearTimeout(id) { timeouts.delete(id); },
    localStorage: localStore, sessionStorage: snapshotStore,
    WebSocket: FeedbackSocket, console: { warn() {}, error() {}, log() {} },
  }, bindings));
  return { page, calls, settings, warnings, errors, messages, navigations, timers, storages: { local: localStore, session: snapshotStore },
    options, routeQuery, setWorkbenchSession: (fn) => { workbenchResume = fn; },
    sessionSettings: () => sessionModule.useFineTuningSessionStore(container),
    advance(milliseconds) { now += milliseconds; timers.forEach(callback => callback()); },
    elapseWithoutTimers(milliseconds) { now += milliseconds; },
    flushTimeouts() {
      for (const [id, timeout] of timeouts) {
        if (timeout.due > now) continue;
        timeouts.delete(id);
        timeout.callback();
      }
    },
    windowEvents,
    mount: () => mounted[0]() };
}

async function enter(harness, arms = [ARM1_ROW_ID]) {
  const allUnits = harness.options.units || DEFAULT_V2_UNITS;
  const unitIds = arms.map(rowId => {
    const matched = Array.isArray(allUnits)
      ? allUnits.find(u => Number(u.Unit_id ?? u.id) === Number(rowId))
      : null;
    if (matched) return Number(matched.Arm_id ?? matched.Unit_ID);
    return 20 + Number(rowId);
  });
  const seg = harness.options.seg ?? 0;
  const rawModule = harness.routeQuery.module_id;
  const parsedModule = encoding.parseSeg(rawModule);
  const modId = parsedModule !== null ? parsedModule : 0;
  const devId = harness.routeQuery.device_id !== undefined ? Number(harness.routeQuery.device_id) : modId;
  const session = {
    id: 'session-1',
    module_id: modId,
    device_id: devId,
    x: 1,
    y: 1,
    seg,
    unit_ids: unitIds,
    bindings: [{ module_id: modId, device_id: devId, x: 1, y: 1, seg, unit_ids: unitIds }],
    connection_revision: harness.options.connectionRevision ?? null,
    creator_id: 1,
    created_at: '2026-12-01T00:00:00Z',
    last_active_at: '2026-12-01T00:00:00Z',
    expires_at: null,
    invalidated_at: null,
    invalid_reason: null,
  };
  harness.setWorkbenchSession(() => ({ valid: true, reason: null, session }));
  harness.sessionSettings().upsertTabWorkflow({
    sessionId: 'session-1',
    connectionRevision: session.connection_revision,
    bindings: session.bindings,
    step: 3,
  });
  harness.routeQuery.session = 'session-1';
  harness.routeQuery.from_workbench = '1';
  await harness.mount();
  if (!harness.page.isDebugMode) {
    harness.page.openDrawingDialog();
    await harness.page.confirmInitConfig();
  }
}

function relativeBatch(payload, starts) {
  const parameters = ['rotation', 'swing', 'telescopic'];
  const armIdx = encoding.armIndexFromUnitId(payload.unit_id) || 1;
  return batch({
    ...payload, id: payload.request_id, status: 'completed', target_locked: false,
    steps: payload.adjustments.map(item => ({
      ...item, device_id: (armIdx - 1) * 3 + parameters.indexOf(item.parameter_name) + 1,
      status: 'completed', start_position: starts[item.parameter_name],
      expected_position: starts[item.parameter_name] + item.position,
    })),
  });
}

function drawingArmFeedback(harness, arm, positions) {
  const kinds = ['rotation_axis_encoder', 'swing_axis_encoder', 'telescope_axis_encoder'];
  positions.forEach((position, index) => harness.page.applyFeedback({
    module_id: 0, device_id: (arm - 1) * 3 + index + 1, data_type: kinds[index], position,
  }));
}

function drawingStillness(harness, arms, seconds = 10) {
  for (let second = 0; second < seconds; second++) {
    harness.elapseWithoutTimers(1000);
    for (const [arm, positions] of arms) drawingArmFeedback(harness, arm, positions);
    harness.advance(0);
  }
}

async function lockTotalsBaseline(h, arms = [[1, [47.25, 6, 9]]]) {
  for (const [arm, positions] of arms) {
    drawingArmFeedback(h, arm, positions.map(value => value - 1));
    drawingArmFeedback(h, arm, positions);
  }
  drawingStillness(h, arms);
}

function crossModuleDrawingFixture() {
  const a = { module_id: 0, module_row_id: 100, device_id: 100, x: 1, y: 1, seg: 0, arm_ids: [21, 22], unit_ids: [21, 22] };
  const b = { module_id: 1, module_row_id: 101, device_id: 101, x: 2, y: 1, seg: 1, arm_ids: [21, 22], unit_ids: [21, 22] };
  const session = heldSession({ ...a, bindings: [a, b] });
  const unitsByDevice = {
    0: [{ Unit_id: 1, Module_id: 0, Arm_id: 21 }, { Unit_id: 2, Module_id: 0, Arm_id: 22 }],
    1: [{ Unit_id: 3, Module_id: 1, Arm_id: 21 }, { Unit_id: 4, Module_id: 1, Arm_id: 22 }],
  };
  const snapshot = { sharedDrawingId: 7, sharedDrawingSource: 'database', crossModuleDrawingBaselines: {}, tuningTotals: {} };
  for (const binding of [a, b]) {
    const baselines = snapshot.crossModuleDrawingBaselines[binding.module_id] = {};
    for (const uid of binding.unit_ids) {
      const baseline = drawingBaseline.createDrawingBaseline({ generation: 'wb-new', unitId: uid, seg: binding.seg,
        connectionRevision: session.connection_revision, drawingId: 7, drawingSource: 'database' });
      baselines[uid] = { ...baseline, confirmed: true, motionObserved: true, status: 'locked', values: [100, 20, 30] };
      snapshot.tuningTotals[`${binding.module_id}:${binding.seg}:${uid}`] = tuningTotals.newTuningTotals(baseline.generation);
    }
  }
  return { a, b, session, snapshot, unitsByDevice };
}

test('workbench drawing totals follow matching modules and multiple arms through switching, resume and redraw', async t => {
  const { a, b, session, snapshot, unitsByDevice } = crossModuleDrawingFixture();
  const key = 'mes.finetuning.session.snapshot.session-1';
  const sessionStorage = memoryStorage({ [key]: JSON.stringify(snapshot) });
  let recoveredBatch;
  const options = { unitsByDevice, localStorage: memoryStorage(SESSION_SETTINGS), sessionStorage,
    resume: () => ({ valid: true, session }),
    active: (moduleId, unitId) => moduleId === b.module_id && unitId === 22 ? recoveredBatch : null };
  const h = setup(t, { ...options, query: { module_id: 0, session: session.id, from_workbench: '1', drawing_id: 7 },
    adjust: payload => ({ data: { ...relativeBatch(payload, { rotation: 100 }), seg: payload.module_id } }) });
  await h.mount();
  const move = async (page, delta, expected) => {
    page.armList.device[0].adjust = delta;
    await page.confirmAdjustments();
    assert.equal(page.displayAxisTotal(0), expected);
  };
  await move(h.page, 4, '+4.00°');
  await h.page.switchToBoundArm(a, 22);
  await move(h.page, 6, '+6.00°');
  await h.page.switchToBoundArm(b, 21);
  await move(h.page, 5, '+5.00°');
  await h.page.switchToBoundArm(b, 22);
  await move(h.page, 8, '+8.00°');
  await h.page.switchToBoundArm(a, 21);
  assert.equal(h.page.displayAxisTotal(0), '+4.00°');
  await h.page.switchToBoundArm(a, 22);
  assert.equal(h.page.displayAxisTotal(0), '+6.00°');
  h.page.persistSnapshot();

  const resumed = setup(t, { ...options, query: { module_id: 1, session: session.id, from_workbench: '1' } });
  await resumed.mount();
  assert.equal(resumed.page.activeDrawingBaseline.value.seg, 1);
  assert.equal(resumed.page.displayAxisTotal(0), '+5.00°');
  await resumed.page.switchToBoundArm(b, 22);
  assert.equal(resumed.page.displayAxisTotal(0), '+8.00°');
  await resumed.page.switchToBoundArm(a, 21);
  assert.equal(resumed.page.displayAxisTotal(0), '+4.00°');

  resumed.page.openDrawingDialog();
  await resumed.page.confirmInitConfig();
  const generation = resumed.page.activeDrawingBaseline.value.generation;
  assert.notEqual(generation, 'wb-new');
  recoveredBatch = batch({ id: 'unseen-old', request_id: 'unseen-old', module_id: 1, unit_id: 22, seg: 1,
    steps: [{ parameter_name: 'rotation', device_id: 4, position: 12, status: 'uncertain' }] });
  await resumed.page.switchToBoundArm(b, 22);
  assert.equal(resumed.page.activeDrawingBaseline.value.generation, generation);
  assert.equal(resumed.page.displayAxisTotal(0), '+0.00°');
  assert.equal(resumed.page.batchState.value.id, recoveredBatch.id);
  resumed.page.applyBatch(completedBatch(recoveredBatch));
  assert.equal(resumed.page.displayAxisTotal(0), '+0.00°');
});

test('a matching drawing with missing totals and a mismatched drawing generation both keep the total unknown', async t => {
  const { b, session, snapshot, unitsByDevice } = crossModuleDrawingFixture();
  delete snapshot.tuningTotals['1:1:21'];
  snapshot.tuningTotals['1:1:22'].generation = 'old-drawing';
  const key = 'mes.finetuning.session.snapshot.session-1';
  const h = setup(t, { unitsByDevice, sessionStorage: memoryStorage({ [key]: JSON.stringify(snapshot) }),
    tabWorkflow: { sessionId: session.id, step: 3, bindings: session.bindings },
    resume: () => ({ valid: true, session }), query: { module_id: 0, session: session.id, from_workbench: '1', drawing_id: 7 } });
  await h.mount();
  for (const uid of b.unit_ids) {
    await h.page.switchToBoundArm(b, uid);
    assert.equal(h.page.activeDrawingBaseline.value.generation, 'wb-new');
    h.page.applyBatch(completedBatch({ module_id: 1, unit_id: uid, seg: 1 }));
    assert.equal(h.page.displayAxisTotal(0), '—');
  }
});

test('with session hold off, an old workbench handoff cannot show zero after the page is recreated', async t => {
  const { b, session, snapshot, unitsByDevice } = crossModuleDrawingFixture();
  const key = 'mes.finetuning.session.snapshot.session-1';
  const options = { unitsByDevice, sessionStorage: memoryStorage({ [key]: JSON.stringify(snapshot) }),
    tabWorkflow: { sessionId: session.id, step: 3, bindings: session.bindings },
    resume: () => ({ valid: true, session }), query: { module_id: 0, session: session.id, from_workbench: '1', drawing_id: 7 } };
  const first = setup(t, options);
  await first.mount();
  await first.page.switchToBoundArm(b, 21);
  first.page.applyBatch(completedBatch({ module_id: 1, unit_id: 21, seg: 1 }));
  assert.equal(first.page.displayAxisTotal(0), '+2.00°');

  const next = setup(t, options);
  await next.mount();
  await next.page.switchToBoundArm(b, 21);
  assert.equal(next.page.activeDrawingBaseline.value.generation, 'wb-new');
  assert.equal(next.page.displayAxisTotal(0), '—');
});

test('live progress follows J3 feedback between polls and ignores a delayed batch position', async t => {
  const delayedPoll = deferred();
  const moving = batch({ steps: [{
    parameter_name: 'telescopic', device_id: 3, status: 'sent_unconfirmed', phase: 'moving',
    start_position: 16.33, expected_position: 1.33, position: -15, last_position: 12.98,
  }] });
  const h = setup(t, { poll: () => delayedPoll.promise });
  await enter(h);
  await lockTotalsBaseline(h, [[1, [47.25, 6, 16.33]]]);
  h.page.applyBatch(moving);
  const progress = () => h.page.stepProgressInfo(h.page.batchState.value.steps[0]);
  assert.match(progress().summary, /12\.98 \/ 1\.33mm/);
  assert.equal(progress().percent, 22);
  const polling = h.page.pollBatch();
  h.calls.sockets[0].receive({ module_id: 0, device_id: 3, data_type: 'telescope_axis_encoder', position: 10.47 });
  assert.equal(h.page.displayAxisCurrent(2), '10.47');
  assert.match(progress().summary, /10\.47 \/ 1\.33mm/);
  assert.equal(progress().percent, 39);
  delayedPoll.resolve(moving);
  await polling;
  assert.match(progress().summary, /10\.47 \/ 1\.33mm/);
  assert.equal(progress().percent, 39);
  assert.equal(h.calls.polls, 1);
});

test('live progress uses the same relative angle as the upper readout and respects movement direction and ROS2 ISO started_at', async t => {
  const h = setup(t, { debug: true, units: [{ Unit_id: ARM1_ROW_ID, Module_id: 0, Arm_id: ARM1_ID }] });
  await enter(h);
  const startedAtSec = 1797178200;
  const startedAtIso = new Date(startedAtSec * 1000).toISOString();
  const moving = batch({ unit_id: 21, steps: [{
    parameter_name: 'rotation', device_id: 1, status: 'sent_unconfirmed', phase: 'waiting_start',
    start_position: 42, expected_position: 52, position: 10, last_position: 42, started_at: startedAtIso,
  }] });
  const receive = (position, time_id, overrides = {}) => h.calls.sockets[0].receive({
    module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position, time_id, ...overrides,
  });
  const progress = () => h.page.stepProgressInfo(h.page.batchState.value.steps[0]);
  h.page.applyBatch(moving);
  assert.equal(progress().phaseLabel, '等待起步');
  assert.equal(progress().percent, null);
  receive(51, startedAtSec - 1);
  assert.match(progress().summary, /0\.00 \/ 10\.00° · 批次采样/);
  assert.equal(h.page.displayAxisCurrent(0), '—');
  receive(46, startedAtSec + 0.5);
  assert.match(progress().summary, /4\.00 \/ 10\.00°/);
  assert.equal(progress().percent, null);
  h.page.applyBatch({ ...moving, steps: [{ ...moving.steps[0], phase: 'moving' }] });
  receive(41, startedAtSec + 1);
  assert.equal(progress().percent, 0);
  receive(46, startedAtSec + 2);
  for (const override of [{ module_id: 7 }, { device_id: 4 }, { device_id: 2 }, { position_valid: false }]) {
    receive(50, startedAtSec + 3, override);
  }
  receive(43, startedAtSec + 1.5);
  assert.equal(h.page.displayAxisCurrent(0), '4.00');
  assert.match(progress().summary, /4\.00 \/ 10\.00°/);
  assert.equal(progress().percent, 40);
  receive(45, startedAtSec + 3);
  assert.equal(progress().percent, 30);
  receive(55, startedAtSec + 4);
  assert.equal(progress().percent, 99);
  h.calls.sockets[0].receive({ module_id: 0, device_id: 1, data_type: 'arrive_notification',
    angle: 5200, pos_error: 0, status_bits: 4, flags: 1, time_id: startedAtSec + 5 });
  assert.equal(h.page.displayAxisCurrent(0), '10.00');
  assert.match(progress().summary, /10\.00 \/ 10\.00°/);
  assert.equal(progress().percent, 99);
  assert.equal(progress().phaseLabel, '运动中');
  assert.equal(h.page.batchState.value.status, 'executing');
});

test('live progress marks missing and expired feedback and scopes samples to the current step and batch', async t => {
  const h = setup(t, { debug: true, connectionRevision: 7, batch: batch() });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  const rotation = { parameter_name: 'rotation', device_id: 1, status: 'sent_unconfirmed', phase: 'moving',
    start_position: 10, expected_position: 5, position: -5, started_at: 100 };
  const swing = { parameter_name: 'swing', device_id: 2, status: 'pending',
    start_position: 30, expected_position: 35, position: 5 };
  const receive = (device_id, position, time_id, connection_revision = 7) => h.page.applyFeedback({
    module_id: 0, device_id, data_type: 'axis_encoder', position, time_id, connection_revision,
  });
  const progress = (index = 0) => h.page.stepProgressInfo(h.page.batchState.value.steps[index]);
  receive(1, 8, 99);
  h.page.applyBatch(batch({ steps: [rotation, swing] }));
  assert.match(progress().summary, /等待位置反馈 · 目标 -5\.00°/);
  assert.equal(progress().percent, null);
  receive(1, 6, 101, 6);
  assert.match(progress().summary, /等待位置反馈/);
  receive(1, 7, 102);
  assert.equal(progress().percent, 60);
  h.advance(3000);
  h.page.applyBatch(batch({ steps: [{ ...rotation, last_position: 9 }, swing] }));
  assert.match(progress().summary, /等待新的位置反馈/);
  assert.equal(progress().percent, null);
  receive(1, 6, 103);
  assert.equal(progress().percent, 80);

  const completedRotation = { ...rotation, status: 'completed', observed_angle: 5.1,
    completion_evidence: 'run_arrive_idle' };
  h.page.applyBatch(batch({ steps: [completedRotation, { ...swing, status: 'sent_unconfirmed', phase: 'moving', started_at: 104 }] }));
  assert.equal(progress(), null);
  assert.match(h.page.stepChain(h.page.batchState.value.steps[0]), /到位实测 5\.10°/);
  assert.match(h.page.batchDetailLines.value[0], /完成证据 运行\+到位\+空闲/);
  receive(1, 5, 105);
  assert.match(progress(1).summary, /等待位置反馈/);
  receive(2, 32, 106);
  assert.equal(progress(1).percent, 40);
  h.calls.sockets[0].close();
  h.advance(1000);
  h.flushTimeouts();
  h.calls.sockets[1].onopen();
  assert.match(progress(1).summary, /等待新的位置反馈/);
  await h.page.interruptBatch();
  assert.equal(progress().phaseLabel, '待核实');
  assert.equal(progress().percent, null);
  await h.page.acknowledgeBatch();
  assert.equal(h.page.batchState.value.status, 'closed');
  assert.equal(progress(), null);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.batchState.value, null);
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  h.page.applyBatch(batch({ id: 'new-batch', request_id: 'new-request', steps: [{ ...rotation, started_at: 108 }] }));
  receive(1, 5, 107);
  assert.match(progress().summary, /等待位置反馈/);
  receive(1, 9, 109);
  assert.equal(progress().percent, 20);
  h.page.applyBatch(batch({ id: 'new-batch', request_id: 'new-request', status: 'completed', target_locked: false,
    steps: [completedRotation] }));
  assert.equal(progress(), null);
  assert.match(h.page.stepChain(h.page.batchState.value.steps[0]), /到位实测 5\.10°/);
  h.page.applyBatch(batch({ id: 'another-batch', request_id: 'another-request', steps: [{ ...rotation, last_position: 9 }] }));
  assert.match(progress().summary, /批次采样/);
  h.page.connectionChanged();
  assert.equal(progress(), null);
});

test('uncertain progress retains the frozen target and trusted history while ignoring later frames', async t => {
  const step = { parameter_name: 'rotation', device_id: 1, status: 'sent_unconfirmed', phase: 'moving',
    start_position: 100, expected_position: 105, position: 5, started_at: 100 };
  const current = batch({ steps: [step] });
  const uncertain = { ...step, status: 'uncertain', phase: 'uncertain' };
  let terminal = { ...current, status: 'uncertain', steps: [{ ...uncertain, last_position: 101.5 }] };
  const h = setup(t, { debug: true, poll: () => terminal });
  await enter(h);
  const receive = (position, time_id) => h.page.applyFeedback({
    module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position, time_id,
  });
  const progress = () => h.page.stepProgressInfo(h.page.batchState.value.steps[0]);

  h.page.applyBatch(current);
  receive(102, 101);
  assert.equal(progress().percent, 40);
  h.page.applyFeedback({ module_id: 0, device_id: 1, data_type: 'arrive_notification',
    angle: 0, pos_error: 5, status_bits: 32, flags: 0, time_id: 102 });
  await h.page.pollBatch();
  assert.equal(progress().phaseLabel, '待核实');
  assert.match(progress().summary, /1\.50 \/ 5\.00° · 历史采样/);
  assert.equal(progress().percent, null);
  assert.equal(progress().elapsedText, '');
  terminal = { ...terminal, steps: [uncertain] };
  receive(104, 103);
  await h.page.pollBatch();
  assert.equal(h.page.displayAxisCurrent(0), '4.00');
  assert.match(progress().summary, /2\.00 \/ 5\.00° · 历史采样/);
  assert.equal(progress().percent, null);

  h.page.applyBatch({ ...terminal, id: 'missing-sample', request_id: 'missing-sample' });
  assert.match(progress().summary, /缺少位置采样 · 目标 5\.00°/);
});

test('cumulative requested and actual tuning span multiple rounds without changing targets or input semantics', async t => {
  const h = setup(t, { adjust: async payload => ({ data: relativeBatch(payload,
    { rotation: h.page.armList.device[0].current, swing: h.page.armList.device[1].current, telescopic: h.page.armList.device[2].current }) }) });
  await enter(h);
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
  assert.equal(h.page.displayAxisActualTotal(0), '—');
  await lockTotalsBaseline(h);
  assert.equal(h.page.displayAxisActualTotal(0), '+0.00°');
  h.page.armList.device[0].adjust = 10;
  assert.equal(h.page.displayAxisTotal(0), '+0.00°'); // 未发草稿不计
  await h.page.confirmAdjustments();
  assert.equal(h.page.displayAxisTotal(0), '+10.00°');
  drawingArmFeedback(h, 1, [57.10, 6, 9]);
  h.page.armList.device[0].adjust = 5;
  await h.page.confirmAdjustments();
  drawingArmFeedback(h, 1, [62.10, 6, 9]);
  assert.equal(h.page.displayAxisTotal(0), '+15.00°');
  assert.equal(h.page.displayAxisActualTotal(0), '+14.85°');
  assert.equal(h.page.displayAxisTarget(0), '62.10°'); // 原有按本批实测起点算应到，不改
  assert.equal(h.page.armList.device[0].adjust, 0);
  h.page.armList.device[0].adjust = -2;
  h.page.armList.device[1].adjust = -1.25;
  h.page.armList.device[2].adjust = 3;
  await h.page.confirmAdjustments();
  assert.equal(h.page.displayAxisTotal(0), '+13.00°');
  assert.equal(h.page.displayAxisTotal(1), '-1.25°');
  assert.equal(h.page.displayAxisTotal(2), '+3.00mm');
  drawingArmFeedback(h, 1, [60.10, 4.75, 11.9]);
  assert.equal(h.page.displayAxisActualTotal(2), '+2.90mm');
});

test('cumulative requests count completed steps once and remove steps marked not moved', async t => {
  const h = setup(t);
  await enter(h);
  await lockTotalsBaseline(h);
  const first = batch();
  h.page.applyBatch(first);
  h.page.applyBatch(first);
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
  assert.equal(h.page.displayAxisTotal(1), '+0.00°');
  assert.equal(h.page.displayAxisActualTotal(0), '+0.00°');
  const done = completedBatch(first);
  h.page.applyBatch(done);
  h.page.applyBatch(done);
  assert.equal(h.page.displayAxisTotal(0), '+2.00°');
  assert.equal(h.page.displayAxisTotal(1), '+1.00°');
  const withRotationOutcome = outcome => ({ ...done, steps: done.steps.map(step =>
    step.parameter_name === 'rotation' ? { ...step, outcome } : step) });
  h.page.applyBatch(withRotationOutcome('no_motion'));
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
  assert.equal(h.page.displayAxisTotal(1), '+1.00°');
  h.page.applyBatch(withRotationOutcome('moved'));
  assert.equal(h.page.displayAxisTotal(0), '+2.00°');
  assert.equal(h.page.displayAxisTotal(1), '+1.00°');
  h.page.applyBatch({ ...done, id: 'foreign', unit_id: 22 });
  assert.equal(h.page.displayAxisTotal(0), '+2.00°');
  h.page.applyBatch({ ...done, id: 'blocked', steps: done.steps.map(step => ({ ...step, status: 'pending' })) });
  assert.equal(h.page.displayAxisTotal(0), '+2.00°');
});

test('an uncertain five-degree request stays out of the total after partial movement and outcome changes', async t => {
  let response;
  const h = setup(t, {
    adjust: async payload => {
      const dispatched = relativeBatch(payload, { rotation: 67.25 });
      response = { ...dispatched, status: 'executing', target_locked: true,
        steps: dispatched.steps.map(step => ({ ...step, status: 'sent_unconfirmed' })) };
      return { data: response };
    },
    poll: () => response,
    outcome: (id, parameterName, noMotion) => {
      assert.equal(id, response.id);
      response = { ...response, steps: response.steps.map(step => step.parameter_name === parameterName
        ? { ...step, outcome: noMotion ? 'no_motion' : 'moved' } : step) };
      return { data: response };
    },
  });
  await enter(h);
  await lockTotalsBaseline(h);
  h.page.applyBatch(completedBatch({ id: 'previous', steps: [
    { parameter_name: 'rotation', device_id: 1, position: 20 },
  ] }));
  drawingArmFeedback(h, 1, [67.25, 6, 9]);
  h.page.armList.device[0].adjust = 5;
  await h.page.confirmAdjustments();
  assert.equal(h.page.displayAxisTotal(0), '+20.00°');
  assert.equal(h.page.busy.value, true);

  response = { ...response, status: 'uncertain', message: 'limit event',
    steps: response.steps.map(step => ({ ...step, status: 'uncertain', outcome: 'unknown' })) };
  drawingArmFeedback(h, 1, [69.25, 6, 9]);
  await h.page.pollBatch();
  assert.equal(h.page.displayAxisTotal(0), '+20.00°');
  assert.equal(h.page.displayAxisActualTotal(0), '+22.00°');
  assert.equal(h.page.busy.value, true);
  assert.equal(h.page.armList.device[0].adjust, 5);

  await h.page.markOutcome(h.page.batchState.value.steps[0], true);
  assert.equal(h.page.batchState.value.steps[0].outcome, 'no_motion');
  assert.equal(h.page.displayAxisTotal(0), '+20.00°');
  await h.page.markOutcome(h.page.batchState.value.steps[0], false);
  await h.page.pollBatch();
  assert.equal(h.page.batchState.value.steps[0].outcome, 'moved');
  assert.equal(h.page.batchState.value.steps[0].status, 'uncertain');
  assert.equal(h.page.displayAxisTotal(0), '+20.00°');
  assert.equal(h.page.displayAxisActualTotal(0), '+22.00°');
  assert.equal(h.calls.adjusts.length, 1);
});

test('a completed axis stays counted when another axis in the same batch is uncertain', async t => {
  const h = setup(t);
  await enter(h);
  await lockTotalsBaseline(h);
  const partialBatch = batch({ steps: [
    { parameter_name: 'rotation', device_id: 1, position: 2, status: 'completed' },
    { parameter_name: 'swing', device_id: 2, position: -5, status: 'sent_unconfirmed' },
    { parameter_name: 'telescopic', device_id: 3, position: 3, status: 'pending' },
  ] });
  h.page.applyBatch(partialBatch);
  assert.equal(h.page.displayAxisTotal(0), '+2.00°');
  assert.equal(h.page.displayAxisTotal(1), '+0.00°');

  const failedBatch = { ...partialBatch, status: 'uncertain', steps: partialBatch.steps.map(step =>
    step.parameter_name === 'swing' ? { ...step, status: 'uncertain', outcome: 'unknown' } : step) };
  h.page.applyBatch(failedBatch);
  h.page.applyBatch(failedBatch);
  drawingArmFeedback(h, 1, [49.25, 4, 9]);
  assert.equal(h.page.displayAxisTotal(0), '+2.00°');
  assert.equal(h.page.displayAxisTotal(1), '+0.00°');
  assert.equal(h.page.displayAxisTotal(2), '+0.00mm');
  assert.equal(h.page.displayAxisActualTotal(1), '-2.00°');
});

test('actual cumulative motion follows valid feedback while requested total stays fixed', async t => {
  const h = setup(t);
  await enter(h);
  await lockTotalsBaseline(h);
  h.page.applyBatch(completedBatch());
  for (const [position, expected] of [[48.25, '+1.00°'], [49.1, '+1.85°'], [46.25, '-1.00°']]) {
    drawingArmFeedback(h, 1, [position, 6, 9]);
    assert.equal(h.page.displayAxisActualTotal(0), expected);
    assert.equal(h.page.displayAxisTotal(0), '+2.00°');
  }
  h.page.applyFeedback({ module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: null, position_valid: false });
  assert.equal(h.page.displayAxisActualTotal(0), '-1.00°');
});

test('cumulative displays are independent per arm and redraw resets them for all rebound arms', async t => {
  const h = setup(t);
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  await lockTotalsBaseline(h, [[1, [47.25, 6, 9]], [2, [20, 3, 4]]]);
  h.page.applyBatch(completedBatch());
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
  h.page.applyBatch(batch({ id: 'arm2', unit_id: 22 }));
  drawingArmFeedback(h, 2, [21.5, 3, 4]);
  assert.equal(h.page.displayAxisActualTotal(0), '+1.50°');
  h.page.applyBatch(completedBatch({ id: 'arm2', unit_id: 22 }));
  assert.equal(h.page.displayAxisTotal(0), '+2.00°');
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  assert.equal(h.page.displayAxisTotal(0), '+2.00°');
  h.page.applyBatch(completedBatch());
  h.page.openDrawingDialog();
  await h.page.confirmInitConfig();
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
  assert.equal(h.page.displayAxisActualTotal(0), '—');
  h.page.applyBatch(completedBatch()); // 旧批次回填不混入新基准
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
});

test('withdrawing a cached outcome on another arm cannot count an old request after redraw', async t => {
  const oldBatch = completedBatch({ id: 'arm2-old', unit_id: 22, steps: [
    { parameter_name: 'rotation', device_id: 4, position: 5 },
  ] });
  const h = setup(t, {
    outcome: (id, parameterName, noMotion) => {
      assert.equal(id, oldBatch.id);
      assert.equal(parameterName, 'rotation');
      return { data: { ...oldBatch, steps: [{ ...oldBatch.steps[0], outcome: noMotion ? 'no_motion' : 'moved' }] } };
    },
  });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  await lockTotalsBaseline(h, [[1, [47.25, 6, 9]], [2, [20, 3, 4]]]);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  h.page.applyBatch(oldBatch);
  assert.equal(h.page.displayAxisTotal(0), '+5.00°');
  await h.page.markOutcome(h.page.batchState.value.steps[0], true);
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  h.page.openDrawingDialog();
  await h.page.confirmInitConfig();
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  await h.page.markOutcome(h.page.batchState.value.steps[0], false);
  assert.equal(h.page.batchState.value.steps[0].outcome, 'moved');
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
});

test('debug actual cumulative motion uses one fixed measured origin, not each new batch start', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  assert.equal(h.page.displayAxisActualTotal(0), '—');
  drawingArmFeedback(h, 1, [100, 20, 30]);
  h.page.applyBatch(batch({ steps: [{ parameter_name: 'rotation', position: 10, device_id: 1, status: 'completed', start_position: 100 }], status: 'completed', target_locked: false }));
  drawingArmFeedback(h, 1, [109.9, 20, 30]);
  h.page.applyBatch(batch({ id: 'second', steps: [{ parameter_name: 'rotation', position: 5, device_id: 1, status: 'completed', start_position: 109.9 }], status: 'completed', target_locked: false }));
  drawingArmFeedback(h, 1, [114.85, 20, 30]);
  assert.equal(h.page.displayAxisTotal(0), '+15.00°');
  assert.equal(h.page.displayAxisActualTotal(0), '+14.85°');
  h.page.connectionChanged();
  assert.equal(h.page.displayAxisTotal(0), '—');
  assert.equal(h.page.displayAxisActualTotal(0), '—');
});

test('the first dispatched debug origin survives a partial failure and the next completed request', async t => {
  const firstStep = { parameter_name: 'rotation', position: 5, device_id: 1, status: 'sent_unconfirmed', start_position: 100 };
  const h = setup(t, { debug: true, adjust: payload => ({ data: batch({ request_id: payload.request_id, steps: [firstStep] }) }) });
  await enter(h);
  drawingArmFeedback(h, 1, [98, 20, 30]);
  h.page.armList.device[0].adjust = 5;
  await h.page.confirmAdjustments();
  const first = h.page.batchState.value;
  drawingArmFeedback(h, 1, [102, 20, 30]);
  h.page.applyBatch({ ...first, status: 'uncertain', steps: [{ ...firstStep, status: 'uncertain' }] });
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
  assert.equal(h.page.displayAxisActualTotal(0), '+2.00°');

  h.page.applyBatch(completedBatch({ id: 'second', steps: [{ ...firstStep, start_position: 102 }] }));
  drawingArmFeedback(h, 1, [107, 20, 30]);
  assert.equal(h.page.displayAxisTotal(0), '+5.00°');
  assert.equal(h.page.displayAxisActualTotal(0), '+7.00°');
});

test('preflight-off debug uses the encoder position at the first submission and keeps it after switching and resuming', async t => {
  const session = heldSession({ seg: 0, connection_revision: null });
  const options = { debug: true, preflightEnabled: false, localStorage: memoryStorage(SESSION_SETTINGS),
    sessionState: () => ({ session, latest: session, reason: null }), resume: () => ({ valid: true, session }) };
  const h = setup(t, { ...options, adjust: async payload => {
    drawingArmFeedback(h, 1, [102, 20, 30]); // 后端响应前收到的动作后反馈不能成为原点。
    return { data: batch({ request_id: payload.request_id, id: 'partial', status: 'uncertain', target_locked: false,
      steps: [{ ...payload.adjustments[0], device_id: 1, status: 'uncertain', start_position: null }] }) };
  } });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  drawingArmFeedback(h, 1, [98, 20, 30]);
  drawingArmFeedback(h, 1, [100, 20, 30]);
  h.page.armList.device[0].adjust = 5;
  await h.page.confirmAdjustments();
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
  assert.equal(h.page.displayAxisActualTotal(0), '+2.00°');
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.displayAxisActualTotal(0), '—');
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  assert.equal(h.page.displayAxisActualTotal(0), '+2.00°');
  h.page.persistSnapshot();

  const resumed = setup(t, { ...options, sessionStorage: h.storages.session,
    adjust: payload => ({ data: relativeBatch(payload, { rotation: 102 }) }) });
  await resumed.mount();
  resumed.page.armList.device[0].adjust = 5;
  await resumed.page.confirmAdjustments();
  drawingArmFeedback(resumed, 1, [107, 20, 30]);
  assert.equal(resumed.page.displayAxisTotal(0), '+5.00°');
  assert.equal(resumed.page.displayAxisActualTotal(0), '+7.00°');
});

test('stale or invalid encoder feedback cannot establish a debug origin, including after resume', async t => {
  for (const reason of ['stale', 'invalid']) {
    await t.test(reason, async t => {
      const session = heldSession({ seg: 0, connection_revision: null, unit_ids: [21] });
      const options = { debug: true, preflightEnabled: false, localStorage: memoryStorage(SESSION_SETTINGS),
        sessionState: () => ({ session, latest: session, reason: null }), resume: () => ({ valid: true, session }) };
      const h = setup(t, { ...options, adjust: payload => ({ data: batch({ request_id: payload.request_id,
        status: 'uncertain', target_locked: false, steps: [{ ...payload.adjustments[0], device_id: 1, status: 'uncertain' }] }) }) });
      await enter(h);
      drawingArmFeedback(h, 1, [100, 20, 30]);
      if (reason === 'stale') h.elapseWithoutTimers(60000);
      else h.page.applyFeedback({ module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: 100, position_valid: false });
      h.page.armList.device[0].adjust = 5;
      await h.page.confirmAdjustments();
      drawingArmFeedback(h, 1, [102, 20, 30]);
      assert.equal(h.page.displayAxisActualTotal(0), '—');
      h.page.persistSnapshot();

      const resumed = setup(t, { ...options, sessionStorage: h.storages.session,
        adjust: payload => ({ data: relativeBatch(payload, { rotation: 102 }) }) });
      await resumed.mount();
      resumed.page.armList.device[0].adjust = 5;
      await resumed.page.confirmAdjustments();
      drawingArmFeedback(resumed, 1, [107, 20, 30]);
      assert.equal(resumed.page.displayAxisActualTotal(0), '—');
      assert.equal(resumed.page.displayAxisTotal(0), '+5.00°');
    });
  }
});

test('session snapshots retain cumulative totals and poll deduplication after refresh', async t => {
  const session = heldSession({ seg: 0 });
  const h = setup(t, {
    debug: true, localStorage: memoryStorage(SESSION_SETTINGS),
    confirm: payload => ({ code: 200, data: { seg: 0, connection_revision: 0,
      confirmations: payload.unit_ids.map(unit_id => ({ unit_id, confirmed: true })), session } }),
  });
  await enter(h);
  drawingArmFeedback(h, 1, [100, 20, 30]);
  const completed = batch({ status: 'completed', target_locked: false, steps: [
    { parameter_name: 'rotation', position: 10, status: 'completed', device_id: 1, start_position: 100, expected_position: 110 },
  ] });
  h.page.applyBatch(completed);
  drawingArmFeedback(h, 1, [109.85, 20, 30]);
  h.page.persistSnapshot();
  const restored = setup(t, {
    debug: true, localStorage: memoryStorage(SESSION_SETTINGS), sessionStorage: h.storages.session,
    sessionState: () => ({ session, latest: session, reason: null }), resume: () => ({ valid: true, session }),
  });
  await restored.mount();
  assert.equal(restored.page.displayAxisTotal(0), '+10.00°');
  assert.equal(restored.page.displayAxisActualTotal(0), '+9.85°');
  restored.page.applyBatch(completed, true);
  assert.equal(restored.page.displayAxisTotal(0), '+10.00°');
  assert.equal(restored.page.feedbackMarks.rotation.historical, true);
});

for (const debug of [false, true]) {
  test(`legacy ${debug ? 'debug' : 'drawing'} history stays unknown across saves and keeps its measured total`, async t => {
    const key = 'mes.finetuning.session.snapshot.session-1';
    const session = heldSession({ seg: 0, connection_revision: null, unit_ids: [21] });
    const h = setup(t, { debug });
    await enter(h);
    if (debug) drawingArmFeedback(h, 1, [100, 20, 30]);
    else await lockTotalsBaseline(h, [[1, [100, 20, 30]]]);
    h.page.applyBatch(completedBatch({ id: 'previous', steps: [
      { parameter_name: 'rotation', device_id: 1, position: 20, start_position: 100 },
    ] }));
    drawingArmFeedback(h, 1, [122, 20, 30]);
    h.page.activeSession.value = session;
    h.sessionSettings().setEnabled(true);
    h.page.persistSnapshot();

    const oldSnapshot = JSON.parse(h.storages.session.getItem(key));
    const priorTotals = oldSnapshot.tuningTotals['0:0:21'];
    assert.equal(priorTotals.schemaVersion, 2);
    delete priorTotals.schemaVersion;
    priorTotals.sent['old-failure:rotation'] = 5;
    oldSnapshot.tuningTotals = { 21: priorTotals };
    const sessionStorage = memoryStorage({ [key]: JSON.stringify(oldSnapshot) });
    const options = { debug, localStorage: memoryStorage(SESSION_SETTINGS), sessionStorage,
      sessionState: () => ({ session, latest: session, reason: null }), resume: () => ({ valid: true, session }) };
    const restored = setup(t, { ...options, query: { module_id: 0, from_workbench: '1', session: session.id } });
    await restored.mount();
    assert.equal(restored.page.displayAxisTotal(0), '—');
    assert.equal(restored.page.displayAxisActualTotal(0), '+22.00°');

    restored.page.applyBatch(completedBatch({ id: 'next', steps: [
      { parameter_name: 'rotation', device_id: 1, position: 5, start_position: 122 },
    ] }));
    drawingArmFeedback(restored, 1, [127, 20, 30]);
    assert.equal(restored.page.displayAxisTotal(0), '—');
    assert.equal(restored.page.displayAxisActualTotal(0), '+27.00°');
    restored.page.persistSnapshot();

    const resumed = setup(t, options);
    await resumed.mount();
    assert.equal(resumed.page.displayAxisTotal(0), '—');
    assert.equal(resumed.page.displayAxisActualTotal(0), '+27.00°');
  });
}

test('an empty legacy debug ledger can be safely upgraded and saved with the current counting rules', async t => {
  const key = 'mes.finetuning.session.snapshot.session-1';
  const session = heldSession({ seg: 0 });
  const snapshot = { ...snapshotOf(), tuningTotals: { 21: { generation: 'debug', origins: [100, null, null], sent: {} } } };
  const sessionStorage = memoryStorage({ [key]: JSON.stringify(snapshot) });
  const h = setup(t, { debug: true, localStorage: memoryStorage(SESSION_SETTINGS), sessionStorage,
    sessionState: () => ({ session, latest: session, reason: null }), resume: () => ({ valid: true, session }) });
  await h.mount();
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
  drawingArmFeedback(h, 1, [102, 20, 30]);
  assert.equal(h.page.displayAxisActualTotal(0), '+2.00°');
  h.page.persistSnapshot();
  assert.equal(JSON.parse(sessionStorage.getItem(key)).tuningTotals['0:0:21'].schemaVersion, 2);
});

test('missing historical cumulative data is unknown rather than a fabricated zero', async t => {
  const session = heldSession();
  const h = setup(t, { debug: true, localStorage: memoryStorage(SESSION_SETTINGS),
    sessionStorage: memoryStorage({ 'mes.finetuning.session.snapshot.session-1': JSON.stringify(snapshotOf()) }),
    sessionState: () => ({ session, latest: session, reason: null }), resume: () => ({ valid: true, session }),
  });
  await h.mount();
  assert.equal(h.page.displayAxisTotal(0), '—');
  assert.equal(h.page.displayAxisActualTotal(0), '—');
});

test('cumulative display markup follows expected value on all three axes', () => {
  for (let index = 0; index < 3; index++) {
    assert.ok(descriptor.template.content.includes('应到: {{ displayAxisTarget(' + index + ') }}'));
    assert.ok(descriptor.template.content.includes('微调总量: {{ displayAxisTotal(' + index + ') }}'));
    assert.ok(descriptor.template.content.includes('实际微调总量: {{ displayAxisActualTotal(' + index + ') }}'));
  }
});

test('drawing motion settles for ten seconds and locks one baseline across consecutive relative commands', async t => {
  const h = setup(t, { adjust: async payload => ({ data: relativeBatch(payload,
    { rotation: h.page.armList.device[0].current }),
  }) });
  await enter(h);
  drawingArmFeedback(h, 1, [37.25, 4, 8]);
  drawingArmFeedback(h, 1, [47.25, 6, 9]);
  drawingStillness(h, [[1, [47.25, 6, 9]]], 9);
  assert.equal(h.page.activeDrawingBaseline.value.status, 'settling');
  assert.equal(h.page.displayDrawingReference(0), '—');
  drawingStillness(h, [[1, [47.25, 6, 9]]], 1);
  assert.equal(h.page.activeDrawingBaseline.value.status, 'locked');
  assert.equal(h.page.displayDrawingReference(0), '47.25');
  assert.equal(h.page.displayAxisFeedback(0), '0.00');
  h.page.armList.device[0].adjust = 10;
  await h.page.confirmAdjustments();
  drawingArmFeedback(h, 1, [57.25, 6, 9]);
  assert.equal(h.page.displayAxisFeedback(0), '10.00');
  h.page.armList.device[0].adjust = 10;
  await h.page.confirmAdjustments();
  drawingArmFeedback(h, 1, [67.25, 6, 9]);
  assert.equal(h.page.displayAxisFeedback(0), '20.00');
  assert.equal(h.page.displayDrawingReference(0), '47.25');
  await h.page.handleSaveConfig();
  const saved = h.calls.saves[0].devices[0];
  assert.equal(saved.initial, 47.25);
  assert.equal(saved.reference_position, 47.25);
  assert.equal(saved.reference_source, 'drawing_settled');
  assert.equal(saved.current, 20);
  assert.equal(saved.raw_current, 67.25);
  assert.equal(saved.requested_delta, 10);
});

test('drawing feedback during the HTTP request is collected for an initially unselected arm', async t => {
  const started = deferred(), response = deferred();
  const h = setup(t, { coordinate: async () => { started.resolve(); return response.promise; } });
  const entering = enter(h, [ARM2_ROW_ID]);
  await started.promise;
  drawingArmFeedback(h, 2, [10, 4, 8]);
  drawingArmFeedback(h, 2, [20, 6, 9]);
  drawingStillness(h, [[2, [20, 6, 9]]]);
  assert.equal(h.page.drawingBaselines['22'].motionObserved, true);
  assert.equal(h.page.drawingBaselines['22'].confirmed, false);
  assert.equal(h.page.drawingBaselines['22'].values, null);
  response.resolve({ code: 200, views: {} });
  await entering;
  assert.equal(h.page.initConfig.unitId, 22);
  assert.equal(h.page.activeDrawingBaseline.value.status, 'locked');
  assert.equal(h.page.displayDrawingReference(0), '20.00');
  assert.equal(h.page.armList.device[0].current, 20);
  assert.equal(h.page.displayAxisFeedback(0), '0.00');
});

test('all confirmed arms collect independent drawing baselines before being selected', async t => {
  const h = setup(t);
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  drawingArmFeedback(h, 1, [10, 4, 8]);
  drawingArmFeedback(h, 2, [30, 5, 9]);
  drawingArmFeedback(h, 1, [20, 6, 10]);
  drawingArmFeedback(h, 2, [40, 7, 11]);
  drawingStillness(h, [[1, [20, 6, 10]], [2, [40, 7, 11]]]);
  assert.equal(h.page.drawingBaselines['21'].values[0], 20);
  assert.equal(h.page.drawingBaselines['22'].values[0], 40);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.displayDrawingReference(0), '40.00');
  assert.equal(h.page.displayAxisFeedback(0), '0.00');
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  assert.equal(h.page.displayDrawingReference(0), '20.00');
  assert.equal(h.calls.adjusts.length, 0);
});

test('a drawing baseline stays unknown when feedback disappears and does not become a new dispatch gate', async t => {
  const h = setup(t, { preflightEnabled: false });
  await enter(h);
  drawingArmFeedback(h, 1, [10, 4, 8]);
  drawingArmFeedback(h, 1, [20, 6, 9]);
  h.advance(10000);
  assert.equal(h.page.activeDrawingBaseline.value.values, null);
  assert.equal(h.page.activeDrawingBaseline.value.stableSince, null);
  assert.equal(h.page.isReady.value, true);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  assert.equal(h.calls.adjusts.length, 1);
  assert.equal(h.page.displayAxisFeedback(0), '—');
  await h.page.handleSaveConfig();
  const saved = h.calls.saves[0].devices[0];
  assert.equal(saved.initial, null);
  assert.equal(saved.reference_position, null);
  assert.equal(saved.current, null);
  assert.equal(saved.raw_current, 20);
});

test('drawing redispatch starts a new observation generation for the confirmed arm scope', async t => {
  const h = setup(t);
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  drawingArmFeedback(h, 1, [10, 4, 8]);
  drawingArmFeedback(h, 2, [30, 5, 9]);
  drawingArmFeedback(h, 1, [20, 6, 10]);
  drawingArmFeedback(h, 2, [40, 7, 11]);
  drawingStillness(h, [[1, [20, 6, 10]], [2, [40, 7, 11]]]);
  const previous = h.page.drawingBaselines['21'].generation;
  h.page.openDrawingDialog();
  await h.page.confirmInitConfig();
  assert.notEqual(h.page.drawingBaselines['21'].generation, previous);
  assert.equal(h.page.drawingBaselines['21'].values, null);
  assert.equal(h.page.drawingBaselines['22'].values, null);
  assert.equal(h.calls.coordinates.length, 2);
});

test('failed drawing requests cannot freeze the positions observed during the request', async t => {
  const started = deferred(), response = deferred();
  const h = setup(t, { coordinate: async () => { started.resolve(); return response.promise; } });
  const entering = enter(h);
  await started.promise;
  drawingArmFeedback(h, 1, [10, 4, 8]);
  drawingArmFeedback(h, 1, [20, 6, 9]);
  drawingStillness(h, [[1, [20, 6, 9]]]);
  response.reject(new Error('drawing result unknown'));
  await entering;
  assert.equal(h.page.drawingBaselines['21'].status, 'failed');
  assert.equal(h.page.drawingBaselines['21'].values, null);
});

test('late drawing responses after connection changes cannot recreate an old fixed baseline', async t => {
  const started = deferred(), response = deferred();
  const h = setup(t, { coordinate: async () => { started.resolve(); return response.promise; } });
  const entering = enter(h);
  await started.promise;
  h.page.connectionChanged({ detail: { finetuning_preflight_enabled: false } });
  response.resolve({ code: 200, views: {} });
  await entering;
  assert.equal(Object.keys(h.page.drawingBaselines).length, 0);
  assert.equal(h.page.isReady.value, false);
});

for (const visited of [false, true]) {
  test(`drawing redispatch updates drawing identity for an ${visited ? 'already visited' : 'unvisited'} confirmed arm`, async t => {
    const h = setup(t, { drawings: [{ drawingId: 7, drawingName: 'first' }, { drawingId: 8, drawingName: 'second' }] });
    await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
    if (visited) {
      await h.page.handleArmSwitch(ARM2_ROW_ID);
      await h.page.handleArmSwitch(ARM1_ROW_ID);
    }
    h.page.openDrawingDialog();
    h.page.draftInitConfig.drawingId = 8;
    await h.page.confirmInitConfig();
    await h.page.handleArmSwitch(ARM2_ROW_ID);
    assert.equal(h.page.initConfig.drawingId, 8);
    assert.equal(h.page.activeDrawingBaseline.value.drawingId, 8);
    await h.page.handleSaveConfig();
    assert.equal(h.calls.saves[0].drawing_id, 8);
  });
}

test('a late session resume cannot recreate binding or baseline after connection changes', async t => {
  const started = deferred(), resumed = deferred();
  const h = setup(t, {
    tabWorkflow: { sessionId: 'late-session', step: 3 },
    query: { module_id: 0, device_id: 0, x: 1, y: 1, session: 'late-session', from_workbench: '1' },
    resume: async () => { started.resolve(); return resumed.promise; },
  });
  const mounting = h.mount();
  await started.promise;
  h.page.connectionChanged({ detail: { finetuning_preflight_enabled: false } });
  resumed.resolve({ valid: true, reason: null, session: heldSession({ id: 'late-session' }) });
  await mounting;
  assert.equal(h.page.confirmedSeg.value, null);
  assert.equal(h.page.confirmedUnitIds.value.length, 0);
  assert.equal(h.page.activeSession.value, null);
  assert.equal(Object.keys(h.page.drawingBaselines).length, 0);
  assert.equal(h.calls.coordinates.length, 0);
});

test('old socket callbacks cannot interrupt a new drawing observation', async t => {
  const h = setup(t);
  await enter(h);
  const oldSocket = h.calls.sockets[0];
  h.page.connectionChanged({ detail: { finetuning_preflight_enabled: false } });
  await enter(h);
  const socket = h.calls.sockets.at(-1);
  const receive = positions => positions.forEach((position, index) => socket.receive({
    module_id: 0, device_id: index + 1,
    data_type: ['rotation_axis_encoder', 'swing_axis_encoder', 'telescope_axis_encoder'][index], position,
  }));
  receive([10, 4, 8]);
  receive([20, 6, 9]);
  const since = h.page.activeDrawingBaseline.value.stableSince;
  oldSocket.onclose();
  oldSocket.onerror();
  assert.equal(h.page.activeDrawingBaseline.value.stableSince, since);
  assert.equal(h.page.activeDrawingBaseline.value.samples[0].position, 20);
});

test('the fine-tuning page reads the preflight switch and defaults older responses to enabled', async t => {
  const legacy = setup(t, { debug: true });
  await enter(legacy);
  assert.equal(legacy.page.finetuningPreflightEnabled.value, true);
  const bypass = setup(t, { debug: true, preflightEnabled: false });
  await enter(bypass);
  assert.equal(bypass.page.finetuningPreflightEnabled.value, false);
  assert.match(descriptor.template.content, /微调下发前检查已关闭/);
  assert.match(descriptor.template.content, /运行、到位和空闲反馈/);
});

test('a sent batch without an initial position shows an unknown relative measurement and preserves raw feedback', async t => {
  const h = setup(t, { debug: true, preflightEnabled: false, adjust: async payload => ({ data: {
    ...relativeBatch(payload, { rotation: 12 }), finetuning_preflight_enabled: false,
    steps: payload.adjustments.map(item => ({ ...item, device_id: 1, status: 'completed',
      start_position: null, expected_position: null, observed_delta: null, deviation: null,
    })),
  } }) });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  h.page.applyFeedback({ module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: 14 });
  assert.equal(h.page.relativeAxisValue(0), null);
  assert.equal(h.page.displayAxisFeedback(0), '—');
  assert.equal(h.page.axisFeedbackLabel(0), '缺少起点反馈');
  await h.page.handleSaveConfig();
  const saved = h.calls.saves[0].devices[0];
  assert.equal(saved.current, null);
  assert.equal(saved.reference_position, null);
  assert.equal(saved.raw_current, 14);
  assert.equal(saved.requested_delta, 2);
  // 结果行改为五段式链式展示，缺少起点时各段显示为 —
  assert.match(descriptor.template.content, /stepChain\(step\)/);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  assert.equal(h.page.axisFeedbackLabel(0), '缺少起点反馈');
  assert.equal(h.calls.polls, 0);
});

test('preflight setting events update the displayed switch while clearing the old confirmation', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  h.page.connectionChanged({ detail: { finetuning_preflight_enabled: false } });
  assert.equal(h.page.finetuningPreflightEnabled.value, false);
  assert.equal(h.page.isReady.value, false);
  assert.equal(h.calls.adjusts.length, 0);
  h.page.connectionChanged({ detail: { finetuning_preflight_enabled: true } });
  assert.equal(h.page.finetuningPreflightEnabled.value, true);
});

test('relative motion uses each nonzero start while consecutive commands keep their increments', async t => {
  const h = setup(t, { debug: true, adjust: async payload => ({
    data: relativeBatch(payload, { rotation: h.page.armList.device[0].current }),
  }) });
  await enter(h);
  const receive = value => h.page.applyFeedback({
    module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: value,
  });
  receive(12);
  assert.equal(h.page.displayAxisFeedback(0), '—');
  assert.equal(h.page.axisFeedbackLabel(0), '等待本次下发');
  h.page.armList.device[0].adjust = 10;
  await h.page.confirmAdjustments();
  receive(22);
  assert.equal(h.page.displayAxisFeedback(0), '10.00');

  h.page.armList.device[0].adjust = 10;
  await h.page.confirmAdjustments();
  assert.equal(h.page.displayAxisFeedback(0), '—');
  assert.equal(h.page.axisFeedbackLabel(0), '等待本次反馈');
  receive(32);
  assert.equal(h.page.displayAxisFeedback(0), '10.00');
  h.page.armList.device[0].adjust = -3;
  await h.page.confirmAdjustments();
  receive(29);
  assert.equal(h.page.displayAxisFeedback(0), '-3.00');
  assert.deepEqual(h.calls.adjusts.map(item => item.adjustments[0].position), [10, 10, -3]);
  assert.equal(h.page.armList.device[0].current, 29);
  assert.match(descriptor.template.content, /\{\{ axisCurrentLabel \}\}/);
  assert.match(descriptor.template.content, /应到: \{\{ displayAxisTarget/);
});

test('configuration keeps each axis command and measurement after the inputs clear', async t => {
  const parameters = ['rotation', 'swing', 'telescopic'];
  const h = setup(t, { debug: true, adjust: async payload => ({ data: relativeBatch(payload,
    Object.fromEntries(parameters.map((name, index) => [name, h.page.armList.device[index].current]))),
  }) });
  await enter(h);
  const receive = (index, value) => h.page.applyFeedback({
    module_id: 0, device_id: index + 1,
    data_type: ['rotation_axis_encoder', 'swing_axis_encoder', 'telescope_axis_encoder'][index], position: value,
  });
  [12, 4, 8].forEach((value, index) => receive(index, value));
  h.page.armList.device[0].adjust = 10;
  await h.page.confirmAdjustments();
  receive(0, 21.5);
  h.page.armList.device[1].adjust = 2;
  h.page.armList.device[2].adjust = -0.5;
  await h.page.confirmAdjustments();
  receive(1, 6);
  receive(2, 7.5);
  assert.deepEqual([0, 1, 2].map(index => h.page.displayAxisFeedback(index)), ['9.50', '2.00', '-0.50']);
  assert.deepEqual(Array.from(h.page.armList.device.slice(0, 3), item => item.adjust), [0, 0, 0]);
  h.page.armList.device[0].adjust = 3;
  await h.page.handleSaveConfig();
  const devices = h.calls.saves[0].devices;
  assert.deepEqual(Array.from(devices.slice(0, 3), item => item.requested_delta), [10, 2, -0.5]);
  assert.ok(devices.every(item => !Object.hasOwn(item, 'adjust')));
  assert.equal(h.page.armList.device[0].adjust, 3);
  assert.deepEqual(Array.from(devices.slice(0, 3), item => item.current), [9.5, 2, -0.5]);
  assert.deepEqual(Array.from(devices.slice(0, 3), item => item.raw_current), [21.5, 6, 7.5]);
  assert.deepEqual(Array.from(devices.slice(0, 3), item => item.reference_position), [12, 4, 8]);
  assert.ok(devices.slice(0, 3).every(item => item.position_mode === 'relative'));
  assert.equal(devices[3].requested_delta, undefined);
});

test('queued batches wait for a sent reference and a fresh sample before showing relative motion', async t => {
  let result;
  const h = setup(t, { debug: true,
    adjust: async payload => {
      result = relativeBatch(payload, { rotation: 12 });
      result.status = 'queued';
      result.target_locked = true;
      result.steps[0].status = 'pending';
      return { data: result };
    },
    poll: async () => result,
  });
  await enter(h);
  h.page.applyFeedback({ module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: 12 });
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  assert.equal(h.page.armList.device[0].requestedDelta, null);
  assert.equal(h.page.relativeAxisValue(0), null);
  result = { ...result, status: 'executing', steps: result.steps.map(step => ({ ...step, status: 'sent_unconfirmed' })) };
  await h.page.pollBatch();
  assert.equal(h.page.armList.device[0].requestedDelta, 2);
  assert.equal(h.page.displayAxisFeedback(0), '—');
  assert.equal(h.page.axisFeedbackLabel(0), '等待本次反馈');
  h.page.applyFeedback({ module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: 14 });
  assert.equal(h.page.displayAxisFeedback(0), '2.00');
});

test('relative references follow each arm and invalid samples keep their previous measurement and age', async t => {
  const h = setup(t, { debug: true, adjust: async payload => ({ data: relativeBatch(payload,
    { rotation: h.page.armList.device[0].current }),
  }) });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  const receive = (deviceId, value) => h.page.applyFeedback({
    module_id: 0, device_id: deviceId, data_type: 'rotation_axis_encoder', position: value,
  });
  receive(1, 12);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  receive(1, 14);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.relativeAxisValue(0), null);
  receive(4, 50);
  h.page.armList.device[0].adjust = -3;
  await h.page.confirmAdjustments();
  receive(4, 47);
  assert.equal(h.page.displayAxisFeedback(0), '-3.00');
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  assert.equal(h.page.displayAxisFeedback(0), '2.00');
  assert.match(h.page.axisFeedbackLabel(0), /历史缓存/);
  receive(1, 14);
  h.advance(59999);
  receive(1, null);
  receive(1, Infinity);
  assert.equal(h.page.displayAxisFeedback(0), '2.00');
  assert.equal(h.page.axisFeedbackLabel(0), '实时反馈');
  h.advance(1);
  assert.equal(h.page.axisFeedbackLabel(0), '数据已过期');
});

test('late submission responses after a connection change cannot restore the previous reference', async t => {
  const pending = deferred();
  const h = setup(t, { debug: true, adjust: () => pending.promise });
  await enter(h);
  h.page.armList.device[0].adjust = 2;
  const request = h.page.confirmAdjustments();
  const payload = h.calls.adjusts[0];
  h.page.connectionChanged();
  pending.resolve({ data: relativeBatch(payload, { rotation: 12 }) });
  await request;
  assert.equal(h.page.armList.device[0].referencePosition, null);
  assert.equal(h.page.displayAxisFeedback(0), '—');
});

test('a newer backend start waits for fresh telemetry instead of subtracting an older sample', async t => {
  const h = setup(t, { debug: true, adjust: async payload => ({ data: relativeBatch(payload, { rotation: 14 }) }) });
  await enter(h);
  const receive = value => h.page.applyFeedback({
    module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: value,
  });
  receive(12);
  h.page.armList.device[0].adjust = 10;
  await h.page.confirmAdjustments();
  assert.equal(h.page.relativeAxisValue(0), null);
  assert.equal(h.page.axisFeedbackLabel(0), '等待本次反馈');
  receive(14);
  assert.equal(h.page.displayAxisFeedback(0), '0.00');
  receive(24);
  assert.equal(h.page.displayAxisFeedback(0), '10.00');
});

for (const outcome of ['response', 'error']) {
  test(`a late 409 recovery ${outcome} cannot restore references after a connection change`, async t => {
    const recovery = deferred();
    const recoveryStarted = deferred();
    let recovering = false;
    const h = setup(t, { debug: true,
      adjust: async () => { recovering = true; throw { response: { status: 409 } }; },
      active: () => {
        if (!recovering) return null;
        recoveryStarted.resolve();
        return recovery.promise;
      },
    });
    await enter(h);
    h.page.armList.device[0].adjust = 2;
    const request = h.page.confirmAdjustments();
    await recoveryStarted.promise;
    h.page.connectionChanged();
    const oldMessage = h.page.batchState.value.message;
    if (outcome === 'response') recovery.resolve(relativeBatch(h.calls.adjusts[0], { rotation: 12 }));
    else recovery.reject(new Error('recovery unavailable'));
    await request;
    assert.equal(h.page.armList.device[0].referencePosition, null);
    assert.equal(h.page.displayAxisFeedback(0), '—');
    assert.equal(h.page.batchState.value.message, oldMessage);
  });
}

test('the legacy local simulation keeps each consecutive relative movement independent', async t => {
  const h = setup(t, { debug: true, noRosDebug: true,
    adjust: async payload => ({ data: { ...relativeBatch(payload, { rotation: h.page.armList.device[0].current }), simulated: true } }),
  });
  await enter(h);
  h.page.armList.device[0].adjust = 10;
  await h.page.confirmAdjustments();
  assert.equal(h.page.displayAxisFeedback(0), '10.00');
  h.page.armList.device[0].adjust = 10;
  await h.page.confirmAdjustments();
  assert.equal(h.page.displayAxisFeedback(0), '10.00');
  assert.equal(h.page.armList.device[0].current, 20);
});

test('three inputs are drafts and one confirmation submits only changed axes in one batch', async t => {
  assert.equal(/@change="sendSingleAdjust/.test(descriptor.template.content), false);
  assert.match(descriptor.template.content, /@click="confirmAdjustments"/);
  const h = setup(t, { debug: true });
  await enter(h);
  h.page.armList.device[0].adjust = 2;
  h.page.armList.device[2].adjust = 0.5;
  assert.equal(h.calls.adjusts.length, 0);
  await h.page.confirmAdjustments();
  assert.equal(h.calls.adjusts.length, 1);
  const request = h.calls.adjusts[0];
  assert.equal(request.module_id, 0);
  assert.equal(request.unit_id, 21);
  assert.equal(request.adjustments.length, 2);
  assert.equal(request.adjustments[0].parameter_name, 'rotation');
  assert.equal(request.adjustments[1].parameter_name, 'telescopic');
  assert.equal(h.page.armList.device[0].adjust, 0);
});

test('zero and nonfinite increments cannot create a batch', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  await h.page.confirmAdjustments();
  h.page.armList.device[0].adjust = NaN;
  await h.page.confirmAdjustments();
  assert.equal(h.calls.adjusts.length, 0);
});

test('queued batch keeps target locked after HTTP success and polling does not resend', async t => {
  const h = setup(t, { debug: true, adjust: async () => ({ data: batch() }), poll: async () => batch() });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  assert.equal(h.page.busy.value, true);
  await h.page.confirmAdjustments();
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  await h.page.pollBatch();
  assert.equal(h.calls.adjusts.length, 1);
  assert.equal(h.page.initConfig.unitId, 21);
  assert.equal(h.page.armList.device[0].current, 0);
});

test('refresh restores an active batch without re-confirming hardware or dispatching drawings', async t => {
  const h = setup(t, { debug: false, failDrawings: true, active: (_, unitId) => unitId === 21 ? batch() : null });
  await h.mount();
  assert.equal(h.page.batchState.value.id, 'batch-test');
  assert.equal(h.page.busy.value, true);
  assert.equal(h.calls.confirms.length, 0);
  assert.equal(h.calls.coordinates.length, 0);
  assert.equal(h.calls.drawings, 0);
});

test('lost submission response retains request identity and queries instead of retrying', async t => {
  let submitted;
  const h = setup(t, { debug: true, adjust: async payload => { submitted = payload; throw new Error('connection lost'); },
    byRequest: id => batch({ request_id: id }) });
  await enter(h);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  assert.equal(h.page.busy.value, true);
  await h.page.confirmAdjustments();
  await h.page.pollBatch();
  assert.equal(h.page.batchState.value.request_id, submitted.request_id);
  assert.equal(h.calls.adjusts.length, 1);
  assert.equal(h.calls.polls, 1);
});

test('manual refresh confirms the returned status instead of silently re-rendering', async t => {
  const h = setup(t, { debug: true, poll: async () => {
    const payload = h.calls.adjusts[0];
    return batch({ id: 'test-batch', request_id: payload.request_id, status: 'completed', target_locked: false,
      steps: payload.adjustments.map(item => ({ ...item, device_id: 1, status: 'completed' })) });
  } });
  await enter(h);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  h.messages.length = 0;

  await h.page.pollBatch(false);

  assert.equal(h.calls.polls, 1);
  assert.ok(h.messages.some(([level, text]) => level === 'success' && String(text).includes('本批次各轴已完成')));
});

test('out-of-tolerance arrival warns the operator but keeps dispatch available', async t => {
  assert.match(descriptor.template.content, /step\.warning/);
  const warning = '初始 3.15° → 微调 +2.00° → 应到 5.15° → 到位实测 5.60° → 偏差 +0.45°（仅提示，不阻止后续轴；固件自报误差 +0.45°，容差 ±0.2°）';
  const h = setup(t, { debug: true, adjust: async payload => ({ code: 200, data: {
    id: 'test-batch', request_id: payload.request_id, module_id: 0, unit_id: 21, seg: 0,
    status: 'completed', target_locked: false,
    message: '本批次各轴已到位；1 个轴偏差超出容差',
    steps: payload.adjustments.map(item => ({ ...item, device_id: 1, status: 'completed', deviation: 0.45, warning })),
  } }) });
  await enter(h);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();

  // 批次不再因此锁住，可以继续下发
  assert.equal(h.page.busy.value, false);
  assert.equal(h.page.batchState.value.status, 'completed');
  assert.ok(h.warnings.some(text => String(text).includes('偏差超出容差')));
});

test('a restored completed batch redirects back to workbench when starting a new configuration', async t => {
  const h = setup(t, { debug: false, active: (_, unitId) => unitId === 21 ? batch() : null,
    poll: async () => batch({ status: 'completed', target_locked: false }) });
  await h.mount();
  assert.equal(h.calls.drawings, 0);
  await h.page.pollBatch();
  await h.page.openConfiguration();
  assert.equal(h.page.initDialogVisible.value, false);
  assert.ok(h.navigations.includes('/ModuleManagement'));
  assert.equal(h.calls.adjusts.length, 0);
});

test('manual resolution clears sent uncertain values but retains unsent draft increments', async t => {
  const result = batch({ status: 'uncertain', steps: [
    { parameter_name: 'rotation', device_id: 1, position: 2, status: 'uncertain' },
    { parameter_name: 'swing', device_id: 2, position: 1, status: 'pending' },
  ] });
  const h = setup(t, { debug: true, active: (_, unitId) => unitId === 21 ? result : null, batch: result });
  await h.mount();
  await h.page.acknowledgeBatch();
  assert.equal(h.page.busy.value, false);
  assert.equal(h.page.armList.device[0].adjust, 0);
  assert.equal(h.page.armList.device[1].adjust, 1);
  assert.equal(h.calls.adjusts.length, 0);
});

test('settings are shared across pages, default off after reload, and reset on login/logout', () => {
  const container = pinia.createPinia();
  pinia.setActivePinia(container);
  const settings = debugModule.useDebugSettingsStore();
  assert.equal(settings.skipDrawingBinding, false);
  settings.skipDrawingBinding = true;
  assert.equal(debugModule.useDebugSettingsStore().skipDrawingBinding, true);
  assert.equal(debugModule.useDebugSettingsStore(pinia.createPinia()).skipDrawingBinding, false);

  const storage = new Map();
  const fine = evaluate(read('../src/stores/fineTuningSession.ts'), { vue, pinia }, {
    localStorage: memoryStorage(), sessionStorage: memoryStorage(),
  });
  const userModule = evaluate(read('../src/stores/user.ts'), { vue, pinia, './debugSettings': debugModule, './fineTuningSession': fine }, {
    localStorage: { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value), removeItem: key => storage.delete(key) },
  });
  const user = userModule.useUserStore(container);
  settings.skipDrawingBinding = true;
  user.clearUser();
  assert.equal(settings.skipDrawingBinding, false);
  settings.skipDrawingBinding = true;
  user.setUserInfo({ account: 'test', name: 'Test', typeId: 1, token: 'test', headImage: '', updateTime: '' });
  assert.equal(settings.skipDrawingBinding, false);
  assert.equal([...storage.keys()].some(key => /debug/i.test(key)), false);
});

test('debug workbench entry works with no drawings and unauthenticated direct entry redirects to workbench', async t => {
  const unbound = setup(t, { debug: true, noDrawings: true, failDrawings: true });
  await unbound.mount();
  assert.equal(unbound.calls.drawings, 0);
  assert.equal(unbound.page.initDialogVisible.value, false);
  assert.equal(unbound.page.isReady.value, false);
  assert.ok(unbound.navigations.includes('/ModuleManagement'));

  const h = setup(t, { debug: true, noDrawings: true, failDrawings: true });
  await enter(h);
  assert.equal(h.calls.drawings, 0);
  assert.equal(h.page.initDialogVisible.value, false);
  assert.equal(h.page.isReady.value, true);
  assert.equal(h.navigations.length, 0);
});

test('debug entry binds workbench arms and never sends drawings or opens pointcloud views', async t => {
  const h = setup(t, { debug: true });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  assert.deepEqual(Array.from(h.page.confirmedUnitIds.value), [21, 22]);
  assert.equal(h.calls.coordinates.length, 0);
  assert.equal(h.page.isReady.value, true);
  assert.equal(h.page.initConfig.drawingId, 0);
  h.page.openDrawingDialog();
  h.page.togglePointCloudViews();
  assert.equal(h.page.initDialogVisible.value, false);
  assert.equal(h.page.pointCloudViews.value.length, 0);
  assert.equal(h.calls.sockets.length, 1);
});

test('session resume transport failure surfaces warning and redirects back to workbench without opening legacy dialog', async t => {
  const h = setup(t, {
    debug: true,
    localStorage: memoryStorage(SESSION_SETTINGS),
    query: { module_id: 0, device_id: 0, x: 1, y: 1, session: 'broken-session', from_workbench: '1' },
    resume: () => { throw { response: { data: { detail: 'backend session store error' } } }; },
  });
  await h.mount();
  assert.equal(h.page.isReady.value, false);
  assert.equal(h.page.initDialogVisible.value, false);
  assert.ok(h.navigations.includes('/ModuleManagement'));
  assert.ok(h.warnings.some(text => String(text).includes('backend session store error')));
  await h.page.confirmAdjustments();
  await h.page.handleSaveConfig();
  assert.equal(h.calls.adjusts.length, 0);
  assert.equal(h.calls.saves.length, 0);
});

test('a rejected session resume cannot enable controls or open legacy dialog', async t => {
  const h = setup(t, {
    debug: true,
    tabWorkflow: { sessionId: 'stale-session', step: 3 },
    query: { module_id: 0, device_id: 0, x: 1, y: 1, session: 'stale-session', from_workbench: '1' },
    resume: () => ({ valid: false, reason: 'connection_changed', session: null }),
  });
  await h.mount();
  assert.equal(h.page.isReady.value, false);
  assert.equal(h.page.initDialogVisible.value, false);
  assert.equal(Object.keys(h.page.armProfiles).length, 0);
  assert.ok(h.navigations.includes('/ModuleManagement'));
  assert.ok(h.warnings.some(text => String(text).includes('连接设置已变更')));
});

test('normal mode requires a selected drawing when redrawing', async t => {
  const h = setup(t);
  await enter(h);
  const beforeCalls = h.calls.coordinates.length;
  h.page.openDrawingDialog();
  h.page.draftInitConfig.drawingId = 0;
  await h.page.confirmInitConfig();
  assert.equal(h.calls.coordinates.length, beforeCalls);
  assert.ok(h.warnings.some(text => String(text).includes('必须选择一张图纸')));
});

test('normal mode dispatches drawings for the bound session and saves the drawing association', async t => {
  const h = setup(t);
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  assert.equal(h.calls.coordinates.length, 1);
  assert.equal(h.calls.coordinates[0].session_id, 'session-1');
  assert.equal(h.page.isReady.value, true);
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[0].is_debug, false);
  assert.equal(h.calls.saves[0].drawing_id, 7);
});

test('a failed drawing dispatch keeps normal controls disabled', async t => {
  const h = setup(t, { coordinate: async () => { throw new Error('pointcloud unavailable'); } });
  await enter(h);
  assert.equal(h.page.isReady.value, false);
  assert.equal(h.page.initDialogVisible.value, true);
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves.length, 0);
});

test('debug arm switching preserves independent state and uses the correct business sensor when saving', async t => {
  const h = setup(t, { debug: true });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  h.calls.sockets[0].receive({ module_id: 0, data_type: 'rotation_axis_encoder', device_id: 1, position: 10 });
  h.calls.sockets[0].receive(pressureFrame({ position: 2.5 }));
  h.calls.sockets[0].receive({ module_id: 0, data_type: 'imu_pose', device_id: 21, x: 1.5, y: 2, z: 3 });
  h.page.armList.device[0].adjust = 3;
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.isReady.value, true);
  assert.equal(h.page.initConfig.sensorId, 32);
  h.calls.sockets[0].receive({ module_id: 0, data_type: 'rotation_axis_encoder', device_id: 4, position: 20 });
  h.calls.sockets[0].receive(pressureFrame({ position: 99 }));
  assert.equal(h.page.armList.device[3].current, 0);
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[0].sensor_id, 32);
  assert.equal(h.calls.saves[0].unit_id, 22);
  assert.equal(h.calls.saves[0].devices[0].device_id, 4);
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  assert.equal(h.page.armList.device[0].current, 10);
  assert.equal(h.page.armList.device[0].adjust, 3);
  assert.equal(h.page.armList.device[3].current, 2.5);
  assert.equal(h.page.fieldStatus('pressure'), 'history');
  assert.deepEqual(h.calls.sensorRequests.map(s => s.rowId), [ARM1_ROW_ID, ARM2_ROW_ID, ARM1_ROW_ID]);
  assert.equal(h.page.initConfig.sensorId, 31);
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[1].is_debug, true);
  assert.equal(h.calls.saves[1].drawing_id, null);
  assert.equal(h.calls.saves[1].sensor_id, 31);
  assert.equal(h.calls.saves[1].devices[3].current, null);
  assert.equal(h.calls.saves[1].x, 1.5);
});

test('saving blocks duplicate submissions, axis requests and target switching until completion', async t => {
  const pending = deferred();
  const h = setup(t, { debug: true, save: () => pending.promise });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  const first = h.page.handleSaveConfig();
  await h.page.handleSaveConfig();
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  await h.page.confirmAdjustments();
  assert.equal(h.calls.saves.length, 1);
  assert.equal(h.calls.adjusts.length, 0);
  assert.equal(h.page.initConfig.unitId, 21);
  pending.resolve({ code: 200 });
  await first;
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.initConfig.unitId, 22);
});

test('command echoes cannot overwrite actual feedback and motion requests prevent target switching', async t => {
  const pending = deferred();
  const h = setup(t, { debug: true, adjust: () => pending.promise });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  h.page.applyFeedback({ module_id: 0, data_type: 'rotation_axis_encoder', device_id: 1, position: 12 });
  h.page.armList.device[0].adjust = 2;
  const first = h.page.confirmAdjustments();
  await h.page.confirmAdjustments();
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.calls.adjusts.length, 1);
  assert.equal(h.page.initConfig.unitId, 21);
  pending.resolve({ code: 200, data: { id: 'test-batch', request_id: h.calls.adjusts[0].request_id, module_id: 0, unit_id: 21,
    seg: 0, status: 'completed', target_locked: false, steps: [{ device_id: 1, parameter_name: 'rotation', position: 2, status: 'completed' }] } });
  await first;
  assert.equal(h.page.armList.device[0].current, 12);
  // 基准初始值固定为 0：实测值只更新 current，不能覆盖基准
  assert.equal(h.page.armList.device[0].initial, 0);
  h.calls.sockets[0].receive({ module_id: 0, data_type: 'rotation_axis_encoder', device_id: 1, position: 14 });
  assert.equal(h.page.armList.device[0].current, 14);
});

test('real pressure without registration only blocks save and offers an inline retry without repeated warnings', async t => {
  const h = setup(t, { debug: true, noSensors: true });
  await enter(h);
  assert.equal(h.page.isReady.value, true);
  assert.equal(h.page.pressureSaveBlocked.value, true);
  assert.equal(h.page.pressureRegistration.value, 'missing');
  assert.match(h.page.pressureNotice.value, /未找到有效/);
  await h.page.handleSaveConfig();
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves.length, 0);
  assert.equal(h.warnings.length, 0);
  assert.equal(h.calls.sensorRequests.length, 1);
  assert.equal(h.calls.sensorRequests[0].suppressErrorMessage, true);
  h.options.noSensors = false;
  await h.page.retryPressureRegistration();
  assert.equal(h.calls.saves.length, 0);
  assert.equal(h.page.pressureSaveBlocked.value, false);
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[0].sensor_id, 31);
  assert.equal(h.calls.saves[0].devices[3].current, null);
});

test('removing registration after binding stops repeated saves until a manual lookup succeeds', async t => {
  const h = setup(t, { debug: true, save: async () => {
    throw { response: { status: 422, data: { detail: '压力传感器未登记在指定模块/机械臂中' } } };
  } });
  await enter(h);
  h.page.calibrateMode.value = true;
  await h.page.handleSaveConfig();
  assert.equal(h.page.pressureSaveBlocked.value, true);
  assert.equal(h.page.pressureRegistration.value, 'missing');
  assert.match(h.page.pressureNotice.value, /调试设置.*未接入/);
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves.length, 1);
  assert.equal(h.calls.sensorRequests.length, 1);
  assert.equal(h.errors.length, 0);
  await h.page.retryPressureRegistration();
  assert.equal(h.page.pressureSaveBlocked.value, false);
  assert.equal(h.calls.saves.length, 1);
});

test('unrelated validation errors do not invalidate sensor registration', async t => {
  const h = setup(t, { debug: true, save: async () => {
    throw { response: { status: 422, data: { detail: [{ msg: '图纸参数无效' }] } } };
  } });
  await enter(h);
  await h.page.handleSaveConfig();
  assert.equal(h.page.pressureSaveBlocked.value, false);
  assert.deepEqual(h.errors, ['图纸参数无效']);
});

test('V2 registration uses the module, arm and protocol ID rather than the database key or a descriptive string', () => {
  const registered = rows => encoding.registeredPressureId(rows, 0, 21);
  assert.equal(registered([pressureRow()]), 31);
  assert.equal(registered([{ sensor_ID: 31, Module_ID: 0, Unit_ID: 21, Unit_address: 0 }]), 31);
  assert.equal(registered([{ sensor_ID: 31, Unit_address: 0 }]), 31);
  assert.equal(registered([
    pressureRow({ Device_id: 1, Sensor_id: 31 }), pressureRow({ Module_id: 1 }),
    pressureRow({ Arm_id: 22 }), pressureRow({ Device_id: 32 }), pressureRow({ Del_flag: true }),
    pressureRow({ Device_id: 21 }), pressureRow({ Module_id: null }),
    { Device_id: 31, Sensor_descript: '压力传感器' }, { sensor_ID: 31, Unit_ID: 22 },
    { sensor_ID: 31, Module_ID: 8 }, { sensor_ID: 0 }, null,
  ]), null);
  assert.equal(encoding.registeredPressureId([pressureRow({ Module_id: 14, Arm_id: 25, Device_id: 35 })], 14, 25), 35);
});

test('missing pressure mode follows the existing ROS mode and real pressure does not require a reading', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  assert.equal(h.page.pressureMode.value, 'real');
  h.page.calibrateMode.value = true;
  await h.page.handleSaveConfig();
  const payload = h.calls.saves[0];
  assert.equal(payload.calibrated, true);
  assert.equal(payload.sensor_id, 31);
  assert.equal(payload.devices[3].sensor_id, 31);
  assert.equal(payload.devices[3].device_id, 31);
  assert.equal(payload.devices[3].current, null);
  assert.equal(payload.feedback_state.pressure.status, 'waiting');
  assert.equal(payload.feedback_state.pressure.age_ms, null);
  const legacyMock = setup(t, { debug: true, rosMode: 'mock', noSensors: true });
  await enter(legacyMock);
  assert.equal(legacyMock.page.pressureMode.value, 'mock');
  assert.equal(legacyMock.page.fieldStatus('pressure'), 'simulated');
});

for (const [pressureMode, status, current] of [['off', 'off', null], ['mock', 'simulated', 0.5]]) {
  test(`${pressureMode} pressure is local, isolated from live axes and cannot hide a vacuum alarm`, async t => {
    const h = setup(t, { debug: true, pressureMode, noSensors: true });
    await enter(h);
    assert.equal(h.calls.sensorRequests, undefined);
    assert.equal(h.page.pressureSaveBlocked.value, false);
    assert.equal(h.page.fieldStatus('pressure'), status);
    h.page.applyFeedback({ module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: 8 });
    h.page.applyFeedback(pressureFrame({ position: 99 }));
    h.page.applyFeedback(pressureFrame({ position: 7, simulated: true }));
    assert.equal(h.page.feedbackSimulated.value, false);
    assert.equal(h.page.fieldStatus('rotation'), 'current');
    assert.equal(h.page.feedbackMarks.pressure.receivedAt, null);
    h.page.applyFeedback({ data_type: 'vacuum_loss_event', module_id: 0, device_id: 31, pressure_raw: 0, loss_threshold: 1 });
    assert.match(h.page.deviceFaults.value[0].text, /失压/);
    h.calls.sockets[0].close();
    h.advance(20000);
    assert.equal(h.page.fieldStatus('pressure'), status);
    h.page.calibrateMode.value = true;
    await h.page.handleSaveConfig();
    const saved = h.calls.saves[0];
    assert.equal(saved.calibrated, true);
    assert.equal(saved.sensor_id, null);
    assert.equal(saved.devices[3].device_id, null);
    assert.equal(saved.devices[3].sensor_id, null);
    assert.equal(saved.devices[3].current, current);
    assert.equal(saved.feedback_state.pressure.status, status);
    assert.equal(saved.feedback_state.pressure.age_ms, null);
    assert.equal(saved.devices[0].raw_current, 8);
    assert.equal(h.calls.adjusts.length, 0);
  });
}

test('only legacy unit numbers use arm-level pressure feedback with a separate registered number', async t => {
  const h = setup(t, {
    debug: true, pressureMode: 'real', units: [{ id: ARM1_ROW_ID, Unit_ID: 32 }],
    sensors: () => ({ data: [{ sensor_ID: 49, Unit_ID: 32, Module_ID: 0, Unit_address: 0 }] }),
  });
  await enter(h);
  h.page.applyFeedback(pressureFrame());
  assert.equal(h.page.fieldStatus('pressure'), 'waiting');
  h.page.applyFeedback(pressureFrame({ device_id: 21 }));
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[0].sensor_id, 49);
  assert.equal(h.calls.saves[0].devices[3].current, 1.2);
});

test('real pressure accepts a zero reading only from the matching live device and expires it across reconnects', async t => {
  const h = setup(t, { debug: true, pressureMode: 'real', connectionRevision: 4 });
  await enter(h);
  for (const wrong of [
    { module_id: 1 }, { device_id: 32 }, { device_id: 21 }, { module_id_space: 'business' },
    { connection_revision: 3 }, { simulated: true }, { position_valid: false }, { position: null },
    { position: 'NaN' }, { position: false }, { data_type: 'pressure_average' },
  ]) h.page.applyFeedback(pressureFrame(wrong));
  assert.equal(h.page.fieldStatus('pressure'), 'waiting');
  assert.equal(h.page.feedbackSimulated.value, false);
  h.page.applyFeedback(pressureFrame({ position: 0, connection_revision: 4 }));
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[0].devices[3].current, 0);
  assert.equal(h.calls.saves[0].feedback_state.pressure.status, 'current');
  h.calls.sockets[0].close();
  assert.equal(h.page.fieldStatus('pressure'), 'stale');
  h.advance(1500);
  h.flushTimeouts();
  h.calls.sockets.at(-1).onopen();
  assert.equal(h.page.fieldStatus('pressure'), 'history');
  h.page.applyFeedback(pressureFrame());
  h.advance(10001);
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[1].feedback_state.pressure.status, 'stale');
  assert.equal(h.calls.saves[1].devices[3].current, null);
});

test('registration errors are distinct from missing devices, and a late retry cannot change another arm', async t => {
  const pending = deferred();
  const h = setup(t, { debug: true, sensors: async () => { throw new Error('offline'); } });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  assert.equal(h.page.pressureRegistration.value, 'error');
  assert.match(h.page.pressureNotice.value, /查询.*失败/);
  assert.equal(h.page.isReady.value, true);
  h.options.sensors = rowId => rowId === ARM1_ROW_ID ? pending.promise :
    { data: [pressureRow({ Arm_id: 22, Device_id: 32 })] };
  const retry = h.page.retryPressureRegistration();
  assert.equal(h.page.pressureRegistration.value, 'loading');
  await h.page.retryPressureRegistration();
  await h.page.handleSaveConfig();
  assert.equal(h.calls.sensorRequests.length, 2);
  assert.equal(h.calls.saves.length, 0);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  pending.resolve({ data: [pressureRow()] });
  await retry;
  assert.equal(h.page.initConfig.sensorId, 32);
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[0].sensor_id, 32);
});

test('pressure settings changes invalidate stale sensor results and never reissue a save', async t => {
  const h = setup(t, { debug: true, pressureMode: 'real', noSensors: true, connectionRevision: 4 });
  await enter(h);
  const pending = deferred();
  h.options.sensors = () => pending.promise;
  const retry = h.page.retryPressureRegistration();
  h.page.connectionChanged({ detail: { revision: 5, pressure_mode: 'off' } });
  pending.resolve({ data: [pressureRow()] });
  await retry;
  assert.equal(h.page.fieldStatus('pressure'), 'off');
  assert.equal(h.page.initConfig.sensorId, 0);
  assert.equal(h.page.isReady.value, false);
  assert.equal(h.calls.saves.length, 0);
});

test('the current mode is fixed on entry and changed settings apply to the next entry', async t => {
  const container = pinia.createPinia();
  const h = setup(t, { container, debug: true });
  await enter(h);
  h.settings.skipDrawingBinding = false;
  assert.equal(h.page.isDebugMode, true);
  assert.equal(h.calls.drawings, 0);
  const next = setup(t, { container });
  await enter(next);
  assert.equal(next.page.isDebugMode, false);
  assert.equal(next.calls.drawings, 1);
  assert.equal(next.calls.coordinates.length, 1);
});

test('existing no-ROS simulation remains independent and can simulate saving without registered sensors', async t => {
  const h = setup(t, { debug: true, noRosDebug: true, noSensors: true });
  await enter(h);
  assert.equal(h.calls.sockets.length, 0);
  assert.equal(h.page.armList.device[3].current, 0.5);
  assert.equal(h.page.loading.value, true);
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves.length, 1);
  assert.equal(h.calls.saves[0].is_debug, true);
  assert.equal(h.calls.saves[0].drawing_id, null);
});

test('real entry requires a valid confirmed SEG instead of guessing it from the business module', async t => {
  const h = setup(t, {
    debug: true,
    tabWorkflow: { sessionId: 'bad-seg', step: 3 },
    query: { module_id: 0, device_id: 0, x: 1, y: 1, session: 'bad-seg', from_workbench: '1' },
    resume: () => ({ valid: true, reason: null, session: { ...heldSession({ id: 'bad-seg' }), seg: null, bindings: [{ module_id: 0, device_id: 0, x: 1, y: 1, seg: null, unit_ids: [ARM1_ID] }] } }),
  });
  await h.mount();
  assert.equal(h.page.isReady.value, false);
  assert.equal(h.page.initDialogVisible.value, false);
  assert.ok(h.errors.some(text => text.includes('SEG')));
  assert.ok(h.navigations.includes('/ModuleManagement'));
});

test('foreign modules, wrong arm/type and missing module cannot update actual values', async t => {
  const h = setup(t, { debug: true, seg: 3 });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  const receive = payload => h.calls.sockets[0].receive({ module_id: 3, device_id: 1, data_type: 'rotation_axis_encoder', position: 9, ...payload });
  receive({ module_id: 7 });
  receive({ module_id: 17 });
  receive({ module_id: null });
  receive({ module_id_space: 'business' });
  receive({ device_id: 4 });
  receive({ data_type: 'swing_axis_encoder' });
  assert.equal(h.page.fieldStatus('rotation'), 'waiting');
  assert.equal(h.page.displayFeedback('rotation', 0), '—');
  receive({ position: 0 });
  assert.equal(h.page.fieldStatus('rotation'), 'current');
  assert.equal(h.page.displayFeedback('rotation', 0), '0.00');
});


test('arrival and stop events surface device evidence and update the measured value', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  h.page.applyFeedback({ module_id: 0, module_id_space: 'seg', device_id: 1, data_type: 'arrive_notification',
    angle: 250, pos_error: 0, status_bits: 5, flags: 3 });
  assert.equal(h.page.armList.device[0].current, 2.5);
  assert.equal(h.page.deviceEvents.value.length, 1);
  assert.match(h.page.deviceEvents.value[0].text, /到位实测 2\.50°/);
  assert.equal(h.page.deviceEvents.value[0].type, 'info');
  assert.equal(h.page.fieldStatus('rotation'), 'current');
  h.page.applyFeedback({ module_id: 0, module_id_space: 'seg', device_id: 1, data_type: 'stop_notification',
    stop_reason: 1, output_level: 0 });
  assert.equal(h.page.deviceEvents.value.length, 2);
  assert.match(h.page.deviceEvents.value[0].text, /停止事件：原因 到位/);
  h.page.applyFeedback({ module_id: 0, module_id_space: 'seg', device_id: 1, data_type: 'arrive_notification',
    angle: 0, pos_error: 5, status_bits: 32, flags: 0 });
  assert.equal(h.page.deviceEvents.value[0].type, 'warning');
  assert.equal(h.page.armList.device[0].current, 0);
});
test('missing, invalid and nonfinite samples do not overwrite or refresh actual zero', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  const receive = position => h.page.applyFeedback({ module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position });
  receive(0);
  h.advance(60000);
  for (const value of [null, undefined, '', false, [], 'invalid', NaN, Infinity]) receive(value);
  assert.equal(h.page.armList.device[0].current, 0);
  assert.equal(h.page.fieldStatus('rotation'), 'stale');
  assert.equal(h.page.fieldStatus('swing'), 'waiting');
});

test('axis, pressure and each IMU component have independent validity and freshness', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  h.page.applyFeedback({ module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: 12 });
  assert.equal(h.page.loading.value, false);
  assert.equal(h.page.fieldStatus('pressure'), 'waiting');
  h.page.applyFeedback(pressureFrame({ position: 0 }));
  h.page.applyFeedback({ module_id: 0, device_id: 21, data_type: 'imu_pose', x: 4, y: null, z: 'invalid', swing_angle: 0 });
  assert.equal(h.page.fieldStatus('x'), 'current');
  assert.equal(h.page.fieldStatus('y'), 'waiting');
  assert.equal(h.page.fieldStatus('z'), 'waiting');
  assert.equal(h.page.fieldStatus('swing_angle'), 'current');
  h.advance(6000);
  assert.equal(h.page.fieldStatus('rotation'), 'current');
  assert.equal(h.page.fieldStatus('x'), 'stale');
  assert.equal(h.page.fieldStatus('pressure'), 'current');
  h.advance(5000);
  assert.equal(h.page.fieldStatus('pressure'), 'stale');
  h.page.applyFeedback({ module_id: 0, device_id: 21, data_type: 'imu_pose', x: 0, valid_fields: ['x'] });
  assert.equal(h.page.fieldStatus('x'), 'current');
  assert.equal(h.page.imuFeedback.x, 0);
  assert.equal(h.page.fieldStatus('swing_angle'), 'stale');
});

test('restored caches are historical until a new valid sample, and disconnect expires current samples', async t => {
  const h = setup(t, { debug: true });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  const sample = { module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: 12 };
  h.page.applyFeedback(sample);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  assert.equal(h.page.fieldStatus('rotation'), 'history');
  assert.equal(h.page.armList.device[0].current, 12);
  h.page.applyFeedback(sample);
  assert.equal(h.page.fieldStatus('rotation'), 'current');
  h.calls.sockets[0].close();
  assert.equal(h.page.fieldStatus('rotation'), 'stale');
  assert.equal(h.page.armList.device[0].current, 12);
});

test('unknown measurements save as null and historical measurements retain their status', async t => {
  const h = setup(t, { debug: true });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  await h.page.handleSaveConfig();
  const first = h.calls.saves[0];
  // 下位机不回传初始值，基准固定 0，即使没有反馈也写 0 而不是 null
  assert.equal(first.devices[0].initial, 0);
  assert.equal(first.devices[0].current, null);
  assert.equal(first.devices[0].requested_delta, null);
  assert.equal(first.devices[3].current, null);
  assert.equal(first.x, null);
  assert.equal(first.feedback_state.pressure.status, 'waiting');
  h.page.applyFeedback({ module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: 0 });
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  await h.page.handleSaveConfig();
  const second = h.calls.saves[1];
  assert.equal(second.devices[0].initial, 0);
  assert.equal(second.devices[0].current, null);
  assert.equal(second.devices[0].raw_current, 0);
  assert.equal(second.devices[0].position_mode, 'relative');
  assert.equal(second.devices[0].reference_position, null);
  assert.equal(second.feedback_state.rotation.status, 'history');
});

test('calibration mode marks the saved snapshot as a zeroing value in the database remark', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  // 基准初始值固定 0：反馈只更新实测值
  h.page.applyFeedback({ module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: 12 });
  assert.equal(h.page.armList.device[0].current, 12);
  assert.equal(h.page.armList.device[0].initial, 0);

  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[0].calibrated, false);
  assert.equal(h.calls.saves[0].notes, null);
  assert.equal(h.calls.saves[0].devices[0].initial, 0);

  h.page.calibrateMode.value = true;
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[1].calibrated, true);
  assert.match(h.calls.saves[1].notes, /^校零：机械臂 1/);
  assert.match(h.calls.saves[1].notes, /人工下发归位后保存/);
  // 保存成功后自动熄灭，避免下一组微调值被误标
  assert.equal(h.page.calibrateMode.value, false);

  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[2].calibrated, false);
  assert.equal(h.calls.saves[2].notes, null);
});

test('saving refreshes the age/status clock even if the browser has throttled timers', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  h.page.applyFeedback({ module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: 2 });
  h.elapseWithoutTimers(60000);
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[0].feedback_state.rotation.status, 'stale');
  assert.equal(h.calls.saves[0].feedback_state.rotation.age_ms, 60000);
});

test('ACK events show acceptance/rejection without changing measurements or retrying a command', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  const ack = { data_type: 'cmd_ack', module_id: 0, device_id: 1, ack_msg: 1, result: 0, detail: 0,
    module_resolution: 'resolved', business_module_id: 0, module_candidates: [0], raw: { module_id: 0 } };
  h.page.applyFeedback(ack);
  assert.match(h.page.ackEvents.value[0].text, /收到接受回执/);
  assert.match(h.page.ackEvents.value[0].text, /不表示运动完成/);
  assert.equal(h.page.fieldStatus('rotation'), 'waiting');
  h.page.applyFeedback({ ...ack, module_id: 0, result: 3, detail: 1 });
  assert.match(h.page.ackEvents.value[0].text, /拒绝：参数越界/);
  h.page.applyFeedback({ ...ack, ack_msg: 4, result: 3 });
  assert.match(h.page.ackEvents.value[0].text, /MSG=4/);
  assert.doesNotMatch(h.page.ackEvents.value[0].text, /本次微调/);
  assert.equal(h.calls.adjusts.length, 0);
  assert.equal(h.page.isReady.value, true);
});

test('ACK history belongs to its arm and a new initial configuration clears all previous arm ACKs', async t => {
  const h = setup(t, { debug: true }); await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  const ack = { data_type: 'cmd_ack', module_id: 0, device_id: 1, ack_msg: 1, result: 0, detail: 0,
    module_resolution: 'resolved', business_module_id: 0 };
  h.page.applyFeedback(ack);
  const firstArmText = h.page.ackEvents.value[0].text;
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.ackEvents.value.length, 0);
  h.page.applyFeedback({ ...ack, device_id: 4, result: 1 });
  const secondArmText = h.page.ackEvents.value[0].text;
  assert.match(secondArmText, /轴 4.*轴忙/);
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  assert.equal(h.page.ackEvents.value.length, 1);
  assert.equal(h.page.ackEvents.value[0].text, firstArmText);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.ackEvents.value.length, 1);
  assert.equal(h.page.ackEvents.value[0].text, secondArmText);
  await h.page.openConfiguration();
  h.page.draftInitConfig.unitRowIds = [ARM1_ROW_ID, ARM2_ROW_ID];
  await h.page.confirmInitConfig();
  assert.equal(h.page.initConfig.unitId, 21);
  assert.equal(h.page.ackEvents.value.length, 0);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.ackEvents.value.length, 0);
  assert.equal(h.calls.adjusts.length, 0);
});

test('foreign ACKs are isolated while ambiguous or legacy ACKs stay explicitly unattributed', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  const ack = { data_type: 'cmd_ack', module_id: 1, device_id: 1, ack_msg: 1, result: 0, detail: 0 };
  h.page.applyFeedback({ ...ack, module_resolution: 'resolved', business_module_id: 14 });
  h.page.applyFeedback({ ...ack, device_id: 4, module_resolution: 'resolved', business_module_id: 0 });
  assert.equal(h.page.ackEvents.value.length, 0);
  h.page.applyFeedback({ ...ack, module_resolution: 'ambiguous', module_candidates: [1, 17], business_module_id: null });
  assert.match(h.page.ackEvents.value[0].text, /归属待确认/);
  assert.match(h.page.ackEvents.value[0].raw, /module_candidates/);
  for (let index = 0; index < 25; index++) h.page.applyFeedback(ack);
  assert.equal(h.page.ackEvents.value.length, 20);
  assert.match(h.page.ackEvents.value[0].text, /归属待确认/);
  assert.equal(h.calls.adjusts.length, 0);
});

test('freshness policy overrides are validated and simulation is always explicitly marked', async t => {
  assert.deepEqual(JSON.parse(JSON.stringify(feedbackState.feedbackTimeouts({ VITE_ROS_AXIS_STALE_MS: 900, VITE_ROS_PRESSURE_STALE_MS: -1, VITE_ROS_IMU_STALE_MS: 'invalid' }))), { axis: 900, pressure: 10000, imu: 5000 });
  const h = setup(t, { debug: true, noRosDebug: true });
  await enter(h);
  h.advance(99999);
  assert.equal(h.page.fieldStatus('rotation'), 'simulated');
  assert.equal(h.page.fieldStatus('pressure'), 'simulated');
});


test('backend simulated batches keep polling rather than using frontend-only completion', async t => {
  const h = setup(t, { debug: true, adjust: async () => ({ data: batch({ simulated: true }) }),
    poll: async () => batch({ simulated: true, status: 'completed', target_locked: false }) });
  await enter(h);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  await h.page.pollBatch();
  assert.equal(h.calls.polls, 1);
  assert.equal(h.page.busy.value, false);
});

test('backend mock telemetry is displayed as simulated and cannot be confused with real feedback', async t => {
  const h = setup(t, { debug: true }); await enter(h);
  h.page.applyFeedback({ data_type: 'rotation_axis_encoder', module_id: 0, module_id_space: 'seg', device_id: 1,
    position: 2, position_valid: true, simulated: true });
  assert.equal(h.page.fieldStatus('rotation'), 'simulated');
});

test('changing connections invalidates the old arm session and sends no movement', async t => {
  const h = setup(t, { debug: true }); await enter(h);
  assert.equal(h.page.isReady.value, true);
  h.page.connectionChanged();
  assert.equal(h.page.isReady.value, false);
  assert.equal(h.page.confirmedSeg.value, null);
  assert.equal(h.calls.adjusts.length, 0);
});


test('empty business drawing library can use the backend builtin mock option and save without inventing a drawing ID', async t => {
  const h = setup(t, { drawingMode: 'mock', noDrawings: true }); await enter(h);
  assert.equal(h.page.isReady.value, true);
  assert.equal(h.calls.coordinates[0].drawing_id, null);
  assert.equal(h.calls.coordinates[0].drawing_source, 'builtin_mock');
  assert.equal(h.navigations.length, 0);
  await h.page.handleSaveConfig();
  assert.equal(h.calls.saves[0].drawing_id, null);
  assert.equal(h.calls.saves[0].drawing_source, 'builtin_mock');
  assert.equal(h.calls.saves[0].is_debug, false);
});

test('redraw cancellation and arm switching preserve builtin drawing source', async t => {
  const h = setup(t, { drawingMode: 'mock', noDrawings: true }); await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  h.page.selectedArmRowId.value = ARM2_ROW_ID; await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.initConfig.drawingSource, 'builtin_mock');
  assert.equal(h.page.isReady.value, true);
  h.page.openDrawingDialog();
  assert.equal(h.page.initDialogVisible.value, true);
});

test('switching arms displays only that arm batch and restores each completed record on return', async t => {
  const h = setup(t, { debug: true, adjust: async payload => ({ data: batch({
    ...payload, id: `completed-${payload.unit_id}`, status: 'completed', target_locked: false,
    message: `completed arm ${payload.unit_id}`,
    steps: payload.adjustments.map(item => ({ ...item, device_id: 1, status: 'completed' })),
  }) }) });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  assert.equal(h.page.batchState.value.unit_id, 21);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.batchState.value, null);
  h.page.armList.device[1].adjust = 3;
  await h.page.confirmAdjustments();
  assert.equal(h.page.batchState.value.unit_id, 22);
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  assert.equal(h.page.batchState.value.id, 'completed-21');
  assert.equal(h.page.batchState.value.steps[0].parameter_name, 'rotation');
  assert.equal(h.page.batchState.value.steps[0].position, 2);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.batchState.value.id, 'completed-22');
  assert.equal(h.page.batchState.value.steps[0].parameter_name, 'swing');
  assert.equal(h.page.batchState.value.steps[0].position, 3);
  assert.equal(h.calls.adjusts.length, 2);
});

test('switching to an already configured arm with no batch clears the previous arm record', async t => {
  const h = setup(t, { debug: true }); await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  assert.equal(h.page.batchState.value.unit_id, 21);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.batchState.value, null);
  assert.equal(h.page.busy.value, false);
  await h.page.handleArmSwitch(ARM1_ROW_ID);
  assert.equal(h.page.batchState.value.unit_id, 21);
  assert.equal(h.calls.adjusts.length, 1);
});

test('a new initial configuration clears prior arm profiles and shares its newly dispatched drawing', async t => {
  let session = 1;
  const h = setup(t, { drawings: [{ drawingId: 7, drawingName: 'first drawing' }, { drawingId: 9, drawingName: 'new drawing' }],
    coordinate: async payload => ({ code: 200, views: {
    front: `/session-${session}/drawing-${payload.drawing_id}/front`,
  } }) });
  await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  // 图纸模式下要先等基准锁定才允许下发，否则算不出应到
  drawingArmFeedback(h, 2, [30, 5, 9]);
  drawingArmFeedback(h, 2, [40, 7, 11]);
  drawingStillness(h, [[2, [40, 7, 11]]]);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  assert.equal(h.page.batchState.value.unit_id, 22);
  assert.equal(h.page.armProfiles[String(ARM2_ROW_ID)].drawingId, 7);
  await h.page.handleArmSwitch(ARM1_ROW_ID);

  session = 2;
  h.page.openDrawingDialog();
  h.page.draftInitConfig.drawingId = 9;
  await h.page.confirmInitConfig();
  assert.equal(h.page.isReady.value, true);
  assert.equal(h.page.initConfig.drawingId, 9);
  assert.equal(h.calls.coordinates.length, 2);
  await h.page.handleArmSwitch(ARM2_ROW_ID);
  assert.equal(h.page.initConfig.unitId, 22);
  assert.equal(h.page.initConfig.drawingId, 9);
  assert.equal(h.page.armProfiles[String(ARM2_ROW_ID)].drawingId, 9);
  assert.match(h.page.pointCloudViews.value[0].url, /session-2\/drawing-9\/front/);
  assert.equal(h.calls.adjusts.length, 1);
});

for (const target of ['same arm', 'another arm']) {
  for (const outcome of ['success', 'empty', 'error']) {
    test(`a late ${outcome} query cannot overwrite a new batch on ${target}`, async t => {
      const pending = deferred();
      let submissions = 0;
      const h = setup(t, { debug: true, poll: () => pending.promise, adjust: async payload => {
        submissions++;
        return { data: batch({
          ...payload, id: `batch-${submissions}`, status: submissions === 1 ? 'completed' : 'executing',
          target_locked: submissions !== 1, message: `batch ${submissions}`,
          steps: payload.adjustments.map(item => ({ ...item, device_id: 1, status: submissions === 1 ? 'completed' : 'pending' })),
        }) };
      } });
      await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
      h.page.armList.device[0].adjust = 2;
      await h.page.confirmAdjustments();
      const previous = h.page.batchState.value;
      const polling = h.page.pollBatch();
      if (target === 'another arm') await h.page.handleArmSwitch(ARM2_ROW_ID);
      h.page.armList.device[0].adjust = 3;
      await h.page.confirmAdjustments();
      const current = h.page.batchState.value;
      assert.equal(current.id, 'batch-2');
      assert.equal(h.page.busy.value, true);
      if (outcome === 'error') pending.reject(new Error('late old query failed'));
      else pending.resolve(outcome === 'success' ? previous : null);
      await polling;
      assert.equal(h.page.batchState.value, current);
      assert.equal(h.page.batchState.value.id, 'batch-2');
      assert.equal(h.page.batchState.value.message, 'batch 2');
      assert.equal(h.page.batchState.value.unit_id, target === 'same arm' ? 21 : 22);
      assert.equal(h.page.busy.value, true);
      assert.equal(h.page.armList.device[0].adjust, 3);
      assert.equal(h.calls.adjusts.length, 2);
      assert.equal(h.calls.polls, 1);
    });
  }
}

for (const outcome of ['empty', 'error']) {
  test(`a late ${outcome} query after changing to an arm with no batch leaves its context empty`, async t => {
    const pending = deferred();
    const h = setup(t, { debug: true, poll: () => pending.promise });
    await enter(h, [ARM1_ROW_ID, ARM2_ROW_ID]);
    h.page.armList.device[0].adjust = 2;
    await h.page.confirmAdjustments();
    const polling = h.page.pollBatch();
    await h.page.handleArmSwitch(ARM2_ROW_ID);
    assert.equal(h.page.batchState.value, null);
    if (outcome === 'error') pending.reject(new Error('old arm query failed'));
    else pending.resolve(null);
    await polling;
    assert.equal(h.page.batchState.value, null);
    assert.equal(h.page.busy.value, false);
    assert.equal(h.page.initConfig.unitId, 22);
    assert.equal(h.calls.adjusts.length, 1);
  });
}

test('resetting control context clears the old batch record and its polling timer', async t => {
  const h = setup(t, { debug: true, adjust: async () => ({ data: batch() }) });
  await enter(h);
  const baseTimers = h.timers.size;
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  assert.equal(h.page.batchState.value.id, 'batch-test');
  assert.equal(h.timers.size, baseTimers + 1);
  h.page.resetControlState();
  assert.equal(h.page.batchState.value, null);
  assert.equal(h.timers.size, baseTimers);
  assert.equal(h.calls.adjusts.length, 1);
});

test('both angular inputs use a 0.01-degree step and two decimal places', () => {
  const inputs = [...descriptor.template.content.matchAll(/<el-input-number\b[^>]*\/>/g)].map(match => match[0]);
  assert.equal(inputs.length, 3);
  for (const input of inputs.slice(0, 2)) {
    assert.match(input, /:step="0\.01"/);
    assert.match(input, /:precision="2"/);
  }
  assert.doesNotMatch(inputs[2], /:step=|:precision=/);
});

test('0.01-degree angular increments reach batch submission without truncation', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  h.page.armList.device[0].adjust = 0.01;
  h.page.armList.device[1].adjust = -0.01;
  await h.page.confirmAdjustments();
  assert.deepEqual(Array.from(h.calls.adjusts[0].adjustments, item => ({ ...item })), [
    { parameter_name: 'rotation', position: 0.01 },
    { parameter_name: 'swing', position: -0.01 },
  ]);
});

// ========== 会话保持与续接 ==========
const SESSION_SETTINGS = { 'mes.finetuning.session.settings': JSON.stringify({ enabled: true, ttlMinutes: 30 }) };
const heldSession = overrides => ({
  id: 'session-1', module_id: 0, device_id: 0, x: 1, y: 1, seg: 3,
  unit_ids: [21, 22], connection_revision: 0, ...overrides,
});
const snapshotOf = (rowId = ARM1_ROW_ID) => ({
  selectedArmRowId: rowId,
  armProfiles: {
    [rowId]: {
      unitRowId: rowId, unitId: ARM1_ID, drawingId: 0, drawingSource: 'database', drawingSimulated: false, configured: true,
      device: [
        { deviceId: 1, initial: 10, adjust: 1.5, current: 12, initialLocked: true, label: '底座旋转调整值' },
        { deviceId: 2, initial: 2, adjust: 0, current: 2, initialLocked: true, label: '摆动调整值' },
        { deviceId: 3, initial: 3, adjust: 0, current: 3, initialLocked: true, label: '伸缩杆调整值' },
        { deviceId: 21, initial: 0, current: 0.4 },
      ],
      imu: { swingAngle: 1, rotationAngle: 2, x: 0, y: 0, z: 0 },
      pressureSensorId: 31, feedbackMarks: {}, pointCloudViews: [], showPointCloudViews: false, batch: null, ackEvents: [],
    },
  },
});

test('held sessions recheck cached pressure IDs and ignore readings from inactive modes', async t => {
  for (const [pressureMode, cachedId, noSensors, expectedId, expectedStatus] of [
    ['real', 0, false, 31, 'waiting'], ['real', 31, true, 0, 'waiting'],
    ['off', 31, false, 0, 'off'], ['mock', 31, false, 0, 'simulated'],
  ]) {
    const session = heldSession({ seg: 0 });
    const snapshot = snapshotOf();
    snapshot.armProfiles[ARM1_ROW_ID].pressureSensorId = cachedId;
    snapshot.armProfiles[ARM1_ROW_ID].feedbackMarks.pressure = { receivedAt: 99, historical: false };
    const h = setup(t, {
      debug: true, pressureMode, noSensors,
      localStorage: memoryStorage(SESSION_SETTINGS),
      sessionStorage: memoryStorage({ 'mes.finetuning.session.snapshot.session-1': JSON.stringify(snapshot) }),
      sessionState: () => ({ session, latest: session, reason: null }),
      resume: () => ({ valid: true, reason: null, session }),
    });
    await h.mount();
    assert.equal(h.page.initConfig.sensorId, expectedId);
    assert.equal(h.page.fieldStatus('pressure'), expectedStatus);
    assert.equal(h.page.pressureSaveBlocked.value, noSensors);
    assert.equal(h.page.armList.device[0].current, 12);
    assert.equal(h.calls.confirms.length, 0);
  }
});

test('valid held session resumes without sending module confirm', async t => {
  const session = heldSession();
  const h = setup(t, {
    debug: true,
    localStorage: memoryStorage(SESSION_SETTINGS),
    sessionState: () => ({ session, latest: session, reason: null }),
    resume: () => ({ valid: true, reason: null, session }),
  });

  await h.mount();

  assert.equal(h.calls.confirms.length, 0);
  assert.equal(h.calls.resumes, 1);
  assert.equal(h.page.initDialogVisible.value, false);
  assert.equal(h.page.confirmedSeg.value, 3);
  assert.deepEqual(Array.from(h.page.confirmedUnitIds.value), [21, 22]);
  assert.equal(h.page.resumedFromSession.value, true);
  assert.equal(h.page.activeSession.value.id, 'session-1');
  assert.equal(h.page.armIdList.value.length, 2);
});

test('resume restores per-arm snapshot values and stays locked out of a new handshake', async t => {
  const session = heldSession();
  const snapshotStore = memoryStorage({ 'mes.finetuning.session.snapshot.session-1': JSON.stringify(snapshotOf(ARM1_ROW_ID)) });
  const h = setup(t, {
    debug: true,
    localStorage: memoryStorage(SESSION_SETTINGS),
    sessionStorage: snapshotStore,
    sessionState: () => ({ session, latest: session, reason: null }),
    resume: () => ({ valid: true, reason: null, session }),
  });

  await h.mount();

  assert.equal(h.calls.confirms.length, 0);
  assert.equal(h.page.selectedArmRowId.value, ARM1_ROW_ID);
  assert.equal(h.page.armList.device[0].adjust, 1.5);
  assert.equal(h.page.armList.device[0].initial, 10);
  assert.equal(h.page.armProfiles[String(ARM1_ROW_ID)].configured, true);
  assert.equal(h.page.displayAxisFeedback(0), '—');
  assert.equal(h.page.axisFeedbackLabel(0), '等待本次下发');
});

test('session snapshots preserve the latest measured relative motion and restore it as historical', async t => {
  const h = setup(t, { debug: true, adjust: async payload => ({ data: relativeBatch(payload, { rotation: 12 }) }) });
  await enter(h);
  const receive = value => h.page.applyFeedback({
    module_id: 0, device_id: 1, data_type: 'rotation_axis_encoder', position: value,
  });
  receive(12);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();
  receive(14);
  h.page.applyFeedback({ module_id: 0, device_id: 21, data_type: 'imu_pose', x: 12, rotation_angle: 3 });
  h.page.activeSession.value = heldSession({ seg: 0 });
  h.sessionSettings().setEnabled(true);
  h.page.persistSnapshot();
  const snapshotText = h.storages.session.getItem('mes.finetuning.session.snapshot.session-1');
  const stored = JSON.parse(snapshotText);
  assert.equal(stored.armProfiles[String(ARM1_ROW_ID)].device[0].current, 14);
  assert.equal(stored.armProfiles[String(ARM1_ROW_ID)].device[0].referencePosition, 12);
  assert.equal(stored.armProfiles[String(ARM1_ROW_ID)].device[0].requestedDelta, 2);
  assert.equal(stored.armProfiles[String(ARM1_ROW_ID)].device[0].referenceReady, true);
  assert.equal(stored.armProfiles[String(ARM1_ROW_ID)].imu.x, 12);

  const session = heldSession({ seg: 0 });
  const resumed = setup(t, { debug: true,
    localStorage: memoryStorage(SESSION_SETTINGS),
    sessionStorage: memoryStorage({ 'mes.finetuning.session.snapshot.session-1': snapshotText }),
    sessionState: () => ({ session, latest: session, reason: null }),
    resume: () => ({ valid: true, reason: null, session }),
  });
  await resumed.mount();
  assert.equal(resumed.page.displayAxisFeedback(0), '2.00');
  assert.match(resumed.page.axisFeedbackLabel(0), /历史缓存/);
  assert.equal(resumed.page.imuFeedback.x, 12);
  assert.equal(resumed.page.imuFeedback.rotationAngle, 3);
  await resumed.page.handleSaveConfig();
  assert.equal(resumed.calls.saves[0].devices[0].current, 2);
  assert.equal(resumed.calls.saves[0].devices[0].requested_delta, 2);
  assert.equal(resumed.calls.saves[0].devices[0].raw_current, 14);
  assert.equal(resumed.calls.saves[0].devices[0].reference_position, 12);
});

test('locked drawing baselines survive session resume with their measured cumulative offset', async t => {
  const h = setup(t, { adjust: async payload => ({ data: relativeBatch(payload, { rotation: 20 }) }) });
  await enter(h);
  drawingArmFeedback(h, 1, [10, 4, 8]);
  drawingArmFeedback(h, 1, [20, 6, 9]);
  drawingStillness(h, [[1, [20, 6, 9]]]);
  h.page.armList.device[0].adjust = 3;
  await h.page.confirmAdjustments();
  drawingArmFeedback(h, 1, [23, 6, 9]);
  const session = heldSession({ seg: 0, connection_revision: null });
  h.page.activeSession.value = session;
  h.sessionSettings().setEnabled(true);
  h.page.persistSnapshot();
  const snapshotText = h.storages.session.getItem('mes.finetuning.session.snapshot.session-1');
  const resumed = setup(t, {
    localStorage: memoryStorage(SESSION_SETTINGS),
    sessionStorage: memoryStorage({ 'mes.finetuning.session.snapshot.session-1': snapshotText }),
    sessionState: () => ({ session, latest: session, reason: null }),
    resume: () => ({ valid: true, reason: null, session }),
  });
  await resumed.mount();
  assert.equal(resumed.page.activeDrawingBaseline.value.status, 'locked');
  assert.equal(resumed.page.displayDrawingReference(0), '20.00');
  assert.equal(resumed.page.displayAxisFeedback(0), '3.00');
  assert.match(resumed.page.axisFeedbackLabel(0), /历史缓存/);
  await resumed.page.handleSaveConfig();
  assert.equal(resumed.calls.saves[0].devices[0].initial, 20);
  assert.equal(resumed.calls.saves[0].devices[0].reference_source, 'drawing_settled');
});

test('continuous telemetry and page hiding persist the latest fixed drawing baseline', async t => {
  const h = setup(t);
  await enter(h);
  drawingArmFeedback(h, 1, [10, 4, 8]);
  drawingArmFeedback(h, 1, [20, 6, 9]);
  drawingStillness(h, [[1, [20, 6, 9]]]);
  h.page.activeSession.value = heldSession({ seg: 0, connection_revision: null });
  h.sessionSettings().setEnabled(true);
  for (let sample = 0; sample < 6; sample++) {
    h.elapseWithoutTimers(100);
    drawingArmFeedback(h, 1, [20, 6, 9]);
    await vue.nextTick();
  }
  h.flushTimeouts();
  const key = 'mes.finetuning.session.snapshot.session-1';
  let saved = JSON.parse(h.storages.session.getItem(key));
  assert.equal(saved.drawingBaselines['21'].values[0], 20);
  assert.equal(saved.armProfiles[String(ARM1_ROW_ID)].device[0].current, 20);
  drawingArmFeedback(h, 1, [23, 6, 9]);
  h.windowEvents.get('pagehide')();
  saved = JSON.parse(h.storages.session.getItem(key));
  assert.equal(saved.drawingBaselines['21'].values[0], 20);
  assert.equal(saved.armProfiles[String(ARM1_ROW_ID)].device[0].current, 23);
});

test('unfinished drawing baselines restart the full ten-second observation after a refresh', async t => {
  const h = setup(t);
  await enter(h);
  drawingArmFeedback(h, 1, [10, 4, 8]);
  drawingArmFeedback(h, 1, [20, 6, 9]);
  drawingStillness(h, [[1, [20, 6, 9]]], 4);
  const session = heldSession({ seg: 0, connection_revision: null });
  h.page.activeSession.value = session;
  h.sessionSettings().setEnabled(true);
  h.page.persistSnapshot();
  const snapshotText = h.storages.session.getItem('mes.finetuning.session.snapshot.session-1');
  const resumed = setup(t, {
    localStorage: memoryStorage(SESSION_SETTINGS),
    sessionStorage: memoryStorage({ 'mes.finetuning.session.snapshot.session-1': snapshotText }),
    sessionState: () => ({ session, latest: session, reason: null }),
    resume: () => ({ valid: true, reason: null, session }),
  });
  await resumed.mount();
  assert.equal(resumed.page.activeDrawingBaseline.value.stableSince, null);
  drawingArmFeedback(resumed, 1, [20, 6, 9]);
  drawingStillness(resumed, [[1, [20, 6, 9]]], 6);
  assert.equal(resumed.page.activeDrawingBaseline.value.values, null);
  drawingStillness(resumed, [[1, [20, 6, 9]]], 4);
  assert.equal(resumed.page.displayDrawingReference(0), '20.00');
});

test('completed legacy snapshots refresh relative results without clearing new drafts', async t => {
  const session = heldSession();
  const oldWarning = '到位角 14.45 与期望 14.00 相差 +0.45';
  const cached = snapshotOf();
  cached.armProfiles[String(ARM1_ROW_ID)].batch = batch({ id: 'old-batch', request_id: 'old-request',
    status: 'completed', target_locked: false, message: `轴 1 已观测到运行、到位及空闲；${oldWarning}`,
    steps: [{ parameter_name: 'rotation', device_id: 1, position: 2, status: 'completed',
      expected_position: 14, observed_angle: 14.45, warning: oldWarning }],
  });
  const pending = deferred();
  const h = setup(t, { debug: true,
    localStorage: memoryStorage(SESSION_SETTINGS),
    sessionStorage: memoryStorage({ 'mes.finetuning.session.snapshot.session-1': JSON.stringify(cached) }),
    sessionState: () => ({ session, latest: session, reason: null }),
    resume: () => ({ valid: true, reason: null, session }),
    poll: () => pending.promise,
  });
  await h.mount();
  assert.equal(h.calls.polls, 1);
  assert.equal(h.page.armList.device[0].requestedDelta, 2);
  assert.equal(h.page.batchState.value.steps[0].warning, undefined);
  assert.equal(h.page.batchState.value.message, '正在读取历史批次的相对运动结果');
  h.page.armList.device[0].adjust = 3;
  pending.resolve({ ...cached.armProfiles[String(ARM1_ROW_ID)].batch, message: '历史相对结果已读取', steps: [{
    ...cached.armProfiles[String(ARM1_ROW_ID)].batch.steps[0], start_position: 12, observed_delta: 2.45,
    warning: '本次实际转动 2.45°，指令增量 2.00°，相差 +0.45°',
  }] });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.page.armList.device[0].adjust, 3);
  assert.equal(h.page.armList.device[0].referencePosition, 12);
  assert.equal(h.page.batchState.value.steps[0].observed_delta, 2.45);
  assert.match(h.page.batchState.value.steps[0].warning, /本次实际转动/);
});

test('resume is refused when the requested module differs from the held session', async t => {
  const session = heldSession({ module_id: 14 });
  const h = setup(t, {
    debug: true,
    localStorage: memoryStorage(SESSION_SETTINGS),
    sessionState: () => ({ session, latest: session, reason: null }),
    resume: () => ({ valid: true, reason: null, session }),
  });

  await h.mount();

  // 不套用到另一个模块，且不再弹旧版 0/5 弹窗，直接拦回工作台
  assert.equal(h.page.initDialogVisible.value, false);
  assert.equal(h.page.resumedFromSession.value, false);
  assert.equal(h.page.activeSession.value, null);
  assert.ok(h.navigations.includes('/ModuleManagement'));
  assert.ok(h.warnings.some(text => String(text).includes('未绑定目标模块')));
});

test('explicit session link with expired record warns and redirects to workbench', async t => {
  const h = setup(t, {
    debug: true,
    query: { module_id: 0, device_id: 0, x: 1, y: 1, session: 'session-1', from_workbench: '1' },
    localStorage: memoryStorage(SESSION_SETTINGS),
    sessionState: () => ({ session: null, latest: heldSession(), reason: 'expired' }),
    resume: () => ({ valid: false, reason: 'expired', session: null }),
  });

  await h.mount();

  assert.equal(h.calls.confirms.length, 0);
  assert.equal(h.page.initDialogVisible.value, false);
  assert.ok(h.navigations.includes('/ModuleManagement'));
  assert.ok(h.warnings.some(text => String(text).includes('已超过保持时长')));
});

test('session API is untouched when session hold is off and unbound entry redirects to workbench', async t => {
  const h = setup(t, { debug: true });

  await h.mount();

  assert.equal(h.calls.sessions, 0);
  assert.equal(h.calls.resumes, 0);
  assert.equal(h.page.initDialogVisible.value, false);
  assert.ok(h.navigations.includes('/ModuleManagement'));
});

test('handshake registers session and persists a local snapshot for the next visit', async t => {
  const session = heldSession({ seg: 0 });
  const snapshotStore = memoryStorage();
  const h = setup(t, {
    debug: true,
    localStorage: memoryStorage(SESSION_SETTINGS),
    sessionStorage: snapshotStore,
    confirm: payload => ({
      code: 200,
      data: {
        seg: 0,
        connection_revision: 0,
        session: { ...session, unit_ids: payload.unit_ids },
        confirmations: payload.unit_ids.map(unit_id => ({ unit_id, confirmed: true })),
      },
    }),
  });

  await enter(h);
  assert.equal(h.page.activeSession.value.id, 'session-1');

  h.page.persistSnapshot();
  const saved = JSON.parse(snapshotStore.getItem('mes.finetuning.session.snapshot.session-1'));
  assert.equal(saved.confirmedSeg, 0);
  assert.ok(saved.armProfiles[String(h.page.initConfig.unitRowId)].configured);
});

test('ending the session closes the record and drops the local snapshot', async t => {
  const session = heldSession();
  const snapshotStore = memoryStorage({ 'mes.finetuning.session.snapshot.session-1': JSON.stringify(snapshotOf(ARM1_ROW_ID)) });
  const h = setup(t, {
    debug: true,
    localStorage: memoryStorage(SESSION_SETTINGS),
    sessionStorage: snapshotStore,
    sessionState: () => ({ session, latest: session, reason: null }),
    resume: () => ({ valid: true, reason: null, session }),
  });

  await h.mount();
  await h.page.endSession();

  assert.equal(h.calls.closes, 1);
  assert.equal(h.page.activeSession.value, null);
  assert.equal(h.page.resumedFromSession.value, false);
  assert.equal(snapshotStore.getItem('mes.finetuning.session.snapshot.session-1'), null);
});

// ========== ROS2 V2 SEG 0、臂号 21~25 与失压 31~35 回归（PR #52） ==========
test('registered grid address 17 routes to SEG 0, missing or ambiguous address never selects a target', async t => {
  const workbench = parse(read('../src/components/Main/ModulePage/ModuleManagement.vue'));
  const container = pinia.createPinia();
  pinia.setActivePinia(container);
  const routes = [];
  const confirms = [];
  const sessionStoreMod = evaluate(read('../src/stores/fineTuningSession.ts'), { vue, pinia }, {
    localStorage: memoryStorage(),
    sessionStorage: memoryStorage(),
  });
  const scope = vue.effectScope();
  t.after(() => scope.stop());
  const page = scope.run(() => evaluate(workbench.descriptor.scriptSetup.content, {
    vue: { ...vue, onMounted() {}, onBeforeUnmount() {} },
    'element-plus': { ElMessage: { success() {}, warning() {}, error() {} }, ElMessageBox: { confirm: async () => {} } },
    'vue-router': { useRoute: () => ({ query: {} }), useRouter: () => ({ push: target => routes.push(target) }) },
    '@/api/rosApi': {
      getDeviceListApi: async () => [],
      getUnitsByDeviceApi: async seg => ({ data: seg === 0 ? [{ Unit_id: 10, Module_id: 0, Arm_id: 21, Unit_descript: '1号臂' }] : [] }),
      createModule: async payload => {
        confirms.push(payload);
        return {
          code: 200,
          data: {
            seg: payload.module_id,
            session_id: 'sess-seg0',
            session: {
              id: 'sess-seg0', module_id: 0, device_id: 100, x: 1, y: 1, seg: 0, unit_ids: [21],
              bindings: [{ module_id: 0, module_row_id: 100, device_id: 100, x: 1, y: 1, seg: 0, arm_ids: [21], unit_ids: [21] }],
            },
          },
        };
      },
      getFineTuningDrawingOptions: async () => ({ data: [] }),
      sendCoordination: async () => ({ code: 200, views: {} }),
    },
    '@/api/connectionSettings': { getConnectionSettings: async () => ({ data: { revision: 1, drawing_mode: 'skip' } }) },
    '@/api/deviceEncoding': encoding,
    '@/api/drawingBaseline': drawingBaseline,
    '@/api/tuningTotals': tuningTotals,
    '@/api/session': {
      SESSION_REASON_LABELS: {},
      closeControlSession: async () => ({}),
      getControlSession: async () => ({ data: { session: null } }),
      resumeControlSession: async () => ({ data: { valid: false, reason: 'missing', session: null } }),
    },
    '@/stores/debugSettings': debugModule,
    '@/stores/fineTuningSession': sessionStoreMod,
  }, {
    window: { location: { protocol: 'http:', host: 'localhost:5173' }, addEventListener() {}, removeEventListener() {} },
    performance: { now: () => 1000 },
    setInterval: () => 1, clearInterval() {},
    console: { warn() {}, error() {}, log() {} },
  }, 'Object.assign(module.exports, { deviceList, currentModuleId, currentModuleSeg, loadUnitsForCurrentModule, handleBindSingleArm, boundCountForCell, enterFineTuningForArm });'));

  // 未登记时不可匹配目标
  assert.equal(page.currentModuleId.value, null);
  assert.equal(page.currentModuleSeg.value, null);

  // 坐标 (1,1)=17 唯一登记到 SEG 0
  page.deviceList.value = [{ DeviceAddress: 17, Device_ID: 0 }];
  assert.equal(page.currentModuleId.value, 0);
  assert.equal(page.currentModuleSeg.value, 0);
  await page.loadUnitsForCurrentModule();
  await page.handleBindSingleArm();
  assert.equal(confirms.length, 1);
  assert.equal(confirms[0].module_id, 0);
  assert.deepEqual(Array.from(confirms[0].unit_ids), [21]);
  assert.equal(page.boundCountForCell(1, 1), 1);
  page.enterFineTuningForArm(0, 21);
  assert.equal(routes.length, 1);
  assert.equal(routes[0].query.module_id, 0);
  assert.equal(routes[0].query.unit_id, 21);

  // 同坐标登记冲突（歧义地址）时不再猜目标
  page.deviceList.value.push({ DeviceAddress: 17, ModuleAddress: '17', Device_ID: 1 });
  assert.equal(page.currentModuleId.value, null);
  assert.equal(page.currentModuleSeg.value, null);
});

test('V2 zero route and fifth arm stop target the registered SEG and axis, not row IDs', async t => {
  const h = setup(t, {
    debug: true,
    query: { module_id: '0', device_id: '100' },
    units: [{ Unit_id: 200, Module_id: 0, Arm_id: 25 }],
  });
  await enter(h, [200]);
  assert.equal(h.calls.unitsFor, 0);
  assert.equal(h.page.initConfig.unitId, 25);
  assert.equal(h.page.initConfig.unitRowId, 200);
  await h.page.stopAxis(2);
  assert.equal(h.calls.stops.length, 1);
  assert.equal(h.calls.stops[0].module_id, 0);
  assert.equal(h.calls.stops[0].device_id, 15);
});

test('cross-module switch queries target SEG instead of Module_row_id and normalizes V2 ORM units', async t => {
  const h = setup(t, {
    debug: true,
    query: { module_id: '0', device_id: '100' },
    units: [{ Unit_id: 200, Module_id: 0, Arm_id: 21 }],
    unitsBySeg: seg => seg === 0
      ? [{ Unit_id: 200, Module_id: 0, Arm_id: 21, Unit_descript: '0号模块臂1' }]
      : seg === 3
        ? [{ Unit_id: 305, Module_id: 3, Arm_id: 25, Unit_descript: '3号模块臂5' }]
        : [],
  });
  await enter(h, [200]);
  assert.equal(h.calls.unitsFor, 0);
  await h.page.switchToBoundArm({
    module_id: 3, module_row_id: 999, device_id: 999, x: 1, y: 2, seg: 3, arm_ids: [25], unit_ids: [25],
  }, 25);
  assert.equal(h.calls.unitsFor, 3);
  assert.equal(h.page.initConfig.unitRowId, 305);
  assert.equal(h.page.initConfig.unitId, 25);
  await h.page.stopAxis(2);
  assert.equal(h.calls.stops[0].module_id, 3);
  assert.equal(h.calls.stops[0].device_id, 15);
});

test('an absent or invalid route never exposes, clears or sends a stop for SEG 0', async t => {
  for (const module_id of [undefined, null, '', '0abc', false, -1, 15, 17]) {
    const h = setup(t, { debug: true, query: { module_id }, holds: () => [{ module_id: 0 }] });
    await h.mount();
    await h.page.loadStopHolds();
    assert.equal(h.page.hasLocalStop.value, false);
    await h.page.clearLocalStops();
    await h.page.stopAxis(0);
    assert.equal(h.calls.holdClears.length, 0);
    assert.equal(h.calls.stops.length, 0);
  }
});

test('V2 pressure alarms show the correct arm and deduplicate independently by SEG', t => {
  const h = setup(t);
  for (const module_id of [0, 0, 14]) {
    h.page.applyFeedback({ data_type: 'vacuum_loss_event', module_id, device_id: 33, pressure_raw: 0, loss_threshold: 1 });
  }
  assert.equal(h.page.deviceFaults.value.length, 2);
  assert.match(h.page.deviceFaults.value[0].text, /模块 14 · 臂 3 吸盘失压/);
  assert.match(h.page.deviceFaults.value[1].text, /模块 0 · 臂 3 吸盘失压/);
});

test('local stop request wrapper preserves zero in both JSON and query params', async () => {
  const api = evaluate(read('../src/api/localStop.ts'), { '@/utils/request': { default: config => config } });
  assert.equal(api.requestLocalStop({ scope: 'module', module_id: 0 }).data.module_id, 0);
  assert.equal(api.clearLocalStopHolds(0).params.module_id, 0);
});

// ========== 局部停（分级急停） ==========
test('local stop state stays visible on the fine-tuning page', () => {
  // 模块停已统一到侧栏底部急停区，本页只保留与轴上下文相关的单轴停和状态提示
  assert.match(descriptor.template.content, /@click="stopAxis\(item\.index\)"/);
  assert.match(descriptor.template.content, /局部停生效中/);
  assert.equal(/停本模块/.test(descriptor.template.content), false);
});

test('axis stop posts the axis number derived from unit and parameter', async t => {
  const h = setup(t, { debug: true });
  await enter(h);

  await h.page.stopAxis(1);

  assert.equal(h.calls.stops.length, 1);
  assert.equal(h.calls.stops[0].scope, 'axis');
  assert.equal(h.calls.stops[0].device_id, 2);
  assert.equal(h.calls.stops[0].module_id, 0);
});

test('held module blocks submissions until the record is cleared', async t => {
  const held = { id: 7, mode: 'real', scope: 'module', module_id: 0, device_id: null, state: 'sent',
    message: null, created_at: null, cleared_at: null, cleared_reason: null, active: true };
  const h = setup(t, { debug: true, holds: () => [held] });
  await enter(h);
  await h.page.loadStopHolds();

  assert.equal(h.page.hasLocalStop.value, true);
  h.page.armList.device[0].adjust = 2;
  await h.page.confirmAdjustments();

  assert.equal(h.calls.adjusts.length, 0);
  assert.ok(h.warnings.some(text => String(text).includes('局部停')));
});

test('clearing local stop records unlocks the module', async t => {
  const held = { id: 8, mode: 'real', scope: 'axis', module_id: 0, device_id: 2, state: 'sent',
    message: null, created_at: null, cleared_at: null, cleared_reason: null, active: true };
  let holds = [held];
  const h = setup(t, { debug: true, holds: () => holds });
  await enter(h);
  await h.page.loadStopHolds();
  assert.equal(h.page.hasLocalStop.value, true);

  holds = [];
  await h.page.clearLocalStops();
  await h.page.loadStopHolds();

  assert.deepEqual(h.calls.holdClears, [0]);
  assert.equal(h.page.hasLocalStop.value, false);
  h.page.armList.device[0].adjust = 1;
  await h.page.confirmAdjustments();
  assert.equal(h.calls.adjusts.length, 1);
});

test('holds of another module never block the current one', async t => {
  const other = { id: 9, mode: 'real', scope: 'module', module_id: 14, device_id: null, state: 'sent',
    message: null, created_at: null, cleared_at: null, cleared_reason: null, active: true };
  const h = setup(t, { debug: true, holds: () => [other] });
  await enter(h);
  await h.page.loadStopHolds();

  assert.equal(h.page.hasLocalStop.value, false);
  h.page.armList.device[0].adjust = 1;
  await h.page.confirmAdjustments();
  assert.equal(h.calls.adjusts.length, 1);
});

test('one axis result reads initial, request, target, arrival and deviation exactly once', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  const chain = h.page.stepChain({
    parameter_name: 'rotation', device_id: 1, position: 5, status: 'completed',
    start_position: 9.05, expected_position: 14.05, observed_angle: 13.6, deviation: -0.45,
  });
  assert.equal(chain, '初始 9.05° → 微调 +5.00° → 应到 14.05° → 到位实测 13.60° → 偏差 -0.45°');
  assert.equal(chain.split('9.05').length - 1, 1);
  assert.equal(chain.split('14.05').length - 1, 1);
  // 没有起点时只显示未知，不编造数值
  const unknown = h.page.stepChain({ parameter_name: 'telescopic', device_id: 3, position: 2, status: 'completed' });
  assert.equal(unknown, '初始 — → 微调 +2.00mm → 应到 — → 到位实测 — → 偏差 —');
  assert.match(descriptor.template.content, /stepChain\(step\)/);
});

test('the target shown beside the input is the initial value plus the pending request', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  assert.equal(h.page.displayAxisInitial(0), '0.00');
  assert.equal(h.page.displayAxisTarget(0), '0.00°');
  h.page.armList.device[0].adjust = 10;
  assert.equal(h.page.displayAxisTarget(0), '10.00°');
  assert.equal(h.page.displayAxisTarget(2), '0.00mm');
  assert.match(descriptor.template.content, /初始值: \{\{ displayAxisInitial/);
  assert.match(descriptor.template.content, /应到: \{\{ displayAxisTarget/);
  // 调试模式两个数不同（虚拟起点 0.00 / 本次实际转动量），都显示
  assert.equal(h.page.axisInitialVisible.value, true);
  assert.equal(h.page.axisCurrentLabel.value, '当前实测');
});

test('a finished axis can be marked as not moved and the mark can be withdrawn', async t => {
  const completed = payload => relativeBatch(payload, { rotation: 9.05 });
  const h = setup(t, {
    debug: true,
    adjust: async payload => ({ code: 200, data: { ...completed(payload), steps: completed(payload).steps
      .map(step => ({ ...step, position_error: -0.45, outcome: 'moved' })) } }),
    outcome: (id, parameterName, noMotion) => ({ code: 200, data: { ...completed({ request_id: id, adjustments: h.page.batchState.value.steps }),
      id, status: 'completed', target_locked: false,
      steps: h.page.batchState.value.steps.map(step => step.parameter_name === parameterName
        ? { ...step, outcome: noMotion ? 'no_motion' : 'moved' } : step) } }),
  });
  await enter(h);
  h.page.armList.device[0].adjust = 5;
  await h.page.confirmAdjustments();
  assert.equal(h.page.displayAxisTotal(0), '+5.00°');

  const step = h.page.batchState.value.steps.find(item => item.parameter_name === 'rotation');
  assert.equal(h.page.canMarkOutcome(step), true);
  await h.page.markOutcome(step, true);
  assert.equal(h.calls.outcomes.length, 1);
  assert.equal(h.calls.outcomes[0].parameterName, 'rotation');
  assert.equal(h.calls.outcomes[0].noMotion, true);
  assert.equal(h.calls.outcomes[0].id, h.page.batchState.value.id);
  assert.equal(h.page.batchState.value.steps.find(item => item.parameter_name === 'rotation').outcome, 'no_motion');
  assert.equal(h.page.displayAxisTotal(0), '+0.00°');
  assert.ok(h.messages.some(([level, text]) => level === 'success' && String(text).includes('该轴本次未动')));
  // 撤销回到“已动”，同样不发送运动指令
  assert.equal(h.calls.adjusts.length, 1);
  await h.page.markOutcome(h.page.batchState.value.steps.find(item => item.parameter_name === 'rotation'), false);
  assert.equal(h.calls.outcomes.length, 2);
  assert.equal(h.page.batchState.value.steps.find(item => item.parameter_name === 'rotation').outcome, 'moved');
  assert.equal(h.page.displayAxisTotal(0), '+5.00°');
});

test('the not-moved button stays hidden while the batch is still in flight', async t => {
  const h = setup(t, { debug: true, adjust: async payload => ({ code: 200, data: {
    ...relativeBatch(payload, { rotation: 9.05 }), status: 'executing', target_locked: true,
  } }) });
  await enter(h);
  h.page.armList.device[0].adjust = 5;
  await h.page.confirmAdjustments();
  const step = h.page.batchState.value.steps.find(item => item.parameter_name === 'rotation');
  assert.equal(h.page.canMarkOutcome(step), false);
  await h.page.markOutcome(step, true);
  assert.equal(h.calls.outcomes || 0, 0);
});

test('an axis without a recorded outcome is never shown as moved', async t => {
  const h = setup(t, { debug: true });
  await enter(h);
  const step = (extra) => ({ parameter_name: 'rotation', device_id: 1, position: 1, status: 'completed', ...extra });
  assert.equal(h.page.outcomeLabelOf(step({})), '已动');
  assert.equal(h.page.outcomeLabelOf(step({ outcome: 'moved' })), '已动');
  assert.equal(h.page.outcomeLabelOf(step({ outcome: 'no_motion' })), '未动（人工）');
  assert.equal(h.page.outcomeLabelOf(step({ outcome: 'unknown' })), '待核实');
  // 旧批次没有 outcome 时按状态兜底：非 completed 一律待核实，不能默认已动
  assert.equal(h.page.outcomeLabelOf({ ...step({}), status: 'uncertain' }), '待核实');
  assert.equal(h.page.outcomeLabelOf({ ...step({}), status: 'blocked' }), '待核实');
});

test('drawing mode refuses to dispatch before the baseline is locked', async t => {
  const h = setup(t, { adjust: async payload => ({ data: relativeBatch(payload, { rotation: 47.25 }) }) });
  await enter(h);
  // 图纸下发中：还没观察到运动、没静止满 10 秒，基准未锁定
  assert.equal(h.page.activeDrawingBaseline.value.status, 'waiting_motion');
  assert.equal(h.page.axisBaselineLocked.value, false);
  // 未锁定时算不出起点，初始值与应到都是未知，不允许盲发
  assert.equal(h.page.displayAxisInitial(0), '—');
  assert.equal(h.page.displayAxisTarget(0), '—');
  h.page.armList.device[0].adjust = 10;
  await h.page.confirmAdjustments();
  assert.equal(h.calls.adjusts.length, 0);

  drawingArmFeedback(h, 1, [37.25, 4, 8]);
  drawingArmFeedback(h, 1, [47.25, 6, 9]);
  drawingStillness(h, [[1, [47.25, 6, 9]]], 9);
  // 静止中：仍在等满 10 秒，按钮依然不可用
  assert.equal(h.page.axisBaselineLocked.value, false);
  await h.page.confirmAdjustments();
  assert.equal(h.calls.adjusts.length, 0);

  drawingStillness(h, [[1, [47.25, 6, 9]]], 1);
  assert.equal(h.page.axisBaselineLocked.value, true);
  assert.equal(h.page.displayAxisTarget(0), '57.25°');
  h.page.armList.device[0].adjust = 10;
  await h.page.confirmAdjustments();
  assert.equal(h.calls.adjusts.length, 1);
});

test('the expected value stays frozen at the dispatched target while the arm is still moving', async t => {
  const h = setup(t, { adjust: async payload => ({ code: 200, data: {
    ...relativeBatch(payload, { rotation: 47.25 }), status: 'executing', target_locked: true,
  } }) });
  await enter(h);
  drawingArmFeedback(h, 1, [37.25, 4, 8]);
  drawingArmFeedback(h, 1, [47.25, 6, 9]);
  drawingStillness(h, [[1, [47.25, 6, 9]]], 10);
  h.page.armList.device[0].adjust = 10;
  assert.equal(h.page.displayAxisTarget(0), '57.25°');
  await h.page.confirmAdjustments();
  // 下发后 ROS 实际位置一直在变，应到必须钉在批次冻结的 47.25 + 10 上，不能跟着涨
  assert.equal(h.page.displayAxisTarget(0), '57.25°');
  drawingArmFeedback(h, 1, [50.00, 6, 9]);
  assert.equal(h.page.displayAxisCurrent(0), '50.00');
  assert.equal(h.page.displayAxisTarget(0), '57.25°');
  drawingArmFeedback(h, 1, [55.40, 6, 9]);
  assert.equal(h.page.displayAxisCurrent(0), '55.40');
  assert.equal(h.page.displayAxisTarget(0), '57.25°');
  // 到位后输入框归零，应到仍是这一批的应到，不是“当前实际位置”
  await h.page.pollBatch();
  drawingArmFeedback(h, 1, [57.30, 6, 9]);
  h.page.armList.device[0].adjust = 0;
  assert.equal(h.page.displayAxisTarget(0), '57.25°');
  // 但操作员输入下一轮增量时，起点重新变回当前位置（预览）
  h.page.armList.device[0].adjust = 2;
  assert.equal(h.page.displayAxisTarget(0), '59.30°');
});

test('drawing mode shows the locked baseline once and never a drawing requirement value', async t => {
  const h = setup(t, { adjust: async payload => ({ data: relativeBatch(payload,
    { rotation: h.page.armList.device[0].current }) }) });
  await enter(h);
  drawingArmFeedback(h, 1, [37.25, 4, 8]);
  drawingArmFeedback(h, 1, [47.25, 6, 9]);
  drawingStillness(h, [[1, [47.25, 6, 9]]], 10);

  assert.equal(h.page.displayAxisInitial(0), '47.25');
  assert.equal(h.page.displayAxisCurrent(0), '47.25');
  h.page.armList.device[0].adjust = 10;
  assert.equal(h.page.displayAxisTarget(0), '57.25°');

  drawingArmFeedback(h, 1, [57.3, 6, 9]);
  assert.equal(h.page.displayAxisCurrent(0), '57.30');
  // 起点跟着实际位置走：下发完微调归零，应到必须是实际位置，不能跳回图纸固定基准
  assert.equal(h.page.displayAxisInitial(0), '57.30');
  h.page.armList.device[0].adjust = 0;
  assert.equal(h.page.displayAxisTarget(0), '57.30°');
  h.page.armList.device[0].adjust = -0.3;
  assert.equal(h.page.displayAxisTarget(0), '57.00°');
  // 基准仍然只是图纸下发那一组的参照，不再当作微调起点
  assert.equal(h.page.displayDrawingReference(0), '47.25');
  // 图纸模式起点就是当前位置，初始值与当前位置同源，只显示一行「当前位置」
  assert.equal(h.page.axisInitialVisible.value, false);
  assert.equal(h.page.axisCurrentLabel.value, '当前位置');
  assert.match(descriptor.template.content, /v-if="axisInitialVisible"/);
  // C 方案：图纸下发只显示实际到位，不显示拿不到的图纸要求值
  assert.equal(/图纸要求值/.test(descriptor.template.content), false);
});
