<script setup>
import { ref, computed, nextTick, onMounted, onUnmounted } from "vue";
import { cancelAgentJob, createAnalyzePayload, createLocalAnalysisFormData, submitAgentAnalysis, getAgentJobStatus, getAnalysisDetail, submitLocalAnalysis } from "../lib/api.js";
import { notify, copyToClipboard, confirmDialog } from "../lib/ui.js";
import { formatDuration, platformLabel as formatPlatformLabel } from "../lib/content.js";
import { abortableSleep, createRunTracker } from "../lib/stream.js";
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

// Progress bar mapping. Each step owns a 20%-wide slice of the bar; for
// non-ASR steps we jump straight to the top of the slice as soon as the
// step is reported. The ASR step (step 1) is the only one that can sit
// for minutes waiting on local whisper/funasr, so we interpolate its
// slice from asr_progress (0..1) instead of parking at 40% the whole
// time. This both removes the "stuck at 40%" perception and gives the
// user a real sense of how far through transcription is.
// 初始默认值对应原静态 HTML 里屏幕在任何交互之前的样子；这个屏幕在
// 首次触发解析前始终被 `showScreen` 隐藏，所以这里的默认值只影响
// 代码可读性，不影响用户可见行为。
const phase = ref("running"); // 'running' | 'done' | 'cancelled' | 'error'
const statusTitle = ref("解析中");
const statusTag = ref("RUNNING");
const elapsedStr = ref("0.0");
const durationLabel = ref("--:--");
const platformLabel = ref("...");
const sourceLabel = ref("...");
const titleText = ref("...");
const asrProgress = ref(0);
const asrActive = ref(false);
const progressWidth = ref("0%");
const stepsDoneText = ref("0");
const percentText = ref("0%");
const footerMsg = ref("正在处理，请稍候…");
const activeStepIdx = ref(0);
const doneStepCount = ref(0);
const logLines = ref([]); // { cls, text }
const logBoxRef = ref(null);
const logOpen = ref(false);
const hasLastAction = ref(false);

const tracker = createRunTracker();
const isMounted = ref(true);

// Combine the coarse step counter (0..4) with the fine-grained ASR
// progress (0..1) so the bar keeps moving during long transcription
// steps instead of sitting at a flat 40% for minutes on end.
function computePercent(step, asrProgressValue) {
  const start = step * 20;
  const end = Math.min((step + 1) * 20, 95);
  if (typeof asrProgressValue !== "number" || asrProgressValue <= 0) return start;
  return Math.min(start + (end - start) * Math.min(1, asrProgressValue), 95);
}

// Track batch progress so the UI can show "X/N" while a queue drains.
let startTime = 0;
let intervalHandle = null;
// Done-state auto-redirect timer. When the pipeline reaches "done" we want
// to give the user ~1.2s to register the green "解析完成" state before
// yanking them to the workbench — otherwise the progress bar hitting 100%
// and the immediate screen switch feels like a flash. The user can still
// click 查看结果 themselves to skip the delay.
let doneRedirectTimer = null;
function clearDoneRedirect() {
  if (doneRedirectTimer) {
    clearTimeout(doneRedirectTimer);
    doneRedirectTimer = null;
  }
}
// Clear the elapsed-time ticker and cancel any in-flight task tracker if the
// component is torn down mid-run (e.g. user navigates away while the hidden
// stream is still going) so polling loops don't continue against a detached UI.
onUnmounted(() => {
  isMounted.value = false;
  if (intervalHandle) clearInterval(intervalHandle);
  clearDoneRedirect();
  tracker.cancel();
});
let lastAction = null;
let finalData = null;
let finalDuration = "0.0";
let activeJobId = null;

const ACTIVE_JOB_KEY = "vidsight_active_job";

function persistActiveJob(jobId, url, { retryable = true } = {}) {
  localStorage.setItem(ACTIVE_JOB_KEY, JSON.stringify({ jobId, url, retryable }));
}
function clearActiveJob() {
  localStorage.removeItem(ACTIVE_JOB_KEY);
}
function readActiveJob() {
  try {
    const raw = localStorage.getItem(ACTIVE_JOB_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

const stepStates = computed(() =>
  STEPS.map((st, i) => {
    const state = i < doneStepCount.value ? "done" : i === activeStepIdx.value ? "active" : "pending";
    return {
      label: st.label,
      state,
      detailText: i < doneStepCount.value ? "已完成" : i === activeStepIdx.value ? "处理中..." : "等待中",
    };
  }),
);

const actionBtnLabel = computed(() => {
  switch (phase.value) {
    case "running": return "解析中…";
    case "done": return "查看结果";
    case "cancelled": return "返回首页";
    case "error": return "返回首页";
    default: return "";
  }
});
const copyLogVisible = computed(() => phase.value === "cancelled" || phase.value === "error");
const retryVisible = computed(() => (phase.value === "cancelled" || phase.value === "error") && hasLastAction.value);

function addLog(cls, text) {
  logLines.value.push({ cls, text });
  nextTick(() => {
    const el = logBoxRef.value;
    if (el) el.scrollTop = el.scrollHeight;
  });
}

function resetUi() {
  emit("start");
  phase.value = "running";
  logLines.value = [];
  logOpen.value = false;
  statusTitle.value = "解析中";
  statusTag.value = "RUNNING";
  percentText.value = "0%";
  stepsDoneText.value = "0";
  titleText.value = "...";
  platformLabel.value = "...";
  sourceLabel.value = "...";
  durationLabel.value = "--:--";
  footerMsg.value = STEPS[0].detail;
  activeStepIdx.value = 0;
  doneStepCount.value = 0;
  progressWidth.value = "5%";
  asrProgress.value = 0;
  asrActive.value = false;

  startTime = Date.now();
  if (intervalHandle) clearInterval(intervalHandle);
  intervalHandle = setInterval(() => {
    elapsedStr.value = ((Date.now() - startTime) / 1000).toFixed(1);
  }, 500);
}

function finish(newPhase, message) {
  if (!isMounted.value) return;
  clearInterval(intervalHandle);
  tracker.cancel();
  clearDoneRedirect();
  phase.value = newPhase;
  footerMsg.value = message;
  statusTitle.value = newPhase === "done" ? "解析完成" : newPhase === "cancelled" ? "已取消" : "解析失败";
  statusTag.value = newPhase === "done" ? "DONE" : newPhase === "cancelled" ? "CANCELLED" : "ERROR";
  logOpen.value = newPhase === "error" || newPhase === "cancelled";
  if (newPhase === "done" && !batchRunning.value && parseQueue.value.length === 0) {
    // Hold the success state on screen briefly so the user can register
    // "解析完成" + 100% progress before the redirect. The user can click
    // 查看结果 themselves to skip the delay (onActionBtnClick clears the
    // timer so we don't double-emit complete).
    doneRedirectTimer = setTimeout(() => {
      doneRedirectTimer = null;
      if (!isMounted.value) return;
      if (store.activeScreen === "processing") {
        onActionBtnClick();
      }
    }, 1200);
  }
}

async function runJobPipeline(
  url,
  resumeJobId = null,
  { isResume = Boolean(resumeJobId), retryable = !resumeJobId } = {},
) {
  if (isResume) {
    try {
      await getAgentJobStatus(resumeJobId);
    } catch {
      clearActiveJob();
      return true;
    }
    if (tracker.hasActive() || batchRunning.value) {
      return false;
    }
  }

  const req = tracker.begin();
  resetUi();
  const cmdLabel = isResume ? "resume" : resumeJobId ? "job" : "parse";
  addLog("pl", `$ vidsight ${cmdLabel} ${url}`);
  if (isResume) addLog("ar", "→ 恢复之前未完成的解析任务...");

  let lastSeenStep = -1;
  let lastSeenMessage = "";
  let videoSet = false;

  try {
    let jobId = resumeJobId;
    if (!jobId) {
      addLog("ar", "→ submitting analysis job...");
      const submitted = await submitAgentAnalysis(createAnalyzePayload(url));
      if (req.signal.aborted || !tracker.isActive(req.runId)) {
        // Cancelled (or superseded by a newer run) while the job was being
        // created server-side: nothing will poll it now, so tell the server
        // to stop it instead of leaving it running orphaned.
        cancelAgentJob(submitted.job_id).catch(() => {});
        return false;
      }
      jobId = submitted.job_id;
    }
    activeJobId = jobId;
    persistActiveJob(jobId, url, { retryable });

    let consecutiveFailures = 0;

    while (true) {
      if (req.signal.aborted) {
        const err = new Error("解析已被用户取消");
        err.name = "AbortError";
        throw err;
      }
      if (!tracker.isActive(req.runId)) return false;

      let status;
      try {
        status = await getAgentJobStatus(jobId, req.signal);
        consecutiveFailures = 0;
      } catch (err) {
        if (err.name === "AbortError") throw err;
        if (!tracker.isActive(req.runId)) return false;
        consecutiveFailures++;
        if (consecutiveFailures >= 3) throw err;
        addLog("err", `→ 网络错误 (${consecutiveFailures}/3): ${err.message}，正在重试...`);
        await abortableSleep(req.signal, 2000);
        continue;
      }

      if (!tracker.isActive(req.runId)) return false;

      if (typeof status.step === "number" && status.step !== lastSeenStep) {
        lastSeenStep = status.step;
        activeStepIdx.value = status.step;
        doneStepCount.value = status.step;
        stepsDoneText.value = String(Math.min(status.step + 1, STEPS.length));
        footerMsg.value = STEPS[status.step]?.detail || "正在处理解析结果。";
        statusTitle.value = STEPS[status.step]?.label || "解析中";
        statusTag.value = `STEP ${Math.min(status.step + 1, STEPS.length)}/${STEPS.length}`;
      }
      // Recompute progress every poll from step + asr_progress so the
      // bar visibly advances during long ASR runs instead of sitting at
      // 40% for minutes.
      if (typeof status.asr_progress === "number") {
        asrProgress.value = status.asr_progress;
        asrActive.value = true;
      } else if (typeof status.step === "number" && status.step !== 1) {
        asrActive.value = false;
      }
      if (typeof status.step === "number") {
        const fineProgress =
          status.stage === "download"
            ? status.download_progress
            : (status.asr_progress ?? status.download_progress);
        const pct = computePercent(status.step, fineProgress);
        progressWidth.value = `${pct}%`;
        percentText.value = `${pct}%`;
      }
      if (status.message && status.message !== lastSeenMessage) {
        lastSeenMessage = status.message;
        addLog("ar", `→ ${status.message}`);
      }
      if (status.video && !videoSet) {
        titleText.value = status.video.title;
        platformLabel.value = (status.video.platform || status.video.source) ? formatPlatformLabel(status.video) : "VIDEO";
        sourceLabel.value = status.video.owner || status.video.source || status.video.id || "";
        durationLabel.value = formatDuration(status.video.duration);
        videoSet = true;
      }

      if (status.status === "done") {
        const detail = await getAnalysisDetail(status.record_id);
        if (!tracker.isActive(req.runId)) return false;
        clearActiveJob();
        activeJobId = null;
        finalDuration = String(status.elapsed_seconds ?? ((Date.now() - startTime) / 1000).toFixed(1));
        finalData = detail;
        clearInterval(intervalHandle);
        addLog("ok", `✓ analysis complete in ${finalDuration}s`);
        activeStepIdx.value = -1;
        doneStepCount.value = STEPS.length;
        progressWidth.value = "100%";
        percentText.value = "100%";
        asrActive.value = false;
        asrProgress.value = 0;
        finish("done", "解析完成，可以查看结果。");
        return true;
      }
      if (status.status === "error") {
        clearActiveJob();
        activeJobId = null;
        throw new Error(status.error || "解析失败");
      }
      if (status.status === "cancelled") {
        clearActiveJob();
        activeJobId = null;
        finish("cancelled", "任务已在服务端取消。");
        return false;
      }

      await abortableSleep(req.signal, 1500);
    }
  } catch (e) {
    if (!isMounted.value) return false;
    if (!tracker.isActive(req.runId)) return false;
    const aborted = e.name === "AbortError";
    if (!aborted) clearActiveJob();
    activeJobId = null;
    addLog("err", `Error: ${e.message}`);
    notify(aborted ? "已取消解析" : "解析失败: " + e.message, aborted ? "warning" : "error");
    finish(
      aborted ? "cancelled" : "error",
      aborted ? "解析已取消，可返回首页或重试。" : "解析失败，日志已保留，可复制排查或重试。",
    );
    return !aborted;
  }
}

const parseQueue = ref([]);
const currentQueueItem = ref(null);
const batchRunning = ref(false);
// Track batch position so the UI can show "批量 N/M" while a multi-URL
// parse is running. 0/0 means "not in a batch" (single parse).
const batchTotal = ref(0);
const batchIndex = ref(0);

const batchLabel = computed(() =>
  batchTotal.value > 1 ? `批量 ${batchIndex.value}/${batchTotal.value}` : "",
);

async function runBatchParse() {
  batchRunning.value = true;
  const total = parseQueue.value.length;
  batchTotal.value = total;
  batchIndex.value = 0;
  let succeeded = 0;
  let failed = 0;
  let cancelled = false;
  while (parseQueue.value.length > 0) {
    batchIndex.value = total - parseQueue.value.length + 1;
    const url = parseQueue.value.shift();
    batchIndex.value = total - parseQueue.value.length;
    currentQueueItem.value = url;
    const cont = await runJobPipeline(url);
    if (cont === false) { cancelled = true; break; }
    if (phase.value === "done") succeeded++;
    else failed++;
  }
  currentQueueItem.value = null;
  batchRunning.value = false;
  batchTotal.value = 0;
  batchIndex.value = 0;
  if (total > 1) {
    if (cancelled) {
      notify(`已取消批量解析：成功 ${succeeded} 项，剩余 ${total - succeeded - failed} 项未处理。`, "warning");
    } else if (failed === 0) {
      notify(`批量解析完成：全部 ${succeeded} 项成功。`, "success");
    } else {
      notify(`批量解析完成：成功 ${succeeded} 项，失败 ${failed} 项。`, failed > succeeded ? "error" : "warning");
    }
  }
}

function cancelBatch() {
  parseQueue.value = [];
  batchTotal.value = 0;
  batchIndex.value = 0;
  batchRunning.value = false;
}

function startBatchParse(urls) {
  if (!urls || !urls.length) return;
  lastAction = () => startBatchParse(urls);
  hasLastAction.value = true;
  parseQueue.value.push(...urls);
  if (!batchRunning.value) {
    runBatchParse();
  }
}

function startParse(url) {
  if (!url) return notify("请输入 URL", "warning");
  lastAction = () => startParse(url);
  hasLastAction.value = true;
  runJobPipeline(url);
}

function startJob(jobId, label = "", retryFn = null) {
  parseQueue.value = [];
  if (activeJobId && activeJobId !== jobId && tracker.hasActive()) {
    cancelAgentJob(activeJobId).catch(() => {});
  }
  lastAction = typeof retryFn === "function" ? retryFn : null;
  hasLastAction.value = Boolean(lastAction);
  runJobPipeline(label || jobId, jobId, { isResume: false, retryable: false });
}

async function handleFileUpload(file) {
  if (!file) return;
  lastAction = () => handleFileUpload(file);
  hasLastAction.value = true;
  clearActiveJob();
  const req = tracker.begin();
  resetUi();
  addLog("pl", `$ vidsight upload ${file.name}`);
  addLog("ar", "→ uploading analysis job...");

  const formData = createLocalAnalysisFormData(file);

  let lastSeenStep = -1;
  let lastSeenMessage = "";
  let videoSet = false;

  try {
    const submitted = await submitLocalAnalysis(formData, req.signal);
    if (req.signal.aborted || !tracker.isActive(req.runId)) {
      // Cancelled (or superseded by a newer run) while the job was being
      // created server-side: nothing will poll it now, so tell the server
      // to stop it instead of leaving it running orphaned.
      cancelAgentJob(submitted.job_id).catch(() => {});
      return;
    }
    persistActiveJob(submitted.job_id, file.name, { retryable: false });
    activeJobId = submitted.job_id;

    let consecutiveFailures = 0;

    while (true) {
      if (req.signal.aborted) {
        const err = new Error("上传已被用户取消");
        err.name = "AbortError";
        throw err;
      }
      if (!tracker.isActive(req.runId)) return;

      let status;
      try {
        status = await getAgentJobStatus(submitted.job_id, req.signal);
        consecutiveFailures = 0;
      } catch (err) {
        if (err.name === "AbortError") throw err;
        if (!tracker.isActive(req.runId)) return;
        consecutiveFailures++;
        if (consecutiveFailures >= 3) throw err;
        addLog("err", `→ 网络错误 (${consecutiveFailures}/3): ${err.message}，正在重试...`);
        await abortableSleep(req.signal, 2000);
        continue;
      }

      if (!tracker.isActive(req.runId)) return;

      if (typeof status.step === "number" && status.step !== lastSeenStep) {
        lastSeenStep = status.step;
        activeStepIdx.value = status.step;
        doneStepCount.value = status.step;
        stepsDoneText.value = String(Math.min(status.step + 1, STEPS.length));
        footerMsg.value = STEPS[status.step]?.detail || "正在处理上传文件。";
        statusTitle.value = STEPS[status.step]?.label || "解析中";
        statusTag.value = `STEP ${Math.min(status.step + 1, STEPS.length)}/${STEPS.length}`;
      }
      if (typeof status.asr_progress === "number") {
        asrProgress.value = status.asr_progress;
        asrActive.value = true;
      } else if (typeof status.step === "number" && status.step !== 1) {
        asrActive.value = false;
      }
      if (typeof status.step === "number") {
        const fineProgress =
          status.stage === "download"
            ? status.download_progress
            : (status.asr_progress ?? status.download_progress);
        const pct = computePercent(status.step, fineProgress);
        progressWidth.value = `${pct}%`;
        percentText.value = `${pct}%`;
      }
      if (status.message && status.message !== lastSeenMessage) {
        lastSeenMessage = status.message;
        addLog("ar", `→ ${status.message}`);
      }
      if (status.video && !videoSet) {
        titleText.value = status.video.title;
        platformLabel.value = (status.video.platform || status.video.source) ? formatPlatformLabel(status.video) : "VIDEO";
        sourceLabel.value = status.video.owner || status.video.source || status.video.id || "";
        durationLabel.value = formatDuration(status.video.duration);
        videoSet = true;
      }

      if (status.status === "done") {
        const detail = await getAnalysisDetail(status.record_id);
        if (!tracker.isActive(req.runId)) return;
        clearActiveJob();
        activeJobId = null;
        finalDuration = String(status.elapsed_seconds ?? ((Date.now() - startTime) / 1000).toFixed(1));
        finalData = detail;
        clearInterval(intervalHandle);
        addLog("ok", `✓ upload analysis complete in ${finalDuration}s`);
        activeStepIdx.value = -1;
        doneStepCount.value = STEPS.length;
        progressWidth.value = "100%";
        percentText.value = "100%";
        asrActive.value = false;
        asrProgress.value = 0;
        finish("done", "解析完成，可以查看结果。");
        return;
      }
      if (status.status === "error") {
        clearActiveJob();
        activeJobId = null;
        throw new Error(status.error || "上传解析失败");
      }
      if (status.status === "cancelled") {
        clearActiveJob();
        activeJobId = null;
        finish("cancelled", "任务已在服务端取消。");
        return;
      }

      await abortableSleep(req.signal, 1500);
    }
  } catch (e) {
    if (!isMounted.value) return;
    if (!tracker.isActive(req.runId)) return;
    const aborted = e.name === "AbortError";
    if (!aborted) clearActiveJob();
    activeJobId = null;
    addLog("err", `Error: ${e.message}`);
    notify(aborted ? "已取消上传" : "上传解析失败: " + e.message, aborted ? "warning" : "error");
    finish(
      aborted ? "cancelled" : "error",
      aborted ? "上传已取消，可返回首页或重试。" : "上传解析失败，日志已保留，可复制排查或重试。",
    );
  }
}

async function onCancelClick() {
  if (phase.value === "running") {
    // Distinguish "cancel this one item but keep the rest of the batch"
    // from "cancel a single parse" so the wording matches what's actually
    // about to happen.
    const inBatch = batchTotal.value > 1 && parseQueue.value.length > 0;
    const confirmed = await confirmDialog({
      title: inBatch ? "取消批量解析" : "取消解析",
      message: inBatch
        ? `当前条目取消后进度将丢失，剩余 ${parseQueue.value.length} 条将不再继续。确定要取消吗？`
        : "取消后当前进度将丢失，确定要取消吗？",
      okText: inBatch ? "取消批量" : "取消解析",
      danger: true,
    });
    if (!confirmed) return;
    if (inBatch) cancelBatch();
  }
  if (tracker.hasActive() || phase.value === "running") {
    addLog("ar", "→ cancelling analysis...");
    const jobId = activeJobId || readActiveJob()?.jobId;
    if (jobId) {
      try {
        await cancelAgentJob(jobId);
      } catch (err) {
        // Still tear down local state even if the server call failed (e.g.
        // the job already expired/was GC'd) — otherwise the UI is stuck
        // showing "running" for a job nothing will ever poll again.
        notify(`服务端取消可能未完全生效: ${err.message}`, "warning");
      }
    }
    clearActiveJob();
    activeJobId = null;
    tracker.cancel();
  } else {
    emit("exit");
  }
}

function onActionBtnClick() {
  // Manual click on the action button: cancel the pending auto-redirect
  // so we don't emit complete a second time when the timer would have fired.
  clearDoneRedirect();
  if (phase.value === "done") {
    emit("complete", finalData, finalDuration);
  } else if (["cancelled", "error"].includes(phase.value)) {
    emit("exit");
  }
}

function onCopyLog() {
  // 忠实复刻原 `$("proc-log").textContent` 的拼接方式：块级元素之间没有
  // 分隔符，所以这里也用 join("")，不加换行。
  const text = logLines.value.map((l) => l.text).join("");
  if (!text) return notify("暂无日志可复制", "warning");
  copyToClipboard(text);
}

function onRetry() {
  lastAction?.();
}

onMounted(() => {
  const persisted = readActiveJob();
  if (persisted?.jobId && persisted?.url) {
    const canRetry = persisted.retryable !== false;
    lastAction = canRetry ? () => startParse(persisted.url) : null;
    hasLastAction.value = Boolean(lastAction);
    runJobPipeline(persisted.url, persisted.jobId, { isResume: true, retryable: canRetry });
  }
});

defineExpose({ startParse, handleFileUpload, startBatchParse, startJob, cancelBatch, computePercent });
</script>

<template>
  <div class="vs-procbar">
    <span
      id="proc-status-title"
      class="vs-eyebrow"
    >{{ statusTitle }}</span>
    <span
      id="proc-status-tag"
      class="vs-tag accent"
    >{{ statusTag }}</span>
    <span
      v-if="batchLabel"
      id="proc-batch-label"
      class="vs-tag"
      style="margin-left: 6px;"
    >{{ batchLabel }}</span>
    <span
      class="vs-mono"
      style="margin-left: auto; font-size: 11px; color: var(--fg-subtle);"
    >
      <span id="proc-elapsed">{{ elapsedStr }}</span>s
    </span>
    <button
      id="btn-proc-cancel"
      class="vs-btn sm ghost"
      style="margin-left: 8px;"
      @click="onCancelClick"
    >
      <span class="material-symbols-outlined mi-sm">chevron_left</span>取消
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
        :style="{ width: progressWidth }"
      />
    </div>
    <div style="display: flex; justify-content: space-between; margin-top: 8px;">
      <span
        class="vs-mono"
        style="font-size: 11px; color: var(--fg-muted);"
      >
        <span id="proc-steps-done">{{ stepsDoneText }}</span> / 5 步完成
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

  <div style="display: flex; align-items: center; gap: 12px;">
    <span
      id="proc-footer-msg"
      class="vs-mono"
      style="font-size: 10.5px; color: var(--fg-subtle);"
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
      v-show="retryVisible"
      id="proc-retry-btn"
      class="vs-btn sm"
      type="button"
      @click="onRetry"
    >
      <span class="material-symbols-outlined mi-sm">refresh</span>重试
    </button>
    <button
      id="proc-done-btn"
      class="vs-btn lg"
      :disabled="phase === 'running'"
      :style="{ marginLeft: 'auto', opacity: phase === 'running' ? '0.55' : '1' }"
      @click="onActionBtnClick"
    >
      <span
        v-if="phase === 'running'"
        id="proc-btn-spinner"
        class="vs-spin"
        style="border-top-color: currentColor;"
      />
      <span id="proc-btn-text">{{ actionBtnLabel }}</span>
    </button>
  </div>
</template>
