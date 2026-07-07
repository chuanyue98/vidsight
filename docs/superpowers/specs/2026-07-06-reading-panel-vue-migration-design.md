# 阅读面板迁移到 Vue 组件 — 设计文档

日期：2026-07-06

## 背景与目标

前端目前是"Vue 壳 + 命令式脚本"的结构：`App.vue` 只是一个静态模板（`<script setup>` 里只有一个 `appIconUrl` 常量，零响应式状态），真正的业务逻辑全部在 `frontend/src/legacy-app.js`（1600+ 行）里通过 `document.getElementById`/`innerHTML`/手动 `classList` 操作实现。这次会话里修的几个 bug（搜索高亮和播放高亮互相打架、proofread overlay 挂错容器、双击触发并发请求）根子都是这种"手动维护 DOM 状态"的模式。

本次设计的目标：把阅读面板（转写正文、段内搜索、播放进度同步高亮、AI 字幕校对）迁移成一个真正的、带响应式状态的 Vue 组件，作为后续把 `legacy-app.js` 其余部分逐步迁移到 Vue 的试点，验证一套可复用的"桥接"模式。

## 范围

**包含：**
- 转写正文渲染（blocks 型文档笔记 + lines 型逐句转写两种分支）
- 段内搜索框、防抖、匹配/淡出高亮
- 播放进度同步（`postMessage` 驱动的 `updateProgress`）：当前段落/当前句高亮、自动滚动开关
- AI 字幕校对：确认弹窗、加载 overlay、`isProofreading` 状态机、防重复提交、切换视频保护

**不包含（有意保留在 legacy-app.js）：**
- Tab 切换本身（`switchWorkbenchTab`，跨 summary/chapter/reading/subs/thinking 五个 tab 共享，本轮不动）
- 其余工作台面板（总结、章节、思考、问答）

## 架构

### 新增文件
- `frontend/src/components/ReadingPanel.vue` — 新组件。内部持有：解析后的段落/行数组、`searchQuery`、播放高亮索引（`activeParaIndex`/`activeLineIndex`）、`isProofreading`/`proofreadingVideoId`、`autoScrollEnabled`。
- `frontend/src/lib/readingBridge.js` — 导出 `export const readingBridge = reactive({ transcript: null, videoId: null, activeTab: "summary", seekTo: null })`，作为 legacy-app.js 与 Vue 树之间唯一的数据入口（`seekTo` 由 legacy-app.js 赋值一次，供 `ReadingPanel` 点击跳转时调用；未引入 `title` 字段，组件不需要它）。
- `frontend/src/lib/ui.js` — 从 `legacy-app.js` 抽出的 `notify()`、`confirmDialog()`，操作 `App.vue` 里共享的 `#toast-root`/`#confirm-modal` 节点。legacy-app.js 和 ReadingPanel.vue 都从这里 import，避免两处逻辑各写一份操作同一批 DOM 节点。
- `frontend/src/components/__tests__/ReadingPanel.spec.js` — Vitest 单测。

### 改动文件
- **`App.vue`**：`#wb-reading-col` 内部原来的段落容器/搜索框/自动跟进 checkbox 替换为 `<ReadingPanel :transcript="readingBridge.transcript" ref="readingPanelRef" />`；外层 `<div id="wb-reading-col" style="display:none">` 包装不变（`switchWorkbenchTab` 的显隐逻辑零改动）。`<script setup>` 新增 `defineExpose({ requestProofread: () => readingPanelRef.value?.requestProofread(), updatePlaybackTime: (t) => readingPanelRef.value?.updatePlaybackTime(t), get isProofreading() { return readingPanelRef.value?.isProofreading } })`。
- **`main.js`**：`const app = createApp(App).mount("#app"); window.__vidsightApp = app;`——赋值必须在 `nextTick(() => import("./legacy-app.js"))` 之前完成（当前代码结构已经保证这个顺序：`mount()` 同步执行，`nextTick` 回调之后才跑，只需把赋值加在 `mount()` 后一行）。
- **`legacy-app.js`**：
  - 删除：`renderReadingMode`、`updateProgress`、`readingParagraphs`/`readingLines`/`activeLineEl`/`lastActiveLineIndex`/`isProofreading`/`proofreadingVideoId` 模块级变量、`#reading-search-input` 的 oninput 绑定、proofread 按钮 onclick 里的确认弹窗/overlay/状态机代码。
  - `renderWorkbench(data)` 里对应位置改为 `readingBridge.transcript = data.transcript; readingBridge.videoId = currentVideoId;`（`readingBridge.seekTo` 只在 `seekTo` 函数定义处赋值一次，不随每次 `renderWorkbench` 重复写入）
  - `switchWorkbenchTab(tabId)` 里新增一行 `readingBridge.activeTab = tabId;`
  - `window.addEventListener("message", ...)` 里 `updateProgress(currentTime)` 改成 `window.__vidsightApp?.updatePlaybackTime?.(currentTime);`
  - `"更多操作"` 菜单里 `btn-wb-proofread` 的 onclick 改成调用 `window.__vidsightApp?.requestProofread?.()`
  - `viewDetail(id)` 里原来 `isProofreading && id !== proofreadingVideoId` 的保护，改为读 `window.__vidsightApp?.isProofreading`（由 ReadingPanel 内部状态经 `defineExpose` 的 getter 暴露）。
- **`package.json`**：新增 `vitest`、`@vue/test-utils` devDependencies；新增 `"test": "vitest run"` script。
- **`.github/workflows/tests.yml`**：`npm ci` 之后、`Build frontend` 之前新增一步 `npm run test`。

## 数据流

1. **换视频**：`viewDetail(id)` → `getAnalysisDetail` → `renderWorkbench(data)` 写 `readingBridge.transcript`（不再直接调渲染函数）→ `ReadingPanel` 内 `watch(() => props.transcript, ...)` 重新解析 blocks/lines 分支（沿用现有解析逻辑，只是从"直接建 DOM"改成"生成响应式数据交给模板 `v-for`"），同时重置 `searchQuery` 和播放高亮索引。
2. **搜索**：`searchQuery` 是组件内部 `ref`，搜索框是模板内 `<input v-model="searchQuery">`。`computed` 算出每段的 match/dim 状态，`:class` 绑定代替手写 `classList.add/remove`；防抖沿用本次会话已加的 150ms。
3. **播放同步**：`switchWorkbenchTab` 每次切换写 `readingBridge.activeTab`，`ReadingPanel` 据此判断当前是否为 reading/subs 可见状态以决定是否 `scrollIntoView`。`postMessage` 监听器调用暴露的 `updatePlaybackTime(currentTime)`，组件内部保留现有的"增量扫描"算法（不改成每次全量查找，避免长文本性能倒退），`:class="{ active: i === activeParaIndex }"` 绑定到每段/每句。
4. **AI 校对**：外部按钮调用 `window.__vidsightApp.requestProofread()` → 组件内 `confirmDialog()`（来自 `lib/ui.js`）→ `proofreadSubtitles(videoId)`（`lib/api.js`，不变）→ 成功后由外层 `viewDetail()` 重新拉取数据、写回 `readingBridge.transcript`，组件响应式更新，不需要组件自己触发重渲染。

## 错误处理

- `transcript` 为 `null`（组件刚挂载、还没选视频）→ 保留"无转写数据"占位符，`v-if` 判断。
- `proofreadSubtitles()` 失败 → 沿用现有 try/catch + `notify(error)`。
- `window.__vidsightApp?.updatePlaybackTime?.(...)` / `requestProofread?.()` 全部加可选链保护，防止组件未挂载或 `main.js` 赋值顺序被后续改动破坏时抛错炸掉 `postMessage` 监听器。

## 测试计划

`frontend/src/components/__tests__/ReadingPanel.spec.js`（Vitest + `@vue/test-utils`）：

1. **transcript 解析**：分别传 blocks / lines / `null`，断言渲染出的段落数量和"无转写数据"占位符。
2. **搜索**：`vi.useFakeTimers()` 验证防抖；匹配/不匹配段落的 class 状态；回归测试"搜索时当前播放中的段落不被 dim"（本次会话修的 bug）。
3. **播放同步**：调用暴露的 `updatePlaybackTime`，断言高亮索引正确增量更新（含往回跳转）；`scrollIntoView`（jsdom 不实现，mock 掉）只在 `activeTab` 为 reading/subs 时被调用。
4. **校对状态机**：mock `lib/api.js` 的 `proofreadSubtitles` 和 `lib/ui.js` 的 `confirmDialog`/`notify`，验证 `isProofreading` 期间重复调用 `requestProofread()` 被拒绝、成功/失败两条路径都正确复位状态。

CI 在 `npm ci` 之后、`Build frontend` 之前新增 `npm run test` 步骤。

## 非目标 / 后续

- Tab 切换机制、其余工作台面板（总结/章节/思考/问答）的迁移留给后续轮次，复用本次建立的"reactive bridge + `window.__vidsightApp` 暴露方法"配方。
- 是否引入 Pinia：现在只有一个 store、一个消费者，用 Pinia 属于过度设计；等后续有多个面板/store 之间需要互相感知时再评估升级。
