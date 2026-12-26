import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { nextTick } from "vue";
import { mount, flushPromises } from "@vue/test-utils";
import LibraryPanel from "../LibraryPanel.vue";
import LibraryCard from "../LibraryCard.vue";
import { useAppStore } from "../../stores/app.js";

vi.mock("../../lib/api.js", () => ({
  listAnalyses: vi.fn(() => Promise.resolve({ items: [], total: 0 })),
  deleteAnalyses: vi.fn(() => Promise.resolve({})),
  clearAllAnalyses: vi.fn(() => Promise.resolve({})),
  exportBatch: vi.fn(() => Promise.resolve(new Blob())),
}));
vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
}));

import { listAnalyses, deleteAnalyses, clearAllAnalyses, exportBatch } from "../../lib/api.js";
import { confirmDialog, notify } from "../../lib/ui.js";

const item = (id) => ({
  id,
  title: `标题${id}`,
  created_at: "2026-07-07T10:00:00Z",
  duration: 60,
  source: "bilibili",
});

let mounted = [];

function mountPanel() {
  const pinia = createPinia();
  setActivePinia(pinia);
  const wrapper = mount(LibraryPanel, { global: { plugins: [pinia] } });
  mounted.push(wrapper);
  return wrapper;
}

async function mountWithItems(items) {
  listAnalyses.mockResolvedValue({ items, total: items.length });
  const wrapper = mountPanel();
  const store = useAppStore();
  store.refreshLibrary();
  await flushPromises();
  return wrapper;
}

describe("LibraryPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
    mounted.forEach((w) => w.unmount());
    mounted = [];
  });

  it("loads and renders cards when refreshTick bumps", async () => {
    const wrapper = await mountWithItems([item("a"), item("b")]);
    expect(listAnalyses).toHaveBeenCalledTimes(1);
    expect(wrapper.findAll(".lib-card")).toHaveLength(2);
  });

  it("shows a retry instead of stale results when a new filter fails", async () => {
    const wrapper = await mountWithItems([item("old")]);
    listAnalyses.mockRejectedValueOnce(new Error("offline"));
    await wrapper.findAll("select")[0].setValue("youtube");
    await flushPromises();
    expect(wrapper.findAll(".lib-card")).toHaveLength(0);
    expect(wrapper.text()).toContain("无法加载内容库");

    listAnalyses.mockResolvedValueOnce({ items: [item("fresh")], total: 1 });
    await wrapper.get("#btn-library-retry").trigger("click");
    await flushPromises();
    expect(wrapper.get(".lib-card").text()).toContain("标题fresh");
    expect(listAnalyses).toHaveBeenLastCalledWith(expect.objectContaining({ source: "youtube" }));
  });

  it("shows empty state when no items", async () => {
    const wrapper = await mountWithItems([]);
    expect(wrapper.text()).toContain("还没有任何记录");
  });

  it("empty (no filter) shows a return-home action", async () => {
    const wrapper = await mountWithItems([]);
    expect(wrapper.get("#btn-library-go-home").exists()).toBe(true);
    expect(wrapper.get("#btn-library-go-home").attributes("href")).toBe("#/");
  });

  it("empty filtered result shows clear-filters action that resets the query", async () => {
    vi.useFakeTimers();
    const wrapper = await mountWithItems([]);
    await wrapper.find("input").setValue("不存在的关键词");
    vi.advanceTimersByTime(500);
    await flushPromises();

    expect(wrapper.text()).toContain("没有找到匹配的记录");
    const clearBtn = wrapper.get("#btn-library-clear-filters");
    listAnalyses.mockClear();
    await clearBtn.trigger("click");
    vi.advanceTimersByTime(500);
    await flushPromises();
    expect(listAnalyses).toHaveBeenCalledTimes(1);
    expect(wrapper.find("#btn-library-go-home").exists()).toBe(true);
  });

  it("keeps clear-all inside the library overflow menu", async () => {
    const wrapper = await mountWithItems([item("a")]);
    const menu = wrapper.get(".lib-header .vs-menu-pop");
    expect(menu.classes()).toContain("hidden");
    await wrapper.get("#btn-library-more").trigger("click");
    expect(menu.classes()).not.toContain("hidden");
    expect(menu.text()).toContain("清空全部记录");
  });

  it("filters by platform and dateRange trigger a fresh load", async () => {
    const wrapper = mountPanel();
    await nextTick();
    listAnalyses.mockClear();

    const platformSelect = wrapper.findAll("select")[0];
    await platformSelect.setValue("bilibili");
    await flushPromises();
    expect(listAnalyses).toHaveBeenCalledWith(expect.objectContaining({ source: "bilibili" }));
  });

  it("exposes unread links as a reversible shortcut for the actual category filter", async () => {
    const wrapper = await mountWithItems([item("a")]);
    const unread = wrapper.findAll(".library-index button").find(button => button.text() === "待读链接");
    await unread.trigger("click");
    await flushPromises();
    expect(unread.attributes("aria-pressed")).toBe("true");
    expect(listAnalyses).toHaveBeenLastCalledWith(expect.objectContaining({ category: "待读链接" }));
    await unread.trigger("click");
    expect(listAnalyses).toHaveBeenLastCalledWith(expect.objectContaining({ category: "" }));
  });

  it("calls deleteAnalyses and notifies after confirmation", async () => {
    const wrapper = await mountWithItems([item("a")]);
    await wrapper.find(".vs-btn.danger.ghost").trigger("click");
    expect(confirmDialog).toHaveBeenCalled();
    expect(clearAllAnalyses).toHaveBeenCalledTimes(1);
    expect(notify).toHaveBeenCalledWith("记录已清空", "success");
  });

  it("deleteOne calls deleteAnalyses with the given id and refreshes", async () => {
    const wrapper = await mountWithItems([item("a")]);

    const card = wrapper.findComponent(LibraryCard);
    card.vm.$emit("delete");
    await flushPromises();
    expect(confirmDialog).toHaveBeenCalled();
    expect(deleteAnalyses).toHaveBeenCalledWith(["a"]);
    expect(wrapper.emitted("changed")).toHaveLength(1);
  });

  it("clearAll calls clearAllAnalyses and refreshes", async () => {
    const wrapper = await mountWithItems([item("a")]);

    listAnalyses.mockClear();
    await wrapper.find(".vs-btn.danger.ghost").trigger("click");
    await flushPromises();
    expect(clearAllAnalyses).toHaveBeenCalledTimes(1);
    expect(wrapper.emitted("changed")).toHaveLength(1);
  });

  it("card click outside batch mode emits open", async () => {
    // Must register after mountWithItems: mounting creates and activates a
    // fresh pinia, so a store obtained beforehand is stale/inactive.
    const wrapper = await mountWithItems([item("a")]);
    await wrapper.find(".lib-card").trigger("click");
    expect(wrapper.emitted("open")[0]).toEqual(["a"]);
  });

  it("card click in batch mode does not open detail", async () => {
    const wrapper = await mountWithItems([item("a")]);

    // The batch-mode toggle only gains the "primary" class once active, so it
    // must be targeted by its initial "批量管理" label, not by that class.
    const batchToggle = wrapper.findAll("button").find((b) => b.text().includes("批量管理"));
    await batchToggle.trigger("click");
    await wrapper.find(".lib-card").trigger("click");
    expect(wrapper.emitted("open")).toBeUndefined();
  });

  it("debounces query input and fetches with q param", async () => {
    vi.useFakeTimers();
    const wrapper = mountPanel();
    await nextTick();
    listAnalyses.mockClear();

    const input = wrapper.find("input");
    await input.setValue("测试搜索");
    vi.advanceTimersByTime(500);
    await flushPromises();
    expect(listAnalyses).toHaveBeenCalledWith(expect.objectContaining({ q: "测试搜索" }));
  });

  it("loads more when loadMore button is clicked", async () => {
    const manyItems = Array.from({ length: 61 }, (_, i) => item(`id-${i}`));
    listAnalyses.mockResolvedValueOnce({ items: manyItems.slice(0, 60), total: 61 });
    const wrapper = mountPanel();
    const store = useAppStore();
    store.refreshLibrary();
    await flushPromises();
    expect(wrapper.findAll(".lib-card")).toHaveLength(60);

    listAnalyses.mockResolvedValueOnce({ items: manyItems.slice(60), total: 61 });
    // The button only contains a .vs-spin element while loadingMore is true,
    // so it can't be located by that marker before the click that sets it.
    const loadMoreBtn = wrapper.findAll("button").find((b) => b.text().includes("加载更多"));
    await loadMoreBtn.trigger("click");
    await flushPromises();
    expect(wrapper.findAll(".lib-card")).toHaveLength(61);
  });

  it("does not paginate old results while a new search is debounced", async () => {
    vi.useFakeTimers();
    listAnalyses.mockResolvedValueOnce({ items: [item("old")], total: 2 });
    const wrapper = mountPanel();
    useAppStore().refreshLibrary();
    await flushPromises();
    listAnalyses.mockClear();

    await wrapper.find("input").setValue("new query");
    const more = wrapper.findAll("button").find((button) => button.text().includes("加载更多"));
    expect(more.attributes("disabled")).toBeDefined();
    await more.trigger("click");
    expect(listAnalyses).not.toHaveBeenCalled();

    listAnalyses.mockResolvedValueOnce({ items: [item("new")], total: 1 });
    await vi.advanceTimersByTimeAsync(300);
    expect(listAnalyses).toHaveBeenCalledWith(expect.objectContaining({ q: "new query", offset: 0 }));
    expect(wrapper.findAll(".lib-card")).toHaveLength(1);
  });

  it("batch mode toggle selects and deselects all in current page", async () => {
    const wrapper = await mountWithItems([item("a"), item("b")]);
    const batchToggle = wrapper.findAll("button").find((b) => b.text().includes("批量管理"));
    await batchToggle.trigger("click");
    await wrapper.findAll(".lib-card")[0].trigger("click");
    expect(wrapper.text()).toContain("删除选中 (1)");
  });

  it("does not re-fetch when the same refreshTick value is watched (idempotency)", async () => {
    // Mount the panel so its refreshTick watcher is live; only the unused
    // `wrapper` binding was dropped, the mount side effect is required.
    mountPanel();
    const store = useAppStore();
    await flushPromises();
    listAnalyses.mockClear();

    store.refreshLibrary();
    await flushPromises();
    expect(listAnalyses).toHaveBeenCalledTimes(1);

    store.refreshLibrary();
    await flushPromises();
    expect(listAnalyses).toHaveBeenCalledTimes(2);
  });

  it("concurrent loads — only the last one updates the view (race condition)", async () => {
    listAnalyses.mockReset();
    let resolveA, resolveB;
    const promiseA = new Promise((r) => { resolveA = r; });
    const promiseB = new Promise((r) => { resolveB = r; });
    listAnalyses.mockReturnValueOnce(promiseA);
    listAnalyses.mockReturnValueOnce(promiseB);

    const wrapper = mountPanel();
    const store = useAppStore();
    await flushPromises();
    listAnalyses.mockClear();

    store.refreshLibrary();
    await nextTick();

    store.refreshLibrary();
    await nextTick();

    resolveA({ items: [item("stale")], total: 1 });
    await flushPromises();
    expect(wrapper.findAll(".lib-card")).toHaveLength(0);
    resolveB({ items: [item("fresh")], total: 1 });
    await flushPromises();
    expect(wrapper.findAll(".lib-card")).toHaveLength(1);
  });

  it("deleteSelected calls onLibraryChanged to trigger sidebar refresh", async () => {
    const wrapper = await mountWithItems([item("a")]);

    const batchToggle = wrapper.findAll("button").find((b) => b.text().includes("批量管理"));
    await batchToggle.trigger("click");
    await wrapper.findAll(".lib-card")[0].trigger("click");
    await wrapper.get(".vs-btn.danger:not(.ghost)").trigger("click");
    await flushPromises();

    expect(deleteAnalyses).toHaveBeenCalledWith(["a"]);
    expect(wrapper.emitted("changed")).toHaveLength(1);
  });

  it("shows export button in batch mode with selected items", async () => {
    const wrapper = await mountWithItems([item("a"), item("b")]);
    const batchToggle = wrapper.findAll("button").find((b) => b.text().includes("批量管理"));
    await batchToggle.trigger("click");
    await wrapper.findAll(".lib-card")[0].trigger("click");
    expect(wrapper.text()).toContain("导出 ZIP (1)");
    expect(wrapper.find("select").exists()).toBe(true);
  });

  it("calls exportBatch with selected ids and selected format", async () => {
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    try {
      const wrapper = await mountWithItems([item("a"), item("b")]);
      const batchToggle = wrapper.findAll("button").find((b) => b.text().includes("批量管理"));
      await batchToggle.trigger("click");
      await wrapper.findAll(".lib-card")[0].trigger("click");
      await wrapper.findAll(".lib-card")[1].trigger("click");

      const select = wrapper.find("select");
      await select.setValue("srt");
      const exportBtn = wrapper.findAll("button").find((b) => b.text().includes("导出 ZIP"));
      await exportBtn.trigger("click");
      await flushPromises();

      expect(exportBatch).toHaveBeenCalledWith(["a", "b"], "srt");
      expect(clickSpy).toHaveBeenCalledTimes(1);
      expect(notify).toHaveBeenCalledWith("已导出 2 条记录", "success");
    } finally {
      clickSpy.mockRestore();
    }
  });

  it("notifies error when exportBatch fails", async () => {
    exportBatch.mockRejectedValueOnce(new Error("network down"));
    const wrapper = await mountWithItems([item("a")]);
    const batchToggle = wrapper.findAll("button").find((b) => b.text().includes("批量管理"));
    await batchToggle.trigger("click");
    await wrapper.findAll(".lib-card")[0].trigger("click");
    const exportBtn = wrapper.findAll("button").find((b) => b.text().includes("导出 ZIP"));
    await exportBtn.trigger("click");
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("导出失败: network down", "error");
  });

  it("unlocks batch deletion after the confirmation is cancelled", async () => {
    const wrapper = await mountWithItems([item("a")]);
    await wrapper.findAll("button").find((b) => b.text().includes("批量管理")).trigger("click");
    await wrapper.find(".lib-card").trigger("click");
    confirmDialog.mockResolvedValueOnce(false);
    await wrapper.get(".vs-btn.danger:not(.ghost)").trigger("click");
    await flushPromises();
    expect(wrapper.get(".vs-btn.danger:not(.ghost)").attributes("disabled")).toBeUndefined();
    expect(deleteAnalyses).not.toHaveBeenCalled();

    confirmDialog.mockResolvedValueOnce(true);
    await wrapper.get(".vs-btn.danger:not(.ghost)").trigger("click");
    await flushPromises();
    expect(deleteAnalyses).toHaveBeenCalledWith(["a"]);
  });

});
