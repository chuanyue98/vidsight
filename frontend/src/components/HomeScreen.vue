<script setup>
import { reactive, ref, computed } from "vue";
import { contentTypeLabel, displayTitle, extractFirstUrl, firstImage, formatDate, formatDuration, identifyLink, isCollectionUrl, isDocumentItem, platformLabel } from "../lib/content.js";
import { fetchJson, getActiveProvider } from "../lib/api.js";
import { notify, notifyImageLoadFailed, vLazyImg } from "../lib/ui.js";
import { useAppStore } from "../stores/app.js";
import VidsightEmpty from "./VidsightEmpty.vue";
import PlatformSupport from "./PlatformSupport.vue";

const showPlatforms = ref(false);

const store = useAppStore();
const props = defineProps({
  items: { type: Array, default: () => [] },
  total: { type: Number, default: 0 },
  extracting: { type: Boolean, default: false },
});
const emit = defineEmits(["parse", "upload", "open", "resolve-list", "open-settings", "browse-library", "extract-raw", "preview", "bookmarked"]);
const bookmarking = ref(false);
const previewUpload = ref(false);

// 新用户引导：若当前 provider 没填 API Key，解析时 LLM 总结会失败。
// 在首页顶部展示一条温和的 banner，引导用户前往设置。用户可关闭，
// 关闭后持久化，避免每次都打扰。
const llmReady = computed(() => {
  void store.configVersion;
  if (store.hasEnvApiKey) return true;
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
const link = computed(() => identifyLink(extractFirstUrl(url.value)));
const urlError = ref("");
const urlFocused = ref(false);
const dropHover = ref(false);
const fileInputRef = ref(null);
const urlInputRef = ref(null);

// Chips now open the platform site in a new tab so the user can grab the
// real link there, rather than pre-filling the URL input with a bare
// domain that's never a valid video link and would only confuse the
// validator.
const SOURCE_CHIPS = [
  { label: "B站", url: "https://www.bilibili.com/" },
  { label: "YouTube", url: "https://www.youtube.com/" },
  { label: "抖音", url: "https://www.douyin.com/" },
  { label: "小宇宙", url: "https://www.xiaoyuzhoufm.com/" },
  { label: "少数派", url: "https://sspai.com/" },
];

const recentItems = computed(() => props.items.slice(0, 3));
const failedImages = reactive(new Set());
function onImgError(id) {
  failedImages.add(id);
  notifyImageLoadFailed();
}

function validateUrl(val) {
  if (!val || !val.trim()) return "请输入链接";
  const found = extractFirstUrl(val);
  if (!found) return "链接格式不正确";
  return identifyLink(found) ? null : "请输入有效的链接，不要在网址中附带账号密码";
}

function onParseClick() {
  const error = validateUrl(url.value);
  if (error) {
    urlError.value = error;
    return;
  }
  urlError.value = "";
  const clean = extractFirstUrl(url.value);
  // 抖音用户主页 / 知乎收藏夹等列表链接自动进入“批量导入”流程（先列出、
  // 勾选、再解析），不需要手动切换到播放列表模式。
  if (isCollectionUrl(clean)) {
    emit("resolve-list", clean);
    url.value = "";
    return;
  }
  emit("parse", clean);
}

async function onQuickAction(action) {
  if (bookmarking.value) return;
  urlError.value = validateUrl(url.value) || "";
  if (urlError.value) return;
  const input = url.value;
  const clean = extractFirstUrl(input);
  if (isCollectionUrl(clean)) {
    urlError.value = "请粘贴单条内容链接。合集可用「解析」选择要导入的条目。";
    return;
  }
  if (action === "preview") {
    url.value = "";
    emit("preview", clean);
    return;
  }
  bookmarking.value = true;
  try {
    const result = await fetchJson("/api/bookmarks", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url: clean }),
    }, "链接收藏失败");
    if (url.value === input) url.value = "";
    emit("bookmarked");
    notify(result.reused ? "已收藏已有记录，未重新解析" : "已加入内容库 · 待读链接", "success");
  } catch (e) {
    if (url.value === input) urlError.value = e.message;
  } finally {
    bookmarking.value = false;
  }
}

function onUrlKeydown(e) {
  if (e.key === "Enter" && !e.isComposing) {
    onParseClick();
  }
}

function onExtractClick() {
  const error = validateUrl(url.value);
  if (error) {
    urlError.value = error;
    return;
  }
  urlError.value = "";
  const clean = extractFirstUrl(url.value);
  if (isCollectionUrl(clean)) {
    emit("resolve-list", clean, { extractOnly: true });
    url.value = "";
    return;
  }
  emit("extract-raw", clean);
}

function onChipClick(chipUrl) {
  window.open(chipUrl, "_blank", "noopener,noreferrer");
}

function onDrop(e) {
  dropHover.value = false;
  if (e.dataTransfer.files.length) emit(previewUpload.value ? "preview" : "upload", e.dataTransfer.files[0]);
}

function onDropKeydown(e) {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    fileInputRef.value?.click();
  }
}

function onFileChange() {
  if (fileInputRef.value.files.length) emit(previewUpload.value ? "preview" : "upload", fileInputRef.value.files[0]);
  fileInputRef.value.value = "";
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
    <h1>把读过、听过的内容，<br>变成可检索的知识。</h1>
    <p class="lead">
      粘贴免登录可读的文章、帖子、视频或播客链接，也可以上传本地文件。优先提取正文和原生字幕，音视频缺少字幕时可转写。
    </p>

    <div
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
        placeholder="粘贴链接或分享文字"
        aria-label="链接或分享文字"
        aria-describedby="home-link-intent"
        :aria-invalid="Boolean(urlError)"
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
        {{ link?.collection ? '查看列表' : '解析并保存' }}
        <span
          class="material-symbols-outlined mi-sm"
          aria-hidden="true"
          style="margin-left: 4px;"
        >arrow_forward</span>
      </button>
      <button
        id="btn-home-extract"
        class="vs-btn lg"
        type="button"
        title="仅获取平台原生标题、正文、字幕、图片或原视频链接，不执行语音转写与 AI 总结"
        :disabled="extracting"
        @click="onExtractClick"
      >
        <span
          v-if="extracting"
          class="vs-spin"
          style="width: 12px; height: 12px; border-top-color: currentColor;"
        />
        {{ extracting ? "提取中…" : "仅提取原文" }}
      </button>
    </div>

    <div class="quick-actions">
      <button
        id="btn-home-preview"
        type="button"
        class="vs-btn ghost sm"
        :disabled="bookmarking"
        @click="onQuickAction('preview')"
      >
        <span
          class="material-symbols-outlined mi-sm"
          aria-hidden="true"
        >visibility</span>临时速览
      </button>
      <button
        id="btn-home-bookmark"
        type="button"
        class="vs-btn ghost sm"
        :disabled="bookmarking"
        @click="onQuickAction('bookmark')"
      >
        <span
          class="material-symbols-outlined mi-sm"
          aria-hidden="true"
        >bookmark_add</span>{{ bookmarking ? '收藏中…' : '仅收藏链接' }}
      </button>
    </div>
    <p
      id="home-link-intent"
      class="link-intent"
      aria-live="polite"
    >
      <strong v-if="link">{{ link.label }}{{ link.collection ? '列表' : link.short ? '分享链接' : '' }}</strong>
      {{ link?.collection ? '先列出条目，勾选后才会导入。' : link?.short ? '提交后识别原内容。速览不自动保存。' : '解析和提取会入库；速览不自动保存。' }}
    </p>
    <div
      v-if="urlError"
      role="alert"
      style="color: var(--err); font-size: 11px; margin-top: 4px;"
    >
      {{ urlError }}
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
      <button
        type="button"
        class="vs-btn sm ghost"
        :aria-expanded="showPlatforms"
        @click="showPlatforms = !showPlatforms"
      >
        {{ showPlatforms ? "收起平台支持" : "查看平台支持" }}
      </button>
    </div>
    <PlatformSupport
      v-if="showPlatforms"
      active
      style="margin-top: 14px;"
    />

    <div
      id="home-drop-zone"
      class="vs-drop"
      :class="{ hover: dropHover }"
      role="button"
      tabindex="0"
      aria-label="拖拽本地视频或音频文件到此，或按回车选择文件"
      @click="fileInputRef?.click()"
      @dragover.prevent="dropHover = true"
      @dragleave="(e) => { if (!e.currentTarget.contains(e.relatedTarget)) dropHover = false; }"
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

    <label class="preview-upload">
      <input
        v-model="previewUpload"
        type="checkbox"
      >
      本地文件也用临时速览，先不入库
    </label>

    <div class="vs-recent">
      <div style="display: flex; align-items: center; gap: 8px;">
        <span class="vs-eyebrow">最近解析</span>
        <span
          id="recent-count-label"
          class="vs-mono"
          style="font-size: 10px; color: var(--fg-subtle); margin-left: auto;"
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
          <VidsightEmpty
            icon="inbox"
            title="暂无历史记录"
            message="粘贴一个链接，开始你的第一条解析。"
          />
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
              v-lazy-img="firstImage(item)"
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

<style scoped>
.preview-upload { display: inline-flex; align-items: center; gap: 6px; margin-top: 10px; font-size: 12px; color: var(--fg-3); cursor: pointer; }
.quick-actions { display: flex; align-items: center; gap: 4px; margin-top: 8px; flex-wrap: wrap; }
.link-intent { min-height: 20px; margin: 4px 4px 0; color: var(--fg-muted); font-size: 12px; line-height: 1.55; }
.link-intent strong { color: var(--fg-2); font-weight: 600; margin-right: 8px; }
@media (max-width: 540px) {
  .inner h1 { font-size: clamp(22px, 8vw, 32px); line-height: 1.22; }
  .link-intent { margin-inline: 8px; }
  .quick-actions button { min-height: 42px; }
}
</style>
