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

function setupCanStore(t, initialSnapshot = null) {
  const container = pinia.createPinia();
  pinia.setActivePinia(container);
  const messages = [];
  const sockets = [];
  const canApi = evaluate(read('../src/api/canStatus.ts'), {
    '@/utils/request': {
      default: async () => ({ code: 200, message: 'ok', data: initialSnapshot }),
    },
  }, {
    window: { location: { protocol: 'http:', host: 'localhost:5173' } },
  });

  class FakeWs {
    constructor(url) {
      this.url = url;
      sockets.push(this);
    }
    close() { this.closed = true; }
    emit(data) { this.onmessage?.({ data: JSON.stringify(data) }); }
  }

  const storeMod = evaluate(read('../src/stores/canStatus.ts'), {
    vue,
    pinia,
    'element-plus': { ElMessage: { success: (text) => messages.push(text) } },
    '@/api/canStatus': canApi,
  }, {
    WebSocket: FakeWs,
    setTimeout: () => 1,
    clearTimeout: () => {},
  });

  const scope = vue.effectScope();
  t.after(() => { scope.stop(); });
  const store = scope.run(() => storeMod.useCanStatusStore(container));
  return { store, messages, sockets, canApi };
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
    channel: '0', timestamp: '2026-11-30 18:00:00', updated_at: 1796032800, connection_revision: 1,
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

test('over-limit cmd_ack opens centered ElMessageBox.alert with axis name and upper/lower direction, and progress helper tracks moving phase', async (t) => {
  const { descriptor } = parse(read('../src/components/Main/ModulePage/FineTuningPage.vue'));
  const container = pinia.createPinia();
  pinia.setActivePinia(container);
  const alerts = [];
  const warnings = [];
  const mounted = [];
  const debugModule = evaluate(read('../src/stores/debugSettings.ts'), { vue, pinia });
  debugModule.useDebugSettingsStore(container).skipDrawingBinding = true;
  const sessionModule = evaluate(read('../src/stores/fineTuningSession.ts'), { vue, pinia }, {
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    sessionStorage: { getItem: () => null, setItem() {}, removeItem() {}, length: 0, key: () => null },
  });

  const scope = vue.effectScope();
  t.after(() => scope.stop());
  const page = scope.run(() => evaluate(descriptor.scriptSetup.content, {
    vue: { ...vue, onMounted: (cb) => mounted.push(cb), onBeforeUnmount() {} },
    'vue-router': { useRoute: () => ({ query: { module_id: '17', device_id: '17', x: '1', y: '1' } }), useRouter: () => ({ push() {} }) },
    'element-plus': {
      ElMessageBox: {
        confirm: async () => {},
        alert: async (text, title) => { alerts.push({ text, title }); },
      },
      ElMessage: { success() {}, info() {}, warning: (text) => warnings.push(text), error() {} },
    },
    '@element-plus/icons-vue': { ArrowLeft: {} },
    '@/api/rosApi': {
      getUnitsByDeviceApi: async () => ({ data: [{ id: 1, Unit_ID: 32 }] }),
      getFineTuningDrawingOptions: async () => ({ data: [] }),
      getSensorsByUnitApi: async () => ({ data: [] }),
      createModule: async () => ({ code: 200, data: { seg: 0, confirmations: [{ unit_id: 32, confirmed: true }] } }),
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
      SESSION_REASON_LABELS: {},
      getControlSession: async () => ({ data: { session: null } }),
      resumeControlSession: async () => ({ data: { valid: false, session: null } }),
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
    '@/stores/debugSettings': debugModule,
  }, {
    window: { location: { protocol: 'http:', host: 'localhost' }, addEventListener() {}, removeEventListener() {} },
    performance: { now: () => 1000 },
    setInterval: () => 1, clearInterval() {},
    setTimeout: () => 1, clearTimeout() {},
    WebSocket: class { close() {} },
    console: { warn() {}, error() {}, log() {} },
  }, 'Object.assign(module.exports, { draftInitConfig, confirmInitConfig, applyFeedback, ackEvents, deviceFaults, batchState, stepProgressInfo });'));

  await mounted[0]();
  page.draftInitConfig.unitRowIds = [1];
  await page.confirmInitConfig();

  // 超位（result=3, detail=1 上限）弹出居中弹窗
  page.applyFeedback({
    data_type: 'cmd_ack', module_id: 17, business_module_id: 17, module_resolution: 'resolved',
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

  // 慢速伸缩轴实时进度计算
  page.batchState.value = {
    id: 'b1', request_id: 'r1', module_id: 17, unit_id: 32, seg: 0,
    status: 'executing', message: 'executing', target_locked: true,
    steps: [{
      parameter_name: 'telescopic', device_id: 3, position: 10, status: 'sent_unconfirmed',
      start_position: 5, expected_position: 15, last_position: 10, phase: 'moving',
      started_at: Date.now() / 1000 - 45,
    }],
  };
  const info = page.stepProgressInfo(page.batchState.value.steps[0]);
  assert.ok(info);
  assert.equal(info.phaseLabel, '运动中');
  assert.equal(info.percent, 50);
  assert.match(info.summary, /10\.00 \/ 15\.00mm/);
  assert.match(info.elapsedText, /已耗时/);
});
