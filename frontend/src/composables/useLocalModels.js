import { onBeforeUnmount, ref, watch } from "vue";
import { installStoreModel, listStoreModels, removeStoreModel } from "../lib/api.js";
import { notify } from "../lib/ui.js";

export const MODEL_STATUS_LABELS = {
  installed: "已安装",
  not_installed: "未安装",
  installing: "安装中",
  corrupt: "已损坏",
  version_mismatch: "版本不符",
  error: "安装失败",
};

export function fmtBytes(n) {
  if (!Number.isFinite(n) || n <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
  return `${v.toFixed(1)} ${units[i]}`;
}

export function modelStatusColor(status) {
  if (status === "installed") return "var(--ok)";
  if (status === "corrupt" || status === "error") return "var(--err)";
  if (status === "version_mismatch") return "var(--warn)";
  if (status === "installing") return "var(--accent)";
  return "var(--fg-muted)";
}

// 转写选项和模型管理卡片共用同一份列表与轮询任务。
export function useLocalModels(active) {
  const storeModels = ref([]);
  const storeTotalBytes = ref(0);
  const storeDir = ref("");
  let storePollTimer = null;
  let storeModelsRequest = 0;
  let disposed = false;

  function anyInstalling() {
    return storeModels.value.some((m) => m.status === "installing");
  }

  async function fetchStoreModels() {
    if (!active() || disposed) return;
    const request = ++storeModelsRequest;
    try {
      const data = await listStoreModels();
      if (request !== storeModelsRequest) return;
      storeModels.value = data.models || [];
      storeTotalBytes.value = data.total_bytes || 0;
      storeDir.value = data.models_dir || "";
      if (anyInstalling()) startStorePolling();
      else stopStorePolling();
    } catch (err) {
      if (request === storeModelsRequest && !storePollTimer) {
        notify("获取模型列表失败: " + (err.message || ""), "error");
      }
    }
  }

  function startStorePolling() {
    if (storePollTimer) return;
    let polling = false;
    storePollTimer = setInterval(async () => {
      if (polling) return;
      polling = true;
      await fetchStoreModels();
      polling = false;
    }, 2000);
  }

  function stopStorePolling() {
    if (storePollTimer) {
      clearInterval(storePollTimer);
      storePollTimer = null;
    }
  }

  async function onInstallModel(id) {
    try {
      await installStoreModel(id);
      notify("开始安装 " + id, "success");
      await fetchStoreModels();
    } catch (err) {
      notify(err.message || "安装失败", "error");
    }
  }

  async function onRemoveModel(id) {
    try {
      await removeStoreModel(id);
      notify("已删除 " + id, "success");
      await fetchStoreModels();
    } catch (err) {
      notify(err.message || "删除失败", "error");
    }
  }

  function stop() {
    storeModelsRequest += 1;
    stopStorePolling();
  }

  watch(active, (enabled) => {
    if (enabled) fetchStoreModels();
    else stop();
  }, { immediate: true });
  onBeforeUnmount(() => {
    disposed = true;
    stop();
  });

  return { storeModels, storeTotalBytes, storeDir, onInstallModel, onRemoveModel };
}
