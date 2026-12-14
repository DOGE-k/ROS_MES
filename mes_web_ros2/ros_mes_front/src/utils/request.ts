import axios from "axios";
import qs from "qs";
import router from "@/router";
import { ElMessage } from "element-plus";
import { useUserStore } from "@/stores/user";

const service = axios.create({
  baseURL: "/api",
  timeout: 15000,
  headers: {
    "Content-Type": "application/json;charset=utf-8",
  },
});

const whiteList = [
  "/login",
  "/register",
  "/send_ros",
  "/get_ros_status",
  "/module",
  "/coordination",
  "/finetuning",
  "/device",
];

// 代次仅在内存中与 Axios 配置关联，涵盖没有 Authorization 的旧请求。
const epochs = new WeakMap<object, number>();
const stale = (config: object | undefined) => {
  const user = useUserStore();
  return !user.matchesStorage() || (config && epochs.has(config) && epochs.get(config) !== user.loginEpoch());
};

service.interceptors.request.use(
  (config) => {
    const user = useUserStore();
    if (!user.matchesStorage()) return Promise.reject(new Error("登录身份已变更"));
    epochs.set(config, user.loginEpoch());
    const url = config.url || "";

    if (url.includes("/login")) {
      config.data = qs.stringify(config.data);
      config.headers["Content-Type"] = "application/x-www-form-urlencoded";
    } else if (config.data instanceof FormData) {
      delete config.headers["Content-Type"];
    } else {
      config.headers["Content-Type"] = "application/json;charset=utf-8";
    }

    // 批次接口要求登录，不能继承历史 /finetuning 子串白名单。
    const isBatchApi = /^\/control\/finetuning\/batches(?:\/|\?|$)/.test(url);
    const isWhiteApi = !isBatchApi && whiteList.some((item) => url.includes(item));

    if (!isWhiteApi) {
      const token = user.token;

      if (!token) {
        user.clearUser();
        ElMessage.error("请先登录");
        router.replace("/login");
        return Promise.reject(new Error("请先登录"));
      }

      config.headers["Authorization"] = `Bearer ${token}`;
    }

    return config;
  },
  (error) => Promise.reject(error)
);

const NETWORK_ERROR_DEDUPE_MS = 3000;
const lastNetworkErrorAt = new Map<string, number>();

const showDedupedError = (text: string) => {
  const now = Date.now();
  const previous = lastNetworkErrorAt.get(text) ?? 0;
  if (now - previous < NETWORK_ERROR_DEDUPE_MS) return;
  lastNetworkErrorAt.set(text, now);
  ElMessage.error(text);
};

service.interceptors.response.use(
  (res) => stale(res.config) ? Promise.reject(new Error("登录身份已变更")) : res.data,
  (error) => {
    if (stale(error.config)) return Promise.reject(error);
    const status = error.response?.status;
    const detail = error.response?.data?.detail;
    const message = error.response?.data?.message;
    const method = (error.config?.method || "GET").toUpperCase();
    const url = error.config?.url || "unknown";
    const isTimeout =
      error.code === "ECONNABORTED" ||
      (typeof error.message === "string" && /timeout/i.test(error.message));
    if (status === 401) {
      // 旧登录请求迟到时，仅向调用方返回错误，保留新登录的账号和工作台。
      const sentAuth = error.config?.headers?.Authorization;
      const currentToken = localStorage.getItem("token");
      if (currentToken && sentAuth && sentAuth !== `Bearer ${currentToken}`) {
        return Promise.reject(error);
      }
      useUserStore().clearUser();
      ElMessage.error("登录已过期，请重新登录");
      router.replace("/login");
    } else if (detail || message) {
      ElMessage.error(detail || message);
    } else if (status) {
      ElMessage.error(`请求失败：${method} ${url} 返回 ${status}`);
    } else if (isTimeout) {
      showDedupedError("请求超时，后端响应较慢，请稍候或检查连接");
    } else {
      showDedupedError("请求失败，请检查 API 服务是否启动");
    }

    console.error("[API Error]", {
      method,
      url,
      status,
      detail,
      message,
      response: error.response?.data,
    });

    return Promise.reject(error);
  }
);

export default service;

