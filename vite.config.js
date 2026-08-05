import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

export default defineConfig(({ command }) => {
  const apiTarget = process.env.VIDSIGHT_API_TARGET || "http://127.0.0.1:8527";

  return {
    base: command === "build" ? "/static/" : "/",
    plugins: [vue()],
    build: {
      outDir: "web/static",
      emptyOutDir: false
    },
    server: {
      proxy: {
        "/api": {
          target: apiTarget,
          xfwd: true
        },
        "/static": {
          target: apiTarget,
          xfwd: true
        }
      }
    }
  };
});
