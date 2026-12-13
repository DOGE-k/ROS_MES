import { defineStore } from 'pinia';
import { computed, ref } from 'vue';
import { ElMessage } from 'element-plus';
import {
  formatCanStatusMeta,
  formatCanUpdatedTime,
  getCanStatusApi,
  getCanStatusWsUrl,
  type CanStatusSnapshot,
} from '@/api/canStatus';

export const useCanStatusStore = defineStore('canStatus', () => {
  const snapshot = ref<CanStatusSnapshot | null>(null);
  const wsConnected = ref(false);
  const loading = ref(false);
  const detailVisible = ref(false);
  const popupVisible = ref(false);
  const lastError = ref<string | null>(null);

  let socket: WebSocket | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let reconnectDelay = 1000;
  let active = false;
  let inFaultOutage = false;

  const meta = computed(() => formatCanStatusMeta(snapshot.value));
  const updatedTimeText = computed(() => formatCanUpdatedTime(snapshot.value));
  const isFailed = computed(() => snapshot.value?.status === 'failed');

  const clearReconnect = () => {
    if (reconnectTimer !== null) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
  };

  const applySnapshot = (next: CanStatusSnapshot | null) => {
    if (!next || typeof next !== 'object' || !next.status) return;
    const prevStatus = snapshot.value?.status ?? null;
    snapshot.value = { ...next };
    lastError.value = null;

    if (next.status === 'failed') {
      // 只在首次进入故障期弹窗，5 秒重发静默刷新内容，绝不重复弹窗轰炸
      if (!inFaultOutage) {
        inFaultOutage = true;
        popupVisible.value = true;
      }
      return;
    }

    if (inFaultOutage) {
      inFaultOutage = false;
      popupVisible.value = false;
      if (next.status === 'connected' && prevStatus === 'failed') {
        ElMessage.success(next.message?.trim() || 'CAN 总线连接已恢复');
      }
    }
  };

  const fetchSnapshot = async () => {
    loading.value = true;
    try {
      const res = await getCanStatusApi();
      if (res?.data) {
        applySnapshot(res.data);
      }
    } catch {
      lastError.value = '无法获取 CAN 状态，请检查后端服务是否正常运行';
    } finally {
      loading.value = false;
    }
  };

  const scheduleReconnect = () => {
    if (!active || reconnectTimer !== null) return;
    const wait = reconnectDelay;
    reconnectDelay = Math.min(reconnectDelay * 2, 5000);
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      if (active) connectSocket();
    }, wait);
  };

  const connectSocket = () => {
    if (!active || typeof WebSocket === 'undefined') return;
    if (socket) {
      const old = socket;
      socket = null;
      old.close();
    }
    const wsUrl = getCanStatusWsUrl();
    if (!wsUrl) {
      wsConnected.value = false;
      clearReconnect();
      return;
    }
    const ws = new WebSocket(wsUrl);
    socket = ws;
    ws.onopen = () => {
      if (socket !== ws) return;
      wsConnected.value = true;
      reconnectDelay = 1000;
    };
    ws.onmessage = (event) => {
      if (socket !== ws) return;
      try {
        applySnapshot(JSON.parse(event.data));
      } catch {
        /* 忽略异常帧 */
      }
    };
    ws.onclose = (event?: CloseEvent) => {
      if (socket !== ws) return;
      wsConnected.value = false;
      socket = null;
      if (event?.code === 1008) {
        clearReconnect();
        active = false;
        lastError.value = 'CAN 实时状态鉴权失败，请重新登录后重试';
        return;
      }
      scheduleReconnect();
    };
    ws.onerror = () => {
      if (socket !== ws) return;
      wsConnected.value = false;
    };
  };

  const start = async () => {
    if (active) {
      await fetchSnapshot();
      return;
    }
    active = true;
    reconnectDelay = 1000;
    await fetchSnapshot();
    connectSocket();
  };

  const stop = () => {
    active = false;
    clearReconnect();
    wsConnected.value = false;
    popupVisible.value = false;
    detailVisible.value = false;
    inFaultOutage = false;
    if (socket) {
      const old = socket;
      socket = null;
      old.close();
    }
  };

  const dismissPopup = () => {
    popupVisible.value = false;
  };

  const openDetail = () => {
    detailVisible.value = true;
    void fetchSnapshot();
  };

  return {
    snapshot,
    wsConnected,
    loading,
    detailVisible,
    popupVisible,
    lastError,
    meta,
    updatedTimeText,
    isFailed,
    applySnapshot,
    fetchSnapshot,
    start,
    stop,
    dismissPopup,
    openDetail,
  };
});
