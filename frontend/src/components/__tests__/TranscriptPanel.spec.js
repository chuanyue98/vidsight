import { describe, it, expect, beforeEach, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import TranscriptPanel from "../TranscriptPanel.vue";
import { resolvePlaylist, fetchTranscriptExtract, getAnalysisConfig } from "../../lib/api.js";
import { readTranscriptStream } from "../../lib/transcript.js";

vi.mock("../../lib/api.js", () => ({
  resolvePlaylist: vi.fn(),
  fetchTranscriptExtract: vi.fn(),
  getConfigBool: vi.fn(() => true),
  getAnalysisConfig: vi.fn(() => ({ asr_backend: "faster-whisper", asr_model: "base" })),
}));
vi.mock("../../lib/transcript.js", () => ({
  readTranscriptStream: vi.fn(),
}));
vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  copyToClipboard: vi.fn(),
}));

const ITEMS = [
  {
    title: "视频甲",
    url: "https://www.douyin.com/video/111",
    duration: 10,
    platform: "douyin",
    external_id: "111",
    in_library: false,
  },
  {
    title: "视频乙",
    url: "https://www.douyin.com/video/222",
    duration: 20,
    platform: "douyin",
    external_id: "222",
    in_library: false,
  },
  {
    title: "视频丙",
    url: "https://www.douyin.com/video/333",
    duration: 30,
    platform: "douyin",
    external_id: "333",
    in_library: true,
  },
];

const HOME_URL = "https://www.douyin.com/user/MS4wLjABAAAAabc";async function resolveList(wrapper) {
  await wrapper.get("#tx-url-input").setValue(HOME_URL);
  await wrapper.get("#btn-tx-submit").trigger("click");
  await flushPromises();
}

describe("TranscriptPanel batch mode", () => {
  beforeEach(() => {
    resolvePlaylist.mockReset();
    fetchTranscriptExtract.mockReset();
    readTranscriptStream.mockReset();
  });

  it("视频链接自动走单条提取，主页链接自动走列表解析（无需切换模式）", async () => {
    resolvePlaylist.mockResolvedValue({ items: ITEMS, platform: "douyin" });
    readTranscriptStream.mockImplementation(async (_resp, onEvent) => {
      onEvent({ step: 3, result: true, text: "文案X", timestamped_text: "文案X", srt: "", source: "douyin", title: "标题X" });
    });
    const wrapper = mount(TranscriptPanel);

    // 视频链接 → 单条提取
    await wrapper.get("#tx-url-input").setValue("https://www.bilibili.com/video/BV1xx411c7mD");
    expect(wrapper.get("#btn-tx-submit").text()).toContain("提取文案");
    await wrapper.get("#btn-tx-submit").trigger("click");
    await flushPromises();
    expect(fetchTranscriptExtract).toHaveBeenCalledTimes(1);
    expect(resolvePlaylist).not.toHaveBeenCalled();
    expect(wrapper.get("textarea.vs-transcript-textarea").element.value).toContain("文案X");

    // 主页链接 → 列表解析
    await wrapper.get("#tx-url-input").setValue(HOME_URL);
    expect(wrapper.get("#btn-tx-submit").text()).toContain("解析列表");
    await wrapper.get("#btn-tx-submit").trigger("click");
    await flushPromises();
    expect(resolvePlaylist).toHaveBeenCalledWith(HOME_URL);
    expect(wrapper.findAll(".lib-card")).toHaveLength(3);
    // 单条提取的结果已被新流程清除
    expect(wrapper.find("textarea.vs-transcript-textarea").exists()).toBe(false);
  });

  it("切换到批量模式并解析列表后展示条目，默认不勾选任何一条", async () => {
    resolvePlaylist.mockResolvedValue({ items: ITEMS, platform: "douyin" });
    const wrapper = mount(TranscriptPanel);
    await resolveList(wrapper);

    expect(resolvePlaylist).toHaveBeenCalledWith(HOME_URL);
    expect(wrapper.findAll(".lib-card")).toHaveLength(3);
    expect(wrapper.text()).toContain("共 3 条");
    // 计数与操作都收敛在头部行：已选计数在头部，底部不再有重复的提示条
    expect(wrapper.text()).toContain("已选 0");
    expect(wrapper.text()).not.toContain("请先勾选要提取的内容");
    const rows = wrapper.findAll(".lib-card");
    expect(rows.every((r) => !r.find("input[type=checkbox]").element.checked)).toBe(true);
    expect(wrapper.get("#btn-tx-batch-start").attributes("disabled")).toBeDefined();
  });

  it("勾选后批量提取依次为每条调用提取接口并展示结果", async () => {
    resolvePlaylist.mockResolvedValue({ items: ITEMS, platform: "douyin" });
    readTranscriptStream.mockImplementationOnce(async (_resp, onEvent) => {
      onEvent({
        step: 3,
        result: true,
        text: "文案甲",
        timestamped_text: "文案甲",
        srt: "",
        source: "douyin",
        title: "标题甲",
      });
    });
    readTranscriptStream.mockImplementation(async (_resp, onEvent) => {
      onEvent({
        step: 3,
        result: true,
        text: "文案乙",
        timestamped_text: "文案乙",
        srt: "",
        source: "douyin",
        title: "标题乙",
      });
    });
    const wrapper = mount(TranscriptPanel);
    await resolveList(wrapper);

    const rows = wrapper.findAll(".lib-card");
    await rows[0].trigger("click");
    await rows[1].trigger("click");
    expect(wrapper.text()).toContain("批量提取 (2)");

    await wrapper.get("#btn-tx-batch-start").trigger("click");
    await flushPromises();

    expect(fetchTranscriptExtract).toHaveBeenCalledTimes(2);
    expect(fetchTranscriptExtract).toHaveBeenNthCalledWith(
      1,
      { url: ITEMS[0].url, ...getAnalysisConfig(), allow_asr: true },
      expect.any(AbortSignal),
    );
    expect(fetchTranscriptExtract).toHaveBeenNthCalledWith(
      2,
      { url: ITEMS[1].url, ...getAnalysisConfig(), allow_asr: true },
      expect.any(AbortSignal),
    );

    const results = wrapper.findAll(".batch-result");
    expect(results).toHaveLength(2);
    expect(results[0].text()).toContain("标题甲");
    expect(results[0].find("textarea").element.value).toContain("文案甲");
    expect(results[1].find("textarea").element.value).toContain("文案乙");
  });

  it("单条提取失败会记录错误并继续后续条目", async () => {
    resolvePlaylist.mockResolvedValue({ items: ITEMS, platform: "douyin" });
    readTranscriptStream.mockImplementationOnce(async (_resp, onEvent) => {
      onEvent({ error: "抓取失败" });
    });
    readTranscriptStream.mockImplementation(async (_resp, onEvent) => {
      onEvent({
        step: 3,
        result: true,
        text: "文案乙",
        timestamped_text: "文案乙",
        srt: "",
        source: "douyin",
        title: "标题乙",
      });
    });
    const wrapper = mount(TranscriptPanel);
    await resolveList(wrapper);

    await wrapper.findAll(".lib-card")[0].trigger("click");
    await wrapper.findAll(".lib-card")[1].trigger("click");
    await wrapper.get("#btn-tx-batch-start").trigger("click");
    await flushPromises();

    expect(fetchTranscriptExtract).toHaveBeenCalledTimes(2);
    const results = wrapper.findAll(".batch-result");
    expect(results).toHaveLength(2);
    expect(results[0].text()).toContain("抓取失败");
    expect(results[1].find("textarea").element.value).toContain("文案乙");
  });

  it("解析列表失败时显示错误信息", async () => {
    resolvePlaylist.mockRejectedValue(new Error("无头浏览器获取抖音用户视频列表失败"));
    const wrapper = mount(TranscriptPanel);
    await resolveList(wrapper);

    expect(wrapper.text()).toContain("无头浏览器获取抖音用户视频列表失败");
    expect(wrapper.findAll(".lib-card")).toHaveLength(0);
  });

  it("卸载文案页时终止当前批量提取，不再请求后续条目", async () => {
    resolvePlaylist.mockResolvedValue({ items: ITEMS, platform: "douyin" });
    let releaseStream;
    readTranscriptStream.mockImplementationOnce(() => new Promise((resolve) => { releaseStream = resolve; }));
    const wrapper = mount(TranscriptPanel);
    await resolveList(wrapper);
    await wrapper.findAll(".lib-card")[0].trigger("click");
    await wrapper.findAll(".lib-card")[1].trigger("click");
    await wrapper.get("#btn-tx-batch-start").trigger("click");
    await flushPromises();

    wrapper.unmount();
    releaseStream();
    await flushPromises();
    expect(fetchTranscriptExtract).toHaveBeenCalledTimes(1);
    expect(fetchTranscriptExtract.mock.calls[0][1].aborted).toBe(true);
  });

  it("批量提取进行中点击取消：不再启动后续条目，保留已完成部分并恢复可再次启动", async () => {
    resolvePlaylist.mockResolvedValue({ items: ITEMS, platform: "douyin" });
    // 第一条的流悬起，便于中途取消；第二条不应被启动
    let releaseStream;
    const gate = new Promise((resolve) => { releaseStream = resolve; });
    readTranscriptStream.mockImplementationOnce(() => gate);
    readTranscriptStream.mockImplementation(async (_resp, onEvent) => {
      onEvent({ step: 3, result: true, text: "文案乙", timestamped_text: "文案乙", srt: "", source: "douyin", title: "标题乙" });
    });
    const wrapper = mount(TranscriptPanel);
    await resolveList(wrapper);

    await wrapper.findAll(".lib-card")[0].trigger("click");
    await wrapper.findAll(".lib-card")[1].trigger("click");
    await wrapper.get("#btn-tx-batch-start").trigger("click");
    await flushPromises();

    // 第一条流进行中时点击取消
    await wrapper.get("#btn-tx-batch-cancel").trigger("click");
    expect(wrapper.text()).toContain("正在取消…");

    // 放行第一条后，循环应因取消而中断，不再启动第二条
    releaseStream();
    await flushPromises();
    expect(fetchTranscriptExtract).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain("已取消");
    expect(wrapper.findAll(".batch-result")).toHaveLength(0);
    // 取消后按钮恢复可用，可重新发起
    expect(wrapper.get("#btn-tx-batch-start").attributes("disabled")).toBeUndefined();
  });
});
