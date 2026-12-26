<script setup>
import { onBeforeUnmount, onMounted, ref, shallowRef } from "vue";
import { fetchJson, getAnalysisConfig } from "../lib/api.js";
import { readTranscriptStream } from "../lib/transcript.js";
import { openUrl } from "../lib/ui.js";

const props = defineProps({ input: { type: [String, File], required: true } });
const local = props.input instanceof File;
const emit = defineEmits(["close", "saved"]);
const dialog = ref(null);
const text = shallowRef(null);
const progress = ref("正在读取原链接…");
const error = ref("");
const saving = ref(false);
const controller = new AbortController();
let preview;

function discard() {
  if (saving.value) return;
  controller.abort();
  dialog.value.close();
  emit("close");
}

async function analyze() {
  error.value = "";
  progress.value = local ? "正在读取本地文件…" : "正在读取原链接…";
  const { signal } = controller;
  try {
    // Never send note-service credentials or persistent-storage settings.
    const config = getAnalysisConfig();
    const body = { url: local ? props.input.name : props.input };
    for (const field of ["api_base", "api_key", "model", "model_modality", "temperature", "custom_prompt",
      "key_point_count", "show_emoji", "use_llm", "allow_asr", "enable_ocr", "asr_model", "asr_language",
      "asr_backend", "asr_api_base", "asr_api_key", "zhihu_cookies"]) body[field] = config[field];
    const form = local ? new FormData() : null;
    if (form) {
      delete body.zhihu_cookies;
      form.append("file", props.input);
      form.append("config", JSON.stringify(body));
    }
    const response = await fetch(local ? "/api/preview/local" : "/api/preview", {
      method: "POST", headers: form ? {} : { "Content-Type": "application/json" },
      body: form || JSON.stringify(body), signal,
    });
    if (response.status === 413) throw new Error("文件超过上传大小限制");
    if (!response.ok) throw new Error(`无法开始速览（HTTP ${response.status}），请检查输入和模型配置`);
    await readTranscriptStream(response, event => {
      if (event.error) throw new Error(event.error);
      if (event.msg) progress.value = event.msg;
      if (event.done && event.preview) {
        preview = event.preview;
        text.value = JSON.parse(preview.snapshot).payload;
      }
    }, signal);
    if (!text.value) throw new Error("速览中断，未收到完整结果");
  } catch (e) {
    if (!signal.aborted) error.value = e.message;
  }
}

async function save() {
  if (saving.value || !text.value) return;
  saving.value = true;
  error.value = "";
  try {
    const result = await fetchJson("/api/preview/save", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(preview), signal: controller.signal,
    }, "保存失败，速览内容仍在当前窗口");
    if (!controller.signal.aborted) emit("saved", result);
  } catch (e) {
    if (!controller.signal.aborted) error.value = e.message;
  } finally {
    saving.value = false;
  }
}

onMounted(() => {
  dialog.value.showModal();
  analyze();
});
onBeforeUnmount(() => controller.abort());
</script>

<template>
  <dialog
    ref="dialog"
    class="vs-notebook preview"
    aria-labelledby="preview-title"
    @cancel.prevent="discard"
  >
    <header>
      <h2 id="preview-title">
        临时速览
      </h2>
      <button
        class="vs-btn sm ghost"
        :disabled="saving"
        @click="discard"
      >
        {{ text ? '关闭并丢弃' : error ? '关闭' : '取消速览' }}
      </button>
    </header>
    <div class="notebook-body">
      <template v-if="text">
        <p>{{ text.summary.mode === 'llm' ? 'AI 总结' : '本地抽取摘要' }} · 尚未入库</p>
        <h3>{{ text.video.title }}</h3>
        <p
          v-if="text.summary.truncated_input"
          class="partial"
        >
          摘要仅覆盖部分原文。
        </p>
        <p class="overview">
          {{ text.summary.overview }}
        </p>
        <ul v-if="text.summary.key_points?.length">
          <li
            v-for="(point, i) in text.summary.key_points"
            :key="i"
          >
            {{ point }}
          </li>
        </ul>
        <details v-if="text.transcript.plain_text">
          <summary>查看原文 · {{ text.transcript.plain_text.length.toLocaleString() }} 字符</summary>
          <p class="original">
            {{ text.transcript.plain_text }}
          </p>
        </details>
      </template>
      <p
        v-else-if="!error"
        role="status"
      >
        {{ progress }}
      </p>
      <p
        v-if="error"
        role="alert"
      >
        {{ error }}
      </p>
    </div>
    <footer>
      <small>{{ text ? '只存分析结果，不保留媒体，不覆盖旧记录。' : '不写内容库或任务历史，不自动同步。按设置使用模型与转写服务。' }}</small>
      <button
        v-if="!local"
        class="vs-btn ghost sm"
        @click="openUrl(input)"
      >
        打开原网页
      </button>
      <button
        v-if="text"
        class="vs-btn primary"
        :disabled="saving"
        @click="save"
      >
        {{ saving ? '保存中…' : '保存到内容库' }}
      </button>
      <button
        v-else-if="error"
        class="vs-btn"
        @click="analyze"
      >
        重试速览
      </button>
    </footer>
  </dialog>
</template>

<style scoped>
.preview h3 { line-height: 1.4; font-size: 20px; }
.preview .overview, .preview .original { white-space: pre-wrap; color: var(--fg); }
.preview .partial { color: var(--warn); }
.preview .overview { margin: 14px 0; }
.preview ul { padding-left: 20px; margin-bottom: 16px; }
.preview li { margin-bottom: 6px; }
.preview li::marker { color: var(--accent-hi); }
.preview details { border-top: 1px solid var(--line); padding-top: 12px; }
.preview summary { cursor: pointer; color: var(--accent-hi); }
.preview button { flex-shrink: 0; }
</style>
