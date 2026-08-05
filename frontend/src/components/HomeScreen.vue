<script setup>
import { reactive, ref, computed } from "vue";
import { contentTypeLabel, displayTitle, firstImage, formatDate, formatDuration, isDocumentItem, platformLabel } from "../lib/content.js";
import { getActiveProvider } from "../lib/api.js";

const props = defineProps({
  items: { type: Array, default: () => [] },
  total: { type: Number, default: 0 },
});
const emit = defineEmits(["parse", "upload", "open", "resolve-list", "open-settings", "browse-library"]);

// 新用户引导：若当前 provider 没填 API Key，解析时 LLM 总结会失败。
// 在首页顶部展示一条温和的 banner，引导用户前往设置。用户可关闭，
// 关闭后持久化，避免每次都打扰。
const llmReady = computed(() => {
  const provider = getActiveProvider();
  return !!(provider && provider.api_key);
});

const configBannerDismissed = ref(localStorage.getItem("vidsight_config_banner_dismissed") === "1");
const showConfigBanner = computed(() => !llmReady.value && !configBannerDismissed.value);
function dismissConfigBanner() {
  configBannerDismissed.value = true;
  try { localStorage.setItem("vidsight_config_banner_dismissed", "1"); } catch { /* quota exceeded */ }
}

const url = ref("");
const urlError = ref("");
const urlFocused = ref(false);
const dropHover = ref(false);
const fileInputRef = ref(null);
const urlInputRef = ref(null);

const playlistMode = ref(false);
const urlInputRefPl = ref(null);

// Chips now open the platform site in a new tab so the user can grab the
// real link there, rather than pre-filling the URL input with a bare
// domain that's never a valid video link and would only confuse the
// validator.
const SOURCE_CHIPS = [
  { label: "B站", url: "https://www.bilibili.com/" },
  { label: "YouTube", url: "https://www.youtube.com/" },
  { label: "抖音", url: "https://www.douyin.com/" },
  { label: "小红书", url: "https://www.xiaohongshu.com/" },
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
    onParseClick();
  }
}

function onChipClick(chipUrl) {
  window.open(chipUrl, "_blank", "noopener,noreferrer");
}

function onDrop(e) {
  dropHover.value = false;
  if (e.dataTransfer.files.length) emit("upload", e.dataTransfer.files[0]);
}

function onDropKeydown(e) {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    fileInputRef.value?.click();
  }
}

function onFileChange() {
  if (fileInputRef.value.files.length) emit("upload", fileInputRef.value.files[0]);
}

function onResolvePlaylist() {
  const error = validateUrl(url.value);
  if (error) {
    urlError.value = error;
    return;
  }
  urlError.value = "";
  emit("resolve-list", firstUrlIn(url.value));
  url.value = "";
}
</script>

<template>
  <div class="inner">
    <div
      v-if="showConfigBanner"
      id="home-config-banner"
      class="vs-config-banner"
      role="status"
    >
      <span
        class="material-symbols-outlined mi-sm"
        style="color: var(--warn); flex-shrink: 0;"
      >key</span>
      <div style="flex: 1; min-width: 0;">
        <div style="font-size: 12.5px; font-weight: 600; color: var(--fg);">
          还没配置 LLM 模型
        </div>
        <div style="font-size: 11.5px; color: var(--fg-muted); margin-top: 2px;">
          填写 API Key 后才能生成智能总结与问答。本地视频转写不受影响。
        </div>
      </div>
      <button
        id="btn-home-open-settings"
        class="vs-btn sm primary"
        type="button"
        @click="emit('open-settings')"
      >
        前往设置
      </button>
      <button
        id="btn-config-banner-close"
        class="vs-banner-close"
        type="button"
        aria-label="关闭提示"
        @click="dismissConfigBanner"
      >
        <span
          class="material-symbols-outlined"
          style="font-size: 18px;"
        >close</span>
      </button>
    </div>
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
        @input="urlError = ''"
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
          placeholder="粘贴播放列表或收藏夹链接，如 B站播放列表 / 知乎收藏夹"
          spellcheck="false"
          @focus="urlFocused = true"
          @blur="urlFocused = false"
          @keydown.enter="onResolvePlaylist"
        >
        <button
          id="btn-home-parse-playlist"
          class="vs-btn primary lg"
          @click="onResolvePlaylist"
        >
          解析列表
          <span
            class="material-symbols-outlined mi-sm"
            style="margin-left: 4px;"
          >arrow_forward</span>
        </button>
      </div>
    </div>

    <div style="display: flex; align-items: center; gap: 8px; margin-top: 10px; font-size: 11px; color: var(--fg-subtle);">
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
        >播放列表/收藏夹</button>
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
        :aria-label="`在新标签页打开 ${chip.label}`"
        @click="onChipClick(chip.url)"
      >
        {{ chip.label }}
      </button>
    </div>

    <div
      id="home-drop-zone"
      class="vs-drop"
      :class="{ hover: dropHover }"
      role="button"
      tabindex="0"
      aria-label="拖拽本地视频或音频文件到此，或按回车选择文件"
      @click="fileInputRef?.click()"
      @dragover.prevent="dropHover = true"
      @dragleave="dropHover = false"
      @drop.prevent="onDrop"
      @keydown="onDropKeydown"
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
        <button
          v-if="items.length > 0"
          id="btn-recent-view-all"
          class="vs-btn ghost sm"
          type="button"
          @click="emit('browse-library')"
        >
          查看全部
          <span class="material-symbols-outlined mi-sm">arrow_forward</span>
        </button>
      </div>
      <div
        id="recent-grid"
        class="grid"
      >
        <div
          v-if="items.length === 0"
          style="grid-column: 1/-1;"
        >
          <div class="vs-empty">
            <span class="material-symbols-outlined vs-empty-icon">inbox</span>
            <p class="vs-empty-title">
              暂无历史记录
            </p>
            <p class="vs-empty-message">
              粘贴一个链接，开始你的第一条解析。
            </p>
          </div>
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
              loading="lazy"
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
