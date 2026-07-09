import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import WorkbenchPanel from "../WorkbenchPanel.vue";
import { readingBridge } from "../../lib/readingBridge.js";

vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  copyToClipboard: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
}));
vi.mock("../../lib/api.js", () => ({
  syncAnalysis: vi.fn(),
  getAnalysisConfig: vi.fn(() => ({
    notion_api_key: "", notion_parent_id: "", obsidian_vault_path: "",
    feishu_app_id: "", feishu_app_secret: "", feishu_folder_token: "",
  })),
  proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
  deleteAnalyses: vi.fn(() => Promise.resolve({})),
}));

import { notify, copyToClipboard, confirmDialog } from "../../lib/ui.js";
import { syncAnalysis, getAnalysisConfig, proofreadSubtitles, deleteAnalyses } from "../../lib/api.js";

const VIDEO_BASE = {
  id: "v1",
  title: "示例标题",
  owner: "up主",
  source: "uploader",
  platform: "bilibili",
  duration: 125,
  embed_url: "https://player.bilibili.com/x.html",
};

const SUMMARY_BASE = {
  overview: "这是摘要内容",
  chapter_outline: [{ timestamp: "00:10", title: "开场", summary: "介绍" }],
  key_points: ["[00:05] 第一个亮点", "没有时间戳的亮点"],
  keywords: ["标签一", "标签二"],
  action_items: ["行动项一"],
  created_at: "2026-01-01T00:00:00Z",
};

function makeData(overrides = {}) {
  return {
    video: { ...VIDEO_BASE, ...(overrides.video || {}) },
    summary: { ...SUMMARY_BASE, ...(overrides.summary || {}) },
    transcript: "transcript" in overrides ? overrides.transcript : { lines: [], line_count: 10 },
    archive: overrides.archive ?? null,
    procTime: overrides.procTime ?? "3.2",
  };
}

let mounted = [];
function mountPanel(props) {
  const wrapper = mount(WorkbenchPanel, { props, attachTo: document.body });
  mounted.push(wrapper);
  return wrapper;
}

describe("WorkbenchPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getAnalysisConfig.mockReturnValue({
      notion_api_key: "", notion_parent_id: "", obsidian_vault_path: "",
      feishu_app_id: "", feishu_app_secret: "", feishu_folder_token: "",
    });
    Element.prototype.scrollIntoView = vi.fn();
    readingBridge.seekTo = null;
    window.open = vi.fn();
  });

  afterEach(() => {
    mounted.forEach((w) => w.unmount());
    mounted = [];
  });

  it("shows placeholder title/duration when data is null", () => {
    const wrapper = mountPanel({ videoId: null, data: null });
    expect(wrapper.get("#wb-title").text()).toBe("未命名视频");
    expect(wrapper.get("#wb-duration").text()).toBe("0:00");
  });

  it("renders video fields and defaults to the summary tab", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    expect(wrapper.get("#wb-title").text()).toBe("示例标题");
    expect(wrapper.get("#wb-author").text()).toBe("up主");
    expect(wrapper.get(".vs-tab.active").text()).toContain("全文总结");
    expect(wrapper.get("#wb-overview").text()).toBe("这是摘要内容");
  });

  it("switching tabs updates the active tab and toggles summary/reading columns", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get('[data-tab="reading"]').trigger("click");
    expect(wrapper.get('[data-tab="reading"]').classes()).toContain("active");
    expect(wrapper.get("#wb-summary-col").isVisible()).toBe(false);
    expect(wrapper.get("#wb-reading-col").isVisible()).toBe(true);
  });

  it("clicking the chapter tab scrolls the chapters list into view", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get('[data-tab="chapter"]').trigger("click");
    await flushPromises();
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
  });

  it("document mode hides the player wrap and duration, and labels the chapter list 目录", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ video: { content_type: "article" } }),
    });
    expect(wrapper.get("#wb-player-wrap").isVisible()).toBe(false);
    expect(wrapper.get("#wb-duration-wrap").isVisible()).toBe(false);
    expect(wrapper.get("#wb-chap-label").text()).toBe("目录");
  });

  it("renders a local <video> for archived files", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ archive: { files: [{ type: "video", path: "/archive/v1.mp4" }] } }),
    });
    expect(wrapper.get("#local-video").attributes("src")).toBe("/archive/v1.mp4");
  });

  it("renders a local <video> for xiaohongshu when media_url is present", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ video: { platform: "xiaohongshu", media_url: "/xhs/v1.mp4" } }),
    });
    expect(wrapper.get("#local-video").attributes("src")).toBe("/xhs/v1.mp4");
  });

  it("shows a blocked-playback message for xiaohongshu without media_url", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ video: { platform: "xiaohongshu", media_url: null } }),
    });
    expect(wrapper.text()).toContain("小红书视频链接已过期或不可直接播放");
  });

  it("shows a blocked-playback message for douyin", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ video: { platform: "douyin" } }),
    });
    expect(wrapper.text()).toContain("抖音已限制第三方网页直接播放");
  });

  it("appends enablejsapi=1 to youtube embed URLs", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ video: { platform: "youtube", embed_url: "https://www.youtube.com/embed/abc" } }),
    });
    expect(wrapper.get("#wb-player").attributes("src")).toBe("https://www.youtube.com/embed/abc?enablejsapi=1");
  });

  it("clicking a chapter with a timestamp seeks via postMessage on the iframe", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    const iframe = wrapper.get("#wb-player").element;
    Object.defineProperty(iframe, "src", { value: "https://player.bilibili.com/x.html", configurable: true });
    Object.defineProperty(iframe, "contentWindow", { value: { postMessage: vi.fn() }, configurable: true });

    await wrapper.get(".vs-chap").trigger("click");
    expect(iframe.contentWindow.postMessage).toHaveBeenCalledWith({ type: "seek", data: 10 }, "*");
  });

  it("renders highlights, parsing a leading timestamp out of the text", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    const highlights = wrapper.findAll(".vs-hl");
    expect(highlights[0].find(".idx").text()).toBe("00:05");
    expect(highlights[0].text()).toContain("第一个亮点");
    expect(highlights[1].find(".idx").text()).toBe("02");
    expect(highlights[1].text()).toContain("没有时间戳的亮点");
  });

  it("sync success updates the badge and notifies per-platform success messages", async () => {
    syncAnalysis.mockResolvedValue({ notion: true, obsidian: false, feishu: false });
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-sync").trigger("click");
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("Notion 同步成功", "success");
    expect(wrapper.get("#wb-sync-status-badge").text()).toContain("已同步 Notion");
  });

  it("sync with no matching platforms notifies a neutral message", async () => {
    syncAnalysis.mockResolvedValue({});
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-sync").trigger("click");
    await flushPromises();
    expect(notify).toHaveBeenCalledWith("同步完成，但未检测到有效的配置", "info");
  });

  it("sync failure notifies and marks the badge failed", async () => {
    syncAnalysis.mockRejectedValue(new Error("网络错误"));
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-sync").trigger("click");
    await flushPromises();
    expect(notify).toHaveBeenCalledWith("同步失败: 网络错误", "error");
    expect(wrapper.get("#wb-sync-status-badge").text()).toContain("同步失败");
  });

  it("renders the sync badge with a state class instead of an inline style object", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ video: { ...VIDEO_BASE, sync_status: "success", sync_platforms: "notion" } }) });
    const badge = wrapper.get("#wb-sync-status-badge");
    expect(badge.classes()).toContain("vs-sync-badge");
    expect(badge.classes()).toContain("success");
    expect(badge.attributes("style")).not.toContain("background");
  });

  it("export buttons open the correct export URL", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    await wrapper.get("#btn-wb-export-srt").trigger("click");
    expect(window.open).toHaveBeenCalledWith("/api/analyses/v1/export/srt", "_blank");
  });

  it("more-menu closes when clicking outside of it", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    expect(wrapper.get("#wb-more-menu").classes()).not.toContain("hidden");

    document.body.click();
    await flushPromises();
    expect(wrapper.get("#wb-more-menu").classes()).toContain("hidden");
  });

  it("copy button copies the overview text", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-copy").trigger("click");
    expect(copyToClipboard).toHaveBeenCalledWith("这是摘要内容");
  });

  it("emits open-chat and open-rewrite", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-chat").trigger("click");
    expect(wrapper.emitted("open-chat")).toHaveLength(1);

    await wrapper.get("#btn-wb-more").trigger("click");
    await wrapper.get("#btn-wb-rewrite-menu").trigger("click");
    expect(wrapper.emitted("open-rewrite")).toHaveLength(1);
  });

  it("proofread button calls the nested ReadingPanel's requestProofread and emits refresh", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    await wrapper.get("#btn-wb-proofread").trigger("click");
    await flushPromises();

    expect(confirmDialog).toHaveBeenCalledTimes(1);
    expect(proofreadSubtitles).toHaveBeenCalledWith("v1");
    expect(wrapper.emitted("refresh")).toHaveLength(1);
  });

  it("more-menu delete option confirms, deletes, and emits deleted", async () => {
    deleteAnalyses.mockResolvedValueOnce({});
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    await wrapper.get("#btn-wb-delete").trigger("click");
    await flushPromises();

    expect(confirmDialog).toHaveBeenCalled();
    expect(deleteAnalyses).toHaveBeenCalledWith(["v1"]);
    expect(wrapper.emitted("deleted")).toHaveLength(1);
  });

  it("forwards requestProofread/isProofreading/proofreadingVideoId/updatePlaybackTime to the nested ReadingPanel", async () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ transcript: { lines: [{ start: 0, text: "a" }, { start: 5, text: "b" }] } }),
    });
    await wrapper.get('[data-tab="reading"]').trigger("click");

    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);

    expect(wrapper.vm.isProofreading).toBe(false);
    await wrapper.vm.requestProofread();
    expect(proofreadSubtitles).toHaveBeenCalledWith("v1");
  });
});
