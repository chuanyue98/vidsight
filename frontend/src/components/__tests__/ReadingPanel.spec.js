import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { mount } from "@vue/test-utils";
import ReadingPanel from "../ReadingPanel.vue";
import ImageCarousel from "../ImageCarousel.vue";
import { useAppStore } from "../../stores/app.js";

vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
}));
vi.mock("../../lib/api.js", () => ({
  proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
}));

const linesTranscript = {
  lines: Array.from({ length: 7 }, (_, i) => ({ start: i * 2, text: `句子${i}` })),
};

const blocksTranscript = {
  blocks: [
    { type: "heading", level: 2, text: "标题" },
    { type: "text", text: "第一段" },
    { type: "image", src: "a.jpg" },
    { type: "text", text: "第二段" },
  ],
};

beforeEach(() => {
  const pinia = createPinia();
  setActivePinia(pinia);
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("ReadingPanel transcript parsing", () => {
  it("shows a placeholder when transcript is null", () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: null } });
    expect(wrapper.text()).toContain("无转写数据");
  });

  it("renders and searches a record with only plain_text", async () => {
    const wrapper = mount(ReadingPanel, {
      props: { transcript: { lines: [], blocks: [], plain_text: "旧记录第一段\r\n\r\n第二段" } },
    });
    expect(wrapper.findAll(".vs-searchable-block").map((block) => block.text())).toEqual(["旧记录第一段", "第二段"]);
    wrapper.vm.setSearchQuery("第二段");
    await wrapper.vm.$nextTick();
    expect(wrapper.get(".vs-search-match").text()).toBe("第二段");
    wrapper.unmount();
  });

  it("groups lines transcripts into paragraphs of up to 5 lines", () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    const paragraphs = wrapper.findAll(".vs-paragraph");
    // 7 lines -> [5, 2]
    expect(paragraphs).toHaveLength(2);
    expect(paragraphs[0].findAll(".rline")).toHaveLength(5);
    expect(paragraphs[1].findAll(".rline")).toHaveLength(2);
  });

  it("renders blocks transcripts as searchable text nodes plus a carousel for images", () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: blocksTranscript } });
    // The original renderReadingMode applied `vs-searchable-block` to both
    // headings and paragraphs (see legacy-app.js pre-migration), so headings
    // are searchable too — 3 matches total (1 heading + 2 paragraphs).
    const searchableBlocks = wrapper.findAll(".vs-searchable-block");
    expect(searchableBlocks).toHaveLength(3);
    expect(wrapper.find("h2.vs-searchable-block").text()).toBe("标题");
    const paragraphs = wrapper.findAll("p.vs-searchable-block");
    expect(paragraphs).toHaveLength(2);
    expect(paragraphs[0].text()).toBe("第一段");
    expect(paragraphs[1].text()).toBe("第二段");
  });

  it("emits seek when a time-anchor is clicked", async () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    await wrapper.find(".vs-paragraph .time-anchor").trigger("click");
    expect(wrapper.emitted("seek")[0]).toEqual([0]);
  });

  it("emits seek when a line span is clicked", async () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    const secondLine = wrapper.findAll(".rline")[1];
    await secondLine.trigger("click");
    expect(wrapper.emitted("seek")[0]).toEqual([2]);
  });
});

describe("ReadingPanel search", () => {
  it("debounces input and marks matching/non-matching paragraphs", async () => {
    vi.useFakeTimers();
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    const input = wrapper.find("input.vs-reading-search-input");
    await input.setValue("句子1");
    // Not yet applied: debounced.
    expect(wrapper.findAll(".vs-search-match")).toHaveLength(0);
    vi.advanceTimersByTime(200);
    await wrapper.vm.$nextTick();
    const matched = wrapper.findAll(".vs-search-match");
    const dimmed = wrapper.findAll(".vs-search-dim");
    expect(matched.length).toBeGreaterThan(0);
    expect(dimmed.length).toBeGreaterThan(0);
    vi.useRealTimers();
  });

  it("clears match/dim classes when the query is emptied", async () => {
    vi.useFakeTimers();
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    const input = wrapper.find("input.vs-reading-search-input");
    await input.setValue("句子1");
    vi.advanceTimersByTime(200);
    await wrapper.vm.$nextTick();
    await input.setValue("");
    vi.advanceTimersByTime(200);
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-search-match")).toHaveLength(0);
    expect(wrapper.findAll(".vs-search-dim")).toHaveLength(0);
    vi.useRealTimers();
  });

  it("matches blocks-based (document) transcripts too", async () => {
    vi.useFakeTimers();
    const wrapper = mount(ReadingPanel, { props: { transcript: blocksTranscript } });
    const input = wrapper.find("input.vs-reading-search-input");
    await input.setValue("第一段");
    vi.advanceTimersByTime(200);
    await wrapper.vm.$nextTick();
    // Select by tag, not raw findAll index — the heading also carries
    // .vs-searchable-block (see Task 4), so index 0 would be the heading.
    const paragraphs = wrapper.findAll("p.vs-searchable-block");
    expect(paragraphs[0].classes()).toContain("vs-search-match");
    expect(paragraphs[1].classes()).toContain("vs-search-dim");
    vi.useRealTimers();
  });

  it("shows a match count and enables prev/next once a search term matches something", async () => {
    vi.useFakeTimers();
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    await wrapper.find(".vs-reading-search-input").setValue("句子1");
    vi.advanceTimersByTime(200);
    await wrapper.vm.$nextTick();
    // "句子1" only appears in paragraph 0 (lines 句子0..句子4); paragraph 1
    // (句子5, 句子6) doesn't contain it, so there's exactly 1 match, not 2.
    expect(wrapper.find(".vs-search-nav-count").text()).toBe("1 / 1");
    expect(wrapper.find(".vs-search-nav-next").attributes("disabled")).toBeUndefined();
    vi.useRealTimers();
  });

  it("next/prev wrap around and scroll the matched paragraph into view", async () => {
    vi.useFakeTimers();
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    await wrapper.find(".vs-reading-search-input").setValue("句子");
    vi.advanceTimersByTime(200);
    await wrapper.vm.$nextTick();
    expect(wrapper.find(".vs-search-nav-count").text()).toBe("1 / 2");
    await wrapper.find(".vs-search-nav-next").trigger("click");
    await wrapper.vm.$nextTick();
    expect(wrapper.find(".vs-search-nav-count").text()).toBe("2 / 2");
    await wrapper.find(".vs-search-nav-next").trigger("click");
    await wrapper.vm.$nextTick();
    expect(wrapper.find(".vs-search-nav-count").text()).toBe("1 / 2");
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
    vi.useRealTimers();
  });

  it("shows no match-nav controls when the search box is empty", () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    expect(wrapper.find(".vs-search-nav-count").exists()).toBe(false);
  });

  it("focuses search input on '/' only when workbench reading/subs tab is active", () => {
    const store = useAppStore();
    store.activeScreen = "home";
    const wrapper = mount(ReadingPanel, {
      props: { transcript: linesTranscript, activeTab: "reading" },
      attachTo: document.body,
    });
    const input = wrapper.find("input.vs-reading-search-input").element;

    document.dispatchEvent(new KeyboardEvent("keydown", { key: "/", bubbles: true }));
    expect(document.activeElement).not.toBe(input);

    store.activeScreen = "workbench";
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "/", ctrlKey: true, bubbles: true }));
    expect(document.activeElement).not.toBe(input);

    document.dispatchEvent(new KeyboardEvent("keydown", { key: "/", bubbles: true }));
    expect(document.activeElement).toBe(input);
    wrapper.unmount();
  });
});

describe("ReadingPanel playback sync", () => {
  it("highlights the paragraph and line containing the current time", async () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript, activeTab: "reading" } });
    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    const activeParas = wrapper.findAll(".vs-paragraph.active");
    expect(activeParas).toHaveLength(1);
    // start times are 0,2,4,6,8,10,12 grouped [0,2,4,6,8],[10,12] -> t=5 is within first paragraph
    expect(activeParas[0].findAll(".rline")[0].classes()).not.toContain("line-active");
    const activeLine = wrapper.find(".rline.line-active");
    expect(activeLine.text()).toBe("句子2"); // start=4 is the active line at t=5
  });

  it("updates highlight correctly on backward seek", async () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript, activeTab: "reading" } });
    wrapper.vm.updatePlaybackTime(11);
    await wrapper.vm.$nextTick();
    wrapper.vm.updatePlaybackTime(1);
    await wrapper.vm.$nextTick();
    const activeLine = wrapper.find(".rline.line-active");
    expect(activeLine.text()).toBe("句子0");
  });

  it("only auto-scrolls when activeTab is reading/subs and autoScroll is enabled", async () => {
    // Element.prototype.scrollIntoView is already mocked in the top-level
    // beforeEach; reference it directly instead of reassigning.
    const scrollIntoView = Element.prototype.scrollIntoView;

    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript, activeTab: "summary" } });
    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    expect(scrollIntoView).not.toHaveBeenCalled();

    await wrapper.setProps({ activeTab: "reading" });
    wrapper.vm.updatePlaybackTime(11);
    await wrapper.vm.$nextTick();
    expect(scrollIntoView).toHaveBeenCalled();
  });

  it("regression: a search-dimmed paragraph that is also the active (currently playing) one keeps both classes, deferring the visual suppression to the existing CSS :not(.active) rule rather than JS", async () => {
    vi.useFakeTimers();
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript, activeTab: "reading" } });
    // t=5 falls in paragraph 0 (lines starting 0,2,4,6,8); query "句子6" only matches paragraph 1.
    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    await wrapper.find("input.vs-reading-search-input").setValue("句子6");
    vi.advanceTimersByTime(200);
    await wrapper.vm.$nextTick();

    const paragraphs = wrapper.findAll(".vs-paragraph");
    expect(paragraphs[0].classes()).toContain("active");
    expect(paragraphs[0].classes()).toContain("vs-search-dim");
    // The component does not special-case this combination in JS; style.css's
    // `.vs-paragraph.vs-search-dim:not(.active)` rule is what keeps it visible.
    vi.useRealTimers();
  });

  it("clears stale paragraph refs when the transcript shrinks to fewer paragraphs", async () => {
    const scrollIntoView = Element.prototype.scrollIntoView;
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript, activeTab: "reading" } });
    wrapper.vm.updatePlaybackTime(11); // activates paragraph 1 (of 2: [0,2,4,6,8] / [10,12])
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);

    // Shrink to a transcript with only 1 paragraph (3 lines, all under 5).
    const shorterTranscript = { lines: linesTranscript.lines.slice(0, 3) };
    await wrapper.setProps({ transcript: shorterTranscript });
    await wrapper.vm.$nextTick();

    scrollIntoView.mockClear();
    wrapper.vm.updatePlaybackTime(0); // activates the only remaining paragraph (index 0)
    await wrapper.vm.$nextTick();
    // If paragraphRefs still held a stale reference to the old paragraph-1
    // element (removed from the DOM by the shrink), scrollIntoView would
    // either not be called or would scroll a detached node — this asserts
    // it was called (so the ref pointed at a real, current element) and
    // that exactly one paragraph is active in the now-shorter list.
    expect(scrollIntoView).toHaveBeenCalled();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);
  });
});

import { confirmDialog } from "../../lib/ui.js";
import { proofreadSubtitles } from "../../lib/api.js";

describe("ReadingPanel proofread", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    confirmDialog.mockResolvedValue(true);
    proofreadSubtitles.mockResolvedValue({ status: "ok" });
    useAppStore().readingVideoId = "vid-1";
  });

  it("shows a non-blocking badge (teleported to body) while proofreading and hides it after", async () => {
    let resolveProofread;
    proofreadSubtitles.mockReturnValue(new Promise((r) => { resolveProofread = r; }));
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript }, attachTo: document.body });

    const promise = wrapper.vm.requestProofread();
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();
    expect(wrapper.vm.isProofreading).toBe(true);
    expect(document.querySelector(".vs-proofread-badge")).not.toBeNull();
    expect(document.getElementById("proofread-loading-overlay")).toBeNull();

    resolveProofread({ status: "ok" });
    await promise;
    await wrapper.vm.$nextTick();
    expect(wrapper.vm.isProofreading).toBe(false);
    expect(document.querySelector(".vs-proofread-badge")).toBeNull();

    wrapper.unmount();
  });

  it("rejects a concurrent requestProofread call while one is in flight", async () => {
    let resolveProofread;
    proofreadSubtitles.mockReturnValue(new Promise((r) => { resolveProofread = r; }));
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript }, attachTo: document.body });

    const first = wrapper.vm.requestProofread();
    await wrapper.vm.$nextTick();
    await wrapper.vm.requestProofread(); // should no-op immediately
    expect(proofreadSubtitles).toHaveBeenCalledTimes(1);

    resolveProofread({ status: "ok" });
    await first;
    wrapper.unmount();
  });

  it("does not call the API if the user cancels the confirm dialog", async () => {
    confirmDialog.mockResolvedValue(false);
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    await wrapper.vm.requestProofread();
    expect(proofreadSubtitles).not.toHaveBeenCalled();
    expect(wrapper.vm.isProofreading).toBe(false);
  });

  it("resets isProofreading after a failed proofread", async () => {
    proofreadSubtitles.mockResolvedValue({ status: "error" });
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    await wrapper.vm.requestProofread();
    expect(wrapper.vm.isProofreading).toBe(false);
  });
});

describe("ImageCarousel integration", () => {
  it("mounts ImageCarousel for carousel blocks", () => {
    const transcript = {
      blocks: [
        { type: "image", src: "/img1.jpg" },
        { type: "image", src: "/img2.jpg" },
      ],
    };
    const wrapper = mount(ReadingPanel, {
      props: { transcript, activeTab: "reading" },
    });
    const carousel = wrapper.findComponent(ImageCarousel);
    expect(carousel.exists()).toBe(true);
    expect(carousel.props("srcs")).toEqual(["/img1.jpg", "/img2.jpg"]);
    wrapper.unmount();
  });

  it("does not mount ImageCarousel when there are no image blocks", () => {
    const transcript = {
      blocks: [
        { type: "heading", level: 2, text: "标题" },
        { type: "text", text: "段落" },
      ],
    };
    const wrapper = mount(ReadingPanel, {
      props: { transcript, activeTab: "reading" },
    });
    expect(wrapper.findComponent(ImageCarousel).exists()).toBe(false);
    wrapper.unmount();
  });

  it("renders and searches code and quote blocks in both standard and split layouts", async () => {
    vi.useFakeTimers();
    const standard = {
      blocks: [
        { type: "quote", text: "引言内容" },
        { type: "code", text: "  def hello():\n      return 'world'" },
      ],
    };
    const w1 = mount(ReadingPanel, { props: { transcript: standard, activeTab: "reading" } });
    expect(w1.find("blockquote.vs-quote-block.vs-searchable-block").text()).toBe("引言内容");
    expect(w1.find("pre.vs-code-block.vs-searchable-block code").element.textContent).toBe("  def hello():\n      return 'world'");

    await w1.find("input.vs-reading-search-input").setValue("hello");
    vi.advanceTimersByTime(200);
    await w1.vm.$nextTick();
    expect(w1.find(".vs-search-nav-count").text()).toBe("1 / 1");
    expect(w1.find("pre.vs-code-block").classes()).toContain("vs-search-match");
    expect(w1.find("blockquote.vs-quote-block").classes()).toContain("vs-search-dim");
    w1.unmount();

    const split = {
      blocks: [
        { type: "image", src: "/img1.jpg" },
        { type: "quote", text: "分栏引用" },
        { type: "code", text: "print(123)" },
      ],
    };
    const w2 = mount(ReadingPanel, { props: { transcript: split, activeTab: "reading" } });
    expect(w2.find(".xhs-split-layout").exists()).toBe(true);
    expect(w2.find("blockquote.vs-quote-block.vs-searchable-block").text()).toBe("分栏引用");
    expect(w2.find("pre.vs-code-block.vs-searchable-block code").text()).toBe("print(123)");
    await w2.find("input.vs-reading-search-input").setValue("分栏引用");
    vi.advanceTimersByTime(200);
    await w2.vm.$nextTick();
    expect(w2.find(".vs-search-nav-count").text()).toBe("1 / 1");
    expect(w2.find("blockquote.vs-quote-block").classes()).toContain("vs-search-match");
    w2.unmount();
    vi.useRealTimers();
  });
});
