import { describe, it, expect, beforeEach, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import CollectionPanel from "../CollectionPanel.vue";
import { resolvePlaylist } from "../../lib/api.js";

vi.mock("../../lib/api.js", () => ({
  resolvePlaylist: vi.fn(),
}));
vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
}));

const ITEMS = [
  { title: "如何装备一个学术型的 iPad？", url: "https://www.zhihu.com/question/1/answer/1", duration: null, thumbnail: null, platform: "zhihu", external_id: "1", in_library: false },
  { title: "有哪些惊艳的作文开头？", url: "https://www.zhihu.com/question/2/answer/2", duration: null, thumbnail: null, platform: "zhihu", external_id: "2", in_library: false },
  { title: "中国义务教育阶段的失败之处", url: "https://www.zhihu.com/question/3/answer/3", duration: null, thumbnail: null, platform: "zhihu", external_id: "3", in_library: true },
];

async function mountResolved(items = ITEMS) {
  resolvePlaylist.mockResolvedValue({ items, platform: "zhihu" });
  const wrapper = mount(CollectionPanel, { props: { url: "https://www.zhihu.com/collection/123" } });
  await flushPromises();
  return wrapper;
}

describe("CollectionPanel", () => {
  beforeEach(() => {
    resolvePlaylist.mockReset();
  });

  it("挂载时用 url 调用 resolvePlaylist 并展示条目", async () => {
    const wrapper = await mountResolved();
    expect(resolvePlaylist).toHaveBeenCalledWith("https://www.zhihu.com/collection/123");
    expect(wrapper.findAll(".vs-playlist-item")).toHaveLength(3);
    expect(wrapper.text()).toContain("共 3 条");
  });

  it("默认全选，但已在库中的条目默认不选", async () => {
    const wrapper = await mountResolved();
    const rows = wrapper.findAll(".vs-playlist-item");
    expect(rows[0].find("input[type=checkbox]").element.checked).toBe(true);
    expect(rows[1].find("input[type=checkbox]").element.checked).toBe(true);
    expect(rows[2].find("input[type=checkbox]").element.checked).toBe(false);
    expect(rows[2].text()).toContain("已在库中");
    expect(wrapper.get("#btn-collection-batch-parse").text()).toContain("2");
  });

  it("搜索框按标题过滤，且全选/取消全选只作用于当前过滤出的条目", async () => {
    const wrapper = await mountResolved();
    await wrapper.get("input[placeholder='搜索标题...']").setValue("作文");
    expect(wrapper.findAll(".vs-playlist-item")).toHaveLength(1);

    // 过滤出的这一条默认已选中，按钮应显示"取消全选"；点击后只应取消这一条，
    // 不影响被过滤掉、但原本也是选中状态的第一条。
    expect(wrapper.text()).toContain("取消全选");
    await wrapper.findAll(".lib-header button").at(1).trigger("click");
    expect(wrapper.get("#btn-collection-batch-parse").text()).toContain("1");
  });

  it("点击条目可以手动切换勾选状态", async () => {
    const wrapper = await mountResolved();
    const thirdRow = wrapper.findAll(".vs-playlist-item")[2];
    await thirdRow.trigger("click");
    expect(thirdRow.find("input[type=checkbox]").element.checked).toBe(true);
    expect(wrapper.get("#btn-collection-batch-parse").text()).toContain("3");
  });

  it("直接点击复选框本身也能切换勾选状态（而不只是点这一行的其它地方）", async () => {
    const wrapper = await mountResolved();
    const firstRow = wrapper.findAll(".vs-playlist-item")[0];
    expect(firstRow.find("input[type=checkbox]").element.checked).toBe(true);

    await firstRow.find("input[type=checkbox]").trigger("click");
    expect(firstRow.find("input[type=checkbox]").element.checked).toBe(false);
    expect(wrapper.get("#btn-collection-batch-parse").text()).toContain("1");
  });

  it("点击批量解析时发出选中的 URL 列表", async () => {
    const wrapper = await mountResolved();
    await wrapper.get("#btn-collection-batch-parse").trigger("click");
    expect(wrapper.emitted("parse-batch")).toEqual([[[ITEMS[0].url, ITEMS[1].url]]]);
  });

  it("点击返回时发出 back 事件", async () => {
    const wrapper = await mountResolved();
    await wrapper.get(".lib-header button").trigger("click");
    expect(wrapper.emitted("back")).toBeTruthy();
  });

  it("解析失败时展示错误信息和返回按钮", async () => {
    resolvePlaylist.mockRejectedValue(new Error("抓取知乎页面失败: HTTP 403"));
    const wrapper = mount(CollectionPanel, { props: { url: "https://www.zhihu.com/collection/999" } });
    await flushPromises();
    expect(wrapper.text()).toContain("抓取知乎页面失败: HTTP 403");
    expect(wrapper.emitted("back")).toBeUndefined();
    await wrapper.get(".vs-btn").trigger("click");
    expect(wrapper.emitted("back")).toBeTruthy();
  });

  it("url 变化时重新解析", async () => {
    const wrapper = await mountResolved();
    resolvePlaylist.mockResolvedValue({ items: [ITEMS[0]], platform: "zhihu" });
    await wrapper.setProps({ url: "https://www.zhihu.com/collection/456" });
    await flushPromises();
    expect(resolvePlaylist).toHaveBeenCalledWith("https://www.zhihu.com/collection/456");
    expect(wrapper.findAll(".vs-playlist-item")).toHaveLength(1);
  });

  it("ignores a stale resolve when url changes mid-flight (race guard)", async () => {
    // First url resolves slowly with 3 items; a faster second url with 1 item
    // must supersede it and the stale 3-item result must be discarded.
    let resolveFirst;
    const firstPromise = new Promise((r) => { resolveFirst = r; });
    resolvePlaylist.mockImplementation((url) => {
      if (url.includes("/123")) return firstPromise;
      return Promise.resolve({ items: [ITEMS[0]], platform: "zhihu" });
    });
    const wrapper = mount(CollectionPanel, { props: { url: "https://www.zhihu.com/collection/123" } });
    await flushPromises();
    // switch url before the first request finishes
    await wrapper.setProps({ url: "https://www.zhihu.com/collection/456" });
    await flushPromises();
    // the second url returned 1 item -> UI shows 1, not waiting for first
    expect(wrapper.findAll(".vs-playlist-item")).toHaveLength(1);
    // now let the stale first request resolve with 3 items
    resolveFirst({ items: ITEMS, platform: "zhihu" });
    await flushPromises();
    // stale result must be ignored; UI still shows 1 item
    expect(wrapper.findAll(".vs-playlist-item")).toHaveLength(1);
  });
});
