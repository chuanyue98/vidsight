<script setup>
import { ref, shallowRef, computed, watch, onMounted, onUnmounted } from "vue";
import LibraryCard from "./LibraryCard.vue";
import LibraryOrganizer from "./LibraryOrganizer.vue";
import VidsightEmpty from "./VidsightEmpty.vue";
import {
  CATEGORY_OPTIONS,
} from "../lib/content.js";
import { listAnalyses, deleteAnalyses, clearAllAnalyses, exportBatch, fetchJson } from "../lib/api.js";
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
const favorite = ref(false);
const folder = ref("");
const tag = ref("");
const organization = ref({ folders: [], tags: [] });
const editing = ref([]);
const saving = ref(false);
const saveError = ref("");
const optionsFailed = ref(false);
let optionsSeq = 0;
const sortOrder = ref("newest");
const batchMode = ref(false);
const selectedIds = ref(new Set());
const exportFormat = ref("markdown");
const libraryMenuOpen = ref(false);
const libraryActionMenuRef = ref(null);

const total = ref(0);
const offset = ref(0);
const loading = ref(true);
const loadFailed = ref(false);
const loadingMore = ref(false);
const PAGE_SIZE = 60;
let requestSeq = 0;

const hasActiveFilter = computed(() => Boolean(
  query.value.trim() || platform.value || category.value || dateRange.value || favorite.value || folder.value || tag.value
));
const filters = computed(() => ({
  q: query.value,
  favorite: favorite.value || undefined,
  folder: folder.value,
  tag: tag.value,
  source: platform.value,
  category: category.value,
  date_range: dateRange.value,
  sort_order: sortOrder.value,
  limit: PAGE_SIZE,
}));
const loadedFilters = shallowRef(null);

// Keep a selected filter visible even after moving its last record out of the group.
function withSelected(options, selected) {
  return selected && !options.includes(selected) ? [...options, selected] : options;
}
const folders = computed(() => withSelected(organization.value.folders, folder.value));
const tags = computed(() => withSelected(organization.value.tags, tag.value));

async function load() {
  const seq = ++requestSeq;
  loading.value = true;
  loadFailed.value = false;
  loadingMore.value = false;
  selectedIds.value = new Set();
  const requestedFilters = filters.value;
  try {
    const data = await listAnalyses({ ...requestedFilters, offset: 0 });
    if (seq !== requestSeq || requestedFilters !== filters.value) return;
    loadedFilters.value = requestedFilters;
    items.value = data.items || [];
    total.value = data.total || 0;
    offset.value = items.value.length;
  } catch (e) {
    if (seq !== requestSeq || requestedFilters !== filters.value) return;
    loadFailed.value = true;
    reportError("Load library full failed:", e);
    notify("无法加载内容库", "error");
  } finally {
    if (seq === requestSeq) loading.value = false;
  }
}

async function loadMore() {
  const requestedFilters = filters.value;
  if (loading.value || loadingMore.value || requestedFilters !== loadedFilters.value || items.value.length >= total.value) return;
  const seq = ++requestSeq;
  loadingMore.value = true;
  try {
    const data = await listAnalyses({ ...requestedFilters, offset: offset.value });
    if (seq !== requestSeq || requestedFilters !== filters.value) return;
    items.value = [...items.value, ...(data.items || [])];
    total.value = data.total || total.value;
    offset.value = items.value.length;
  } catch (e) {
    if (seq !== requestSeq || requestedFilters !== filters.value) return;
    reportError("Load more failed:", e);
    notify("加载更多失败", "error");
  } finally {
    if (seq === requestSeq) loadingMore.value = false;
  }
}

async function loadOptions() {
  const seq = ++optionsSeq;
  try {
    const options = await fetchJson("/api/organization");
    if (seq !== optionsSeq) return;
    organization.value = options;
    optionsFailed.value = false;
  } catch (e) {
    if (seq !== optionsSeq) return;
    reportError("Load library organization failed:", e);
    optionsFailed.value = true;
  }
}

function refresh() {
  if (props.active) loadOptions();
  return load();
}

watch(() => props.active, (active) => {
  if (active) refresh();
  else editing.value = [];
}, { immediate: true });
watch(() => store.libraryRefreshTick, refresh);

// Debounce only typing. Changing a select or clearing multiple fields loads once immediately.
const debouncedLoad = debounce(load, 300);
watch(filters, (next, prev, onCleanup) => {
  if (Object.keys(next).some((key) => key !== "q" && next[key] !== prev[key])) {
    load();
    return;
  }
  debouncedLoad();
  onCleanup(() => debouncedLoad.cancel());
});

function openOrganizer(records) {
  editing.value = records;
  saveError.value = "";
}

async function saveOrganization(records, changes) {
  if (saving.value || !records.length) return;
  const ids = records.map((item) => item.id);
  const seq = requestSeq;
  saving.value = true;
  saveError.value = "";
  try {
    await fetchJson("/api/organization", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids, ...changes }),
    }, "保存分类失败");
    if (editing.value.length) {
      editing.value = [];
      notify(`已更新 ${ids.length} 项分类`, "success");
      loadOptions();
    }
    // A favorite toggle outside the favorites view cannot affect ordering or pagination.
    if (seq === requestSeq && !favorite.value && !batchMode.value &&
        changes.favorite !== undefined && Object.keys(changes).length === 1) {
      records[0].favorite = changes.favorite;
    } else {
      if (changes.pinned !== undefined) emit("changed", []); // Sidebar refresh, no deleted IDs.
      await load();
    }
  } catch (e) {
    if (editing.value.length) saveError.value = e.message;
    else notify("更新失败：" + e.message, "error");
  } finally {
    saving.value = false;
  }
}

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
  query.value = "";
  platform.value = "";
  category.value = "";
  dateRange.value = "";
  favorite.value = false;
  folder.value = "";
  tag.value = "";
}

const exporting = ref(false);
const deleting = ref(false);

async function deleteSelected() {
  if (selectedIds.value.size === 0 || deleting.value) return;
  const ids = [...selectedIds.value];
  deleting.value = true;
  try {
    const confirmed = await confirmDialog({
      title: "删除选中记录",
      message: `将永久删除选中的 ${ids.length} 项记录（当前共加载 ${items.value.length} 项，库内共 ${total.value} 项），此操作不可撤销。如需删除全部 ${total.value} 项，请改用“清空所有”。`,
      okText: "删除",
    });
    if (!confirmed) return;

    await deleteAnalyses(ids);
    notify("删除成功", "success");
    emit("changed", ids);
    await refresh();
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
    emit("changed", [id]);
    await refresh();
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
    emit("changed", null);
    await refresh();
  } catch (e) {
    reportError("Clear all failed:", e);
    notify("操作失败: " + e.message, "error");
  }
}

async function exportSelected() {
  if (selectedIds.value.size === 0 || exporting.value) return;
  const ids = [...selectedIds.value];
  exporting.value = true;
  try {
    const blob = await exportBatch(ids, exportFormat.value);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `vidsight_batch_export_${new Date().toISOString().slice(0,10)}.zip`;
    a.click();
    URL.revokeObjectURL(url);
    notify(`已导出 ${ids.length} 条记录`, "success");
  } catch (e) {
    notify("导出失败: " + e.message, "error");
  } finally {
    exporting.value = false;
  }
}

function onSlashKey(e) {
  if (
    props.active && e.key === "/" && !e.metaKey && !e.ctrlKey && !e.altKey &&
    !["INPUT", "TEXTAREA", "SELECT"].includes(e.target?.tagName) && !e.target?.isContentEditable
  ) {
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
    <h1 class="library-title">
      内容库
    </h1>
    <div class="library-actions">
      <slot
        v-if="!batchMode"
        name="knowledge"
      />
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
        :disabled="loading || loadFailed || loadedFilters !== filters || items.length === 0"
        @click="toggleSelectAll"
      >
        <span class="material-symbols-outlined mi-sm">{{ allLoadedSelected ? "deselect" : "select_all" }}</span>
        {{ allLoadedSelected ? "取消全选" : "全选本页" }}
      </button>
      <button
        v-if="batchMode && selectedIds.size"
        type="button"
        class="vs-btn"
        :disabled="saving || deleting || loadedFilters !== filters"
        @click="openOrganizer(items.filter((it) => selectedIds.has(it.id)))"
      >
        <span class="material-symbols-outlined mi-sm">drive_file_move</span>
        批量分类 ({{ selectedIds.size }})
      </button>
      <select
        v-if="batchMode && selectedIds.size > 0"
        v-model="exportFormat"
        class="vs-select"
        aria-label="批量导出格式"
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
        title="打包选中记录的摘要、原文或字幕，不含媒体文件"
        @click="exportSelected"
      >
        <span class="material-symbols-outlined mi-sm">download</span>
        {{ exporting ? '导出中...' : '导出 ZIP' }} ({{ selectedIds.size }})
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

  <div
    class="library-index"
    aria-label="快捷筛选"
  >
    <button
      type="button"
      class="vs-btn ghost sm"
      :aria-pressed="category === '待读链接'"
      @click="category = category === '待读链接' ? '' : '待读链接'"
    >
      待读链接
    </button>
    <button
      class="vs-btn ghost sm"
      type="button"
      :aria-pressed="favorite"
      @click="favorite = !favorite"
    >
      <span
        class="material-symbols-outlined mi-sm"
        aria-hidden="true"
      >star</span>只看收藏
    </button>
    <span
      v-if="!loading && !loadFailed"
      role="status"
    >{{ total }} 条{{ hasActiveFilter ? '匹配记录' : '记录' }}</span>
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
        aria-label="搜索内容库"
        maxlength="256"
        placeholder="搜索标题、作者、描述、摘要或正文"
      >
    </div>
    <select
      v-model="platform"
      class="vs-url lib-select"
      aria-label="筛选平台"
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
      <option value="xiaoyuzhou">
        小宇宙
      </option>
      <option value="apple_podcasts">
        Apple 播客
      </option>
      <option value="rss">
        RSS
      </option>
      <option value="github">
        GitHub
      </option>
      <option value="threads">
        Threads
      </option>
      <option value="instagram">
        Instagram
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
      aria-label="筛选分类"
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
      aria-label="筛选时间"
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
    >
      <option value="newest">
        最新优先
      </option>
      <option value="oldest">
        最早优先
      </option>
    </select>
    <div class="organization-filters">
      <select
        v-model="folder"
        class="vs-select"
        aria-label="筛选文件夹"
      >
        <option value="">
          所有文件夹
        </option>
        <option
          v-for="name in folders"
          :key="name"
          :value="name"
        >
          {{ name }}
        </option>
      </select>
      <select
        v-model="tag"
        class="vs-select"
        aria-label="筛选标签"
      >
        <option value="">
          所有标签
        </option>
        <option
          v-for="name in tags"
          :key="name"
          :value="name"
        >
          {{ name }}
        </option>
      </select>
      <button
        v-if="optionsFailed"
        class="vs-btn sm"
        type="button"
        @click="loadOptions"
      >
        重新加载文件夹和标签
      </button>
      <button
        v-if="hasActiveFilter"
        class="vs-btn ghost sm"
        type="button"
        @click="clearFilters"
      >
        清除筛选
      </button>
    </div>
  </div>
  <LibraryOrganizer
    v-if="editing.length"
    :items="editing"
    :batch="batchMode"
    :options="organization"
    :saving="saving"
    :error="saveError"
    @cancel="editing = []"
    @save="saveOrganization(editing, $event)"
  />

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
  <VidsightEmpty
    v-else-if="loadFailed"
    icon="error_outline"
    title="无法加载内容库"
  >
    <template #actions>
      <button
        id="btn-library-retry"
        class="vs-btn sm"
        type="button"
        @click="load"
      >
        重试
      </button>
    </template>
  </VidsightEmpty>
  <div
    v-else-if="items.length > 0"
    style="flex: 1; overflow-y: auto; padding-bottom: 20px; display: flex; flex-direction: column; gap: 16px;"
  >
    <div class="vs-recent-grid">
      <LibraryCard
        v-for="it in items"
        :key="it.id"
        :item="it"
        :query="loadedFilters?.q || ''"
        :saving="saving"
        :batch-mode="batchMode"
        :selected="selectedIds.has(it.id)"
        @open="openDetail(it.id)"
        @organize="openOrganizer([it])"
        @update-organization="saveOrganization([it], $event)"
        @filter-tag="tag = $event"
        @filter-folder="folder = $event"
        @toggle-select="toggleSelect(it.id)"
        @filter-keyword="query = $event"
        @delete="deleteOne(it.id)"
      />
    </div>
    <button
      v-if="items.length < total"
      class="vs-btn"
      style="align-self: center;"
      :disabled="loadingMore || loadedFilters !== filters"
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

<style scoped>
.lib-header, .lib-filters, .organization-filters, .library-actions {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px;
}
.library-title { font-size: 24px; font-weight: 600; margin: 0; }
.lib-header { margin-bottom: 16px; }
.library-actions { max-width: 100%; }
.library-index { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
.library-index [aria-pressed=true] { background: var(--accent-tint); color: var(--accent-hi); }
.library-index [role=status] { margin-left: auto; color: var(--fg-muted); font-size: 12px; }
.lib-search-wrapper { flex: 1 1 240px; min-width: 0; }
.lib-filters .vs-url { color: var(--fg); font-size: 13px; }
.lib-filters .vs-select { font-family: inherit; min-height: 30px; max-width: min(220px, 100%); }
.organization-filters { flex-basis: 100%; min-width: 0; }
.vs-recent-grid { grid-template-columns: repeat(auto-fill, minmax(min(260px, 100%), 1fr)); }
@media (max-width: 720px) {
  .lib-header { margin-bottom: 10px; }
  .library-title { font-size: 20px; }
  .library-actions { gap: 4px; }
  .lib-filters { max-height: 35vh; overflow-y: auto; margin-bottom: 10px; gap: 6px; padding: 8px; }
  .lib-search-wrapper { flex-basis: 100%; }
  .organization-filters { display: contents; }
  .lib-filters select { flex: 1 1 100px; min-width: 0; padding: 6px; }
}
</style>
