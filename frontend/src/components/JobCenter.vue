<script setup>
import { onBeforeUnmount, onMounted, ref } from "vue";
import { cancelAgentJob } from "../lib/api.js";
import { cancellationFeedback, listAgentJobs, pauseAgentJob, resumeAgentJob, retryAgentJob } from "../lib/jobs.js";
import { confirmDialog, notify } from "../lib/ui.js";

const emit = defineEmits(["close", "open-record", "track"]);
const states = { queued: "排队中", running: "处理中", paused: "已暂停", done: "已完成", cancelled: "已取消", error: "失败" };
const mediaLabels = { pending: "正在保存媒体", failed: "归档失败，可打开记录重试", saved: "已存本地副本", missing: "本地副本缺失", idle: "未存本地副本" };
const actions = {
  pause: { label: "暂停", request: pauseAgentJob },
  resume: { label: "继续", request: resumeAgentJob },
  retry: { label: "重试", request: retryAgentJob },
  cancel: { label: "取消", request: cancelAgentJob },
};
const pageSize = 20;
const items = ref([]);
const total = ref(0);
const offset = ref(0);
const loading = ref(false);
const error = ref("");
const busy = ref(null);
const closeButton = ref(null);
let previousFocus;
let timer;
let controller;
let closed = false;

function title(job) {
  return job.video?.title || job.label || job.url || `任务 ${job.id}`;
}

function createdTime(seconds) {
  return new Date(seconds * 1000).toLocaleString("zh-CN", {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false,
  });
}

function available(job) {
  return Object.keys(actions).filter((key) => job[`can_${key}`] ??
    (key === "cancel" && ["queued", "running", "paused"].includes(job.status)));
}

async function refresh(start = offset.value) {
  if (closed || busy.value) return;
  clearTimeout(timer);
  controller?.abort();
  controller = new AbortController();
  const { signal } = controller;
  loading.value = true;
  try {
    const data = await listAgentJobs(pageSize, start, signal);
    if (signal.aborted) return;
    if (start && start >= data.total) return refresh(0);
    items.value = data.items;
    total.value = data.total;
    offset.value = start;
    error.value = "";
  } catch (err) {
    if (!signal.aborted) error.value = `无法更新任务列表：${err.message}。将自动重试。`;
  } finally {
    if (!signal.aborted) {
      loading.value = false;
      timer = setTimeout(refresh, 5000);
    }
  }
}

function track(id, label) {
  emit("track", id, label);
  emit("close");
}

async function perform(job, action) {
  if (busy.value) return;
  const { label, request } = actions[action];
  busy.value = { id: job.id, action };
  clearTimeout(timer);
  controller?.abort();
  loading.value = false;
  try {
    if (action === "cancel") {
      const confirmed = await confirmDialog({
        title: "取消任务", message: `确定要取消“${title(job)}”吗？`, okText: "取消任务", danger: true,
      });
      if (!confirmed || closed) return;
    }
    const result = await request(job.id);
    if (action === "retry") {
      if (!result.job_id) throw new Error("未收到新任务编号");
      if (!closed) track(result.job_id, title(job));
    } else if (action === "cancel") {
      notify(...cancellationFeedback(result));
    } else {
      notify(result.message || (action === "pause" ? "任务已暂停" : "任务已继续"), "success");
    }
  } catch (err) {
    notify(`${label}失败：${err.message}`, "error");
  } finally {
    busy.value = null;
    refresh();
  }
}

function cycleFocus(event) {
  const buttons = event.currentTarget.querySelectorAll("button:not(:disabled)");
  const first = buttons[0];
  const last = buttons[buttons.length - 1];
  if (event.target === (event.shiftKey ? first : last)) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
  }
}

onMounted(() => {
  previousFocus = document.activeElement;
  closeButton.value.focus();
  refresh();
});
onBeforeUnmount(() => {
  closed = true;
  clearTimeout(timer);
  controller?.abort();
  previousFocus?.focus();
});
</script>

<template>
  <div
    class="jobs-shade"
    @click.self="emit('close')"
    @keydown.esc.stop="emit('close')"
    @keydown.tab="cycleFocus"
  >
    <aside
      class="jobs-drawer"
      role="dialog"
      aria-modal="true"
      aria-labelledby="jobs-title"
    >
      <header>
        <h2 id="jobs-title">
          任务中心
        </h2>
        <button
          class="vs-btn ghost sm"
          :disabled="loading || !!busy"
          @click="refresh()"
        >
          <span
            class="material-symbols-outlined mi-sm"
            aria-hidden="true"
          >refresh</span>刷新
        </button>
        <button
          ref="closeButton"
          class="vs-btn ghost sm"
          aria-label="关闭任务中心"
          @click="emit('close')"
        >
          <span
            class="material-symbols-outlined"
            aria-hidden="true"
          >close</span>
        </button>
      </header>
      <p
        v-if="error"
        class="jobs-error"
        role="alert"
      >
        {{ error }}
      </p>
      <div class="jobs-list">
        <p
          v-if="!items.length && !error"
          role="status"
        >
          {{ loading ? '正在读取任务…' : '暂无任务。在首页提交链接或上传文件后，可在这里查看进度。' }}
        </p>
        <article
          v-for="job in items"
          :key="job.id"
        >
          <div class="job-meta">
            <span
              class="vs-tag"
              :class="{ ok: job.status === 'done', accent: job.status === 'running', 'job-error': job.status === 'error' }"
            >{{ states[job.status] || '状态未知' }}</span>
            <span v-if="job.status === 'queued' && job.queue_position">第 {{ job.queue_position }} 位</span>
            <span v-if="job.extract_only">仅提取原文</span>
            <span
              v-if="mediaLabels[job.media_status]"
              :class="{ 'job-error': ['missing', 'failed'].includes(job.media_status) }"
            >{{ mediaLabels[job.media_status] }}</span>
            <time v-if="job.created_at">{{ createdTime(job.created_at) }}</time>
          </div>
          <h3 :title="title(job)">
            {{ title(job) }}
          </h3>
          <p v-if="job.error || job.message">
            {{ job.error || job.message }}
          </p>
          <div class="job-actions">
            <button
              v-if="job.record_id"
              class="vs-btn sm"
              @click="emit('open-record', job.record_id); emit('close')"
            >
              打开记录
            </button>
            <button
              v-if="['running', 'queued', 'paused'].includes(job.status)"
              class="vs-btn sm"
              @click="track(job.id, title(job))"
            >
              查看进度
            </button>
            <button
              v-for="action in available(job)"
              :key="action"
              class="vs-btn sm"
              :class="{ 'danger ghost': action === 'cancel' }"
              :disabled="!!busy"
              @click="perform(job, action)"
            >
              {{ actions[action].label }}{{ busy?.id === job.id && busy.action === action ? '中…' : '' }}
            </button>
          </div>
        </article>
      </div>
      <footer v-if="total">
        <span>{{ offset + 1 }}–{{ offset + items.length }} / {{ total }} 项</span>
        <template v-if="total > pageSize">
          <button
            class="vs-btn sm"
            :disabled="!offset || loading || !!busy"
            @click="refresh(offset - pageSize)"
          >
            上一页
          </button>
          <button
            class="vs-btn sm"
            :disabled="offset + pageSize >= total || loading || !!busy"
            @click="refresh(offset + pageSize)"
          >
            下一页
          </button>
        </template>
      </footer>
    </aside>
  </div>
</template>

<style scoped>
.jobs-shade { position: fixed; inset: 0; z-index: 180; display: flex; justify-content: flex-end; background: rgba(0,0,0,.45); }
.jobs-drawer {
  width: min(100%, 460px); display: flex; flex-direction: column; color: var(--fg);
  background: var(--ink-2); border-left: 1px solid var(--line); box-shadow: var(--sh-3);
  font-size: var(--t-small); overflow-wrap: anywhere;
}
header, footer, .job-meta, .job-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
header, footer, article, .jobs-error { padding: 14px 18px; }
header, article { border-bottom: 1px solid var(--line); }
footer { border-top: 1px solid var(--line); }
h2, h3, p { margin: 0; }
h2 { font-size: var(--t-h3); }
h2, footer span { margin-right: auto; }
.jobs-list { flex: 1; overflow-y: auto; overscroll-behavior: contain; }
.jobs-list > p { padding: 28px 18px; }
.job-meta, p, footer { color: var(--fg-muted); line-height: 1.55; }
time { margin-left: auto; font-variant-numeric: tabular-nums; }
.jobs-error, .job-error { color: var(--err); }
h3 { margin: 8px 0 4px; font-size: var(--t-body); line-height: 1.45; font-weight: 600; }
.job-actions:not(:empty) { margin-top: 12px; }
button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
@media (pointer: coarse) { .vs-btn.sm { min-height: 40px; } }
</style>
