import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import ProcessingPanel from "../ProcessingPanel.vue";
import { processingBridge } from "../../lib/processingBridge.js";

vi.mock("../../lib/api.js", () => ({
  createAnalyzePayload: vi.fn((url) => ({ url })),
  fetchAnalysisStream: vi.fn(),
  uploadLocalAnalysis: vi.fn(),
  submitAgentAnalysis: vi.fn(),
  getAgentJobStatus: vi.fn(),
  getAnalysisDetail: vi.fn(),
}));
vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  copyToClipboard: vi.fn(),
}));

import { createAnalyzePayload, fetchAnalysisStream, uploadLocalAnalysis, submitAgentAnalysis, getAgentJobStatus, getAnalysisDetail } from "../../lib/api.js";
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

function makeJobMock(jobId = "job-1") {
  submitAgentAnalysis.mockResolvedValueOnce({ job_id: jobId });
  let current = { status: "running", message: "", step: null, video: null, elapsed_seconds: 0 };
  getAgentJobStatus.mockImplementation(() => Promise.resolve(current));
  return {
    jobId,
    setStatus(next) { current = { ...current, ...next }; },
  };
}

async function advancePoll() {
  await vi.advanceTimersByTimeAsync(1600);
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
    localStorage.removeItem("vidsight_active_job");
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

  it("startParse(url) with a valid URL calls processingBridge.onStart so it switches to the processing screen", async () => {
    makeJobMock();
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    expect(processingBridge.onStart).toHaveBeenCalledTimes(1);
    expect(submitAgentAnalysis).toHaveBeenCalledWith({ url: "https://a.example/x" });
  });

  it("handleFileUpload(null) is a no-op", () => {
    const wrapper = mountPanel();
    wrapper.vm.handleFileUpload(null);
    expect(uploadLocalAnalysis).not.toHaveBeenCalled();
  });

  it("processes step/video/msg/done job-status updates and updates rendered fields", async () => {
    vi.useFakeTimers();
    const job = makeJobMock();
    getAnalysisDetail.mockResolvedValueOnce({ video: {}, summary: {} });
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    job.setStatus({ message: "fetching page", step: 1, video: { title: "示例标题", platform: "bilibili", owner: "up主", duration: 125 } });
    await advancePoll();

    expect(wrapper.get("#proc-title").text()).toBe("示例标题");
    expect(wrapper.get("#proc-platform-label").text()).toBe("bilibili");
    expect(wrapper.get("#proc-source-label").text()).toBe("up主");
    expect(wrapper.get("#proc-duration-label").text()).toBe("2:05");
    expect(wrapper.get("#proc-steps-done").text()).toBe("2");
    expect(wrapper.get("#proc-percent").text()).toBe("40%");
    expect(wrapper.findAll(".vs-step.done")).toHaveLength(1);
    expect(wrapper.findAll(".vs-step.active")).toHaveLength(1);
    expect(wrapper.text()).toContain("→ fetching page");

    job.setStatus({ status: "done", record_id: "rec-1" });
    await advancePoll();

    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    expect(wrapper.get("#proc-btn-text").text()).toBe("查看结果");
    expect(wrapper.get("#proc-done-btn").attributes("disabled")).toBeUndefined();
    vi.useRealTimers();
  });

  it("clicking 查看结果 after completion calls processingBridge.onComplete with the fetched detail", async () => {
    vi.useFakeTimers();
    const job = makeJobMock();
    getAnalysisDetail.mockResolvedValueOnce({ marker: "final-payload" });
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    job.setStatus({ status: "done", record_id: "rec-1" });
    await advancePoll();

    await wrapper.get("#proc-done-btn").trigger("click");

    expect(getAnalysisDetail).toHaveBeenCalledWith("rec-1");
    expect(processingBridge.onComplete).toHaveBeenCalledWith(
      { marker: "final-payload" },
      expect.any(String),
    );
    vi.useRealTimers();
  });

  it("cancel button stops polling and transitions to cancelled", async () => {
    vi.useFakeTimers();
    makeJobMock();
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    await wrapper.get("#btn-proc-cancel").trigger("click");
    await advancePoll();

    expect(notify).toHaveBeenCalledWith("已取消解析", "warning");
    expect(wrapper.get("#proc-status-tag").text()).toBe("CANCELLED");
    expect(wrapper.get("#proc-btn-text").text()).toBe("返回首页");
    vi.useRealTimers();
  });

  it("cancel button when idle (already finished) calls processingBridge.onExit", async () => {
    vi.useFakeTimers();
    const job = makeJobMock();
    getAnalysisDetail.mockResolvedValueOnce({ marker: "x" });
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    job.setStatus({ status: "done", record_id: "rec-1" });
    await advancePoll();

    await wrapper.get("#btn-proc-cancel").trigger("click");

    expect(processingBridge.onExit).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });

  it("starting a second parse abandons the first job's polling and only the second run's data surfaces", async () => {
    vi.useFakeTimers();
    const first = makeJobMock("job-1");
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/first");
    await flushPromises();

    const second = makeJobMock("job-2");
    wrapper.vm.startParse("https://b.example/second");
    await flushPromises();

    first.setStatus({ video: { title: "不该出现的标题" } });
    second.setStatus({ video: { title: "第二次的标题", platform: "youtube", owner: "o2", duration: 10 } });
    await advancePoll();

    expect(wrapper.get("#proc-title").text()).toBe("第二次的标题");
    expect(notify).not.toHaveBeenCalledWith(expect.stringContaining("解析失败"), "error");
    vi.useRealTimers();
  });

  it("job error transitions to error phase, shows retry, and retry re-invokes the same request", async () => {
    vi.useFakeTimers();
    const first = makeJobMock("job-1");
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    first.setStatus({ status: "error", error: "上游解析失败" });
    await advancePoll();

    expect(wrapper.get("#proc-status-tag").text()).toBe("ERROR");
    expect(notify).toHaveBeenCalledWith("解析失败: 上游解析失败", "error");
    expect(wrapper.find("#proc-retry-btn").isVisible()).toBe(true);
    expect(wrapper.find("#proc-copy-log-btn").isVisible()).toBe(true);

    makeJobMock("job-2");
    await wrapper.get("#proc-retry-btn").trigger("click");
    await flushPromises();

    expect(submitAgentAnalysis).toHaveBeenCalledTimes(2);
    expect(createAnalyzePayload).toHaveBeenLastCalledWith("https://a.example/x");
    vi.useRealTimers();
  });

  it("copy-log button warns when log is empty (fresh mount, nothing logged yet)", async () => {
    const wrapper = mountPanel();

    await wrapper.get("#proc-copy-log-btn").trigger("click");

    expect(notify).toHaveBeenCalledWith("暂无日志可复制", "warning");
    expect(copyToClipboard).not.toHaveBeenCalled();
  });

  it("copy-log button copies joined text when log has entries", async () => {
    vi.useFakeTimers();
    const job = makeJobMock();
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    job.setStatus({ status: "error", error: "boom" });
    await advancePoll();

    await wrapper.get("#proc-copy-log-btn").trigger("click");
    expect(copyToClipboard).toHaveBeenCalledTimes(1);
    const copiedText = copyToClipboard.mock.calls[0][0];
    expect(copiedText.length).toBeGreaterThan(0);
    vi.useRealTimers();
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

  it("handleFileUpload clears a stale URL-job resume pointer left by an in-flight/abandoned URL parse", async () => {
    // Simulate: a URL parse is actively polling (its job id is persisted for
    // resume), then the user switches to uploading a local file instead,
    // abandoning the URL job's poll loop. The old resume pointer must not
    // survive, or a later refresh would incorrectly try to resume it.
    makeJobMock("job-url");
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/url-job");
    await flushPromises();
    expect(localStorage.getItem("vidsight_active_job")).not.toBeNull();

    const sse = makeSseStream();
    mockStreamOnce(uploadLocalAnalysis, sse);
    wrapper.vm.handleFileUpload(new File(["x"], "clip.mp4"));
    await flushPromises();

    expect(localStorage.getItem("vidsight_active_job")).toBeNull();

    sse.push({ done: true, payload: { ok: true } });
    sse.close();
    await flushPromises();
  });

  it("resumes polling a persisted job on mount (simulating a page refresh mid-parse)", async () => {
    vi.useFakeTimers();
    localStorage.setItem("vidsight_active_job", JSON.stringify({ jobId: "job-resumed", url: "https://a.example/resumed" }));
    const job = makeJobMock("job-resumed");
    getAnalysisDetail.mockResolvedValueOnce({ marker: "resumed-payload" });

    const wrapper = mountPanel();
    await flushPromises();

    expect(processingBridge.onStart).toHaveBeenCalledTimes(1);
    expect(submitAgentAnalysis).not.toHaveBeenCalled();
    // Preflight probe: called without signal
    expect(getAgentJobStatus).toHaveBeenCalledWith("job-resumed");

    job.setStatus({ status: "done", record_id: "rec-1" });
    await advancePoll();

    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    vi.useRealTimers();
    localStorage.removeItem("vidsight_active_job");
  });

  it("does nothing on mount when no job is persisted", () => {
    localStorage.removeItem("vidsight_active_job");
    mountPanel();
    expect(processingBridge.onStart).not.toHaveBeenCalled();
  });

  it("resuming a job that no longer exists on the backend clears the pointer silently, without switching screens or showing an error", async () => {
    localStorage.setItem("vidsight_active_job", JSON.stringify({ jobId: "job-gone", url: "https://a.example/gone" }));
    getAgentJobStatus.mockRejectedValueOnce(new Error("Job not found"));

    const wrapper = mountPanel();
    await flushPromises();

    expect(processingBridge.onStart).not.toHaveBeenCalled();
    expect(notify).not.toHaveBeenCalled();
    expect(localStorage.getItem("vidsight_active_job")).toBeNull();
    // The screen should stay in its untouched initial state, not the running/error UI.
    expect(wrapper.get("#proc-status-tag").text()).toBe("RUNNING");
  });

  it("a genuinely fresh startParse that hits a real error still shows the error UI as before", async () => {
    // Reset first: earlier tests' makeJobMock() may leave an unconsumed
    // queued resolved-value on this mock (e.g. resume tests never call
    // submitAgentAnalysis at all), which would otherwise be dequeued ahead
    // of the rejection set up below.
    submitAgentAnalysis.mockReset();
    submitAgentAnalysis.mockRejectedValueOnce(new Error("网络错误"));
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    expect(processingBridge.onStart).toHaveBeenCalledTimes(1);
    expect(notify).toHaveBeenCalledWith("解析失败: 网络错误", "error");
    expect(wrapper.get("#proc-status-tag").text()).toBe("ERROR");
  });

  it("transient network errors during polling are retried up to 3 times before succeeding", async () => {
    vi.useFakeTimers();
    submitAgentAnalysis.mockResolvedValueOnce({ job_id: "job-1" });
    getAgentJobStatus
      .mockRejectedValueOnce(new Error("NetworkError"))
      .mockRejectedValueOnce(new Error("NetworkError"))
      .mockImplementation(() => Promise.resolve({ status: "running", message: "", step: null, video: null, elapsed_seconds: 0 }));

    const wrapper = mountPanel();
    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    // 1st poll: getAgentJobStatus rejects → retry sleep (2000ms)
    await vi.advanceTimersByTimeAsync(2100);
    // 2nd poll: getAgentJobStatus rejects → retry sleep (2000ms)
    await vi.advanceTimersByTimeAsync(2100);
    // 3rd poll: getAgentJobStatus resolves → back to normal polling
    await vi.advanceTimersByTimeAsync(100);

    expect(wrapper.get("#proc-status-tag").text()).toBe("RUNNING");
    expect(notify).not.toHaveBeenCalledWith(expect.stringContaining("解析失败"), "error");
    vi.useRealTimers();
  });

  it("transient network errors exceeding 3 retries transition to error phase", async () => {
    vi.useFakeTimers();
    submitAgentAnalysis.mockResolvedValueOnce({ job_id: "job-2" });
    getAgentJobStatus
      .mockRejectedValueOnce(new Error("NetworkError"))
      .mockRejectedValueOnce(new Error("NetworkError"))
      .mockRejectedValueOnce(new Error("NetworkError"));

    const wrapper = mountPanel();
    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    // 1st retry (2000ms)
    await vi.advanceTimersByTimeAsync(2100);
    // 2nd retry (2000ms)
    await vi.advanceTimersByTimeAsync(2100);
    // 3rd retry → exceeds limit → error phase
    await vi.advanceTimersByTimeAsync(2100);

    expect(wrapper.get("#proc-status-tag").text()).toBe("ERROR");
    expect(notify).toHaveBeenCalledWith(expect.stringContaining("解析失败"), "error");
    vi.useRealTimers();
  });
});
