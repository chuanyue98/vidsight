import { defineStore } from "pinia";
import { ref } from "vue";
import { listAnalyses } from "../lib/api.js";

export const useAppStore = defineStore("app", () => {
  const activeScreen = ref(null);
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
    activeScreen, currentVideoId, workbenchData,
    libraryItems, libraryTotal, chatOpen, rewriteOpen,
    currentlyLoadingId, libraryRefreshTick,
    transcript, readingVideoId,
    isProofreading, proofreadingTargetId, settingsDirty,
    refreshLibrary, loadLibrary,
  };
});
