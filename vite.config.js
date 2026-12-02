import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

export default defineConfig(({ command, isPreview }) => {
  const apiTarget = process.env.VIDSIGHT_API_TARGET || "http://127.0.0.1:8527";
  const backend = { target: apiTarget, xfwd: true };

  return {
    base: command === "build" || isPreview ? "/static/" : "/",
    plugins: [vue()],
    build: {
      outDir: "web/static",
      emptyOutDir: false
    },
    server: {
      proxy: { "/api": backend, "/static": backend }
    },
    preview: {
      proxy: { "/api": backend, "/static/archives": backend }
    }
  };
});
