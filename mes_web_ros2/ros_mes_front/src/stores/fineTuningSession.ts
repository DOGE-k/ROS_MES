import { defineStore } from 'pinia';
import { computed, ref } from 'vue';
import type { ControlSessionBinding } from '@/api/session';

// 会话保持是前端偏好：不写入后端连接配置，避免开关一开就把现有会话作废。
export const SESSION_TTL_OPTIONS = [
  { minutes: 15, label: '15 分钟' },
  { minutes: 30, label: '30 分钟' },
  { minutes: 60, label: '60 分钟' },
  { minutes: 0, label: '不限时' },
] as const;

export type TabWorkflowStep = 1 | 2 | 3;
export type TabDrawingDispatchStatus = 'idle' | 'dispatching' | 'dispatched' | 'failed';

export interface TabDrawingView {
  name: string;
  label: string;
  url: string;
}

export interface TabFineTuningRouteQuery {
  [key: string]: string | number | undefined;
  module_id?: number | string;
  device_id?: number | string;
  unit_id?: number | string;
  x?: number | string;
  y?: number | string;
  session: string;
  from_workbench?: string;
  drawing_source?: string;
  drawing_id?: number | string;
  drawing_simulated?: string;
  views_ready?: string;
}

export interface TabStep2State {
  selectedDrawingKey: string;
  drawingId: number | null;
  drawingSource: 'database' | 'builtin_mock';
  drawingSimulated: boolean;
  dispatchStatus: TabDrawingDispatchStatus;
  dispatchError: string;
  dispatchGeneration: string | null;
  pointCloudViews: TabDrawingView[];
  step2Baselines: Record<string, unknown>;
}

export interface TabWorkflowState {
  sessionId: string;
  connectionRevision: number | null;
  bindings: ControlSessionBinding[];
  step: TabWorkflowStep;
  selectedCell: { x: number; y: number } | null;
  selectedModuleId?: number | null;
  fineTuningQuery: TabFineTuningRouteQuery | null;
  step2: TabStep2State;
  fineTuningSnapshot: Record<string, unknown> | null;
}

export interface TabWorkflowUpsertPatch {
  sessionId: string;
  connectionRevision?: number | null;
  bindings?: ControlSessionBinding[];
  step?: TabWorkflowStep;
  selectedCell?: { x: number; y: number } | null;
  selectedModuleId?: number | null;
  fineTuningQuery?: TabFineTuningRouteQuery | null;
  step2?: Partial<TabStep2State>;
  fineTuningSnapshot?: Record<string, unknown> | null;
}

export interface TabStep2DispatchFinish {
  ok: boolean;
  simulated?: boolean;
  views?: TabDrawingView[];
  error?: string;
  baselines?: Record<string, unknown>;
}

const cloneJson = <T>(value: T): T => JSON.parse(JSON.stringify(value));

const createEmptyStep2State = (): TabStep2State => ({
  selectedDrawingKey: '',
  drawingId: null,
  drawingSource: 'database',
  drawingSimulated: false,
  dispatchStatus: 'idle',
  dispatchError: '',
  dispatchGeneration: null,
  pointCloudViews: [],
  step2Baselines: {},
});

const SETTINGS_KEY = 'mes.finetuning.session.settings';
const SNAPSHOT_PREFIX = 'mes.finetuning.session.snapshot.';
const DEFAULT_TTL_MINUTES = 30;

export const clearStoredFineTuningSnapshots = () => {
  try {
    const keys: string[] = [];
    for (let index = 0; index < sessionStorage.length; index += 1) {
      const key = sessionStorage.key(index);
      if (key && key.startsWith(SNAPSHOT_PREFIX)) keys.push(key);
    }
    keys.forEach((key) => sessionStorage.removeItem(key));
  } catch {
    /* 清理失败不阻断流程 */
  }
};

interface StoredSettings {
  enabled: boolean;
  ttlMinutes: number;
}

const readSettings = (): StoredSettings => {
  try {
    const raw = localStorage.getItem(SETTINGS_KEY);
    if (!raw) return { enabled: false, ttlMinutes: DEFAULT_TTL_MINUTES };
    const parsed = JSON.parse(raw) as Partial<StoredSettings>;
    const minutes = Number(parsed?.ttlMinutes);
    return {
      enabled: Boolean(parsed?.enabled),
      ttlMinutes: SESSION_TTL_OPTIONS.some((item) => item.minutes === minutes)
        ? minutes
        : DEFAULT_TTL_MINUTES,
    };
  } catch {
    return { enabled: false, ttlMinutes: DEFAULT_TTL_MINUTES };
  }
};

export const useFineTuningSessionStore = defineStore('fineTuningSession', () => {
  const initial = readSettings();
  const enabled = ref(initial.enabled);
  const ttlMinutes = ref(initial.ttlMinutes);
  // 登录周期代次：新登录、退出登录或收到 401 时立即递增，拦截旧组件卸载回写与迟到异步回调。
  const authEpoch = ref(0);
  const isEpochValid = (expectedEpoch?: number) =>
    expectedEpoch === undefined || expectedEpoch === authEpoch.value;
  // null 表示不限时；后端按本次请求传入的秒数判定有效期。
  const ttlSeconds = computed<number | null>(() =>
    ttlMinutes.value > 0 ? ttlMinutes.value * 60 : null,
  );

  const persist = () => {
    try {
      localStorage.setItem(
        SETTINGS_KEY,
        JSON.stringify({ enabled: enabled.value, ttlMinutes: ttlMinutes.value }),
      );
    } catch {
      /* 隐私模式下写入失败只影响下次默认值，不阻断页面 */
    }
  };

  const setEnabled = (value: boolean) => {
    enabled.value = Boolean(value);
    persist();
  };

  const setTtlMinutes = (value: number) => {
    const minutes = Number(value);
    if (!SESSION_TTL_OPTIONS.some((item) => item.minutes === minutes)) return;
    ttlMinutes.value = minutes;
    persist();
  };

  // 快照仍只保留在本标签页。账号只参与键名，不写入快照内容或保存令牌。
  const readAccount = () => {
    try {
      return localStorage.getItem('account');
    } catch {
      return null;
    }
  };
  let account = readAccount();
  const snapshotKey = (sessionId: string) => {
    return account
      ? `${SNAPSHOT_PREFIX}${encodeURIComponent(account)}:${sessionId}`
      : `${SNAPSHOT_PREFIX}${sessionId}`;
  };
  const saveSnapshot = (sessionId: string, data: unknown, expectedEpoch?: number) => {
    if (!sessionId || !isEpochValid(expectedEpoch)) return;
    try {
      sessionStorage.setItem(snapshotKey(sessionId), JSON.stringify(data));
    } catch {
      /* 快照超限或隐私模式：续接时退回最小恢复，不影响会话有效性 */
    }
  };

  const loadSnapshot = <T>(sessionId: string): T | null => {
    if (!sessionId) return null;
    try {
      const raw = sessionStorage.getItem(snapshotKey(sessionId));
      return raw ? (JSON.parse(raw) as T) : null;
    } catch {
      return null;
    }
  };

  const clearSnapshot = (sessionId?: string) => {
    try {
      if (sessionId) {
        sessionStorage.removeItem(snapshotKey(sessionId));
        return;
      }
      clearStoredFineTuningSnapshots();
    } catch {
      /* 清理失败不阻断流程 */
    }
  };

  // 同标签页内存活跃联调进度（独立于「会话保持」开关，不落盘，F5 刷新自然清空）。
  const tabWorkflow = ref<TabWorkflowState | null>(null);

  // 后端最近会话未按用户过滤。只接受本次登录的内存交接或本账号本标签的快照。
  const ownsSession = (id: string) => {
    if (!id || !account || account !== readAccount()) return false;
    if (tabWorkflow.value?.sessionId === id) return true;
    try {
      return enabled.value && sessionStorage.getItem(snapshotKey(id)) !== null;
    } catch {
      return false;
    }
  };

  const upsertTabWorkflow = (patch: TabWorkflowUpsertPatch, expectedEpoch?: number) => {
    if (!patch.sessionId || !isEpochValid(expectedEpoch)) return;
    const prev = tabWorkflow.value && tabWorkflow.value.sessionId === patch.sessionId
      ? tabWorkflow.value
      : null;
    const baseStep2 = prev ? prev.step2 : createEmptyStep2State();
    const nextStep2: TabStep2State = patch.step2
      ? {
          selectedDrawingKey: patch.step2.selectedDrawingKey ?? baseStep2.selectedDrawingKey,
          drawingId: patch.step2.drawingId !== undefined ? patch.step2.drawingId : baseStep2.drawingId,
          drawingSource: patch.step2.drawingSource ?? baseStep2.drawingSource,
          drawingSimulated: patch.step2.drawingSimulated !== undefined
            ? patch.step2.drawingSimulated
            : baseStep2.drawingSimulated,
          dispatchStatus: patch.step2.dispatchStatus ?? baseStep2.dispatchStatus,
          dispatchError: patch.step2.dispatchError !== undefined ? patch.step2.dispatchError : baseStep2.dispatchError,
          dispatchGeneration: patch.step2.dispatchGeneration !== undefined
            ? patch.step2.dispatchGeneration
            : baseStep2.dispatchGeneration,
          pointCloudViews: patch.step2.pointCloudViews !== undefined
            ? cloneJson(patch.step2.pointCloudViews)
            : baseStep2.pointCloudViews,
          step2Baselines: patch.step2.step2Baselines !== undefined
            ? cloneJson(patch.step2.step2Baselines)
            : baseStep2.step2Baselines,
        }
      : baseStep2;

    tabWorkflow.value = {
      sessionId: patch.sessionId,
      connectionRevision: patch.connectionRevision !== undefined
        ? patch.connectionRevision
        : (prev?.connectionRevision ?? null),
      bindings: patch.bindings !== undefined
        ? cloneJson(patch.bindings)
        : (prev?.bindings ?? []),
      step: patch.step ?? prev?.step ?? 1,
      selectedCell: patch.selectedCell !== undefined
        ? (patch.selectedCell ? { ...patch.selectedCell } : null)
        : (prev?.selectedCell ?? null),
      selectedModuleId: patch.selectedModuleId !== undefined
        ? patch.selectedModuleId
        : (prev?.selectedModuleId ?? null),
      fineTuningQuery: patch.fineTuningQuery !== undefined
        ? (patch.fineTuningQuery ? { ...patch.fineTuningQuery } : null)
        : (prev?.fineTuningQuery ?? null),
      step2: nextStep2,
      fineTuningSnapshot: patch.fineTuningSnapshot !== undefined
        ? (patch.fineTuningSnapshot ? cloneJson(patch.fineTuningSnapshot) : null)
        : (prev?.fineTuningSnapshot ?? null),
    };
  };

  const updateTabStep = (
    sessionId: string,
    step: TabWorkflowStep,
    fineTuningQuery?: TabFineTuningRouteQuery | null,
    expectedEpoch?: number,
  ) => {
    if (!sessionId || !isEpochValid(expectedEpoch) || !tabWorkflow.value || tabWorkflow.value.sessionId !== sessionId) {
      return;
    }
    tabWorkflow.value = {
      ...tabWorkflow.value,
      step,
      ...(fineTuningQuery !== undefined
        ? { fineTuningQuery: fineTuningQuery ? { ...fineTuningQuery } : null }
        : {}),
    };
  };

  const updateTabStep2 = (sessionId: string, patch: Partial<TabStep2State>, expectedEpoch?: number) => {
    if (!sessionId || !isEpochValid(expectedEpoch) || !tabWorkflow.value || tabWorkflow.value.sessionId !== sessionId) {
      return;
    }
    upsertTabWorkflow({ sessionId, step2: patch }, expectedEpoch);
  };

  const finishTabStep2Dispatch = (
    sessionId: string,
    generation: string,
    result: TabStep2DispatchFinish,
    expectedEpoch?: number,
  ) => {
    if (!isEpochValid(expectedEpoch)) return false;
    const current = tabWorkflow.value;
    if (!current || current.sessionId !== sessionId) return false;
    if (current.step2.dispatchGeneration !== generation) return false;

    const nextBaselines: Record<string, unknown> = result.baselines
      ? cloneJson(result.baselines)
      : cloneJson(current.step2.step2Baselines);

    if (!result.baselines) {
      for (const value of Object.values(nextBaselines)) {
        if (!value || typeof value !== 'object') continue;
        const item = value as Record<string, unknown>;
        if (result.ok) {
          item.confirmed = true;
          if (item.status !== 'locked' && item.status !== 'failed') {
            item.stableSince = null;
            item.samples = [null, null, null];
            item.windowMin = null;
            item.windowMax = null;
          }
        } else {
          item.status = 'failed';
          item.values = null;
          item.stableSince = null;
        }
      }
    }

    tabWorkflow.value = {
      ...current,
      step2: {
        ...current.step2,
        dispatchStatus: result.ok ? 'dispatched' : 'failed',
        dispatchError: result.ok ? '' : (result.error || '目标图纸下发失败'),
        drawingSimulated: result.ok ? Boolean(result.simulated) : false,
        pointCloudViews: result.ok ? cloneJson(result.views ?? []) : current.step2.pointCloudViews,
        step2Baselines: nextBaselines,
      },
    };
    return true;
  };

  const saveTabFineTuningSnapshot = (
    sessionId: string,
    data: Record<string, unknown>,
    expectedEpoch?: number,
  ) => {
    if (!sessionId || !isEpochValid(expectedEpoch) || !tabWorkflow.value || tabWorkflow.value.sessionId !== sessionId) {
      return;
    }
    tabWorkflow.value = {
      ...tabWorkflow.value,
      fineTuningSnapshot: cloneJson(data),
    };
  };

  const loadTabFineTuningSnapshot = <T>(sessionId: string): T | null => {
    if (!sessionId || !tabWorkflow.value || tabWorkflow.value.sessionId !== sessionId) return null;
    if (!tabWorkflow.value.fineTuningSnapshot) return null;
    return cloneJson(tabWorkflow.value.fineTuningSnapshot) as T;
  };

  const clearTabWorkflow = (sessionId?: string) => {
    if (!sessionId || tabWorkflow.value?.sessionId === sessionId) {
      tabWorkflow.value = null;
    }
  };

  const resetIdentity = (nextAccount: string | null) => {
    account = nextAccount;
    authEpoch.value += 1;
    tabWorkflow.value = null;
    clearSnapshot();
  };

  return {
    enabled,
    ttlMinutes,
    ttlSeconds,
    authEpoch,
    setEnabled,
    setTtlMinutes,
    saveSnapshot,
    loadSnapshot,
    clearSnapshot,
    tabWorkflow,
    upsertTabWorkflow,
    updateTabStep,
    updateTabStep2,
    finishTabStep2Dispatch,
    saveTabFineTuningSnapshot,
    loadTabFineTuningSnapshot,
    clearTabWorkflow,
    resetIdentity,
    clearForLogout: () => resetIdentity(null),
    ownsSession,
  };
});
