<script setup>
import { computed, h, ref, watch } from "vue";
import {
  categoryLabel,
  displayTitle,
  firstImage,
  formatDate,
  formatDuration,
  isDocumentItem,
  platformLabel,
} from "../lib/content.js";

import { openUrl, notifyImageLoadFailed, vLazyImg } from "../lib/ui.js";

const props = defineProps({
  item: { type: Object, required: true },
  batchMode: { type: Boolean, default: false },
  selected: { type: Boolean, default: false },
  query: { type: String, default: "" },
  saving: { type: Boolean, default: false },
});
const emit = defineEmits([
  "open", "toggle-select", "filter-keyword", "delete", "organize", "update-organization",
  "filter-tag", "filter-folder",
]);

const imageUrl = computed(() => firstImage(props.item));
const imgError = ref(false);
watch(imageUrl, () => { imgError.value = false; });
function onImgError() {
  imgError.value = true;
  notifyImageLoadFailed();
}
const isBookmark = computed(() => props.item.content_type === "bookmark");
const sourceLabel = computed(() => {
  if (isBookmark.value && props.item.platform === "unknown") return "网页链接";
  return platformLabel(props.item);
});
const ownerLabel = computed(() => props.item.owner || platformLabel(props.item));
const pillLabel = computed(() => {
  if (isDocumentItem(props.item)) return categoryLabel(props.item);
  return formatDuration(props.item.duration);
});
const showCategory = computed(() => !isDocumentItem(props.item));
const category = computed(() => categoryLabel(props.item));
const pattern = computed(() => {
  const literal = props.query.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return literal ? new RegExp(`(${literal})`, "i") : null;
});

// Captured matches are odd entries. Keep both source and query as text nodes, never HTML.
function Highlight({ text }) {
  if (!pattern.value) return text;
  return String(text).split(pattern.value).map((part, index) => index % 2 ? h("mark", part) : part);
}

const keywords = computed(() => {
  const words = props.item.keywords || [];
  if (!pattern.value) return words.slice(0, 3);
  return [...words].sort((a, b) => Number(pattern.value.test(b)) - Number(pattern.value.test(a))).slice(0, 3);
});
const expanded = ref(false);
const preview = computed(() => {
  const { overview, description, snippet } = props.item;
  if (pattern.value) {
    const match = [overview, description, snippet].find((s) => s && pattern.value.test(s));
    if (match) return match;
  }
  return overview || "";
});
const excerpt = computed(() => {
  const text = preview.value;
  const index = pattern.value ? text.search(pattern.value) : -1;
  const start = Math.max(0, index - 24);
  const end = start + Math.max(120, props.query.trim().length + 48);
  return (start ? "…" : "") + text.slice(start, end) + (end < text.length ? "…" : "");
});

function onCardClick() {
  if (props.batchMode) emit("toggle-select");
  else emit("open");
}

function openExport(format) {
  openUrl(`/api/analyses/${encodeURIComponent(props.item.id)}/export/${format}`);
}
</script>

<template>
  <div
    class="vs-recent-card lib-card"
    :class="{ 'is-document': isDocumentItem(item) }"
    style="cursor: pointer; position: relative;"
    role="button"
    :aria-label="displayTitle(item)"
    :tabindex="0"
    @click="onCardClick"
    @keydown.enter="(e) => e.target === e.currentTarget && onCardClick()"
    @keydown.space="(e) => { if (e.target === e.currentTarget) { e.preventDefault(); onCardClick(); } }"
  >
    <div class="thumb">
      <img
        v-if="imageUrl && !imgError"
        v-lazy-img="imageUrl"
        class="lib-thumb-img"
        alt=""
        referrerpolicy="no-referrer"
        @error="onImgError"
      >
      <div
        v-else
        class="lib-thumb-placeholder"
      >
        {{ sourceLabel }}
      </div>
      <span class="pill">{{ pillLabel }}</span>
      <div
        v-if="batchMode"
        class="lib-checkbox-wrapper"
        style="position:absolute; top:8px; left:8px; z-index:10;"
      >
        <input
          type="checkbox"
          class="lib-item-check"
          :checked="selected"
          :aria-label="`选择 ${displayTitle(item)}`"
          style="width:18px; height:18px; cursor:pointer;"
          @click.stop="emit('toggle-select')"
        >
      </div>
      <div
        v-else
        class="lib-card-actions"
      >
        <button
          class="lib-action-btn"
          title="原文"
          aria-label="原文"
          @click.stop="() => openUrl(props.item.source_url || props.item.embed_url)"
        >
          <span
            class="material-symbols-outlined"
            style="font-size:16px;"
          >open_in_new</span>
        </button>
        <button
          v-if="item.content_type !== 'bookmark'"
          class="lib-action-btn"
          title="导出 Markdown"
          aria-label="导出 Markdown"
          @click.stop="openExport('markdown')"
        >
          <span
            class="material-symbols-outlined"
            style="font-size:16px;"
          >description</span>
        </button>
        <button
          v-if="item.content_type !== 'bookmark'"
          class="lib-action-btn"
          title="导出字幕"
          aria-label="导出字幕"
          @click.stop="openExport('srt')"
        >
          <span
            class="material-symbols-outlined"
            style="font-size:16px;"
          >subtitles</span>
        </button>
        <button
          v-if="item.content_type !== 'bookmark'"
          class="lib-action-btn"
          title="导出文本"
          aria-label="导出文本"
          @click.stop="openExport('text')"
        >
          <span
            class="material-symbols-outlined"
            style="font-size:16px;"
          >article</span>
        </button>
        <button
          class="lib-action-btn"
          title="删除"
          aria-label="删除"
          @click.stop="emit('delete', item.id)"
        >
          <span
            class="material-symbols-outlined"
            style="font-size:16px;"
          >delete</span>
        </button>
      </div>
    </div>
    <div class="rt">
      <Highlight :text="displayTitle(item)" />
    </div>
    <div class="organize-row">
      <span class="rct">{{ showCategory ? category : '' }}</span>
      <template v-if="!batchMode">
        <button
          v-for="[key, label, icon] in [['favorite', '收藏', 'star'], ['pinned', '置顶', 'keep']]"
          :key="key"
          type="button"
          class="organize-button"
          :disabled="saving"
          :aria-pressed="!!item[key]"
          :aria-label="label"
          :title="item[key] ? '取消' + label : label"
          @click.stop="emit('update-organization', { [key]: !item[key] })"
        >
          <span class="material-symbols-outlined mi-md">{{ icon }}</span>
        </button>
        <button
          type="button"
          class="organize-button"
          title="编辑文件夹和标签"
          :disabled="saving"
          @click.stop="emit('organize')"
        >
          <span class="material-symbols-outlined mi-md">drive_file_move</span>分类
        </button>
      </template>
    </div>
    <div
      v-if="item.folder || item.tags?.length"
      class="user-labels"
    >
      <button
        v-if="item.folder"
        class="folder-link"
        type="button"
        :title="`文件夹：${item.folder}`"
        :disabled="batchMode"
        @click.stop="emit('filter-folder', item.folder)"
      >
        <span class="material-symbols-outlined mi-sm">folder</span>
        <Highlight :text="item.folder" />
      </button>
      <button
        v-for="tag in item.tags?.slice(0, 3)"
        :key="tag"
        type="button"
        :title="`标签：${tag}`"
        :disabled="batchMode"
        @click.stop="emit('filter-tag', tag)"
      >
        <Highlight :text="tag" />
      </button>
      <button
        v-if="item.tags?.length > 3"
        type="button"
        title="查看所有标签"
        :disabled="batchMode || saving"
        @click.stop="emit('organize')"
      >
        +{{ item.tags.length - 3 }}
      </button>
    </div>
    <div
      v-if="preview"
      class="rp"
      :class="{ expanded: expanded || pattern }"
      @click.stop="expanded = !expanded"
    >
      <Highlight :text="expanded ? preview : excerpt" />
      <span
        v-if="preview !== excerpt"
        class="expand-toggle"
      >
        {{ expanded ? '收起' : '展开' }}
      </span>
    </div>
    <div
      v-if="keywords.length"
      class="rk"
    >
      <span
        v-for="k in keywords"
        :key="k"
        class="vs-tag-inline sm"
        :style="batchMode ? '' : 'cursor:pointer;'"
        @click.stop="!batchMode && emit('filter-keyword', k)"
      ><span class="hash">#</span><Highlight :text="k" /></span>
    </div>
    <div class="rm">
      {{ formatDate(item.created_at) }} · {{ sourceLabel }}<template v-if="!isBookmark">
        · @<Highlight :text="ownerLabel" />
      </template>
    </div>
  </div>
</template>

<style scoped>
.lib-card { min-width: 0; overflow-wrap: anywhere; }
.lib-card :deep(mark) { background: var(--signal-8); color: var(--signal-0); border-radius: 2px; }
.lib-card:focus-within .lib-card-actions { opacity: 1; }
@media (hover: none) {
  .lib-card .lib-card-actions { opacity: 1; top: 8px; bottom: auto; }
  .lib-card .lib-action-btn { width: 40px; height: 40px; }
}
.organize-row, .user-labels { display: flex; align-items: center; gap: 4px; }
.organize-row { margin-block: -4px; }
.rct { flex: 1; font-size: 11px; color: var(--fg-muted); }
.organize-button, .user-labels button {
  color: var(--fg-3); background: transparent; border: 0; border-radius: 5px; font-size: 12px;
}
.organize-button { display: inline-flex; align-items: center; gap: 3px; padding: 6px; }
.organize-button:hover, .organize-button[aria-pressed="true"] {
  background: var(--accent-tint); color: var(--accent-hi);
}
.organize-button[aria-pressed="true"] span { font-variation-settings: 'FILL' 1; }
.user-labels { flex-wrap: wrap; }
.user-labels button {
  background: var(--bg-hover); padding: 3px 6px; font-size: 11px; max-width: 100%;
  overflow: hidden; white-space: nowrap; text-overflow: ellipsis;
}
.user-labels .folder-link { background: var(--accent-tint); color: var(--accent-hi); }
.folder-link span { vertical-align: middle; }
.user-labels button:enabled:hover { text-decoration: underline; }
</style>
