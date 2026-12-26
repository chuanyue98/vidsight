import { describe, it, expect, vi, beforeEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { mount } from "@vue/test-utils";
import HomeScreen from "../HomeScreen.vue";
import { useAppStore } from "../../stores/app.js";

beforeEach(() => {
  localStorage.clear();
  setActivePinia(createPinia());
});

describe("HomeScreen store reactivity", () => {
  it("hides config warning banner when hasEnvApiKey is true or configVersion increments after saving API key", async () => {
    const store = useAppStore();
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    expect(wrapper.find(".vs-config-banner").exists()).toBe(true);

    store.hasEnvApiKey = true;
    await wrapper.vm.$nextTick();
    expect(wrapper.find(".vs-config-banner").exists()).toBe(false);

    store.hasEnvApiKey = false;
    await wrapper.vm.$nextTick();
    expect(wrapper.find(".vs-config-banner").exists()).toBe(true);

    localStorage.setItem(
      "vidsight_providers",
      JSON.stringify([{ id: "p1", name: "Default", api_key: "sk-live" }]),
    );
    localStorage.setItem("vidsight_active_provider", "p1");
    store.configVersion += 1;
    await wrapper.vm.$nextTick();
    expect(wrapper.find(".vs-config-banner").exists()).toBe(false);
  });
});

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

  it("查看全部按钮在存在记录时显示，点击发出 browse-library", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [ITEM], total: 1 } });
    await wrapper.get("#btn-recent-view-all").trigger("click");
    expect(wrapper.emitted("browse-library")).toEqual([[]]);
  });

  it("没有记录时不显示查看全部按钮", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    expect(wrapper.find("#btn-recent-view-all").exists()).toBe(false);
  });

  it("clicking a source chip opens the platform's site in a new tab without populating the URL input", async () => {
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null);
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    try {
      await wrapper.get(".vs-srcchip").trigger("click");
      expect(openSpy).toHaveBeenCalledWith("https://www.bilibili.com/", "_blank", "noopener,noreferrer");
      expect(wrapper.get("#home-url-input").element.value).toBe("");
    } finally {
      openSpy.mockRestore();
    }
  });

  it("douyin chip opens douyin.com (not tiktok.com) in a new tab", async () => {
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null);
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    try {
      const chip = wrapper.findAll(".vs-srcchip").find((c) => c.text() === "抖音");
      await chip.trigger("click");
      expect(openSpy).toHaveBeenCalledWith("https://www.douyin.com/", "_blank", "noopener,noreferrer");
      expect(wrapper.get("#home-url-input").element.value).toBe("");
    } finally {
      openSpy.mockRestore();
    }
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

  it("配置 banner 可关闭，关闭后不再显示", async () => {
    localStorage.clear();
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    expect(wrapper.find("#home-config-banner").exists()).toBe(true);
    await wrapper.get("#btn-config-banner-close").trigger("click");
    expect(wrapper.find("#home-config-banner").exists()).toBe(false);
    localStorage.clear();
  });
});

describe("HomeScreen auto-detection of collection links", () => {
  it("单条模式粘贴抖音用户主页链接时自动发出 resolve-list，无需手动切模式", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const url = "https://www.douyin.com/user/MS4wLjABAAAAabc";
    await wrapper.get("#home-url-input").setValue(url);
    await wrapper.get("#btn-home-parse").trigger("click");

    expect(wrapper.emitted("resolve-list")).toEqual([[url]]);
    expect(wrapper.emitted("parse")).toBeUndefined();
  });

  it("单条模式按回车粘贴知乎收藏夹链接时同样自动发出 resolve-list", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const url = "https://www.zhihu.com/collection/123456";
    await wrapper.get("#home-url-input").setValue(url);
    await wrapper.get("#home-url-input").trigger("keydown", { key: "Enter" });

    expect(wrapper.emitted("resolve-list")).toEqual([[url]]);
    expect(wrapper.emitted("parse")).toBeUndefined();
  });

  it("粘贴小红书用户主页链接时自动发出 resolve-list", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const url = "https://www.xiaohongshu.com/user/profile/68935df100000000280349f4";
    await wrapper.get("#home-url-input").setValue(url);
    await wrapper.get("#btn-home-parse").trigger("click");

    expect(wrapper.emitted("resolve-list")).toEqual([[url]]);
    expect(wrapper.emitted("parse")).toBeUndefined();
  });

  it("小红书笔记链接仍走单条解析", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const url = "https://www.xiaohongshu.com/explore/6512abcdef0123";
    await wrapper.get("#home-url-input").setValue(url);
    await wrapper.get("#btn-home-parse").trigger("click");

    expect(wrapper.emitted("parse")).toEqual([[url]]);
    expect(wrapper.emitted("resolve-list")).toBeUndefined();
  });

  it("从主页复制的小红书笔记链接（/user/profile/uid/nid）走单条解析而非列表", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const url = "https://www.xiaohongshu.com/user/profile/6959e9a3000000000300d3d9/6a7b08d400000000280091d8?xsec_token=abc";
    await wrapper.get("#home-url-input").setValue(url);
    await wrapper.get("#btn-home-parse").trigger("click");

    expect(wrapper.emitted("parse")).toEqual([[url]]);
    expect(wrapper.emitted("resolve-list")).toBeUndefined();
  });

  it("shows what will happen before sending a YouTube playlist or feed", async () => {
    const wrapper = mount(HomeScreen);
    const input = wrapper.get("#home-url-input");
    const playlist = "https://www.youtube.com/playlist?list=PLabc";
    await input.setValue(playlist);
    expect(wrapper.get("#home-link-intent").text()).toContain("YouTube列表");
    expect(wrapper.get("#btn-home-parse").text()).toContain("查看列表");
    expect(wrapper.emitted("resolve-list")).toBeUndefined();
    await wrapper.get("#btn-home-parse").trigger("click");
    await input.setValue("feed://example.org/channel");
    await wrapper.get("#btn-home-parse").trigger("click");
    expect(wrapper.emitted("resolve-list")).toEqual([[playlist], ["feed://example.org/channel"]]);
    expect(wrapper.emitted("parse")).toBeUndefined();
  });

  it("普通视频链接仍走单条解析", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const url = "https://www.bilibili.com/video/BV1xx411c7mD";
    await wrapper.get("#home-url-input").setValue(url);
    await wrapper.get("#btn-home-parse").trigger("click");

    expect(wrapper.emitted("parse")).toEqual([[url]]);
    expect(wrapper.emitted("resolve-list")).toBeUndefined();
  });
});

