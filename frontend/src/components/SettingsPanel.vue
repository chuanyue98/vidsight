<template>
  <div class="settings-panel">
    <section id="sec-appearance" v-show="activeSection === 'sec-appearance'">
      <h3>界面外观</h3>

      <div class="form-group">
        <label class="switch">
          <input type="checkbox" v-model="theme" @change="onThemeChange" />
          <span class="slider round"></span>
        </label>
        <span>深色主题</span>
      </div>
    </section>

    <section id="sec-llm" v-show="activeSection === 'sec-llm'">
      <h3>模型服务</h3>

      <div class="form-group">
        <label>API 地址</label>
        <input type="text" v-model="form.api_base" placeholder="https://api.openai.com/v1" />
      </div>

      <div class="form-group">
        <label>API 密钥</label>
        <input type="password" v-model="form.api_key" placeholder="sk-..." />
      </div>

      <div class="form-group">
        <label>模型名称</label>
        <select v-model="form.model">
          <option value="">请选择模型</option>
          <option v-for="m in availableModels" :key="m" :value="m">{{ m }}</option>
        </select>
      </div>

      <div class="form-group">
        <label>温度</label>
        <input type="range" min="0" max="2" step="0.1" v-model="form.temperature" />
        <span>{{ form.temperature }}</span>
      </div>

      <button class="btn-primary" @click="onFetchModels" :disabled="fetchingModels">
        {{ fetchingModels ? '获取中...' : '获取模型' }}
      </button>
    </section>

    <section id="sec-asr" v-show="activeSection === 'sec-asr'">
      <h3>转写 (ASR)</h3>

      <div class="form-group">
        <label>设备</label>
        <select v-model="form.asr_device">
          <option :value="'cpu'" selected>CPU</option>
          <option value="cuda">CUDA</option>
        </select>
      </div>

      <div class="form-group">
        <label>计算类型</label>
        <select v-model="form.asr_compute_type">
          <option value="int8">int8</option>
          <option value="int16">int16</option>
        </select>
      </div>
    </section>

    <section id="sec-summary" v-show="activeSection === 'sec-summary'">
      <h3>总结偏好</h3>

      <div class="form-group">
        <label class="switch">
          <input type="checkbox" v-model="form.enable_llm_summary" />
          <span class="slider round"></span>
        </label>
        <span>启用 LLM 总结</span>
      </div>

      <div class="form-group">
        <label>要点数量 (0 表示自动)</label>
        <input type="number" v-model="form.key_point_count" min="0" />
      </div>

      <div class="form-group">
        <label class="switch">
          <input type="checkbox" v-model="form.enable_emoji" />
          <span class="slider round"></span>
        </label>
        <span>添加 Emoji</span>
      </div>

      <div class="form-group">
        <label>自定义总结要求</label>
        <textarea v-model="form.custom_summary_instruction" placeholder="请输入自定义总结要求..." rows="3"></textarea>
      </div>
    </section>

    <section id="sec-cookies" v-show="activeSection === 'sec-cookies'">
      <h3>平台 Cookie</h3>

      <div class="form-group">
        <label>Cookie 数据 (Netscape 格式或 name=value; 分号分隔)</label>
        <textarea v-model="form.cookie_text" placeholder="key1=value1; key2=value2" rows="4" @input="saveCookies"></textarea>
      </div>

      <div class="form-group">
        <label>Cookie 文件 (可选)</label>
        <input type="file" @change="onCookieFileUpload" accept=".txt" />
      </div>

      <div class="form-group">
        <label>Cookie 预览</label>
        <div class="cookie-preview">
          <div v-for="(value, key) in parsedCookies" :key="key" class="cookie-item">
            <span class="cookie-key">{{ key }}</span>
            <span class="cookie-value">{{ value }}</span>
          </div>
        </div>
      </div>
    </section>

    <section id="sec-sync" v-show="activeSection === 'sec-sync'">
      <h3>归档与同步</h3>

      <div class="form-group">
        <label class="switch">
          <input type="checkbox" v-model="form.enable_archiving" />
          <span class="slider round"></span>
        </label>
        <span>启用归档</span>
      </div>

      <div class="form-group">
        <label>Notion API 密钥</label>
        <input type="password" v-model="form.notion_api_key" placeholder="Secret key..." />
      </div>

      <div class="form-group">
        <label>Notion 数据库 ID</label>
        <input type="text" v-model="form.notion_database_id" placeholder="Database ID..." />
      </div>

      <div class="form-group">
        <label>Obsidian 存储路径</label>
        <input type="text" v-model="form.obsidian_path" placeholder="/path/to/obsidian" />
      </div>

      <div class="form-group">
        <label>飞书 应用凭证 ID</label>
        <input type="text" v-model="form.feishu_app_id" placeholder="App ID..." />
      </div>

      <div class="form-group">
        <label>飞书 应用秘钥</label>
        <input type="password" v-model="form.feishu_app_secret" placeholder="App Secret..." />
      </div>

      <div class="form-group">
        <label class="switch">
          <input type="checkbox" v-model="form.sync_on_completion" />
          <span class="slider round"></span>
        </label>
        <span>完成时自动同步</span>
      </div>
    </section>
  </div>
</template>

<script setup>
import { reactive, ref, watch, onMounted, onBeforeUnmount } from "vue";
import { useAppStore } from "../stores/app.js";
import { notify } from "../lib/ui.js";
import { CONFIG_FIELDS } from "../lib/analysisConfigSchema.js";
import { listAvailableModels, getProviders, getActiveProvider, setActiveProvider, saveProvider, deleteProvider, PROVIDER_FIELDS, DEFAULT_CONFIG, getConfigBool } from "../lib/api.js";

const store = useAppStore();

const theme = ref(localStorage.getItem("vidsight_theme") || "dark");

function onThemeChange() {
  localStorage.setItem("vidsight_theme", theme.value);
  document.body.classList.toggle("theme-light", theme.value === "light");
}

const props = defineProps({
  active: { type: Boolean, default: false }, });

const FIELD_DEFAULTS = Object.fromEntries(
  CONFIG_FIELDS.map((f) => [f.key, f.type === "bool" ? f.default : ""])
);
FIELD_DEFAULTS.key_point_count = "0";
const CHECKBOX_KEYS = CONFIG_FIELDS.filter((f) => f.type === "bool").map((f) => f.key);

const SECTIONS = [
  { id: "sec-appearance", label: "界面外观" },
  { id: "sec-llm", label: "模型服务" },
  { id: "sec-asr", label: "转写 (ASR)" },
  { id: "sec-summary", label: "总结偏好" },
  { id: "sec-cookies", label: "平台 Cookie" },
  { id: "sec-sync", label: "归档与同步" },
];

const form = reactive({ ...FIELD_DEFAULTS });
const suppressDirty = ref(false);
const activeSection = ref(SECTIONS[0].id);
const contentRef = ref(null);
let observer = null;

watch(form, () => {
  if (!suppressDirty.value) store.settingsDirty = true;
}, { deep: true, flush: 'sync' });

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
const providers = ref([]);
const activeProviderId = ref("");

async function onFetchModels() {
  fetchingModels.value = true;
  try {
    const res = await listAvailableModels(form.api_base, form.api_key);
    availableModels.value = res.models;
    notify(`已获取 ${res.models.length} 个可用模型`, "success");
  } catch (err) {
    notify(err.message, "error");
  } finally {
    fetchingModels.value = false;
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
  }
}

function onSwitchProvider() {
  const provider = providers.value.find((p) => p.id === activeProviderId.value);
  if (provider) {
    setActiveProvider(provider.id);
    form.api_base = provider.api_base || "";
    form.api_key = provider.api_key || "";
    form.model = provider.model || "";
    form.temperature = String(provider.temperature ?? "");
    store.settingsDirty = true;
  }
}
</script>

<style scoped>
.settings-panel {
  max-height: 70vh;
  overflow-y: auto;
  padding: 20px;
}

section {
  margin-bottom: 30px;
  padding: 20px;
  background: var(--bg-color);
  border-radius: 8px;
}

h3 {
  margin-top: 0;
  margin-bottom: 20px;
  color: var(--text-color);
}

.form-group {
  margin-bottom: 15px;
  display: flex;
  align-items: center;
}

.form-group label {
  min-width: 100px;
  margin-right: 10px;
}

.form-group input[type="text"],
.form-group input[type="password"],
.form-group select,
.form-group textarea {
  flex: 1;
  padding: 8px;
  border: 1px solid var(--border-color);
  border-radius: 4px;
}

.switch {
  position: relative;
  display: inline-block;
  width: 50px;
  height: 24px;
  margin: 0 10px;
}

.switch input {
  opacity: 0;
  width: 0;
  height: 0;
}

.slider {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background-color: #ccc;
  transition: .4s;
  border-radius: 24px;
}

.slider:before {
  position: absolute;
  content: "";
  height: 16px;
  width: 16px;
  left: 4px;
  bottom: 4px;
  background-color: white;
  transition: .4s;
  border-radius: 50%;
}

input:checked + .slider {
  background-color: #2196F3;
}

input:checked + .slider:before {
  transform: translateX(26px);
}

.btn-primary {
  padding: 10px 20px;
  background-color: #2196F3;
  color: white;
 ões border: none;
  border-radius: 4px;
  cursor: pointer;
}

.btn-primary:hover {
  background-color: #1976D2;
}

.btn-primary:disabled {
  background-color: #ccc;
  cursor: not-allowed;
}

.cookie-preview {
  max-height: 200px;
  overflow-y: auto;
  padding: 10px;
  background-color: var(--bg-light);
  border-radius: 4px;
}

.cookie-item {
  display: flex;
  align-items: center;
  margin-bottom: 5px;
}

.cookie-key {
  font-weight: bold;
  margin-right: 10px;
  min-width: 100px;
}
</style>
