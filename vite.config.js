import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

export default defineConfig(({ command }) => {
  const apiTarget = process.env.VIDSIGHT_API_TARGET || "http://127.0.0.1:8000";

  return {
    base: command === "build" ? "/static/" : "/",
    plugins: [vue()],
    build: {
      outDir: "web/static",
      emptyOutDir: false,
      rollupOptions: {
        output: {
          entryFileNames: "assets/[name].js",
          chunkFileNames: "assets/[name].js",
          assetFileNames: "assets/[name][extname]"
        }
      }
    },
    server: {
      proxy: {
        "/api": apiTarget,
        "/static": apiTarget
      }
    }
  };
});
