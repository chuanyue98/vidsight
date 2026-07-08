# 内容库体验优化第一批：加载态 / 分页 / 全选设计

## 背景

用户想全面优化 vidsight 的 web UI/UX。范围覆盖首页、内容库、工作台、全局体验，一次性设计不现实，需拆成独立子项目分别过 spec→plan→实现。用户选定内容库作为第一个子项目。

审视现有 `LibraryPanel.vue` 后发现四类缺口：加载反馈缺失、无分页（硬编码 `limit:100`，超出即不可见）、批量模式无全选、卡片信息密度低（无同步状态/摘要预览）。其中卡片信息密度需要后端 `_LIST_SELECT_COLS` 加字段并涉及视觉设计判断，范围和性质都不同，留给下一个子项目。本批只做纯前端、可独立验证的三项：加载态反馈、分页（加载更多）、批量全选。

## 范围

**In scope：**
- 筛选/搜索触发的加载态反馈
- 分页：用后端已支持的 `offset`/`total`，前端加"加载更多"
- 批量模式下的"全选/取消全选"

**Out of scope（留给内容库体验第二批）：**
- 卡片同步状态徽章、摘要/标签预览（需要后端 `list_analyses` 的 `_LIST_SELECT_COLS` 加 `sync_status`/`sync_platforms`/`key_points` 等字段）
- 排序控件（后端 `ORDER BY created_at DESC` 硬编码，加排序需要后端一起改）
- 首页、工作台、全局体验（不同子项目）

## 架构

`frontend/src/components/LibraryPanel.vue` 内部状态与函数改动（不新增文件，不改 `LibraryCard.vue`）：

```js
const total = ref(0);
const offset = ref(0);
const loading = ref(false);
const loadingMore = ref(false);
const PAGE_SIZE = 60;

async function load() {
  loading.value = true;
  try {
    const data = await listAnalyses({
      q: query.value,
      source: platform.value,
      date_range: dateRange.value,
      limit: PAGE_SIZE,
      offset: 0,
    });
    items.value = data.items || [];
    total.value = data.total || 0;
    offset.value = items.value.length;
  } catch (e) {
    reportError("Load library full failed:", e);
    notify("无法加载内容库", "error");
  } finally {
    loading.value = false;
  }
}

async function loadMore() {
  if (loadingMore.value || items.value.length >= total.value) return;
  loadingMore.value = true;
  try {
    const data = await listAnalyses({
      q: query.value,
      source: platform.value,
      date_range: dateRange.value,
      limit: PAGE_SIZE,
      offset: offset.value,
    });
    items.value = [...items.value, ...(data.items || [])];
    total.value = data.total || total.value;
    offset.value = items.value.length;
  } catch (e) {
    reportError("Load more failed:", e);
    notify("加载更多失败", "error");
  } finally {
    loadingMore.value = false;
  }
}
```

`watch` 触发点不变（`libraryBridge.refreshTick`、`[platform, dateRange]`、防抖后的 `query`），全部继续调用 `load()`（即重置到第一页），不调用 `loadMore()`。

批量全选：

```js
const allLoadedSelected = computed(() =>
  items.value.length > 0 && items.value.every((it) => selectedIds.value.has(it.id))
);

function toggleSelectAll() {
  if (allLoadedSelected.value) {
    selectedIds.value = new Set();
  } else {
    selectedIds.value = new Set(items.value.map((it) => it.id));
  }
}
```

## 数据流

1. 挂载 / 筛选变化 / 搜索防抖到期 / `refreshTick` 变化 → `load()` → 替换 `items`，`offset` 归零重算，`total` 更新。
2. 用户点击"加载更多" → `loadMore()` → 用当前 `offset` 请求下一页，**追加**到 `items` 末尾，不影响已渲染的卡片和已勾选的 `selectedIds`。
3. `items.length >= total` 时"加载更多"按钮隐藏（没有更多可加载）；`total === 0` 时走既有空状态分支，不显示按钮。
4. 批量模式下点"全选"：把当前已加载的 `items` 全部 id 塞进 `selectedIds`；若已经全选，点击变成清空（"取消全选"）。退出批量模式仍然清空 `selectedIds`（沿用现有 `toggleBatchMode` 行为，不变）。

## 错误处理

- `load()` 失败：不改变 `items`（`catch` 块里不清空），沿用现有 `notify("无法加载内容库", "error")`，之前已渲染的卡片保留（比清空更不容易让用户以为数据丢了）。
- `loadMore()` 失败：`items`/`offset` 都不变，单独 `notify("加载更多失败", "error")`，按钮恢复可点击状态以便重试。
- `loading`/`loadingMore` 都在 `finally` 里复位，保证请求异常也不会卡死加载态。

## UI 细节

- 加载态：搜索框左侧图标位置在 `loading` 为真时替换成 `vs-spin`（复用项目里已有的 `.vs-spin` 类），列表区域不做整体遮罩（避免筛选间隙的闪烁），沿用"保留旧数据，安静地在后台刷新"的模式。
- "加载更多"：列表底部按钮，居中，`loadingMore` 为真时按钮内出现 `vs-spin` 并禁用；文案随 `total` 显示已加载数（如"加载更多（已显示 60 / 132）"）。
- 全选按钮：批量模式激活时，紧邻"批量管理"按钮出现，文案根据 `allLoadedSelected` 在"全选"/"取消全选"之间切换。

## 测试计划

在 `frontend/src/components/__tests__/LibraryPanel.spec.js` 追加：

1. 加载时（mock 一个未 resolve 的 promise）能看到 loading 态标记，resolve 后消失
2. 首次加载调用 `listAnalyses` 时 `limit` 为 `PAGE_SIZE`（60）、`offset` 为 0
3. 记录数超过 `total` 时显示"加载更多"按钮；点击后以正确的 `offset` 再次调用 `listAnalyses`，返回的记录**追加**在已有卡片之后（不是替换）
4. `items.length >= total` 时不显示"加载更多"按钮
5. 筛选/搜索变化时重新调用 `load()`（`offset` 归零，替换而非追加）——用两次不同 mock 返回值验证第二次是替换不是拼接
6. 批量模式下点"全选"选中所有已加载项，按钮文案变"取消全选"；再次点击清空选择
7. 全选状态下追加"加载更多"的新记录默认不在选中集合里（不出意外地自动帮用户多选）
