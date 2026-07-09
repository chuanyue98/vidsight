import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { nextTick } from "vue";
import { mount, flushPromises } from "@vue/test-utils";
import LibraryPanel from "../LibraryPanel.vue";
import LibraryCard from "../LibraryCard.vue";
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

// 组件 watch 的是模块级 libraryBridge 单例；不卸载会把 watcher 泄漏给后续
// 用例（旧组件也响应 refreshTick），所以统一登记、afterEach 卸载。
let mounted = [];

function mountPanel() {
  const wrapper = mount(LibraryPanel);
  mounted.push(wrapper);
  return wrapper;
}

async function mountWithItems(items) {
  listAnalyses.mockResolvedValue({ items, total: items.length });
  const wrapper = mountPanel();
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
    mounted.forEach((w) => w.unmount());
    mounted = [];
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
    expect(wrapper.text()).toContain("还没有任何记录");
    expect(wrapper.findAll(".lib-card")).toHaveLength(0);
  });

  it("does not show any empty-state message before the library has ever loaded", async () => {
    const wrapper = mountPanel();
    await nextTick();
    expect(wrapper.text()).not.toContain("没有找到匹配的记录");
    expect(wrapper.text()).not.toContain("还没有任何记录");
  });

  it("shows a first-parse invitation when the library has zero records and no filters are active", async () => {
    const wrapper = await mountWithItems([]);
    expect(wrapper.text()).toContain("还没有任何记录");
  });

  it("shows a no-match message when filters produce zero results but the library isn't empty", async () => {
    listAnalyses.mockResolvedValue({ items: [], total: 0 });
    const wrapper = mountPanel();
    libraryBridge.refreshTick++;
    await flushPromises();
    vi.useFakeTimers();
    await wrapper.find(".lib-search-wrapper input").setValue("nonexistent");
    vi.advanceTimersByTime(350);
    vi.useRealTimers();
    await flushPromises();
    expect(wrapper.text()).toContain("没有找到匹配的记录");
  });

  it("shows error notify when listAnalyses rejects", async () => {
    listAnalyses.mockRejectedValueOnce(new Error("boom"));
    mountPanel();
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

  it("a stale loadMore() response does not corrupt items after an intervening filter-change load()", async () => {
    listAnalyses.mockResolvedValueOnce({ items: [item("a"), item("b")], total: 5 });
    const wrapper = mountPanel();
    libraryBridge.refreshTick++;
    await flushPromises();

    let resolveLoadMore;
    listAnalyses.mockImplementationOnce(() => new Promise((resolve) => { resolveLoadMore = resolve; }));
    const moreBtn = wrapper.findAll("button").find((b) => b.text().includes("加载更多"));
    await moreBtn.trigger("click"); // loadMore() now in flight, unresolved

    // A filter change fires and resolves before the in-flight loadMore().
    listAnalyses.mockResolvedValueOnce({ items: [item("x")], total: 1 });
    await wrapper.find("select.lib-select").setValue("douyin");
    await flushPromises();
    expect(wrapper.findAll(".lib-card")).toHaveLength(1);

    // The stale loadMore() now resolves late — it must be discarded, not appended.
    resolveLoadMore({ items: [item("c"), item("d")], total: 5 });
    await flushPromises();

    expect(wrapper.findAll(".lib-card")).toHaveLength(1);
    expect(wrapper.findAll(".lib-card").at(0).text()).toContain(item("x").title);
  });

  it("filter change clears selectedIds so previously-selected, now-invisible items can't be deleted", async () => {
    const wrapper = await mountWithItems([item("a"), item("b")]);
    await wrapper.find("button.vs-btn").trigger("click"); // 批量管理
    await wrapper.findAll("input.lib-item-check")[0].trigger("click"); // select "a"
    expect(wrapper.findAll("button").find((b) => b.text().includes("删除选中"))).toBeDefined();

    listAnalyses.mockResolvedValueOnce({ items: [item("x")], total: 1 });
    await wrapper.find("select.lib-select").setValue("douyin");
    await flushPromises();

    expect(wrapper.findAll("button").find((b) => b.text().includes("删除选中"))).toBeUndefined();
  });

  it("an earlier-resolving stale load() does not prematurely clear the loading indicator while a newer load() is still in flight", async () => {
    let resolveFirst;
    listAnalyses.mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }));
    const wrapper = mountPanel();
    libraryBridge.refreshTick++; // load() call A, in flight
    await flushPromises();

    let resolveSecond;
    listAnalyses.mockImplementationOnce(() => new Promise((resolve) => { resolveSecond = resolve; }));
    libraryBridge.refreshTick++; // load() call B, supersedes A, also in flight
    await flushPromises();

    // A (stale) resolves first — the spinner must still show, since B is
    // the authoritative in-flight request and hasn't resolved yet.
    resolveFirst({ items: [item("a")], total: 1 });
    await flushPromises();
    expect(wrapper.find(".vs-spin").exists()).toBe(true);

    // B resolves — now loading clears and B's data applies (not A's).
    resolveSecond({ items: [item("b")], total: 1 });
    await flushPromises();
    expect(wrapper.find(".vs-spin").exists()).toBe(false);
    expect(wrapper.findAll(".lib-card")).toHaveLength(1);
    expect(wrapper.findAll(".lib-card").at(0).text()).toContain(item("b").title);
  });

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

  it("clicking a keyword tag on a card sets it as the search query", async () => {
    const wrapper = await mountWithItems([{ ...item("v1"), keywords: ["AI知识库"] }]);
    await wrapper.findComponent(LibraryCard).vm.$emit("filter-keyword", "AI知识库");
    await nextTick();
    expect(wrapper.find(".lib-search-wrapper input").element.value).toBe("AI知识库");
  });

  it("deleting a single card confirms, calls deleteAnalyses with one id, and reloads", async () => {
    const wrapper = await mountWithItems([item("v1"), item("v2")]);
    listAnalyses.mockResolvedValue({ items: [item("v2")], total: 1 });
    await wrapper.findAllComponents(LibraryCard).at(0).vm.$emit("delete", "v1");
    await flushPromises();
    expect(confirmDialog).toHaveBeenCalled();
    expect(deleteAnalyses).toHaveBeenCalledWith(["v1"]);
    expect(libraryBridge.onLibraryChanged).toHaveBeenCalled();
  });

  it("does not delete when the confirm dialog is cancelled", async () => {
    confirmDialog.mockResolvedValueOnce(false);
    const wrapper = await mountWithItems([item("v1")]);
    await wrapper.findComponent(LibraryCard).vm.$emit("delete", "v1");
    await flushPromises();
    expect(deleteAnalyses).not.toHaveBeenCalled();
  });
});
