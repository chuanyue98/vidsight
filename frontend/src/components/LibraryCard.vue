<script setup>
import { computed, ref, watch } from "vue";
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
});
const emit = defineEmits(["open", "toggle-select", "filter-keyword", "delete"]);

const imageUrl = computed(() => firstImage(props.item));
const imgError = ref(false);
watch(imageUrl, () => { imgError.value = false; });
function onImgError() {
  imgError.value = true;
  notifyImageLoadFailed();
}
const sourceLabel = computed(() => platformLabel(props.item));
const ownerLabel = computed(() => props.item.owner || platformLabel(props.item));
const pillLabel = computed(() => {
  if (isDocumentItem(props.item)) return categoryLabel(props.item);
  return formatDuration(props.item.duration);
});
const showCategory = computed(() => !isDocumentItem(props.item));
const category = computed(() => categoryLabel(props.item));
const overview = computed(() => props.item.overview || "");
const tags = computed(() => (props.item.keywords || []).slice(0, 3));
const expanded = ref(false);
const hasMoreText = computed(() => (props.item.overview || "").length > 120);
const displayText = computed(() => {
  if (expanded.value || !hasMoreText.value) return props.item.overview || "";
  return (props.item.overview || "").slice(0, 120) + "…";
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
      {{ displayTitle(item) }}
    </div>
    <div
      v-if="showCategory"
      class="rct"
      style="font-size:11px; color:var(--fg-muted); margin-top:2px;"
    >
      {{ category }}
    </div>
    <div
      v-if="overview"
      class="rp"
      :class="{ expanded }"
      @click.stop="expanded = !expanded"
    >
      {{ displayText }}
      <span
        v-if="hasMoreText"
        class="expand-toggle"
      >
        {{ expanded ? '收起' : '展开' }}
      </span>
    </div>
    <div
      v-if="tags.length"
      class="rk"
    >
      <span
        v-for="k in tags"
        :key="k"
        class="vs-tag-inline sm"
        :style="batchMode ? '' : 'cursor:pointer;'"
        @click.stop="!batchMode && emit('filter-keyword', k)"
      ><span class="hash">#</span>{{ k }}</span>
    </div>
    <div class="rm">
      {{ formatDate(item.created_at) }} · {{ sourceLabel }} · @{{ ownerLabel }}
    </div>
  </div>
</template>
