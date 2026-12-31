import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    // 可用 VITE_OUT_DIR 指定独立输出目录（本地验证脚本用它避开编辑器对 dist 的目录锁）。
    outDir: process.env.VITE_OUT_DIR || "dist",
  },
  server: {
    proxy: {
      "/api/v1/biz": process.env.BIZ_API_ORIGIN || "http://127.0.0.1:8300",
      "/api/v1": process.env.KERNEL_API_ORIGIN || "http://127.0.0.1:8100",
    },
  },
});
