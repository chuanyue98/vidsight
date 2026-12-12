<script setup>
import { computed, ref, watch } from "vue";
import { fmtBytes, MODEL_STATUS_LABELS, modelStatusColor, useLocalModels } from "../composables/useLocalModels.js";

const props = defineProps({
  active: Boolean,
  asrHardware: { type: Object, default: null },
});
const model = defineModel("model", { type: String, required: true });
const backend = defineModel("backend", { type: String, required: true });
const apiBase = defineModel("apiBase", { type: String, required: true });
const apiKey = defineModel("apiKey", { type: String, required: true });
const language = defineModel("language", { type: String, required: true });
const allowAsr = defineModel("allowAsr", { type: Boolean, required: true });
const enableOcr = defineModel("enableOcr", { type: Boolean, required: true });
const { storeModels, storeTotalBytes, storeDir, onInstallModel, onRemoveModel } =
  useLocalModels(() => props.active);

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

const lastLocalAsrBackend = ref(
  backend.value && backend.value !== "cloud" ? backend.value : "faster-whisper"
);

const isCloud = computed(() => backend.value === "cloud");
const asrEngine = computed(() => (backend.value === "funasr" ? "funasr" : "faster-whisper"));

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
    if (!isCloud.value) lastLocalAsrBackend.value = backend.value;
    backend.value = "cloud";
  } else {
    backend.value = lastLocalAsrBackend.value;
  }
}

function setAsrEngine(engine) {
  if (engine !== backend.value) {
    lastLocalAsrBackend.value = engine;
    backend.value = engine;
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
  const id = storeModelIdFor(backend.value, model.value);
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

watch(
  backend,
  (backend) => {
    if (backend === "cloud") {
      // Cloud model id is free text (provider-dependent); only replace it if it's
      // a leftover local preset, not a value the user typed for the cloud provider.
      if (!model.value || KNOWN_LOCAL_ASR_MODELS.has(model.value)) {
        model.value = ASR_BACKEND_DEFAULTS.cloud;
      }
      return;
    }
    const allowed = (ASR_BACKENDS[backend] || []).map((o) => o.value);
    if (!allowed.includes(model.value)) {
      model.value = ASR_BACKEND_DEFAULTS[backend] || allowed[0] || "";
    }
  },
  // 等父组件完成本次渲染，再把对应引擎的默认模型写回表单。
  { immediate: true, flush: "post" }
);
</script>

<template>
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
        v-model="allowAsr"
        type="checkbox"
        style="accent-color: var(--accent);"
      >
      <span style="font-size: 13px; color: var(--fg);">允许本地转写 (ASR)</span>
    </label>
    <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
      <input
        id="enable_ocr"
        v-model="enableOcr"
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
          v-model="model"
          class="vs-url"
          style="width: 100%; padding: 8px 12px; background: var(--ink-2); color: var(--fg);"
        >
          <option
            v-for="option in ASR_BACKENDS[backend] || []"
            :key="option.value"
            :value="option.value"
          >
            {{ asrOptionLabel(backend, option) }}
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
          v-model="language"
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
          v-model="model"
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
            v-model="apiBase"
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
              v-model="apiKey"
              type="password"
              class="vs-url"
              style="flex: 1; padding: 8px 12px;"
              placeholder="保存在浏览器本地"
            >
            <span
              v-if="apiKey"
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
</template>
