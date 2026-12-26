<script setup>
import { ref, reactive, computed, watch, onMounted, onUnmounted, nextTick } from "vue";
import { formatDate, formatDuration, isDocument } from "../lib/content.js";
import { debugLog } from "../lib/debug.js";
import { notify, copyToClipboard, confirmDialog, openUrl, notifyImageLoadFailed } from "../lib/ui.js";
import { deleteAnalyses, summarizeAnalysis, ocrAnalysis } from "../lib/api.js";
import { useNoteSync } from "../composables/useNoteSync.js";
import { useRecordProgress } from "../composables/useRecordProgress.js";
import SummaryVersions from "./SummaryVersions.vue";
import WorkbenchPlayer from "./WorkbenchPlayer.vue";
import { useAppStore } from "../stores/app.js";
import ReadingPanel from "./ReadingPanel.vue";

const store = useAppStore();

const props = defineProps({
  videoId: { type: [String, Number], default: null },
  data: { type: Object, default: null },
  submitting: { type: String, default: null },
  citation: { type: Object, default: null },
  returnToKnowledge: Boolean,
});
const emit = defineEmits(["open-chat", "open-rewrite", "refresh", "deleted", "reanalyze", "retranscribe", "preview", "return-to-knowledge"]);

const activeTab = ref("summary");
const readingPanelRef = ref(null);
const chaptersListRef = ref(null);
const thoughtsListRef = ref(null);

const video = computed(() => props.data?.video || null);
const summary = computed(() => props.data?.summary || null);
const transcript = computed(() => props.data?.transcript || null);
const citationCard = ref(null);
const citationSpan = computed(() => {
  const ref = props.citation?.location;
  const original = transcript.value?.plain_text;
  if (!ref?.revision || ref.revision !== transcript.value?.revision || typeof original !== 'string') return null;
  // Python offsets count Unicode code points, unlike JS string indices.
  const chars = Array.from(original);
  const matched = chars.slice(ref.start, ref.end).join('');
  if (!matched || matched !== props.citation.excerpt) return null;
  return { before: chars.slice(Math.max(0, ref.start - 72), ref.start).join(''), matched,
    after: chars.slice(ref.end, ref.end + 72).join('') };
});
const citationLine = computed(() => citationSpan.value ? (props.citation.location.line_index ?? -1) : -1);
const citationTime = computed(() => citationSpan.value ? (props.citation.location.time_seconds ?? null) : null);
watch(() => props.citation, async item => {
  if (!item) return;
  switchTab('reading');
  await nextTick();
  if (props.citation !== item) return;
  (column.value?.querySelector('.citation-line') || citationCard.value)?.scrollIntoView?.({ block: 'center' });
}, { flush: 'post', immediate: true });
const archive = computed(() => props.data?.archive || null);
const procTime = computed(() => {
  const raw = props.data?.procTime ?? summary.value?.elapsed_seconds;
  return raw != null ? String(raw) : "0.0";
});
const docMode = computed(() => (video.value ? isDocument(video.value) : false));

const isRawRecord = computed(() => summary.value?.mode === "raw");
const summarizing = ref(false);
const ocring = ref(false);

const ownerPic = computed(() => video.value?.owner_pic || "");
const ownerPicError = ref(false);
function onOwnerPicError() {
  ownerPicError.value = true;
  notifyImageLoadFailed();
}

const galleryImages = computed(() => {
  if (docMode.value) return [];
  if (archive.value?.images?.length) return archive.value.images;
  if (video.value?.images?.length) return video.value.images;
  return [];
});
const galleryErrors = reactive(new Set());
function onGalleryError(idx) {
  galleryErrors.add(idx);
  notifyImageLoadFailed("部分图片加载失败，已隐藏");
}

function switchTab(tabId) {
  activeTab.value = tabId;
  debugLog("[Workbench] Switch to tab:", tabId);
  if (tabId === "chapter" || tabId === "thinking") {
    nextTick(() => {
      const el = tabId === "chapter" ? chaptersListRef.value : thoughtsListRef.value;
      el?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }
}

const showSummaryCol = computed(() => ["summary", "chapter", "thinking"].includes(activeTab.value));
const showReadingCol = computed(() => ["reading", "subs"].includes(activeTab.value));
const { column, grid, rememberReading, rememberPlayback, restorePlayback } =
  useRecordProgress(() => props.videoId, showReadingCol);

// 只在切换到另一条记录时回到「总结」；同一条记录的数据刷新（校对、改写等后
// App 会重新拉取 data）保持用户当前所在的标签页。所有标签页都始终渲染（仅通过
// v-show 切换），没有依赖数据字段的显示条件，因此无需因数据变化回退标签。
watch(() => props.videoId, () => {
  activeTab.value = "summary";
  ownerPicError.value = false;
  galleryErrors.clear();
}, { immediate: true });
watch(() => props.videoId, (id) => { store.readingVideoId = id; }, { immediate: true });

const player = ref(null);
function seekTo(seconds) {
  player.value?.seekTo(seconds);
}

function handlePlayerMessage(event) {
  player.value?.handlePlayerMessage(event);
}

function updatePlaybackTime(time) {
  readingPanelRef.value?.updatePlaybackTime?.(time);
}

function parseTimestamp(ts) {
  if (!ts) return 0;
  const parts = ts.split(":").map(Number);
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  return parts[0] || 0;
}

const { sync, syncBadge, syncing } = useNoteSync(video);
function onSync() {
  moreMenuOpen.value = false;
  sync(props.videoId);
}

// --- Export / more menu ---
const moreMenuOpen = ref(false);
const actionMenuRef = ref(null);
const reanalyzing = computed(() => props.submitting === 'reanalyze');
const retranscribing = computed(() => props.submitting === 'retranscribe');
const versionsOpen = ref(false);
watch(() => props.videoId, () => { versionsOpen.value = false; });

async function onRunSummarize() {
  const id = props.videoId;
  if (summarizing.value || !id) return;
  summarizing.value = true;
  try {
    await summarizeAnalysis(id);
    notify("摘要生成完成", "success");
    emit("refresh", id);
  } catch (e) {
    notify("生成摘要失败: " + (e?.message ?? String(e)), "error");
  } finally {
    summarizing.value = false;
  }
}

async function onRunOcr() {
  const id = props.videoId;
  if (ocring.value || !id) return;
  ocring.value = true;
  try {
    await ocrAnalysis(id);
    notify("图片 OCR 完成", "success");
    emit("refresh", id);
  } catch (e) {
    notify("OCR 失败: " + (e?.message ?? String(e)), "error");
  } finally {
    ocring.value = false;
  }
}

async function onMenuResummarize() {
  moreMenuOpen.value = false;
  await onRunSummarize();
}

async function onMenuOcr() {
  moreMenuOpen.value = false;
  await onRunOcr();
}

function onDocClick(e) {
  if (actionMenuRef.value && !actionMenuRef.value.contains(e.target)) {
    moreMenuOpen.value = false;
  }
}
onMounted(() => document.addEventListener("click", onDocClick));
onUnmounted(() => document.removeEventListener("click", onDocClick));

function onMoreMenuEscape(e) {
  if (e.key === "Escape" && moreMenuOpen.value) {
    moreMenuOpen.value = false;
    actionMenuRef.value?.querySelector("#btn-wb-more")?.focus();
  }
}
onMounted(() => window.addEventListener("keydown", onMoreMenuEscape));
onUnmounted(() => window.removeEventListener("keydown", onMoreMenuEscape));

async function onReanalyze() {
  const id = props.videoId;
  if (props.submitting || !id) return;
  moreMenuOpen.value = false;
  const confirmed = await confirmDialog({
    title: "重新解析",
    message: "将重新下载视频/字幕并按当前配置重新生成摘要，过程可能耗时数分钟，且会覆盖当前结果。确定要继续吗？",
    okText: "重新解析",
    danger: true,
  });
  if (confirmed && id === props.videoId) emit("reanalyze", id);
}
async function onRetranscribe() {
  const id = props.videoId;
  if (props.submitting || !id) return;
  moreMenuOpen.value = false;
  const confirmed = await confirmDialog({
    title: "重新 ASR 转写",
    message: "将使用当前 ASR 配置重新转写音频，过程可能耗时数分钟，并覆盖现有的字幕轨。确定要继续吗？",
    okText: "重新 ASR",
    danger: true,
  });
  if (confirmed && id === props.videoId) emit("retranscribe", id);
}

function wbExport(format) {
  moreMenuOpen.value = false;
  if (props.videoId) {
    openUrl(`/api/analyses/${encodeURIComponent(props.videoId)}/export/${encodeURIComponent(format)}`);
  }
}

function onCopyOverview() {
  moreMenuOpen.value = false;
  copyToClipboard(summary.value?.overview || "");
}

function onOpenSource() {
  moreMenuOpen.value = false;
  openUrl(video.value?.source_url || video.value?.embed_url);
}

async function onProofread() {
  const targetId = props.videoId;
  if (!targetId) return;
  moreMenuOpen.value = false;
  await readingPanelRef.value?.requestProofread?.();
  if (String(props.videoId) === String(targetId)) {
    emit("refresh", targetId);
  }
}

function onOpenRewrite() {
  moreMenuOpen.value = false;
  emit("open-rewrite");
}

async function onDeleteRecord() {
  const id = props.videoId;
  if (!id) return;
  moreMenuOpen.value = false;
  const confirmed = await confirmDialog({
    title: "删除记录",
    message: "将永久删除这条分析记录，此操作不可撤销。",
    okText: "删除",
  });
  if (!confirmed) return;
  try {
    await deleteAnalyses([id]);
    notify("删除成功", "success");
    emit("deleted", id);
  } catch (err) {
    notify("删除失败: " + err.message, "error");
  }
}

// --- Chapters / highlights / tags / thoughts ---
const chapterLabel = computed(() => (docMode.value ? "目录" : "章节"));
const chapterCount = computed(() => (summary.value?.chapter_outline ? summary.value.chapter_outline.length : 0));
const chapters = computed(() => {
  const list = summary.value?.chapter_outline || [];
  return list.map((c, i) => ({
    anchor: docMode.value ? String(i + 1).padStart(2, "0") : c.timestamp || "00:00",
    title: c.title || (docMode.value ? "小节" : "章节"),
    summary: c.summary || "",
    seekSeconds: docMode.value ? null : parseTimestamp(c.timestamp),
  }));
});

const highlights = computed(() => {
  const list = summary.value?.key_points || [];
  return list.map((p, i) => {
    const tsMatch = p.match(/^\[(\d{1,3}:\d{2}(?::\d{2})?)\]/);
    const ts = tsMatch ? tsMatch[1] : null;
    return {
      idx: ts || String(i + 1).padStart(2, "0"),
      content: ts ? p.replace(tsMatch[0], "").trim() : p,
      seekSeconds: ts ? parseTimestamp(ts) : null,
    };
  });
});

const keywords = computed(() => summary.value?.keywords || []);
const thoughts = computed(() => summary.value?.action_items || summary.value?.thoughts || []);

// 关键词标签可筛选：点击一个关键词时跳到"原文细读"标签页并把搜索框填上
// 这个关键词，让用户立刻看到这个词在字幕/原文里出现的位置（带高亮和上/下
// 一处导航）。本地文档或没有转写时仍然切到该 tab，搜索框只是显示 0/0。
function filterByKeyword(keyword) {
  if (!keyword) return;
  // 已经在 reading/subs 时不重复切，避免破坏当前滚动位置；其它情况切到 reading
  if (activeTab.value !== "reading" && activeTab.value !== "subs") {
    activeTab.value = "reading";
  }
  // 等待切换后的内容渲染完再设置 query，否则 scrollToCurrentMatch 拿不到 dom ref
  nextTick(() => {
    readingPanelRef.value?.setSearchQuery?.(keyword);
  });
}
const parsedAtLabel = computed(() => {
  const raw = video.value?.created_at || summary.value?.created_at;
  return raw ? formatDate(raw) : "—";
});
const modelLabel = computed(() => {
  const m = summary.value;
  if (!m) return "";
  const parts = [];
  if (m.mode === "llm" && m.llm_model) {
    let label = `LLM: ${m.llm_model}`;
    if (Array.isArray(m.input_modalities) && (m.input_modalities.includes("image") || m.input_modalities.includes("video"))) {
      label += ` 多模态(${m.input_modalities.join("+")})`;
    }
    parts.push(label);
  }
  if (m.asr_model) {
    const label = m.asr_backend ? `${m.asr_model} (${m.asr_backend})` : m.asr_model;
    parts.push(`ASR: ${label}`);
  }
  return parts.join(" | ");
});

const hasRawTranscript = computed(() =>
  Boolean(
    (transcript.value?.blocks?.length || 0) > 0
    || (transcript.value?.lines?.length || 0) > 0
    || (transcript.value?.plain_text || "").trim(),
  ),
);

defineExpose({
  switchTab,
  handlePlayerMessage,
  requestProofread: () => readingPanelRef.value?.requestProofread(),
  updatePlaybackTime,
  get isProofreading() { return readingPanelRef.value?.isProofreading ?? false; },
  get proofreadingVideoId() { return readingPanelRef.value?.proofreadingVideoId ?? null; },
});
</script>

<template>
  <section
    v-if="video?.content_type === 'bookmark'"
    class="saved-link"
  >
    <span class="vs-eyebrow">待读链接</span>
    <h2>{{ video.title }}</h2>
    <p>只收藏了原链接，尚未提取正文或下载媒体。</p>
    <p class="link-text">
      {{ video.source_url }}
    </p>
    <div>
      <button
        class="vs-btn primary"
        @click="emit('preview', video.source_url)"
      >
        临时速览
      </button>
      <button
        class="vs-btn"
        @click="onOpenSource"
      >
        打开原网页
      </button>
      <button
        class="vs-btn ghost"
        @click="onDeleteRecord"
      >
        删除链接
      </button>
    </div>
    <p>速览后可将原文和摘要保存到内容库。</p>
  </section>
  <div
    v-else
    style="display:flex; flex-direction:column; height:100%;"
  >
    <div
      v-if="returnToKnowledge"
      class="citation-return"
    >
      <button
        type="button"
        class="vs-btn sm"
        @click="emit('return-to-knowledge')"
      >
        返回问答
      </button>
    </div>
    <div class="vs-top">
      <div
        id="workbench-tabs"
        class="vs-tabs"
        role="tablist"
        aria-label="工作区标签页"
      >
        <button
          class="vs-tab"
          :class="{ active: activeTab === 'summary' }"
          data-tab="summary"
          role="tab"
          :aria-selected="activeTab === 'summary'"
          @click="switchTab('summary')"
        >
          全文总结
        </button>
        <button
          class="vs-tab"
          :class="{ active: activeTab === 'reading' }"
          data-tab="reading"
          role="tab"
          :aria-selected="activeTab === 'reading'"
          @click="switchTab('reading')"
        >
          原文细读
        </button>
        <button
          class="vs-tab vs-tab-link"
          :class="{ active: activeTab === 'chapter' }"
          data-tab="chapter"
          role="tab"
          :aria-selected="activeTab === 'chapter'"
          aria-label="跳转到章节"
          @click="switchTab('chapter')"
        >
          <span class="material-symbols-outlined mi-sm">list</span>章节 <span
            id="wb-tab-chap-count"
            class="count"
          >{{ chapterCount }}</span>
        </button>
        <button
          class="vs-tab"
          :class="{ active: activeTab === 'subs' }"
          data-tab="subs"
          role="tab"
          :aria-selected="activeTab === 'subs'"
          @click="switchTab('subs')"
        >
          字幕
        </button>
        <button
          class="vs-tab vs-tab-link"
          :class="{ active: activeTab === 'thinking' }"
          data-tab="thinking"
          role="tab"
          :aria-selected="activeTab === 'thinking'"
          aria-label="跳转到思考"
          @click="switchTab('thinking')"
        >
          <span class="material-symbols-outlined mi-sm">lightbulb</span>思考
        </button>
      </div>
      <div style="margin-left: auto; display: flex; gap: 6px; align-items: center;">
        <span
          v-show="syncBadge.visible"
          id="wb-sync-status-badge"
          :title="syncBadge.title"
          class="vs-sync-badge"
          :class="syncBadge.cls"
        >
          <span
            v-if="syncBadge.spinning"
            class="vs-spin"
            style="border-top-color: currentColor; width: 10px; height: 10px;"
          />
          <span
            v-else-if="syncBadge.icon"
            class="material-symbols-outlined mi-sm"
          >{{ syncBadge.icon }}</span>
          {{ syncBadge.text }}
        </span>
        <button
          id="btn-wb-chat"
          class="vs-btn primary"
          @click="emit('open-chat')"
        >
          <span class="material-symbols-outlined mi-sm">bolt</span>问答
        </button>
        <div style="width: 1px; height: 20px; background: var(--line); margin: 0 4px;" />
        <div
          id="wb-action-menu"
          ref="actionMenuRef"
          class="vs-action-menu"
        >
          <button
            id="btn-wb-more"
            class="vs-btn ghost icon"
            type="button"
            aria-label="更多操作"
            :aria-expanded="String(moreMenuOpen)"
            @click.stop="moreMenuOpen = !moreMenuOpen"
          >
            <span class="material-symbols-outlined">more_vert</span>
          </button>
          <div
            id="wb-more-menu"
            class="vs-menu-pop"
            :class="{ hidden: !moreMenuOpen }"
            tabindex="-1"
          >
            <button
              id="btn-wb-sync"
              type="button"
              :disabled="syncing"
              @click="onSync"
            >
              <span
                v-if="syncing"
                class="vs-spin"
                style="border-top-color: currentColor; width: 12px; height: 12px;"
              />
              <span
                v-else
                class="material-symbols-outlined mi-sm"
              >sync</span>
              {{ syncing ? '同步中...' : '同步笔记' }}
            </button>
            <button
              id="btn-wb-copy"
              type="button"
              @click="onCopyOverview"
            >
              <span class="material-symbols-outlined mi-sm">content_copy</span>复制摘要
            </button>
            <button
              id="btn-wb-source"
              type="button"
              @click="onOpenSource"
            >
              <span class="material-symbols-outlined mi-sm">open_in_new</span>打开原文
            </button>
            <div style="height: 1px; background: var(--line); margin: 4px 0;" />
            <button
              id="btn-wb-export-md"
              type="button"
              @click="wbExport('markdown')"
            >
              <span class="material-symbols-outlined mi-sm">description</span>导出 Markdown
            </button>
            <button
              id="btn-wb-export-srt"
              type="button"
              @click="wbExport('srt')"
            >
              <span class="material-symbols-outlined mi-sm">subtitles</span>导出字幕 (SRT)
            </button>
            <button
              id="btn-wb-export-vtt"
              type="button"
              @click="wbExport('vtt')"
            >
              <span class="material-symbols-outlined mi-sm">closed_caption</span>导出字幕 (VTT)
            </button>
            <button
              id="btn-wb-export-txt"
              type="button"
              @click="wbExport('text')"
            >
              <span class="material-symbols-outlined mi-sm">article</span>导出文本
            </button>
            <div style="height: 1px; background: var(--line); margin: 4px 0;" />
            <button
              id="btn-wb-resummarize"
              type="button"
              :disabled="summarizing"
              @click="onMenuResummarize"
            >
              <span class="material-symbols-outlined mi-sm">summarize</span>
              {{ summarizing ? '生成总结中...' : '按当前原文/媒体重新总结' }}
            </button>
            <button
              v-if="(video?.images?.length || 0) > 0 || galleryImages.length > 0"
              id="btn-wb-ocr"
              type="button"
              :disabled="ocring"
              @click="onMenuOcr"
            >
              <span class="material-symbols-outlined mi-sm">image_search</span>
              {{ ocring ? 'OCR 识别中...' : '提取图片文字 (OCR)' }}
            </button>
            <div style="height: 1px; background: var(--line); margin: 4px 0;" />
            <button
              v-if="video?.platform !== 'local'"
              id="btn-wb-reanalyze"
              type="button"
              :disabled="!!submitting"
              @click="onReanalyze"
            >
              <span class="material-symbols-outlined mi-sm">refresh</span>{{ reanalyzing ? '重新解析中...' : '重新解析' }}
            </button>
            <button
              v-if="video?.platform !== 'local'"
              id="btn-wb-retranscribe"
              type="button"
              :disabled="!!submitting"
              @click="onRetranscribe"
            >
              <span class="material-symbols-outlined mi-sm">mic</span>{{ retranscribing ? '重新 ASR 中...' : '重新 ASR' }}
            </button>
            <button
              v-else
              id="btn-wb-reanalyze-disabled"
              type="button"
              disabled
              title="本地上传的文件未保留原始文件，无法重新解析，请重新上传"
            >
              <span class="material-symbols-outlined mi-sm">block</span>本地文件不支持重新解析
            </button>
            <div style="height: 1px; background: var(--line); margin: 4px 0;" />
            <button
              id="btn-wb-history"
              type="button"
              @click="moreMenuOpen = false; versionsOpen = true"
            >
              <span class="material-symbols-outlined mi-sm">history</span>摘要历史
            </button>
            <button
              id="btn-wb-rewrite-menu"
              type="button"
              @click="onOpenRewrite"
            >
              <span class="material-symbols-outlined mi-sm">edit_note</span>AI 总结改写
            </button>
            <button
              id="btn-wb-proofread"
              type="button"
              :disabled="readingPanelRef?.isProofreading"
              @click="onProofread"
            >
              <span class="material-symbols-outlined mi-sm">spellcheck</span>{{ readingPanelRef?.isProofreading ? '校对中...' : 'AI 字幕校对' }}
            </button>
            <div style="height: 1px; background: var(--line); margin: 4px 0;" />
            <button
              id="btn-wb-delete"
              type="button"
              @click="onDeleteRecord"
            >
              <span class="material-symbols-outlined mi-sm">delete</span>删除记录
            </button>
          </div>
        </div>
      </div>
    </div>

    <SummaryVersions
      v-if="versionsOpen && videoId"
      :record-id="videoId"
      @close="versionsOpen = false"
      @restored="emit('refresh', $event); store.refreshLibrary()"
    />
    <div
      ref="grid"
      class="workbench-grid"
      @scroll.passive="rememberReading"
    >
      <div class="col-scroll">
        <WorkbenchPlayer
          ref="player"
          :video-id="videoId"
          :data="data"
          :doc-mode="docMode"
          :citation-time="citationTime"
          @open-source="onOpenSource"
          @refresh="emit('refresh', $event)"
          @restore="restorePlayback"
          @playback="rememberPlayback"
          @time-change="updatePlaybackTime"
        />
        <div
          class="vs-card"
          style="padding: 16px; display: flex; flex-direction: column; gap: 12px; margin-top: 14px;"
        >
          <div style="display: flex; align-items: center; gap: 10px;">
            <div
              id="wb-author-avatar"
              style="width: 30px; height: 30px; border-radius: 50%; flex-shrink: 0; overflow: hidden; background: var(--ink-3);"
            >
              <img
                v-if="ownerPic && !ownerPicError"
                :src="ownerPic"
                alt=""
                loading="lazy"
                style="width:100%; height:100%; object-fit:cover;"
                referrerpolicy="no-referrer"
                @error="onOwnerPicError"
              >
              <span
                v-else
                style="width:100%; height:100%; display:flex; align-items:center; justify-content:center; font-size:13px; color:var(--fg-muted);"
              >{{ (video?.owner || '?').slice(0, 1) }}</span>
            </div>
            <div style="flex: 1; min-width: 0;">
              <div
                id="wb-author"
                style="font-size: 13px; font-weight: 600; color: var(--fg);"
              >
                {{ video?.owner || '作者' }}
              </div>
              <div
                id="wb-author-handle"
                class="vs-mono"
                style="font-size: 10.5px; color: var(--fg-subtle);"
              >
                @{{ (video?.author || video?.owner || 'unknown').replace(/^@/, '') }}
              </div>
            </div>
          </div>
          <h1
            id="wb-title"
            style="font-size: 16px; font-weight: 600; letter-spacing: -0.01em; color: var(--fg); line-height: 1.35; margin: 0;"
          >
            {{ video?.title || '未命名视频' }}
          </h1>
          <div style="display: flex; gap: 14px; flex-wrap: wrap;">
            <span
              v-show="!docMode"
              id="wb-duration-wrap"
              class="vs-mono"
              style="font-size: 11px; color: var(--fg-muted);"
            >
              <span
                class="material-symbols-outlined mi-sm"
                style="vertical-align: -2px;"
              >schedule</span>
              <span id="wb-duration">{{ formatDuration(video?.duration) }}</span>
            </span>
            <span
              style="margin-left: auto;"
              class="vs-tag dot ok"
            >{{ isRawRecord ? '已提取原文' : '已总结' }}</span>
          </div>
        </div>
        <div
          class="vs-card"
          style="padding: 14px 14px 10px; margin-top: 14px;"
        >
          <div style="display: flex; align-items: center; gap: 10px; margin-bottom: 10px;">
            <span
              class="material-symbols-outlined mi-sm"
              style="color: var(--fg-muted);"
            >list</span>
            <span class="vs-eyebrow"><span id="wb-chap-label">{{ chapterLabel }}</span> · <span id="wb-chap-count">{{ chapterCount }}</span></span>
          </div>
          <div
            id="wb-chapters-list"
            ref="chaptersListRef"
            style="display: flex; flex-direction: column; gap: 2px;"
          >
            <div
              v-if="chapters.length === 0"
              style="padding:10px; color:var(--fg-subtle); font-style:italic;"
            >
              {{ docMode ? '无目录信息' : '无章节信息' }}
            </div>
            <div
              v-for="(c, i) in chapters"
              :key="i"
              class="vs-chap"
              :style="{ cursor: c.seekSeconds === null ? 'default' : 'pointer' }"
              role="button"
              :tabindex="0"
              @click="c.seekSeconds !== null && seekTo(c.seekSeconds)"
              @keydown.enter="c.seekSeconds !== null && seekTo(c.seekSeconds)"
              @keydown.space.prevent="c.seekSeconds !== null && seekTo(c.seekSeconds)"
            >
              <span class="t">{{ c.anchor }}</span>
              <div>
                <div class="ti">
                  {{ c.title }}
                </div>
                <div class="desc">
                  {{ c.summary }}
                </div>
              </div>
              <span class="dur">{{ docMode ? '' : '+' }}</span>
            </div>
          </div>
        </div>
      </div>
      <div
        ref="column"
        class="col-scroll col-right"
        @scroll.passive="rememberReading"
      >
        <div
          v-show="showSummaryCol"
          id="wb-summary-col"
        >
          <div
            v-if="galleryImages.length > 0"
            id="wb-images-container"
            class="vs-archive-images"
            style="display:flex;"
          >
            <img
              v-for="(src, i) in galleryImages"
              v-show="!galleryErrors.has(i)"
              :key="i"
              :src="src"
              class="vs-archive-img"
              loading="lazy"
              @error="onGalleryError(i)"
            >
          </div>
          <div style="display: flex; flex-direction: column; gap: 26px; padding-bottom: 32px;">
            <div class="vs-receipt">
              <span class="vs-tag ok dot">{{ isRawRecord ? '已提取原文' : '总结完成' }}</span>
              <span class="seq">
                <b id="wb-parsed-at">{{ parsedAtLabel }}</b> · 用时 <span id="wb-proc-time">{{ procTime }}</span>s
                <span
                  v-if="modelLabel"
                  style="margin-left: 10px; font-size: 10px; color: var(--fg-muted);"
                >{{ modelLabel }}</span>
              </span>
            </div>
            <div
              v-if="isRawRecord"
              id="wb-ondemand-card"
              style="background: var(--ink-2); border: 1px solid var(--line); border-radius: 8px; padding: 16px; display: flex; flex-direction: column; gap: 12px;"
            >
              <p style="font-size: 13px; color: var(--fg-muted); margin: 0;">
                当前仅保存了平台原生内容，尚未生成 AI 总结。可按需执行以下独立步骤：
              </p>
              <div style="display: flex; flex-wrap: wrap; gap: 8px;">
                <button
                  id="btn-wb-run-summarize"
                  type="button"
                  class="vs-btn primary sm"
                  :disabled="summarizing"
                  @click="onRunSummarize"
                >
                  {{ summarizing ? '生成总结中...' : '生成 AI 总结' }}
                </button>
                <button
                  v-if="(video?.images?.length || 0) > 0 || galleryImages.length > 0"
                  id="btn-wb-run-ocr"
                  type="button"
                  class="vs-btn sm"
                  :disabled="ocring"
                  @click="onRunOcr"
                >
                  {{ ocring ? 'OCR 识别中...' : '提取图片文字 (OCR)' }}
                </button>
                <button
                  v-if="!docMode && video?.platform !== 'local'"
                  id="btn-wb-run-asr"
                  type="button"
                  class="vs-btn sm"
                  :disabled="!!submitting"
                  @click="emit('retranscribe', videoId)"
                >
                  启动语音转写 (ASR)
                </button>
              </div>
            </div>
            <div
              class="vs-statstrip"
            >
              <div
                v-show="!docMode"
                id="wb-stat-duration-wrap"
                class="vs-stat"
              >
                <span class="lbl"><span class="material-symbols-outlined mi-sm">schedule</span>时长</span><span
                  id="wb-stat-duration"
                  class="val"
                >{{ formatDuration(video?.duration) }}</span>
              </div>
              <div class="vs-stat">
                <span class="lbl"><span class="material-symbols-outlined mi-sm">list</span>章节</span><span
                  id="wb-stat-chap"
                  class="val"
                >{{ chapterCount }}<span class="u">段</span></span>
              </div>
              <div class="vs-stat">
                <span class="lbl"><span class="material-symbols-outlined mi-sm">bolt</span>高亮</span><span
                  id="wb-stat-hl"
                  class="val"
                >{{ highlights.length }}<span class="u">条</span></span>
              </div>
            </div>
            <template v-if="!isRawRecord">
              <div
                v-if="summary?.truncated_input"
                id="wb-summary-truncated-warning"
                style="display: flex; align-items: center; gap: 8px; padding: 10px 12px; border: 1px solid var(--warn); border-radius: 6px; color: var(--warn); font-size: 13px;"
              >
                <span class="material-symbols-outlined mi-sm">warning</span>
                <span>内容过长，本次总结只覆盖了前面一部分，后续内容未参与总结。</span>
              </div>
              <section
                class="vs-block"
              >
                <header class="h">
                  <span class="ix">01</span><h2>摘要</h2><span class="rule" />
                </header>
                <p id="wb-overview">
                  {{ summary?.overview || '无摘要内容' }}
                </p>
                <details
                  v-if="summary?.llm_stats"
                  style="margin-top:10px; color:var(--fg-muted); font-size:12px;"
                >
                  <summary style="cursor:pointer;">
                    查看模型用量
                  </summary>
                  内容分为 {{ summary.llm_stats.chunks }} 段，调用 {{ summary.llm_stats.calls }} 次，复用 {{ summary.llm_stats.cache_hits }} 段，耗时 {{ summary.llm_stats.elapsed_seconds }} 秒。
                  <span v-if="summary.llm_stats.total_tokens != null">服务商报告 {{ summary.llm_stats.total_tokens }} Token（{{ summary.llm_stats.usage_calls }} 次响应）。</span>
                </details>
              </section>
              <section
                class="vs-block"
              >
                <header class="h">
                  <span class="ix">02</span><h2>亮点</h2><span class="rule" /><span class="meta"><span id="wb-hl-count">{{ highlights.length }}</span> 条</span>
                </header>
                <div id="wb-highlights-list">
                  <div
                    v-if="highlights.length === 0"
                    style="padding:10px; color:var(--fg-subtle); font-style:italic;"
                  >
                    无亮点信息
                  </div>
                  <div
                    v-for="(h, i) in highlights"
                    :key="i"
                    class="vs-hl"
                    :style="{ cursor: h.seekSeconds !== null ? 'pointer' : '' }"
                    :role="h.seekSeconds !== null ? 'button' : undefined"
                    :tabindex="h.seekSeconds !== null ? 0 : undefined"
                    :aria-label="h.seekSeconds !== null ? `跳转到亮点：${h.content}` : undefined"
                    @click="h.seekSeconds !== null && seekTo(h.seekSeconds)"
                    @keydown.enter="h.seekSeconds !== null && seekTo(h.seekSeconds)"
                    @keydown.space.prevent="h.seekSeconds !== null && seekTo(h.seekSeconds)"
                  >
                    <span class="idx">{{ h.idx }}</span>
                    <div class="body">
                      {{ h.content }}
                    </div>
                  </div>
                </div>
              </section>
              <div
                id="wb-tags-list"
                class="vs-tags-inline"
              >
                <span
                  v-for="(k, i) in keywords"
                  :key="i"
                  class="vs-tag-inline"
                  :data-keyword="k"
                  role="button"
                  tabindex="0"
                  :aria-label="`在原文中查找 “${k}”`"
                  :title="`在原文中查找 “${k}”`"
                  @click="filterByKeyword(k)"
                  @keydown.enter.prevent="filterByKeyword(k)"
                ><span class="hash">#</span>{{ k }}</span>
              </div>
              <section
                class="vs-block"
              >
                <header class="h">
                  <span class="ix">03</span><h2>思考</h2><span class="rule" />
                </header>
                <div
                  id="wb-thoughts-list"
                  ref="thoughtsListRef"
                  style="display: flex; flex-direction: column; gap: 10px;"
                >
                  <template
                    v-for="(t, i) in thoughts"
                    :key="i"
                  >
                    <div
                      v-if="typeof t === 'string'"
                      class="vs-hl"
                      style="background:var(--ink-2); border-color:var(--line);"
                    >
                      <span
                        class="n"
                        style="background:var(--accent-lo); color:white;"
                      >●</span><span class="txt">{{ t }}</span>
                    </div>
                    <div
                      v-else
                      class="vs-qa"
                    >
                      <div class="q">
                        {{ t?.q || '' }}
                      </div><div class="a">
                        {{ t?.a || '' }}
                      </div>
                    </div>
                  </template>
                </div>
              </section>
            </template>
            <section
              v-else
              id="wb-raw-content"
              class="vs-block"
            >
              <header class="h">
                <span class="ix">原文</span><h2>原生内容与字幕</h2><span class="rule" />
              </header>
              <ReadingPanel
                v-if="hasRawTranscript"
                :transcript="transcript"
                active-tab="summary"
                @seek="seekTo"
              />
              <p
                v-else
                style="color: var(--fg-muted); font-size: 13px; margin: 0;"
              >
                该内容暂无平台原生文本/字幕。可直接在左侧播放原媒体，或点击上方「启动语音转写 (ASR)」/「生成 AI 总结」。
              </p>
            </section>
          </div>
        </div>

        <div
          v-show="showReadingCol"
          id="wb-reading-col"
          class="vs-reading"
        >
          <span
            class="vs-eyebrow"
            style="display: block; margin-bottom: 12px;"
          >全文字幕转写</span>
          <section
            v-if="citation"
            ref="citationCard"
            class="citation-card"
            aria-label="引用原文"
          >
            <p v-if="citationTime !== null">
              引用位置 {{ formatDuration(citationTime) }}
            </p>
            <p
              v-if="citationSpan"
              class="citation-excerpt"
            >
              {{ citationSpan.before }}<mark>{{ citationSpan.matched }}</mark>{{ citationSpan.after }}
            </p>
            <template v-else>
              <p>{{ citation.location ? '原文已更新或无法核对位置，以下是当时的摘录。' : '以下是引用摘录，未提供可定位的原文位置。' }}</p>
              <p class="citation-excerpt">
                {{ citation.excerpt }}
              </p>
            </template>
          </section>
          <ReadingPanel
            ref="readingPanelRef"
            :citation-line="citationLine"
            :transcript="transcript"
            :active-tab="activeTab"
            @seek="seekTo"
          />
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.citation-return { padding: 6px 16px; background: var(--ink-1); border-bottom: 1px solid var(--line); }
.citation-card { margin-bottom: 18px; padding: 12px; border-inline-start: 2px solid var(--accent); background: var(--ink-2); }
.citation-card > p { margin: 8px 0 0; font-size: 13px; }
.citation-excerpt { white-space: pre-wrap; overflow-wrap: anywhere; }
.citation-excerpt mark, :deep(.citation-line) { background: var(--signal-8); color: var(--signal-0); }
.saved-link { width: min(620px, 100%); margin: auto; padding: 28px; overflow: auto; overflow-wrap: anywhere; }
.saved-link h2 { margin: 10px 0; }
.saved-link p { color: var(--fg-3); font-size: 14px; line-height: 1.6; }
.saved-link .link-text { font-family: var(--font-mono); margin: 20px 0; }
.saved-link > div { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 14px; }
</style>
