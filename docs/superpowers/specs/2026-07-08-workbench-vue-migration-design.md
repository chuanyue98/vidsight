# Workbench Vue 迁移设计（Vue 迁移路线图 · 第四批 / 最终批）

## 背景

`legacy-app.js` 是 vidsight 前端从静态 HTML + jQuery 风格 DOM 操作过渡到 Vue 过程中的遗留胶水层。路线图分四批把它的职责迁进 Vue 组件树：

1. 内容库（Library）→ `LibraryPanel.vue`（已合并，PR #37）
2. 解析流程（Processing）→ `ProcessingPanel.vue`（已合并，PR #38）
3. ~~工作台~~ → 本批
4. （无第四批 —— 本批范围扩大为"App 壳层收尾"，一次性做完，结束后删除 `legacy-app.js`）

用户已明确选择：本批把工作台内容区之外的剩余胶水代码（首页迷你列表渲染、`showScreen` 分屏机制、设置弹窗、`initApp` 里的按钮绑定）也一起搬完，批次结束时 `legacy-app.js` 被彻底删除、`main.js` 不再 `import("./legacy-app.js")`。

## 范围

**In scope（本批要迁移的 legacy-app.js 全部职责）：**
- 工作台内容区：tab 切换、播放器嵌入（B站/YouTube/本地视频/小红书/抖音各分支）、作者卡片、章节列表、摘要/亮点/标签/思考渲染、同步状态徽章、导出菜单、"更多"菜单开合
- Record QA 聊天抽屉（发送问题、渲染气泡、忙碌态）
- 同步笔记（Notion/Obsidian/飞书）
- AI 总结改写弹窗
- AI 字幕校对触发 + 校对完成后刷新工作台
- 设置弹窗（纯 localStorage 表单绑定）
- 首页：url 输入框 + 解析按钮 + 回车触发、来源 chip 填充、拖拽/点击上传、"最近解析"迷你网格
- 侧栏"浏览历史"迷你列表
- `showScreen` 分屏机制 + 与 Vue Router 的联动（`router.js` 里 `beforeEach`/`afterEach`）
- `viewDetail` / `loadLibrary` 数据层
- `initApp` 里所有按钮绑定、设置读写、播放器 `postMessage` 监听

**Out of scope：**
- `ReadingPanel.vue`、`LibraryPanel.vue`、`ProcessingPanel.vue` 内部实现 —— 已验证，不动。三个 bridge（`readingBridge`/`libraryBridge`/`processingBridge`）的现有字段/契约不变，继续被这三个组件消费。
- 后端 API（`lib/api.js`）—— 不改函数签名，只在新组件里换个地方调用。
- 视觉/样式改动 —— 保留所有现有 DOM id、class、内联样式，确保 CSS 零改动。

## 架构

### 新增文件

| 文件 | 职责 |
|---|---|
| `frontend/src/components/WorkbenchPanel.vue` | 工作台内容区：tab、播放器、章节、摘要列、同步、导出、"更多"菜单；内部持有 `ReadingPanel` 的 ref 并转发 proofread 相关 3 个成员 |
| `frontend/src/components/ChatDrawer.vue` | QA 聊天抽屉 |
| `frontend/src/components/RewriteModal.vue` | AI 改写弹窗 |
| `frontend/src/components/SettingsModal.vue` | 设置弹窗 |
| `frontend/src/components/HomeScreen.vue` | 首页 hero + url 输入 + 上传 + 来源 chip + 最近解析网格 |

### 修改文件

| 文件 | 改动 |
|---|---|
| `frontend/src/App.vue` | 收编 `activeScreen`/`currentVideoId`/`libraryItems`/`libraryTotal`/`workbenchData` 状态与 `showScreen`/`viewDetail`/`loadLibrary` 函数；组装 5 个新组件；`defineExpose` 增加 `showScreen`/`viewDetail`/`currentVideoId` getter，`requestProofread` 等 4 个成员改为经 `WorkbenchPanel` 转发 |
| `frontend/src/router.js` | `beforeEach`/`afterEach` 改用 `window.__vidsightApp.{showScreen,viewDetail,currentVideoId,isProofreading,proofreadingVideoId}`，删除 `window.notify` 死分支，改为直接 `import { notify } from "./lib/ui.js"` |
| `frontend/src/main.js` | 删除 `nextTick(async () => { await import("./legacy-app.js"); })` |
| `frontend/src/lib/readingBridge.js` | 不变（继续被 `WorkbenchPanel` 写入、`ReadingPanel` 读取） |

### 删除文件

- `frontend/src/legacy-app.js`
- `frontend/src/lib/processingBridge.js` 中 `onStart`/`onComplete`/`onExit` 三个回调不再需要被"legacy"赋值 —— **但 `ProcessingPanel.vue` 本身不改**，`processingBridge` 的写入方从 `legacy-app.js` 换成 `App.vue`（字段契约不变，只是写入方变了）。同理 `libraryBridge` 的 `viewDetail`/`onLibraryChanged` 写入方也从 `legacy-app.js` 换成 `App.vue`。

## 状态归属与数据流

`App.vue` 是新的编排中心（取代 `legacy-app.js` 的角色）：

```js
const activeScreen = ref(null);      // 'home' | 'library' | 'processing' | 'workbench'
const currentVideoId = ref(null);
const libraryItems = ref([]);
const libraryTotal = ref(0);
const workbenchData = ref(null);     // { video, summary, transcript, archive, procTime }
const currentlyLoadingId = ref(null);
const chatOpen = ref(false);
const rewriteOpen = ref(false);
const settingsOpen = ref(false);
```

- `showScreen(name)`：与原函数逻辑一致（同名早退、写 `activeScreen`、路由 push、`'home'` 时 `loadLibrary()`、`'library'` 时 `libraryBridge.refreshTick++`）。模板里各 `<section>` 用 `v-show="activeScreen === 'home'"` 等替换原来的 `classList.toggle('hidden', ...)`。
- `loadLibrary()`：调用 `listAnalyses({limit:20})`，写入 `libraryItems`/`libraryTotal`；不再手写 `innerHTML`，侧栏历史列表和 `HomeScreen` 的最近网格都从这两个 ref 用 `v-for` 渲染。
- `viewDetail(id)`：与原函数一致的去重/过期请求丢弃逻辑（`currentlyLoadingId` 判重、路由变化后丢弃过期响应、失败回退屏幕），成功后 `workbenchData.value = data; currentVideoId.value = id; showScreen('workbench')`。
- `processingBridge.onStart/onComplete/onExit` 三个回调在 `App.vue` 的 `onMounted`（或直接在 `<script setup>` 顶层，因为 bridge 是模块级单例，赋值时机等价于原来 legacy 文件顶层执行）里赋值：
  - `onStart = () => showScreen('processing')`
  - `onComplete = (finalData, finalDuration) => { workbenchData.value = { ...finalData, procTime: finalDuration }; currentVideoId.value = finalData.video.id || finalData.video.bvid; showScreen('workbench'); }`
  - `onExit = () => showScreen('home')`
- `libraryBridge.viewDetail = viewDetail; libraryBridge.onLibraryChanged = loadLibrary;` 同样在 `App.vue` 顶层赋值。

### WorkbenchPanel.vue

**Props:** `videoId: String|Number`, `data: Object`（`{video, summary, transcript, archive, procTime}`，为 `null` 时不渲染内容区）

**Emits:** `open-chat`, `open-rewrite`, `refresh`（proofread 完成后请求父级重新拉取详情）

**内部状态与逻辑（原样保留，从 `legacy-app.js` 搬入）：**
- `activeTab` ref，默认 `'summary'`；`switchWorkbenchTab` 逻辑不变（含 chapter/thinking 切换时的 `scrollIntoView`）
- `seekTo(seconds)`：原样搬入（本地视频优先、bilibili/youtube postMessage 分支）；`onMounted` 时 `readingBridge.seekTo = seekTo`
- `parseTimestamp` helper 原样搬入
- 播放器渲染分支（docMode/archive 本地视频/小红书/抖音/普通 iframe）：`watch(() => props.data, renderPlayer, { immediate: true })`，DOM 操作方式保持原样（因为播放器嵌入逻辑对 `<video>` 元素的动态创建/`ontimeupdate` 绑定是命令式的，直接照搬比重写成声明式模板风险更低——这是本批唯一保留命令式 DOM 操作的角落，其余全部转成模板绑定）
- `updateSyncStatusBadge`：原样搬入，watch `props.data.video` 触发
- 章节/亮点/标签/思考渲染：**改写成声明式模板**（`v-for` + computed），不再用 `innerHTML` 拼字符串（原逻辑本身就是纯展示，转声明式不改变行为，只是实现方式更安全、可测）
- 同步按钮：`onSync()` 原样搬入（调用 `syncAnalysis`，更新本地 `syncBadge` 状态、`notify`）
- 导出菜单：`wbExport(format)` 原样搬入（`window.open`），"更多"菜单开合用本地 `moreMenuOpen` ref + 外部点击关闭（`onMounted`/`onUnmounted` 挂卸 `document` 点击监听，判断点击目标是否在菜单容器内）
- 复制按钮：调用 `copyToClipboard(overview)`（复用 `lib/ui.js` 里 `ProcessingPanel` 已经在用的同一个函数）
- 校对按钮：`onProofread()` 调用 `readingPanelRef.value.requestProofread()`，`await` 后 `emit('refresh')`
- `readingPanelRef` + `defineExpose({ requestProofread, isProofreading, proofreadingVideoId })`：转发到内部 `ReadingPanel`（与今天 `App.vue` 对 `ReadingPanel` 的转发写法一致，只是多一层）

### ChatDrawer.vue

**Props:** `videoId`, `open: Boolean`
**Emits:** `close`

- `chatHistory`/`chatBusy` 内部 ref；`watch(() => props.videoId, resetChat)`（替代原来靠 `renderWorkbench` 里手动调用 `resetChat()` 的时机耦合，改为响应式触发，行为等价：每次打开新记录都清空对话）
- `sendChatMessage()` 原样搬入（`askQuestion` 调用、气泡渲染、错误态）
- 模板用 `v-for` 渲染消息气泡替代 `appendChatBubble` 的 `innerHTML` 拼接

### RewriteModal.vue

**Props:** `videoId`, `open: Boolean`
**Emits:** `close`, `success`

- `style`/`customPrompt` 表单 ref；`onSubmit()` 原样搬入（`rewriteSummary` 调用、spinner、`notify`），成功时 `emit('success')`（父级监听后关闭弹窗 + `viewDetail(currentVideoId)` 重新拉取）

### SettingsModal.vue

**Props:** `open: Boolean`
**Emits:** `close`

- `CONFIG_KEYS` 常量原样搬入；`onMounted`（或 `watch(open)` 变为 true 时）从 `localStorage` 读值填充表单 ref；`onSave()` 把表单值写回 `localStorage`（checkbox 特殊处理逻辑——`allow_archive`/`sync_on_complete` 默认 false、其余 checkbox 默认 true——原样保留），`notify("配置已保存","success")` 后 `emit('close')`

### HomeScreen.vue

**Props:** `items: Array`（`libraryItems`，组件内部自己 `.slice(0,3)`）
**Emits:** `parse(url)`, `upload(file)`, `open(id)`

- url 输入框本地 ref，来源 chip 点击填充；Enter 键/按钮点击 `emit('parse', url)`
- 拖拽区（`ondragover`/`ondragleave`/`ondrop`）+ 文件 `input` `onchange`，都 `emit('upload', file)`
- 最近解析网格 `v-for` 渲染（原始简单卡片：缩略图/平台名 + 时长 pill + 标题 + 日期，**不**复用 `LibraryCard.vue`——那个组件在非批量模式下会渲染导出按钮，是 `LibraryPanel` 专属交互，首页卡片历史上没有这个动作区，复用会引入行为差异）
- 卡片点击 `emit('open', item.id)`

## 全局接线改动

`App.vue` 的 `defineExpose` 从：
```js
defineExpose({
  requestProofread: () => readingPanelRef.value?.requestProofread(),
  updatePlaybackTime: (t) => readingPanelRef.value?.updatePlaybackTime(t),
  get isProofreading() { return readingPanelRef.value?.isProofreading ?? false; },
  get proofreadingVideoId() { return readingPanelRef.value?.proofreadingVideoId ?? null; },
  startParse: (url) => processingPanelRef.value?.startParse(url),
  handleFileUpload: (file) => processingPanelRef.value?.handleFileUpload(file),
});
```
变为（`readingPanelRef` 换成 `workbenchPanelRef`，新增 3 个成员）：
```js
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
```

（`updatePlaybackTime` 其实是 `ReadingPanel` 独有的成员，`WorkbenchPanel` 需要把它和 proofread 三件套一起转发——详见下方"内部转发"说明。）

`WorkbenchPanel.vue` 对内部 `ReadingPanel` 的转发：
```js
const readingPanelRef = ref(null);
defineExpose({
  requestProofread: () => readingPanelRef.value?.requestProofread(),
  updatePlaybackTime: (t) => readingPanelRef.value?.updatePlaybackTime(t),
  get isProofreading() { return readingPanelRef.value?.isProofreading ?? false; },
  get proofreadingVideoId() { return readingPanelRef.value?.proofreadingVideoId ?? null; },
});
```

`router.js` 改动：
```js
import { notify } from "./lib/ui.js";

router.beforeEach((to) => {
  const app = window.__vidsightApp;
  if (to.name === 'workbench' && app?.isProofreading) {
    const newId = to.params.id;
    if (newId && String(newId) !== String(app.proofreadingVideoId)) {
      notify("AI 字幕校对进行中，请稍候再切换", "info");
      return false;
    }
  }
});

router.afterEach((to) => {
  const app = window.__vidsightApp;
  if (!app?.showScreen || !app?.viewDetail) return;

  if (to.name === 'workbench') {
    const id = to.params.id;
    if (id) {
      if (app.currentVideoId === null || app.currentVideoId === undefined || String(app.currentVideoId) !== String(id)) {
        app.viewDetail(id).catch((err) => {
          console.error("Failed to load workbench video detail:", err);
        });
      } else {
        app.showScreen('workbench');
      }
    }
  } else if (to.name) {
    app.showScreen(to.name);
  }
});
```

`main.js` 删除最后的 `nextTick(async () => { await import("./legacy-app.js"); })` 块（`app.mount("#app")` 之后不再需要触发 legacy 初始化）。

## 播放器 postMessage 监听

原 `window.addEventListener("message", ...)`（转发 YouTube/Bilibili 播放进度到 `updatePlaybackTime`）搬入 `App.vue` 的 `onMounted`/`onUnmounted`（挂载/卸载），调用 `workbenchPanelRef.value?.updatePlaybackTime?.(...)`（经 `WorkbenchPanel` 转发到 `ReadingPanel`，与其他所有 `updatePlaybackTime` 调用路径一致）。

## 错误处理

保持所有现有 try/catch 与用户可见的 `notify(...)` 文案不变：
- `loadLibrary` 失败 → `reportError("Library sync failed", e)`（静默，不 toast，与原行为一致）
- `viewDetail` 失败 → `notify("无法加载记录: " + e.message, "error")` + 回退到当前可见屏幕
- 聊天/同步/改写/校对失败 → 各自原有的 `notify(...)`/错误气泡文案不变

## 测试计划

延续前三批的模式：每个新组件一个 `__tests__/*.spec.js`，`App.spec.js` 补充装配断言 + 委托断言，最后跑一遍真实浏览器 Playwright 验证（这一批范围最大，尤其需要验证：首页解析入口→工作台渲染→切 tab→发问→同步→改写→校对→返回首页→再从侧栏历史点开旧记录 的完整链路,以及浏览器前进/后退按钮与 URL hash 的联动）。

1. **WorkbenchPanel.spec.js**：tab 切换（含 chapter/thinking 的 scrollIntoView 调用断言）、docMode 隐藏播放器、archive 本地视频渲染、小红书 media_url 有/无两种分支、抖音占位提示、普通 iframe embedUrl（含 youtube enablejsapi 自动追加）、章节点击触发 seekTo、亮点时间戳解析与点击、同步成功/部分失败/无配置三种文案、导出按钮 URL、"更多"菜单外部点击关闭、proofread 按钮触发 `requestProofread` 并 `emit('refresh')`、`updatePlaybackTime`/`isProofreading`/`proofreadingVideoId` 转发正确性
2. **ChatDrawer.spec.js**：空输入不发送、正常问答渲染、`videoId` 变化清空历史、请求失败展示错误气泡、无 `videoId` 时提示先打开记录
3. **RewriteModal.spec.js**：提交成功 emit success + notify、失败 notify 不 emit、`videoId` 为空时不提交
4. **SettingsModal.spec.js**：打开时从 localStorage 回填、保存写回 localStorage 且 checkbox 默认值规则正确、保存后 emit close
5. **HomeScreen.spec.js**：emit parse/upload/open、来源 chip 填充 url、拖拽/点击上传
6. **App.spec.js 追加**：五个新组件均已装配到对应位置；`showScreen`/`viewDetail`/`currentVideoId` 通过 `defineExpose` 可用且不是空实现；`processingBridge`/`libraryBridge` 回调正确指向 `App.vue` 的函数
7. **router.spec.js 调整**：mock 改为 `window.__vidsightApp = {...}` 而不是散落的 `window.showScreen` 等
8. 全量 `npm run test` + `./run_tests.sh` 通过
9. Playwright 端到端脚本跑通上述完整链路，重点验证 `legacy-app.js` 删除后浏览器控制台无报错、无残留对 `window.viewDetail`/`window.showScreen`/`window.startParse`（旧的三个裸全局，本批之后不再赋值）的外部依赖
