<script setup>
import { reactive, ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from "vue";
import { useAppStore } from "../stores/app.js";
import { notify, confirmDialog, promptDialog } from "../lib/ui.js";
import { CONFIG_FIELDS } from "../lib/analysisConfigSchema.js";
import { listAvailableModels, listStoreModels, installStoreModel, removeStoreModel, getProviders, getActiveProvider, setActiveProvider, saveProvider, deleteProvider, PROVIDER_FIELDS, DEFAULT_CONFIG, getConfigBool, getServerConfig } from "../lib/api.js";
import { modalityBadgeText } from "../lib/modelCapabilities.js";

const store = useAppStore();

const theme = ref(localStorage.getItem("vidsight_theme") || "dark");

watch(theme, (val) => {
  localStorage.setItem("vidsight_theme", val);
  document.body.classList.toggle("theme-light", val === "light");
});

const props = defineProps({
  active: { type: Boolean, default: false },
});

const FIELD_DEFAULTS = Object.fromEntries(
  CONFIG_FIELDS.map((f) => [f.key, f.type === "bool" ? f.default : String(f.default ?? "")])
);
const CHECKBOX_KEYS = CONFIG_FIELDS.filter((f) => f.type === "bool").map((f) => f.key);

const SECTIONS = [
  { id: "sec-appearance", label: "界面外观" },
  { id: "sec-llm", label: "模型服务" },
  { id: "sec-asr", label: "转写 (ASR)" },
  { id: "sec-models", label: "模型管理" },
  { id: "sec-summary", label: "总结偏好" },
  { id: "sec-cookies", label: "平台 Cookie" },
  { id: "sec-sync", label: "归档与同步" },
];

const form = reactive({ ...FIELD_DEFAULTS });
const errors = reactive({ api_base: "", api_key: "", model: "", temperature: "" });
const suppressDirty = ref(false);

function validateField(field) {
  const v = String(form[field] || "").trim();
  if (field === "api_base") {
    if (!v) { errors.api_base = "请填写 API Base 地址"; return false; }
    try {
      const u = new URL(v);
      if (!["http:", "https:"].includes(u.protocol)) { errors.api_base = "仅支持 http/https 协议"; return false; }
    } catch {
      errors.api_base = "URL 格式不正确"; return false;
    }
    errors.api_base = "";
    return true;
  }
  if (field === "api_key" && !v) { errors.api_key = "请填写 API Key"; return false; }
  if (field === "model" && !v) { errors.model = "请选择或填写模型名称"; return false; }
  if (field === "temperature") {
    if (v === "") { errors.temperature = ""; return true; }
    const num = Number(v);
    if (!Number.isFinite(num)) { errors.temperature = "Temperature 必须是数字"; return false; }
    if (num < 0 || num > 2) { errors.temperature = "Temperature 取值范围为 0–2"; return false; }
    errors.temperature = "";
    return true;
  }
  errors[field] = "";
  return true;
}
const activeSection = ref(SECTIONS[0].id);
const contentRef = ref(null);
let observer = null;

// "测试连接" 仅验证当前配置与 LLM 服务的连通性，不会替换模型下拉，避免
// 把已选好的模型被一次成功的连通性测试覆盖掉。
const testing = ref(false);
async function onTestConnection() {
  if (!validateField("api_base") || !validateField("api_key")) {
    notify("请先填写 API Base 与 API Key", "error");
    return;
  }
  testing.value = true;
  try {
    const res = await listAvailableModels(form.api_base, form.api_key);
    notify(`连接成功：检测到 ${res.models.length} 个可用模型`, "success");
  } catch (err) {
    notify("连接失败：" + (err.message || "未知错误"), "error");
  } finally {
    testing.value = false;
  }
}

const ASR_BACKENDS = {
  "faster-whisper": [
    { value: "tiny", label: "tiny" },
    { value: "base", label: "base" },
    { value: "small", label: "small" },
    { value: "medium", label: "medium" },
    { value: "large", label: "large" },
    { value: "large-v3-turbo", label: "large-v3-turbo" },
  ],
  funasr: [
    { value: "paraformer-zh", label: "paraformer-zh" },
    { value: "SenseVoiceSmall", label: "SenseVoiceSmall (多语言)" },
  ],
};

const ASR_BACKEND_DEFAULTS = {
  "faster-whisper": "base",
  funasr: "paraformer-zh",
  cloud: "whisper-1",
};

const KNOWN_LOCAL_ASR_MODELS = new Set(
  [...ASR_BACKENDS["faster-whisper"], ...ASR_BACKENDS.funasr].map((o) => o.value)
);

const MODEL_STATUS_LABELS = {
  installed: "已安装",
  not_installed: "未安装",
  installing: "安装中",
  corrupt: "已损坏",
  version_mismatch: "版本不符",
  error: "安装失败",
};

const storeModels = ref([]);
const storeTotalBytes = ref(0);
const storeDir = ref("");
let storePollTimer = null;
let storeModelsRequest = 0;
let settingsDisposed = false;

function fmtBytes(n) {
  if (!Number.isFinite(n) || n <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
  return `${v.toFixed(1)} ${units[i]}`;
}

function modelStatusColor(status) {
  if (status === "installed") return "var(--ok)";
  if (status === "corrupt" || status === "error") return "var(--err)";
  if (status === "version_mismatch") return "var(--warn)";
  if (status === "installing") return "var(--accent)";
  return "var(--fg-muted)";
}

function anyInstalling() {
  return storeModels.value.some((m) => m.status === "installing");
}

async function fetchStoreModels() {
  if (!props.active || settingsDisposed) return;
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

const asrHardware = ref(null);
async function fetchServerInfo() {
  try {
    const cfg = await getServerConfig();
    if (cfg && "has_env_api_key" in cfg) {
      store.hasEnvApiKey = !!cfg.has_env_api_key;
    }
    if (cfg?.asr_hardware) {
      asrHardware.value = cfg.asr_hardware;
    }
  } catch {
    // Ignore offline or test errors
  }
}

const lastLocalAsrBackend = ref(
  form.asr_backend && form.asr_backend !== "cloud" ? form.asr_backend : "faster-whisper"
);

const isCloud = computed(() => form.asr_backend === "cloud");
const asrEngine = computed(() => (form.asr_backend === "funasr" ? "funasr" : "faster-whisper"));

function segStyle(active) {
  return {
    padding: "6px 14px",
    fontSize: "13px",
    borderRadius: "8px",
    cursor: "pointer",
    border: active ? "1px solid var(--accent)" : "1px solid var(--line)",
    color: active ? "var(--accent)" : "var(--fg-muted)",
    background: active ? "var(--accent-tint)" : "var(--ink-2)",
  };
}

function setAsrMode(mode) {
  if (mode === "cloud") {
    if (!isCloud.value) lastLocalAsrBackend.value = form.asr_backend;
    form.asr_backend = "cloud";
  } else {
    form.asr_backend = lastLocalAsrBackend.value;
  }
}

function setAsrEngine(engine) {
  if (engine !== form.asr_backend) {
    lastLocalAsrBackend.value = engine;
    form.asr_backend = engine;
  }
}

function storeModelIdFor(backend, model) {
  if (backend === "faster-whisper") return `whisper-${model}`;
  if (backend === "funasr") {
    if (model === "paraformer-zh") return "funasr-paraformer-zh";
    if (model === "SenseVoiceSmall") return "funasr-sensevoice-small";
    return `funasr-${model}`;
  }
  return null;
}

const selectedStoreModel = computed(() => {
  if (isCloud.value) return null;
  const id = storeModelIdFor(form.asr_backend, form.asr_model);
  if (!id) return null;
  return storeModels.value.find((m) => m.id === id) || null;
});

function asrOptionLabel(backend, option) {
  const m = storeModels.value.find((x) => x.id === storeModelIdFor(backend, option.value));
  if (!m) return option.label;
  const statusLabel = MODEL_STATUS_LABELS[m.status] || m.status;
  if (m.status === "installing") {
    return `${option.label} · 安装中 ${Math.round((m.progress || 0) * 100)}%`;
  }
  const size = m.status === "installed" ? fmtBytes(m.installed_bytes) : fmtBytes(m.expected_bytes);
  return `${option.label} · ${statusLabel} (${size})`;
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

watch(
  () => form.asr_backend,
  (backend) => {
    if (backend === "cloud") {
      // Cloud model id is free text (provider-dependent); only replace it if it's
      // a leftover local preset, not a value the user typed for the cloud provider.
      if (!form.asr_model || KNOWN_LOCAL_ASR_MODELS.has(form.asr_model)) {
        form.asr_model = ASR_BACKEND_DEFAULTS.cloud;
      }
      return;
    }
    const allowed = (ASR_BACKENDS[backend] || []).map((o) => o.value);
    if (!allowed.includes(form.asr_model)) {
      form.asr_model = ASR_BACKEND_DEFAULTS[backend] || allowed[0] || "";
    }
  }
);

watch(form, () => {
  if (!suppressDirty.value) store.settingsDirty = true;
}, { deep: true });

function onBeforeUnload(e) {
  if (store.settingsDirty) {
    e.preventDefault();
    e.returnValue = "";
  }
}
onMounted(() => window.addEventListener("beforeunload", onBeforeUnload));
onBeforeUnmount(() => window.removeEventListener("beforeunload", onBeforeUnload));

const availableModels = ref([]);
const fetchingModels = ref(false);
let fetchModelsSeq = 0;
const providers = ref([]);
const activeProviderId = ref("");
const modelOptions = computed(() => {
  if (!availableModels.value.length) return [];
  const opts = [...availableModels.value];
  if (form.model && !opts.includes(form.model)) opts.unshift(form.model);
  return opts;
});
const manualModelEntry = ref(false);

function onModelSelectChange() {
  if (form.model === "__custom__") {
    form.model = "";
    manualModelEntry.value = true;
  }
}

async function onFetchModels(silent = false) {
  const seq = ++fetchModelsSeq;
  const { api_base: base, api_key: key } = form;
  if (silent && (!base || !key)) {
    fetchingModels.value = false;
    return;
  }
  const isCurrent = () => seq === fetchModelsSeq && base === form.api_base && key === form.api_key;
  fetchingModels.value = true;
  try {
    const res = await listAvailableModels(base, key);
    if (!isCurrent()) return;
    availableModels.value = res.models;
    if (!silent) notify(`已获取 ${res.models.length} 个可用模型`, "success");
  } catch (err) {
    if (isCurrent() && !silent) notify(err.message, "error");
  } finally {
    if (seq === fetchModelsSeq) fetchingModels.value = false;
  }
}

function loadProviders() {
  providers.value = getProviders();
  if (providers.value.length === 0) {
    const provider = saveProvider({
      id: "",
      name: "默认",
      api_base: DEFAULT_CONFIG.api_base,
      api_key: "",
      model: DEFAULT_CONFIG.model,
      temperature: DEFAULT_CONFIG.temperature,
    });
    setActiveProvider(provider.id);
    providers.value = getProviders();
  }
  const active = getActiveProvider();
  activeProviderId.value = active?.id || "";
  if (active) {
    form.api_base = active.api_base || "";
    form.api_key = active.api_key || "";
    form.model = active.model || "";
    form.temperature = String(active.temperature ?? "");
    form.model_modality = active.model_modality || "auto";
  }
  availableModels.value = [];
  manualModelEntry.value = false;
  onFetchModels(true);
}

async function onSwitchProvider() {
  const provider = providers.value.find((p) => p.id === activeProviderId.value);
  if (provider) {
    suppressDirty.value = true;
    setActiveProvider(provider.id);
    store.configVersion += 1;
    form.api_base = provider.api_base || "";
    form.api_key = provider.api_key || "";
    form.model = provider.model || "";
    form.temperature = String(provider.temperature ?? "");
    form.model_modality = provider.model_modality || "auto";
    availableModels.value = [];
    manualModelEntry.value = false;
    onFetchModels(true);
    // The deep watch on `form` runs on the next microtask flush, after this
    // function's synchronous mutations. Reset suppressDirty only once that
    // flush has happened, otherwise the watcher sees it already false and
    // marks the form dirty even though nothing here was user-edited.
    await nextTick();
    suppressDirty.value = false;
  }
}

async function onAddProvider() {
  const name = await promptDialog({
    title: "新建 Provider",
    message: "请输入新 provider 名称：",
    placeholder: "例如：deepseek-prod",
    okText: "创建",
  });
  if (!name || !name.trim()) return;
  const provider = saveProvider({
    id: "",
    name: name.trim(),
    api_base: DEFAULT_CONFIG.api_base,
    api_key: "",
    model: DEFAULT_CONFIG.model,
    temperature: DEFAULT_CONFIG.temperature,
    model_modality: DEFAULT_CONFIG.model_modality || "auto",
  });
  suppressDirty.value = true;
  loadProviders();
  activeProviderId.value = provider.id;
  await onSwitchProvider();
}

async function onDeleteProvider() {
  const provider = providers.value.find((p) => p.id === activeProviderId.value);
  if (!provider) return;
  if (providers.value.length <= 1) {
    notify("至少保留一个 provider", "error");
    return;
  }
  const confirmed = await confirmDialog({
    title: "删除 Provider",
    message: `将删除 Provider「${provider.name}」及其 API Key 等配置，此操作不可撤销。`,
    okText: "删除",
  });
  if (!confirmed) return;
  deleteProvider(provider.id);
  store.configVersion += 1;
  suppressDirty.value = true;
  loadProviders();
  await nextTick();
  suppressDirty.value = false;
  notify(`Provider「${provider.name}」已删除`, "success");
}

async function load() {
  suppressDirty.value = true;
  const skipKeys = PROVIDER_FIELDS;
  for (const k of Object.keys(FIELD_DEFAULTS)) {
    if (skipKeys.includes(k)) continue;
    if (CHECKBOX_KEYS.includes(k)) {
      form[k] = getConfigBool(k, FIELD_DEFAULTS[k]);
    } else {
      form[k] = localStorage.getItem(k) || FIELD_DEFAULTS[k];
    }
  }
  loadProviders();
  // See onSwitchProvider: the deep watch on `form` flushes on the next
  // microtask, so suppressDirty must stay true until that flush has run.
  await nextTick();
  suppressDirty.value = false;
  store.settingsDirty = false;
}

watch(() => props.active, (v) => { if (v) load(); }, { immediate: true });

watch(() => props.active, (v) => {
  if (v) {
    fetchStoreModels();
    fetchServerInfo();
  } else {
    storeModelsRequest += 1;
    stopStorePolling();
  }
}, { immediate: true });

function onSaveAll() {
  const active = getActiveProvider();
  if (active) {
    const missing = ["api_base", "api_key", "model"].filter((f) => !String(form[f] || "").trim());
    if (missing.length) {
      notify(`模型服务信息不完整：${missing.map((m) => ({ api_base: "API Base", api_key: "API Key", model: "模型" }[m])).join("、")} 未填写，但已保存其它设置`, "warning");
    }
    // 保存本身不再被拦截（见 81e34a5），但越界的 temperature 也不能就这么
    // 存下去：后端 schema 限定 0–2，存进去的 5 会让之后每次解析都 422。
    // 和非数字一样回退到默认值，字段旁的标红提示负责告诉用户为什么。
    const temp = parseFloat(form.temperature);
    const tempInRange = Number.isFinite(temp) && temp >= 0 && temp <= 2;
    const saved = saveProvider({
      ...active,
      api_base: form.api_base,
      api_key: form.api_key,
      model: form.model,
      temperature: tempInRange ? temp : DEFAULT_CONFIG.temperature,
      model_modality: form.model_modality || "auto",
    });
    providers.value = providers.value.map((provider) => provider.id === saved.id ? saved : provider);
  }
  for (const k of Object.keys(FIELD_DEFAULTS)) {
    if (PROVIDER_FIELDS.includes(k)) continue;
    if (CHECKBOX_KEYS.includes(k)) {
      localStorage.setItem(k, String(form[k]));
    } else if (String(form[k]).trim() === "") {
      localStorage.removeItem(k);
    } else {
      localStorage.setItem(k, form[k]);
    }
  }
  store.settingsDirty = false;
  store.configVersion += 1;
  notify("配置已保存", "success");
}

function goTo(id) {
  activeSection.value = id;
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}

// 滚动联动高亮为纯增强：测试环境（jsdom）无 IntersectionObserver 时跳过
onMounted(() => {
  if (typeof IntersectionObserver === "undefined") return;
  observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) {
        activeSection.value = entry.target.id;
        break;
      }
    }
  }, { root: contentRef.value, rootMargin: "0px 0px -70% 0px", threshold: 0 });
  for (const s of SECTIONS) {
    const el = document.getElementById(s.id);
    if (el) observer.observe(el);
  }
});
onBeforeUnmount(() => {
  settingsDisposed = true;
  storeModelsRequest += 1;
  observer?.disconnect();
  stopStorePolling();
});
</script>

<template>
  <div class="vs-settings-layout">
    <!-- 左侧锚点导航 -->
    <nav class="vs-settings-nav">
      <div class="vs-settings-nav-inner">
        <button
          v-for="s in SECTIONS"
          :key="s.id"
          type="button"
          class="vs-btn ghost vs-settings-anchor"
          :class="{ active: activeSection === s.id }"
          style="justify-content: flex-start; font-size: 13px;"
          @click="goTo(s.id)"
        >
          {{ s.label }}
        </button>
      </div>
    </nav>

    <!-- 右侧内容区 -->
    <div
      ref="contentRef"
      style="flex: 1; min-width: 0; overflow-y: auto; display: flex; flex-direction: column; gap: 16px; padding: 8px 6px 0 0;"
    >
      <div
        id="sec-appearance"
        class="vs-card"
        style="padding: 20px; display: flex; flex-direction: column; gap: 14px;"
      >
        <h3 style="font-size: 14px; font-weight: 600;">
          界面外观
        </h3>
        <div style="display: flex; align-items: center; gap: 16px;">
          <label style="display: flex; align-items: center; gap: 8px; cursor: pointer;">
            <input
              v-model="theme"
              type="radio"
              name="theme-radio"
              :value="'light'"
            >
            <span style="font-size: 13px; color: var(--fg);">浅色</span>
          </label>
          <label style="display: flex; align-items: center; gap: 8px; cursor: pointer;">
            <input
              v-model="theme"
              type="radio"
              name="theme-radio"
              :value="'dark'"
            >
            <span style="font-size: 13px; color: var(--fg);">深色</span>
          </label>
        </div>
      </div>

      <div
        id="sec-llm"
        class="vs-card"
        style="padding: 20px; display: flex; flex-direction: column; gap: 14px;"
      >
        <h3 style="font-size: 14px; font-weight: 600;">
          模型服务
        </h3>
        <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
          <select
            id="sel-provider"
            v-model="activeProviderId"
            class="vs-url"
            style="flex: 1; min-width: 120px; padding: 6px 10px; background: var(--ink-2); color: var(--fg);"
            @change="onSwitchProvider"
          >
            <option
              value=""
              disabled
            >
              选择 provider
            </option>
            <option
              v-for="p in providers"
              :key="p.id"
              :value="p.id"
            >
              {{ p.name }}
            </option>
          </select>
          <button
            type="button"
            class="vs-btn sm"
            @click="onAddProvider"
          >
            新增
          </button>

          <button
            type="button"
            class="vs-btn sm"
            style="color: var(--err);"
            @click="onDeleteProvider"
          >
            删除
          </button>
        </div>
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 6px;"
          >LLM API Base</label>
          <input
            id="api_base"
            v-model="form.api_base"
            type="text"
            class="vs-url"
            style="width: 100%; padding: 8px 12px;"
            placeholder="https://api.deepseek.com/v1"
            @blur="validateField('api_base')"
            @input="errors.api_base = ''"
          >
          <span
            v-if="errors.api_base"
            style="color: var(--err); font-size: 11px; margin-top: 4px; display: block;"
          >{{ errors.api_base }}</span>
        </div>
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 6px;"
          >LLM API Key</label>
          <div style="display: flex; align-items: center; gap: 8px;">
            <input
              id="api_key"
              v-model="form.api_key"
              type="password"
              class="vs-url"
              style="flex: 1; padding: 8px 12px;"
              placeholder="保存在浏览器本地"
              @blur="validateField('api_key')"
              @input="errors.api_key = ''"
            >
            <span
              v-if="form.api_key"
              style="font-size: 11px; color: var(--accent); white-space: nowrap;"
            >✓ 已配置</span>
          </div>
          <span
            v-if="errors.api_key"
            style="color: var(--err); font-size: 11px; margin-top: 4px; display: block;"
          >{{ errors.api_key }}</span>
        </div>
        <div style="display: flex; gap: 8px; align-self: flex-start; flex-wrap: wrap;">
          <button
            id="btn-fetch-models"
            type="button"
            class="vs-btn sm"
            :disabled="fetchingModels"
            @click="onFetchModels(false)"
          >
            <span
              v-if="fetchingModels"
              class="vs-spin"
              style="border-top-color: currentColor; width: 12px; height: 12px; margin-right: 4px;"
            />
            {{ fetchingModels ? '获取中...' : '获取模型列表' }}
          </button>
          <button
            id="btn-test-connection"
            type="button"
            class="vs-btn sm ghost"
            :disabled="testing"
            @click="onTestConnection"
          >
            <span
              v-if="testing"
              class="vs-spin"
              style="border-top-color: currentColor; width: 12px; height: 12px; margin-right: 4px;"
            />
            {{ testing ? '测试中...' : '测试连接' }}
          </button>
        </div>
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
          <div>
            <label
              class="vs-eyebrow"
              style="display: block; margin-bottom: 6px;"
            >模型名称</label>
            <select
              v-if="modelOptions.length && !manualModelEntry"
              id="model"
              v-model="form.model"
              class="vs-url"
              style="width: 100%; padding: 8px 12px; background: var(--ink-2); color: var(--fg);"
              @change="onModelSelectChange"
              @blur="validateField('model')"
            >
              <option
                v-for="m in modelOptions"
                :key="m"
                :value="m"
              >
                {{ m }}
              </option>
              <option value="__custom__">
                自定义...
              </option>
            </select>
            <template v-else>
              <input
                id="model"
                v-model="form.model"
                type="text"
                class="vs-url"
                style="width: 100%; padding: 8px 12px;"
                placeholder="点击「获取模型列表」自动获取，或手动输入模型名称"
                @blur="validateField('model')"
                @input="errors.model = ''"
              >
              <button
                v-if="modelOptions.length"
                type="button"
                class="vs-btn ghost sm"
                style="margin-top: 4px; padding: 2px 0; font-size: 12px;"
                @click="manualModelEntry = false"
              >
                返回从列表选择
              </button>
            </template>
            <span
              v-if="errors.model"
              style="color: var(--err); font-size: 11px; margin-top: 4px; display: block;"
            >{{ errors.model }}</span>
          </div>
          <div>
            <label
              class="vs-eyebrow"
              style="display: block; margin-bottom: 6px;"
            >温度 (Temp)</label>
            <input
              id="temperature"
              v-model="form.temperature"
              type="text"
              inputmode="decimal"
              class="vs-url"
              style="width: 100%; padding: 8px 12px;"
              placeholder="0.2"
              @blur="validateField('temperature')"
              @input="errors.temperature = ''"
            >
            <span
              v-if="errors.temperature"
              style="color: var(--err); font-size: 11px; margin-top: 4px; display: block;"
            >{{ errors.temperature }}</span>
          </div>
        </div>
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 6px;"
          >模型感知模式</label>
          <select
            id="model_modality"
            v-model="form.model_modality"
            class="vs-url"
            style="width: 100%; padding: 8px 12px; background: var(--ink-2); color: var(--fg); border: 1px solid var(--line); border-radius: 6px;"
          >
            <option value="auto">
              auto (自动识别)
            </option>
            <option value="text">
              text (纯文本)
            </option>
            <option value="vision">
              vision (视觉识图)
            </option>
            <option value="video">
              video (原生音视频)
            </option>
          </select>
          <div style="font-size: 11px; color: var(--fg-muted); margin-top: 4px;">
            {{ modalityBadgeText(form.model, form.model_modality) }}
          </div>
        </div>
      </div>

      <div
        id="sec-asr"
        class="vs-card"
        style="padding: 20px; display: flex; flex-direction: column; gap: 14px;"
      >
        <h3 style="font-size: 14px; font-weight: 600;">
          转写 (ASR)
        </h3>
        <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
          <input
            id="allow_asr"
            v-model="form.allow_asr"
            type="checkbox"
            style="accent-color: var(--accent);"
          >
          <span style="font-size: 13px; color: var(--fg);">允许本地转写 (ASR)</span>
        </label>
        <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
          <input
            id="enable_ocr"
            v-model="form.enable_ocr"
            type="checkbox"
            style="accent-color: var(--accent);"
          >
          <span style="font-size: 13px; color: var(--fg);">图文内容自动提取图片文字 (OCR)</span>
        </label>
        <div style="display: flex; gap: 8px;">
          <button
            id="btn-asr-mode-local"
            type="button"
            :style="segStyle(!isCloud)"
            @click="setAsrMode('local')"
          >
            本地转写
          </button>
          <button
            id="btn-asr-mode-cloud"
            type="button"
            :style="segStyle(isCloud)"
            @click="setAsrMode('cloud')"
          >
            云端 ASR
          </button>
        </div>

        <div
          v-if="!isCloud"
          id="asr-local-fields"
          style="display: flex; flex-direction: column; gap: 12px;"
        >
          <div style="display: flex; gap: 8px;">
            <button
              id="btn-asr-engine-whisper"
              type="button"
              :style="segStyle(asrEngine === 'faster-whisper')"
              @click="setAsrEngine('faster-whisper')"
            >
              Whisper
            </button>
            <button
              id="btn-asr-engine-funasr"
              type="button"
              :style="segStyle(asrEngine === 'funasr')"
              @click="setAsrEngine('funasr')"
            >
              funasr
            </button>
          </div>
          <div style="font-size: 12px; color: var(--fg-muted); line-height: 1.5;">
            <span v-if="asrEngine === 'funasr'">
              当前引擎: funasr。paraformer-zh 直接输出简体中文。
            </span>
            <span v-else>
              当前引擎: Whisper。Whisper 输出繁体，转写结果会自动转为简体。
            </span>
          </div>
          <div
            v-if="asrHardware"
            style="font-size: 12px; padding: 8px 12px; border-radius: 6px; background: var(--ink-2); display: flex; align-items: center; justify-content: space-between;"
          >
            <span style="color: var(--fg-muted);">硬件加速探测:</span>
            <span
              v-if="asrHardware.cuda_available"
              style="color: var(--ok); font-weight: 500;"
            >
              ✓ 已启用 GPU 加速 ({{ asrHardware.cuda_devices[0] || 'NVIDIA CUDA' }})
            </span>
            <span
              v-else
              style="color: var(--fg-muted);"
            >
              CPU 模式 (未检测到独立 GPU)
            </span>
          </div>
          <div>
            <label
              class="vs-eyebrow"
              style="display: block; margin-bottom: 6px;"
            >ASR 模型</label>
            <select
              id="asr_model"
              v-model="form.asr_model"
              class="vs-url"
              style="width: 100%; padding: 8px 12px; background: var(--ink-2); color: var(--fg);"
            >
              <option
                v-for="option in ASR_BACKENDS[form.asr_backend] || []"
                :key="option.value"
                :value="option.value"
              >
                {{ asrOptionLabel(form.asr_backend, option) }}
              </option>
            </select>
          </div>
          <div>
            <label
              class="vs-eyebrow"
              style="display: block; margin-bottom: 6px;"
            >ASR 语言</label>
            <input
              id="asr_language"
              v-model="form.asr_language"
              type="text"
              class="vs-url"
              style="width: 100%; padding: 8px 12px;"
              placeholder="Chinese"
            >
          </div>
          <div
            v-if="selectedStoreModel"
            class="asr-model-status"
            style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap;"
          >
            <span :style="{ color: modelStatusColor(selectedStoreModel.status) }">
              {{ MODEL_STATUS_LABELS[selectedStoreModel.status] || selectedStoreModel.status }}
            </span>
            <span style="color: var(--fg-muted); font-size: 12px;">
              {{ fmtBytes(selectedStoreModel.installed_bytes) }} / {{ fmtBytes(selectedStoreModel.expected_bytes) }}
            </span>
            <template v-if="selectedStoreModel.status === 'installing'">
              <div style="flex: 1; min-width: 80px; height: 6px; background: var(--ink-2); border-radius: 3px; overflow: hidden;">
                <div
                  :style="{
                    width: (selectedStoreModel.progress || 0) * 100 + '%',
                    height: '100%',
                    background: 'var(--accent)',
                  }"
                />
              </div>
              <span style="color: var(--accent); font-size: 12px;">
                {{ Math.round((selectedStoreModel.progress || 0) * 100) }}%
              </span>
            </template>
            <button
              v-else-if="selectedStoreModel.status === 'installed'"
              style="padding: 4px 10px; font-size: 12px; border: 1px solid var(--err); color: var(--err); background: transparent; border-radius: 6px; cursor: pointer;"
              @click="onRemoveModel(selectedStoreModel.id)"
            >
              删除
            </button>
            <button
              v-else-if="selectedStoreModel.status === 'not_installed'"
              style="padding: 4px 10px; font-size: 12px; border: 1px solid var(--accent); color: var(--accent); background: transparent; border-radius: 6px; cursor: pointer;"
              @click="onInstallModel(selectedStoreModel.id)"
            >
              安装
            </button>
            <button
              v-else
              style="padding: 4px 10px; font-size: 12px; border: 1px solid var(--accent); color: var(--accent); background: transparent; border-radius: 6px; cursor: pointer;"
              @click="onInstallModel(selectedStoreModel.id)"
            >
              重新安装
            </button>
            <span
              v-if="selectedStoreModel.error"
              style="color: var(--err); font-size: 12px;"
            >{{ selectedStoreModel.error }}</span>
          </div>
        </div>

        <div
          v-else
          id="asr-cloud-fields"
          style="display: flex; flex-direction: column; gap: 12px;"
        >
          <div>
            <label
              class="vs-eyebrow"
              style="display: block; margin-bottom: 6px;"
            >云端 ASR 模型</label>
            <input
              id="asr_model"
              v-model="form.asr_model"
              type="text"
              class="vs-url"
              style="width: 100%; padding: 8px 12px;"
              placeholder="whisper-1"
            >
          </div>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
            <div>
              <label
                class="vs-eyebrow"
                style="display: block; margin-bottom: 6px;"
              >云端 ASR API Base</label>
              <input
                id="asr_api_base"
                v-model="form.asr_api_base"
                type="text"
                class="vs-url"
                style="width: 100%; padding: 8px 12px;"
                placeholder="https://api.openai.com/v1"
              >
            </div>
            <div>
              <label
                class="vs-eyebrow"
                style="display: block; margin-bottom: 6px;"
              >云端 ASR API Key</label>
              <div style="display: flex; align-items: center; gap: 8px;">
                <input
                  id="asr_api_key"
                  v-model="form.asr_api_key"
                  type="password"
                  class="vs-url"
                  style="flex: 1; padding: 8px 12px;"
                  placeholder="保存在浏览器本地"
                >
                <span
                  v-if="form.asr_api_key"
                  style="font-size: 11px; color: var(--accent); white-space: nowrap;"
                >✓ 已配置</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div
        id="sec-models"
        class="vs-card"
        style="padding: 20px; display: flex; flex-direction: column; gap: 14px;"
      >
        <h3 style="font-size: 14px; font-weight: 600;">
          模型管理
        </h3>
        <p style="font-size: 12px; color: var(--fg-muted); margin: 0;">
          本地 ASR 模型存放在 <code style="font-size: 12px;">{{ storeDir || '…' }}</code>。
          首次转写时自动下载，也可在此或命令行 <code style="font-size: 12px;">vidsight models install --all</code> 预先安装。
        </p>
        <div style="display: flex; flex-direction: column; gap: 8px;">
          <div
            v-for="m in storeModels"
            :key="m.id"
            style="display: grid; grid-template-columns: 1fr 120px 110px 150px; align-items: center; gap: 10px; padding: 8px 12px; background: var(--ink-2); border-radius: 8px; font-size: 13px;"
          >
            <span style="color: var(--fg);">{{ m.id }}</span>
            <span style="color: var(--fg-muted);">{{ m.backend }}</span>
            <span style="color: var(--fg-muted);">{{ fmtBytes(m.installed_bytes) }}</span>
            <span style="display: flex; justify-content: flex-end; align-items: center; gap: 8px;">
              <span
                v-if="m.status === 'installing'"
                style="color: var(--accent); font-size: 12px; white-space: nowrap;"
              >
                安装中 {{ Math.round((m.progress || 0) * 100) }}%
              </span>
              <span
                v-else
                :style="{ color: modelStatusColor(m.status) }"
                style="font-size: 12px; white-space: nowrap;"
              >
                {{ MODEL_STATUS_LABELS[m.status] || m.status }}
              </span>
              <button
                v-if="m.status === 'installed'"
                style="padding: 4px 10px; font-size: 12px; border: 1px solid var(--err); color: var(--err); background: transparent; border-radius: 6px; cursor: pointer;"
                @click="onRemoveModel(m.id)"
              >删除</button>
              <button
                v-else-if="m.status !== 'installing'"
                style="padding: 4px 10px; font-size: 12px; border: 1px solid var(--accent); color: var(--accent); background: transparent; border-radius: 6px; cursor: pointer;"
                @click="onInstallModel(m.id)"
              >安装</button>
            </span>
          </div>
        </div>
        <span style="font-size: 12px; color: var(--fg-muted);">合计: {{ fmtBytes(storeTotalBytes) }}</span>
      </div>

      <div
        id="sec-summary"
        class="vs-card"
        style="padding: 20px; display: flex; flex-direction: column; gap: 14px;"
      >
        <h3 style="font-size: 14px; font-weight: 600;">
          总结偏好
        </h3>
        <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
          <input
            id="use_llm"
            v-model="form.use_llm"
            type="checkbox"
            style="accent-color: var(--accent);"
          >
          <span style="font-size: 13px; color: var(--fg);">启用 LLM 智能总结</span>
        </label>
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px; align-items: end;">
          <div>
            <label
              class="vs-eyebrow"
              style="display: block; margin-bottom: 6px;"
            >要点条数（0 = 自动 5-10 条）</label>
            <input
              id="key_point_count"
              v-model="form.key_point_count"
              type="number"
              min="0"
              step="1"
              class="vs-url"
              style="width: 100%; padding: 8px 12px;"
              placeholder="0"
            >
          </div>
          <label style="display: flex; align-items: center; gap: 10px; cursor: pointer; padding-bottom: 8px;">
            <input
              id="show_emoji"
              v-model="form.show_emoji"
              type="checkbox"
              style="accent-color: var(--accent);"
            >
            <span style="font-size: 13px; color: var(--fg);">要点中加入 emoji</span>
          </label>
        </div>
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 6px;"
          >自定义总结要求 (可选)</label>
          <textarea
            id="custom_prompt"
            v-model="form.custom_prompt"
            class="vs-url"
            rows="3"
            style="width: 100%; padding: 8px 12px; resize: vertical; font-size: 12px;"
            placeholder="例如: 突出技术架构细节，使用 Markdown 表格..."
          />
        </div>
      </div>

      <div
        id="sec-cookies"
        class="vs-card"
        style="padding: 20px; display: flex; flex-direction: column; gap: 14px;"
      >
        <h3 style="font-size: 14px; font-weight: 600;">
          平台 Cookie
        </h3>
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 6px;"
          >知乎 Cookie（仅知乎平台使用，可选）</label>
          <textarea
            id="zhihu_cookies"
            v-model="form.zhihu_cookies"
            class="vs-url"
            rows="4"
            style="width: 100%; padding: 8px 12px; resize: vertical; font-family: monospace; font-size: 12px;"
            placeholder="仅解析知乎专栏/收藏夹时使用。粘贴 z_c0=... 或浏览器导出的 Cookie 串"
          />
        </div>
      </div>

      <div
        id="sec-sync"
        class="vs-card"
        style="padding: 20px; display: flex; flex-direction: column; gap: 14px;"
      >
        <h3 style="font-size: 14px; font-weight: 600;">
          归档与同步
        </h3>
        <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
          <input
            id="allow_archive"
            v-model="form.allow_archive"
            type="checkbox"
            style="accent-color: var(--accent);"
          >
          <span style="font-size: 13px; font-weight: 600; color: var(--accent);">开启原始数据归档 (视频/图片/弹幕)</span>
        </label>
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 4px;"
          >Notion API Key</label>
          <div style="display: flex; align-items: center; gap: 8px;">
            <input
              id="notion_api_key"
              v-model="form.notion_api_key"
              type="password"
              class="vs-url"
              style="flex: 1; padding: 6px 10px;"
              placeholder="secret_..."
            >
            <span
              v-if="form.notion_api_key"
              style="font-size: 11px; color: var(--accent); white-space: nowrap;"
            >✓ 已配置</span>
          </div>
        </div>
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 4px;"
          >Notion Database/Page ID</label>
          <input
            id="notion_parent_id"
            v-model="form.notion_parent_id"
            type="text"
            class="vs-url"
            style="width: 100%; padding: 6px 10px;"
            placeholder="输入 32 位 Notion ID"
          >
        </div>
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 4px;"
          >Obsidian Vault 路径</label>
          <input
            id="obsidian_vault_path"
            v-model="form.obsidian_vault_path"
            type="text"
            class="vs-url"
            style="width: 100%; padding: 6px 10px;"
            placeholder="例如: /Users/username/Obsidian/Vault"
          >
        </div>
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 4px;"
          >飞书 App ID</label>
          <div style="display: flex; align-items: center; gap: 8px;">
            <input
              id="feishu_app_id"
              v-model="form.feishu_app_id"
              type="password"
              class="vs-url"
              style="flex: 1; padding: 6px 10px;"
              placeholder="cli_..."
            >
            <span
              v-if="form.feishu_app_id"
              style="font-size: 11px; color: var(--accent); white-space: nowrap;"
            >✓ 已配置</span>
          </div>
        </div>
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 4px;"
          >飞书 App Secret</label>
          <div style="display: flex; align-items: center; gap: 8px;">
            <input
              id="feishu_app_secret"
              v-model="form.feishu_app_secret"
              type="password"
              class="vs-url"
              style="flex: 1; padding: 6px 10px;"
              placeholder="App 密钥"
            >
            <span
              v-if="form.feishu_app_secret"
              style="font-size: 11px; color: var(--accent); white-space: nowrap;"
            >✓ 已配置</span>
          </div>
        </div>
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 4px;"
          >飞书 文件夹 Token (可选)</label>
          <input
            id="feishu_folder_token"
            v-model="form.feishu_folder_token"
            type="text"
            class="vs-url"
            style="width: 100%; padding: 6px 10px;"
            placeholder="新建文档所在的文件夹 Token"
          >
        </div>
        <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
          <input
            id="sync_on_complete"
            v-model="form.sync_on_complete"
            type="checkbox"
            style="accent-color: var(--accent);"
          >
          <span style="font-size: 13px; color: var(--accent); font-weight: 600;">解析完成后自动同步笔记</span>
        </label>
      </div>

      <!-- 底部固定保存栏 -->
      <div style="position: sticky; bottom: 0; padding: 12px 0; background: var(--ink-1); border-top: 1px solid var(--line);">
        <button
          id="btn-settings-save"
          class="vs-btn primary"
          style="width: 100%; justify-content: center;"
          @click="onSaveAll"
        >
          保存配置
        </button>
      </div>
    </div>
  </div>
</template>
