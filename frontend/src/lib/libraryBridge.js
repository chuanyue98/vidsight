import { reactive } from "vue";

// App.vue 与 LibraryPanel 之间的唯一通道，模式同 readingBridge：
// refreshTick — showScreen('library') 时 +1，组件据此重新拉数据
// viewDetail / onLibraryChanged — App.vue 挂载时注入的回调
export const libraryBridge = reactive({
  refreshTick: 0,
  viewDetail: null,
  onLibraryChanged: null,
});
