import axios from "axios";
import qs from "qs";
import router from "@/router";
import { ElMessage } from "element-plus";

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

service.interceptors.request.use(
  (config) => {
    const url = config.url || "";

    if (url.includes("/login")) {
      config.data = qs.stringify(config.data);
      config.headers["Content-Type"] = "application/x-www-form-urlencoded";
    } else if (config.data instanceof FormData) {
      delete config.headers["Content-Type"];
    } else {
      config.headers["Content-Type"] = "application/json;charset=utf-8";
    }

    // 批次接口与模块 SEG 映射接口要求登录，不能继承历史 /finetuning、/module 子串白名单。
    const requiresAuthApi =
      /^\/control\/finetuning\/batches(?:\/|\?|$)/.test(url) ||
      /^\/module\/seg_map(?:\/|\?|$)/.test(url);
    const isWhiteApi = !requiresAuthApi && whiteList.some((item) => url.includes(item));

    if (!isWhiteApi) {
      const token = localStorage.getItem("token");

      if (!token) {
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

service.interceptors.response.use(
  (res) => res.data,
  (error) => {
    const status = error.response?.status;
    const detail = error.response?.data?.detail;
    const message = error.response?.data?.message;
    const method = (error.config?.method || "GET").toUpperCase();
    const url = error.config?.url || "unknown";
    if (status === 401) {
      localStorage.removeItem("token");
      localStorage.removeItem("account");
      localStorage.removeItem("updateTime");
      ElMessage.error("登录已过期，请重新登录");
      router.replace("/login");
    } else if (detail || message) {
      ElMessage.error(detail || message);
    } else if (status) {
      ElMessage.error(`请求失败：${method} ${url} 返回 ${status}`);
    } else {
      ElMessage.error("请求失败，请检查 API 服务是否启动");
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

