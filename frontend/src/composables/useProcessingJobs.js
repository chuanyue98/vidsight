import { computed, onBeforeUnmount, onMounted, reactive, shallowReactive, shallowRef } from "vue";
import {
  cancelAgentJob, createAnalyzePayload, createLocalAnalysisFormData, getAgentJobStatus,
  getAnalysisDetail, submitAgentAnalysis, submitLocalAnalysis,
} from "../lib/api.js";
import { cancellationFeedback, retryAgentJob } from "../lib/jobs.js";
import { confirmDialog, notify } from "../lib/ui.js";
import { abortableSleep } from "../lib/stream.js";
import { batchId, createBatchLock } from "./batchLock.js";

const ACTIVE_JOB_KEY = "vidsight_active_job";
const CANCEL_BATCH_KEY = "vidsight_cancel_batch";
const missingJob = (err) => [404, 410].includes(err.status) || /^(Job not found|未找到该任务)$/i.test(err.message);
const entry = ({ url, extractOnly = false }) => ({ url, extractOnly });

// Only save inputs needed to reconstruct the queue, never a File, provider settings or credentials.
function snapshot(job) {
  if (!job || job.phase !== "running" || (!job.jobId && !job.batch)) return null;
  if (job.cancelling && (!job.jobId || (!job.batch && job.status?.status === "done"))) return null;
  return {
    jobId: job.jobId, url: job.url, retryable: job.retryable,
    ...(job.extractOnly && { extractOnly: true }),
    ...(job.batch && { batch: job.batch }),
    // A reload can interrupt a POST after the server accepted it.
    ...(job.batch && !job.jobId && { blocked: true }),
  };
}

function restoreJob(saved) {
  if (!saved || typeof saved.url !== "string" || !saved.url) return null;
  const { jobId, url, batch } = saved;
  if (batch) {
    const validItems = (items) => Array.isArray(items) && items.every((item) => typeof item?.url === "string" && item.url);
    if (!validItems(batch.pending) || !validItems(batch.failed) || !Number.isInteger(batch.succeeded) || !Number.isInteger(batch.total)) return null;
    batch.pending = batch.pending.map(entry);
    batch.failed = batch.failed.map(entry);
  } else if (!jobId || typeof jobId !== "string") return null;
  return makeJob({
    url, jobId, batch, retryable: saved.retryable !== false, extractOnly: saved.extractOnly === true,
    blocked: !!batch && !jobId,
  });
}

function readSnapshot() {
  try {
    const saved = JSON.parse(localStorage.getItem(ACTIVE_JOB_KEY));
    const job = restoreJob(saved);
    if (!job) return null;
    const background = !job.batch && restoreJob(saved.backgroundBatch);
    return { job, background: background?.batch ? background : null };
  } catch {
    return null;
  }
}

function savedBatch(saved = readSnapshot()) {
  return saved?.job.batch ? saved.job : saved?.background;
}

function cancellationRequested(job) {
  if (!job?.batch?.id) return false;
  try { return localStorage.getItem(CANCEL_BATCH_KEY) === job.batch.id; }
  catch { return false; }
}

function acknowledgeCancellation(job) {
  if (!cancellationRequested(job)) return;
  try { localStorage.removeItem(CANCEL_BATCH_KEY); }
  catch { /* The signal only applies to this batch ID. */ }
}

function makeJob(input) {
  const { url, file, jobId = null, retryFn, retryable = !file && !jobId, extractOnly = false, batch } = input;
  return shallowReactive({
    url, file, jobId, retryFn, retryable, extractOnly, batch: batch && reactive(batch),
    controller: new AbortController(), started: Date.now(), phase: "running", logs: reactive([]),
    status: null, video: null, detail: null, duration: null, connectionError: "", cancelling: false,
    blocked: input.blocked || false, retrying: false, syncFailed: false,
  });
}

function log(job, cls, text) {
  job.logs.push({ cls, text });
}

export function useProcessingJobs({ onStart, onFinish }) {
  const current = shallowRef(null);
  // A batch keeps draining even when the user inspects a different server job.
  const batchJob = shallowRef(null);
  let disposed = false;
  let storageWarning = false;
  let acquiring = false;
  const lock = createBatchLock(() => {
    batchJob.value?.controller.abort();
    followBatch();
  }, () => {
    acquiring = false;
    stopFollowing();
    notify("无法取得批量执行权，请检查浏览器存储或在处理该批次的窗口操作。", "warning");
  });

  function stopFollowing() {
    const job = batchJob.value;
    if (!job?.remote) return;
    lock.release();
    batchJob.value = null;
    if (current.value !== job) return;
    job.phase = "ended";
    job.message = "请到任务中心查看结果。";
    job.cancelling = false;
    onFinish();
  }

  function updateFollower(saved) {
    const previous = batchJob.value;
    if (!saved || (previous.batch.id && previous.batch.id !== saved.batch.id)) return stopFollowing();
    saved.remote = true;
    saved.cancelling = cancellationRequested(saved);
    batchJob.value = saved;
    if (current.value === previous) current.value = saved;
  }

  function followBatch() {
    const job = batchJob.value;
    if (!job || disposed) return;
    job.remote = true;
    if (current.value === job) onStart();
    lock.acquire(true, () => {
      // A queued lock can be granted after another tab advanced or finished.
      updateFollower(savedBatch());
      const latest = batchJob.value;
      if (!latest) return;
      latest.remote = false;
      latest.cancelling = false;
      latest.batch.id ||= batchId();
      if (cancellationRequested(latest)) return stopBatch(latest);
      save();
      run(latest);
    });
  }

  function storageChanged(event) {
    const job = batchJob.value;
    if (!job) return;
    if (job.remote) {
      if (event.key === ACTIVE_JOB_KEY || event.key === CANCEL_BATCH_KEY || event.key === null) updateFollower(savedBatch());
    } else if (event.key === CANCEL_BATCH_KEY && cancellationRequested(job)) stopBatch(job);
  }

  function save() {
    if (disposed) return;
    // Other windows may inspect individual tasks, but only the owner can
    // replace or clear a snapshot containing the shared queue.
    if (!lock.held() && (batchJob.value || savedBatch())) return;
    const foreground = snapshot(current.value);
    const background = current.value !== batchJob.value && snapshot(batchJob.value);
    if (foreground && background) foreground.backgroundBatch = background;
    try {
      if (foreground || background) localStorage.setItem(ACTIVE_JOB_KEY, JSON.stringify(foreground || background));
      else localStorage.removeItem(ACTIVE_JOB_KEY);
    } catch {
      if (!storageWarning) notify("浏览器无法保存任务进度，刷新后请到任务中心查看。", "warning");
      storageWarning = true;
    }
  }

  function show(job) {
    const old = current.value;
    if (old && old !== job && !old.batch && old.jobId) old.controller.abort();
    current.value = job;
    onStart();
    save();
  }

  function finish(job, phase, message) {
    if (job.batch && (!lock.held() || batchJob.value !== job)) return;
    job.controller.abort();
    job.phase = phase;
    job.cancelling = false;
    job.connectionError = "";
    job.message = message;
    job.duration = String(job.status?.elapsed_seconds ?? ((Date.now() - job.started) / 1000).toFixed(1));
    log(job, phase === "done" ? "ok" : "err", message);
    const batch = job.batch;
    if (batch) {
      if (phase === "done") batch.succeeded++;
      else batch.failed.push(entry(job));
      // Also check the durable signal here: storage events can arrive after a poll.
      if (phase === "cancelled" || cancellationRequested(job)) batch.pending = [];
      if (batch.pending.length) {
        const next = makeJob({ ...batch.pending.shift(), batch });
        batchJob.value = next;
        if (current.value === job) current.value = next;
        save();
        run(next);
        return;
      }
      batchJob.value = null;
      if (batch.total > 1) {
        const summary = `成功 ${batch.succeeded} 项，失败或取消 ${batch.failed.length} 项`;
        const skipped = batch.total - batch.succeeded - batch.failed.length;
        notify(skipped ? `批量已停止：${summary}，剩余 ${skipped} 项未提交。` : `批量处理完成：${summary}。`,
          skipped || batch.failed.length ? "warning" : "success");
      }
    }
    save();
    if (batch) {
      acknowledgeCancellation(job);
      lock.release();
    }
    if (current.value === job) onFinish();
  }

  function fail(job, err) {
    const label = job.file ? "上传解析" : job.extractOnly ? "原文提取" : "解析";
    const message = `${label}失败: ${err.message}`;
    notify(message, "error");
    finish(job, "error", message);
  }

  async function submit(job) {
    const { file, url, extractOnly } = job;
    if (file) return submitLocalAnalysis(createLocalAnalysisFormData(file), job.controller.signal);
    const payload = createAnalyzePayload(url);
    if (extractOnly) payload.extract_only = true;
    return submitAgentAnalysis(payload);
  }

  async function run(job, restoring = false) {
    if (job.blocked || (job.batch && !lock.held())) return;
    if (cancellationRequested(job)) {
      if (!job.jobId) job.blocked = true;
      return stopBatch(job);
    }
    log(job, "pl", `${job.jobId ? "跟踪任务" : "提交任务"}：${job.url}`);
    if (!job.jobId) {
      try {
        const submitted = await submit(job);
        if (!submitted.job_id) throw new Error("未收到任务编号");
        job.jobId = submitted.job_id;
      } catch (err) {
        if (disposed || job.controller.signal.aborted || (job !== current.value && job !== batchJob.value)) return;
        if (job.cancelling) finish(job, "cancelled", "已停止提交，未收到任务编号。请到任务中心确认。");
        else if (job.batch && (!err.status || err.status === 429 || err.status >= 500)) {
          // A lost POST response does not mean rejection. Do not drain the queue or silently replay it.
          job.blocked = true;
          log(job, "err", `提交未确认：${err.message}`);
          notify("批量提交已暂停，请在任务中心确认当前项后再继续。", "warning");
          save();
        } else fail(job, err);
        return;
      }
      if (job.cancelling) return requestCancel(job);
      if (disposed || job.controller.signal.aborted || (job !== current.value && job !== batchJob.value)) return;
      if (cancellationRequested(job)) return stopBatch(job);
      save();
    }
    await poll(job, restoring);
  }

  async function poll(job, restoring = false, initial = null) {
    const { signal } = job.controller;
    let failures = 0;
    while (!signal.aborted) {
      try {
        const status = initial || await (restoring ? getAgentJobStatus(job.jobId) : getAgentJobStatus(job.jobId, signal));
        initial = null;
        if (signal.aborted) return;
        if (restoring && current.value === job) onStart();
        restoring = false;
        job.connectionError = "";
        job.syncFailed = false;
        if (status.message && status.message !== job.status?.message) log(job, "ar", `→ ${status.message}`);
        job.status = status;
        if (status.video) job.video = status.video;
        if (status.extract_only && !job.extractOnly) {
          job.extractOnly = true;
          save();
        }
        if (status.status === "done") {
          const detail = await getAnalysisDetail(status.record_id);
          if (signal.aborted) return;
          job.detail = detail;
          finish(job, "done", job.extractOnly ? "原文提取完成，可以查看结果。" : "解析完成，可以查看结果。");
          return;
        }
        if (status.status === "error") return fail(job, new Error(status.error || status.message || "任务失败"));
        if (status.status === "cancelled") return finish(job, "cancelled", "任务已在服务端取消。");
        failures = 0;
      } catch (err) {
        if (signal.aborted) return;
        if (restoring && missingJob(err) && !job.batch) {
          current.value = null;
          save();
          return;
        }
        if (restoring && current.value === job) onStart();
        restoring = false;
        failures++;
        job.syncFailed = true;
        // With older API clients a text-only error is ambiguous; confirm it before discarding the ID.
        if (missingJob(err) && (err.status || failures >= 3)) return fail(job, err);
        if (failures <= 3) log(job, "err", `同步失败：${err.message}，正在重试…`);
        if (failures === 3) {
          const label = job.file ? "上传解析" : job.extractOnly ? "原文提取" : "解析";
          job.connectionError = "连接中断，已保留任务，将自动重连。";
          notify(`同步${label}失败：${err.message}。将自动重连。`, "error");
        }
      }
      const delay = failures >= 3 ? 10000 : failures ? 2000 : 1500;
      await abortableSleep(signal, delay).catch(() => {});
    }
  }

  function reconnect(job) {
    if (!job?.syncFailed || job.cancelling || job.phase !== "running") return;
    job.syncFailed = false;
    job.controller.abort();
    job.controller = new AbortController();
    job.connectionError = "";
    poll(job);
  }

  function online() {
    reconnect(current.value);
    reconnect(batchJob.value);
  }

  async function requestCancel(job) {
    job.controller.abort();
    save();
    let result;
    try {
      result = await cancelAgentJob(job.jobId);
      notify(...cancellationFeedback(result, job.file ? "上传" : job.extractOnly ? "原文提取" : "解析"));
    } catch (err) {
      const warning = `未能确认取消：${err.message}。正在重新检查任务状态。`;
      log(job, "err", warning);
      notify(warning, "warning");
    }
    if (disposed || (job !== current.value && job !== batchJob.value) || (job.batch && !lock.held())) return;
    job.cancelling = false;
    acknowledgeCancellation(job);
    if (result?.status === "cancelled") return finish(job, "cancelled", result.message || "任务已取消。");
    // Cancellation can arrive after the result has already been saved.
    job.controller = new AbortController();
    save();
    poll(job, false, result?.status === "done" && result.record_id ? result : null);
  }

  async function cancel() {
    const job = current.value;
    if (!job || job.phase !== "running" || job.cancelling) return;
    const count = job.batch?.pending.length;
    const confirmed = await confirmDialog({
      title: count ? "取消批量解析" : "取消解析",
      message: count ? `确定取消当前任务吗？剩余 ${count} 条将不再提交。` : "确定要取消当前任务吗？",
      okText: count ? "取消批量" : "取消解析", danger: true,
    });
    if (!confirmed || job.phase !== "running" || job.cancelling) return;
    if (job.batch) {
      const active = batchJob.value;
      if (!active || active !== current.value || active.batch.id !== job.batch.id) return;
      try {
        if (!active.batch.id) throw new Error();
        localStorage.setItem(CANCEL_BATCH_KEY, active.batch.id);
      } catch {
        if (active.remote) return notify("无法通知执行窗口，请在原窗口取消。", "warning");
      }
      if (!active.remote) return stopBatch(active);
      active.cancelling = true;
      return;
    }
    if (job === current.value) return stopJob(job);
  }

  function stopBatch(job) {
    if (job.cancelling || !lock.held() || job !== batchJob.value) return;
    job.batch.pending = [];
    return stopJob(job);
  }

  async function stopJob(job) {
    job.cancelling = true;
    log(job, "ar", "正在请求取消任务…");
    save();
    if (job.jobId) await requestCancel(job);
    else if (job.blocked) {
      job.blocked = false;
      finish(job, "cancelled", "已停止后续提交，当前任务请到任务中心确认。");
    } else if (job.file) {
      job.controller.abort();
      finish(job, "cancelled", "已停止上传。若文件已传完，请到任务中心确认状态。");
    }
    // A URL submission may already be accepted; run() cancels it once its ID arrives.
  }

  function start(input) {
    const job = makeJob(input);
    show(job);
    run(job);
  }

  function startParse(url, extractOnly = false) {
    if (!url) return notify("请输入 URL", "warning");
    start({ url, extractOnly });
  }

  function startJob(jobId, label = "", retryFn = null) {
    if (!jobId) return notify("未收到任务编号", "error");
    if (batchJob.value?.jobId === jobId) return show(batchJob.value);
    if (current.value?.jobId === jobId && current.value.phase === "running") {
      reconnect(current.value);
      return;
    }
    start({ jobId, url: label || jobId, retryFn });
  }

  function startBatch(items) {
    if (!items.length) return;
    if (batchJob.value) {
      if (batchJob.value.remote || batchJob.value.cancelling || !lock.held() || cancellationRequested(batchJob.value)) {
        return notify("批量任务正在其他窗口处理或正在停止，未追加链接。", "warning");
      }
      const batch = batchJob.value.batch;
      batch.pending.push(...items);
      batch.total += items.length;
      show(batchJob.value);
      return;
    }
    if (acquiring) return notify("正在获取批量执行权，请稍后再试。", "warning");
    acquiring = true;
    lock.acquire(false, () => {
      acquiring = false;
      if (savedBatch()) {
        lock.release();
        return notify("还有未结束的批量任务，请刷新查看。", "warning");
      }
      const batch = { id: batchId(), total: items.length, pending: items.slice(1), succeeded: 0, failed: [] };
      const job = makeJob({ ...items[0], batch });
      batchJob.value = job;
      show(job);
      run(job);
    });
  }

  const canRetry = computed(() => {
    const job = current.value;
    if (!job || job.cancelling || job.remote) return false;
    if (job.phase === "running") return job.blocked || Boolean(job.connectionError);
    if (job.batch) return job.batch.failed.length > 0;
    return job.phase !== "done" && Boolean(job.retryable || job.file || job.retryFn || job.status?.can_retry);
  });

  async function retry() {
    const job = current.value;
    if (!canRetry.value || job.retrying) return;
    if (job.connectionError) return reconnect(job);
    if (job.blocked) {
      job.blocked = false;
      return run(job);
    }
    if (job.batch) return startBatch(job.batch.failed);
    job.retrying = true;
    try {
      if (job.retryFn) await job.retryFn();
      else if (job.retryable || job.file) start({ ...entry(job), file: job.file });
      else {
        const result = await retryAgentJob(job.jobId);
        if (!disposed && job === current.value) startJob(result.job_id, job.url);
      }
    } catch (err) {
      notify(`重试失败：${err.message}`, "error");
    } finally {
      job.retrying = false;
    }
  }

  function pageHide(event) {
    // A real reload does not run Vue unmount hooks. Drop the fallback lease
    // immediately so the new document can resume without waiting for expiry.
    if (!event.persisted) lock.release();
  }

  onMounted(() => {
    window.addEventListener("pagehide", pageHide);
    window.addEventListener("online", online);
    window.addEventListener("storage", storageChanged);
    const saved = readSnapshot();
    if (!saved) return;
    current.value = saved.job;
    batchJob.value = savedBatch(saved);
    if (batchJob.value) followBatch();
    if (!saved.job.batch) run(saved.job, true);
  });
  onBeforeUnmount(() => {
    disposed = true;
    current.value?.controller.abort();
    batchJob.value?.controller.abort();
    lock.release();
    window.removeEventListener("pagehide", pageHide);
    window.removeEventListener("storage", storageChanged);
    window.removeEventListener("online", online);
  });

  return {
    current, batchJob, cancel, retry, canRetry, startParse, startJob,
    showBatch: () => batchJob.value && show(batchJob.value),
    startExtract: (url) => startParse(url, true),
    handleFileUpload: (file) => file && start({ url: file.name, file }),
    startBatchParse: (urls, { extractOnly = false } = {}) => startBatch((urls || []).map((url) => ({ url, extractOnly }))),
  };
}
