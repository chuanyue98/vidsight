import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import ProcessingPanel from "../ProcessingPanel.vue";
import { processingBridge } from "../../lib/processingBridge.js";

vi.mock("../../lib/api.js", () => ({
  createAnalyzePayload: vi.fn((url) => ({ url })),
  fetchAnalysisStream: vi.fn(),
  uploadLocalAnalysis: vi.fn(),
}));
vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  copyToClipboard: vi.fn(),
}));

import { createAnalyzePayload, fetchAnalysisStream, uploadLocalAnalysis } from "../../lib/api.js";
import { notify, copyToClipboard } from "../../lib/ui.js";

// 构造一个可手动 push 事件、且在 abort signal 触发时自动 error 的 SSE 流，
// 模拟真实 fetch 的行为：signal.abort() 会让挂起的 reader.read() 以
// AbortError 拒绝（jsdom/Node 的 ReadableStream 不会自动帮我们做这件事，
// 因为这里没有真实网络请求，所以要手动接线）。
function makeSseStream() {
  let controllerRef;
  const stream = new ReadableStream({
    start(controller) {
      controllerRef = controller;
    },
  });
  const encoder = new TextEncoder();
  return {
    body: stream,
    push(obj) {
      controllerRef.enqueue(encoder.encode(`data: ${JSON.stringify(obj)}\n\n`));
    },
    close() {
      controllerRef.close();
    },
    wireAbort(signal) {
      signal.addEventListener("abort", () => {
        controllerRef.error(Object.assign(new Error("The operation was aborted"), { name: "AbortError" }));
      });
    },
  };
}

function mockStreamOnce(mockFn, sse) {
  mockFn.mockImplementationOnce((...args) => {
    const signal = args[args.length - 1];
    sse.wireAbort(signal);
    return Promise.resolve({ body: sse.body });
  });
}

let mounted = [];
function mountPanel() {
  const wrapper = mount(ProcessingPanel);
  mounted.push(wrapper);
  return wrapper;
}

describe("ProcessingPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    processingBridge.onStart = vi.fn();
    processingBridge.onComplete = vi.fn();
    processingBridge.onExit = vi.fn();
  });

  afterEach(() => {
    mounted.forEach((w) => w.unmount());
    mounted = [];
    processingBridge.onStart = null;
    processingBridge.onComplete = null;
    processingBridge.onExit = null;
  });

  it("startParse('') warns and does not call fetchAnalysisStream", () => {
    const wrapper = mountPanel();
    wrapper.vm.startParse("");
    expect(notify).toHaveBeenCalledWith("请输入 URL", "warning");
    expect(fetchAnalysisStream).not.toHaveBeenCalled();
    expect(processingBridge.onStart).not.toHaveBeenCalled();
  });

  it("startParse(url) with a valid URL calls processingBridge.onStart so legacy switches to the processing screen", async () => {
    const sse = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, sse);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    expect(processingBridge.onStart).toHaveBeenCalledTimes(1);
  });

  it("handleFileUpload(null) is a no-op", () => {
    const wrapper = mountPanel();
    wrapper.vm.handleFileUpload(null);
    expect(uploadLocalAnalysis).not.toHaveBeenCalled();
  });

  it("processes step/video/msg/done events and updates rendered fields", async () => {
    const sse = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, sse);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    sse.push({ msg: "fetching page" });
    sse.push({ step: 1 });
    sse.push({ video: { title: "示例标题", platform: "bilibili", owner: "up主", duration: 125 } });
    await flushPromises();

    expect(wrapper.get("#proc-title").text()).toBe("示例标题");
    expect(wrapper.get("#proc-platform-label").text()).toBe("bilibili");
    expect(wrapper.get("#proc-source-label").text()).toBe("up主");
    expect(wrapper.get("#proc-duration-label").text()).toBe("2:05");
    expect(wrapper.get("#proc-steps-done").text()).toBe("2");
    expect(wrapper.get("#proc-percent").text()).toBe("40%");
    expect(wrapper.findAll(".vs-step.done")).toHaveLength(1);
    expect(wrapper.findAll(".vs-step.active")).toHaveLength(1);
    expect(wrapper.text()).toContain("→ fetching page");

    sse.push({ done: true, payload: { video: {}, summary: {} } });
    sse.close();
    await flushPromises();

    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    expect(wrapper.get("#proc-btn-text").text()).toBe("查看结果");
    expect(wrapper.get("#proc-done-btn").attributes("disabled")).toBeUndefined();
  });

  it("clicking 查看结果 after completion calls processingBridge.onComplete with final data", async () => {
    const sse = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, sse);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    sse.push({ done: true, payload: { marker: "final-payload" } });
    sse.close();
    await flushPromises();

    await wrapper.get("#proc-done-btn").trigger("click");

    expect(processingBridge.onComplete).toHaveBeenCalledWith(
      { marker: "final-payload" },
      expect.any(String),
    );
  });

  it("cancel button aborts the in-flight stream and transitions to cancelled", async () => {
    const sse = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, sse);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    await wrapper.get("#btn-proc-cancel").trigger("click");
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("已取消解析", "warning");
    expect(wrapper.get("#proc-status-tag").text()).toBe("CANCELLED");
    expect(wrapper.get("#proc-btn-text").text()).toBe("返回首页");
  });

  it("cancel button when idle (already finished) calls processingBridge.onExit", async () => {
    const sse = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, sse);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    sse.push({ done: true, payload: { marker: "x" } });
    sse.close();
    await flushPromises();

    await wrapper.get("#btn-proc-cancel").trigger("click");

    expect(processingBridge.onExit).toHaveBeenCalledTimes(1);
  });

  it("starting a second parse aborts the first run and only the second run's data surfaces", async () => {
    const first = makeSseStream();
    const second = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, first);
    mockStreamOnce(fetchAnalysisStream, second);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/first");
    await flushPromises();

    wrapper.vm.startParse("https://b.example/second");
    await flushPromises();

    second.push({ video: { title: "第二次的标题", platform: "youtube", owner: "o2", duration: 10 } });
    await flushPromises();

    expect(wrapper.get("#proc-title").text()).toBe("第二次的标题");
    expect(notify).not.toHaveBeenCalledWith(expect.stringContaining("解析失败"), "error");
  });

  it("stream error transitions to error phase, shows retry, and retry re-invokes the same request", async () => {
    const first = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, first);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    first.push({ error: "上游解析失败" });
    await flushPromises();

    expect(wrapper.get("#proc-status-tag").text()).toBe("ERROR");
    expect(notify).toHaveBeenCalledWith("解析失败: 上游解析失败", "error");
    expect(wrapper.find("#proc-retry-btn").isVisible()).toBe(true);
    expect(wrapper.find("#proc-copy-log-btn").isVisible()).toBe(true);

    const second = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, second);
    await wrapper.get("#proc-retry-btn").trigger("click");
    await flushPromises();

    expect(fetchAnalysisStream).toHaveBeenCalledTimes(2);
    expect(createAnalyzePayload).toHaveBeenLastCalledWith("https://a.example/x");
  });

  it("copy-log button warns when log is empty (fresh mount, nothing logged yet)", async () => {
    const wrapper = mountPanel();

    await wrapper.get("#proc-copy-log-btn").trigger("click");

    expect(notify).toHaveBeenCalledWith("暂无日志可复制", "warning");
    expect(copyToClipboard).not.toHaveBeenCalled();
  });

  it("copy-log button copies joined text when log has entries", async () => {
    const sse = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, sse);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    sse.push({ error: "boom" });
    await flushPromises();

    await wrapper.get("#proc-copy-log-btn").trigger("click");
    expect(copyToClipboard).toHaveBeenCalledTimes(1);
    const copiedText = copyToClipboard.mock.calls[0][0];
    expect(copiedText.length).toBeGreaterThan(0);
  });

  it("handleFileUpload success path logs 'upload analysis complete', not 'analysis complete'", async () => {
    const sse = makeSseStream();
    mockStreamOnce(uploadLocalAnalysis, sse);
    const wrapper = mountPanel();

    wrapper.vm.handleFileUpload(new File(["x"], "clip.mp4"));
    await flushPromises();
    sse.push({ done: true, payload: { ok: true } });
    sse.close();
    await flushPromises();

    expect(wrapper.text()).toContain("upload analysis complete");
    expect(wrapper.text()).not.toContain("✓ analysis complete");
  });
});
