<script setup>
import { ref, reactive, computed, watch, onUnmounted } from "vue";
import { resolvePlaylist } from "../lib/api.js";
import { formatDuration, platformLabel } from "../lib/content.js";
import { notify, notifyImageLoadFailed, vLazyImg } from "../lib/ui.js";

const props = defineProps({
  url: { type: String, default: "" },
  extractOnly: { type: Boolean, default: false },
});
const emit = defineEmits(["back", "parse-batch"]);

const loading = ref(false);
const error = ref("");
const items = ref([]);
const platformName = ref("");
const query = ref("");
const selected = ref(new Set());
const elapsed = ref(0);
const failedImages = reactive(new Set());
let elapsedTimer = null;
let lastResolvedUrl = "";
let resolveSeq = 0;

function onImgError(itemUrl) {
  failedImages.add(itemUrl);
  notifyImageLoadFailed();
}

function startElapsedTimer() {
  stopElapsedTimer();
  elapsed.value = 0;
  elapsedTimer = setInterval(() => {
    elapsed.value += 1;
  }, 1000);
}

function stopElapsedTimer() {
  if (elapsedTimer) {
    clearInterval(elapsedTimer);
    elapsedTimer = null;
  }
}

onUnmounted(() => {
  resolveSeq += 1;
  stopElapsedTimer();
});

async function resolve(targetUrl) {
  const seq = ++resolveSeq;
  loading.value = true;
  error.value = "";
  items.value = [];
  selected.value = new Set();
  failedImages.clear(); // 封面失败状态只在当次解析内有效
  startElapsedTimer();
  try {
    const data = await resolvePlaylist(targetUrl);
    if (seq !== resolveSeq) return;
    items.value = data.items || [];
    platformName.value = data.platform || "";
    // 先列出全部条目供用户自行勾选，默认不选任何一条，避免误触发批量解析。
  } catch (e) {
    if (seq !== resolveSeq) return;
    error.value = e.message || "解析列表失败";
  } finally {
    if (seq === resolveSeq) {
      loading.value = false;
      stopElapsedTimer();
    }
  }
}

watch(
  () => props.url,
  (url) => {
    if (url && url !== lastResolvedUrl) {
      lastResolvedUrl = url;
      resolve(url);
    }
  },
  { immediate: true },
);

const filteredItems = computed(() => {
  const q = query.value.trim().toLowerCase();
  if (!q) return items.value;
  return items.value.filter((it) => (it.title || "").toLowerCase().includes(q));
});

const allFilteredSelected = computed(
  () => filteredItems.value.length > 0 && filteredItems.value.every((it) => selected.value.has(it.url)),
);

function toggleSelectAll() {
  const next = new Set(selected.value);
  if (allFilteredSelected.value) {
    for (const it of filteredItems.value) next.delete(it.url);
  } else {
    for (const it of filteredItems.value) next.add(it.url);
  }
  selected.value = next;
}

function toggleItem(itemUrl) {
  const next = new Set(selected.value);
  if (next.has(itemUrl)) next.delete(itemUrl);
  else next.add(itemUrl);
  selected.value = next;
}

function submit() {
  const urls = Array.from(selected.value);
  if (!urls.length) {
    notify("请至少选择一条内容", "warning");
    return;
  }
  emit("parse-batch", urls);
}
</script>

<template>
  <div class="lib-header collection-header">
    <div class="collection-title">
      <button
        class="vs-btn sm"
        @click="emit('back')"
      >
        <span class="material-symbols-outlined mi-sm">arrow_back</span>
        返回
      </button>
      <div>
        <span class="vs-eyebrow">批量导入</span>
        <h1>{{ platformName ? platformLabel({ platform: platformName }) : '解析列表' }}</h1>
        <p
          v-if="items.length > 0"
          class="collection-count"
          role="status"
        >
          共 {{ items.length }} 条 · 已选 {{ selected.size }}
        </p>
      </div>
    </div>
    <div
      v-if="items.length > 0"
      class="collection-actions"
    >
      <button
        class="vs-btn"
        @click="toggleSelectAll"
      >
        <span class="material-symbols-outlined mi-sm">{{ allFilteredSelected ? "deselect" : "select_all" }}</span>
        {{ allFilteredSelected ? '取消全选' : '全选' }}
      </button>
      <button
        id="btn-collection-batch-parse"
        class="vs-btn primary"
        :disabled="selected.size === 0"
        @click="submit"
      >
        {{ props.extractOnly ? '批量提取原文' : '批量解析' }} ({{ selected.size }})
      </button>
    </div>
  </div>

  <div
    v-if="items.length > 0"
    class="lib-filters"
  >
    <div class="lib-search-wrapper">
      <span class="material-symbols-outlined lib-search-icon">search</span>
      <input
        v-model="query"
        type="text"
        class="vs-url"
        style="width: 100%; padding: 10px 12px 10px 40px;"
        placeholder="搜索标题..."
      >
    </div>
  </div>

  <div
    v-if="loading"
    style="flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; color: var(--fg-muted);"
  >
    <span class="vs-spin" />
    <span>正在解析列表… 已等待 {{ elapsed }} 秒</span>
    <span style="font-size: 11px; max-width: 420px; text-align: center; line-height: 1.6;">
      现在只读取列表。勾选条目并开始处理后，才会下载、转写或保存。
    </span>
  </div>
  <div
    v-else-if="error"
    style="flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; color: var(--fg-muted);"
  >
    <span
      class="material-symbols-outlined"
      style="font-size: 40px; opacity: 0.4; color: var(--err);"
    >error</span>
    <p style="color: var(--err); max-width: 480px; text-align: center;">
      {{ error }}
    </p>
    <div class="collection-recovery">
      <button
        class="vs-btn primary"
        @click="resolve(props.url)"
      >
        重试读取列表
      </button>
      <button
        class="vs-btn"
        @click="emit('back')"
      >
        返回首页
      </button>
    </div>
  </div>
  <div
    v-else-if="filteredItems.length === 0"
    style="flex: 1; display: flex; align-items: center; justify-content: center; color: var(--fg-muted);"
  >
    没有匹配的标题
  </div>
  <div
    v-else
    id="collection-item-list"
    class="vs-recent-grid"
    style="flex: 1; overflow-y: auto; align-content: start; padding: 4px 2px 8px;"
  >
    <div
      v-for="item in filteredItems"
      :key="item.url"
      class="vs-recent-card lib-card vs-pick-card"
      :class="{ selected: selected.has(item.url) }"
      role="button"
      tabindex="0"
      :aria-label="`${selected.has(item.url) ? '取消选择' : '选择'}：${item.title}`"
      :aria-pressed="selected.has(item.url)"
      @click="toggleItem(item.url)"
      @keydown.enter.prevent="toggleItem(item.url)"
      @keydown.space.prevent="toggleItem(item.url)"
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
            :checked="selected.has(item.url)"
            style="width:18px; height:18px; cursor:pointer;"
            @click.stop="toggleItem(item.url)"
          >
        </div>
      </div>
      <div class="rt">
        {{ item.title }}
      </div>
    </div>
  </div>
</template>

<style scoped>
.collection-header { flex-wrap: wrap; gap: 12px; }
.collection-title, .collection-actions, .collection-recovery { display: flex; align-items: center; gap: 8px; }
.collection-title h1 { font-size: 20px; font-weight: 600; margin: 4px 0 2px; }
.collection-count { color: var(--fg-muted); font-size: 12px; }
.collection-actions { flex-wrap: wrap; }
.collection-recovery { justify-content: center; flex-wrap: wrap; }
@media (max-width: 520px) {
  .collection-actions { width: 100%; }
  .collection-actions button { flex: 1; justify-content: center; }
}
</style>
