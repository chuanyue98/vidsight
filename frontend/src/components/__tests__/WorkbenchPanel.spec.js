import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { mount, flushPromises } from "@vue/test-utils";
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
}));
vi.mock("../../lib/debug.js", () => ({ debugLog: vi.fn() }));

import { notify, copyToClipboard, confirmDialog, openUrl } from "../../lib/ui.js";
import { syncAnalysis, getAnalysisConfig, proofreadSubtitles, deleteAnalyses } from "../../lib/api.js";
import { debugLog } from "../../lib/debug.js";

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

  it("checks the exact passage before highlighting a repeated line or seeking", async () => {
    const lines = [{ start: 10, end: 11, text: '同一句' }, { start: 200, end: 201, text: '同一句' }];
    const data = makeData({ video: { media_url: 'https://example.org/fixture.mp4' },
      transcript: { plain_text: '同一句\n同一句', lines, revision: 'old' } });
    const citation = { id: 'v1', excerpt: '同一句', location: { start: 4, end: 7, revision: 'old', line_index: 1, time_seconds: 200 } };
    const w = mountPanel({ videoId: 'v1', data, citation });
    await flushPromises();
    expect(w.get('.citation-line').attributes('data-start')).toBe('200');
    const player = w.get('video');
    Object.defineProperties(player.element, { readyState: { value: 1 }, duration: { value: 230 } });
    await player.trigger('loadedmetadata');
    expect(player.element.currentTime).toBe(200);
    await w.setProps({ data: { ...data, transcript: { ...data.transcript, revision: 'new' } } });
    expect(w.find('.citation-line').exists()).toBe(false);
    expect(w.get('.citation-card').text()).toContain('无法核对位置');
    player.element.currentTime = 0;
    await player.trigger('loadedmetadata');
    expect(player.element.currentTime).toBe(0);
  });

  it("renders all summary sections when data is provided", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    expect(wrapper.get("#wb-title").text()).toBe("示例标题");
    expect(wrapper.text()).toContain("这是摘要内容");
    expect(wrapper.text()).toContain("开场");
    // The leading "[00:05]" is parsed into a separate timestamp badge (see
    // `highlights` in WorkbenchPanel.vue), so the brackets don't appear verbatim.
    expect(wrapper.text()).toContain("00:05");
    expect(wrapper.text()).toContain("第一个亮点");
    expect(wrapper.text()).toContain("标签一");
  });

  it("renders procTime from data in the stat strip", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ procTime: "10.3" }) });
    expect(wrapper.text()).toContain("10.3");
  });

  it("sync button calls syncAnalysis with the current provider config", async () => {
    syncAnalysis.mockResolvedValueOnce({ notion: true });
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-sync").trigger("click");
    await flushPromises();
    expect(syncAnalysis).toHaveBeenCalledWith("v1", {
      notion_api_key: "", notion_parent_id: "",
      obsidian_vault_path: "",
      feishu_app_id: "", feishu_app_secret: "", feishu_folder_token: "",
    });
    expect(notify).toHaveBeenCalledWith("Notion 同步成功", "success");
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

  it("keeps chat primary while secondary actions live in the more menu", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    const menu = wrapper.get("#wb-more-menu");
    expect(wrapper.get("#btn-wb-chat").classes()).toContain("primary");
    expect(menu.find("#btn-wb-sync").exists()).toBe(true);
    expect(menu.find("#btn-wb-copy").exists()).toBe(true);
    expect(menu.find("#btn-wb-source").exists()).toBe(true);
  });

  it("shows reanalyze/retranscribe buttons for a remote-platform record", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    expect(wrapper.find("#btn-wb-reanalyze").exists()).toBe(true);
    expect(wrapper.find("#btn-wb-retranscribe").exists()).toBe(true);
    expect(wrapper.find("#btn-wb-reanalyze-disabled").exists()).toBe(false);
  });

  it("disables reanalyze/retranscribe for a local-upload record (original file isn't kept)", async () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ video: { ...VIDEO_BASE, platform: "local" } }),
    });
    await wrapper.get("#btn-wb-more").trigger("click");
    expect(wrapper.find("#btn-wb-reanalyze").exists()).toBe(false);
    expect(wrapper.find("#btn-wb-retranscribe").exists()).toBe(false);
    const disabledBtn = wrapper.find("#btn-wb-reanalyze-disabled");
    expect(disabledBtn.exists()).toBe(true);
    expect(disabledBtn.attributes("disabled")).toBeDefined();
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

  it("chapter list with one row seeks the local player on click", async () => {
    // The chapter row's click handler calls the component's own local seekTo
    // (which drives the iframe/video player) directly, not store.seekTo —
    // registerSeekTo only exposes it *to* the store for other consumers.
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    const chapterRows = wrapper.findAll(".vs-chap");
    expect(chapterRows).toHaveLength(1);
    await chapterRows[0].trigger("click");
    expect(debugLog).toHaveBeenCalledWith("[Player] Seeking to:", 10);
  });

  it("highlights with timestamps seek the local player on click", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.findAll(".vs-hl")[0].trigger("click");
    expect(debugLog).toHaveBeenCalledWith("[Player] Seeking to:", 5);
  });

  it("tabs switch and toggle visibility of summary / reading / chapter / subs sections", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.find('[data-tab="reading"]').trigger("click");
    expect(wrapper.get("#wb-reading-col").attributes("style")).not.toContain("display: none");
    await wrapper.find('[data-tab="chapter"]').trigger("click");
    expect(wrapper.get("#wb-reading-col").attributes("style")).toContain("display: none");
  });

  it.each(["thinking", "chapter"])("keeps the %s jump after leaving reading mode", async (tab) => {
    const wrapper = mountPanel({ videoId: "jump", data: makeData() });
    const scroller = wrapper.get(tab === "thinking" ? ".col-right" : ".workbench-grid").element;
    if (tab === "chapter") scroller.style.overflowY = "auto";
    await wrapper.get('[data-tab="reading"]').trigger("click");
    const target = wrapper.get(tab === "thinking" ? "#wb-thoughts-list" : "#wb-chapters-list").element;
    target.scrollIntoView = vi.fn(() => { scroller.scrollTop = 420; });
    await wrapper.get(`[data-tab="${tab}"]`).trigger("click");
    await flushPromises();
    expect(target.scrollIntoView).toHaveBeenCalledOnce();
    expect(scroller.scrollTop).toBe(420);
  });

  it("styles chapter and thinking as in-page links instead of primary tabs", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    expect(wrapper.get('[data-tab="chapter"]').classes()).toContain("vs-tab-link");
    expect(wrapper.get('[data-tab="thinking"]').classes()).toContain("vs-tab-link");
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

  it("document-type content (e.g. article) labels the chapter list 目录", () => {
    // docMode is driven by content_type (see isDocument in lib/content.js), not
    // by platform/source.
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ video: { ...VIDEO_BASE, content_type: "article" } }) });
    expect(wrapper.get("#wb-chap-label").text()).toBe("目录");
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
    // onDeleteRecord calls deleteAnalyses([videoId]) — a single-element batch,
    // matching the bulk-delete API shape used elsewhere in the app.
    expect(deleteAnalyses).toHaveBeenCalledWith(["v1"]);
  });

  it("renders receipt line with the summary processing time", () => {
    const data = makeData({ procTime: "5.1" });
    const wrapper = mountPanel({ videoId: "v1", data });
    expect(wrapper.text()).toContain("5.1s");
    expect(wrapper.text()).toContain("总结完成");
  });

  it("renders the sync badge with a state class instead of an inline style object", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData({ video: { ...VIDEO_BASE, sync_status: "success", sync_platforms: "notion" } }) });
    const badge = wrapper.find("#wb-sync-status-badge");
    expect(badge.classes()).toContain("success");
    expect(badge.attributes("style")).toBeUndefined();
  });

  it("plays douyin through the same-origin media proxy", () => {
    const data = makeData({
      video: { ...VIDEO_BASE, platform: "douyin", external_id: "7312345678" },
    });
    const wrapper = mountPanel({ videoId: "v1", data });
    const video = wrapper.find("#local-video");
    expect(video.exists()).toBe(true);
    expect(video.attributes("src")).toContain(
      "/api/media-proxy?platform=douyin&id=7312345678"
    );
  });

  it("falls back to the archive prompt when douyin has no external_id", () => {
    const data = makeData({
      video: { ...VIDEO_BASE, platform: "douyin" },
    });
    const wrapper = mountPanel({ videoId: "v1", data });
    expect(wrapper.find("#local-video").exists()).toBe(false);
    expect(wrapper.text()).toContain("本地归档");
  });

  // ── P1-17: 关键词标签可筛选 ───────────────────────────────────────
  it("clicking a keyword tag switches to the reading tab and fills the transcript search input with that keyword", async () => {
    const data = makeData({
      transcript: { lines: [{ start: 0, text: "包含 标签一 的字幕" }], line_count: 1 },
    });
    const wrapper = mountPanel({ videoId: "v1", data });

    // Sanity: tags are rendered as buttons (role=button) so they're
    // discoverable as interactive controls.
    const tags = wrapper.findAll("#wb-tags-list .vs-tag-inline");
    expect(tags.length).toBe(2);
    expect(tags[0].attributes("role")).toBe("button");

    await tags[0].trigger("click");
    await flushPromises();

    // Tab should switch to "reading" so the user actually sees the filtered
    // transcript.
    expect(wrapper.find('[data-tab="reading"]').classes()).toContain("active");
    // The ReadingPanel's search input is bound to the keyword we clicked.
    const searchInput = wrapper.find(".vs-reading-search-input");
    expect(searchInput.exists()).toBe(true);
    expect(searchInput.element.value).toBe("标签一");
  });

  it("keyword tags are inert when keywords is empty (no clickable empty state)", () => {
    const data = makeData({ summary: { ...SUMMARY_BASE, keywords: [] } });
    const wrapper = mountPanel({ videoId: "v1", data });
    expect(wrapper.findAll("#wb-tags-list .vs-tag-inline")).toHaveLength(0);
  });

  it("keeps the current tab when the same record's data is refreshed", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get('[data-tab="reading"]').trigger("click");
    expect(wrapper.get('[data-tab="reading"]').classes()).toContain("active");

    // App re-fetches the same record after proofread / rewrite: new object, same id.
    await wrapper.setProps({ data: makeData({ procTime: "9.9" }) });
    await flushPromises();

    expect(wrapper.get('[data-tab="reading"]').classes()).toContain("active");
    expect(wrapper.get('[data-tab="summary"]').classes()).not.toContain("active");
  });

  it("resets to the summary tab when switching to a different record", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get('[data-tab="subs"]').trigger("click");
    expect(wrapper.get('[data-tab="subs"]').classes()).toContain("active");

    await wrapper.setProps({
      videoId: "v2",
      data: makeData({ video: { id: "v2", title: "另一条" } }),
    });
    await flushPromises();

    expect(wrapper.get('[data-tab="summary"]').classes()).toContain("active");
    expect(wrapper.get('[data-tab="subs"]').classes()).not.toContain("active");
  });

  it("updates the iframe when switching between two embedded videos", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    expect(wrapper.get("#wb-player").attributes("src")).toContain("bilibili");
    await wrapper.setProps({
      videoId: "v2",
      data: makeData({ video: { id: "v2", embed_url: "https://www.youtube.com/embed/second" } }),
    });
    expect(wrapper.get("#wb-player").attributes("src")).toBe("https://www.youtube.com/embed/second?enablejsapi=1");
  });

  it("accepts playback messages only from the current iframe and its origin", async () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ transcript: { lines: [{ start: 0, text: "first" }, { start: 5, text: "second" }] } }),
    });
    await wrapper.get('[data-tab="reading"]').trigger("click");
    const iframe = wrapper.get("#wb-player").element;
    const data = { event: "infoDelivery", info: { currentTime: 0 } };
    wrapper.vm.handlePlayerMessage({ origin: "https://attacker.example", source: iframe.contentWindow, data });
    wrapper.vm.handlePlayerMessage({ origin: new URL(iframe.src).origin, source: window, data });
    await flushPromises();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(0);

    wrapper.vm.handlePlayerMessage({ origin: new URL(iframe.src).origin, source: iframe.contentWindow, data });
    await flushPromises();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);
  });

  it("enables seeking in YouTube privacy-enhanced embeds", async () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ video: { platform: "youtube", embed_url: "https://www.youtube-nocookie.com/embed/clip" } }),
    });
    const iframe = wrapper.get("#wb-player");
    expect(iframe.attributes("src")).toBe("https://www.youtube-nocookie.com/embed/clip?enablejsapi=1");
    const seek = vi.spyOn(iframe.element.contentWindow, "postMessage");
    await wrapper.get("#wb-chapters-list .vs-chap").trigger("click");
    expect(seek).toHaveBeenCalledWith(
      JSON.stringify({ event: "command", func: "seekTo", args: [10, true] }),
      "https://www.youtube-nocookie.com",
    );
  });

  it("renders audio player card with cover and <audio> for archived or remote audio", async () => {
    const data = makeData({
      video: {
        ...VIDEO_BASE,
        platform: "xiaoyuzhou",
        content_type: "audio",
        pic: "https://cdn.example.com/cover.jpg",
        media_url: "https://media.xyzcdn.net/ep1.mp3",
        source_url: "https://www.xiaoyuzhoufm.com/episode/1",
        embed_url: "https://www.xiaoyuzhoufm.com/episode/1",
      },
    });
    const wrapper = mountPanel({ videoId: "v1", data });
    expect(wrapper.get("#wb-player-wrap").classes()).toContain("is-audio");
    const audio = wrapper.get("#local-audio");
    expect(audio.attributes("src")).toBe("https://media.xyzcdn.net/ep1.mp3");
    expect(wrapper.get(".vs-audio-cover").attributes("src")).toBe("https://cdn.example.com/cover.jpg");

    // Archived audio path takes precedence over remote media_url
    await wrapper.setProps({
      data: makeData({
        video: data.video,
        archive: { files: [{ type: "audio", path: "/static/archives/ep1/audio.mp3" }] },
      }),
    });
    expect(wrapper.get("#local-audio").attributes("src")).toBe("/static/archives/ep1/audio.mp3");
  });

  it("renders direct <video> for direct .mp4 media_url and preview card for non-embeddable external video", async () => {
    const directData = makeData({
      video: {
        ...VIDEO_BASE,
        platform: "weibo",
        content_type: "video",
        media_url: "https://f.video.weibocdn.com/clip.mp4",
        source_url: "https://weibo.com/tv/show/1",
        embed_url: "https://weibo.com/tv/show/1",
      },
    });
    const wDirect = mountPanel({ videoId: "v1", data: directData });
    expect(wDirect.get("#local-video").attributes("src")).toBe("https://f.video.weibocdn.com/clip.mp4");

    const externalData = makeData({
      video: {
        ...VIDEO_BASE,
        platform: "instagram",
        content_type: "video",
        pic: "https://cdn.example.com/ig.jpg",
        media_url: "https://www.instagram.com/reel/abc/",
        source_url: "https://www.instagram.com/reel/abc/",
        embed_url: "https://www.instagram.com/reel/abc/",
      },
    });
    const wExt = mountPanel({ videoId: "v2", data: externalData });
    expect(wExt.find("#wb-player").exists()).toBe(false);
    expect(wExt.find("#wb-external-player-container").exists()).toBe(true);
    expect(wExt.text()).toContain("本地归档");
    await wExt.get("#btn-wb-open-external").trigger("click");
    expect(openUrl).toHaveBeenCalledWith("https://www.instagram.com/reel/abc/");

    // Lookalike/spoofed embed URLs must NOT render as iframes
    for (const spoofed of [
      "https://evil.com/?r=youtube.com/embed",
      "https://player.bilibili.com.evil.com/x.html",
    ]) {
      const wSpoof = mountPanel({
        videoId: "v-spoof",
        data: makeData({
          video: { ...VIDEO_BASE, embed_url: spoofed, source_url: "https://evil.com/video" },
        }),
      });
      expect(wSpoof.find("#wb-player").exists()).toBe(false);
      expect(wSpoof.find("#wb-external-player-container").exists()).toBe(true);
    }

    // Audio record with embeddable outchain player and page media_url uses iframe instead of empty <audio>
    const wAudioEmbed = mountPanel({
      videoId: "v-aud-embed",
      data: makeData({
        video: {
          ...VIDEO_BASE,
          platform: "netease",
          content_type: "audio",
          source_url: "https://music.163.com/program?id=1",
          media_url: "https://music.163.com/program/1",
          embed_url: "https://music.163.com/outchain/player?type=2&id=1",
        },
      }),
    });
    expect(wAudioEmbed.find("#wb-player").exists()).toBe(true);
    expect(wAudioEmbed.find("#local-audio").exists()).toBe(false);

    // Unsafe media_url on xiaohongshu must render xhs-blocked instead of <video src="javascript:...">
    const wXhsUnsafe = mountPanel({
      videoId: "v-xhs-unsafe",
      data: makeData({
        video: {
          ...VIDEO_BASE,
          platform: "xiaohongshu",
          content_type: "video",
          source_url: "https://www.xiaohongshu.com/explore/abc",
          media_url: "javascript:alert(1)",
        },
      }),
    });
    expect(wXhsUnsafe.find("#local-video").exists()).toBe(false);
    expect(wXhsUnsafe.find("#wb-local-player-container").text()).toContain("小红书视频链接已过期");
  });

});
