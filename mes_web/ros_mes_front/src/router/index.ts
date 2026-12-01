import { createRouter, createWebHistory } from "vue-router";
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

  // 三步工作台准入拦截：未携带有效绑定会话 ID 不允许直接访问微调页
  if (to.name === "FineTuningPage" || to.path.toLowerCase() === "/finetuningpage") {
    const sessionId = typeof to.query.session === "string" ? to.query.session.trim() : "";
    if (!sessionId) {
      return "/ModuleManagement";
    }
  }

  return true;
});

export default router;