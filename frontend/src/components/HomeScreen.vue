<script setup>
import { reactive, ref, computed, watch } from "vue";
import { contentTypeLabel, displayTitle, firstImage, formatDate, formatDuration, isDocumentItem, platformLabel } from "../lib/content.js";
import { getConfigBool, DEFAULT_CONFIG, resolvePlaylist } from "../lib/api.js";

const props = defineProps({
  items: { type: Array, default: () => [] },
  total: { type: Number, default: 0 },
  active: { type: Boolean, default: false },
});
const emit = defineEmits(["parse", "upload", "open", "parse-batch"]);

const url = ref("");
const urlError = ref("");
const urlFocused = ref(false);
const dropHover = ref(false);
const fileInputRef = ref(null);
const urlInputRef = ref(null);
const useLlm = ref(getConfigBool("use_llm", DEFAULT_CONFIG.use_llm));
watch(useLlm, (v) => localStorage.setItem("use_llm", String(v)));
watch(() => props.active, (v) => { if (v) useLlm.value = getConfigBool("use_llm", DEFAULT_CONFIG.use_llm); });

const playlistMode = ref(false);
const playlistItems = ref([]);
const selectedPlaylistItems = ref(new Set());
const playlistLoading = ref(false);
const urlInputRefPl = ref(null);

const SOURCE_CHIPS = [
  { label: "B站", url: "https://www.bilibili.com/video/" },
  { label: "YouTube", url: "https://youtu.be/" },
  { label: "抖音", url: "https://www.douyin.com/video/" },
  { label: "小红书", url: "https://www.xiaohongshu.com/explore/" },
];

const recentItems = computed(() => props.items.slice(0, 3));
const failedImages = reactive(new Set());
function onImgError(id) {
  failedImages.add(id);
}

const URL_PATTERN = /https?:\/\/[^\s"'<>]+/i;
// 分享文案常在链接后带中文标点或紧跟中文文字，需从提取出的链接尾部剔除。
const TRAILING_PUNCT = /[。）、！!？?，,；;：:」』「『~～…\s\u4e00-\u9fff\uff00-\uffef]+$/;

// 抖音/小红书等分享文案常常在链接前后夹带一堆文字，
// 先从中抠出第一个 http(s) 链接，再交给校验与解析。
function firstUrlIn(text) {
  const m = text.trim().match(URL_PATTERN);
  if (!m) return null;
  return m[0].replace(TRAILING_PUNCT, "");
}

function validateUrl(val) {
  if (!val || !val.trim()) return "请输入链接";
  const found = firstUrlIn(val);
  if (!found) return "链接格式不正确";
  try {
    const parsed = new URL(found);
    if (!["http:", "https:"].includes(parsed.protocol)) return "仅支持 http/https 链接";
    return null;
  } catch {
    return "链接格式不正确";
  }
}

function onParseClick() {
  const error = validateUrl(url.value);
  if (error) {
    urlError.value = error;
    return;
  }
  urlError.value = "";
  emit("parse", firstUrlIn(url.value));
}

function onUrlKeydown(e) {
  if (e.key === "Enter") {
    const target = firstUrlIn(url.value) || url.value.trim();
    urlError.value = "";
    emit("parse", target);
  }
}

function onChipClick(chipUrl) {
  url.value = chipUrl;
  urlError.value = "";
}

function onDrop(e) {
  dropHover.value = false;
  if (e.dataTransfer.files.length) emit("upload", e.dataTransfer.files[0]);
}

function onFileChange() {
  if (fileInputRef.value.files.length) emit("upload", fileInputRef.value.files[0]);
}

function togglePlaylistItem(itemUrl) {
  const set = selectedPlaylistItems.value;
  if (set.has(itemUrl)) set.delete(itemUrl);
  else set.add(itemUrl);
}

async function onResolvePlaylist() {
  const error = validateUrl(url.value);
  if (error) {
    urlError.value = error;
    return;
  }
  urlError.value = "";
  playlistLoading.value = true;
  playlistItems.value = [];
  selectedPlaylistItems.value = new Set();
  try {
    const data = await resolvePlaylist(firstUrlIn(url.value));
    playlistItems.value = data.items || [];
  } catch (e) {
    urlError.value = e.message || "解析播放列表失败";
  } finally {
    playlistLoading.value = false;
  }
}

function parseSelectedPlaylist() {
  const urls = Array.from(selectedPlaylistItems.value);
  if (!urls.length) return;
  emit("parse-batch", urls);
  playlistItems.value = [];
  selectedPlaylistItems.value = new Set();
}
</script>

<template>
  <div class="inner">
    <span class="vs-eyebrow">新建解析</span>
    <h1>把任意视频，<br>变成可检索的知识。</h1>
    <p class="lead">
      粘贴 B站 / YouTube / 抖音 / 小红书 链接，或上传本地文件。vidsight 会转写、分段，并生成可追问的结构化总结。
    </p>

    <div
      v-show="!playlistMode"
      id="home-url-box"
      class="vs-url-lg"
      :class="{ focus: urlFocused }"
    >
      <span
        id="home-url-pfx"
        class="pfx"
      >▸</span>
      <input
        id="home-url-input"
        ref="urlInputRef"
        v-model="url"
        type="text"
        placeholder="https://www.bilibili.com/video/…"
        spellcheck="false"
        @focus="urlFocused = true"
        @blur="urlFocused = false"
        @keydown="onUrlKeydown"
      >
      <button
        id="btn-home-parse"
        class="vs-btn primary lg"
        @click="onParseClick"
      >
        解析
        <span
          class="material-symbols-outlined mi-sm"
          style="margin-left: 4px;"
        >arrow_forward</span>
      </button>
    </div>

    <div
      v-if="urlError"
      style="color: var(--err); font-size: 11px; margin-top: 4px;"
    >
      {{ urlError }}
    </div>

    <div
      v-if="playlistMode"
      style="margin-top: 8px;"
    >
      <div
        class="vs-url-lg"
        :class="{ focus: urlFocused }"
      >
        <span class="pfx">▸</span>
        <input
          id="home-url-input-pl"
          ref="urlInputRefPl"
          v-model="url"
          type="text"
          placeholder="粘贴播放列表链接，如 https://www.bilibili.com/playlist/…"
          spellcheck="false"
          :disabled="playlistLoading"
          @focus="urlFocused = true"
          @blur="urlFocused = false"
          @keydown.enter="onResolvePlaylist"
        >
        <button
          id="btn-home-parse-playlist"
          class="vs-btn primary lg"
          :disabled="playlistLoading"
          @click="onResolvePlaylist"
        >
          <span
            v-if="playlistLoading"
            class="vs-spin"
            style="border-top-color: currentColor;"
          />
          <span>{{ playlistLoading ? '解析列表中…' : '解析列表' }}</span>
        </button>
      </div>
    </div>

    <div
      v-if="playlistMode && playlistItems.length > 0"
      class="vs-playlist"
    >
      <div class="vs-playlist-header">
        <span class="vs-eyebrow">选择要解析的视频</span>
        <button
          class="vs-btn sm"
          @click="selectedPlaylistItems.clear()"
        >
          取消全选
        </button>
      </div>
      <div class="vs-playlist-items">
        <div
          v-for="item in playlistItems"
          :key="item.url"
          class="vs-playlist-item"
          :class="{ selected: selectedPlaylistItems.has(item.url) }"
          @click="togglePlaylistItem(item.url)"
        >
          <input
            type="checkbox"
            :checked="selectedPlaylistItems.has(item.url)"
            @click.stop
          >
          <span class="vs-playlist-title">{{ item.title }}</span>
          <span class="vs-playlist-duration">{{ formatDuration(item.duration) }}</span>
        </div>
      </div>
      <button
        id="btn-batch-parse"
        class="vs-btn primary"
        :disabled="selectedPlaylistItems.size === 0"
        @click="parseSelectedPlaylist"
      >
        批量解析 ({{ selectedPlaylistItems.size }})
      </button>
    </div>

    <div style="display: flex; align-items: center; gap: 8px; margin-top: 10px; font-size: 11px; color: var(--fg-subtle);">
      <label style="display: flex; align-items: center; gap: 6px; cursor: pointer;">
        <input
          id="home-ai-toggle"
          v-model="useLlm"
          type="checkbox"
          style="accent-color: var(--accent);"
        >
        <span class="vs-mono">AI 总结：{{ useLlm ? '开' : '关' }}</span>
      </label>
      <span
        v-if="!useLlm"
        id="home-ai-toggle-hint"
      >关闭后仅转写并保存，摘要由本地算法生成，不调用 AI</span>
      <span style="margin-left: auto; display: flex; align-items: center; gap: 6px;">
        <span style="font-family: var(--font-mono); font-size: 10px; letter-spacing: 0.06em; color: var(--fg-subtle);">模式</span>
        <button
          id="mode-single-btn"
          class="vs-mode-btn"
          :class="{ on: !playlistMode }"
          @click="playlistMode = false"
        >单条</button>
        <button
          id="mode-playlist-btn"
          class="vs-mode-btn"
          :class="{ on: playlistMode }"
          @click="playlistMode = true"
        >播放列表</button>
      </span>
    </div>

    <div class="vs-srcrow">
      <span
        class="vs-eyebrow"
        style="font-size: 9.5px;"
      >来源</span>
      <button
        v-for="chip in SOURCE_CHIPS"
        :key="chip.label"
        class="vs-srcchip"
        @click="onChipClick(chip.url)"
      >
        {{ chip.label }}
      </button>
    </div>

    <div
      id="home-drop-zone"
      class="vs-drop"
      :class="{ hover: dropHover }"
      @click="fileInputRef?.click()"
      @dragover.prevent="dropHover = true"
      @dragleave="dropHover = false"
      @drop.prevent="onDrop"
    >
      <span
        class="material-symbols-outlined mi-md"
        style="color: var(--fg-muted);"
      >upload</span>
      <span id="drop-text">拖拽本地视频 / 音频文件到此，或点击选择 · 支持 mp4 / mov / mp3</span>
      <input
        id="local-file-input"
        ref="fileInputRef"
        type="file"
        class="hidden"
        accept="video/*,audio/*"
        @change="onFileChange"
      >
    </div>

    <div class="vs-recent">
      <div style="display: flex; align-items: center; gap: 8px;">
        <span class="vs-eyebrow">最近解析</span>
        <span
          id="recent-count-label"
          class="vs-mono"
          style="font-size: 10px; color: var(--fg-subtle); marginLeft: auto;"
        >共 {{ total }} 条</span>
      </div>
      <div
        id="recent-grid"
        class="grid"
      >
        <div
          v-if="items.length === 0"
          style="grid-column: 1/-1; padding: 20px; color:var(--fg-muted); font-size:12px; border:1px dashed var(--line); border-radius:8px; text-align:center;"
        >
          暂无历史记录
        </div>
        <button
          v-for="item in recentItems"
          :key="item.id"
          class="vs-recent-card"
          @click="emit('open', item.id)"
        >
          <div class="thumb">
            <img
              v-if="firstImage(item) && !failedImages.has(item.id)"
              :src="firstImage(item)"
              referrerpolicy="no-referrer"
              style="width:100%; height:100%; object-fit:cover; opacity:0.8;"
              @error="onImgError(item.id)"
            >
            <div
              v-else
              style="font-family:var(--font-mono); color:var(--fg-disabled); font-size:12px;"
            >
              {{ platformLabel(item) }}
            </div>
            <span class="pill">{{ isDocumentItem(item) ? contentTypeLabel(item) : formatDuration(item.duration) }}</span>
          </div>
          <div class="rt">
            {{ displayTitle(item) }}
          </div>
          <div class="rm">
            {{ formatDate(item.created_at) }} · {{ platformLabel(item) }}
          </div>
        </button>
      </div>
    </div>
  </div>
</template>
