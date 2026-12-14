import axios from "axios";
import qs from "qs";
import router from "@/router";
import { ElMessage } from "element-plus";
import { useUserStore } from "@/stores/user";

declare module "axios" {
  export interface AxiosRequestConfig {
    suppressErrorMessage?: boolean;
    _authToken?: string | null;
  }
}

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

function extractBearerToken(headers: any): string | null {
  if (!headers) return null;
  const raw =
    typeof headers.get === "function"
      ? headers.get("Authorization") ?? headers.get("authorization")
      : headers.Authorization ?? headers.authorization;
  if (typeof raw !== "string") return null;
  const match = raw.match(/^Bearer\s+(.+)$/i);
  return match ? match[1] : null;
}

function formatErrorDetail(detail: unknown): string {
  if (typeof detail === "string") return detail.trim();
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (typeof item === "string") return item.trim();
        if (item && typeof item === "object") {
          const rec = item as { loc?: unknown; msg?: unknown; message?: unknown };
          const msg =
            typeof rec.msg === "string"
              ? rec.msg.trim()
              : typeof rec.message === "string"
                ? rec.message.trim()
                : "";
          const loc = Array.isArray(rec.loc)
            ? rec.loc.filter((p) => typeof p === "string" || typeof p === "number").join(".")
            : "";
          return loc && msg ? `${loc}: ${msg}` : msg;
        }
        return "";
      })
      .filter(Boolean);
    return parts.join("；");
  }
  return "";
}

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
      config._authToken = token;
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
    if (
      axios.isCancel(error) ||
      error?.code === "ERR_CANCELED" ||
      error?.name === "CanceledError" ||
      error?.name === "AbortError"
    ) {
      return Promise.reject(error);
    }
    if (stale(error.config)) return Promise.reject(error);
    const status = error.response?.status;
    const detail = error.response?.data?.detail;
    const message = error.response?.data?.message;
    const suppressErrorMessage = Boolean(error.config?.suppressErrorMessage);
    const method = (error.config?.method || "GET").toUpperCase();
    const url = error.config?.url || "unknown";
    const isTimeout =
      error.code === "ECONNABORTED" ||
      (typeof error.message === "string" && /timeout/i.test(error.message));

    if (status === 401) {
      // 仅当 401 属于当前活跃令牌（或当前已无新令牌）时才清理登录态并跳转，防止旧请求迟到 401 注销新会话；
      // 已登录但未带认证的白名单请求收到 401 时保留当前会话，仍拒绝该请求。
      const requestToken =
        error.config?._authToken ?? extractBearerToken(error.config?.headers);
      const currentToken = localStorage.getItem("token");
      const shouldExpireSession = !currentToken || requestToken === currentToken;
      if (shouldExpireSession) {
        useUserStore().clearUser();
        ElMessage.error("登录已过期，请重新登录");
        router.replace("/login");
      }
    } else if (!suppressErrorMessage) {
      const formattedDetail = formatErrorDetail(detail);
      const formattedMessage = typeof message === "string" ? message.trim() : "";
      if (formattedDetail || formattedMessage) {
        ElMessage.error(formattedDetail || formattedMessage);
      } else if (status) {
        ElMessage.error(`请求失败：${method} ${url} 返回 ${status}`);
      } else if (isTimeout) {
        showDedupedError("请求超时，后端响应较慢，请稍候或检查连接");
      } else {
        showDedupedError("请求失败，请检查 API 服务是否启动");
      }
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
