import { describe, it, expect, beforeEach, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import CollectionPanel from "../CollectionPanel.vue";
import { resolvePlaylist } from "../../lib/api.js";

vi.mock("../../lib/api.js", () => ({
  resolvePlaylist: vi.fn(),
}));
vi.mock("../../lib/ui.js", async () => {
  // 保留真实的 vLazyImg 等指令实现（jsdom 下回退为立即设置 src），
  // 只把 notify 换成 mock 以便断言提示行为。
  const actual = await vi.importActual("../../lib/ui.js");
  return { ...actual, notify: vi.fn() };
});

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
    expect(wrapper.findAll(".lib-card")).toHaveLength(3);
    expect(wrapper.text()).toContain("共 3 条");
  });

  it("默认不勾选任何条目，需用户自行选择后再解析", async () => {
    const wrapper = await mountResolved();
    const rows = wrapper.findAll(".lib-card");
    expect(rows[0].find("input[type=checkbox]").element.checked).toBe(false);
    expect(rows[1].find("input[type=checkbox]").element.checked).toBe(false);
    expect(rows[2].find("input[type=checkbox]").element.checked).toBe(false);
    expect(rows[2].text()).toContain("已在库中");
    // 计数与操作收敛在头部行，底部不再有重复的提示条
    expect(wrapper.text()).toContain("已选 0");
    expect(wrapper.text()).not.toContain("请先勾选要解析的内容");
    expect(wrapper.get("#btn-collection-batch-parse").text()).toContain("0");
    expect(wrapper.get("#btn-collection-batch-parse").attributes("disabled")).toBeDefined();
  });

  it("搜索框按标题过滤，且全选/取消全选只作用于当前过滤出的条目", async () => {
    const wrapper = await mountResolved();
    await wrapper.get("input[placeholder='搜索标题...']").setValue("作文");
    expect(wrapper.findAll(".lib-card")).toHaveLength(1);

    // 过滤出的这一条默认未选中；点“全选”只选中过滤出的这一条，
    // 不影响被过滤掉的第一条；再点一次则全部取消。
    expect(wrapper.text()).toContain("全选");
    await wrapper.findAll(".lib-header button").at(1).trigger("click");
    expect(wrapper.get("#btn-collection-batch-parse").text()).toContain("1");
    expect(wrapper.text()).toContain("取消全选");
    await wrapper.findAll(".lib-header button").at(1).trigger("click");
    expect(wrapper.get("#btn-collection-batch-parse").text()).toContain("0");
  });

  it("点击条目可以手动切换勾选状态", async () => {
    const wrapper = await mountResolved();
    const thirdRow = wrapper.findAll(".lib-card")[2];
    await thirdRow.trigger("click");
    expect(thirdRow.find("input[type=checkbox]").element.checked).toBe(true);
    expect(wrapper.get("#btn-collection-batch-parse").text()).toContain("1");
  });

  it("直接点击复选框本身也能切换勾选状态（而不只是点这一行的其它地方）", async () => {
    const wrapper = await mountResolved();
    const firstRow = wrapper.findAll(".lib-card")[0];
    expect(firstRow.find("input[type=checkbox]").element.checked).toBe(false);

    await firstRow.find("input[type=checkbox]").trigger("click");
    expect(firstRow.find("input[type=checkbox]").element.checked).toBe(true);
    expect(wrapper.get("#btn-collection-batch-parse").text()).toContain("1");
  });

  it("点击批量解析时发出选中的 URL 列表", async () => {
    const wrapper = await mountResolved();
    // 先手动勾选第一条和第三条（在库中也可勾选）
    await wrapper.findAll(".lib-card")[0].trigger("click");
    await wrapper.findAll(".lib-card")[2].trigger("click");
    await wrapper.get("#btn-collection-batch-parse").trigger("click");
    expect(wrapper.emitted("parse-batch")).toEqual([[[ITEMS[0].url, ITEMS[2].url]]]);
  });

  it("条目带网络封面 URL 时渲染封面图；无封面或加载失败回退到平台占位", async () => {
    const items = [
      { ...ITEMS[0], thumbnail: "https://example.com/cover.jpg" },
      ITEMS[1],
    ];
    resolvePlaylist.mockResolvedValue({ items, platform: "zhihu" });
    const wrapper = mount(CollectionPanel, { props: { url: "https://www.zhihu.com/collection/123" } });
    await flushPromises();

    const imgs = wrapper.findAll("img.pick-thumb-img");
    expect(imgs).toHaveLength(1);
    expect(imgs[0].attributes("src")).toBe("https://example.com/cover.jpg");
    expect(wrapper.findAll(".lib-thumb-placeholder")).toHaveLength(1);

    // 封面加载失败 → 该卡回退到平台占位
    await imgs[0].trigger("error");
    expect(wrapper.findAll("img.pick-thumb-img")).toHaveLength(0);
    expect(wrapper.findAll(".lib-thumb-placeholder")).toHaveLength(2);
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

  it("retries the same list after a transient error without importing a record", async () => {
    resolvePlaylist.mockRejectedValueOnce(new Error("超时")).mockResolvedValueOnce({ items: ITEMS, platform: "zhihu" });
    const url = "https://www.zhihu.com/collection/999";
    const wrapper = mount(CollectionPanel, { props: { url } });
    await flushPromises();
    await wrapper.get(".collection-recovery .primary").trigger("click");
    await flushPromises();
    expect(resolvePlaylist.mock.calls).toEqual([[url], [url]]);
    expect(wrapper.findAll(".lib-card")).toHaveLength(ITEMS.length);
    expect(wrapper.get("#btn-collection-batch-parse").element.disabled).toBe(true);
    expect(wrapper.emitted("parse-batch")).toBeUndefined();
  });

  it("url 变化时重新解析", async () => {
    const wrapper = await mountResolved();
    resolvePlaylist.mockResolvedValue({ items: [ITEMS[0]], platform: "zhihu" });
    await wrapper.setProps({ url: "https://www.zhihu.com/collection/456" });
    await flushPromises();
    expect(resolvePlaylist).toHaveBeenCalledWith("https://www.zhihu.com/collection/456");
    expect(wrapper.findAll(".lib-card")).toHaveLength(1);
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
    expect(wrapper.findAll(".lib-card")).toHaveLength(1);
    // now let the stale first request resolve with 3 items
    resolveFirst({ items: ITEMS, platform: "zhihu" });
    await flushPromises();
    // stale result must be ignored; UI still shows 1 item
    expect(wrapper.findAll(".lib-card")).toHaveLength(1);
  });

  it("ignores stale resolve errors while the newer request is loading", async () => {
    let rejectOld;
    let resolveNew;
    resolvePlaylist.mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectOld = reject; }));
    resolvePlaylist.mockImplementationOnce(() => new Promise((resolve) => { resolveNew = resolve; }));
    const wrapper = mount(CollectionPanel, { props: { url: "https://www.zhihu.com/collection/old" } });
    await wrapper.setProps({ url: "https://www.zhihu.com/collection/new" });
    rejectOld(new Error("old request failed"));
    await flushPromises();
    expect(wrapper.text()).toContain("正在解析列表");
    expect(wrapper.text()).not.toContain("old request failed");
    resolveNew({ items: ITEMS, platform: "zhihu" });
    await flushPromises();
    expect(wrapper.findAll(".lib-card")).toHaveLength(3);
    wrapper.unmount();
  });

});
