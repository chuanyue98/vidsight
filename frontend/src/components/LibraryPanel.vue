<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from "vue";
import LibraryCard from "./LibraryCard.vue";
import VidsightEmpty from "./VidsightEmpty.vue";
import {
  CATEGORY_OPTIONS,
} from "../lib/content.js";
import { listAnalyses, deleteAnalyses, clearAllAnalyses, exportBatch } from "../lib/api.js";
import { notify, confirmDialog } from "../lib/ui.js";
import { reportError } from "../lib/debug.js";
import { useAppStore } from "../stores/app.js";
import { debounce } from "../lib/debounce.js";

const props = defineProps({
  active: { type: Boolean, default: false },
});
const store = useAppStore();
const emit = defineEmits(["open", "changed"]);
const searchInputRef = ref(null);

const items = ref([]);
const query = ref("");
const platform = ref("");
const category = ref("");
const dateRange = ref("");
const sortOrder = ref("newest");
const batchMode = ref(false);
const selectedIds = ref(new Set());
const exportFormat = ref("markdown");
const libraryMenuOpen = ref(false);
const libraryActionMenuRef = ref(null);

const total = ref(0);
const offset = ref(0);
const loading = ref(true);
const loadingMore = ref(false);
const PAGE_SIZE = 60;
let requestSeq = 0;

const hasActiveFilter = computed(() => query.value.trim() !== "" || platform.value !== "" || category.value !== "" || dateRange.value !== "");

async function load() {
  const seq = ++requestSeq;
  loading.value = true;
  loadingMore.value = false;
  selectedIds.value = new Set();
  try {
      const data = await listAnalyses({
        q: query.value,
        source: platform.value,
        category: category.value,
        date_range: dateRange.value,
        sort_order: sortOrder.value,
        limit: PAGE_SIZE,
        offset: 0,
      });
    if (seq !== requestSeq) return;
    items.value = data.items || [];
    total.value = data.total || 0;
    offset.value = items.value.length;
  } catch (e) {
    if (seq !== requestSeq) return;
    reportError("Load library full failed:", e);
    notify("无法加载内容库", "error");
  } finally {
    if (seq === requestSeq) loading.value = false;
  }
}

async function loadMore() {
  if (loading.value || loadingMore.value || items.value.length >= total.value) return;
  const seq = ++requestSeq;
  loadingMore.value = true;
  loading.value = false;
  try {
      const data = await listAnalyses({
        q: query.value,
        source: platform.value,
        category: category.value,
        date_range: dateRange.value,
        sort_order: sortOrder.value,
        limit: PAGE_SIZE,
        offset: offset.value,
      });
    if (seq !== requestSeq) return;
    items.value = [...items.value, ...(data.items || [])];
    total.value = data.total || total.value;
    offset.value = items.value.length;
  } catch (e) {
    if (seq !== requestSeq) return;
    reportError("Load more failed:", e);
    notify("加载更多失败", "error");
  } finally {
    if (seq === requestSeq) loadingMore.value = false;
  }
}

watch(() => props.active, (active) => {
  if (active) load();
}, { immediate: true });
watch(() => store.libraryRefreshTick, load);
watch([platform, category, dateRange], load);

const debouncedLoad = debounce(load, 300);
// clearFilters() resets all four inputs at once; the platform/category/date
// watcher fires an immediate load, so skip the debounced query load that
// would otherwise duplicate the same request ~300ms later.
let skipNextDebounce = false;
watch(query, (_newVal, _oldVal, onCleanup) => {
  if (skipNextDebounce) { skipNextDebounce = false; return; }
  debouncedLoad();
  onCleanup(() => debouncedLoad.cancel());
});

function toggleSelect(id) {
  const next = new Set(selectedIds.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  selectedIds.value = next;
}

function toggleBatchMode() {
  batchMode.value = !batchMode.value;
  if (!batchMode.value) selectedIds.value = new Set();
  libraryMenuOpen.value = false;
}

const allLoadedSelected = computed(() =>
  items.value.length > 0 && items.value.every((it) => selectedIds.value.has(it.id))
);

function toggleSelectAll() {
  if (allLoadedSelected.value) {
    selectedIds.value = new Set();
  } else {
    selectedIds.value = new Set(items.value.map((it) => it.id));
  }
}

function openDetail(id) {
  emit("open", id);
}

function clearFilters() {
  // Only suppress the redundant debounced query load when the three select
  // filters actually changed (they trigger an immediate load themselves).
  // If the query was the only active filter, its own debounced load is the
  // single fetch we want to keep.
  const queryChanged = query.value !== "";
  const selectsChanged = platform.value !== "" || category.value !== "" || dateRange.value !== "";
  query.value = "";
  platform.value = "";
  category.value = "";
  dateRange.value = "";
  if (queryChanged && selectsChanged) skipNextDebounce = true;
}

const exporting = ref(false);
const deleting = ref(false);

async function deleteSelected() {
  if (selectedIds.value.size === 0 || deleting.value) return;
  deleting.value = true;
  const confirmed = await confirmDialog({
    title: "删除选中记录",
    message: `将永久删除选中的 ${selectedIds.value.size} 项记录（当前共加载 ${items.value.length} 项，库内共 ${total.value} 项），此操作不可撤销。如需删除全部 ${total.value} 项，请改用“清空所有”。`,
    okText: "删除",
  });
  if (!confirmed) {
    deleting.value = false;
    return;
  }

  try {

    await deleteAnalyses(Array.from(selectedIds.value));
    notify("删除成功", "success");
    selectedIds.value = new Set();
    await load();
    emit("changed");
  } catch (e) {
    reportError("Delete selected failed:", e);
    notify("删除失败: " + e.message, "error");
  } finally {
    deleting.value = false;
  }
}

async function deleteOne(id) {
  const confirmed = await confirmDialog({
    title: "删除记录",
    message: "将永久删除这条分析记录，此操作不可撤销。",
    okText: "删除",
  });
  if (!confirmed) return;
  try {
    await deleteAnalyses([id]);
    notify("删除成功", "success");
    await load();
    emit("changed");
  } catch (e) {
    reportError("Delete one failed:", e);
    notify("删除失败: " + e.message, "error");
  }
}

async function clearAll() {
  const confirmed = await confirmDialog({
    title: "清空所有记录",
    message: "将永久删除所有分析结果，此操作不可撤销。",
    okText: "清空",
  });
  if (!confirmed) return;
  try {
    await clearAllAnalyses();
    notify("记录已清空", "success");
    await load();
    emit("changed");
  } catch (e) {
    reportError("Clear all failed:", e);
    notify("操作失败: " + e.message, "error");
  }
}

async function exportSelected() {
  if (selectedIds.value.size === 0 || exporting.value) return;
  exporting.value = true;
  try {
    const blob = await exportBatch(Array.from(selectedIds.value), exportFormat.value);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `vidsight_batch_export_${new Date().toISOString().slice(0,10)}.zip`;
    a.click();
    URL.revokeObjectURL(url);
    notify(`已导出 ${selectedIds.value.size} 条记录`, "success");
  } catch (e) {
    notify("导出失败: " + e.message, "error");
  } finally {
    exporting.value = false;
  }
}

function onSlashKey(e) {
  if (e.key === '/' && !['INPUT', 'TEXTAREA'].includes(e.target.tagName)) {
    e.preventDefault();
    searchInputRef.value?.focus();
  }
}
function onLibraryDocumentClick(e) {
  if (libraryActionMenuRef.value && !libraryActionMenuRef.value.contains(e.target)) {
    libraryMenuOpen.value = false;
  }
}
onMounted(() => document.addEventListener('keydown', onSlashKey));
onUnmounted(() => document.removeEventListener('keydown', onSlashKey));
onMounted(() => document.addEventListener('click', onLibraryDocumentClick));
onUnmounted(() => document.removeEventListener('click', onLibraryDocumentClick));
</script>

<template>
  <div class="lib-header">
    <div>
      <span class="vs-eyebrow">内容库</span>
      <h1 style="font-size: 24px; font-weight: 600; margin-top: 4px;">
        管理你的视频知识。
      </h1>
    </div>
    <div style="display: flex; gap: 8px;">
      <button
        class="vs-btn"
        :class="{ primary: batchMode }"
        @click="toggleBatchMode"
      >
        <span class="material-symbols-outlined mi-sm">{{ batchMode ? "close" : "checklist" }}</span>
        {{ batchMode ? "取消选择" : "批量管理" }}
      </button>
      <button
        v-if="batchMode"
        class="vs-btn"
        @click="toggleSelectAll"
      >
        <span class="material-symbols-outlined mi-sm">{{ allLoadedSelected ? "deselect" : "select_all" }}</span>
        {{ allLoadedSelected ? "取消全选" : "全选本页" }}
      </button>
      <select
        v-if="batchMode && selectedIds.size > 0"
        v-model="exportFormat"
        class="vs-select"
      >
        <option value="markdown">
          Markdown
        </option>
        <option value="srt">
          SRT 字幕
        </option>
        <option value="vtt">
          VTT 字幕
        </option>
        <option value="text">
          纯文本
        </option>
      </select>
      <button
        v-if="batchMode && selectedIds.size > 0"
        class="vs-btn"
        :disabled="exporting"
        @click="exportSelected"
      >
        <span class="material-symbols-outlined mi-sm">download</span>
        {{ exporting ? '导出中...' : '导出选中' }} ({{ selectedIds.size }})
      </button>
      <button
        v-if="selectedIds.size > 0"
        class="vs-btn danger"
        :disabled="deleting"
        @click="deleteSelected"
      >
        <span class="material-symbols-outlined mi-sm">delete</span>
        {{ deleting ? '删除中...' : '删除选中' }} ({{ selectedIds.size }})
      </button>
      <div
        ref="libraryActionMenuRef"
        class="vs-action-menu"
      >
        <button
          id="btn-library-more"
          class="vs-btn ghost icon"
          type="button"
          aria-label="更多内容库操作"
          :aria-expanded="String(libraryMenuOpen)"
          @click.stop="libraryMenuOpen = !libraryMenuOpen"
        >
          <span class="material-symbols-outlined">more_vert</span>
        </button>
        <div
          class="vs-menu-pop"
          :class="{ hidden: !libraryMenuOpen }"
          role="menu"
        >
          <button
            class="vs-btn danger ghost danger-menu-item"
            type="button"
            @click="libraryMenuOpen = false; clearAll()"
          >
            <span class="material-symbols-outlined mi-sm">delete_sweep</span>
            清空全部记录
          </button>
        </div>
      </div>
    </div>
  </div>

  <div class="lib-filters">
    <div class="lib-search-wrapper">
      <span
        v-if="loading"
        class="vs-spin lib-search-icon"
        style="width: 14px; height: 14px; border-width: 2px;"
      />
      <span
        v-else
        class="material-symbols-outlined lib-search-icon"
      >search</span>
      <input
        ref="searchInputRef"
        v-model="query"
        type="text"
        class="vs-url"
        style="width: 100%; padding: 10px 12px 10px 40px;"
        :aria-label="'搜索内容库'"
        placeholder="搜索标题、作者、描述或摘要关键词..."
      >
    </div>
    <select
      v-model="platform"
      class="vs-url lib-select"
    >
      <option value="">
        所有平台
      </option>
      <option value="bilibili">
        B站
      </option>
      <option value="youtube">
        YouTube
      </option>
      <option value="douyin">
        抖音
      </option>
      <option value="xiaohongshu">
        小红书
      </option>
      <option value="twitter">
        X / Twitter
      </option>
      <option value="zhihu">
        知乎
      </option>
      <option value="weixin">
        微信
      </option>
      <option value="netease">
        网易云音乐
      </option>
      <option value="asr">
        本地转写
      </option>
    </select>
    <select
      v-model="category"
      class="vs-url lib-select"
    >
      <option
        v-for="opt in CATEGORY_OPTIONS"
        :key="opt"
        :value="opt"
      >
        {{ opt || "所有分类" }}
      </option>
    </select>
    <select
      v-model="dateRange"
      class="vs-url lib-select"
    >
      <option value="">
        所有时间
      </option>
      <option value="today">
        今天
      </option>
      <option value="3days">
        最近 3 天
      </option>
      <option value="7days">
        最近一周
      </option>
      <option value="30days">
        最近一月
      </option>
    </select>
    <select
      v-model="sortOrder"
      class="vs-select"
      aria-label="排序方式"
      @change="load"
    >
      <option value="newest">
        最新优先
      </option>
      <option value="oldest">
        最早优先
      </option>
    </select>
  </div>

  <div
    v-if="loading"
    class="vs-recent-grid"
  >
    <div
      v-for="n in 6"
      :key="n"
      class="vs-card skeleton-card"
    >
      <div class="skeleton-thumb" />
      <div
        class="skeleton-line"
        style="width: 70%;"
      />
      <div
        class="skeleton-line"
        style="width: 40%;"
      />
    </div>
  </div>
  <div
    v-else-if="items.length > 0"
    style="flex: 1; overflow-y: auto; padding-bottom: 20px; display: flex; flex-direction: column; gap: 16px;"
  >
    <div class="vs-recent-grid">
      <LibraryCard
        v-for="it in items"
        :key="it.id"
        :item="it"
        :batch-mode="batchMode"
        :selected="selectedIds.has(it.id)"
        @open="openDetail(it.id)"
        @toggle-select="toggleSelect(it.id)"
        @filter-keyword="query = $event"
        @delete="deleteOne(it.id)"
      />
    </div>
    <button
      v-if="items.length < total"
      class="vs-btn"
      style="align-self: center;"
      :disabled="loadingMore"
      @click="loadMore"
    >
      <span
        v-if="loadingMore"
        class="vs-spin"
        style="border-top-color: currentColor; width: 12px; height: 12px; margin-right: 4px;"
      />
      {{ loadingMore ? '加载中...' : `加载更多（已显示 ${items.length} / ${total}）` }}
    </button>
  </div>
  <VidsightEmpty
    v-else-if="hasActiveFilter"
    icon="inventory_2"
    title="没有找到匹配的记录"
    message="试试其他关键词，或清除当前筛选。"
  >
    <template #actions>
      <button
        id="btn-library-clear-filters"
        class="vs-btn sm"
        type="button"
        @click="clearFilters"
      >
        清除筛选
      </button>
    </template>
  </VidsightEmpty>
  <VidsightEmpty
    v-else
    icon="video_library"
    title="还没有任何记录"
  >
    <template #actions>
      <a
        id="btn-library-go-home"
        class="vs-btn sm primary"
        href="#/"
      >回到首页，开始你的第一条解析</a>
    </template>
  </VidsightEmpty>
</template>
