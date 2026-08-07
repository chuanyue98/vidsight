<script setup>
import { ref, computed } from "vue";
import { fetchTranscriptExtract, getConfigBool } from "../lib/api.js";
import { readTranscriptStream } from "../lib/transcript.js";
import { copyToClipboard, notify } from "../lib/ui.js";

const URL_PATTERN = /https?:\/\/[^\s"'<>]+/i;
const TRAILING_PUNCT = /[。）、！!？?，,；;：:」』「『~～…\s\u4e00-\u9fff\uff00-\uffef]+$/;
function firstUrlIn(text) {
  const m = (text || "").trim().match(URL_PATTERN);
  return m ? m[0].replace(TRAILING_PUNCT, "") : null;
}

const url = ref("");
const urlError = ref("");
const running = ref(false);
const done = ref(false);
const title = ref("");
const source = ref("");
const rawText = ref("");
const timestampedText = ref("");
const srt = ref("");
const withTimestamps = ref(false);
const progressMsg = ref("");
const asrProgress = ref(0);
const allowAsr = ref(getConfigBool("allow_asr", true));

// 用户在 textarea 里手动改过的内容；为空字符串表示未改动，此时回退到
// 按时间戳开关选中的 base 文本。这样切换时间戳能实时更新显示，
// 而用户一旦编辑，编辑内容优先。
const editing = ref("");

const displayText = computed({
  get: () =>
    editing.value !== ""
      ? editing.value
      : withTimestamps.value ? timestampedText.value : rawText.value,
  set: (val) => {
    editing.value = val;
  },
});

function validate() {
  const f = firstUrlIn(url.value);
  if (!f) { urlError.value = "链接格式不正确"; return null; }
  urlError.value = "";
  return f;
}

async function onExtract() {
  const clean = validate();
  if (!clean) return;
  running.value = true;
  done.value = false;
  title.value = "";
  source.value = "";
  rawText.value = "";
  timestampedText.value = "";
  srt.value = "";
  editing.value = "";
  progressMsg.value = "";
  asrProgress.value = 0;
  try {
    const resp = await fetchTranscriptExtract(
      { url: clean, allow_asr: allowAsr.value },
      undefined,
    );
    await readTranscriptStream(resp, (ev) => {
      if (ev.error) throw new Error(ev.error);
      if (ev.step === 2) {
        rawText.value = ev.text || "";
        timestampedText.value = ev.timestamped_text || "";
        srt.value = ev.srt || "";
        source.value = ev.source || "";
        title.value = ev.title || "";
        editing.value = "";
        done.value = true;
      } else if (typeof ev.asr_progress === "number") {
        asrProgress.value = Math.round(ev.asr_progress * 100);
        progressMsg.value = ev.msg || `ASR 转写中... ${asrProgress.value}%`;
      } else if (ev.msg) {
        progressMsg.value = ev.msg;
      }
    });
  } catch (err) {
    notify(err.message || "提取失败", "error");
  } finally {
    running.value = false;
  }
}

function onCopy() {
  copyToClipboard(displayText.value);
}
function download(fileName, content, mime) {
  const blob = new Blob([content], { type: mime });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(a.href);
}
function onDownloadTxt() {
  download(`${title.value || "transcript"}.txt`, displayText.value, "text/plain;charset=utf-8");
}
function onDownloadSrt() {
  if (srt.value) download(`${title.value || "transcript"}.srt`, srt.value, "application/x-subrip");
}
</script>

<template>
  <section class="vs-screen transcript-panel">
    <div class="vs-screen-head">
      <h1>提取视频文案</h1>
      <p class="vs-sub">粘贴链接，直接抓取字幕/正文/转写文本；不保存到内容库、不做智能总结。</p>
    </div>

    <div class="vs-card">
      <div class="url-row">
        <input
          v-model="url"
          class="vs-url"
          type="text"
          placeholder="粘贴视频 / 图文链接，例如 https://www.bilibili.com/video/BV... 或分享文案"
          @keydown.enter="onExtract"
        />
        <button class="vs-btn primary" type="button" :disabled="running" @click="onExtract">
          {{ running ? "提取中…" : "提取文案" }}
        </button>
      </div>
      <p v-if="urlError" class="vs-error">{{ urlError }}</p>
      <label class="vs-opt">
        <input v-model="allowAsr" type="checkbox" />
        没有字幕时自动语音转写 (ASR)
      </label>
    </div>

    <div v-if="running" class="vs-card">
      <div class="vs-progress">{{ progressMsg }}</div>
      <div v-if="asrProgress > 0" class="vs-bar">
        <div class="vs-bar-inner" :style="{ width: `${asrProgress}%` }"></div>
      </div>
    </div>

    <div v-if="done" class="vs-card result">
      <div class="result-head">
        <div>
          <h2>{{ title }}</h2>
          <span class="vs-mono vs-sub">来源: {{ source }}</span>
        </div>
        <div class="actions">
          <label class="vs-opt">
            <input v-model="withTimestamps" type="checkbox" /> 显示时间戳
          </label>
          <button class="vs-btn ghost" type="button" @click="onCopy">复制</button>
          <button class="vs-btn ghost" type="button" @click="onDownloadTxt">下载 .txt</button>
          <button v-if="withTimestamps" class="vs-btn ghost" type="button" @click="onDownloadSrt">下载 .srt</button>
        </div>
      </div>
      <textarea v-model="displayText" class="vs-transcript-textarea" rows="12"></textarea>
    </div>
  </section>
</template>

<style scoped>
.transcript-panel {
  flex-direction: column;
  padding: 32px;
  gap: 16px;
  overflow-y: auto;
}
.vs-screen-head {
  margin-bottom: 8px;
}
.vs-screen-head h1 {
  font-family: var(--font-display);
  font-size: 28px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--fg);
  margin: 0 0 6px;
}
.vs-sub {
  font-size: 13px;
  color: var(--fg-muted);
  line-height: 1.5;
  margin: 0;
}
.vs-card {
  padding: 16px;
}
.vs-card .url-row {
  display: flex;
  gap: 10px;
  align-items: center;
}
.vs-card .vs-url {
  flex: 1;
  min-width: 0;
}
.vs-card .vs-btn.primary {
  flex-shrink: 0;
}
.vs-error {
  color: var(--err);
  font-size: 12px;
  margin: 6px 0 0;
}
.vs-opt {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
  font-size: 12.5px;
  color: var(--fg-3);
  cursor: pointer;
}
.vs-opt input[type="checkbox"] {
  accent-color: var(--accent);
}
.vs-progress {
  font-size: 12.5px;
  color: var(--fg-muted);
  margin-bottom: 8px;
}
.vs-bar {
  height: 6px;
  background: var(--ink-3);
  border-radius: 999px;
  overflow: hidden;
}
.vs-bar-inner {
  height: 100%;
  background: linear-gradient(90deg, var(--accent), var(--accent-hi));
  border-radius: 999px;
  transition: width 300ms var(--ease-out);
}
.vs-card.result {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.result-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.result-head h2 {
  font-size: 16px;
  font-weight: 600;
  color: var(--fg);
  margin: 0 0 4px;
}
.result-head .vs-sub {
  font-size: 11px;
}
.result-head .actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  flex-wrap: wrap;
}
.result-head .actions .vs-opt {
  margin-top: 0;
  font-size: 11.5px;
  white-space: nowrap;
}
.vs-transcript-textarea {
  width: 100%;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--ink-1);
  color: var(--fg);
  font-family: var(--font-mono);
  font-size: 13px;
  line-height: 1.65;
  resize: vertical;
  outline: none;
  transition: border-color 120ms var(--ease-out);
}
.vs-transcript-textarea:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-glow);
}
.vs-transcript-textarea::placeholder {
  color: var(--fg-subtle);
}
</style>