# LibraryPanel Vue 迁移实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把内容库屏幕（`#screen-library` 的搜索/过滤/网格/批量删除/清空）从 legacy-app.js 迁成 Vue 组件。

**Architecture:** 沿用 ReadingPanel 已验证的配方——`LibraryPanel.vue` 持有全部响应式状态，`lib/libraryBridge.js`（reactive 单例）作为 legacy ↔ Vue 唯一通道：legacy 拨 `refreshTick` 触发拉数据，Vue 经 `viewDetail` / `onLibraryChanged` 回调调回 legacy。卡片拆成 `LibraryCard.vue` 供后续批次复用。

**Tech Stack:** Vue 3 `<script setup>`、Vitest + @vue/test-utils（已有）、现有 `lib/api.js` / `lib/ui.js` / `lib/content.js`。

**Spec:** `docs/superpowers/specs/2026-07-07-library-panel-vue-migration-design.md`

## Global Constraints

- 与现状行为一致的部分：搜索防抖 300ms；确认弹窗文案逐字不变；删除/清空成功后刷新列表并通知 legacy 刷新侧边栏；退出批量模式清空选中。
- 有意的行为差异（仅此一处）：切换批量模式不再重新请求服务器。
- 错误处理：`listAnalyses` 失败 → `reportError` + `notify("无法加载内容库", "error")`；删除/清空失败 → `notify` 错误信息且**不清空**选中。
- 所有 bridge 回调用可选链调用（`libraryBridge.viewDetail?.(id)`）。
- 迁移后必须 `npm run build` 重建 `web/static` 并一并提交（CI 强制校验构建产物与源码一致）。
- 测试命令：前端 `npm run test`，后端 `./run_tests.sh`。

---

### Task 1: libraryBridge + LibraryCard 组件

**Files:**
- Create: `frontend/src/lib/libraryBridge.js`
- Create: `frontend/src/components/LibraryCard.vue`
- Test: `frontend/src/components/__tests__/LibraryCard.spec.js`

**Interfaces:**
- Consumes: `lib/content.js` 的 `contentTypeLabel/displayTitle/firstImage/formatDate/formatDuration/isDocumentItem/platformLabel`（均已存在）。
- Produces:
  - `libraryBridge = reactive({ refreshTick: 0, viewDetail: null, onLibraryChanged: null })`
  - `LibraryCard.vue`：props `item`(Object, required)、`batchMode`(Boolean, 默认 false)、`selected`(Boolean, 默认 false)；emits `open`、`toggle-select`。

- [ ] **Step 1: 写 bridge（数据对象，无逻辑，不单独测）**

`frontend/src/lib/libraryBridge.js`：

```js
import { reactive } from "vue";

// legacy-app.js 与 LibraryPanel 之间的唯一通道，模式同 readingBridge：
// refreshTick — legacy → Vue：showScreen('library') 时 +1，组件据此重新拉数据
// viewDetail / onLibraryChanged — Vue → legacy：legacy 启动时注入的回调
export const libraryBridge = reactive({
  refreshTick: 0,
  viewDetail: null,
  onLibraryChanged: null,
});
```

- [ ] **Step 2: 写 LibraryCard 的失败测试**

`frontend/src/components/__tests__/LibraryCard.spec.js`：

```js
import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount } from "@vue/test-utils";
import LibraryCard from "../LibraryCard.vue";

const baseItem = {
  id: "id-1",
  title: "测试视频",
  created_at: "2026-07-07T10:00:00Z",
  duration: 90,
  source: "bilibili",
};

describe("LibraryCard", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders title, platform and duration pill", () => {
    const wrapper = mount(LibraryCard, { props: { item: baseItem } });
    expect(wrapper.find(".rt").text()).toBe("测试视频");
    expect(wrapper.find(".pill").text()).toBe("1:30");
    expect(wrapper.find(".rm").text()).toContain("B站");
  });

  it("renders content-type pill for document items", () => {
    const wrapper = mount(LibraryCard, {
      props: { item: { ...baseItem, content_type: "article" } },
    });
    expect(wrapper.find(".pill").text()).toBe("文章");
  });

  it("emits open on card click when not in batch mode", async () => {
    const wrapper = mount(LibraryCard, { props: { item: baseItem } });
    await wrapper.trigger("click");
    expect(wrapper.emitted("open")).toHaveLength(1);
    expect(wrapper.emitted("toggle-select")).toBeUndefined();
  });

  it("emits toggle-select instead of open in batch mode", async () => {
    const wrapper = mount(LibraryCard, {
      props: { item: baseItem, batchMode: true },
    });
    await wrapper.trigger("click");
    expect(wrapper.emitted("toggle-select")).toHaveLength(1);
    expect(wrapper.emitted("open")).toBeUndefined();
  });

  it("checkbox click emits toggle-select without bubbling to open", async () => {
    const wrapper = mount(LibraryCard, {
      props: { item: baseItem, batchMode: true, selected: true },
    });
    const checkbox = wrapper.find("input.lib-item-check");
    expect(checkbox.element.checked).toBe(true);
    await checkbox.trigger("click");
    expect(wrapper.emitted("toggle-select")).toHaveLength(1);
    expect(wrapper.emitted("open")).toBeUndefined();
  });

  it("export button opens export URL and does not emit open", async () => {
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);
    const wrapper = mount(LibraryCard, { props: { item: baseItem } });
    await wrapper.find('button[title="导出 Markdown"]').trigger("click");
    expect(openSpy).toHaveBeenCalledWith("/api/analyses/id-1/export/markdown", "_blank");
    expect(wrapper.emitted("open")).toBeUndefined();
  });
});
```

- [ ] **Step 3: 跑测试确认失败**

Run: `npx vitest run frontend/src/components/__tests__/LibraryCard.spec.js`
Expected: FAIL（LibraryCard.vue 不存在）

- [ ] **Step 4: 写 LibraryCard.vue**

`frontend/src/components/LibraryCard.vue`（标记/类名/内联样式照搬 legacy `renderLibraryGrid` 的卡片模板）：

```vue
<script setup>
import { computed } from "vue";
import {
  contentTypeLabel,
  displayTitle,
  firstImage,
  formatDate,
  formatDuration,
  isDocumentItem,
  platformLabel,
} from "../lib/content.js";

const props = defineProps({
  item: { type: Object, required: true },
  batchMode: { type: Boolean, default: false },
  selected: { type: Boolean, default: false },
});
const emit = defineEmits(["open", "toggle-select"]);

const imageUrl = computed(() => firstImage(props.item));
const sourceLabel = computed(() => platformLabel(props.item));
const ownerLabel = computed(() => props.item.owner || platformLabel(props.item));
const pillLabel = computed(() =>
  isDocumentItem(props.item) ? contentTypeLabel(props.item) : formatDuration(props.item.duration),
);

function onCardClick() {
  if (props.batchMode) emit("toggle-select");
  else emit("open");
}

function openExport(format) {
  window.open(`/api/analyses/${encodeURIComponent(props.item.id)}/export/${format}`, "_blank");
}
</script>

<template>
  <div class="vs-recent-card lib-card" style="cursor: pointer; position: relative;" @click="onCardClick">
    <div class="thumb">
      <img v-if="imageUrl" class="lib-thumb-img" :src="imageUrl" alt="" loading="lazy" />
      <div v-else class="lib-thumb-placeholder">{{ sourceLabel }}</div>
      <span class="pill">{{ pillLabel }}</span>
      <div v-if="batchMode" class="lib-checkbox-wrapper" style="position:absolute; top:8px; left:8px; z-index:10;">
        <input
          type="checkbox"
          class="lib-item-check"
          :checked="selected"
          style="width:18px; height:18px; cursor:pointer;"
          @click.stop="emit('toggle-select')"
        />
      </div>
      <div v-else class="lib-card-actions">
        <button class="lib-action-btn" title="导出 Markdown" @click.stop="openExport('markdown')">
          <span class="material-symbols-outlined" style="font-size:16px;">description</span>
        </button>
        <button class="lib-action-btn" title="导出字幕" @click.stop="openExport('srt')">
          <span class="material-symbols-outlined" style="font-size:16px;">subtitles</span>
        </button>
        <button class="lib-action-btn" title="导出文本" @click.stop="openExport('text')">
          <span class="material-symbols-outlined" style="font-size:16px;">article</span>
        </button>
      </div>
    </div>
    <div class="rt">{{ displayTitle(item) }}</div>
    <div class="rm">{{ formatDate(item.created_at) }} · {{ sourceLabel }} · @{{ ownerLabel }}</div>
  </div>
</template>
```

- [ ] **Step 5: 跑测试确认通过**

Run: `npx vitest run frontend/src/components/__tests__/LibraryCard.spec.js`
Expected: PASS（6 tests）

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/libraryBridge.js frontend/src/components/LibraryCard.vue frontend/src/components/__tests__/LibraryCard.spec.js
git commit -m "feat: add libraryBridge and LibraryCard component"
```

---

### Task 2: LibraryPanel 组件

**Files:**
- Create: `frontend/src/components/LibraryPanel.vue`
- Test: `frontend/src/components/__tests__/LibraryPanel.spec.js`

**Interfaces:**
- Consumes: Task 1 的 `libraryBridge`、`LibraryCard.vue`；`lib/api.js` 的 `listAnalyses(params)` / `deleteAnalyses(ids)` / `clearAllAnalyses()`；`lib/ui.js` 的 `notify(msg, type)` / `confirmDialog({title, message, okText})`；`lib/debug.js` 的 `reportError`。
- Produces: `LibraryPanel.vue`（无 props/emits，全部经 bridge 交互），供 Task 3 挂进 App.vue。

- [ ] **Step 1: 写失败测试**

`frontend/src/components/__tests__/LibraryPanel.spec.js`：

```js
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import LibraryPanel from "../LibraryPanel.vue";
import { libraryBridge } from "../../lib/libraryBridge.js";

vi.mock("../../lib/api.js", () => ({
  listAnalyses: vi.fn(() => Promise.resolve({ items: [], total: 0 })),
  deleteAnalyses: vi.fn(() => Promise.resolve({})),
  clearAllAnalyses: vi.fn(() => Promise.resolve({})),
}));
vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
}));

import { listAnalyses, deleteAnalyses, clearAllAnalyses } from "../../lib/api.js";
import { confirmDialog, notify } from "../../lib/ui.js";

const item = (id) => ({
  id,
  title: `标题${id}`,
  created_at: "2026-07-07T10:00:00Z",
  duration: 60,
  source: "bilibili",
});

async function mountWithItems(items) {
  listAnalyses.mockResolvedValue({ items, total: items.length });
  const wrapper = mount(LibraryPanel);
  libraryBridge.refreshTick++;
  await flushPromises();
  return wrapper;
}

describe("LibraryPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    libraryBridge.refreshTick = 0;
    libraryBridge.viewDetail = vi.fn();
    libraryBridge.onLibraryChanged = vi.fn();
  });

  afterEach(() => {
    vi.useRealTimers();
    libraryBridge.viewDetail = null;
    libraryBridge.onLibraryChanged = null;
  });

  it("loads and renders cards when refreshTick bumps", async () => {
    const wrapper = await mountWithItems([item("a"), item("b")]);
    expect(listAnalyses).toHaveBeenCalledTimes(1);
    expect(wrapper.findAll(".lib-card")).toHaveLength(2);
  });

  it("shows empty state when no items", async () => {
    const wrapper = await mountWithItems([]);
    expect(wrapper.text()).toContain("没有找到匹配的记录");
    expect(wrapper.findAll(".lib-card")).toHaveLength(0);
  });

  it("shows error notify when listAnalyses rejects", async () => {
    listAnalyses.mockRejectedValueOnce(new Error("boom"));
    mount(LibraryPanel);
    libraryBridge.refreshTick++;
    await flushPromises();
    expect(notify).toHaveBeenCalledWith("无法加载内容库", "error");
  });

  it("debounces search input by 300ms and passes q to listAnalyses", async () => {
    const wrapper = await mountWithItems([item("a")]);
    vi.useFakeTimers();
    const input = wrapper.find("input[type='text']");
    await input.setValue("关键");
    await input.setValue("关键词");
    expect(listAnalyses).toHaveBeenCalledTimes(1); // 只有挂载后的首次
    vi.advanceTimersByTime(300);
    vi.useRealTimers();
    await flushPromises();
    expect(listAnalyses).toHaveBeenCalledTimes(2);
    expect(listAnalyses).toHaveBeenLastCalledWith(
      expect.objectContaining({ q: "关键词" }),
    );
  });

  it("platform filter change reloads immediately with source param", async () => {
    const wrapper = await mountWithItems([item("a")]);
    await wrapper.find("select.lib-select").setValue("douyin");
    await flushPromises();
    expect(listAnalyses).toHaveBeenCalledTimes(2);
    expect(listAnalyses).toHaveBeenLastCalledWith(
      expect.objectContaining({ source: "douyin" }),
    );
  });

  it("batch flow: select two, delete calls deleteAnalyses and onLibraryChanged", async () => {
    const wrapper = await mountWithItems([item("a"), item("b"), item("c")]);
    await wrapper.find("button.vs-btn").trigger("click"); // 批量管理
    const checks = wrapper.findAll("input.lib-item-check");
    expect(checks).toHaveLength(3);
    await checks[0].trigger("click");
    await checks[2].trigger("click");
    const delBtn = wrapper.findAll("button").find((b) => b.text().includes("删除选中"));
    expect(delBtn.text()).toContain("(2)");
    await delBtn.trigger("click");
    await flushPromises();
    expect(confirmDialog).toHaveBeenCalledTimes(1);
    expect(deleteAnalyses).toHaveBeenCalledWith(["a", "c"]);
    expect(libraryBridge.onLibraryChanged).toHaveBeenCalledTimes(1);
    // 成功后选中清空 → 删除按钮消失
    expect(wrapper.findAll("button").find((b) => b.text().includes("删除选中"))).toBeUndefined();
  });

  it("cancelled confirm does not delete", async () => {
    confirmDialog.mockResolvedValueOnce(false);
    const wrapper = await mountWithItems([item("a")]);
    await wrapper.find("button.vs-btn").trigger("click");
    await wrapper.find("input.lib-item-check").trigger("click");
    const delBtn = wrapper.findAll("button").find((b) => b.text().includes("删除选中"));
    await delBtn.trigger("click");
    await flushPromises();
    expect(deleteAnalyses).not.toHaveBeenCalled();
  });

  it("clear all calls clearAllAnalyses after confirm and notifies legacy", async () => {
    const wrapper = await mountWithItems([item("a")]);
    const clearBtn = wrapper.findAll("button").find((b) => b.text().includes("清空记录"));
    await clearBtn.trigger("click");
    await flushPromises();
    expect(clearAllAnalyses).toHaveBeenCalledTimes(1);
    expect(libraryBridge.onLibraryChanged).toHaveBeenCalledTimes(1);
  });

  it("card click outside batch mode calls libraryBridge.viewDetail", async () => {
    const wrapper = await mountWithItems([item("a")]);
    await wrapper.find(".lib-card").trigger("click");
    expect(libraryBridge.viewDetail).toHaveBeenCalledWith("a");
  });

  it("card click in batch mode toggles selection, not viewDetail", async () => {
    const wrapper = await mountWithItems([item("a")]);
    await wrapper.find("button.vs-btn").trigger("click");
    await wrapper.find(".lib-card").trigger("click");
    expect(libraryBridge.viewDetail).not.toHaveBeenCalled();
    const delBtn = wrapper.findAll("button").find((b) => b.text().includes("删除选中"));
    expect(delBtn.text()).toContain("(1)");
  });

  it("exiting batch mode clears selection without a network request", async () => {
    const wrapper = await mountWithItems([item("a")]);
    const toggleBtn = wrapper.find("button.vs-btn");
    await toggleBtn.trigger("click"); // 进入
    await wrapper.find("input.lib-item-check").trigger("click");
    await toggleBtn.trigger("click"); // 退出
    expect(listAnalyses).toHaveBeenCalledTimes(1); // 无新请求
    await toggleBtn.trigger("click"); // 再进入
    expect(wrapper.find("input.lib-item-check").element.checked).toBe(false);
  });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npx vitest run frontend/src/components/__tests__/LibraryPanel.spec.js`
Expected: FAIL（LibraryPanel.vue 不存在）

- [ ] **Step 3: 写 LibraryPanel.vue**

`frontend/src/components/LibraryPanel.vue`（header/filters 标记照搬 App.vue 现有静态 HTML，`v-model` 替代 id 绑定）：

```vue
<script setup>
import { ref, watch } from "vue";
import LibraryCard from "./LibraryCard.vue";
import { listAnalyses, deleteAnalyses, clearAllAnalyses } from "../lib/api.js";
import { notify, confirmDialog } from "../lib/ui.js";
import { reportError } from "../lib/debug.js";
import { libraryBridge } from "../lib/libraryBridge.js";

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

watch(() => libraryBridge.refreshTick, load);
watch([platform, dateRange], load);

let searchDebounceHandle = null;
watch(query, () => {
  clearTimeout(searchDebounceHandle);
  searchDebounceHandle = setTimeout(load, 300);
});

function toggleSelect(id) {
  const next = new Set(selectedIds.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  selectedIds.value = next;
}

function toggleBatchMode() {
  batchMode.value = !batchMode.value;
  if (!batchMode.value) selectedIds.value = new Set();
}

function openDetail(id) {
  libraryBridge.viewDetail?.(id);
}

async function deleteSelected() {
  if (selectedIds.value.size === 0) return;
  const confirmed = await confirmDialog({
    title: "删除选中记录",
    message: `将永久删除选中的 ${selectedIds.value.size} 项分析记录，此操作不可撤销。`,
    okText: "删除",
  });
  if (!confirmed) return;

  try {
    await deleteAnalyses(Array.from(selectedIds.value));
    notify("删除成功", "success");
    selectedIds.value = new Set();
    await load();
    libraryBridge.onLibraryChanged?.();
  } catch (e) {
    reportError("Delete selected failed:", e);
    notify("删除失败: " + e.message, "error");
  }
}

async function clearAll() {
  const confirmed = await confirmDialog({
    title: "清空所有记录",
    message: "将永久删除所有分析结果，此操作不可撤销。",
    okText: "清空",
  });
  if (!confirmed) return;
  try {
    await clearAllAnalyses();
    notify("记录已清空", "success");
    await load();
    libraryBridge.onLibraryChanged?.();
  } catch (e) {
    reportError("Clear all failed:", e);
    notify("操作失败: " + e.message, "error");
  }
}
</script>

<template>
  <div class="lib-header">
    <div>
      <span class="vs-eyebrow">内容库</span>
      <h1 style="font-size: 24px; font-weight: 600; margin-top: 4px;">管理你的视频知识。</h1>
    </div>
    <div style="display: flex; gap: 8px;">
      <button class="vs-btn" :class="{ primary: batchMode }" @click="toggleBatchMode">
        <span class="material-symbols-outlined mi-sm">{{ batchMode ? "close" : "checklist" }}</span>
        {{ batchMode ? "取消选择" : "批量管理" }}
      </button>
      <button v-if="selectedIds.size > 0" class="vs-btn danger" @click="deleteSelected">
        <span class="material-symbols-outlined mi-sm">delete</span>
        删除选中 ({{ selectedIds.size }})
      </button>
      <button class="vs-btn danger ghost" @click="clearAll">清空记录</button>
    </div>
  </div>

  <div class="lib-filters">
    <div class="lib-search-wrapper">
      <span class="material-symbols-outlined lib-search-icon">search</span>
      <input
        v-model="query"
        type="text"
        class="vs-url"
        style="width: 100%; padding: 10px 12px 10px 40px;"
        placeholder="搜索标题、作者、描述或摘要关键词..."
      />
    </div>
    <select v-model="platform" class="vs-url lib-select">
      <option value="">所有平台</option>
      <option value="bilibili">B站</option>
      <option value="douyin">抖音</option>
      <option value="xiaohongshu">小红书</option>
      <option value="twitter">X / Twitter</option>
      <option value="zhihu">知乎</option>
      <option value="weixin">微信</option>
      <option value="asr">本地转写</option>
    </select>
    <select v-model="dateRange" class="vs-url lib-select">
      <option value="">所有时间</option>
      <option value="today">今天</option>
      <option value="3days">最近 3 天</option>
      <option value="7days">最近一周</option>
      <option value="30days">最近一月</option>
    </select>
  </div>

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
  <div v-else style="flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; color: var(--fg-muted);">
    <span class="material-symbols-outlined" style="font-size: 48px; margin-bottom: 12px; opacity: 0.3;">inventory_2</span>
    <p>没有找到匹配的记录</p>
  </div>
</template>
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npx vitest run frontend/src/components/__tests__/LibraryPanel.spec.js`
Expected: PASS（11 tests）

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/LibraryPanel.vue frontend/src/components/__tests__/LibraryPanel.spec.js
git commit -m "feat: add LibraryPanel component with search/filter/batch-delete"
```

---

### Task 3: 挂进 App.vue

**Files:**
- Modify: `frontend/src/App.vue`（`#screen-library` section 内部）
- Test: `frontend/src/__tests__/App.spec.js`

**Interfaces:**
- Consumes: Task 2 的 `LibraryPanel.vue`。
- Produces: App.vue 中 `<section id="screen-library">` 内部只有 `<LibraryPanel />`；section 壳、id、class、内联样式不变（legacy `showScreen` 靠它切 `hidden`）。

- [ ] **Step 1: 在 App.spec.js 补挂载断言（先写测试）**

App.spec.js 顶部的 `vi.mock("../lib/api.js", ...)` 工厂必须补上 LibraryPanel 用到的三个导出，否则 App 挂载时 import 解析失败：

```js
vi.mock("../lib/api.js", () => ({
  proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
  listAnalyses: vi.fn(() => Promise.resolve({ items: [], total: 0 })),
  deleteAnalyses: vi.fn(() => Promise.resolve({})),
  clearAllAnalyses: vi.fn(() => Promise.resolve({})),
}));
```

新增测试（放在现有 describe 内）：

```js
import LibraryPanel from "../components/LibraryPanel.vue";
import { libraryBridge } from "../lib/libraryBridge.js";
import { listAnalyses } from "../lib/api.js";
import { flushPromises } from "@vue/test-utils";

it("mounts LibraryPanel inside #screen-library and it responds to refreshTick", async () => {
  const wrapper = mount(App, { attachTo: document.body });
  const panel = wrapper.findComponent(LibraryPanel);
  expect(panel.exists()).toBe(true);
  expect(wrapper.find("#screen-library").findComponent(LibraryPanel).exists()).toBe(true);

  // 桥接真的通：拨 refreshTick 触发面板拉数据
  libraryBridge.refreshTick++;
  await flushPromises();
  expect(listAnalyses).toHaveBeenCalled();

  wrapper.unmount();
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npx vitest run frontend/src/__tests__/App.spec.js`
Expected: FAIL（App.vue 里还没有 LibraryPanel）

- [ ] **Step 3: 改 App.vue**

`<script setup>` 增加 import：

```js
import LibraryPanel from "./components/LibraryPanel.vue";
```

`#screen-library` section 的内部 HTML（`.lib-header`、`.lib-filters`、`#lib-grid`、`#lib-empty` 四块）整体替换为：

```html
<!-- LIBRARY SCREEN -->
<section id="screen-library" class="vs-screen hidden" style="flex-direction: column; padding: 24px 32px;">
    <LibraryPanel />
</section>
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npx vitest run frontend/src/__tests__/App.spec.js`
Expected: PASS（原有 2 个 + 新增 1 个）

- [ ] **Step 5: Commit**

```bash
git add frontend/src/App.vue frontend/src/__tests__/App.spec.js
git commit -m "feat: mount LibraryPanel in App.vue library screen"
```

---

### Task 4: legacy-app.js 摘除库屏幕代码并接桥

**Files:**
- Modify: `frontend/src/legacy-app.js`

**Interfaces:**
- Consumes: Task 1 的 `libraryBridge`。
- Produces: legacy 侧 `showScreen('library')` 拨 `refreshTick`；`viewDetail` / `loadLibrary` 注入 bridge 回调。

- [ ] **Step 1: 删除迁移完的函数与状态**

从 `legacy-app.js` 删除（整个函数体）：`loadLibraryFull`、`renderLibraryGrid`、`toggleSelectItem`、`updateBatchCheckboxes`、`updateSelectedCount`、`toggleBatchMode`、`deleteSelected`、`clearAll`；模块级变量 `isBatchMode`、`selectedIds`。

- [ ] **Step 2: 删除 initApp 里的 6 处库屏幕事件绑定**

删除这一段（`// Library Actions` 注释及其下 6 行）：

```js
// Library Actions
if ($("lib-search-input")) $("lib-search-input").oninput = debounce(loadLibraryFull, 300);
if ($("lib-filter-platform")) $("lib-filter-platform").onchange = loadLibraryFull;
if ($("lib-filter-date")) $("lib-filter-date").onchange = loadLibraryFull;
if ($("btn-lib-batch-toggle")) $("btn-lib-batch-toggle").onclick = toggleBatchMode;
if ($("btn-lib-batch-delete")) $("btn-lib-batch-delete").onclick = deleteSelected;
if ($("btn-lib-clear-all")) $("btn-lib-clear-all").onclick = clearAll;
```

- [ ] **Step 3: showScreen 改拨 refreshTick + 注入回调**

import 区新增：

```js
import { libraryBridge } from "./lib/libraryBridge.js";
```

`showScreen` 里：

```js
if (name === 'library') libraryBridge.refreshTick++;
```

（替换原 `if (name === 'library') loadLibraryFull();`）

文件底部 `window.viewDetail = viewDetail;` 附近新增：

```js
libraryBridge.viewDetail = viewDetail;
libraryBridge.onLibraryChanged = loadLibrary;
```

- [ ] **Step 4: 清理孤儿 import 和 helper**

用 grep 确认后删除不再被引用的：

- `deleteAnalyses`、`clearAllAnalyses`（api.js import，原来只有 deleteSelected/clearAll 用）
- `confirmDialog`（ui.js import——grep 确认；若 legacy 其他地方还在用则保留）
- `debounce` helper（原来只有 lib-search-input 绑定用；grep 确认后删）

Run: `grep -n "deleteAnalyses\|clearAllAnalyses\|confirmDialog\|debounce\|loadLibraryFull\|isBatchMode\|selectedIds" frontend/src/legacy-app.js`
Expected: 无残留引用（或仅剩确实还在使用的项）

- [ ] **Step 5: 全量前端测试**

Run: `npm run test`
Expected: PASS（含 smoke/ui/readingBridge/ReadingPanel/LibraryCard/LibraryPanel/App 全部）

- [ ] **Step 6: Commit**

```bash
git add frontend/src/legacy-app.js
git commit -m "refactor: remove library screen code from legacy-app.js, wire via libraryBridge"
```

---

### Task 5: 端到端验证 + 构建产物

**Files:**
- Modify: `web/static/`（`npm run build` 产物）

- [ ] **Step 1: 后端测试**

Run: `./run_tests.sh`
Expected: 173 passed

- [ ] **Step 2: 前端全量测试**

Run: `npm run test`
Expected: 全部 PASS

- [ ] **Step 3: 重建构建产物**

Run: `npm run build`
Expected: 构建成功，`web/static/` 更新

- [ ] **Step 4: 真实运行验证（superpowers:verification-before-completion）**

启动 `./serve`，浏览器（或 playwright）打开 `http://127.0.0.1:8000`：
1. 点侧边栏"内容库"→ 列表渲染
2. 搜索框输入 → 结果过滤
3. 批量管理 → 勾选 → 删除按钮计数正确（不实际删除真实数据，取消确认弹窗）
4. 点卡片 → 进入工作台详情

- [ ] **Step 5: Commit 构建产物**

```bash
git add web/static
git commit -m "build: rebuild frontend bundle for LibraryPanel migration"
```
