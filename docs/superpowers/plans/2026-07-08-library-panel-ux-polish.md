# Library Panel UX Polish Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 给 `LibraryPanel.vue` 加上加载态反馈、分页（加载更多）、批量模式全选——这是"内容库体验优化"的第一批，范围只涉及这一个组件和它的测试文件。

**Architecture:** 后端 `list_analyses`（`web/library.py`）已经支持 `offset`/`limit` 并返回 `total`，前端只是没用上（硬编码 `limit:100`，永不翻页）。本批把 `load()` 改成"重置到第一页"，新增 `loadMore()` 做"追加下一页"，加两个独立的 loading 标志（筛选态用 `loading`，翻页态用 `loadingMore`，避免翻页时把已渲染的卡片区闪没）；批量全选是纯前端的选中集合操作，不涉及网络请求。

**Tech Stack:** Vue 3 `<script setup>`、Vitest + @vue/test-utils（已有）。

**Spec:** `docs/superpowers/specs/2026-07-08-library-panel-ux-polish-design.md`

## Global Constraints

- `PAGE_SIZE = 60`（替换原来硬编码的 `limit: 100`）。
- 筛选/搜索变化（`platform`/`dateRange`/防抖后的 `query`）、`libraryBridge.refreshTick` 变化 → 都调用 `load()`（重置到第一页，替换 `items`），不调用 `loadMore()`。
- `loadMore()` 用当前 `offset` 追加，不替换 `items`，也不影响 `selectedIds`。
- `load()` 失败：不清空 `items`（保留旧数据），沿用现有 `notify("无法加载内容库", "error")`。
- `loadMore()` 失败：`items`/`offset` 都不变，单独 `notify("加载更多失败", "error")`。
- 不改 `LibraryCard.vue`、不改后端、不改 CSS 文件（复用项目里已有的 `.vs-spin`/`.vs-btn` 类）。
- 测试命令：`npm run test -- frontend/src/components/__tests__/LibraryPanel.spec.js`（单文件）之后再跑 `npm run test`（全量）。
- 完成后 `npm run build` 重建 `web/static` 并提交（CI 强制校验构建产物与源码一致）。

---

### Task 1: 加载态 + 分页（load / loadMore）

**Files:**
- Modify: `frontend/src/components/LibraryPanel.vue`
- Test: `frontend/src/components/__tests__/LibraryPanel.spec.js`

**Interfaces:**
- Consumes: `lib/api.js` 的 `listAnalyses({q, source, date_range, limit, offset})`（签名不变，只是本组件现在会传 `limit`/`offset` 两个新字段；`listAnalyses` 内部早已透传给后端，无需改 `lib/api.js`）。
- Produces: `LibraryPanel.vue` 新增响应式状态 `total`/`offset`/`loading`/`loadingMore`，新增函数 `loadMore()`；供 Task 2 使用的 `items`/`selectedIds` 类型不变。

- [ ] **Step 1: 写失败测试**

打开 `frontend/src/components/__tests__/LibraryPanel.spec.js`，在最后一个 `it(...)`（`"exiting batch mode clears selection without a network request"`）之后、`});`（`describe` 结尾）之前，追加：

```js
  it("shows a loading indicator while the initial/filtered load is in flight", async () => {
    let resolveLoad;
    listAnalyses.mockImplementationOnce(() => new Promise((resolve) => { resolveLoad = resolve; }));
    const wrapper = mountPanel();
    libraryBridge.refreshTick++;
    await flushPromises();
    expect(wrapper.find(".vs-spin").exists()).toBe(true);

    resolveLoad({ items: [item("a")], total: 1 });
    await flushPromises();
    expect(wrapper.find(".vs-spin").exists()).toBe(false);
  });

  it("requests PAGE_SIZE (60) and offset 0 on the initial/filtered load", async () => {
    await mountWithItems([item("a")]);
    expect(listAnalyses).toHaveBeenLastCalledWith(
      expect.objectContaining({ limit: 60, offset: 0 }),
    );
  });

  it("shows 加载更多 when more records exist, and clicking it appends the next page without replacing", async () => {
    listAnalyses.mockResolvedValueOnce({ items: [item("a"), item("b")], total: 5 });
    const wrapper = mountPanel();
    libraryBridge.refreshTick++;
    await flushPromises();

    const moreBtn = wrapper.findAll("button").find((b) => b.text().includes("加载更多"));
    expect(moreBtn).toBeDefined();
    expect(moreBtn.text()).toContain("2 / 5");

    listAnalyses.mockResolvedValueOnce({ items: [item("c"), item("d")], total: 5 });
    await moreBtn.trigger("click");
    await flushPromises();

    expect(listAnalyses).toHaveBeenLastCalledWith(
      expect.objectContaining({ limit: 60, offset: 2 }),
    );
    expect(wrapper.findAll(".lib-card")).toHaveLength(4);
  });

  it("hides 加载更多 once all matching records are loaded", async () => {
    const wrapper = await mountWithItems([item("a"), item("b")]); // total === items.length
    expect(wrapper.findAll("button").find((b) => b.text().includes("加载更多"))).toBeUndefined();
  });

  it("filter change replaces items instead of appending", async () => {
    listAnalyses.mockResolvedValueOnce({ items: [item("a"), item("b")], total: 5 });
    const wrapper = mountPanel();
    libraryBridge.refreshTick++;
    await flushPromises();
    expect(wrapper.findAll(".lib-card")).toHaveLength(2);

    listAnalyses.mockResolvedValueOnce({ items: [item("x")], total: 1 });
    await wrapper.find("select.lib-select").setValue("douyin");
    await flushPromises();
    expect(wrapper.findAll(".lib-card")).toHaveLength(1);
  });

  it("a failed 加载更多 keeps existing items and notifies", async () => {
    listAnalyses.mockResolvedValueOnce({ items: [item("a")], total: 3 });
    const wrapper = mountPanel();
    libraryBridge.refreshTick++;
    await flushPromises();

    listAnalyses.mockRejectedValueOnce(new Error("网络错误"));
    const moreBtn = wrapper.findAll("button").find((b) => b.text().includes("加载更多"));
    await moreBtn.trigger("click");
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("加载更多失败", "error");
    expect(wrapper.findAll(".lib-card")).toHaveLength(1);
  });
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm run test -- frontend/src/components/__tests__/LibraryPanel.spec.js`
Expected: FAIL（新用例失败——目前既没有 loading 态元素，也没有"加载更多"按钮，`listAnalyses` 调用参数里也没有 `limit`/`offset`）

- [ ] **Step 3: 改 LibraryPanel.vue 的 `<script setup>`**

把：

```js
const items = ref([]);
const query = ref("");
const platform = ref("");
const dateRange = ref("");
const batchMode = ref(false);
const selectedIds = ref(new Set());

async function load() {
  try {
    const data = await listAnalyses({
      q: query.value,
      source: platform.value,
      date_range: dateRange.value,
      limit: 100,
    });
    items.value = data.items || [];
  } catch (e) {
    reportError("Load library full failed:", e);
    notify("无法加载内容库", "error");
  }
}
```

改为：

```js
const items = ref([]);
const query = ref("");
const platform = ref("");
const dateRange = ref("");
const batchMode = ref(false);
const selectedIds = ref(new Set());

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

（`watch(() => libraryBridge.refreshTick, load);`、`watch([platform, dateRange], load);`、防抖 `watch(query, ...)` 三处触发点原样保留，都继续调用 `load()`，不用改。）

- [ ] **Step 4: 改模板——搜索框图标换成加载指示**

把：

```html
    <div class="lib-search-wrapper">
      <span class="material-symbols-outlined lib-search-icon">search</span>
      <input
```

改为：

```html
    <div class="lib-search-wrapper">
      <span v-if="loading" class="vs-spin lib-search-icon" style="width: 14px; height: 14px; border-width: 2px;"></span>
      <span v-else class="material-symbols-outlined lib-search-icon">search</span>
      <input
```

- [ ] **Step 5: 改模板——列表区域加"加载更多"**

把：

```html
  <div v-if="items.length > 0" class="vs-recent-grid" style="flex: 1; overflow-y: auto; padding-bottom: 20px;">
    <LibraryCard
      v-for="it in items"
      :key="it.id"
      :item="it"
      :batch-mode="batchMode"
      :selected="selectedIds.has(it.id)"
      @open="openDetail(it.id)"
      @toggle-select="toggleSelect(it.id)"
    />
  </div>
```

改为：

```html
  <div v-if="items.length > 0" style="flex: 1; overflow-y: auto; padding-bottom: 20px; display: flex; flex-direction: column; gap: 16px;">
    <div class="vs-recent-grid">
      <LibraryCard
        v-for="it in items"
        :key="it.id"
        :item="it"
        :batch-mode="batchMode"
        :selected="selectedIds.has(it.id)"
        @open="openDetail(it.id)"
        @toggle-select="toggleSelect(it.id)"
      />
    </div>
    <button v-if="items.length < total" class="vs-btn" style="align-self: center;" :disabled="loadingMore" @click="loadMore">
      <span v-if="loadingMore" class="vs-spin" style="border-top-color: currentColor; width: 12px; height: 12px; margin-right: 4px;"></span>
      {{ loadingMore ? '加载中...' : `加载更多（已显示 ${items.length} / ${total}）` }}
    </button>
  </div>
```

- [ ] **Step 6: 跑测试确认通过**

Run: `npm run test -- frontend/src/components/__tests__/LibraryPanel.spec.js`
Expected: PASS（原有 11 个 + 新增 6 个 = 17 个）

- [ ] **Step 7: Commit**

```bash
git add frontend/src/components/LibraryPanel.vue frontend/src/components/__tests__/LibraryPanel.spec.js
git commit -m "feat: LibraryPanel loading indicator and load-more pagination"
```

---

### Task 2: 批量模式全选/取消全选

**Files:**
- Modify: `frontend/src/components/LibraryPanel.vue`
- Test: `frontend/src/components/__tests__/LibraryPanel.spec.js`

**Interfaces:**
- Consumes: Task 1 的 `items`（当前已加载的完整列表）、既有的 `selectedIds`/`batchMode`。
- Produces: 新增 `allLoadedSelected`（computed）、`toggleSelectAll()`，不影响其他任务。

- [ ] **Step 1: 写失败测试**

在 `LibraryPanel.spec.js` 里 Task 1 刚追加的用例之后继续追加：

```js
  // 按钮文本里还含有 material-symbols 图标的连字文本（如 "select_all全选"），
  // 用 includes 而不是精确匹配；"取消全选" 本身包含子串 "全选"，所以要先排除它
  // 才能唯一定位纯"全选"按钮。
  function findSelectAllBtn(wrapper) {
    return wrapper.findAll("button").find((b) => b.text().includes("全选") && !b.text().includes("取消"));
  }
  function findDeselectAllBtn(wrapper) {
    return wrapper.findAll("button").find((b) => b.text().includes("取消全选"));
  }

  it("select-all button appears only in batch mode, selects all loaded items, and toggles to 取消全选", async () => {
    const wrapper = await mountWithItems([item("a"), item("b"), item("c")]);
    expect(findSelectAllBtn(wrapper)).toBeUndefined();

    await wrapper.find("button.vs-btn").trigger("click"); // 批量管理
    const selectAllBtn = findSelectAllBtn(wrapper);
    expect(selectAllBtn).toBeDefined();

    await selectAllBtn.trigger("click");
    const checks = wrapper.findAll("input.lib-item-check");
    expect(checks.every((c) => c.element.checked)).toBe(true);

    const deselectBtn = findDeselectAllBtn(wrapper);
    expect(deselectBtn).toBeDefined();
    await deselectBtn.trigger("click");
    const checksAfter = wrapper.findAll("input.lib-item-check");
    expect(checksAfter.every((c) => c.element.checked)).toBe(false);
  });

  it("loading more new items after 全选 does not auto-select the newly appended items", async () => {
    listAnalyses.mockResolvedValueOnce({ items: [item("a"), item("b")], total: 4 });
    const wrapper = mountPanel();
    libraryBridge.refreshTick++;
    await flushPromises();

    await wrapper.find("button.vs-btn").trigger("click"); // 批量管理
    const selectAllBtn = findSelectAllBtn(wrapper);
    await selectAllBtn.trigger("click");

    listAnalyses.mockResolvedValueOnce({ items: [item("c"), item("d")], total: 4 });
    const moreBtn = wrapper.findAll("button").find((b) => b.text().includes("加载更多"));
    await moreBtn.trigger("click");
    await flushPromises();

    const checks = wrapper.findAll("input.lib-item-check");
    expect(checks).toHaveLength(4);
    expect(checks[0].element.checked).toBe(true);
    expect(checks[1].element.checked).toBe(true);
    expect(checks[2].element.checked).toBe(false);
    expect(checks[3].element.checked).toBe(false);
  });
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm run test -- frontend/src/components/__tests__/LibraryPanel.spec.js`
Expected: FAIL（找不到"全选"按钮）

- [ ] **Step 3: 改 LibraryPanel.vue 的 `<script setup>`**

把顶部 import：

```js
import { ref, watch } from "vue";
```

改为：

```js
import { ref, computed, watch } from "vue";
```

在 `function toggleBatchMode() {...}` 之后新增：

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

- [ ] **Step 4: 改模板**

把：

```html
      <button class="vs-btn" :class="{ primary: batchMode }" @click="toggleBatchMode">
        <span class="material-symbols-outlined mi-sm">{{ batchMode ? "close" : "checklist" }}</span>
        {{ batchMode ? "取消选择" : "批量管理" }}
      </button>
      <button v-if="selectedIds.size > 0" class="vs-btn danger" @click="deleteSelected">
```

改为：

```html
      <button class="vs-btn" :class="{ primary: batchMode }" @click="toggleBatchMode">
        <span class="material-symbols-outlined mi-sm">{{ batchMode ? "close" : "checklist" }}</span>
        {{ batchMode ? "取消选择" : "批量管理" }}
      </button>
      <button v-if="batchMode" class="vs-btn" @click="toggleSelectAll">
        <span class="material-symbols-outlined mi-sm">{{ allLoadedSelected ? "deselect" : "select_all" }}</span>
        {{ allLoadedSelected ? "取消全选" : "全选" }}
      </button>
      <button v-if="selectedIds.size > 0" class="vs-btn danger" @click="deleteSelected">
```

- [ ] **Step 5: 跑测试确认通过**

Run: `npm run test -- frontend/src/components/__tests__/LibraryPanel.spec.js`
Expected: PASS（Task 1 的 17 个 + 新增 2 个 = 19 个）

- [ ] **Step 6: Commit**

```bash
git add frontend/src/components/LibraryPanel.vue frontend/src/components/__tests__/LibraryPanel.spec.js
git commit -m "feat: LibraryPanel batch select-all/deselect-all"
```

---

### Task 3: 全量验证 + 构建产物

**Files:**
- Modify: `web/static/`（`npm run build` 产物）

- [ ] **Step 1: 前端全量测试**

Run: `npm run test`
Expected: 全部 PASS

- [ ] **Step 2: 后端测试（确认没碰后端）**

Run: `./run_tests.sh`
Expected: 173 passed

- [ ] **Step 3: 重建构建产物**

Run: `npm run build`
Expected: 构建成功

- [ ] **Step 4: 真实运行验证（superpowers:verification-before-completion）**

启动 `./serve`，用 Playwright 驱动真实服务器验证：
1. 打开内容库，若记录数 > 60 条则出现"加载更多"，点击后新卡片正确追加、按钮文案的已加载数变化，超过 total 后按钮消失（若本地记录不足 60 条，改为验证按钮确实不出现，且不报错）
2. 切换平台/时间筛选时，短暂能看到搜索框图标变成加载动画
3. 进入批量管理模式，点"全选"，所有卡片勾选框选中；再点"取消全选"，全部取消
4. 全程检查浏览器控制台无 `pageerror`/`console.error`

- [ ] **Step 5: Commit 构建产物**

```bash
git add web/static
git commit -m "build: rebuild frontend bundle for LibraryPanel UX polish"
```

## Self-Review Notes

- **Spec coverage**：spec 的三项（加载态反馈、分页加载更多、批量全选）分别对应 Task 1（前两项，因为共享 `load`/`loadMore` 改动）和 Task 2。
- **Placeholder scan**：全文无 TBD；每一步都有可直接落盘的完整代码或精确的查找替换片段。
- **Type consistency**：`total`/`offset`/`loading`/`loadingMore`/`PAGE_SIZE` 在 Task 1 定义，Task 2 只读 `items`/`selectedIds`（Task 1 未改变其类型），命名和用法一致。
