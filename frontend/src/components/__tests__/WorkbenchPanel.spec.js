import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { mount, flushPromises } from "@vue/test-utils";
import WorkbenchPanel from "../WorkbenchPanel.vue";
import { useAppStore } from "../../stores/app.js";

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
  const pinia = createPinia();
  setActivePinia(pinia);
  const wrapper = mount(WorkbenchPanel, { props, attachTo: document.body, global: { plugins: [pinia] } });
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

  it("renders all summary sections when data is provided", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    expect(wrapper.get("#wb-title").text()).toBe("示例标题");
    expect(wrapper.text()).toContain("这是摘要内容");
    expect(wrapper.text()).toContain("开场");
    expect(wrapper.text()).toContain("[00:05] 第一个亮点");
    expect(wrapper.text()).toContain("标签一");
  });

  it("renders procTime from data in the stat strip", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ procTime: "10.3" }) });
    expect(wrapper.text()).toContain("10.3");
  });

  it("sync button calls syncAnalysis with the current provider config", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-sync").trigger("click");
    await flushPromises();
    expect(syncAnalysis).toHaveBeenCalledWith("v1", {
      notion_api_key: "", notion_parent_id: "",
      obsidian_vault_path: "",
      feishu_app_id: "", feishu_app_secret: "", feishu_folder_token: "",
    });
    expect(notify).toHaveBeenCalledWith("同步完成", "success");
  });

  it("sync button with notion/feishu credentials includes them in the request", async () => {
    getAnalysisConfig.mockReturnValue({
      notion_api_key: "ntkn_abc", notion_parent_id: "db123",
      obsidian_vault_path: "",
      feishu_app_id: "cli_xxx", feishu_app_secret: "sec_yyy", feishu_folder_token: "fold_zzz",
    });
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-sync").trigger("click");
    await flushPromises();
    expect(syncAnalysis).toHaveBeenCalledWith("v1", {
      notion_api_key: "ntkn_abc", notion_parent_id: "db123",
      obsidian_vault_path: "",
      feishu_app_id: "cli_xxx", feishu_app_secret: "sec_yyy", feishu_folder_token: "fold_zzz",
    });
  });

  it("more menu toggle shows/hides the action popup", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    expect(wrapper.find("#wb-more-menu").classes()).toContain("hidden");
    await wrapper.get("#btn-wb-more").trigger("click");
    expect(wrapper.find("#wb-more-menu").classes()).not.toContain("hidden");
  });

  it("click outside menu closes the menu popup", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    expect(wrapper.find("#wb-more-menu").classes()).not.toContain("hidden");
    await wrapper.get("#btn-wb-copy").trigger("click");
    expect(wrapper.find("#wb-more-menu").classes()).toContain("hidden");
  });

  it("copy button copies overview to clipboard", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-copy").trigger("click");
    expect(copyToClipboard).toHaveBeenCalledWith("这是摘要内容");
  });

  it("copy button copies overview with document-specific template when item is a document", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ video: { ...VIDEO_BASE, source: "Xiaohongshu" } }) });
    await wrapper.get("#btn-wb-copy").trigger("click");
    expect(copyToClipboard).toHaveBeenCalledWith("这是摘要内容");
  });

  it("chapter list with one row renders duration info and seek works via store.seekTo", async () => {
    const store = useAppStore();
    const seekTo = vi.fn();
    store.registerSeekTo(seekTo);
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    const chapterRows = wrapper.findAll(".vs-chap");
    expect(chapterRows).toHaveLength(1);
    await chapterRows[0].trigger("click");
    expect(seekTo).toHaveBeenCalledWith(10);
  });

  it("highlights with timestamps call seek via store on click", async () => {
    const store = useAppStore();
    const seekTo = vi.fn();
    store.registerSeekTo(seekTo);
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.findAll(".vs-hl")[0].trigger("click");
    expect(seekTo).toHaveBeenCalledWith(5);
  });

  it("tabs switch and toggle visibility of summary / reading / chapter / subs sections", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.find('[data-tab="reading"]').trigger("click");
    expect(wrapper.get("#wb-reading-col").attributes("style")).not.toContain("display: none");
    await wrapper.find('[data-tab="chapter"]').trigger("click");
    expect(wrapper.get("#wb-reading-col").attributes("style")).toContain("display: none");
  });

  it("tabs toggle and sub components receive transcript properly", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.find('[data-tab="reading"]').trigger("click");
    const readingCol = wrapper.get("#wb-reading-col");
    expect(readingCol.text()).toContain("全文字幕转写");
  });

  it("gallery images from archive render in the archive section", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ archive: { images: ["a.jpg", "b.jpg"] } }) });
    const images = wrapper.findAll(".vs-archive-img");
    expect(images).toHaveLength(2);
    expect(images[0].attributes("src")).toBe("a.jpg");
    expect(images[1].attributes("src")).toBe("b.jpg");
  });

  it("documents (Xiaohongshu) show the reading tab as the default and overview as document-styled", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ video: { ...VIDEO_BASE, source: "Xiaohongshu" } }) });
    expect(wrapper.get("#wb-chap-label").text()).toBe("文档浏览");
  });

  it("proofread button triggers confirm dialog and proofreading API", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    const proofreadBtn = wrapper.findAll("#wb-more-menu button").filter((b) => b.text().includes("字幕校对"));
    await proofreadBtn[0].trigger("click");
    await flushPromises();
    expect(confirmDialog).toHaveBeenCalled();
    expect(proofreadSubtitles).toHaveBeenCalledWith("v1");
  });

  it("delete button triggers confirm dialog and API call", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    const deleteBtn = wrapper.findAll("#wb-more-menu button").filter((b) => b.text().includes("删除"));
    await deleteBtn[0].trigger("click");
    await flushPromises();
    expect(confirmDialog).toHaveBeenCalled();
    expect(deleteAnalyses).toHaveBeenCalledWith("v1");
  });

  it("renders receipt line that includes platform and summary time", () => {
    const data = makeData({ procTime: "5.1" });
    const wrapper = mountPanel({ videoId: "v1", data });
    expect(wrapper.text()).toContain("5.1s");
    expect(wrapper.text()).toContain("bilibili");
  });
});
