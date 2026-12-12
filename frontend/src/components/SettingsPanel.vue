<script setup>
import { reactive, ref, watch, onMounted, onBeforeUnmount, nextTick } from "vue";
import { useAppStore } from "../stores/app.js";
import { notify } from "../lib/ui.js";
import { CONFIG_FIELDS } from "../lib/analysisConfigSchema.js";
import { PROVIDER_FIELDS, getConfigBool, getServerConfig } from "../lib/api.js";
import { modalityBadgeText } from "../lib/modelCapabilities.js";
import { useProviderSettings } from "../composables/useProviderSettings.js";
import AsrSettings from "./AsrSettings.vue";
import BackupPanel from "./BackupPanel.vue";
import PlatformSupport from "./PlatformSupport.vue";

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
  { id: "sec-platforms", label: "平台支持" },
  { id: "sec-cookies", label: "平台 Cookie" },
  { id: "sec-sync", label: "归档与同步" },
  { id: "sec-backup", label: "备份与恢复" },
];

const form = reactive({ ...FIELD_DEFAULTS });
let restoringForm = false;
async function restoreForm(applyValues) {
  restoringForm = true;
  try {
    applyValues();
    // 等所有表单监听器（包括 ASR 默认模型回写）执行完，再恢复改动跟踪。
    await nextTick();
  } finally {
    restoringForm = false;
  }
}

const {
  errors, validateField, testing, onTestConnection,
  fetchingModels, modelOptions, manualModelEntry, onModelSelectChange, onFetchModels,
  providers, activeProviderId, onSwitchProvider, onAddProvider, onDeleteProvider,
  loadProviders, saveActiveProvider,
} = useProviderSettings(form, restoreForm);

const activeSection = ref(SECTIONS[0].id);
const contentRef = ref(null);
let observer = null;

const asrHardware = ref(null);
async function fetchServerInfo() {
  try {
    const cfg = await getServerConfig();
    store.sandbox = cfg?.sandbox === true;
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

watch(form, () => {
  if (!restoringForm) store.settingsDirty = true;
}, { deep: true });

function onBeforeUnload(e) {
  if (store.settingsDirty) {
    e.preventDefault();
    e.returnValue = "";
  }
}
onMounted(() => window.addEventListener("beforeunload", onBeforeUnload));
onBeforeUnmount(() => window.removeEventListener("beforeunload", onBeforeUnload));

async function load() {
  await restoreForm(() => {
    for (const k of Object.keys(FIELD_DEFAULTS)) {
      if (PROVIDER_FIELDS.includes(k)) continue;
      form[k] = CHECKBOX_KEYS.includes(k)
        ? getConfigBool(k, FIELD_DEFAULTS[k])
        : localStorage.getItem(k) || FIELD_DEFAULTS[k];
    }
    loadProviders();
  });
  store.settingsDirty = false;
}

watch(() => props.active, (active) => {
  if (!active) return;
  load();
  fetchServerInfo();
}, { immediate: true });

function onSaveAll() {
  saveActiveProvider();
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
onBeforeUnmount(() => observer?.disconnect());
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

      <AsrSettings
        v-model:model="form.asr_model"
        v-model:backend="form.asr_backend"
        v-model:api-base="form.asr_api_base"
        v-model:api-key="form.asr_api_key"
        v-model:language="form.asr_language"
        v-model:allow-asr="form.allow_asr"
        v-model:enable-ocr="form.enable_ocr"
        :active="props.active"
        :asr-hardware="asrHardware"
      />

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

      <PlatformSupport
        id="sec-platforms"
        :active="props.active"
      />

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

      <BackupPanel @restored="store.refreshLibrary(); store.loadLibrary()" />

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
