<script setup>
import { computed, ref, nextTick, watch } from "vue";
import { escapeHtml, formatDuration } from "../lib/content.js";
import { readingBridge } from "../lib/readingBridge.js";

const props = defineProps({
  transcript: {
    type: Object,
    default: null,
  },
  activeTab: {
    type: String,
    default: "",
  },
});

const searchQuery = ref("");
const debouncedQuery = ref("");
let searchDebounceHandle = null;

function onSearchInput() {
  clearTimeout(searchDebounceHandle);
  searchDebounceHandle = setTimeout(() => {
    debouncedQuery.value = searchQuery.value.trim().toLowerCase();
  }, 150);
}

function searchClass(text) {
  const q = debouncedQuery.value;
  if (!q) return {};
  const matches = text.toLowerCase().includes(q);
  return { "vs-search-match": matches, "vs-search-dim": !matches };
}

const blocks = computed(() => props.transcript?.blocks || []);

// Groups consecutive "image" blocks into one carousel entry so the template
// stays a flat v-for instead of a manual imperative DOM loop.
const renderableBlocks = computed(() => {
  const out = [];
  const list = blocks.value;
  for (let i = 0; i < list.length; i++) {
    const b = list[i];
    if (!b || !b.type) continue;
    if (b.type === "image") {
      const srcs = [];
      while (i < list.length && list[i] && list[i].type === "image") {
        if (list[i].src) srcs.push(list[i].src);
        i++;
      }
      i--;
      if (srcs.length > 0) out.push({ kind: "carousel", srcs });
      continue;
    }
    out.push({ kind: "text", type: b.type, level: b.level, text: b.text });
  }
  return out;
});

const lines = computed(() => props.transcript?.lines || []);

// Groups lines into paragraphs of up to 5, same as the previous imperative
// renderReadingMode grouping.
const paragraphs = computed(() => {
  const out = [];
  let current = [];
  lines.value.forEach((line, i) => {
    current.push(line);
    if (current.length >= 5 || i === lines.value.length - 1) {
      out.push(current);
      current = [];
    }
  });
  return out;
});

const activeParaIndex = ref(-1);
const activeLineIndex = ref(-1);
const autoScrollEnabled = ref(true);
const paragraphRefs = [];
// Reset collected refs and the line-scan cursor whenever the paragraph list
// changes shape, so a transcript with fewer paragraphs/lines than the
// previous one doesn't leave stale trailing ref entries pointing at detached
// elements, and doesn't leave `lastActiveLineIndex` pointing past the end of
// the new (shorter) `flatLines` array on the next `updatePlaybackTime` call.
watch(paragraphs, () => {
  paragraphRefs.length = 0;
  lastActiveLineIndex = -1;
});
let lastActiveLineIndex = -1;

// Flat list of every line across all paragraphs, in order, mirroring the
// previous `readingLines` cache, needed for the incremental scan below.
const flatLines = computed(() => paragraphs.value.flat());

function updatePlaybackTime(currentTime) {
  if (paragraphs.value.length === 0) return;

  let newActiveParaIndex = -1;
  for (let i = 0; i < paragraphs.value.length; i++) {
    if (currentTime >= paragraphs.value[i][0].start) {
      newActiveParaIndex = i;
    } else {
      break;
    }
  }
  if (newActiveParaIndex !== activeParaIndex.value) {
    activeParaIndex.value = newActiveParaIndex;
    if (autoScrollEnabled.value && (props.activeTab === "reading" || props.activeTab === "subs") && newActiveParaIndex >= 0) {
      nextTick(() => {
        const el = paragraphRefs[newActiveParaIndex];
        el?.scrollIntoView({ behavior: "smooth", block: "center" });
      });
    }
  }

  const lines = flatLines.value;
  if (lines.length > 0) {
    let idx = lastActiveLineIndex;
    while (idx + 1 < lines.length && currentTime >= lines[idx + 1].start) idx++;
    while (idx >= 0 && currentTime < lines[idx].start) idx--;
    lastActiveLineIndex = idx;
    activeLineIndex.value = idx;
  }
}

defineExpose({ updatePlaybackTime });

const hasBlocks = computed(() => blocks.value.length > 0);
const hasLines = computed(() => !hasBlocks.value && lines.value.length > 0);

function seek(seconds) {
  readingBridge.seekTo?.(seconds);
}
</script>

<template>
  <div>
    <div style="margin-bottom: 12px; position: relative;">
      <span class="material-symbols-outlined" style="position: absolute; left: 10px; top: 50%; transform: translateY(-50%); font-size: 16px; color: var(--fg-subtle);">search</span>
      <input
        v-model="searchQuery"
        @input="onSearchInput"
        type="text"
        class="vs-url vs-reading-search-input"
        style="width: 100%; padding: 6px 10px 6px 32px; font-size: 12.5px;"
        placeholder="在字幕中搜索..."
      />
    </div>
    <template v-if="hasBlocks">
      <template v-for="(item, i) in renderableBlocks" :key="i">
        <div v-if="item.kind === 'carousel'" class="vs-image-carousel">
          <img v-for="(src, j) in item.srcs" :key="j" :src="src" loading="lazy" referrerpolicy="no-referrer" />
        </div>
        <component
          v-else
          :is="item.type === 'heading' ? ('h' + Math.min(Math.max(item.level || 2, 1), 4)) : 'p'"
          class="vs-searchable-block"
          :class="searchClass(item.text)"
          :style="item.type === 'heading'
            ? 'font-weight:600; color:var(--fg); margin:20px 0 8px; line-height:1.4;'
            : 'color:var(--fg-2); line-height:1.8; margin:0 0 14px;'"
        >{{ item.text }}</component>
      </template>
    </template>

    <div v-else-if="hasLines">
      <label style="display: flex; align-items: center; gap: 8px; cursor: pointer; user-select: none; margin-bottom: 12px;">
        <input type="checkbox" v-model="autoScrollEnabled" style="accent-color: var(--accent);" />
        <span class="vs-mono" style="font-size: 11px; color: var(--fg-muted);">自动跟进播放进度</span>
      </label>
      <div
        v-for="(para, pi) in paragraphs"
        :key="pi"
        :ref="el => { if (el) paragraphRefs[pi] = el; }"
        class="vs-paragraph"
        :class="{ ...searchClass(para.map(l => l.text).join(' ')), active: pi === activeParaIndex }"
      >
        <div class="time-anchor" :data-time="para[0].start" @click="seek(para[0].start)">
          <span class="material-symbols-outlined" style="font-size:14px;">play_circle</span>
          {{ formatDuration(Math.floor(para[0].start)) }}
        </div>
        <div class="content">
          <span
            v-for="(l, li) in para"
            :key="li"
            class="rline"
            :class="{ 'line-active': flatLines.indexOf(l) === activeLineIndex }"
            :data-start="typeof l.start === 'number' ? l.start : 0"
            :title="`跳转到 ${formatDuration(Math.floor(typeof l.start === 'number' ? l.start : 0))}`"
            @click="seek(typeof l.start === 'number' ? l.start : 0)"
          >{{ l.text }}</span>
        </div>
      </div>
    </div>

    <div v-else style="padding:40px; text-align:center; color:var(--fg-muted);">无转写数据</div>
  </div>
</template>
