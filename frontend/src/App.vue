<script setup>
import { reactive, ref, watch, onMounted, onUnmounted, defineAsyncComponent } from "vue";
import { router } from "./router.js";
import { getAnalysisDetail, getConfigBool, DEFAULT_CONFIG, reanalyzeAnalysis, retranscribeAnalysis } from "./lib/api.js";
import { useAppStore } from "./stores/app.js";
import HomeScreen from "./components/HomeScreen.vue";
import { displayTitle, firstImage, formatDuration, isDocumentItem, platformLabel } from "./lib/content.js";
import { debugLog } from "./lib/debug.js";
import { notify, confirmDialog, notifyImageLoadFailed, vLazyImg } from "./lib/ui.js";

const CollectionPanel = defineAsyncComponent(() => import("./components/CollectionPanel.vue"));
const LibraryPanel = defineAsyncComponent(() => import("./components/LibraryPanel.vue"));
const ProcessingPanel = defineAsyncComponent(() => import("./components/ProcessingPanel.vue"));
const WorkbenchPanel = defineAsyncComponent(() => import("./components/WorkbenchPanel.vue"));
const ChatDrawer = defineAsyncComponent(() => import("./components/ChatDrawer.vue"));
const RewriteModal = defineAsyncComponent(() => import("./components/RewriteModal.vue"));
const TranscriptPanel = defineAsyncComponent(() => import("./components/TranscriptPanel.vue"));
const SettingsPanel = defineAsyncComponent(() => import("./components/SettingsPanel.vue"));

const store = useAppStore();

const appIconUrl = `${import.meta.env.BASE_URL}vidsight-icon.svg`;

const useLlm = ref(getConfigBool("use_llm", DEFAULT_CONFIG.use_llm));
watch(useLlm, (v) => localStorage.setItem("use_llm", String(v)));

const failedImages = reactive(new Set());
function onImgError(id) {
  failedImages.add(id);
  notifyImageLoadFailed();
}

const processingPanelRef = ref(null);
const workbenchPanelRef = ref(null);
const collectionUrl = ref("");
let stopRouteSync = null;

function onResolveList(url) {
  collectionUrl.value = url;
  showScreen("collection");
}

function onCollectionBatchParse(urls) {
  showScreen("processing");
  processingPanelRef.value?.startBatchParse(urls);
}

async function loadLibrary() {
  const result = await store.loadLibrary();
  if (!result.ok) {
    notify("无法加载内容库: " + result.error, "error");
  }
}

function onProcessingStart() {
  showScreen("processing");
}

function onProcessingComplete(finalData, finalDuration) {
  store.workbenchData = { ...finalData, procTime: finalDuration };
  store.currentVideoId = finalData?.video?.id || finalData?.video?.bvid;
  showScreen("workbench");
  loadLibrary();
}

function onProcessingExit() {
  showScreen("home");
}

function showScreen(name) {
  if (store.activeScreen === name) return;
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
  store.activeScreen = name;
  debugLog("[View] Switching to:", name);
  const currentRoute = router.currentRoute.value;
  if (currentRoute && currentRoute.name !== name) {
    if (name === "workbench") {
      if (store.currentVideoId) {
        router.push({ name, params: { id: store.currentVideoId } }).catch(() => {});
      } else {
        router.push({ name: "home" }).catch(() => {});
      }
    } else {
      router.push({ name }).catch(() => {});
    }
  }
  if (name === "home") loadLibrary();
  if (name === "library") store.refreshLibrary();
}

async function viewDetail(id) {
  if (workbenchPanelRef.value?.isProofreading && id !== workbenchPanelRef.value?.proofreadingVideoId) {
    notify("AI 字幕校对进行中，请稍候再切换", "info");
    return;
  }
  if (store.currentlyLoadingId === id) return;
  store.currentlyLoadingId = id;
  const currentRoute = router.currentRoute.value;
  if (currentRoute && (currentRoute.name !== "workbench" || String(currentRoute.params.id) !== String(id))) {
    await router.push({ name: "workbench", params: { id } }).catch(() => {});
  }
  try {
    debugLog("[Data] Fetching detail for:", id);
    const data = await getAnalysisDetail(id);
    const activeRoute = router.currentRoute.value;
    if (activeRoute && (activeRoute.name !== "workbench" || String(activeRoute.params.id) !== String(id))) {
      debugLog("[Data] Discarding stale fetch or navigated away for:", id);
      return;
    }
    store.workbenchData = data;
    store.currentVideoId = id;
    showScreen("workbench");
  } catch (e) {
    reportError("View detail failed:", e);
    notify("无法加载记录: " + (e?.message ?? String(e)), "error");
    const fallbackScreen = ["home", "processing", "library"].find((s) => store.activeScreen === s) || "home";
    router.push({ name: fallbackScreen }).catch(() => {});
  } finally {
    if (store.currentlyLoadingId === id) store.currentlyLoadingId = null;
  }
}

function onWorkbenchRefresh() {
  if (store.currentVideoId) viewDetail(store.currentVideoId);
}

function onWorkbenchDeleted() {
  store.refreshLibrary();
  showScreen("library");
}

async function onReanalyze(id) {
  try {
    const { job_id } = await reanalyzeAnalysis(id);
    onProcessingStart();
    processingPanelRef.value?.startJob(job_id);
  } catch (e) {
    notify("重新解析失败: " + (e?.message ?? String(e)), "error");
  }
}

async function onRetranscribe(id) {
  try {
    const { job_id } = await retranscribeAnalysis(id);
    onProcessingStart();
    processingPanelRef.value?.startJob(job_id);
  } catch (e) {
    notify("重新 ASR 失败: " + (e?.message ?? String(e)), "error");
  }
}

function onRewriteSuccess() {
  store.rewriteOpen = false;
  if (store.currentVideoId) viewDetail(store.currentVideoId);
}

function onMessage(event) {
  // Only accept messages from the same origin to prevent untrusted
  // cross-origin frames from driving playback state.
  if (event.origin !== window.location.origin) {
    console.warn("Rejected postMessage from untrusted origin:", event.origin);
    return;
  }
  try {
    const data = typeof event.data === "string" ? JSON.parse(event.data) : event.data;
    if (data.event === "infoDelivery" && data.info && data.info.currentTime) {
      workbenchPanelRef.value?.updatePlaybackTime?.(data.info.currentTime);
    } else if (data.type === "timeupdate" && typeof data.data === "number") {
      workbenchPanelRef.value?.updatePlaybackTime?.(data.data);
    }
  } catch (_) { /* ignore cross-origin message errors */ }
}

onMounted(async () => {
  window.addEventListener("message", onMessage);

  await router.isReady();
  stopRouteSync = router.afterEach((to) => {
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
  loadLibrary();
  if (store.activeScreen !== null) return;
  const currentRoute = router.currentRoute.value;
  if (currentRoute && currentRoute.name === "workbench" && currentRoute.params.id) {
    viewDetail(currentRoute.params.id);
  } else if (currentRoute && currentRoute.name && currentRoute.name !== "home") {
    showScreen(currentRoute.name);
  } else {
    showScreen("home");
  }
});

onUnmounted(() => {
  window.removeEventListener("message", onMessage);
  stopRouteSync?.();
});

defineExpose({
  requestProofread: () => workbenchPanelRef.value?.requestProofread(),
  updatePlaybackTime: (t) => workbenchPanelRef.value?.updatePlaybackTime(t),
  get isProofreading() { return workbenchPanelRef.value?.isProofreading ?? false; },
  get proofreadingVideoId() { return workbenchPanelRef.value?.proofreadingVideoId ?? null; },
  startParse: (url) => processingPanelRef.value?.startParse(url),
  handleFileUpload: (file) => processingPanelRef.value?.handleFileUpload(file),
  startBatchParse: (urls) => {
    showScreen("processing");
    processingPanelRef.value?.startBatchParse(urls);
  },
  showScreen,
  viewDetail,
  get currentVideoId() { return store.currentVideoId; },
});
</script>

<template>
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
                {{ new Date(item.created_at).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }) }}
              </div>
            </div>
          </div>
        </div>
      </div>

      <div style="padding: 10px 14px; border-top: 1px solid var(--line); display: flex; align-items: center; gap: 10px; flex-shrink: 0;">
        <label
          class="vs-side-ai-toggle"
          title="启用 LLM 智能总结"
          style="display:flex; align-items:center; gap:6px; cursor:pointer; font-size:11px; color:var(--fg-subtle);"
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
        <div
          class="vs-mono"
          style="font-size: 10px; color: var(--fg-disabled);"
        >
          V2.4.2
        </div>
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
          @open="viewDetail"
          @open-settings="showScreen('settings')"
          @browse-library="loadLibrary(); showScreen('library')"
        />
      </section>

      <section
        v-if="store.activeScreen === 'collection'"
        id="screen-collection"
        class="vs-screen"
        style="flex-direction: column; padding: 24px 32px;"
      >
        <CollectionPanel
          :url="collectionUrl"
          @back="showScreen('home')"
          @parse-batch="onCollectionBatchParse"
        />
      </section>

      <section
        v-show="store.activeScreen === 'library'"
        id="screen-library"
        class="vs-screen"
        style="flex-direction: column; padding: 24px 32px;"
      >
        <LibraryPanel
          @open="viewDetail"
          @changed="loadLibrary"
        />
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
          @open-chat="store.chatOpen = true"
          @open-rewrite="store.rewriteOpen = true"
          @refresh="onWorkbenchRefresh"
          @deleted="onWorkbenchDeleted"
          @reanalyze="onReanalyze"
          @retranscribe="onRetranscribe"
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

    <ChatDrawer
      :video-id="store.currentVideoId"
      :open="store.chatOpen"
      @close="store.chatOpen = false"
    />

    <RewriteModal
      :video-id="store.currentVideoId"
      :open="store.rewriteOpen"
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
    </nav>
  </div>
</template>
