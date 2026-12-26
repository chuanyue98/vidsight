<script setup>
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { fetchJson } from "../lib/api.js";
import { confirmDialog } from "../lib/ui.js";

const props = defineProps({
  recordId: { type: [String, Number], required: true },
  initial: { type: Object, required: true },
  online: Boolean,
  playbackError: Boolean,
});
const emit = defineEmits(["refresh", "open-source", "online"]);
const state = ref(props.initial);
const busy = ref(false);
const error = ref("");
const labels = { idle: "未存本地副本", pending: "正在保存本地副本…", failed: "归档失败，原文已保留", missing: "本地副本缺失", saved: "已存本地副本" };
const size = computed(() => {
  const bytes = state.value.size_bytes;
  return bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`;
});
let timer;
let request;
function stop() {
  clearTimeout(timer);
  request?.abort();
}
function poll() {
  if (state.value.status === "pending") timer = setTimeout(() => run("GET"), 1500);
}
watch(() => props.initial, (initial) => {
  stop();
  state.value = initial;
  busy.value = false;
  error.value = "";
  poll();
}, { immediate: true });
onBeforeUnmount(stop);

async function run(method) {
  if (busy.value) return;
  stop();
  const id = props.recordId;
  request = new AbortController();
  const { signal } = request;
  busy.value = true;
  error.value = "";
  try {
    if (method === "DELETE") {
      const ok = await confirmDialog({ title: "移除本地副本", danger: true, okText: "移除副本",
        message: "只删除本条记录的本地音视频文件，保留原链接、原文、摘要和笔记。原站内容失效后可能无法重新下载。" });
      if (!ok || signal.aborted) return;
    }
    const data = await fetchJson(`/api/media-archive/${encodeURIComponent(id)}`, { method, signal }, "无法更新本地副本");
    if (signal.aborted) return;
    state.value = data;
    if (data.status === "pending") poll();
    else emit("refresh", id);
  } catch (e) {
    if (!signal.aborted) error.value = e.message;
  } finally {
    if (!signal.aborted) busy.value = false;
  }
}
</script>

<template>
  <div class="media-archive">
    <span role="status">
      <span :class="{ warn: ['failed', 'missing'].includes(state.status) }">{{ labels[state.status] }}</span>
      <template v-if="state.status === 'saved'"> · {{ size }}</template>
      <template v-if="online"> · 在线来源</template>
    </span>
    <button
      v-if="['idle', 'failed', 'missing'].includes(state.status)"
      class="vs-btn sm"
      :disabled="busy"
      @click="run('POST')"
    >
      {{ state.status === 'idle' ? '保存到本地' : '重新下载' }}
    </button>
    <button
      v-if="state.can_remove"
      class="vs-btn sm ghost"
      :disabled="busy"
      @click="run('DELETE')"
    >
      移除副本
    </button>
    <button
      v-if="!online && (playbackError || ['missing', 'failed'].includes(state.status))"
      class="vs-btn sm"
      @click="emit('online')"
    >
      尝试在线播放
    </button>
    <button
      v-if="playbackError || ['failed', 'missing'].includes(state.status)"
      class="vs-btn sm ghost"
      @click="emit('open-source')"
    >
      打开原网页
    </button>
    <span
      v-if="error"
      role="alert"
    >{{ error }}</span>
    <button
      v-if="error || playbackError || state.status === 'missing'"
      class="vs-btn sm ghost"
      :disabled="busy"
      @click="run('GET')"
    >
      重新检查
    </button>
  </div>
</template>

<style scoped>
.media-archive { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-top: 10px; color: var(--fg-3); font-size: 12px; }
[role=status] { margin-right: auto; }
.warn { color: var(--warn); }
[role=alert] { color: var(--err); overflow-wrap: anywhere; }
</style>
