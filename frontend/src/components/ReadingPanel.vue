<script setup>
import { computed, ref, nextTick, watch, onMounted, onUnmounted } from "vue";
import { formatDuration } from "../lib/content.js";
import { useAppStore } from "../stores/app.js";

const store = useAppStore();
const emit = defineEmits(["seek"]);
import { notify, confirmDialog } from "../lib/ui.js";
import { proofreadSubtitles } from "../lib/api.js";
import { debounce } from "../lib/debounce.js";
import ImageCarousel from "./ImageCarousel.vue";

const props = defineProps({
  transcript: {
    type: Object,
    default: null,
  },
  activeTab: {
    type: String,
    default: "",
  },
  citationLine: { type: Number, default: -1 },
});

const searchInputRef = ref(null);
const searchQuery = ref("");
const debouncedQuery = ref("");

const onSearchInput = debounce(() => {
  debouncedQuery.value = searchQuery.value.trim().toLowerCase();
}, 150);

function searchClass(text) {
  const q = debouncedQuery.value;
  if (!q) return {};
  const matches = (text || "").toLowerCase().includes(q);
  return { "vs-search-match": matches, "vs-search-dim": !matches };
}

const lines = computed(() => props.transcript?.lines || []);
const blocks = computed(() => {
  const saved = props.transcript?.blocks;
  if (saved?.length) return saved;
  if (lines.value.length) return [];
  const text = props.transcript?.plain_text?.trim();
  return text ? text.split(/\r?\n/).filter((line) => line.trim()).map((line) => ({ type: "text", text: line })) : [];
});

const ocrBlock = computed(() => blocks.value.find(b => b && b.type === "ocr_text"));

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
    if (b.type === "ocr_text") continue;
    out.push({ kind: "text", type: b.type, level: b.level, text: b.text });
  }
  return out;
});

const PARAGRAPH_SIZE = 5;

// Groups lines into paragraphs of up to PARAGRAPH_SIZE, same as the previous
// imperative renderReadingMode grouping.
const paragraphs = computed(() => {
  const out = [];
  let current = [];
  lines.value.forEach((line, i) => {
    current.push(line);
    if (current.length >= PARAGRAPH_SIZE || i === lines.value.length - 1) {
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
let lastActiveLineIndex = -1;
// Reset collected refs and the line-scan cursor whenever the paragraph list
// changes shape, so a transcript with fewer paragraphs/lines than the
// previous one doesn't leave stale trailing ref entries pointing at detached
// elements, and doesn't leave `lastActiveLineIndex` pointing past the end of
// the new (shorter) `flatLines` array on the next `updatePlaybackTime` call.
watch(paragraphs, () => {
  paragraphRefs.length = 0;
  lastActiveLineIndex = -1;
  activeParaIndex.value = -1;
  activeLineIndex.value = -1;
});
watch(() => store.readingVideoId, () => {
  onSearchInput.cancel?.();
  searchQuery.value = "";
  debouncedQuery.value = "";
  currentMatchPos.value = -1;
  activeParaIndex.value = -1;
  activeLineIndex.value = -1;
  lastActiveLineIndex = -1;
});

// Flat list of every line across all paragraphs, in order, mirroring the
// previous `readingLines` cache, needed for the incremental scan below.
const flatLines = computed(() => paragraphs.value.flat());

function updatePlaybackTime(currentTime) {
  if (currentTime == null || paragraphs.value.length === 0) return;

  let newActiveParaIndex = -1;
  for (let i = 0; i < paragraphs.value.length; i++) {
    const para = paragraphs.value[i];
    if (!para || !para[0] || para[0].start == null) continue;
    if (currentTime >= para[0].start) {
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
    while (idx + 1 < lines.length && lines[idx + 1]?.start != null && currentTime >= lines[idx + 1].start) idx++;
    while (idx >= 0 && lines[idx]?.start != null && currentTime < lines[idx].start) idx--;
    lastActiveLineIndex = idx;
    activeLineIndex.value = idx;
  }
}

const isProofreading = ref(false);
const proofreadingVideoId = ref(null);

async function requestProofread() {
  if (isProofreading.value) return;
  const videoId = store.readingVideoId;
  if (!videoId) return;

  const ok = await confirmDialog({
    title: "AI 字幕校对",
    message: "确定开始 AI 字幕校对吗？这会使用大模型对当前识别的字幕做纠错和润色，可能需要 10-30 秒时间。",
    okText: "开始校对",
    danger: false,
  });
  if (!ok) return;

  isProofreading.value = true;
  proofreadingVideoId.value = videoId;
  store.isProofreading = true;
  store.proofreadingTargetId = videoId;
  notify("正在进行 AI 字幕校对，请稍候...", "info");

  try {
    const res = await proofreadSubtitles(videoId);
    if (res.status === "ok") {
      notify("字幕校对完成", "success");
    } else {
      notify("字幕校对失败", "error");
    }
  } catch (err) {
    notify(`字幕校对错误: ${err.message}`, "error");
  } finally {
    isProofreading.value = false;
    proofreadingVideoId.value = null;
    store.isProofreading = false;
    store.proofreadingTargetId = null;
  }
}

// External entry point used by WorkbenchPanel when the user clicks a keyword
// tag. We bypass the input debounce so the match counter and highlights feel
// instant, and we wait for the next tick before scrolling so the tab swap has
// finished laying out the searchable blocks.
function setSearchQuery(query) {
  const q = (query || "").trim();
  searchQuery.value = q;
  debouncedQuery.value = q.toLowerCase();
  if (q) {
    nextTick(() => {
      // Reset to the first match so the prev/next nav shows a sensible count
      // immediately after the click.
      currentMatchPos.value = matchPositions.value.length ? 0 : -1;
      scrollToCurrentMatch();
    });
  }
}

defineExpose({ updatePlaybackTime, requestProofread, isProofreading, proofreadingVideoId, setSearchQuery });

const TEXT_BLOCK_TYPES = new Set(["text", "heading", "code", "quote"]);

const hasBlocks = computed(() => blocks.value.length > 0);
const hasLines = computed(() => !hasBlocks.value && lines.value.length > 0);

const splitImages = computed(() => blocks.value.filter(b => b && b.type === "image" && b.src).map(b => b.src));
const splitTextBlocks = computed(() => blocks.value.filter(b => b && TEXT_BLOCK_TYPES.has(b.type)));
const splitLayout = computed(() => splitImages.value.length > 0 && splitTextBlocks.value.length > 0);

const blockRefs = [];
watch(renderableBlocks, () => { blockRefs.length = 0; });
watch([splitLayout, splitTextBlocks], () => { blockRefs.length = 0; });

const matchPositions = computed(() => {
  const q = debouncedQuery.value;
  const positions = [];
  if (!q) return positions;
  if (splitLayout.value) {
    splitTextBlocks.value.forEach((b, i) => {
      if ((b.text || "").toLowerCase().includes(q)) positions.push(i);
    });
  } else if (hasBlocks.value) {
    renderableBlocks.value.forEach((b, i) => {
      if (b.kind === "text" && (b.text || "").toLowerCase().includes(q)) positions.push(i);
    });
  } else {
    paragraphs.value.forEach((para, i) => {
      if (para.map((l) => l.text).join(" ").toLowerCase().includes(q)) positions.push(i);
    });
  }
  return positions;
});

const currentMatchPos = ref(-1);
watch(matchPositions, (positions) => {
  currentMatchPos.value = positions.length ? 0 : -1;
});

const matchCountLabel = computed(() =>
  currentMatchPos.value >= 0 ? `${currentMatchPos.value + 1} / ${matchPositions.value.length}` : ""
);

function scrollToCurrentMatch() {
  const blockIndex = matchPositions.value[currentMatchPos.value];
  if (blockIndex === undefined) return;
  nextTick(() => {
    const el = hasBlocks.value ? blockRefs[blockIndex] : paragraphRefs[blockIndex];
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
  });
}

function gotoMatch(delta) {
  const count = matchPositions.value.length;
  if (count === 0) return;
  currentMatchPos.value = (currentMatchPos.value + delta + count) % count;
  scrollToCurrentMatch();
}

function seek(seconds) {
  emit("seek", seconds);
}

function onSlashKey(e) {
  const tag = e.target?.tagName;
  if (
    e.key === "/" &&
    !e.metaKey &&
    !e.ctrlKey &&
    !e.altKey &&
    store.activeScreen === "workbench" &&
    ["reading", "subs"].includes(props.activeTab) &&
    !["INPUT", "TEXTAREA", "SELECT"].includes(tag) &&
    !e.target?.isContentEditable
  ) {
    e.preventDefault();
    searchInputRef.value?.focus();
  }
}
onMounted(() => document.addEventListener("keydown", onSlashKey));
onUnmounted(() => {
  onSearchInput.cancel?.();
  document.removeEventListener("keydown", onSlashKey);
});
</script>

<template>
  <div>
    <div style="margin-bottom: 12px; position: relative;">
      <span
        class="material-symbols-outlined"
        style="position: absolute; left: 10px; top: 50%; transform: translateY(-50%); font-size: 16px; color: var(--fg-subtle);"
      >search</span>
      <input
        ref="searchInputRef"
        v-model="searchQuery"
        type="text"
        class="vs-url vs-reading-search-input"
        style="width: 100%; padding: 6px 10px 6px 32px; font-size: 12.5px;"
        :aria-label="'搜索原文'"
        placeholder="在字幕中搜索..."
        @input="onSearchInput"
      >
      <div
        v-if="debouncedQuery"
        style="position:absolute; right:8px; top:50%; transform:translateY(-50%); display:flex; align-items:center; gap:4px;"
      >
        <span
          class="vs-mono vs-search-nav-count"
          style="font-size:11px; color:var(--fg-muted); min-width:36px; text-align:right;"
        >{{ matchCountLabel || "0 / 0" }}</span>
        <button
          type="button"
          class="vs-btn ghost icon vs-search-nav-prev"
          style="width:22px; height:22px; padding:0;"
          :disabled="matchPositions.length === 0"
          @click="gotoMatch(-1)"
        >
          <span
            class="material-symbols-outlined"
            style="font-size:16px;"
          >expand_less</span>
        </button>
        <button
          type="button"
          class="vs-btn ghost icon vs-search-nav-next"
          style="width:22px; height:22px; padding:0;"
          :disabled="matchPositions.length === 0"
          @click="gotoMatch(1)"
        >
          <span
            class="material-symbols-outlined"
            style="font-size:16px;"
          >expand_more</span>
        </button>
      </div>
    </div>
    <template v-if="hasBlocks">
      <div
        v-if="splitLayout"
        class="xhs-split-layout"
      >
        <div class="xhs-split-left">
          <ImageCarousel
            :srcs="splitImages"
          />
        </div>
        <div class="xhs-split-right">
          <template
            v-for="(item, i) in splitTextBlocks"
            :key="i"
          >
            <pre
              v-if="item.type === 'code'"
              :ref="el => { if (el) blockRefs[i] = el; else delete blockRefs[i]; }"
              class="vs-code-block vs-searchable-block"
              :class="searchClass(item.text)"
            ><code>{{ item.text }}</code></pre>
            <blockquote
              v-else-if="item.type === 'quote'"
              :ref="el => { if (el) blockRefs[i] = el; else delete blockRefs[i]; }"
              class="vs-quote-block vs-searchable-block"
              :class="searchClass(item.text)"
            >
              {{ item.text }}
            </blockquote>
            <component
              :is="item.type === 'heading' ? ('h' + Math.min(Math.max(item.level || 2, 1), 4)) : 'p'"
              v-else
              :ref="el => { if (el) blockRefs[i] = el.$el || el; else delete blockRefs[i]; }"
              class="vs-searchable-block"
              :class="searchClass(item.text)"
              :style="item.type === 'heading'
                ? 'font-weight:600; color:var(--fg); margin:20px 0 8px; line-height:1.4;'
                : 'color:var(--fg-2); line-height:1.8; margin:0 0 14px;'"
            >
              {{ item.text }}
            </component>
          </template>
        </div>
      </div>
      <template
        v-else
      >
        <template
          v-for="(item, i) in renderableBlocks"
          :key="i"
        >
          <ImageCarousel
            v-if="item.kind === 'carousel'"
            :srcs="item.srcs"
          />
          <pre
            v-else-if="item.type === 'code'"
            :ref="el => { if (el) blockRefs[i] = el; else delete blockRefs[i]; }"
            class="vs-code-block vs-searchable-block"
            :class="searchClass(item.text)"
          ><code>{{ item.text }}</code></pre>
          <blockquote
            v-else-if="item.type === 'quote'"
            :ref="el => { if (el) blockRefs[i] = el; else delete blockRefs[i]; }"
            class="vs-quote-block vs-searchable-block"
            :class="searchClass(item.text)"
          >
            {{ item.text }}
          </blockquote>
          <component
            :is="item.type === 'heading' ? ('h' + Math.min(Math.max(item.level || 2, 1), 4)) : 'p'"
            v-else
            :ref="el => { if (el) blockRefs[i] = el.$el || el; else delete blockRefs[i]; }"
            class="vs-searchable-block"
            :class="searchClass(item.text)"
            :style="item.type === 'heading'
              ? 'font-weight:600; color:var(--fg); margin:20px 0 8px; line-height:1.4;'
              : 'color:var(--fg-2); line-height:1.8; margin:0 0 14px;'"
          >
            {{ item.text }}
          </component>
        </template>
      </template>
    </template>

    <div v-else-if="hasLines">
      <label style="display: flex; align-items: center; gap: 8px; cursor: pointer; user-select: none; margin-bottom: 12px;">
        <input
          v-model="autoScrollEnabled"
          type="checkbox"
          style="accent-color: var(--accent);"
        >
        <span
          class="vs-mono"
          style="font-size: 11px; color: var(--fg-muted);"
        >自动跟进播放进度</span>
      </label>
      <div
        v-for="(para, pi) in paragraphs"
        :key="pi"
        :ref="el => { if (el) paragraphRefs[pi] = el; }"
        class="vs-paragraph"
        :class="{ ...searchClass(para.map(l => l.text).join(' ')), active: pi === activeParaIndex }"
      >
        <div
          class="time-anchor"
          :data-time="para[0].start"
          @click="seek(para[0].start)"
        >
          <span
            class="material-symbols-outlined"
            style="font-size:14px;"
          >play_circle</span>
          {{ formatDuration(Math.floor(para[0].start)) }}
        </div>
        <div class="content">
          <span
            v-for="(l, li) in para"
            :key="li"
            class="rline"
            :class="{ 'line-active': pi * PARAGRAPH_SIZE + li === activeLineIndex, 'citation-line': pi * PARAGRAPH_SIZE + li === citationLine }"
            :data-start="typeof l.start === 'number' ? l.start : 0"
            :title="`跳转到 ${formatDuration(Math.floor(typeof l.start === 'number' ? l.start : 0))}`"
            @click="seek(typeof l.start === 'number' ? l.start : 0)"
          >{{ l.text }}</span>
        </div>
      </div>
    </div>

    <div
      v-else
      style="padding:40px; text-align:center; color:var(--fg-muted);"
    >
      无转写数据
    </div>

    <div
      v-if="ocrBlock"
      class="vs-ocr-section"
    >
      <div class="vs-ocr-header">
        <span class="material-symbols-outlined">text_snippet</span>
        OCR 识别结果
      </div>
      <p class="vs-ocr-text">
        {{ ocrBlock.text }}
      </p>
    </div>

    <Teleport to="body">
      <div
        v-if="isProofreading"
        class="vs-proofread-badge"
        style="position:fixed; bottom:20px; right:20px; display:flex; align-items:center; gap:10px; background:var(--ink-2); border:1px solid var(--line); border-radius:8px; padding:10px 14px; box-shadow:var(--sh-3); z-index:9999;"
      >
        <span
          class="vs-spin"
          style="width: 16px; height: 16px; border-width: 2px;"
        />
        <span style="font-size: 12.5px; color: var(--fg);">AI 正在智能校对字幕...</span>
      </div>
    </Teleport>
  </div>
</template>
