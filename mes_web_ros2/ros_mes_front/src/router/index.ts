import { createRouter, createWebHistory } from "vue-router";
import { parseSeg } from "@/api/deviceEncoding";
import routes from "./routes";

const router = createRouter({
  history: createWebHistory(),
  routes,
});

// 开发阶段：mock 模式下不检查登录
const isMock = import.meta.env.VITE_USE_MOCK === "true";

const whiteList = [
  "/login",
  "/register",
  "/RosTestPage",
];

router.beforeEach((to) => {
  if (isMock) {
    return true;
  }

  const token = localStorage.getItem("token");

  if (whiteList.includes(to.path)) {
    return true;
  }

  if (!token) {
    return "/login";
  }

  if (to.meta?.requiresAdmin && localStorage.getItem("role") !== "admin") {
    return "/HardWorkPage";
  }

  // 三步工作台准入拦截：未携带有效绑定会话 ID 且无合法恢复模块 SEG（0~14）时，不允许直接访问微调页
  if (to.name === "FineTuningPage" || to.path.toLowerCase() === "/finetuningpage") {
    const sessionId = typeof to.query.session === "string" ? to.query.session.trim() : "";
    const rawModule = Array.isArray(to.query.module_id) ? to.query.module_id[0] : to.query.module_id;
    const hasRecoverableModule = parseSeg(rawModule) !== null;
    if (!sessionId && !hasRecoverableModule) {
      return "/ModuleManagement";
    }
  }

  return true;
});

export default router;