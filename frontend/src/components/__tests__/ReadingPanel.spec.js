import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount } from "@vue/test-utils";
import ReadingPanel from "../ReadingPanel.vue";
import { readingBridge } from "../../lib/readingBridge.js";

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
  readingBridge.seekTo = null;
});

describe("ReadingPanel transcript parsing", () => {
  it("shows a placeholder when transcript is null", () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: null } });
    expect(wrapper.text()).toContain("无转写数据");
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

  it("calls readingBridge.seekTo when a time-anchor is clicked", async () => {
    const seekTo = vi.fn();
    readingBridge.seekTo = seekTo;
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    await wrapper.find(".vs-paragraph .time-anchor").trigger("click");
    expect(seekTo).toHaveBeenCalledWith(0);
  });

  it("calls readingBridge.seekTo when a line span is clicked", async () => {
    const seekTo = vi.fn();
    readingBridge.seekTo = seekTo;
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    const secondLine = wrapper.findAll(".rline")[1];
    await secondLine.trigger("click");
    expect(seekTo).toHaveBeenCalledWith(2);
  });
});
