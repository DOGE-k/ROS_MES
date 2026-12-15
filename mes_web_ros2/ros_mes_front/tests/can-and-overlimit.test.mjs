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
    module, exports: module.exports, ...globals,
    require(name) {
      if (name in dependencies) return dependencies[name];
      throw new Error(`Unexpected dependency: ${name}`);
    },
  });
  return module.exports;
}

const read = (path) => fs.readFileSync(new URL(path, import.meta.url), 'utf8');

function setupCanStore(t, initialSnapshot = null, options = {}) {
  const container = pinia.createPinia();
  pinia.setActivePinia(container);
  const messages = [];
  const sockets = [];
  const reconnectDelays = [];
  const token = options.token !== undefined ? options.token : 'ros2-test-token+abc/123';
  const localStorageStub = {
    getItem: (key) => (key === 'token' ? token : null),
  };
  const canApi = evaluate(read('../src/api/canStatus.ts'), {
    '@/utils/request': {
      default: async () => ({ code: 200, message: 'ok', data: initialSnapshot }),
    },
  }, {
    localStorage: localStorageStub,
    window: { location: { protocol: 'http:', host: 'localhost:5173' } },
  });

  class FakeWs {
    constructor(url) {
      this.url = url;
      sockets.push(this);
    }
    close() { this.closed = true; }
    emit(data) { this.onmessage?.({ data: JSON.stringify(data) }); }
    triggerClose(code = 1006) { this.onclose?.({ code }); }
  }

  const storeMod = evaluate(read('../src/stores/canStatus.ts'), {
    vue,
    pinia,
    'element-plus': { ElMessage: { success: (text) => messages.push(text) } },
    '@/api/canStatus': canApi,
  }, {
    WebSocket: FakeWs,
    setTimeout: (_cb, delay) => { reconnectDelays.push(delay); return reconnectDelays.length; },
    clearTimeout: () => {},
  });

  const scope = vue.effectScope();
  t.after(() => { scope.stop(); });
  const store = scope.run(() => storeMod.useCanStatusStore(container));
  return { store, messages, sockets, reconnectDelays, canApi };
}

test('CAN status metadata covers all four states and distinguishes event-confirmed vs default connected', (t) => {
  const { canApi } = setupCanStore(t);

  const defaultConnected = canApi.formatCanStatusMeta({
    status: 'connected', mode: 'real', ros_connected: true,
    can_state: null, confirmed_by_event: false,
    message: null, detail: null, channel: null, timestamp: null, updated_at: null, connection_revision: 1,
  });
  assert.equal(defaultConnected.label, 'CAN 已连接');
  assert.equal(defaultConnected.tone, 'success');
  assert.match(defaultConnected.sourceNote, /暂未收到/);

  const failed = canApi.formatCanStatusMeta({
    status: 'failed', mode: 'real', ros_connected: true,
    can_state: 'failed', confirmed_by_event: true,
    message: 'CAN连接失败，请检查USB端口', detail: 'VCI_OpenDevice 失败',
    channel: '0', timestamp: '2026-12-14 00:10:00', updated_at: 1797178200, connection_revision: 1,
  });
  assert.equal(failed.label, 'CAN 连接失败');
  assert.equal(failed.tone, 'danger');
  assert.match(failed.summary, /USB端口/);

  const rosOff = canApi.formatCanStatusMeta({
    status: 'ros_disconnected', mode: 'real', ros_connected: false,
    can_state: null, confirmed_by_event: false,
    message: null, detail: null, channel: null, timestamp: null, updated_at: null, connection_revision: 1,
  });
  assert.equal(rosOff.label, 'ROS 未连接');
  assert.equal(rosOff.tone, 'info');

  const mock = canApi.formatCanStatusMeta({
    status: 'mock', mode: 'mock', ros_connected: false,
    can_state: null, confirmed_by_event: false,
    message: null, detail: null, channel: null, timestamp: null, updated_at: null, connection_revision: 1,
  });
  assert.equal(mock.label, 'CAN 模拟模式');
  assert.equal(mock.tone, 'primary');
});

test('CAN status WebSocket attaches encoded token, skips without token, and stops reconnecting on 1008', async (t) => {
  // 带 token 时携带查询参数鉴权
  const authed = setupCanStore(t, {
    status: 'connected', mode: 'real', ros_connected: true,
    can_state: null, confirmed_by_event: false,
    message: null, detail: null, channel: null, timestamp: null, updated_at: 100, connection_revision: 1,
  }, { token: 'tok+1/2=3' });
  await authed.store.start();
  assert.equal(authed.sockets.length, 1);
  assert.equal(
    authed.sockets[0].url,
    'ws://localhost:5173/api/control/can_status/ws?token=tok%2B1%2F2%3D3',
  );

  // 普通断线 1006 触发重连；后端 1008 鉴权拒绝不再无限重连
  authed.sockets[0].triggerClose(1008);
  assert.equal(authed.reconnectDelays.length, 0);
  assert.match(authed.store.lastError, /鉴权失败/);

  // 缺失 token 时不发起 WebSocket 连接
  const unauthed = setupCanStore(t, null, { token: '' });
  assert.equal(unauthed.canApi.getCanStatusWsUrl(), null);
  await unauthed.store.start();
  assert.equal(unauthed.sockets.length, 0);
  assert.equal(unauthed.reconnectDelays.length, 0);
});

test('CAN failure pops up once per outage, ignores 5s resends after dismiss, and auto-closes on recovery', async (t) => {
  const { store, messages, sockets } = setupCanStore(t, {
    status: 'connected', mode: 'real', ros_connected: true,
    can_state: null, confirmed_by_event: false,
    message: null, detail: null, channel: null, timestamp: null, updated_at: 100, connection_revision: 1,
  });
  await store.start();
  assert.equal(sockets.length, 1);
  assert.equal(store.popupVisible, false);

  // 首次掉线：立刻弹窗
  sockets[0].emit({
    status: 'failed', mode: 'real', ros_connected: true,
    can_state: 'failed', confirmed_by_event: true,
    message: 'CAN连接失败', detail: 'ZLG VCI_OpenDevice 失败',
    channel: '0', timestamp: '00:30:52', updated_at: 200, connection_revision: 1,
  });
  assert.equal(store.popupVisible, true);
  assert.equal(store.isFailed, true);

  // 操作员关闭弹窗后，5 秒重发只刷新时间与详情，不重复弹窗
  store.dismissPopup();
  assert.equal(store.popupVisible, false);
  sockets[0].emit({
    status: 'failed', mode: 'real', ros_connected: true,
    can_state: 'failed', confirmed_by_event: true,
    message: 'CAN连接失败', detail: 'ZLG VCI_OpenDevice 失败',
    channel: '0', timestamp: '00:30:57', updated_at: 205, connection_revision: 1,
  });
  assert.equal(store.popupVisible, false);
  assert.equal(store.snapshot.timestamp, '00:30:57');

  // 恢复 ok：自动消除故障期并轻提示恢复
  sockets[0].emit({
    status: 'connected', mode: 'real', ros_connected: true,
    can_state: 'ok', confirmed_by_event: true,
    message: 'CAN 连接已恢复', detail: null,
    channel: '0', timestamp: '00:31:27', updated_at: 235, connection_revision: 1,
  });
  assert.equal(store.isFailed, false);
  assert.equal(store.popupVisible, false);
  assert.equal(messages.length, 1);
  assert.match(messages[0], /恢复/);
  store.stop();
});

test('over-limit cmd_ack opens centered ElMessageBox.alert and stepProgressInfo parses ROS2 ISO started_at', async (t) => {
  const { descriptor } = parse(read('../src/components/Main/ModulePage/FineTuningPage.vue'));
  const container = pinia.createPinia();
  pinia.setActivePinia(container);
  const alerts = [];
  const warnings = [];
  const mounted = [];
  const unitQueries = [];
  const debugModule = evaluate(read('../src/stores/debugSettings.ts'), { vue, pinia });
  debugModule.useDebugSettingsStore(container).skipDrawingBinding = true;
  const sessionModule = evaluate(read('../src/stores/fineTuningSession.ts'), { vue, pinia }, {
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    sessionStorage: { getItem: () => null, setItem() {}, removeItem() {}, length: 0, key: () => null },
  });
  sessionModule.useFineTuningSessionStore(container).upsertTabWorkflow({
    sessionId: 's1',
    connectionRevision: 0,
    bindings: [{ module_id: 0, module_row_id: 100, device_id: 100, x: 1, y: 1, seg: 0, arm_ids: [21], unit_ids: [21] }],
    step: 3,
  });

  const scope = vue.effectScope();
  t.after(() => scope.stop());
  const page = scope.run(() => evaluate(descriptor.scriptSetup.content, {
    vue: { ...vue, onMounted: (cb) => mounted.push(cb), onBeforeUnmount() {} },
    'vue-router': {
      useRoute: () => ({ query: { module_id: '0', device_id: '100', x: '1', y: '1', session: 's1', from_workbench: '1' } }),
      useRouter: () => ({ push() {}, replace() {} }),
    },
    'element-plus': {
      ElMessageBox: {
        confirm: async () => {},
        alert: async (text, title) => { alerts.push({ text, title }); },
      },
      ElMessage: { success() {}, info() {}, warning: (text) => warnings.push(text), error() {} },
    },
    '@element-plus/icons-vue': { ArrowLeft: {} },
    '@/api/rosApi': {
      getUnitsByDeviceApi: async (seg) => {
        unitQueries.push(seg);
        return { data: [{ Unit_id: 10, Module_id: 0, Arm_id: 21, Unit_descript: '1号臂' }] };
      },
      getFineTuningDrawingOptions: async () => ({ data: [] }),
      getSensorsByUnitApi: async () => ({ data: [] }),
      createModule: async () => ({ code: 200, data: { seg: 0, confirmations: [{ unit_id: 21, confirmed: true }] } }),
      sendCoordination: async () => ({ code: 200, views: {} }),
      submitFineTuningBatch: async () => ({ code: 200, data: null }),
      getFineTuningBatch: async () => ({ data: null }),
      getFineTuningBatchByRequest: async () => ({ data: null }),
      getActiveFineTuningBatch: async () => ({ data: null }),
      interruptFineTuningBatch: async () => ({ data: null }),
      acknowledgeFineTuningBatch: async () => ({ data: null }),
      markFineTuningAxisOutcome: async () => ({ data: null }),
      saveFineTuningConfig: async () => ({ code: 200 }),
    },
    '@/api/connectionSettings': {
      getConnectionSettings: async () => ({ data: { revision: 0, drawing_mode: 'skip', finetuning_preflight_enabled: true } }),
    },
    '@/api/noRosDebug': { noRosDebug: false },
    '@/api/session': {
      SESSION_REASON_LABELS: { corrupted_bindings: '绑定记录已损坏' },
      getControlSession: async () => ({ data: { session: null } }),
      resumeControlSession: async () => ({
        data: {
          valid: true,
          reason: null,
          session: {
            id: 's1', module_id: 0, device_id: 100, x: 1, y: 1, seg: 0, unit_ids: [21],
            bindings: [{ module_id: 0, module_row_id: 100, device_id: 100, x: 1, y: 1, seg: 0, arm_ids: [21], unit_ids: [21] }],
            connection_revision: 0, creator_id: 1, created_at: null, last_active_at: null,
            expires_at: null, invalidated_at: null, invalid_reason: null,
          },
        },
      }),
      closeControlSession: async () => ({ data: {} }),
    },
    '@/api/localStop': {
      requestLocalStop: async () => ({ code: 200, data: {} }),
      getLocalStopHolds: async () => ({ data: { holds: [] } }),
      clearLocalStopHolds: async () => ({ data: { cleared: 0 } }),
    },
    '@/stores/fineTuningSession': sessionModule,
    '@/api/deviceEncoding': evaluate(read('../src/api/deviceEncoding.ts'), {}),
    '@/api/feedbackState': evaluate(read('../src/api/feedbackState.ts'), {}),
    '@/api/drawingBaseline': evaluate(read('../src/api/drawingBaseline.ts'), {}),
    '@/api/tuningTotals': evaluate(read('../src/api/tuningTotals.ts'), {}),
    '@/stores/debugSettings': debugModule,
  }, {
    window: { location: { protocol: 'http:', host: 'localhost:5173' }, addEventListener() {}, removeEventListener() {} },
    performance: { now: () => 1000 },
    setInterval: () => 1, clearInterval() {},
    setTimeout: () => 1, clearTimeout() {},
    WebSocket: class { close() {} },
    console: { warn() {}, error() {}, log() {} },
  }, 'Object.assign(module.exports, { draftInitConfig, confirmInitConfig, applyFeedback, ackEvents, deviceFaults, batchState, stepProgressInfo, armNumber });'));

  await mounted[0]();
  // 按 SEG 0（而非 Module_row_id 100）查询机械臂，并正确解析 V2 Arm_id 21 → 臂 1
  assert.deepEqual(unitQueries, [0]);
  assert.equal(page.armNumber(21), 1);
  assert.equal(page.armNumber(25), 5);

  // 超位（result=3, detail=1 上限）弹出居中弹窗
  page.applyFeedback({
    data_type: 'cmd_ack', module_id: 0, business_module_id: 0, module_resolution: 'resolved',
    device_id: 1, ack_msg: 1, result: 3, detail: 1,
  });
  assert.equal(alerts.length, 1);
  assert.equal(alerts[0].title, '指令超位被拒绝');
  assert.match(alerts[0].text, /旋转轴（轴 1）目标超位（超出上限）/);

  // 7 位完整故障码翻译（bit0 堵转 + bit2 编码器异常）
  page.applyFeedback({
    data_type: 'axis_fault', module_id: 0, module_id_space: 'seg',
    device_id: 3, fault_bits: (1 << 0) | (1 << 2), local_action: 1, duration_ms: 150,
  });
  assert.match(page.deviceFaults.value[0].text, /堵转/);
  assert.match(page.deviceFaults.value[0].text, /编码器异常/);

  // 慢速伸缩轴实时进度计算：兼容 ROS2 后端输出的 ISO 8601 started_at 字符串
  const isoStartedAt = new Date(Date.now() - 45000).toISOString();
  page.batchState.value = {
    id: 'b1', request_id: 'r1', module_id: 0, unit_id: 21, seg: 0,
    status: 'executing', message: 'executing', target_locked: true,
    steps: [{
      parameter_name: 'telescopic', device_id: 3, position: 10, status: 'sent_unconfirmed',
      start_position: 5, expected_position: 15, last_position: 10, phase: 'moving',
      started_at: isoStartedAt,
    }],
  };
  const info = page.stepProgressInfo(page.batchState.value.steps[0]);
  assert.ok(info);
  assert.equal(info.phaseLabel, '运动中');
  assert.equal(info.percent, 50);
  assert.match(info.summary, /5\.00 \/ 10\.00mm · 批次采样/);
  assert.match(info.elapsedText, /^已耗时 \d+s$/);
});

test('workbench hides held session when off, validates on resume, and supports ROS2 V2 SEG 0 binding/routing', async (t) => {
  const { descriptor } = parse(read('../src/components/Main/ModulePage/ModuleManagement.vue'));

  const runWorkbench = async ({ sessionHoldEnabled, resumeResult, devices }) => {
    const container = pinia.createPinia();
    pinia.setActivePinia(container);
    const warnings = [];
    const navigations = [];
    const confirms = [];
    const unitQueries = [];
    const mounted = [];
    let sessionReads = 0;
    let resumeCalls = 0;
    const held = {
      id: 'sess-old', module_id: 0, device_id: 100, x: 1, y: 1, seg: 0, unit_ids: [21],
      bindings: [{ module_id: 0, module_row_id: 100, device_id: 100, x: 1, y: 1, seg: 0, arm_ids: [21], unit_ids: [21] }],
      connection_revision: 1, creator_id: 1, created_at: null, last_active_at: null,
      expires_at: null, invalidated_at: null, invalid_reason: null,
    };
    const localMap = new Map(sessionHoldEnabled ? [['mes.finetuning.session.settings', JSON.stringify({ enabled: true, ttlMinutes: 30 })]] : []);
    const snapshots = new Map();
    const sessionModule = evaluate(read('../src/stores/fineTuningSession.ts'), { vue, pinia }, {
      localStorage: { getItem: (k) => (localMap.has(k) ? localMap.get(k) : null), setItem: (k, v) => localMap.set(k, v), removeItem: (k) => localMap.delete(k) },
      sessionStorage: { getItem: (k) => snapshots.get(k) ?? null, setItem: (k, v) => snapshots.set(k, v), removeItem: (k) => snapshots.delete(k), length: 0, key: () => null },
    });
    const debugModule = evaluate(read('../src/stores/debugSettings.ts'), { vue, pinia });
    const scope = vue.effectScope();
    t.after(() => scope.stop());
    const page = scope.run(() => evaluate(descriptor.scriptSetup.content, {
      vue: { ...vue, onMounted: (cb) => mounted.push(cb), onBeforeUnmount() {} },
      'vue-router': { useRoute: () => ({ query: {} }), useRouter: () => ({ push: (to) => navigations.push(to) }) },
      'element-plus': { ElMessageBox: { confirm: async () => {} }, ElMessage: { success() {}, info() {}, warning: (m) => warnings.push(m), error() {} } },
      '@/api/rosApi': {
        getDeviceListApi: async () => devices ?? [{ Device_ID: 0, Module_ID: 0, DeviceAddress: 17, ModuleAddress: '17' }],
        getUnitsByDeviceApi: async (seg) => {
          unitQueries.push(seg);
          return { data: [{ Unit_id: 10 + seg, Module_id: seg, Arm_id: 21, Unit_descript: '1号机械臂' }] };
        },
        createModule: async (payload) => {
          confirms.push(payload);
          return {
            code: 200,
            data: {
              seg: payload.module_id,
              session_id: 'sess-new',
              session: {
                id: 'sess-new', module_id: payload.module_id, device_id: 100 + payload.module_id, x: payload.x, y: payload.y, seg: payload.module_id, unit_ids: [21],
                bindings: [
                  { module_id: 2, module_row_id: 102, device_id: 102, x: 1, y: 2, seg: 2, arm_ids: [22], unit_ids: [22] },
                  { module_id: payload.module_id, module_row_id: 100 + payload.module_id, device_id: 100 + payload.module_id, x: payload.x, y: payload.y, seg: payload.module_id, arm_ids: [21], unit_ids: [21] },
                ],
              },
            },
          };
        },
        getFineTuningDrawingOptions: async () => ({ data: [] }),
        sendCoordination: async () => ({ code: 200 }),
      },
      '@/api/connectionSettings': { getConnectionSettings: async () => ({ data: { revision: 1, drawing_mode: 'skip' } }) },
      '@/api/deviceEncoding': evaluate(read('../src/api/deviceEncoding.ts'), {}),
      '@/api/drawingBaseline': evaluate(read('../src/api/drawingBaseline.ts'), {}),
      '@/api/tuningTotals': evaluate(read('../src/api/tuningTotals.ts'), {}),
      '@/api/session': {
        SESSION_REASON_LABELS: { connection_changed: '连接设置已变更', expired: '已超过保持时长', corrupted_bindings: '绑定记录已损坏' },
        getControlSession: async () => { sessionReads += 1; return { data: { session: held } }; },
        resumeControlSession: async () => { resumeCalls += 1; return { data: resumeResult }; },
        closeControlSession: async () => ({ data: {} }),
      },
      '@/stores/debugSettings': debugModule,
      '@/stores/fineTuningSession': sessionModule,
    }, {
      window: { location: { protocol: 'http:', host: 'localhost:5173' }, addEventListener() {}, removeEventListener() {} },
      performance: { now: () => 1000 },
      setInterval: () => 1, clearInterval() {},
      console: { warn() {}, error() {}, log() {} },
    }, `Object.assign(module.exports, {
      heldSession, handleResumeSessionDirect, loadInitialData, currentModuleId, currentModuleSeg, currentModuleUnits,
      handleBindSingleArm, boundCountForCell, boundCountForModule, enterFineTuningForArm,
      activeSessionId, sessionBindings, drawingOptions, selectedDrawingKey, handleDispatchDrawing,
      ungriddedDevices, selectedStandaloneModuleId, selectStandaloneModule, currentCoordText,
    });`));
    await page.loadInitialData();
    return { page, warnings, navigations, confirms, unitQueries, held, snapshots, getCounts: () => ({ sessionReads, resumeCalls }) };
  };

  // 会话保持关闭：绝不拉取旧会话，且 SEG 0（Device_ID=0）正常加载 V2 机械臂并可绑定、跳转模块 0
  const off = await runWorkbench({ sessionHoldEnabled: false, resumeResult: { valid: false, reason: 'expired', session: null } });
  assert.equal(off.getCounts().sessionReads, 0);
  assert.equal(off.page.heldSession.value, null);
  assert.equal(off.page.currentModuleId.value, 0);
  assert.equal(off.page.currentModuleSeg.value, 0);
  assert.ok(off.unitQueries.length >= 1 && off.unitQueries.every((seg) => seg === 0));
  assert.equal(off.page.currentModuleUnits.value.length, 1);
  assert.equal(off.page.currentModuleUnits.value[0].Unit_ID, 21);
  assert.equal(off.page.currentModuleUnits.value[0].Unit_descript, '1号机械臂');

  await off.page.handleBindSingleArm();
  assert.equal(off.confirms.length, 1);
  assert.equal(off.confirms[0].module_id, 0);
  assert.deepEqual(Array.from(off.confirms[0].unit_ids), [21]);
  assert.equal(off.page.boundCountForCell(1, 1), 1);

  // 即使 sessionBindings 首项是模块 2，点击进入模块 0 仍精准路由到 module_id: 0
  off.page.enterFineTuningForArm(0, 21);
  assert.equal(off.navigations.length, 1);
  assert.equal(off.navigations[0].query.module_id, 0);
  assert.equal(off.navigations[0].query.unit_id, 21);

  // 会话保持开启但旧会话已失效：先校验后拦截，不跳转微调页
  const stale = await runWorkbench({ sessionHoldEnabled: true, resumeResult: { valid: false, reason: 'connection_changed', session: null } });
  assert.equal(stale.getCounts().sessionReads, 1);
  assert.ok(stale.page.heldSession.value);
  await stale.page.handleResumeSessionDirect();
  assert.equal(stale.getCounts().resumeCalls, 1);
  assert.equal(stale.navigations.length, 0);
  assert.equal(stale.page.heldSession.value, null);
  assert.ok(stale.warnings.some((w) => w.includes('连接设置已变更')));

  await t.test('a fresh drawing starts current totals and entering again preserves same-generation history', async () => {
    const { page, snapshots, held } = await runWorkbench({ sessionHoldEnabled: true, resumeResult: { valid: true } });
    const snapshotKey = 'mes.finetuning.session.snapshot.sess-old';
    snapshots.set(snapshotKey, JSON.stringify({
      tuningTotals: { 21: { generation: 'old', sent: { 'done:rotation': 5 } } },
      armProfiles: { 1: { unitId: 21, batch: { id: 'marked-no-motion', seg: 0 } } },
    }));
    page.activeSessionId.value = held.id;
    page.sessionBindings.value = held.bindings;
    page.drawingOptions.value = [{ drawingId: 7, drawingName: 'drawing', drawingSource: 'database' }];
    page.selectedDrawingKey.value = 'database:7';
    await page.handleDispatchDrawing();
    page.enterFineTuningForArm();

    const first = JSON.parse(snapshots.get(snapshotKey));
    const totals = first.tuningTotals['0:0:21'];
    assert.equal(totals.generation, first.drawingBaselines[21].generation);
    assert.equal(totals.schemaVersion, 2);
    assert.deepEqual(totals.sent, {});
    assert.deepEqual(totals.excludedBatchIds, ['done', 'marked-no-motion']);

    delete totals.schemaVersion;
    totals.sent['legacy:rotation'] = 5;
    snapshots.set(snapshotKey, JSON.stringify(first));
    page.enterFineTuningForArm();
    assert.deepEqual(JSON.parse(snapshots.get(snapshotKey)).tuningTotals['0:0:21'], totals);
  });

  await t.test('a workbench drawing starts separate ledgers for every bound module, SEG and arm', async () => {
    const { page, snapshots, held } = await runWorkbench({ sessionHoldEnabled: true, resumeResult: { valid: true } });
    const key = 'mes.finetuning.session.snapshot.sess-old';
    page.activeSessionId.value = held.id;
    page.sessionBindings.value = [...held.bindings, { module_id: 1, device_id: 101, seg: 1, unit_ids: [21, 22] }];
    page.drawingOptions.value = [{ drawingId: 7, drawingName: 'drawing', drawingSource: 'database' }];
    page.selectedDrawingKey.value = 'database:7';
    await page.handleDispatchDrawing();
    page.enterFineTuningForArm(0, 21);

    const first = JSON.parse(snapshots.get(key));
    const generation = first.drawingBaselines[21].generation;
    for (const scope of ['0:0:21', '1:1:21', '1:1:22']) {
      assert.equal(first.tuningTotals[scope].generation, generation);
      assert.deepEqual(first.tuningTotals[scope].sent, {});
    }
    first.tuningTotals['1:1:21'].sent['old:rotation'] = 5;
    first.armProfiles = { 3: { unitId: 21, batch: { id: 'old-partial', module_id: 1, seg: 1 } } };
    snapshots.set(key, JSON.stringify(first));
    page.enterFineTuningForArm(1, 22);
    assert.equal(JSON.parse(snapshots.get(key)).tuningTotals['1:1:21'].sent['old:rotation'], 5);

    await page.handleDispatchDrawing();
    page.enterFineTuningForArm(0, 21);
    const next = JSON.parse(snapshots.get(key));
    assert.notEqual(next.tuningTotals['1:1:21'].generation, generation);
    assert.deepEqual(next.tuningTotals['1:1:21'].sent, {});
    assert.deepEqual(next.tuningTotals['1:1:21'].excludedBatchIds, ['old', 'old-partial']);
    assert.deepEqual(next.tuningTotals['0:0:21'].excludedBatchIds, []);
  });

  await t.test('modules without grid coordinates or outside 8x8 matrix remain visible, selectable and bindable', async () => {
    const seedOnly = await runWorkbench({
      sessionHoldEnabled: false,
      resumeResult: { valid: false, reason: 'missing', session: null },
      devices: [
        { Device_ID: 0, Module_ID: 0, DeviceAddress: 0, ModuleAddress: '0', Moduledescript: '一号模块' },
        { Device_ID: 3, Module_ID: 3, DeviceAddress: (10 << 4) | 12, ModuleAddress: String((10 << 4) | 12), Moduledescript: '矩阵外模块' },
      ],
    });
    assert.equal(seedOnly.page.ungriddedDevices.value.length, 2);
    // 仅有无网格坐标模块时，默认自动选中首个可用模块（SEG 0）
    assert.equal(seedOnly.page.selectedStandaloneModuleId.value, 0);
    assert.equal(seedOnly.page.currentModuleId.value, 0);
    assert.equal(seedOnly.page.currentModuleSeg.value, 0);
    assert.equal(seedOnly.page.currentCoordText.value, '(无网格坐标)');
    assert.equal(seedOnly.page.currentModuleUnits.value.length, 1);

    await seedOnly.page.handleBindSingleArm();
    assert.equal(seedOnly.confirms.length, 1);
    assert.equal(seedOnly.confirms[0].module_id, 0);
    assert.equal(seedOnly.confirms[0].x, 0);
    assert.equal(seedOnly.confirms[0].y, 0);
    assert.equal(seedOnly.page.boundCountForModule(0), 1);

    // 切换到矩阵外坐标 (10,12) 模块（SEG 3），保留真实坐标提交
    seedOnly.page.selectStandaloneModule(3);
    await vue.nextTick();
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(seedOnly.page.currentModuleId.value, 3);
    assert.equal(seedOnly.page.currentCoordText.value, '(10,12)');
    await seedOnly.page.handleBindSingleArm();
    assert.equal(seedOnly.confirms.length, 2);
    assert.equal(seedOnly.confirms[1].module_id, 3);
    assert.equal(seedOnly.confirms[1].x, 10);
    assert.equal(seedOnly.confirms[1].y, 12);
  });
});

test('router guard protects FineTuningPage while preserving login, SEG 0 session, and SEG 0 batch recovery', () => {
  let guard = null;
  let token = 'valid-token';
  evaluate(read('../src/router/index.ts'), {
    'vue-router': {
      createRouter: () => ({ beforeEach(fn) { guard = fn; } }),
      createWebHistory: () => ({}),
    },
    './routes': { default: [] },
    '@/api/deviceEncoding': evaluate(read('../src/api/deviceEncoding.ts'), {}),
  }, {
    localStorage: { getItem: (k) => (k === 'token' ? token : null) },
  });

  assert.equal(typeof guard, 'function');
  // 未登录允许访问 /login，其他路由跳转 /login
  token = '';
  assert.equal(guard({ path: '/login', name: 'Login', query: {} }), true);
  assert.equal(guard({ path: '/FineTuningPage', name: 'FineTuningPage', query: { session: 's1' } }), '/login');

  // 登录后：无 session 且无合法 SEG 拦截回工作台；ROS1 越界号 17 也拦截
  token = 'valid-token';
  assert.equal(guard({ path: '/FineTuningPage', name: 'FineTuningPage', query: {} }), '/ModuleManagement');
  assert.equal(guard({ path: '/FineTuningPage', name: 'FineTuningPage', query: { module_id: '17' } }), '/ModuleManagement');
  // 携带合法 session 或有效 SEG 0 恢复参数放行
  assert.equal(guard({ path: '/FineTuningPage', name: 'FineTuningPage', query: { session: 's1', module_id: '0' } }), true);
  assert.equal(guard({ path: '/FineTuningPage', name: 'FineTuningPage', query: { module_id: '0' } }), true);
});
