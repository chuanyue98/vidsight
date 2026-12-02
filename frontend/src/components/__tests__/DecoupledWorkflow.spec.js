import { describe, it, expect, vi, beforeEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { mount, flushPromises } from "@vue/test-utils";
import { resolveModelCapabilities, modalityBadgeText } from "../../lib/modelCapabilities.js";
import HomeScreen from "../HomeScreen.vue";
import ProcessingPanel from "../ProcessingPanel.vue";
import WorkbenchPanel from "../WorkbenchPanel.vue";

vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  copyToClipboard: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
  openUrl: vi.fn(),
  notifyImageLoadFailed: vi.fn(),
}));

vi.mock("../../lib/api.js", () => ({
  syncAnalysis: vi.fn(),
  getAnalysisConfig: vi.fn(() => ({
    notion_api_key: "", notion_parent_id: "", obsidian_vault_path: "",
    feishu_app_id: "", feishu_app_secret: "", feishu_folder_token: "",
  })),
  proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
  deleteAnalyses: vi.fn(() => Promise.resolve({})),
  summarizeAnalysis: vi.fn(() => Promise.resolve({})),
  ocrAnalysis: vi.fn(() => Promise.resolve({})),
  getActiveProvider: vi.fn(() => null),
  createAnalyzePayload: vi.fn((url) => ({ url })),
  createLocalAnalysisFormData: vi.fn(() => new FormData()),
  submitAgentAnalysis: vi.fn(() => Promise.resolve({ job_id: "job-ext-1" })),
  submitLocalAnalysis: vi.fn(),
  cancelAgentJob: vi.fn(() => Promise.resolve({ status: "cancelled" })),
  getAgentJobStatus: vi.fn(() => Promise.resolve({ status: "done", record_id: "rec-ext-1", elapsed_seconds: 0.4 })),
  getAnalysisDetail: vi.fn(() => Promise.resolve({ video: { id: "rec-ext-1", title: "Extracted" }, summary: { mode: "raw" }, transcript: { lines: [] } })),
}));
vi.mock("../../lib/debug.js", () => ({ debugLog: vi.fn() }));

import { notify } from "../../lib/ui.js";
import { summarizeAnalysis, ocrAnalysis, submitAgentAnalysis, getAgentJobStatus, getAnalysisDetail } from "../../lib/api.js";

// --- modelCapabilities tests ---
describe("resolveModelCapabilities", () => {
  it("auto detects video for gemini-2.0-flash", () => {
    const cap = resolveModelCapabilities("gemini-2.0-flash");
    expect(cap.mode).toBe("video");
    expect(cap.supportsImages).toBe(true);
    expect(cap.supportsVideo).toBe(true);
    expect(cap.supportsAudio).toBe(true);
  });

  it("auto detects vision for gpt-4o", () => {
    const cap = resolveModelCapabilities("gpt-4o");
    expect(cap.mode).toBe("vision");
    expect(cap.supportsImages).toBe(true);
    expect(cap.supportsVideo).toBe(false);
  });

  it("auto detects text for deepseek-chat", () => {
    const cap = resolveModelCapabilities("deepseek-chat");
    expect(cap.mode).toBe("text");
    expect(cap.supportsImages).toBe(false);
  });

  it("handles provider/model prefix", () => {
    const cap = resolveModelCapabilities("google/gemini-2.5-flash");
    expect(cap.mode).toBe("video");
  });

  it("explicit modality overrides auto detection", () => {
    const cap = resolveModelCapabilities("deepseek-chat", "vision");
    expect(cap.mode).toBe("vision");
    expect(cap.supportsImages).toBe(true);
  });

  it("explicit text forces text even for vision model", () => {
    const cap = resolveModelCapabilities("gpt-4o", "text");
    expect(cap.mode).toBe("text");
    expect(cap.supportsImages).toBe(false);
  });

  it("explicit video forces video even for text model", () => {
    const cap = resolveModelCapabilities("deepseek-chat", "video");
    expect(cap.mode).toBe("video");
    expect(cap.supportsVideo).toBe(true);
  });

  it("unknown model falls back to text", () => {
    expect(resolveModelCapabilities("unknown-model-xyz").mode).toBe("text");
  });

  it("deepseek-vl is vision not text", () => {
    const cap = resolveModelCapabilities("deepseek-vl");
    expect(cap.mode).toBe("vision");
  });

  it("claude-3-sonnet is vision", () => {
    const cap = resolveModelCapabilities("claude-3-sonnet");
    expect(cap.mode).toBe("vision");
  });

  it("gemini-flash (without version) is video", () => {
    const cap = resolveModelCapabilities("gemini-flash");
    expect(cap.mode).toBe("video");
  });

  it("modalityBadgeText returns correct Chinese strings", () => {
    expect(modalityBadgeText("gemini-2.0-flash")).toContain("原生音视频");
    expect(modalityBadgeText("gpt-4o")).toContain("视觉识图");
    expect(modalityBadgeText("deepseek-chat")).toContain("纯文本");
  });
});

// --- HomeScreen extract-raw tests ---
describe("HomeScreen #btn-home-extract", () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
  });

  it("renders #btn-home-extract button", () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    expect(wrapper.find("#btn-home-extract").exists()).toBe(true);
  });

  it("clicking #btn-home-extract with valid URL emits extract-raw", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper.get("#home-url-input").setValue("https://example.com/article");
    await wrapper.get("#btn-home-extract").trigger("click");
    expect(wrapper.emitted("extract-raw")).toEqual([["https://example.com/article"]]);
    expect(wrapper.emitted("parse")).toBeUndefined();
  });

  it("extract-raw with collection URL still emits resolve-list", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const url = "https://www.douyin.com/user/MS4wLjABAAAAabc";
    await wrapper.get("#home-url-input").setValue(url);
    await wrapper.get("#btn-home-extract").trigger("click");
    expect(wrapper.emitted("resolve-list")).toBeTruthy();
    expect(wrapper.emitted("extract-raw")).toBeUndefined();
  });

  it("extract-raw with empty input shows validation error", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper.get("#btn-home-extract").trigger("click");
    expect(wrapper.emitted("extract-raw")).toBeUndefined();
    expect(wrapper.text()).toContain("请输入链接");
  });

  it(":extracting prop disables #btn-home-extract and shows loading label", () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0, extracting: true } });
    expect(wrapper.get("#btn-home-extract").element.disabled).toBe(true);
    expect(wrapper.get("#btn-home-extract").text()).toContain("提取中");
  });

  it(":extracting false does not disable #btn-home-extract", () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0, extracting: false } });
    expect(wrapper.get("#btn-home-extract").element.disabled).toBe(false);
    expect(wrapper.get("#btn-home-extract").text()).toContain("仅提取原文");
  });
});

// --- WorkbenchPanel isRawRecord tests ---
const VIDEO_BASE = {
  id: "v1", title: "示例标题", owner: "up主", source: "uploader",
  platform: "bilibili", duration: 125,
  embed_url: "https://player.bilibili.com/x.html",
};
const SUMMARY_BASE = {
  overview: "这是摘要内容",
  chapter_outline: [], key_points: [], keywords: [], action_items: [],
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

function mountPanel(props) {
  const pinia = createPinia();
  setActivePinia(pinia);
  return mount(WorkbenchPanel, { props, attachTo: document.body, global: { plugins: [pinia] } });
}

describe("WorkbenchPanel raw record on-demand card", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    window.open = vi.fn();
  });

  it("does not show #wb-ondemand-card for normal summaries", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    expect(wrapper.find("#wb-ondemand-card").exists()).toBe(false);
  });

  it("shows #wb-ondemand-card when summary.mode === 'raw'", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ summary: { ...SUMMARY_BASE, mode: "raw" } }) });
    expect(wrapper.find("#wb-ondemand-card").exists()).toBe(true);
    expect(wrapper.find("#btn-wb-run-summarize").exists()).toBe(true);
  });

  it("clicking #btn-wb-run-summarize calls summarizeAnalysis and emits refresh", async () => {
    summarizeAnalysis.mockResolvedValueOnce({});
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ summary: { ...SUMMARY_BASE, mode: "raw" } }) });
    await wrapper.get("#btn-wb-run-summarize").trigger("click");
    await flushPromises();
    expect(summarizeAnalysis).toHaveBeenCalledWith("v1");
    expect(notify).toHaveBeenCalledWith("摘要生成完成", "success");
    expect(wrapper.emitted("refresh")).toBeTruthy();
  });

  it("shows #btn-wb-run-ocr only when images exist", () => {
    const wrapperNoImages = mountPanel({ videoId: "v1", data: makeData({ summary: { ...SUMMARY_BASE, mode: "raw" } }) });
    expect(wrapperNoImages.find("#btn-wb-run-ocr").exists()).toBe(false);

    const wrapperWithImages = mountPanel({ videoId: "v1", data: makeData({
      summary: { ...SUMMARY_BASE, mode: "raw" },
      video: { ...VIDEO_BASE, images: ["a.jpg"] },
    }) });
    expect(wrapperWithImages.find("#btn-wb-run-ocr").exists()).toBe(true);
  });

  it("clicking #btn-wb-run-ocr calls ocrAnalysis and emits refresh", async () => {
    ocrAnalysis.mockResolvedValueOnce({});
    const wrapper = mountPanel({ videoId: "v1", data: makeData({
      summary: { ...SUMMARY_BASE, mode: "raw" },
      video: { ...VIDEO_BASE, images: ["a.jpg"] },
    }) });
    await wrapper.get("#btn-wb-run-ocr").trigger("click");
    await flushPromises();
    expect(ocrAnalysis).toHaveBeenCalledWith("v1");
    expect(notify).toHaveBeenCalledWith("图片 OCR 完成", "success");
    expect(wrapper.emitted("refresh")).toBeTruthy();
  });

  it("shows 已提取原文 tag when isRawRecord", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ summary: { ...SUMMARY_BASE, mode: "raw" } }) });
    expect(wrapper.text()).toContain("已提取原文");
    expect(wrapper.text()).not.toContain("已总结");
  });

  it("shows 已总结 tag for normal summaries", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    expect(wrapper.text()).toContain("已总结");
    expect(wrapper.text()).not.toContain("已提取原文");
  });

  it("shows 总结完成 receipt for normal summaries", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    expect(wrapper.text()).toContain("总结完成");
  });

  it("raw record hides empty summary placeholders and renders native transcript inline", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({
        summary: { mode: "raw", overview: "", chapter_outline: [], key_points: [], keywords: [], action_items: [] },
        transcript: {
          blocks: [{ type: "text", text: "第一段原文正文" }],
          lines: [{ start: 0, end: 0, text: "第一段原文正文" }],
          plain_text: "第一段原文正文",
        },
      }),
    });
    expect(wrapper.find("#wb-overview").exists()).toBe(false);
    expect(wrapper.find("#wb-raw-content").exists()).toBe(true);
    expect(wrapper.get("#wb-raw-content").text()).toContain("第一段原文正文");
  });

  it("raw record with empty transcript shows clear guidance without empty summary boxes", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({
        summary: { mode: "raw", overview: "", chapter_outline: [], key_points: [], keywords: [], action_items: [] },
        transcript: { blocks: [], lines: [], plain_text: "" },
      }),
    });
    expect(wrapper.find("#wb-overview").exists()).toBe(false);
    expect(wrapper.get("#wb-raw-content").text()).toContain("暂无平台原生文本/字幕");
    expect(wrapper.text()).not.toContain("已总结");
  });
});

describe("ProcessingPanel startExtract workflow", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.removeItem("vidsight_active_job");
    setActivePinia(createPinia());
  });

  it("submits agent job with extract_only=true and emits complete with extractOnly flag", async () => {
    const rawDetail = { video: { id: "rec-ext-1", title: "Extracted" }, summary: { mode: "raw" }, transcript: { lines: [] } };
    submitAgentAnalysis.mockResolvedValueOnce({ job_id: "job-ext-1" });
    getAgentJobStatus.mockResolvedValueOnce({ status: "done", record_id: "rec-ext-1", elapsed_seconds: 0.4 });
    getAnalysisDetail.mockResolvedValueOnce(rawDetail);

    const wrapper = mount(ProcessingPanel, { global: { plugins: [createPinia()] } });
    wrapper.vm.startExtract("https://x.com/user/status/123");
    await wrapper.vm.$nextTick();

    expect(wrapper.emitted("start")).toHaveLength(1);
    expect(wrapper.get("#proc-status-title").text()).toBe("提取原文中");
    expect(wrapper.get("#proc-status-tag").text()).toBe("EXTRACT");

    await flushPromises();
    expect(submitAgentAnalysis).toHaveBeenCalledWith({ url: "https://x.com/user/status/123", extract_only: true });
    expect(wrapper.get("#proc-status-title").text()).toBe("原文提取完成");

    await wrapper.get("#proc-done-btn").trigger("click");
    expect(wrapper.emitted("complete")).toEqual([[rawDetail, "0.4", { extractOnly: true }]]);
  });
});

describe("WorkbenchPanel more menu resummarize/ocr", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    window.open = vi.fn();
  });

  it("shows #btn-wb-resummarize in more menu after opening it", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    expect(wrapper.find("#btn-wb-resummarize").exists()).toBe(true);
  });

  it("clicking #btn-wb-resummarize calls summarizeAnalysis and emits refresh", async () => {
    summarizeAnalysis.mockResolvedValueOnce({});
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    await wrapper.get("#btn-wb-resummarize").trigger("click");
    await flushPromises();
    expect(summarizeAnalysis).toHaveBeenCalledWith("v1");
    expect(wrapper.emitted("refresh")).toBeTruthy();
  });

  it("does not show #btn-wb-ocr in menu when no images", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    expect(wrapper.find("#btn-wb-ocr").exists()).toBe(false);
  });

  it("shows #btn-wb-ocr in menu when images present", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ video: { ...VIDEO_BASE, images: ["a.jpg"] } }) });
    await wrapper.get("#btn-wb-more").trigger("click");
    expect(wrapper.find("#btn-wb-ocr").exists()).toBe(true);
  });

  it("clicking #btn-wb-ocr in menu calls ocrAnalysis and emits refresh", async () => {
    ocrAnalysis.mockResolvedValueOnce({});
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ video: { ...VIDEO_BASE, images: ["a.jpg"] } }) });
    await wrapper.get("#btn-wb-more").trigger("click");
    await wrapper.get("#btn-wb-ocr").trigger("click");
    await flushPromises();
    expect(ocrAnalysis).toHaveBeenCalledWith("v1");
    expect(wrapper.emitted("refresh")).toBeTruthy();
  });
});
