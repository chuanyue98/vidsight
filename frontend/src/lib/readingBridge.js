import { reactive } from "vue";

export const readingBridge = reactive({
  transcript: null,
  videoId: null,
  activeTab: "summary",
  seekTo: null,
});
