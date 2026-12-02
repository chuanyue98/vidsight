<script setup>
import { ref, reactive, computed, onUnmounted } from "vue";
import { fetchTranscriptExtract, getAnalysisConfig, getConfigBool, resolvePlaylist } from "../lib/api.js";
import { readTranscriptStream } from "../lib/transcript.js";
import { extractFirstUrl, formatDuration, isCollectionUrl, platformLabel } from "../lib/content.js";
import { copyToClipboard, notify, notifyImageLoadFailed, vLazyImg } from "../lib/ui.js";

const url = ref("");
const urlError = ref("");

// 提取文案的阶段，与后端 extract_transcript 发出的 step 一一对应。
// 有字幕可直接读取时会跳过 1、2 两步，直接落到"整理文本"。
const STEPS = [
  { label: "拉取内容信息", detail: "正在识别平台并读取标题、作者和封面。" },
  { label: "下载媒体", detail: "正在下载音视频文件，用于本地转写。" },
  { label: "语音转写", detail: "正在本地 ASR 转写，长视频需要较久。" },
  { label: "整理文本", detail: "正在生成纯文本、带时间戳文本和 SRT。" },
];

// 单个输入框，按链接类型自动识别：视频/图文链接走单条提取，
// 抖音用户主页 / 知乎收藏夹等列表链接走“解析列表 → 勾选 → 批量提取”。
const detectedCollection = computed(() => isCollectionUrl(extractFirstUrl(url.value)));

// ---- 单条提取状态 ----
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
const downloadProgress = ref(0);
const activeStep = ref(0);
const stage = ref("");
const allowAsr = ref(getConfigBool("allow_asr", true));
let singleController = null;
let batchController = null;

// 每一步占进度条的一个等宽区段。下载和转写这两步会持续很久，所以用它们
// 各自的百分比在区段内插值，而不是让进度条在原地不动。
function computePercent(step, fraction) {
  const slice = 100 / STEPS.length;
  const start = step * slice;
  if (typeof fraction !== "number" || fraction <= 0) return Math.round(start);
  return Math.round(Math.min(start + slice * Math.min(1, fraction), 99));
}

const overallPercent = computed(() => {
  if (done.value) return 100;
  const fraction = stage.value === "download"
    ? downloadProgress.value / 100
    : stage.value === "asr" ? asrProgress.value / 100 : 0;
  return computePercent(activeStep.value, fraction);
});

const stepDetail = computed(() => STEPS[activeStep.value]?.detail || "");

// 用户在 textarea 里手动改过的内容；null 表示未改动，此时回退到
// 按时间戳开关选中的 base 文本。这样切换时间戳能实时更新显示，
// 而用户一旦编辑，编辑内容优先。
const editing = ref(null);

const displayText = computed({
  get: () =>
    editing.value !== null
      ? editing.value
      : withTimestamps.value ? timestampedText.value : rawText.value,
  set: (val) => {
    editing.value = val;
  },
});

// ---- 批量提取状态 ----
const batchResolving = ref(false);
const batchItems = ref([]);
const batchPlatform = ref("");
const batchSelected = ref(new Set());
const batchQuery = ref("");
const batchRunning = ref(false);
const batchCancel = ref(false);
const batchProgress = ref("");
const batchResults = ref([]);
const failedImages = reactive(new Set());
function onImgError(itemUrl) {
  failedImages.add(itemUrl);
  notifyImageLoadFailed();
}

const batchFilteredItems = computed(() => {
  const q = batchQuery.value.trim().toLowerCase();
  if (!q) return batchItems.value;
  return batchItems.value.filter((it) => (it.title || "").toLowerCase().includes(q));
});

const batchAllSelected = computed(
  () => batchFilteredItems.value.length > 0
    && batchFilteredItems.value.every((it) => batchSelected.value.has(it.url)),
);

function resetSingle() {
  running.value = false;
  done.value = false;
  title.value = "";
  source.value = "";
  rawText.value = "";
  timestampedText.value = "";
  srt.value = "";
  editing.value = null;
  progressMsg.value = "";
  asrProgress.value = 0;
  downloadProgress.value = 0;
  activeStep.value = 0;
  stage.value = "";
}

function resetBatch() {
  batchResolving.value = false;
  batchItems.value = [];
  batchPlatform.value = "";
  batchSelected.value = new Set();
  batchQuery.value = "";
  batchRunning.value = false;
  batchCancel.value = false;
  batchProgress.value = "";
  batchResults.value = [];
  failedImages.clear(); // 封面失败状态只在当次解析内有效
}

function validate() {
  const f = extractFirstUrl(url.value);
  if (!f) { urlError.value = "链接格式不正确"; return null; }
  urlError.value = "";
  return f;
}

function onSubmit() {
  if (running.value || batchResolving.value || batchRunning.value) return;
  const clean = validate();
  if (!clean) return;
  if (isCollectionUrl(clean)) {
    resolveList(clean);
  } else {
    onExtract(clean);
  }
}

async function onExtract(clean) {
  resetBatch();
  resetSingle();
  singleController?.abort();
  const controller = new AbortController();
  singleController = controller;
  running.value = true;
  try {
    const resp = await fetchTranscriptExtract(
      { url: clean, ...getAnalysisConfig(), allow_asr: allowAsr.value },
      controller.signal,
    );
    await readTranscriptStream(resp, (ev) => {
      if (ev.error) throw new Error(ev.error);
      if (typeof ev.step === "number") activeStep.value = ev.step;
      if (ev.stage) stage.value = ev.stage;
      if (ev.result) {
        rawText.value = ev.text || "";
        timestampedText.value = ev.timestamped_text || "";
        srt.value = ev.srt || "";
        source.value = ev.source || "";
        title.value = ev.title || "";
        editing.value = null;
        done.value = true;
      } else if (typeof ev.download_progress === "number") {
        downloadProgress.value = Math.round(ev.download_progress * 100);
        progressMsg.value = ev.msg || `正在下载媒体... ${downloadProgress.value}%`;
      } else if (typeof ev.asr_progress === "number") {
        asrProgress.value = Math.round(ev.asr_progress * 100);
        progressMsg.value = ev.msg || `语音转写中... ${asrProgress.value}%`;
      } else if (ev.msg) {
        progressMsg.value = ev.msg;
      }
    }, controller.signal);
    if (!done.value) throw new Error("提取连接提前结束，未收到转写结果");
  } catch (err) {
    if (controller.signal.aborted || err?.name === "AbortError") {
      notify("已取消提取", "info");
    } else {
      notify(err.message || "提取失败", "error");
    }
  } finally {
    if (singleController === controller) singleController = null;
    running.value = false;
  }
}

function cancelSingleExtract() {
  singleController?.abort();
}

async function resolveList(clean) {
  resetSingle();
  resetBatch();
  batchResolving.value = true;
  try {
    const data = await resolvePlaylist(clean);
    batchItems.value = data.items || [];
    batchPlatform.value = data.platform || "";
  } catch (e) {
    urlError.value = e.message || "解析列表失败";
  } finally {
    batchResolving.value = false;
  }
}

function toggleBatchItem(itemUrl) {
  const next = new Set(batchSelected.value);
  if (next.has(itemUrl)) next.delete(itemUrl);
  else next.add(itemUrl);
  batchSelected.value = next;
}

function toggleBatchAll() {
  const next = new Set(batchSelected.value);
  if (batchAllSelected.value) {
    for (const it of batchFilteredItems.value) next.delete(it.url);
  } else {
    for (const it of batchFilteredItems.value) next.add(it.url);
  }
  batchSelected.value = next;
}

function itemTitle(itemUrl) {
  const item = batchItems.value.find((it) => it.url === itemUrl);
  return item?.title || itemUrl;
}

async function startBatchExtract() {
  const urls = Array.from(batchSelected.value);
  if (!urls.length) {
    notify("请至少选择一条内容", "warning");
    return;
  }
  batchController?.abort();
  batchRunning.value = true;
  batchCancel.value = false;
  batchResults.value = [];
  const controller = new AbortController();
  batchController = controller;
  try {
    for (let i = 0; i < urls.length; i++) {
      if (controller.signal.aborted) break;
      const targetUrl = urls[i];
      batchProgress.value = `正在提取 ${i + 1}/${urls.length}：${itemTitle(targetUrl)}`;
      try {
        const resp = await fetchTranscriptExtract(
          { url: targetUrl, ...getAnalysisConfig(), allow_asr: allowAsr.value },
          controller.signal,
        );
        let text = "", src = "", t = "";
        let receivedResult = false;
        await readTranscriptStream(resp, (ev) => {
          if (ev.error) throw new Error(ev.error);
          if (ev.result) {
            receivedResult = true;
            text = ev.text || "";
            src = ev.source || "";
            t = ev.title || "";
          } else if (typeof ev.download_progress === "number") {
            batchProgress.value = `正在提取 ${i + 1}/${urls.length}：${t || itemTitle(targetUrl)}（下载 ${Math.round(ev.download_progress * 100)}%）`;
          } else if (typeof ev.asr_progress === "number") {
            batchProgress.value = `正在提取 ${i + 1}/${urls.length}：${t || itemTitle(targetUrl)}（转写 ${Math.round(ev.asr_progress * 100)}%）`;
          } else if (ev.msg) {
            batchProgress.value = `正在提取 ${i + 1}/${urls.length}：${t || itemTitle(targetUrl)}（${ev.msg}）`;
          }
        }, controller.signal);
        if (!receivedResult) throw new Error("提取连接提前结束，未收到转写结果");
        batchResults.value.push({ url: targetUrl, title: t || itemTitle(targetUrl), text, source: src, error: null });
      } catch (err) {
        if (controller.signal.aborted) break;
        batchResults.value.push({ url: targetUrl, title: itemTitle(targetUrl), text: "", source: "", error: err.message || "提取失败" });
      }
    }
  } finally {
    if (batchController === controller) batchController = null;
    batchRunning.value = false;
    batchProgress.value = batchCancel.value
      ? `已取消，完成 ${batchResults.value.length}/${urls.length} 条`
      : `完成，共提取 ${batchResults.value.length} 条`;
  }
}

function cancelBatchExtract() {
  batchCancel.value = true;
  batchController?.abort();
}

onUnmounted(() => {
  singleController?.abort();
  batchController?.abort();
});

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
function copyBatchResult(res) {
  copyToClipboard(res.text);
}
function downloadBatchResult(res) {
  download(`${res.title || "transcript"}.txt`, res.text, "text/plain;charset=utf-8");
}
</script>

<template>
  <section class="vs-screen transcript-panel">
    <div class="vs-screen-head">
      <h1>提取视频文案</h1>
      <p class="vs-sub">
        粘贴链接，直接抓取字幕/正文/转写文本；不保存到内容库、不做智能总结。抖音用户主页 / 知乎收藏夹 / 小红书主页链接会自动识别为列表，可勾选后批量提取。
      </p>
    </div>

    <div class="vs-card">
      <div class="url-row">
        <input
          id="tx-url-input"
          v-model="url"
          class="vs-url"
          type="text"
          :disabled="batchRunning"
          placeholder="粘贴视频 / 图文链接，或抖音用户主页 / 知乎收藏夹 / 小红书主页链接（自动识别）"
          @input="urlError = ''"
          @keydown.enter="!$event.isComposing && onSubmit()"
        >
        <button
          id="btn-tx-submit"
          class="vs-btn primary"
          type="button"
          :disabled="running || batchResolving || batchRunning"
          @click="onSubmit"
        >
          {{ batchResolving ? "解析中…" : batchRunning ? "提取中…" : running ? "提取中…" : detectedCollection ? "解析列表" : "提取文案" }}
        </button>
      </div>
      <p
        v-if="urlError"
        class="vs-error"
      >
        {{ urlError }}
      </p>
      <label class="vs-opt">
        <input
          v-model="allowAsr"
          type="checkbox"
        >
        没有字幕时自动语音转写 (ASR)
      </label>
    </div>

    <!-- 解析列表进行中 -->
    <div
      v-if="batchResolving"
      class="vs-card"
    >
      <div class="vs-progress">
        正在解析列表…
      </div>
    </div>

    <!-- 批量模式：列表 + 勾选 -->
    <div
      v-if="batchItems.length > 0"
      class="vs-card batch-list"
    >
      <div class="batch-list-head">
        <span class="vs-mono vs-sub">
          {{ batchPlatform ? platformLabel({ platform: batchPlatform }) : '列表' }} · 共 {{ batchItems.length }} 条 · 已选 {{ batchSelected.size }}
        </span>
        <input
          v-model="batchQuery"
          class="vs-url batch-search"
          type="text"
          placeholder="搜索标题..."
        >
        <button
          class="vs-btn"
          type="button"
          :disabled="batchRunning"
          @click="toggleBatchAll"
        >
          {{ batchAllSelected ? '取消全选' : '全选' }}
        </button>
        <button
          id="btn-tx-batch-start"
          class="vs-btn primary"
          type="button"
          :disabled="batchRunning || batchSelected.size === 0"
          @click="startBatchExtract"
        >
          批量提取 ({{ batchSelected.size }})
        </button>
      </div>
      <div class="batch-items vs-recent-grid">
        <div
          v-for="item in batchFilteredItems"
          :key="item.url"
          class="vs-recent-card lib-card vs-pick-card"
          :class="{ selected: batchSelected.has(item.url) }"
          role="button"
          tabindex="0"
          :aria-label="`${batchSelected.has(item.url) ? '取消选择' : '选择'}：${item.title}`"
          :aria-pressed="batchSelected.has(item.url)"
          @click="toggleBatchItem(item.url)"
          @keydown.enter.prevent="toggleBatchItem(item.url)"
          @keydown.space.prevent="toggleBatchItem(item.url)"
        >
          <div class="thumb">
            <img
              v-if="item.thumbnail && !failedImages.has(item.url)"
              v-lazy-img="item.thumbnail"
              class="lib-thumb-img pick-thumb-img"
              alt=""
              referrerpolicy="no-referrer"
              @error="onImgError(item.url)"
            >
            <div
              v-else
              class="lib-thumb-placeholder"
            >
              {{ platformLabel({ platform: item.platform }) }}
            </div>
            <span
              v-if="item.in_library"
              class="vs-tag sm"
            >已在库中</span>
            <span
              v-if="item.duration"
              class="pill"
            >{{ formatDuration(item.duration) }}</span>
            <div
              class="lib-checkbox-wrapper"
              style="position:absolute; top:8px; left:8px; z-index:10;"
            >
              <input
                type="checkbox"
                class="lib-item-check"
                :checked="batchSelected.has(item.url)"
                style="width:18px; height:18px; cursor:pointer;"
                @click.stop="toggleBatchItem(item.url)"
              >
            </div>
          </div>
          <div class="rt">
            {{ item.title }}
          </div>
        </div>
      </div>
    </div>

    <!-- 批量模式：进行中 / 最终状态 -->
    <div
      v-if="batchRunning || batchProgress"
      class="vs-card"
    >
      <div class="vs-progress">
        {{ batchProgress }}
      </div>
      <div
        v-if="batchRunning"
        style="display: flex; align-items: center; gap: 8px; margin-top: 8px;"
      >
        <button
          id="btn-tx-batch-cancel"
          class="vs-btn ghost sm"
          type="button"
          :disabled="batchCancel"
          @click="cancelBatchExtract"
        >
          {{ batchCancel ? "正在取消…" : "取消" }}
        </button>
      </div>
    </div>

    <!-- 批量模式：结果 -->
    <div
      v-if="batchResults.length > 0"
      class="vs-card batch-results"
    >
      <h2 class="batch-results-title">
        提取结果（{{ batchResults.length }} 条）
      </h2>
      <div
        v-for="(res, idx) in batchResults"
        :key="res.url + '-' + idx"
        class="batch-result"
      >
        <div class="result-head">
          <div style="min-width: 0;">
            <h2>{{ res.title }}</h2>
            <span
              v-if="res.source"
              class="vs-mono vs-sub"
            >来源: {{ res.source }}</span>
          </div>
          <div class="actions">
            <button
              v-if="res.text"
              class="vs-btn ghost"
              type="button"
              @click="copyBatchResult(res)"
            >
              复制
            </button>
            <button
              v-if="res.text"
              class="vs-btn ghost"
              type="button"
              @click="downloadBatchResult(res)"
            >
              下载 .txt
            </button>
          </div>
        </div>
        <p
          v-if="res.error"
          class="vs-error"
        >
          {{ res.error }}
        </p>
        <textarea
          v-else
          readonly
          :value="res.text"
          class="vs-transcript-textarea"
          rows="6"
        />
      </div>
    </div>

    <!-- 单条模式：进行中 / 结果 -->
    <div
      v-if="running"
      class="vs-card"
    >
      <div class="ex-head">
        <div class="vs-progress">
          {{ progressMsg || STEPS[activeStep].label }}
        </div>
        <div style="display:flex; align-items:center; gap:8px;">
          <span class="vs-mono ex-tag">
            STEP {{ activeStep + 1 }}/{{ STEPS.length }} · {{ overallPercent }}%
          </span>
          <button
            id="btn-tx-single-cancel"
            type="button"
            class="vs-btn sm ghost"
            @click="cancelSingleExtract"
          >
            取消
          </button>
        </div>
      </div>

      <div class="vs-bar">
        <div
          class="vs-bar-inner"
          :style="{ width: `${overallPercent}%` }"
        />
      </div>

      <ol class="ex-steps">
        <li
          v-for="(st, i) in STEPS"
          :key="st.label"
          :class="{ active: i === activeStep, done: i < activeStep }"
        >
          <span class="ex-dot">{{ i < activeStep ? "✓" : i + 1 }}</span>
          <span class="ex-label">{{ st.label }}</span>
        </li>
      </ol>

      <div class="ex-detail vs-sub">
        {{ stepDetail }}
      </div>
    </div>

    <div
      v-if="done"
      class="vs-card result"
    >
      <div class="result-head">
        <div>
          <h2>{{ title }}</h2>
          <span class="vs-mono vs-sub">来源: {{ source }}</span>
        </div>
        <div class="actions">
          <label class="vs-opt">
            <input
              v-model="withTimestamps"
              type="checkbox"
            > 显示时间戳
          </label>
          <button
            class="vs-btn ghost"
            type="button"
            @click="onCopy"
          >
            复制
          </button>
          <button
            class="vs-btn ghost"
            type="button"
            @click="onDownloadTxt"
          >
            下载 .txt
          </button>
          <button
            v-if="withTimestamps && srt"
            class="vs-btn ghost"
            type="button"
            @click="onDownloadSrt"
          >
            下载 .srt
          </button>
        </div>
      </div>
      <textarea
        v-model="displayText"
        class="vs-transcript-textarea"
        rows="12"
      />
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
  height: auto;
  background: none;
  border-radius: 0;
  overflow: visible;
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
.ex-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}
.ex-tag {
  font-size: 11.5px;
  color: var(--fg-3);
  white-space: nowrap;
}
.ex-steps {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
  margin: 12px 0 0;
  padding: 0;
  list-style: none;
}
.ex-steps li {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--fg-3);
}
.ex-steps li.active {
  color: var(--fg);
}
.ex-steps li.done {
  color: var(--fg-muted);
}
.ex-dot {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 17px;
  height: 17px;
  border-radius: 999px;
  border: 1px solid currentColor;
  font-size: 10.5px;
  line-height: 1;
}
.ex-steps li.active .ex-dot {
  background: var(--accent);
  border-color: var(--accent);
  color: #fff;
}
.ex-detail {
  margin-top: 10px;
  font-size: 12px;
}
.vs-card.result,
.vs-card.batch-list,
.vs-card.batch-results {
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
  word-break: break-all;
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
.batch-list-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.batch-list-head .batch-search {
  max-width: 220px;
  margin-left: auto;
  padding: 8px 12px;
}
.batch-items {
  max-height: 380px;
  overflow-y: auto;
  align-content: start;
  padding: 4px 2px 8px;
}
.batch-results-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--fg);
  margin: 0;
}
.batch-result {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--ink-1);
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
