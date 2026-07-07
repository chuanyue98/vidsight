# 解析流程屏幕迁移到 Vue 组件 — 设计文档

日期：2026-07-07

## 背景与目标

内容库屏幕（LibraryPanel）已在同日完成迁移（见 `2026-07-07-library-panel-vue-migration-design.md`）。`legacy-app.js` 还剩解析流程和工作台两块。解析流程屏幕（`#screen-processing`）是一个 SSE 流状态机——`startParse`/`handleFileUpload` 发起请求，`readStream` 逐行解析 `data: {...}` 消息驱动日志/步骤条/进度/取消/重试——耦合面小、逻辑自洽，适合作为第三批迁移对象。

整体迁移顺序（已确认）：内容库 → **解析流程** → 工作台，每批一个 PR，最终删除 `legacy-app.js`。

## 范围

**包含（`#screen-processing` 屏幕的全部交互）：**
- 日志流渲染、5 步进度条（`vs-step` 状态：pending/active/done）、进度百分比、耗时计时
- 视频元信息展示（标题/平台/来源/时长）
- 取消按钮（运行中 abort 当前请求；非运行中返回首页）
- 复制日志按钮、重试按钮（失败/取消态可见）
- "查看结果"/"返回首页"按钮（终态）
- SSE 流状态机本身：`startParse`/`handleFileUpload`/`readStream`/并发保护（`runId`）

**不包含（有意保留在 legacy-app.js，属后续批次或跨批次边界）：**
- 首页（Home 屏幕）的 URL 输入框、"解析"按钮、来源速选 chip、拖拽上传区——这些元素仍是 legacy 静态 HTML，Home 屏幕整体迁移是更后面的批次。它们改为调用 ProcessingPanel 暴露的方法，而不是自己实现解析逻辑。
- 工作台渲染（`renderWorkbench`）——下一批次范围。
- `showScreen` 屏幕切换机制本身。

## 架构

### 新增文件
- `frontend/src/components/ProcessingPanel.vue` — 解析流程屏幕组件。内部持有：`phase`（`'running' | 'done' | 'cancelled' | 'error'`）、日志行数组（`{ cls, text }`）、当前步骤索引 `activeStepIdx` / 已完成步数 `doneStepCount`、进度条宽度、百分比文案、视频元信息（标题/平台/来源/时长）、耗时字符串、状态标题/标签、页脚提示文案。非响应式内部变量：`abortController`、`runId`、`startTime`、`intervalHandle`、`lastAction`（重试闭包）、`finalData`/`finalDuration`（终态数据，仅在点击"查看结果"时使用，不需要响应式）。暴露 `startParse(url)` / `handleFileUpload(file)` 供 legacy 调用。
- `frontend/src/lib/processingBridge.js` — 与 `libraryBridge` 同模式的 reactive 桥（纯 Vue→legacy 回调，无 legacy→Vue 方向，因为触发解析是通过 `defineExpose` 方法调用，不是通过桥）：

  ```js
  export const processingBridge = reactive({
    onStart: null,    // () => void — 一次有效的解析/上传真正开始（已过空值校验），legacy 切到解析屏幕
    onComplete: null, // (finalData, finalDuration) => void — 解析完成，legacy 渲染工作台并切屏
    onExit: null,     // () => void — 取消/失败态点"返回首页"，或空闲时点"取消"，legacy 切回首页
  });
  ```

  （`onStart` 是端到端验证阶段发现的补充：原 `resetProcessingUi` 的第一行就是 `showScreen('processing')`，这一步在最初设计里遗漏了——组件本身不知道"处理屏幕"这个概念，必须由 legacy 在 `resetUi()` 触发时切屏。）

- `frontend/src/components/__tests__/ProcessingPanel.spec.js` — Vitest 单测。

### 改动文件
- **`App.vue`**：新增 `processingPanelRef = ref(null)`；`#screen-processing` 的 section 壳保留（`showScreen` 仍靠它切 `hidden`），内部静态 HTML 全部替换为 `<ProcessingPanel ref="processingPanelRef" />`；`<script setup>` 的 `defineExpose` 新增 `startParse: (url) => processingPanelRef.value?.startParse(url)` 和 `handleFileUpload: (file) => processingPanelRef.value?.handleFileUpload(file)`。
- **`lib/ui.js`**：新增 `copyToClipboard(text)`（从 legacy-app.js 移入，逻辑不变：`navigator.clipboard.writeText` 成功/失败分别 `notify`）。这个函数被"复制日志"（本批迁移）和工作台的"复制总结"（仍在 legacy，下一批迁移）共用，放共享位置避免拆成两份。
- **`legacy-app.js`**：
  - 删除：`addLog`、`STEPS`、`beginProcessingRequest`、`isActiveProcessingRun`、`resetProcessingUi`、`finishProcessingUi`、`renderSteps`、`readStream`、`startParse`、`handleFileUpload`、`copyToClipboard`（移出到 `lib/ui.js`），模块级变量 `procStartTime`、`procInterval`、`procAbortController`、`procRunId`、`lastParseAction`。
  - `initApp()` 里删除 `btn-proc-cancel`/`proc-copy-log-btn`/`proc-retry-btn` 三处事件绑定（这些按钮现在在组件模板内用 `@click`）。
  - `initApp()` 里 Home 屏幕的触发点改写：
    - 新增 `triggerStartParse()` 辅助函数：读 `#home-url-input` 的值并 trim，调 `window.__vidsightApp?.startParse(url)`（空值校验交给组件内部，legacy 不重复判断）。
    - `btn-home-parse` 的 onclick、URL 输入框回车（Enter keydown）都改调 `triggerStartParse()`。
    - 拖拽区 `ondrop` 和文件输入 `onchange` 里的 `handleFileUpload(file)` 改成 `window.__vidsightApp?.handleFileUpload(file)`。
  - `btn-wb-copy` 的 onclick 逻辑不变，只是 `copyToClipboard` 的 import 来源从本地函数改为 `./lib/ui.js`。
  - 文件底部新增：
    ```js
    processingBridge.onComplete = (finalData, finalDuration) => {
      renderWorkbench(finalData, finalDuration);
      showScreen('workbench');
    };
    processingBridge.onExit = () => showScreen('home');
    ```
  - `window.startParse = startParse;` 改为 `window.startParse = triggerStartParse;`（保留这个已存在的全局导出，仓库内外均无其他引用，但保留以维持既有对外契约的最小改动）。

### 内部实现要点（保真度说明）
- `startParse`/`handleFileUpload` 原本是两份几乎重复的代码（唯一差异：命令行文案、成功日志文案"analysis complete" vs "upload analysis complete"、请求函数）。合并成内部 `runPipeline(commandLabel, requestFn, successNote)`，行为完全不变，只是消除重复。
- `readStream` 的 SSE 解析逻辑原样迁移，只是把 `$(id).textContent = ...` 替换成写响应式 ref，`renderSteps(activeIdx, doneCount)` 的 `i < doneCount ? 'done' : (i === activeIdx ? 'active' : 'pending')` 判断逻辑改为模板内联 computed，语义不变。
- "复制日志"读取的原是 `$("proc-log").textContent`，即所有日志 `<div>` 文本无分隔符拼接（`.textContent` 不关心块级元素边界）。组件里用 `logLines.value.map(l => l.text).join("")` 保真复刻这个（可能反直觉但非本次范围要修的）行为。

## 数据流

1. 用户在首页触发解析（URL 回车/点击，或拖拽/选择文件）→ legacy 读取输入值 → 调 `window.__vidsightApp.startParse(url)` 或 `.handleFileUpload(file)`。
2. 组件内 `runPipeline`：URL/文件为空直接 `notify` 警告并返回；否则 `beginRequest()` 生成新 `runId` 并 abort 上一个（如有），`resetUi()` 重置所有响应式状态到"运行中"初值，发起请求。
3. `readStream` 逐行解析 SSE 消息：`msg` → 追加日志行；`step`（数字）→ 更新步骤索引/进度条/百分比/页脚文案/状态标题标签；`video` → 更新标题/平台/来源/时长；`done` → 记录最终 payload。每次读取前检查 `isActiveRun(runId)`，不是最新 run 就抛 `AbortError` 提前退出（不再更新任何 UI）。
4. 流结束且有 `finalData` → `finish('done', ...)`，步骤全部标记完成，进度 100%。点击"查看结果" → `processingBridge.onComplete(finalData, finalDuration)` → legacy 渲染工作台并切屏。
5. 异常路径：请求/流处理抛错（含用户主动 abort 产生的 `AbortError`）→ `finish('cancelled'|'error', message)`，`notify` 对应提示，复制日志/重试按钮可见。点"返回首页"或空闲态点"取消" → `processingBridge.onExit()` → legacy 切回首页。

## 错误处理

- 空 URL/空文件 → `notify` 警告，不发请求，不切屏（与现状一致）。
- 流读取中检测到 `!res.body` → 抛 `"未收到有效的响应流"`，走错误终态。
- 流正常结束但没有 `finalData` → 抛 `"未收到有效解析结果"`，走错误终态。
- `AbortError`（并发替换或用户主动取消）→ 走 cancelled 终态，`notify` 用 warning 级别；其余错误走 error 终态，`notify` 用 error 级别。
- `processingBridge.onComplete`/`onExit` 均可选链调用，回调未注入时不抛错。

## 测试计划

`frontend/src/components/__tests__/ProcessingPanel.spec.js`（Vitest + `@vue/test-utils`，mock `lib/api.js` 与 `lib/ui.js`）。用测试内小工具把 `[{step:0}, {msg:"..."}, {video:{...}}, {done:true, payload:{...}}]` 这样的事件数组编码成 `data: {...}\n\n` 文本块，构造 `{ body: new ReadableStream(...) }` 喂给 `fetchAnalysisStream`/`uploadLocalAnalysis` 的 mock 返回值：

1. **空输入校验**：`startParse('')` / `handleFileUpload(null)` 不调用 `fetchAnalysisStream`/`uploadLocalAnalysis`，`notify` 警告。
2. **SSE 字段更新**：依次喂 `step`/`video`/`msg`/`done` 事件，断言日志行、步骤高亮索引、进度百分比、视频元信息标签都正确更新。
3. **完成态**：流结束后 `phase` 为 `'done'`，点击"查看结果"按钮触发 `processingBridge.onComplete` 且参数为 `(finalData, finalDuration)`。
4. **取消（运行中）**：调用组件内部取消（模拟点击取消按钮）触发 `AbortController.abort()`，流的下一次 `read()` 因 signal 变化而拒绝/或人为注入 `AbortError`，断言 `phase` 变为 `'cancelled'`，`notify` 走 warning。
5. **取消（非运行中）**：`phase` 为 `'done'`/`'cancelled'`/`'error'` 时点取消按钮，断言调用 `processingBridge.onExit`，不调用 abort。
6. **并发保护**：连续两次调用 `startParse`，断言第一次的流事件不再更新任何响应式状态（第二次的 `runId` 生效后第一次视为过期）。
7. **失败路径**：mock 流处理抛错，断言 `phase` 为 `'error'`，`notify` 走 error 级别，复制日志/重试按钮可见；点重试调用与上次相同参数的请求函数。
8. **复制日志**：无日志时点击 → `notify` 警告，不调 `copyToClipboard`；有日志时点击 → `copyToClipboard` 收到无分隔符拼接的文本。
9. **上传路径文案**：`handleFileUpload` 成功路径的完成日志含"upload analysis complete"字样（与 `startParse` 的"analysis complete"区分）。

回归：现有 `App.spec.js` 补 ProcessingPanel 挂载断言（含 `startParse`/`handleFileUpload` 委托到真实实现，参照 ReadingPanel 挂载测试"证明不是空桩"的写法）；全量 `npm run test` + `./run_tests.sh` 通过；`npm run build` 重建 `web/static`（CI 强制校验构建产物与源码一致）。

## 非目标 / 后续

- 工作台（播放器/总结/问答/同步/改写/AI 校对入口）为第四批，届时删除整个 `legacy-app.js`。
- Home 屏幕（URL 输入/拖拽区/最近解析网格/侧边栏历史）整体迁移留给后续批次；届时这次新增的 `window.__vidsightApp.startParse`/`.handleFileUpload` 暴露方法可直接被新 `HomePanel.vue` 调用，无需改动 ProcessingPanel。
- 不引入 Pinia：三个 bridge（reading/library/processing）各自单一消费者，reactive 单例仍然够用。
