<script setup>
import { ref, onMounted, onUnmounted } from "vue";
import { router } from "./router.js";
import HomeScreen from "./components/HomeScreen.vue";
import LibraryPanel from "./components/LibraryPanel.vue";
import ProcessingPanel from "./components/ProcessingPanel.vue";
import WorkbenchPanel from "./components/WorkbenchPanel.vue";
import ChatDrawer from "./components/ChatDrawer.vue";
import RewriteModal from "./components/RewriteModal.vue";
import SettingsPanel from "./components/SettingsPanel.vue";
import { listAnalyses, getAnalysisDetail } from "./lib/api.js";
import { displayTitle, firstImage, formatDuration, isDocumentItem, platformLabel } from "./lib/content.js";
import { debugLog, reportError } from "./lib/debug.js";
import { notify } from "./lib/ui.js";
import { libraryBridge } from "./lib/libraryBridge.js";
import { processingBridge } from "./lib/processingBridge.js";

const appIconUrl = `${import.meta.env.BASE_URL}vidsight-icon.svg`;

const processingPanelRef = ref(null);
const workbenchPanelRef = ref(null);

const activeScreen = ref(null);
const currentVideoId = ref(null);
const libraryItems = ref([]);
const libraryTotal = ref(0);
const workbenchData = ref(null);
const currentlyLoadingId = ref(null);
const chatOpen = ref(false);
const rewriteOpen = ref(false);

async function loadLibrary() {
  try {
    const data = await listAnalyses({ limit: 20 });
    libraryItems.value = data.items || [];
    libraryTotal.value = data.total || 0;
  } catch (e) {
    reportError("Library sync failed", e);
  }
}

function showScreen(name) {
  if (activeScreen.value === name) return;
  activeScreen.value = name;
  debugLog("[View] Switching to:", name);
  const currentRoute = router.currentRoute.value;
  if (currentRoute && currentRoute.name !== name) {
    if (name === "workbench") {
      if (currentVideoId.value) {
        router.push({ name, params: { id: currentVideoId.value } }).catch(() => {});
      } else {
        router.push({ name: "home" }).catch(() => {});
      }
    } else {
      router.push({ name }).catch(() => {});
    }
  }
  if (name === "home") loadLibrary();
  if (name === "library") libraryBridge.refreshTick++;
}

async function viewDetail(id) {
  if (workbenchPanelRef.value?.isProofreading && id !== workbenchPanelRef.value?.proofreadingVideoId) {
    notify("AI 字幕校对进行中，请稍候再切换", "info");
    return;
  }
  if (currentlyLoadingId.value === id) return;
  currentlyLoadingId.value = id;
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
    workbenchData.value = data;
    currentVideoId.value = id;
    showScreen("workbench");
  } catch (e) {
    reportError("View detail failed:", e);
    notify("无法加载记录: " + e.message, "error");
    const fallbackScreen = ["home", "processing", "library"].find((s) => activeScreen.value === s) || "home";
    router.push({ name: fallbackScreen }).catch(() => {});
  } finally {
    if (currentlyLoadingId.value === id) currentlyLoadingId.value = null;
  }
}

function onWorkbenchRefresh() {
  if (currentVideoId.value) viewDetail(currentVideoId.value);
}

function onWorkbenchDeleted() {
  libraryBridge.onLibraryChanged?.();
  showScreen("library");
}

function onRewriteSuccess() {
  rewriteOpen.value = false;
  if (currentVideoId.value) viewDetail(currentVideoId.value);
}

function onMessage(event) {
  try {
    const data = typeof event.data === "string" ? JSON.parse(event.data) : event.data;
    if (data.event === "infoDelivery" && data.info && data.info.currentTime) {
      workbenchPanelRef.value?.updatePlaybackTime?.(data.info.currentTime);
    } else if (data.type === "timeupdate" && typeof data.data === "number") {
      workbenchPanelRef.value?.updatePlaybackTime?.(data.data);
    }
  } catch (e) {}
}

onMounted(async () => {
  window.addEventListener("message", onMessage);

  // 必须等初始导航完成再读路由：带 #/library 等 hash 直接打开时，此刻
  // currentRoute 还是 START_LOCATION（name=undefined），兜底 showScreen("home")
  // 的 push 会与未完成的初始导航互相触发 afterEach，形成导航死循环。
  await router.isReady();
  // 无论从哪个页面刷新，侧边栏浏览历史都需要加载
  loadLibrary();
  // 等待期间 afterEach 或 processingBridge 可能已经同步过屏幕，别覆盖它
  if (activeScreen.value !== null) return;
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
});

// Bridge callbacks: LibraryPanel 点卡片打开详情、删改后刷新侧边栏
libraryBridge.viewDetail = viewDetail;
libraryBridge.onLibraryChanged = loadLibrary;

// Bridge callbacks: ProcessingPanel 开始时切到解析屏幕，完成后渲染工作台，取消/失败态退出返回首页
processingBridge.onStart = () => showScreen("processing");
processingBridge.onComplete = (finalData, finalDuration) => {
  workbenchData.value = { ...finalData, procTime: finalDuration };
  currentVideoId.value = finalData?.video?.id || finalData?.video?.bvid;
  showScreen("workbench");
};
processingBridge.onExit = () => showScreen("home");

defineExpose({
  requestProofread: () => workbenchPanelRef.value?.requestProofread(),
  updatePlaybackTime: (t) => workbenchPanelRef.value?.updatePlaybackTime(t),
  get isProofreading() { return workbenchPanelRef.value?.isProofreading ?? false; },
  get proofreadingVideoId() { return workbenchPanelRef.value?.proofreadingVideoId ?? null; },
  startParse: (url) => processingPanelRef.value?.startParse(url),
  handleFileUpload: (file) => processingPanelRef.value?.handleFileUpload(file),
  showScreen,
  viewDetail,
  get currentVideoId() { return currentVideoId.value; },
});
</script>

<template>
<div class="app-root">

    <!-- Sidebar History -->
    <aside id="sidebar" class="vs-side" style="width: 244px; flex-shrink: 0;">
        <div class="brand-row">
            <div class="vs-mark" id="btn-brand-home" @click="showScreen('home')">
                <img :src="appIconUrl" alt="" class="vs-app-icon" />
            </div>
            <div class="vs-wordmark" id="btn-wordmark-home" @click="showScreen('home')">vidsight<span class="dot">.</span><span class="frag">lib</span></div>
        </div>

        <div style="padding: 12px 12px 0;">
            <button class="vs-btn primary" id="btn-sidebar-new" style="width: 100%; justify-content: center;" @click="showScreen('home')">
                <span class="material-symbols-outlined mi-sm">add</span>
                新建解析
            </button>
        </div>

        <div class="scroll">
            <div class="group-label">
                <span>浏览历史</span>
                <span class="ct" id="history-count">{{ libraryTotal }}</span>
            </div>
            <div id="history-list">
                <div v-for="item in libraryItems.slice(0, 15)" :key="item.id" class="vs-history-item" @click="viewDetail(item.id)">
                    <div class="thumb">
                        <img v-if="firstImage(item)" :src="firstImage(item)" referrerpolicy="no-referrer" style="width:100%; height:100%; object-fit:cover; opacity:0.8;" />
                        <div v-else style="width:100%; height:100%; display:flex; align-items:center; justify-content:center; font-family:var(--font-mono); font-size:10px; color:var(--fg-disabled);">{{ platformLabel(item).slice(0, 2) }}</div>
                        <span v-if="!isDocumentItem(item) && item.duration" class="pill">{{ formatDuration(item.duration) }}</span>
                    </div>
                    <div style="flex:1; min-width:0;">
                        <div class="ti">{{ displayTitle(item) }}</div>
                        <div class="meta">{{ new Date(item.created_at).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }) }}</div>
                    </div>
                </div>
            </div>
        </div>

        <div style="padding: 10px 14px; border-top: 1px solid var(--line); display: flex; align-items: center; gap: 10px; flex-shrink: 0;">
            <button class="vs-btn ghost icon vs-side-tool" id="btn-sidebar-lib" :class="{ active: activeScreen === 'library' }" type="button" aria-label="内容库" data-tip="内容库" @click="showScreen('library')"><span class="material-symbols-outlined mi-md">video_library</span></button>
            <button class="vs-btn ghost icon vs-side-tool" id="btn-sidebar-settings" :class="{ active: activeScreen === 'settings' }" type="button" aria-label="设置" data-tip="设置" @click="showScreen('settings')"><span class="material-symbols-outlined mi-md">settings</span></button>
            <div style="flex: 1;"></div>
            <div class="vs-mono" style="font-size: 10px; color: var(--fg-disabled);">V2.4.2</div>
        </div>
    </aside>

    <!-- Main Screens Container -->
    <div id="screens" style="flex: 1; min-width: 0; display: flex; flex-direction: column;">

        <!-- HOME SCREEN -->
        <section id="screen-home" class="vs-home vs-screen" v-show="activeScreen === 'home'">
            <HomeScreen
              :items="libraryItems"
              :total="libraryTotal"
              @parse="processingPanelRef?.startParse($event)"
              @upload="processingPanelRef?.handleFileUpload($event)"
              @open="viewDetail"
            />
        </section>

        <!-- LIBRARY SCREEN -->
        <section id="screen-library" class="vs-screen" v-show="activeScreen === 'library'" style="flex-direction: column; padding: 24px 32px;">
            <LibraryPanel />
        </section>

        <!-- PROCESSING SCREEN -->
        <section id="screen-processing" class="vs-proc vs-screen" v-show="activeScreen === 'processing'">
            <ProcessingPanel ref="processingPanelRef" />
        </section>

        <!-- WORKBENCH SCREEN -->
        <section id="screen-workbench" class="vs-screen" v-show="activeScreen === 'workbench'" style="flex-direction: column;">
            <WorkbenchPanel
              ref="workbenchPanelRef"
              :video-id="currentVideoId"
              :data="workbenchData"
              @open-chat="chatOpen = true"
              @open-rewrite="rewriteOpen = true"
              @refresh="onWorkbenchRefresh"
              @deleted="onWorkbenchDeleted"
            />
        </section>

        <!-- SETTINGS SCREEN -->
        <section id="screen-settings" class="vs-screen" v-show="activeScreen === 'settings'" style="flex-direction: column; padding: 24px 32px; overflow: hidden;">
            <div style="margin-bottom: 16px; display: flex; align-items: center; gap: 12px; width: 100%; max-width: 960px; margin-left: auto; margin-right: auto;">
                <span class="material-symbols-outlined" style="color: var(--accent);">settings</span>
                <h2 style="font-size: 18px; font-weight: 600;">系统设置</h2>
            </div>
            <SettingsPanel :active="activeScreen === 'settings'" />
        </section>
    </div>

    <!-- Chat Drawer -->
    <ChatDrawer :video-id="currentVideoId" :open="chatOpen" @close="chatOpen = false" />

    <!-- AI Rewrite Modal -->
    <RewriteModal :video-id="currentVideoId" :open="rewriteOpen" @close="rewriteOpen = false" @success="onRewriteSuccess" />

    <div id="toast-root" class="vs-toast-root" aria-live="polite" aria-atomic="true"></div>

    <div id="confirm-modal" class="vs-confirm hidden" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
        <div class="vs-confirm-card">
            <div class="vs-confirm-icon">
                <span class="material-symbols-outlined">warning</span>
            </div>
            <div class="vs-confirm-body">
                <h2 id="confirm-title">确认操作</h2>
                <p id="confirm-message">此操作不可撤销。</p>
                <div class="vs-confirm-actions">
                    <button class="vs-btn" id="confirm-cancel" type="button">取消</button>
                    <button class="vs-btn danger" id="confirm-ok" type="button">确认</button>
                </div>
            </div>
        </div>
    </div>
</div>
</template>
