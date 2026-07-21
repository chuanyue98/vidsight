import { describe, it, expect, beforeEach } from "vitest";
import { mount } from "@vue/test-utils";
import HomeScreen from "../HomeScreen.vue";

const ITEM = {
  id: "v1",
  title: "示例视频",
  platform: "bilibili",
  owner: "up主",
  duration: 125,
  created_at: "2026-01-01T00:00:00Z",
  images: [],
};

describe("HomeScreen", () => {
  it("shows the empty message when items is empty", () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    expect(wrapper.text()).toContain("暂无历史记录");
  });

  it("renders up to 3 recent cards and the total count label (not the loaded-batch length)", () => {
    const items = [ITEM, { ...ITEM, id: "v2" }, { ...ITEM, id: "v3" }, { ...ITEM, id: "v4" }];
    const wrapper = mount(HomeScreen, { props: { items, total: 42 } });
    expect(wrapper.findAll(".vs-recent-card")).toHaveLength(3);
    expect(wrapper.get("#recent-count-label").text()).toBe("共 42 条");
  });

  it("clicking a recent card emits open with the item id", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [ITEM], total: 1 } });
    await wrapper.get(".vs-recent-card").trigger("click");
    expect(wrapper.emitted("open")).toEqual([["v1"]]);
  });

  it("clicking a source chip fills the url input with that platform's domain", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper.get(".vs-srcchip").trigger("click");
    expect(wrapper.get("#home-url-input").element.value).toBe("https://www.bilibili.com/video/");
  });

  it("douyin chip prefills a douyin.com url, not tiktok.com", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const chip = wrapper.findAll(".vs-srcchip").find((c) => c.text() === "抖音");
    await chip.trigger("click");
    expect(wrapper.get("#home-url-input").element.value).toContain("douyin.com");
  });

  it("pressing Enter in the url input emits parse with the trimmed value", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const input = wrapper.get("#home-url-input");
    await input.setValue("  https://example.com/x  ");
    await input.trigger("keydown", { key: "Enter" });
    expect(wrapper.emitted("parse")).toEqual([["https://example.com/x"]]);
  });

  it("clicking the parse button emits parse", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper.get("#home-url-input").setValue("https://example.com/y");
    await wrapper.get("#btn-home-parse").trigger("click");
    expect(wrapper.emitted("parse")).toEqual([["https://example.com/y"]]);
  });

  it("extracts the url from pasted share text instead of rejecting it", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const shareText =
      "6.15 05/28 IIv:/ t@r.Rk :8pm 热门视频 https://v.douyin.com/4Xu6wTOnia4/ 复制此链接，打开Dou音搜索";
    await wrapper.get("#home-url-input").setValue(shareText);
    await wrapper.get("#btn-home-parse").trigger("click");
    expect(wrapper.emitted("parse")).toEqual([["https://v.douyin.com/4Xu6wTOnia4/"]]);
    expect(wrapper.text()).not.toContain("链接格式不正确");
  });

  it("strips trailing CJK punctuation attached to the extracted url", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper
      .get("#home-url-input")
      .setValue("推荐好物 https://v.douyin.com/4Xu6wTOnia4/。复制打开");
    await wrapper.get("#btn-home-parse").trigger("click");
    expect(wrapper.emitted("parse")).toEqual([["https://v.douyin.com/4Xu6wTOnia4/"]]);
  });

  it("dropping a file emits upload with the file", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const file = new File(["x"], "clip.mp4");
    await wrapper.get("#home-drop-zone").trigger("drop", { dataTransfer: { files: [file] } });
    expect(wrapper.emitted("upload")).toEqual([[file]]);
  });

  it("selecting a file via the hidden input emits upload with the file", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const file = new File(["x"], "clip.mp4");
    const input = wrapper.get("#local-file-input").element;
    Object.defineProperty(input, "files", { value: [file], configurable: true });
    await wrapper.get("#local-file-input").trigger("change");
    expect(wrapper.emitted("upload")).toEqual([[file]]);
  });
});

describe("HomeScreen AI toggle", () => {
  beforeEach(() => localStorage.clear());

  it("默认开启 AI 总结", () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    expect(wrapper.get("#home-ai-toggle").element.checked).toBe(true);
    expect(wrapper.text()).toContain("AI 总结：开");
  });

  it("localStorage 中 use_llm=false 时开关初始为关闭，并显示提示", () => {
    localStorage.setItem("use_llm", "false");
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    expect(wrapper.get("#home-ai-toggle").element.checked).toBe(false);
    expect(wrapper.get("#home-ai-toggle-hint").text()).toContain("本地算法生成");
  });

  it("点击开关立即切换并持久化到 localStorage", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper.get("#home-ai-toggle").setValue(false);
    expect(localStorage.getItem("use_llm")).toBe("false");
    expect(wrapper.text()).toContain("AI 总结：关");
    expect(wrapper.get("#home-ai-toggle-hint").exists()).toBe(true);
  });

  it("HomeScreen 在 App.vue 中因 v-show 常驻挂载：在设置页保存 use_llm=false 后，重新变为 active 时应刷新显示，而不是沿用挂载时的旧值", async () => {
    // 模拟初始挂载时 use_llm 未设置（默认开启），HomeScreen 处于 active 状态（首页）
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0, active: true } });
    expect(wrapper.get("#home-ai-toggle").element.checked).toBe(true);
    expect(wrapper.text()).toContain("AI 总结：开");

    // 模拟用户切到设置页并关闭 AI 总结开关（SettingsPanel 写入 localStorage），
    // 此时 HomeScreen 因 v-show 仍然挂载，其内部 ref 不会自动感知这次变化
    localStorage.setItem("use_llm", "false");

    // 模拟用户离开设置页、再次切回首页：App.vue 会把 active 从 false 切回 true
    await wrapper.setProps({ active: false });
    await wrapper.setProps({ active: true });

    // 断言：开关应重新从 localStorage 读取，反映真实持久化的值（关闭）
    expect(wrapper.get("#home-ai-toggle").element.checked).toBe(false);
    expect(wrapper.text()).toContain("AI 总结：关");
    expect(wrapper.get("#home-ai-toggle-hint").exists()).toBe(true);
  });
});

describe("HomeScreen playlist/collection mode", () => {
  it("点击解析列表时发出 resolve-list 事件，而不是自己拉取列表", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper.get("#mode-playlist-btn").trigger("click");
    await wrapper.get("#home-url-input-pl").setValue("https://www.zhihu.com/collection/123");
    await wrapper.get("#btn-home-parse-playlist").trigger("click");

    expect(wrapper.emitted("resolve-list")).toEqual([["https://www.zhihu.com/collection/123"]]);
    expect(wrapper.get("#home-url-input-pl").element.value).toBe("");
  });

  it("列表链接为空时报错，不发出事件", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper.get("#mode-playlist-btn").trigger("click");
    await wrapper.get("#btn-home-parse-playlist").trigger("click");

    expect(wrapper.emitted("resolve-list")).toBeUndefined();
    expect(wrapper.text()).toContain("请输入链接");
  });
});
