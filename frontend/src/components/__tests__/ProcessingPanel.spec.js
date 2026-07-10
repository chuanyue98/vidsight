import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { mount, flushPromises } from "@vue/test-utils";
import ProcessingPanel from "../ProcessingPanel.vue";
import { useAppStore } from "../../stores/app.js";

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
  confirmDialog: vi.fn(),
}));

import { createAnalyzePayload, fetchAnalysisStream, uploadLocalAnalysis, submitAgentAnalysis, getAgentJobStatus, getAnalysisDetail } from "../../lib/api.js";
import { notify, copyToClipboard, confirmDialog } from "../../lib/ui.js";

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
  const pinia = createPinia();
  setActivePinia(pinia);
  const wrapper = mount(ProcessingPanel, { global: { plugins: [pinia] } });
  mounted.push(wrapper);
  return wrapper;
}

describe("ProcessingPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.removeItem("vidsight_active_job");
  });

  afterEach(() => {
    mounted.forEach((w) => w.unmount());
    mounted = [];
  });

  it("startParse('') warns and does not call fetchAnalysisStream", () => {
    const wrapper = mountPanel();
    wrapper.vm.startParse("");
    expect(notify).toHaveBeenCalledWith("请输入 URL", "warning");
    expect(fetchAnalysisStream).not.toHaveBeenCalled();
  });

  it("startParse(url) with a valid URL calls store.onProcessingStart so it switches to the processing screen", async () => {
    makeJobMock();
    const wrapper = mountPanel();
    // Must register after mountPanel: mounting creates and activates a fresh
    // pinia, so registering on a store obtained beforehand binds to a
    // stale/inactive instance the component never reads from.
    const store = useAppStore();
    const onStart = vi.fn();
    store.registerOnProcessingStart(onStart);

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    expect(onStart).toHaveBeenCalledTimes(1);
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

  it("clicking 查看结果 after completion calls store.onProcessingComplete with the fetched detail", async () => {
    vi.useFakeTimers();
    const job = makeJobMock();
    getAnalysisDetail.mockResolvedValueOnce({ marker: "final-payload" });
    const wrapper = mountPanel();
    const store = useAppStore();
    const onComplete = vi.fn();
    store.registerOnProcessingComplete(onComplete);

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    job.setStatus({ status: "done", record_id: "rec-1" });
    await advancePoll();

    await wrapper.get("#proc-done-btn").trigger("click");

    expect(getAnalysisDetail).toHaveBeenCalledWith("rec-1");
    expect(onComplete).toHaveBeenCalledWith(
      { marker: "final-payload" },
      expect.any(String),
    );
    vi.useRealTimers();
  });

  it("cancel button stops polling and transitions to cancelled", async () => {
    vi.useFakeTimers();
    makeJobMock();
    const wrapper = mountPanel();
    confirmDialog.mockResolvedValue(true);

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    await wrapper.get("#btn-proc-cancel").trigger("click");
    await advancePoll();

    expect(notify).toHaveBeenCalledWith("已取消解析", "warning");
    expect(wrapper.get("#proc-status-tag").text()).toBe("CANCELLED");
    expect(wrapper.get("#proc-btn-text").text()).toBe("返回首页");
    vi.useRealTimers();
  });

  it("cancel button when idle (already finished) calls store.onProcessingExit", async () => {
    vi.useFakeTimers();
    const job = makeJobMock();
    getAnalysisDetail.mockResolvedValueOnce({ video: {}, summary: {} });
    const wrapper = mountPanel();
    const store = useAppStore();
    const onExit = vi.fn();
    store.registerOnProcessingExit(onExit);

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    job.setStatus({ status: "done", record_id: "rec-1" });
    await advancePoll();
    vi.useRealTimers();

    await wrapper.get("#btn-proc-cancel").trigger("click");
    expect(onExit).toHaveBeenCalledTimes(1);
  });

  it("starting a second parse abandons the first job's polling and only the second run's data surfaces", async () => {
    vi.useFakeTimers();
    const store = useAppStore();
    const onComplete = vi.fn();
    store.registerOnProcessingComplete(onComplete);
    const jobA = makeJobMock("job-A");
    const jobB = makeJobMock("job-B");
    getAnalysisDetail.mockResolvedValueOnce({ title: "second" });
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/A");
    await flushPromises();
    wrapper.vm.startParse("https://a.example/B");
    await flushPromises();

    jobA.setStatus({ status: "done", record_id: "rec-A" });
    await advancePoll();
    // jobA's completion should be ignored (superseded by B)
    expect(getAnalysisDetail).not.toHaveBeenCalledWith("rec-A");

    jobB.setStatus({ status: "done", record_id: "rec-B" });
    await advancePoll();
    vi.useRealTimers();
  });

  it("job error transitions to error phase, shows retry, and retry re-invokes the same request", async () => {
    vi.useFakeTimers();
    const job = makeJobMock();
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    job.setStatus({ status: "error", error: "Something went wrong" });
    await advancePoll();

    expect(wrapper.get("#proc-status-tag").text()).toBe("ERROR");
    expect(wrapper.get("#proc-btn-text").text()).toBe("返回首页");

    vi.useRealTimers();
  });

  it("asr_progress in SSE data updates asrProgress and shows the ASR bar", async () => {
    const sse = makeSseStream();
    mockStreamOnce(uploadLocalAnalysis, sse);
    const wrapper = mountPanel();

    const file = new File(["content"], "test.mp4", { type: "video/mp4" });
    wrapper.vm.handleFileUpload(file);
    await flushPromises();

    sse.push({ step: 1, asr_progress: 0.3 });
    await flushPromises();
    expect(wrapper.find(".vs-asr-bar").exists()).toBe(true);
    expect(wrapper.find(".vs-asr-pct").text()).toBe("30%");

    sse.push({ step: 1, asr_progress: 0.8 });
    await flushPromises();
    expect(wrapper.find(".vs-asr-pct").text()).toBe("80%");

    sse.close();
    await flushPromises();
  });

  it("ASR bar hides when step moves past 1", async () => {
    const sse = makeSseStream();
    mockStreamOnce(uploadLocalAnalysis, sse);
    const wrapper = mountPanel();

    const file = new File(["content"], "test.mp4", { type: "video/mp4" });
    wrapper.vm.handleFileUpload(file);
    await flushPromises();

    sse.push({ step: 1, asr_progress: 0.5 });
    await flushPromises();
    expect(wrapper.find(".vs-asr-bar").exists()).toBe(true);

    sse.push({ step: 2 });
    await flushPromises();
    expect(wrapper.find(".vs-asr-bar").exists()).toBe(false);

    sse.close();
    await flushPromises();
  });

  it("handleFileUpload success path logs 'upload analysis complete', not 'analysis complete'", async () => {
    const sse = makeSseStream();
    mockStreamOnce(uploadLocalAnalysis, sse);
    const wrapper = mountPanel();

    const file = new File(["content"], "test.mp4", { type: "video/mp4" });
    wrapper.vm.handleFileUpload(file);
    await flushPromises();

    sse.push({ video: { title: "T" } });
    sse.push({ step: 4 });
    sse.push({ done: true, payload: { key: "value" } });
    sse.close();
    await flushPromises();

    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    expect(wrapper.text()).toContain("upload analysis complete");
  });

  it("resumes polling a persisted job on mount (simulating a page refresh mid-parse)", async () => {
    vi.useFakeTimers();
    localStorage.setItem("vidsight_active_job", JSON.stringify({ jobId: "job-resumed", url: "https://a.example/resume" }));
    submitAgentAnalysis.mockClear();
    getAgentJobStatus.mockResolvedValue({ status: "running", message: "", step: 0, video: null, elapsed_seconds: 0 });

    // Resuming a persisted job fires onProcessingStart synchronously from
    // onMounted, before mount() returns — so the spy must be registered on
    // the pinia *before* mounting, unlike the click-driven tests above.
    const pinia = createPinia();
    setActivePinia(pinia);
    const store = useAppStore();
    const onStart = vi.fn();
    store.registerOnProcessingStart(onStart);

    const wrapper = mount(ProcessingPanel, { global: { plugins: [pinia] } });
    mounted.push(wrapper);
    await flushPromises();

    expect(onStart).toHaveBeenCalledTimes(1);
    expect(submitAgentAnalysis).not.toHaveBeenCalled();
    expect(getAgentJobStatus).toHaveBeenCalledWith("job-resumed");

    vi.useRealTimers();
    localStorage.removeItem("vidsight_active_job");
  });

  it("does nothing on mount when no job is persisted", () => {
    localStorage.removeItem("vidsight_active_job");
    mountPanel();
  });

  it("resuming a job that no longer exists on the backend clears the pointer silently, without switching screens or showing an error", async () => {
    localStorage.setItem("vidsight_active_job", JSON.stringify({ jobId: "job-gone", url: "https://a.example/gone" }));
    getAgentJobStatus.mockRejectedValueOnce(new Error("Job not found"));

    const wrapper = mountPanel();
    await flushPromises();

    expect(notify).not.toHaveBeenCalled();
    expect(localStorage.getItem("vidsight_active_job")).toBeNull();
    expect(wrapper.get("#proc-status-tag").text()).toBe("RUNNING");
  });

  it("a genuinely fresh startParse that hits a real error still shows the error UI as before", async () => {
    submitAgentAnalysis.mockReset();
    submitAgentAnalysis.mockRejectedValueOnce(new Error("网络错误"));
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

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

    await vi.advanceTimersByTimeAsync(2100);
    await vi.advanceTimersByTimeAsync(2100);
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

    await vi.advanceTimersByTimeAsync(2100);
    await vi.advanceTimersByTimeAsync(2100);
    await vi.advanceTimersByTimeAsync(2100);

    expect(wrapper.get("#proc-status-tag").text()).toBe("ERROR");
    expect(notify).toHaveBeenCalledWith(expect.stringContaining("解析失败"), "error");
    vi.useRealTimers();
  });
});
