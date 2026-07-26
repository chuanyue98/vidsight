<script setup>
import { ref, computed, watch } from "vue";
import { resolvePlaylist } from "../lib/api.js";
import { formatDuration, platformLabel } from "../lib/content.js";
import { notify } from "../lib/ui.js";

const props = defineProps({
  url: { type: String, default: "" },
});
const emit = defineEmits(["back", "parse-batch"]);

const loading = ref(false);
const error = ref("");
const items = ref([]);
const platformName = ref("");
const query = ref("");
const selected = ref(new Set());
let lastResolvedUrl = "";
let resolveSeq = 0;

async function resolve(targetUrl) {
  const seq = ++resolveSeq;
  loading.value = true;
  error.value = "";
  items.value = [];
  selected.value = new Set();
  try {
    const data = await resolvePlaylist(targetUrl);
    if (seq !== resolveSeq) return;
    items.value = data.items || [];
    platformName.value = data.platform || "";
    // 默认全选；已经在库中的条目默认不选，避免重复解析浪费 LLM token。
    selected.value = new Set(items.value.filter((it) => !it.in_library).map((it) => it.url));
  } catch (e) {
    error.value = e.message || "解析列表失败";
  } finally {
    loading.value = false;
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
  <div class="lib-header">
    <div style="display: flex; align-items: center; gap: 12px;">
      <button
        class="vs-btn sm"
        @click="emit('back')"
      >
        <span class="material-symbols-outlined mi-sm">arrow_back</span>
        返回
      </button>
      <div>
        <span class="vs-eyebrow">批量导入</span>
        <h1 style="font-size: 20px; font-weight: 600; margin-top: 4px;">
          {{ platformName ? platformLabel({ platform: platformName }) : '解析列表' }}
          <span
            v-if="items.length > 0"
            class="vs-mono"
            style="font-size: 13px; color: var(--fg-muted); font-weight: 400;"
          >· 共 {{ items.length }} 条</span>
        </h1>
      </div>
    </div>
    <button
      v-if="items.length > 0"
      class="vs-btn"
      @click="toggleSelectAll"
    >
      <span class="material-symbols-outlined mi-sm">{{ allFilteredSelected ? "deselect" : "select_all" }}</span>
      {{ allFilteredSelected ? '取消全选' : '全选' }}
    </button>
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
    style="flex: 1; display: flex; align-items: center; justify-content: center; gap: 8px; color: var(--fg-muted);"
  >
    <span class="vs-spin" />
    正在解析列表...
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
    <button
      class="vs-btn"
      @click="emit('back')"
    >
      返回首页
    </button>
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
    style="flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 2px;"
  >
    <div
      v-for="item in filteredItems"
      :key="item.url"
      class="vs-playlist-item"
      :class="{ selected: selected.has(item.url) }"
      role="button"
      tabindex="0"
      :aria-label="`${selected.has(item.url) ? '取消选择' : '选择'}：${item.title}`"
      :aria-pressed="selected.has(item.url)"
      @click="toggleItem(item.url)"
      @keydown.enter.prevent="toggleItem(item.url)"
      @keydown.space.prevent="toggleItem(item.url)"
    >
      <input
        type="checkbox"
        :checked="selected.has(item.url)"
        tabindex="-1"
        aria-hidden="true"
        @click.stop="toggleItem(item.url)"
      >
      <span class="vs-playlist-title">{{ item.title }}</span>
      <span
        v-if="item.in_library"
        class="vs-tag sm"
      >已在库中</span>
      <span
        v-if="item.duration"
        class="vs-playlist-duration"
      >{{ formatDuration(item.duration) }}</span>
    </div>
  </div>

  <div
    v-if="items.length > 0"
    style="display: flex; justify-content: flex-end; padding-top: 16px; margin-top: 12px; border-top: 1px solid var(--line);"
  >
    <button
      id="btn-collection-batch-parse"
      class="vs-btn primary lg"
      :disabled="selected.size === 0"
      @click="submit"
    >
      批量解析 ({{ selected.size }})
    </button>
  </div>
</template>
