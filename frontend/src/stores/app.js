import { defineStore } from "pinia";
import { ref } from "vue";
import { listAnalyses } from "../lib/api.js";

export const useAppStore = defineStore("app", () => {
  const activeScreen = ref(null);
  const showScreen = ref(null);
  const currentVideoId = ref(null);
  const workbenchData = ref(null);
  const libraryItems = ref([]);
  const libraryTotal = ref(0);
  const chatOpen = ref(false);
  const rewriteOpen = ref(false);
  const currentlyLoadingId = ref(null);
  const libraryRefreshTick = ref(0);

  const transcript = ref(null);
  const readingVideoId = ref(null);

  const isProofreading = ref(false);
  const proofreadingTargetId = ref(null);
  const settingsDirty = ref(false);

  let _viewDetail = null;
  let _onLibraryChanged = null;
  let _onProcessingStart = null;
  let _onProcessingComplete = null;
  let _onProcessingExit = null;
  let _seekTo = null;
  let _updatePlayback = null;

  function registerShowScreen(fn) { showScreen.value = fn; }
  function registerViewDetail(fn) { _viewDetail = fn; }
  function registerOnLibraryChanged(fn) { _onLibraryChanged = fn; }
  function registerOnProcessingStart(fn) { _onProcessingStart = fn; }
  function registerOnProcessingComplete(fn) { _onProcessingComplete = fn; }
  function registerOnProcessingExit(fn) { _onProcessingExit = fn; }
  function registerSeekTo(fn) { _seekTo = fn; }
  function registerUpdatePlayback(fn) { _updatePlayback = fn; }

  function viewDetail(id) { _viewDetail?.(id); }
  function onLibraryChanged() { _onLibraryChanged?.(); }
  function onProcessingStart() { _onProcessingStart?.(); }
  function onProcessingComplete(data, duration) { _onProcessingComplete?.(data, duration); }
  function onProcessingExit() { _onProcessingExit?.(); }
  function seekTo(seconds) { _seekTo?.(seconds); }
  function updatePlaybackTime(t) { _updatePlayback?.(t); }

  function refreshLibrary() { libraryRefreshTick.value++; }

  async function loadLibrary() {
    try {
      const data = await listAnalyses({ limit: 20 });
      libraryItems.value = data.items || [];
      libraryTotal.value = data.total || 0;
      return { ok: true };
    } catch (e) {
      libraryItems.value = [];
      libraryTotal.value = 0;
      return { ok: false, error: e.message };
    }
  }

  return {
    activeScreen, showScreen, currentVideoId, workbenchData,
    libraryItems, libraryTotal, chatOpen, rewriteOpen,
    currentlyLoadingId, libraryRefreshTick,
    transcript, readingVideoId,
    isProofreading, proofreadingTargetId, settingsDirty,
    registerShowScreen, registerViewDetail, registerOnLibraryChanged,
    registerOnProcessingStart, registerOnProcessingComplete, registerOnProcessingExit,
    registerSeekTo, registerUpdatePlayback,
    viewDetail, onLibraryChanged,
    onProcessingStart, onProcessingComplete, onProcessingExit,
    seekTo, updatePlaybackTime,
    refreshLibrary, loadLibrary,
  };
});
