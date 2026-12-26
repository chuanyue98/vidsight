<script setup>
import { reactive, ref, watch, nextTick, onMounted, onUnmounted, defineAsyncComponent } from "vue";
import { isNavigationFailure } from "vue-router";
import { router } from "./router.js";
import { getAnalysisDetail, getConfigBool, DEFAULT_CONFIG, getServerConfig, reanalyzeAnalysis, retranscribeAnalysis } from "./lib/api.js";
import { useAppStore } from "./stores/app.js";
import HomeScreen from "./components/HomeScreen.vue";
import ProcessingPanel from "./components/ProcessingPanel.vue";
import { displayTitle, firstImage, formatDuration, isDocumentItem, platformLabel } from "./lib/content.js";
import { debugLog, reportError } from "./lib/debug.js";
import { notify, confirmDialog, notifyImageLoadFailed, vLazyImg } from "./lib/ui.js";

const CollectionPanel = defineAsyncComponent(() => import("./components/CollectionPanel.vue"));
const LibraryPanel = defineAsyncComponent(() => import("./components/LibraryPanel.vue"));
const WorkbenchPanel = defineAsyncComponent(() => import("./components/WorkbenchPanel.vue"));
const ChatDrawer = defineAsyncComponent(() => import("./components/ChatDrawer.vue"));
const RewriteModal = defineAsyncComponent(() => import("./components/RewriteModal.vue"));
const TranscriptPanel = defineAsyncComponent(() => import("./components/TranscriptPanel.vue"));
const SettingsPanel = defineAsyncComponent(() => import("./components/SettingsPanel.vue"));
const JobCenter = defineAsyncComponent(() => import("./components/JobCenter.vue"));
const KnowledgeSearch = defineAsyncComponent(() => import("./components/KnowledgeSearch.vue"));
const QuickPreview = defineAsyncComponent(() => import("./components/QuickPreview.vue"));
const previewInput = ref("");
const jobsOpen = ref(false);
const submitting = ref(null);

const store = useAppStore();

const appIconUrl = `${import.meta.env.BASE_URL}vidsight-icon.svg`;

const useLlm = ref(getConfigBool("use_llm", DEFAULT_CONFIG.use_llm));
watch(useLlm, (v) => localStorage.setItem("use_llm", String(v)));
watch(() => store.configVersion, () => {
  useLlm.value = getConfigBool("use_llm", DEFAULT_CONFIG.use_llm);
});

const failedImages = reactive(new Set());
function onImgError(id) {
  failedImages.add(id);
  notifyImageLoadFailed();
}

const processingPanelRef = ref(null);
const workbenchPanelRef = ref(null);
const collectionUrl = ref("");
const collectionExtractOnly = ref(false);
let stopRouteSync = null;
let mounted = true;
let detailRequest = 0;

function formatShortDate(d) {
  if (!d) return "";
  const normalized =
    typeof d === "string" && /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(d.trim())
      ? `${d.trim().replace(" ", "T")}Z`
      : d;
  const dt = new Date(normalized);
  if (isNaN(dt.getTime())) return String(d);
  return dt.toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
}

async function runPanelAction(action) {
  if (!processingPanelRef.value) await nextTick();
  if (processingPanelRef.value) action(processingPanelRef.value);
}

function onResolveList(url, { extractOnly = false } = {}) {
  collectionUrl.value = url;
  collectionExtractOnly.value = extractOnly;
  showScreen("collection");
}

function onExtractRaw(url) {
  showScreen("processing");
  runPanelAction((panel) => panel.startExtract(url));
}

function onCollectionBatchParse(urls) {
  const extractOnly = collectionExtractOnly.value;
  showScreen("processing");
  runPanelAction((panel) => panel.startBatchParse(urls, { extractOnly }));
}

async function loadLibrary() {
  const result = await store.loadLibrary();
  if (!result.ok) {
    notify("无法加载内容库: " + result.error, "error");
  }
}

function onPreviewSaved({ record_id: id, reused }) {
  previewInput.value = "";
  notify(reused ? "已有记录，已保留原有内容，未写入本次速览" : "已保存原文和摘要，未归档媒体", "success");
  store.refreshLibrary();
  loadLibrary();
  viewDetail(id);
}

function onProcessingStart() {
  showScreen("processing");
}

function onProcessingComplete(finalData, finalDuration, meta = {}) {
  store.workbenchData = { ...finalData, procTime: finalDuration };
  store.currentVideoId = finalData?.video?.id || finalData?.video?.bvid;
  showScreen("workbench");
  if (meta?.extractOnly) {
    const isRaw = finalData?.summary?.mode === "raw";
    notify(isRaw ? "原文提取完成" : "已打开该链接的原文内容", "success");
    if (!isRaw) {
      nextTick(() => {
        workbenchPanelRef.value?.switchTab?.("reading");
      });
    }
  }
  loadLibrary();
}

function onProcessingExit() {
  showScreen("home");
}

function showScreen(name) {
  if (store.activeScreen === name) return;
  if (store.isProofreading && name !== "workbench") {
    notify("AI 字幕校对进行中，请稍候再切换", "info");
    return;
  }
  // Leaving the settings screen with unsaved edits is destructive (the
  // user would silently lose everything they just typed), so intercept
  // the switch and confirm first. Stays on settings if they cancel.
  if (store.activeScreen === "settings" && store.settingsDirty) {
    confirmDialog({
      title: "未保存的设置",
      message: "有未保存的修改，离开将丢失。确定要离开吗？",
      okText: "离开",
      danger: true,
    }).then((ok) => {
      if (ok) {
        store.settingsDirty = false;
        showScreen(name);
      }
    });
    return;
  }
  const prevScreen = store.activeScreen;
  store.activeScreen = name;
  const currentRoute = router.currentRoute.value;
  if (currentRoute && currentRoute.name !== name) {
    const target =
      name === "workbench"
        ? store.currentVideoId
          ? { name, params: { id: store.currentVideoId } }
          : { name: "home" }
        : { name };
    router
      .push(target)
      .then((failure) => {
        if (failure && isNavigationFailure(failure) && store.activeScreen === name) {
          store.activeScreen = prevScreen;
        }
      })
      .catch(() => {});
  }
  debugLog("[View] Switching to:", name);
  if (name === "home") loadLibrary();
}

const knowledgePanel = ref(null);
const returnToKnowledge = ref(false);
const focusedCitation = ref(null);

async function openCitation(id, item) {
  const citation = item || null;
  focusedCitation.value = citation;
  returnToKnowledge.value = true;
  await viewDetail(id);
  if (store.activeScreen === 'library') {
    knowledgePanel.value?.reopen();
    returnToKnowledge.value = false;
    focusedCitation.value = null;
  }
}

watch(() => store.activeScreen, async screen => {
  if (screen !== 'library' || !returnToKnowledge.value) return;
  await nextTick();
  if (store.activeScreen !== 'library') return;
  knowledgePanel.value?.reopen();
  returnToKnowledge.value = false;
  focusedCitation.value = null;
});

async function viewDetail(id) {
  if (workbenchPanelRef.value?.isProofreading && id !== workbenchPanelRef.value?.proofreadingVideoId) {
    notify("AI 字幕校对进行中，请稍候再切换", "info");
    return;
  }
  if (store.currentlyLoadingId === id) return;
  store.currentlyLoadingId = id;
  const request = ++detailRequest;
  function matchesRoute() {
    const route = router.currentRoute.value;
    return route.name === "workbench" && String(route.params.id) === String(id);
  }
  try {
    if (!matchesRoute()) {
      const navFailure = await router.push({ name: "workbench", params: { id } });
      if (navFailure || request !== detailRequest || !matchesRoute()) return;
    }
    debugLog("[Data] Fetching detail for:", id);
    const data = await getAnalysisDetail(id);
    if (request !== detailRequest || !matchesRoute()) return;
    store.workbenchData = data;
    store.currentVideoId = id;
    showScreen("workbench");
  } catch (e) {
    if (request !== detailRequest || !matchesRoute()) return;
    reportError("View detail failed:", e);
    notify("无法加载记录: " + (e?.message ?? String(e)), "error");
    const fallbackScreen = ["home", "processing", "library"].find((s) => store.activeScreen === s) || "home";
    await router.replace({ name: fallbackScreen }).catch(() => {});
    if (store.activeScreen === null) {
      store.activeScreen = fallbackScreen;
      if (fallbackScreen === "home") loadLibrary();
    }
  } finally {
    if (request === detailRequest) store.currentlyLoadingId = null;
  }
}

function onWorkbenchRefresh(id = store.currentVideoId) {
  const route = router.currentRoute.value;
  if (id && route.name === "workbench" && String(route.params.id) === String(id)) viewDetail(id);
}

function onWorkbenchDeleted(id = store.currentVideoId) {
  store.refreshLibrary();
  onLibraryChanged([id]);
}

function clearWorkbench() {
  store.currentVideoId = null;
  store.workbenchData = null;
  store.chatOpen = false;
  store.rewriteOpen = false;
}

function onLibraryChanged(ids) {
  const includesId = (id) => id != null && (ids == null || ids.some((deletedId) => String(deletedId) === String(id)));
  if (includesId(store.currentlyLoadingId)) {
    detailRequest += 1;
    store.currentlyLoadingId = null;
  }
  if (includesId(store.currentVideoId)) clearWorkbench();
  const route = router.currentRoute.value;
  if (route.name === "workbench" && includesId(route.params.id) && !store.currentlyLoadingId) {
    router.replace({ name: "library" }).catch(() => {});
  }
  loadLibrary();
}

async function trackJob(jobId, label, retry = null) {
  jobsOpen.value = false;
  if (store.activeScreen !== "processing") {
    const failure = await router.push({ name: "processing" });
    if (failure || !mounted || router.currentRoute.value.name !== "processing") return;
  }
  runPanelAction((panel) => panel.startJob(jobId, label, retry));
}

async function submitRerun(id, transcribe = false, retry = false) {
  if (submitting.value || !id) return;
  submitting.value = transcribe ? "retranscribe" : "reanalyze";
  try {
    const { job_id } = await (transcribe ? retranscribeAnalysis(id) : reanalyzeAnalysis(id));
    if (!mounted) return;
    const expectedScreen = retry ? "processing" : "workbench";
    if (store.activeScreen !== expectedScreen || store.currentVideoId !== id || store.isProofreading) {
      notify("已提交，可在任务中心查看进度", "info");
      return;
    }
    await trackJob(job_id, id, () => submitRerun(id, transcribe, true));
  } catch (e) {
    notify((transcribe ? "重新 ASR" : "重新解析") + "失败: " + (e?.message ?? String(e)), "error");
  } finally {
    submitting.value = null;
  }
}

function onRewriteSuccess() {
  store.rewriteOpen = false;
  onWorkbenchRefresh();
}

function onMessage(event) {
  workbenchPanelRef.value?.handlePlayerMessage?.(event);
}

onMounted(async () => {
  window.addEventListener("message", onMessage);
  await router.isReady();
  if (!mounted) return;
  if (router.currentRoute.value.name !== "settings") {
    getServerConfig().then((config) => {
      if (!mounted) return;
      store.sandbox = config?.sandbox === true;
      if (config && "has_env_api_key" in config) store.hasEnvApiKey = Boolean(config.has_env_api_key);
    }).catch(() => {});
  }
  stopRouteSync = router.afterEach((to, _from, failure) => {
    if (failure) return;
    if (!store.activeScreen || !to.name) return;
    if (to.name === "workbench") {
      const id = to.params.id;
      if (id && String(store.currentVideoId) !== String(id)) {
        viewDetail(id);
      } else {
        showScreen("workbench");
      }
      return;
    }
    showScreen(to.name);
  });
  if (store.activeScreen !== null) return;
  const currentRoute = router.currentRoute.value;
  if (currentRoute && currentRoute.name === "workbench" && currentRoute.params.id) {
    loadLibrary();
    viewDetail(currentRoute.params.id);
  } else if (currentRoute && currentRoute.name && currentRoute.name !== "home") {
    loadLibrary();
    showScreen(currentRoute.name);
  } else {
    showScreen("home");
  }
});

onUnmounted(() => {
  mounted = false;
  window.removeEventListener("message", onMessage);
  stopRouteSync?.();
});

defineExpose({
  requestProofread: () => workbenchPanelRef.value?.requestProofread(),
  updatePlaybackTime: (t) => workbenchPanelRef.value?.updatePlaybackTime(t),
  get isProofreading() { return workbenchPanelRef.value?.isProofreading ?? false; },
  get proofreadingVideoId() { return workbenchPanelRef.value?.proofreadingVideoId ?? null; },
  startParse: (url) => runPanelAction((panel) => panel.startParse(url)),
  handleFileUpload: (file) => runPanelAction((panel) => panel.handleFileUpload(file)),
  startBatchParse: (urls) => {
    showScreen("processing");
    runPanelAction((panel) => panel.startBatchParse(urls));
  },
  showScreen,
  viewDetail,
  get currentVideoId() { return store.currentVideoId; },
});
</script>

<template>
  <div
    v-if="store.sandbox"
    class="sandbox-notice"
    role="status"
  >
    临时测试库 · 停止测试服务后清除
  </div>
  <div class="app-root">
    <aside
      id="sidebar"
      class="vs-side"
      style="width: 244px; flex-shrink: 0;"
    >
      <div class="brand-row">
        <div
          id="btn-brand-home"
          class="vs-mark"
          role="button"
          tabindex="0"
          aria-label="返回首页"
          @click="showScreen('home')"
          @keydown.enter="showScreen('home')"
          @keydown.space.prevent="showScreen('home')"
        >
          <img
            :src="appIconUrl"
            alt=""
            class="vs-app-icon"
          >
        </div>
        <div
          id="btn-wordmark-home"
          class="vs-wordmark"
          role="button"
          tabindex="0"
          aria-label="返回首页"
          @click="showScreen('home')"
          @keydown.enter="showScreen('home')"
          @keydown.space.prevent="showScreen('home')"
        >
          vidsight<span class="dot">.</span><span class="frag">lib</span>
        </div>
      </div>

      <div style="padding: 12px 12px 0;">
        <button
          id="btn-sidebar-new"
          class="vs-btn primary"
          style="width: 100%; justify-content: center;"
          @click="showScreen('home')"
        >
          <span class="material-symbols-outlined mi-sm">add</span>
          新建解析
        </button>
        <button
          id="btn-sidebar-jobs"
          type="button"
          class="vs-btn ghost"
          style="width: 100%; justify-content: center; margin-top: 6px;"
          @click="jobsOpen = true"
        >
          <span class="material-symbols-outlined mi-sm">checklist</span>任务中心
        </button>
      </div>

      <div class="scroll">
        <div class="group-label">
          <span>浏览历史</span>
          <span
            id="history-count"
            class="ct"
          >{{ store.libraryTotal }}</span>
        </div>
        <div id="history-list">
          <div
            v-for="item in store.libraryItems.slice(0, 15)"
            :key="item.id"
            class="vs-history-item"
            :class="{ active: store.currentVideoId === item.id }"
            role="button"
            :tabindex="0"
            @click="viewDetail(item.id)"
            @keydown.enter="viewDetail(item.id)"
            @keydown.space.prevent="viewDetail(item.id)"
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
                style="width:100%; height:100%; display:flex; align-items:center; justify-content:center; font-family:var(--font-mono); font-size:10px; color:var(--fg-disabled);"
              >
                {{ platformLabel(item).slice(0, 2) }}
              </div>
              <span
                v-if="!isDocumentItem(item) && item.duration"
                class="pill"
              >{{ formatDuration(item.duration) }}</span>
            </div>
            <div style="flex:1; min-width:0;">
              <div class="ti">
                {{ displayTitle(item) }}
              </div>
              <div class="meta">
                {{ formatShortDate(item.created_at) }}
              </div>
            </div>
          </div>
        </div>
      </div>

      <div style="padding: 10px 14px; border-top: 1px solid var(--line); display: flex; align-items: center; gap: 6px; flex-shrink: 0;">
        <label
          class="vs-side-ai-toggle"
          title="启用 LLM 智能总结"
          style="display:flex; align-items:center; gap:6px; cursor:pointer; font-size:11px; color:var(--fg-subtle); white-space:nowrap;"
        >
          <input
            id="sidebar-ai-toggle"
            v-model="useLlm"
            type="checkbox"
            style="accent-color: var(--accent);"
          >
          <span class="material-symbols-outlined mi-sm">bolt</span>
          <span class="vs-mono">AI {{ useLlm ? '开' : '关' }}</span>
        </label>
        <div style="flex: 1;" />
        <button
          id="btn-sidebar-transcript"
          class="vs-btn ghost icon vs-side-tool"
          :class="{ active: store.activeScreen === 'transcript' }"
          type="button"
          aria-label="提取文案"
          data-tip="提取文案"
          @click="showScreen('transcript')"
        >
          <span class="material-symbols-outlined mi-md">subtitles</span>
        </button>
        <button
          id="btn-sidebar-lib"
          class="vs-btn ghost icon vs-side-tool"
          :class="{ active: store.activeScreen === 'library' }"
          type="button"
          aria-label="内容库"
          data-tip="内容库"
          @click="showScreen('library')"
        >
          <span class="material-symbols-outlined mi-md">video_library</span>
        </button>
        <button
          id="btn-sidebar-settings"
          class="vs-btn ghost icon vs-side-tool"
          :class="{ active: store.activeScreen === 'settings' }"
          type="button"
          aria-label="设置"
          data-tip="设置"
          @click="showScreen('settings')"
        >
          <span class="material-symbols-outlined mi-md">settings</span>
        </button>
        <div style="flex: 1;" />
      </div>
    </aside>

    <div
      id="screens"
      style="flex: 1; min-width: 0; display: flex; flex-direction: column;"
    >
      <section
        v-show="store.activeScreen === 'home'"
        id="screen-home"
        class="vs-home vs-screen"
      >
        <HomeScreen
          :items="store.libraryItems"
          :total="store.libraryTotal"
          @parse="processingPanelRef?.startParse($event)"
          @upload="processingPanelRef?.handleFileUpload($event)"
          @resolve-list="onResolveList"
          @extract-raw="onExtractRaw"
          @preview="previewInput = $event"
          @bookmarked="store.refreshLibrary(); loadLibrary()"
          @open="viewDetail"
          @open-settings="showScreen('settings')"
          @browse-library="loadLibrary(); showScreen('library')"
        />
      </section>

      <section
        v-if="store.activeScreen === 'collection'"
        id="screen-collection"
        class="vs-screen library-screen"
      >
        <CollectionPanel
          :url="collectionUrl"
          :extract-only="collectionExtractOnly"
          @back="showScreen('home')"
          @parse-batch="onCollectionBatchParse"
        />
      </section>

      <section
        v-show="store.activeScreen === 'library'"
        id="screen-library"
        class="vs-screen library-screen"
      >
        <LibraryPanel
          :active="store.activeScreen === 'library'"
          @open="viewDetail"
          @changed="onLibraryChanged"
        >
          <template #knowledge>
            <KnowledgeSearch
              v-if="store.activeScreen === 'library' || returnToKnowledge"
              ref="knowledgePanel"
              @open="openCitation"
            />
          </template>
        </LibraryPanel>
      </section>

      <section
        v-show="store.activeScreen === 'transcript'"
        id="screen-transcript"
        class="vs-screen"
      >
        <TranscriptPanel />
      </section>

      <section
        v-show="store.activeScreen === 'processing'"
        id="screen-processing"
        class="vs-proc vs-screen"
      >
        <ProcessingPanel
          ref="processingPanelRef"
          @start="onProcessingStart"
          @complete="onProcessingComplete"
          @exit="onProcessingExit"
        />
      </section>

      <section
        v-show="store.activeScreen === 'workbench'"
        id="screen-workbench"
        class="vs-screen"
        style="flex-direction: column;"
      >
        <WorkbenchPanel
          ref="workbenchPanelRef"
          :video-id="store.currentVideoId"
          :data="store.workbenchData"
          :submitting="submitting"
          :citation="String(focusedCitation?.id) === String(store.currentVideoId) ? focusedCitation : null"
          :return-to-knowledge="returnToKnowledge"
          @return-to-knowledge="showScreen('library')"
          @preview="previewInput = $event"
          @open-chat="store.chatOpen = true"
          @open-rewrite="store.rewriteOpen = true"
          @refresh="onWorkbenchRefresh"
          @deleted="onWorkbenchDeleted"
          @reanalyze="submitRerun($event)"
          @retranscribe="submitRerun($event, true)"
        />
      </section>

      <section
        v-show="store.activeScreen === 'settings'"
        id="screen-settings"
        class="vs-screen"
        style="flex-direction: column; padding: 24px 32px; overflow: hidden;"
      >
        <div style="margin-bottom: 16px; display: flex; align-items: center; gap: 12px; width: 100%; max-width: 960px; margin-left: auto; margin-right: auto;">
          <span
            class="material-symbols-outlined"
            style="color: var(--accent);"
          >settings</span>
          <h2 style="font-size: 18px; font-weight: 600;">
            系统设置
          </h2>
        </div>
        <SettingsPanel :active="store.activeScreen === 'settings'" />
      </section>
    </div>

    <JobCenter
      v-if="jobsOpen"
      @close="jobsOpen = false"
      @open-record="jobsOpen = false; viewDetail($event)"
      @track="trackJob"
    />

    <QuickPreview
      v-if="previewInput"
      :input="previewInput"
      @close="previewInput = ''"
      @saved="onPreviewSaved"
    />
    <ChatDrawer
      :video-id="store.currentVideoId"
      :open="store.chatOpen"
      @close="store.chatOpen = false"
    />

    <RewriteModal
      :video-id="store.currentVideoId"
      :open="store.rewriteOpen"
      :original-summary="store.workbenchData?.summary"
      :original-overview="store.workbenchData?.summary?.overview || ''"
      @close="store.rewriteOpen = false"
      @success="onRewriteSuccess"
    />

    <div
      id="toast-root"
      class="vs-toast-root"
      aria-live="polite"
      aria-atomic="true"
    />

    <div
      id="confirm-modal"
      class="vs-confirm hidden"
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-title"
    >
      <div class="vs-confirm-card">
        <div class="vs-confirm-icon">
          <span class="material-symbols-outlined">warning</span>
        </div>
        <div class="vs-confirm-body">
          <h2 id="confirm-title">
            确认操作
          </h2>
          <p id="confirm-message">
            此操作不可撤销。
          </p>
          <div class="vs-confirm-actions">
            <button
              id="confirm-cancel"
              class="vs-btn"
              type="button"
            >
              取消
            </button>
            <button
              id="confirm-ok"
              class="vs-btn danger"
              type="button"
            >
              确认
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Mobile-only bottom nav. Hidden by .vs-mobile-nav CSS at >720px;
         reuses the same showScreen() handlers as the desktop sidebar. -->
    <nav
      class="vs-mobile-nav"
      aria-label="主导航"
    >
      <button
        type="button"
        class="vs-mobile-nav-btn"
        :class="{ active: store.activeScreen === 'home' }"
        aria-label="新建解析"
        @click="showScreen('home')"
      >
        <span class="material-symbols-outlined">add</span>
        新建
      </button>
      <button
        type="button"
        class="vs-mobile-nav-btn"
        :class="{ active: store.activeScreen === 'library' }"
        aria-label="内容库"
        @click="showScreen('library')"
      >
        <span class="material-symbols-outlined">video_library</span>
        内容库
      </button>
      <button
        type="button"
        class="vs-mobile-nav-btn"
        :class="{ active: store.activeScreen === 'transcript' }"
        aria-label="提取文案"
        @click="showScreen('transcript')"
      >
        <span class="material-symbols-outlined">subtitles</span>
        文案
      </button>
      <button
        type="button"
        class="vs-mobile-nav-btn"
        :class="{ on: useLlm }"
        :aria-pressed="useLlm"
        aria-label="切换 AI 总结"
        @click="useLlm = !useLlm"
      >
        <span class="material-symbols-outlined">bolt</span>
        AI
      </button>
      <button
        type="button"
        class="vs-mobile-nav-btn"
        :class="{ active: store.activeScreen === 'settings' }"
        aria-label="设置"
        @click="showScreen('settings')"
      >
        <span class="material-symbols-outlined">settings</span>
        设置
      </button>
      <button
        type="button"
        aria-label="任务中心"
        class="vs-mobile-nav-btn"
        @click="jobsOpen = true"
      >
        <span class="material-symbols-outlined">checklist</span>
        任务
      </button>
    </nav>
  </div>
</template>
