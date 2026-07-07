import { reactive } from "vue";

// legacy-app.js 与 ProcessingPanel 之间的唯一通道，模式同 libraryBridge：
// onStart() — 一次有效的解析/上传真正开始（已通过空值校验），legacy 切到解析屏幕
// onComplete(finalData, finalDuration) — 解析完成，legacy 渲染工作台并切屏
// onExit() — 取消/失败态点"返回首页"，或空闲时点"取消"，legacy 切回首页
export const processingBridge = reactive({
  onStart: null,
  onComplete: null,
  onExit: null,
});
