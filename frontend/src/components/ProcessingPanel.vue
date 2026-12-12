<script setup>
import { ref, computed, onUnmounted, watch } from "vue";
import { useProcessingJobs } from "../composables/useProcessingJobs.js";
import { notify, copyToClipboard } from "../lib/ui.js";
import { formatDuration, platformLabel as formatPlatformLabel } from "../lib/content.js";
import { useAppStore } from "../stores/app.js";

const store = useAppStore();
const emit = defineEmits(["start", "complete", "exit"]);

const STEPS = [
  { label: "拉取视频信息", detail: "正在识别平台并读取标题、作者和封面。" },
  { label: "下载字幕轨", detail: "正在获取字幕；没有字幕时会按配置尝试本地转写。" },
  { label: "分段与章节", detail: "正在整理时间线、章节和可跳转片段。" },
  { label: "生成总结", detail: "正在调用模型生成摘要、关键词和结构化结果。" },
  { label: "提取亮点", detail: "正在提取关键观点和可复用片段。" },
];

const EXTRACT_STEPS = [
  { label: "提取原文中", detail: "正在识别平台并读取内容信息。" },
  { label: "读取平台内容", detail: "正在提取平台提供的正文、字幕和媒体链接。" },
  { label: "整理原文", detail: "正在整理提取到的内容。" },
  { label: "保存原文", detail: "正在写入内容库。" },
];

const now = ref(Date.now());
const logBoxRef = ref(null);
const logOpen = ref(false);
let ticker;
let doneRedirectTimer;

function clearDoneRedirect() {
  clearTimeout(doneRedirectTimer);
}

const {
  current: job, batchJob, showBatch, cancel, retry, canRetry, startParse, startExtract, handleFileUpload, startBatchParse, startJob,
} = useProcessingJobs({
  onStart() {
    clearDoneRedirect();
    clearInterval(ticker);
    now.value = Date.now();
    ticker = setInterval(() => { now.value = Date.now(); }, 500);
    logOpen.value = false;
    emit("start");
  },
  onFinish() {
    clearInterval(ticker);
    logOpen.value = phase.value !== "done";
    if (phase.value === "done" && !failedCount.value) {
      doneRedirectTimer = setTimeout(() => {
        if (store.activeScreen === "processing") onActionBtnClick();
      }, currentExtractOnly.value ? 400 : 1200);
    }
  },
});

onUnmounted(() => {
  clearInterval(ticker);
  clearDoneRedirect();
});

const status = computed(() => job.value?.status || {});
const phase = computed(() => job.value?.phase || "running");
const currentExtractOnly = computed(() => job.value?.extractOnly);
const visibleSteps = computed(() => currentExtractOnly.value ? EXTRACT_STEPS : STEPS);
const step = computed(() => Math.min(status.value.step ?? 0, visibleSteps.value.length - 1));
const doneStepCount = computed(() => phase.value === "done" ? visibleSteps.value.length : step.value);
const paused = computed(() => status.value.status === "paused");
const queued = computed(() => status.value.status === "queued");
const busy = computed(() => phase.value === "running" && !paused.value && !queued.value &&
  !job.value?.remote && !job.value?.connectionError && !job.value?.cancelling && !job.value?.blocked);
const asrProgress = computed(() => status.value.asr_progress);
const asrActive = computed(() => busy.value && !currentExtractOnly.value && typeof asrProgress.value === "number");
const elapsedStr = computed(() => {
  if (job.value?.duration) return job.value.duration;
  if (!job.value) return "0.0";
  return Math.max(0, (now.value - (status.value.created_at * 1000 || job.value.started)) / 1000).toFixed(1);
});
const video = computed(() => job.value?.video);
const durationLabel = computed(() => video.value ? formatDuration(video.value.duration) : "--:--");
const platformLabel = computed(() => {
  if (!video.value) return "...";
  return (video.value.platform || video.value.source) ? formatPlatformLabel(video.value) : "VIDEO";
});
const sourceLabel = computed(() => video.value?.owner || video.value?.source || video.value?.id || "");
const titleText = computed(() => video.value?.title || status.value.label || job.value?.url || "...");
const failedCount = computed(() => job.value?.batch?.failed.length || 0);
const batchLabel = computed(() => {
  const batch = job.value?.batch;
  if (!batch || batch.total < 2 || phase.value !== "running") return "";
  return `批量 ${batch.succeeded + batch.failed.length + 1}/${batch.total}`;
});
const logLines = computed(() => job.value?.logs || []);
watch(() => logLines.value.length, () => {
  const el = logBoxRef.value;
  if (el) el.scrollTop = el.scrollHeight;
}, { flush: "post" });

// Each analysis step owns a 20% slice. Use fine-grained transcription and
// download progress inside the slice, reserving the last 5% for completion.
function computePercent(step, progress) {
  const start = step * 20;
  const end = Math.min((step + 1) * 20, 95);
  if (typeof progress !== "number" || progress <= 0) return start;
  return Math.min(start + (end - start) * Math.min(1, progress), 95);
}
const percentText = computed(() => {
  if (phase.value === "done") return "100%";
  const { stage, download_progress, asr_progress } = status.value;
  const fine = stage === "download" ? download_progress : (asr_progress ?? download_progress);
  const pct = currentExtractOnly.value ? step.value * 100 / EXTRACT_STEPS.length : computePercent(step.value, fine);
  return `${Math.round(pct)}%`;
});
const stepStates = computed(() => visibleSteps.value.map((st, i) => {
  const state = i < doneStepCount.value ? "done" : i === step.value && busy.value ? "active" : "pending";
  return { label: st.label, state, detailText: state === "done" ? "已完成" : state === "active" ? "处理中…" : "等待中" };
}));

const heading = computed(() => {
  const raw = currentExtractOnly.value;
  if (phase.value === "done") return [raw ? "原文提取完成" : "解析完成", "DONE"];
  if (phase.value === "cancelled") return ["已取消", "CANCELLED"];
  if (phase.value === "error") return [raw ? "提取失败" : "解析失败", "ERROR"];
  if (job.value?.cancelling) {
    return status.value.status === "done" ? ["已停止加载结果", "CANCELLED"] : ["正在取消", "CANCELLING"];
  }
  if (phase.value === "ended") return ["批量跟踪已结束", "END"];
  if (job.value?.remote && !job.value.cancelling) return ["其他窗口正在处理批量任务", "WAITING"];
  if (job.value?.blocked) return ["批量提交已暂停", "PAUSED"];
  if (job.value?.connectionError) return ["连接中断", "ERROR"];
  if (paused.value) return ["已暂停", "PAUSED"];
  if (queued.value) return ["排队中", "QUEUED"];
  if (typeof status.value.step === "number") return [visibleSteps.value[step.value].label, `STEP ${step.value + 1}/${visibleSteps.value.length}`];
  return raw ? ["提取原文中", "EXTRACT"] : ["解析中", "RUNNING"];
});
const footerMsg = computed(() => {
  if (job.value?.message) return job.value.message;
  if (job.value?.cancelling) return "正在等待服务端确认取消…";
  if (job.value?.remote) return "本窗口不会重复提交。可在此取消整个批次。";
  if (job.value?.blocked) return "未收到任务编号，请在任务中心确认当前项是否已提交，再决定是否重试。";
  if (job.value?.connectionError) return job.value.connectionError;
  if (paused.value) return "任务已暂停，可在任务中心继续。";
  if (queued.value) return status.value.queue_position ? `正在排队，第 ${status.value.queue_position} 位。` : "正在排队，请稍候。";
  return visibleSteps.value[step.value].detail;
});
const actionBtnLabel = computed(() => {
  if (phase.value === "done") return "查看结果";
  if (phase.value !== "running") return "返回首页";
  if (!busy.value) return heading.value[0];
  return currentExtractOnly.value ? "提取中…" : "解析中…";
});
const copyLogVisible = computed(() => ["cancelled", "error"].includes(phase.value) || !!job.value?.connectionError);
const retryLabel = computed(() => {
  if (job.value?.blocked) return "重试当前项并继续";
  if (job.value?.connectionError) return "立即重连";
  if (failedCount.value) return `重试未成功项（${failedCount.value}）`;
  return "重试";
});

function onCancelClick() {
  if (job.value && phase.value === "running") return cancel();
  clearDoneRedirect();
  emit("exit");
}

function onActionBtnClick() {
  clearDoneRedirect();
  if (phase.value === "done") {
    if (currentExtractOnly.value) emit("complete", job.value.detail, job.value.duration, { extractOnly: true });
    else emit("complete", job.value.detail, job.value.duration);
  } else if (phase.value !== "running") emit("exit");
}

function onCopyLog() {
  const text = logLines.value.map((line) => line.text).join("\n");
  if (!text) return notify("暂无日志可复制", "warning");
  copyToClipboard(text);
}

defineExpose({ startParse, startExtract, handleFileUpload, startBatchParse, startJob, computePercent });
</script>

<template>
  <div
    class="vs-procbar"
    style="flex-wrap: wrap;"
  >
    <span
      id="proc-status-title"
      class="vs-eyebrow"
    >{{ heading[0] }}</span>
    <span
      id="proc-status-tag"
      class="vs-tag accent"
    >{{ heading[1] }}</span>
    <span
      v-if="batchLabel"
      id="proc-batch-label"
      class="vs-tag"
    >{{ batchLabel }}</span>
    <button
      v-if="batchJob && batchJob !== job"
      class="vs-btn sm"
      @click="showBatch"
    >
      查看批量任务
    </button>
    <span
      class="vs-mono"
      style="margin-left: auto; font-size: 11px; color: var(--fg-subtle);"
    >
      <span id="proc-elapsed">{{ elapsedStr }}</span>s
    </span>
    <button
      id="btn-proc-cancel"
      class="vs-btn sm ghost"
      :disabled="job?.cancelling"
      @click="onCancelClick"
    >
      <span class="material-symbols-outlined mi-sm">chevron_left</span>{{ phase === 'running' ? '取消' : '返回' }}
    </button>
  </div>

  <div style="display: flex; gap: 14px; align-items: center; background: var(--ink-2); border: 1px solid var(--line); border-radius: 10px; padding: 14px;">
    <div
      id="proc-thumb"
      style="width: 112px; height: 63px; border-radius: 7px; flex-shrink: 0; background: #000; border: 1px solid var(--line); overflow: hidden; position: relative; display: flex; align-items: center; justify-content: center;"
    >
      <div
        class="vs-mark-triangle"
        style="border-left-width: 13px; border-top-width: 9px; border-bottom-width: 9px; margin-left: 3px;"
      />
      <span
        id="proc-duration-label"
        style="position: absolute; bottom: 4px; right: 5px; font-family: var(--font-mono); font-size: 8.5px; color: #F4F1EA; background: rgba(0,0,0,0.6); padding: 0 4px; border-radius: 3px;"
      >{{ durationLabel }}</span>
    </div>
    <div style="flex: 1; min-width: 0;">
      <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 5px;">
        <span
          id="proc-platform-label"
          class="vs-tag sm"
        >{{ platformLabel }}</span>
        <span
          id="proc-source-label"
          class="vs-mono"
          style="font-size: 10.5px; color: var(--fg-subtle); letter-spacing: 0.04em;"
        >{{ sourceLabel }}</span>
      </div>
      <div
        id="proc-title"
        style="font-size: 14.5px; font-weight: 600; color: var(--fg); line-height: 1.35; letter-spacing: -0.01em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;"
      >
        {{ titleText }}
      </div>
    </div>
  </div>

  <div>
    <div
      v-if="asrActive"
      class="vs-asr-bar"
    >
      <div class="vs-asr-label">
        ASR 转写中...
      </div>
      <div class="vs-asr-track">
        <div
          class="vs-asr-fill"
          :style="{ width: (asrProgress * 100) + '%' }"
        />
      </div>
      <div class="vs-asr-pct">
        {{ Math.round(asrProgress * 100) }}%
      </div>
    </div>
    <div class="vs-progress">
      <div
        id="proc-progress-bar"
        class="bar"
        role="progressbar"
        :aria-valuenow="parseInt(percentText)"
        aria-valuemin="0"
        aria-valuemax="100"
        :aria-label="`处理进度 ${percentText}`"
        :style="{ width: percentText }"
      />
    </div>
    <div style="display: flex; justify-content: space-between; margin-top: 8px;">
      <span
        class="vs-mono"
        style="font-size: 11px; color: var(--fg-muted);"
      >
        <span id="proc-steps-done">{{ doneStepCount }}</span> / {{ visibleSteps.length }} 步完成
      </span>
      <span
        id="proc-percent"
        class="vs-mono"
        style="font-size: 11px; color: var(--accent); font-weight: 600;"
      >{{ percentText }}</span>
    </div>
  </div>

  <div
    class="vs-proc-body"
    :class="{ 'log-collapsed': !logOpen }"
  >
    <div
      id="proc-stepper"
      style="background: var(--ink-2); border: 1px solid var(--line); border-radius: 12px; padding: 6px 16px; overflow-y: auto;"
    >
      <div
        v-for="(st, i) in stepStates"
        :key="i"
        class="vs-step"
        :class="st.state"
      >
        <span :class="st.state === 'active' ? 'vs-spin' : 'chk'">
          <svg
            v-if="st.state === 'done'"
            width="11"
            height="11"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="3.4"
            stroke-linecap="round"
            stroke-linejoin="round"
          ><path d="M20 6 9 17l-5-5" /></svg>
        </span>
        <div>
          <div class="lbl">
            {{ st.label }}
          </div>
          <div class="dt">
            {{ st.detailText }}
          </div>
        </div>
        <span class="tm">{{ st.state === 'done' ? '✓' : '' }}</span>
      </div>
    </div>
    <div class="vs-term">
      <div class="bar">
        <span class="dotr"><i style="background: #E0625C" /><i style="background: #E0A340" /><i style="background: #7FB89A" /></span>
        <span class="ttl">诊断日志</span>
        <button
          id="btn-proc-log-toggle"
          class="vs-btn ghost sm"
          type="button"
          :aria-expanded="String(logOpen)"
          @click="logOpen = !logOpen"
        >
          <span class="material-symbols-outlined mi-sm">{{ logOpen ? 'expand_less' : 'expand_more' }}</span>
          {{ logOpen ? '收起' : '查看' }}
        </button>
      </div>
      <div
        v-show="logOpen"
        id="proc-log"
        ref="logBoxRef"
        class="out"
      >
        <div
          v-for="(line, i) in logLines"
          :key="i"
        >
          <span :class="line.cls">{{ line.text }}</span>
        </div>
      </div>
    </div>
  </div>

  <div style="display: flex; align-items: center; gap: 12px; flex-wrap: wrap;">
    <span
      id="proc-footer-msg"
      role="status"
      class="vs-mono"
      style="font-size: 11px; color: var(--fg-muted); overflow-wrap: anywhere;"
    >{{ footerMsg }}</span>
    <button
      v-show="copyLogVisible"
      id="proc-copy-log-btn"
      class="vs-btn sm"
      type="button"
      @click="onCopyLog"
    >
      <span class="material-symbols-outlined mi-sm">content_copy</span>复制日志
    </button>
    <button
      v-show="canRetry"
      id="proc-retry-btn"
      class="vs-btn sm"
      type="button"
      :disabled="job?.retrying || job?.cancelling"
      @click="retry"
    >
      <span class="material-symbols-outlined mi-sm">refresh</span>{{ retryLabel }}
    </button>
    <button
      id="proc-done-btn"
      class="vs-btn lg"
      :disabled="phase === 'running'"
      :style="{ marginLeft: 'auto', opacity: phase === 'running' ? '0.55' : '1' }"
      @click="onActionBtnClick"
    >
      <span
        v-if="busy"
        id="proc-btn-spinner"
        class="vs-spin"
        style="border-top-color: currentColor;"
      />
      <span id="proc-btn-text">{{ actionBtnLabel }}</span>
    </button>
  </div>
</template>
