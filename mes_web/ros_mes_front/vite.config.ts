//以后不用每次改 vite.config.ts，只改 .env.development 就行
import { defineConfig, loadEnv } from "vite";
import vue from "@vitejs/plugin-vue";
import path from "path";
import { fileURLToPath } from "url";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd());
  const rootDir = fileURLToPath(new URL(".", import.meta.url));

  return {
    plugins: [vue()],

    resolve: {
      alias: {
        "@": path.resolve(rootDir, "src"),
      },
    },

    server: {
      host: "0.0.0.0",
      // ROS1 线默认 5173。ROS2 线（../mes_web_ros2）用 5174，两条线可同时起。
      // 需要改端口时改 .env.development 的 VITE_DEV_PORT，不要改这里。
      port: Number(env.VITE_DEV_PORT) || 5173,
      open: true,

      proxy: {
        "/api": {
          target: env.VITE_API_TARGET ||    "http://127.0.0.1:8000",       //"http://192.168.0.107:8000", 
          changeOrigin: true,
          ws: true,
        },
      },
    },
  };
});
