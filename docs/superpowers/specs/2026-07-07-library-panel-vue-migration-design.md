# 内容库屏幕迁移到 Vue 组件 — 设计文档

日期：2026-07-07

## 背景与目标

阅读面板（ReadingPanel）已在 2026-07-06 完成迁移（见 `2026-07-06-reading-panel-vue-migration-design.md`），验证了"reactive bridge + 组件内响应式状态"的迁移配方。`legacy-app.js` 还剩约 1286 行，其中内容库屏幕（搜索/过滤/网格/批量删除）是耦合最少的一块：数据全部来自 `lib/api.js`，对外只依赖 `viewDetail`（打开工作台）和 `loadLibrary`（刷新侧边栏），适合作为第二批迁移对象。

整体迁移顺序（已与用户确认）：**内容库 → 解析流程 → 工作台**，每批一个 PR，最终删除 `legacy-app.js`。

## 范围

**包含（`#screen-library` 屏幕的全部交互）：**
- 搜索框（防抖 300ms）、平台过滤、日期过滤
- 卡片网格渲染 + 空态
- 卡片上的导出按钮（Markdown / SRT / 文本）
- 批量管理模式：勾选、选中计数、批量删除（含确认弹窗）
- 清空记录（含确认弹窗）

**不包含（有意保留在 legacy-app.js，属后续批次）：**
- 侧边栏历史列表和首页"最近解析"网格（`loadLibrary`）——属 home 屏幕
- `viewDetail` 本身及其中的校对守卫逻辑——属工作台批次
- `showScreen` 屏幕切换机制

## 架构

### 新增文件
- `frontend/src/components/LibraryPanel.vue` — 内容库屏幕组件。内部持有：`items`、`query`、`platform`、`dateRange`、`batchMode`、`selectedIds`（`Set`）、`loading`/空态。数据操作走 `lib/api.js` 的 `listAnalyses` / `deleteAnalyses` / `clearAllAnalyses`；弹窗与通知复用 `lib/ui.js` 的 `confirmDialog` / `notify`；卡片字段格式化复用 `lib/content.js`（`displayTitle`、`platformLabel`、`formatDate`、`formatDuration`、`firstImage`、`isDocumentItem`、`contentTypeLabel`）。
- `frontend/src/components/LibraryCard.vue` — 单张卡片（封面/时长或类型标签/导出按钮/批量勾选框）。独立成组件是为了后续迁移首页"最近解析"时复用。Props：`item`、`batchMode`、`selected`；Emits：`open`（点击卡片）、`toggle-select`（点击勾选框或批量模式下点击卡片）。导出按钮直接 `window.open('/api/analyses/{id}/export/{format}', '_blank')`，与现状一致。
- `frontend/src/lib/libraryBridge.js` — 与 `readingBridge` 同模式：

  ```js
  export const libraryBridge = reactive({
    refreshTick: 0,   // legacy → Vue：showScreen('library') 时 +1，组件 watch 后重新拉数据
    viewDetail: null, // Vue → legacy：legacy-app.js 启动时注入，卡片点击时调用
    onLibraryChanged: null, // Vue → legacy：删除/清空成功后调用，legacy 侧刷新侧边栏（loadLibrary）
  });
  ```

- `frontend/src/components/__tests__/LibraryPanel.spec.js` — Vitest 单测。

### 改动文件
- **`App.vue`**：`#screen-library` 的 section 壳保留（`showScreen` 仍靠它切换 `hidden` class），内部静态 HTML（lib-header / lib-filters / lib-grid / lib-empty）全部替换为 `<LibraryPanel />`。
- **`legacy-app.js`**：
  - 删除：`loadLibraryFull`、`renderLibraryGrid`、`toggleSelectItem`、`updateBatchCheckboxes`、`updateSelectedCount`、`toggleBatchMode`、`deleteSelected`、`clearAll`，模块级变量 `isBatchMode`、`selectedIds`，以及 initApp 里 `lib-search-input` / `lib-filter-platform` / `lib-filter-date` / `btn-lib-batch-toggle` / `btn-lib-batch-delete` / `btn-lib-clear-all` 六处事件绑定（约 -230 行）。
  - `showScreen` 里 `if (name === 'library') loadLibraryFull()` 改为 `libraryBridge.refreshTick++`。
  - 模块初始化处注入回调：`libraryBridge.viewDetail = viewDetail; libraryBridge.onLibraryChanged = loadLibrary;`
  - `deleteAnalyses` / `clearAllAnalyses` 的 import 从 legacy-app.js 移除（仅 LibraryPanel 使用）。

### 行为差异（有意为之）
- 切换批量管理模式不再重新请求服务器：现状 `toggleBatchMode` 调 `loadLibraryFull` 整页重拉，仅为了重画勾选框；迁移后勾选框显隐是响应式 `v-if`，零网络请求。
- 其余行为（防抖时长、确认文案、删除后同步刷新侧边栏、退出批量模式清空选中）与现状一致。

## 数据流

1. **进入内容库**：`showScreen('library')` → `libraryBridge.refreshTick++` → 组件 `watch(refreshTick)` → `listAnalyses({ q, source, date_range, limit: 100 })` → `items` 更新，模板 `v-for` 渲染。
2. **搜索/过滤**：`query` 变化经 300ms 防抖触发重新拉取；`platform` / `dateRange` 变化立即拉取。三者都作为参数传给 `listAnalyses`，与现状一致（服务端过滤）。
3. **打开详情**：卡片 `open` 事件 → `libraryBridge.viewDetail?.(item.id)` → legacy 的 `viewDetail`（校对守卫、`renderWorkbench`、`showScreen('workbench')` 均不动）。
4. **批量删除**：勾选维护 `selectedIds` → 删除按钮 → `confirmDialog` → `deleteAnalyses([...selectedIds])` → 成功后 `notify`、清空选中、重新拉取列表、`libraryBridge.onLibraryChanged?.()` 刷新侧边栏。清空记录同理走 `clearAllAnalyses`。

## 错误处理

- `listAnalyses` 失败 → `reportError` + `notify("无法加载内容库", "error")`，列表保持上一次数据（与现状一致）。
- 删除/清空失败 → `notify` 错误信息，选中状态不清空（用户可重试）。
- `libraryBridge.viewDetail` / `onLibraryChanged` 均可选链调用，回调未注入时不抛错。

## 测试计划

`frontend/src/components/__tests__/LibraryPanel.spec.js`（Vitest + `@vue/test-utils`，mock `lib/api.js` 与 `lib/ui.js`）：

1. **渲染**：`listAnalyses` 返回 N 条 → 渲染 N 张卡片；返回空数组 → 显示空态。
2. **搜索防抖**：`vi.useFakeTimers()`，连续输入只触发一次请求，且带上 `q` 参数；平台/日期过滤变化立即触发并带对应参数。
3. **批量流程**：进入批量模式显示勾选框；勾选两项后计数为 2；批量删除按 `confirmDialog` 确认 → `deleteAnalyses` 收到正确 id 数组 → 选中清空、`onLibraryChanged` 被调用；`confirmDialog` 取消 → 不调 `deleteAnalyses`。
4. **点击行为**：非批量模式点击卡片 → `libraryBridge.viewDetail` 收到 id；批量模式点击卡片 → 切换选中而不调 `viewDetail`；导出按钮点击不触发 `open`（`stopPropagation`）。
5. **refreshTick**：`refreshTick++` 后组件重新调用 `listAnalyses`。
6. **退出批量模式**：选中项被清空，不发起网络请求（验证行为差异条目）。

回归：现有 `App.spec.js` 补充 LibraryPanel 挂载断言；全量 `npm run test` + `./run_tests.sh` 通过；`npm run build` 重建 `web/static`（CI 强制校验构建产物与源码一致）。

## 非目标 / 后续

- 解析流程（`startParse` / `readStream` / 进度步骤）为第三批，工作台（播放器/总结/问答）为第四批；届时 `loadLibrary`（侧边栏+首页最近解析）迁移时复用 `LibraryCard.vue`。
- 不引入 Pinia：两个 bridge、各一个消费者，reactive 单例足够；等出现跨面板共享状态再评估。
