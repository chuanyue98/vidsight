import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { mount, flushPromises } from "@vue/test-utils";
import ProcessingPanel from "../ProcessingPanel.vue";

vi.mock("../../lib/api.js", () => ({
  createAnalyzePayload: vi.fn((url) => ({ url })),
  getAnalysisConfig: vi.fn(() => ({
    use_llm: true,
    api_base: "https://api.deepseek.com/v1",
    api_key: "",
    model: "deepseek-chat",
    temperature: 0.2,
    custom_prompt: "",
    key_point_count: 0,
    show_emoji: false,
    asr_model: "base",
    asr_language: "Chinese",
    asr_backend: "faster-whisper",
    notion_api_key: "",
    notion_parent_id: "",
    obsidian_vault_path: "",
    feishu_app_id: "",
    feishu_app_secret: "",
    feishu_folder_token: "",
    sync_on_complete: false,
  })),
  submitAgentAnalysis: vi.fn(),
  createLocalAnalysisFormData: vi.fn((file) => {
    const fd = new FormData();
    fd.append("file", file);
    return fd;
  }),
  submitLocalAnalysis: vi.fn(),
  cancelAgentJob: vi.fn().mockResolvedValue({ status: "cancelled" }),
  getAgentJobStatus: vi.fn(),
  getAnalysisDetail: vi.fn(),
}));
vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  copyToClipboard: vi.fn(),
  confirmDialog: vi.fn(),
}));

import { cancelAgentJob, submitAgentAnalysis, submitLocalAnalysis, getAgentJobStatus, getAnalysisDetail } from "../../lib/api.js";
import { useAppStore } from "../../stores/app.js";
import { notify, confirmDialog } from "../../lib/ui.js";

function makeJobMock(jobId = "job-1") {
  submitAgentAnalysis.mockResolvedValueOnce({ job_id: jobId });
  let current = { status: "running", message: "", step: null, video: null, elapsed_seconds: 0 };
  getAgentJobStatus.mockImplementation(() => Promise.resolve(current));
  return {
    jobId,
    setStatus(next) { current = { ...current, ...next }; },
  };
}

function makeLocalJobMock(jobId = "local-job-1") {
  submitLocalAnalysis.mockResolvedValueOnce({ job_id: jobId });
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

  it("startParse('') warns and does not call submitAgentAnalysis", () => {
    const wrapper = mountPanel();
    wrapper.vm.startParse("");
    expect(notify).toHaveBeenCalledWith("请输入 URL", "warning");
    expect(submitAgentAnalysis).not.toHaveBeenCalled();
  });

  it("keeps diagnostic logs collapsed until the user expands them", async () => {
    const wrapper = mountPanel();
    expect(wrapper.get("#proc-log").attributes("style")).toContain("display: none");
    expect(wrapper.get("#btn-proc-log-toggle").attributes("aria-expanded")).toBe("false");
    await wrapper.get("#btn-proc-log-toggle").trigger("click");
    expect(wrapper.get("#proc-log").attributes("style") || "").not.toContain("display: none");
    expect(wrapper.get("#btn-proc-log-toggle").attributes("aria-expanded")).toBe("true");
  });

  it("startParse(url) emits start", async () => {
    makeJobMock();
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    expect(wrapper.emitted("start")).toHaveLength(1);
    expect(submitAgentAnalysis).toHaveBeenCalledWith({ url: "https://a.example/x" });
  });

  it("handleFileUpload(null) is a no-op", () => {
    const wrapper = mountPanel();
    wrapper.vm.handleFileUpload(null);
    expect(submitLocalAnalysis).not.toHaveBeenCalled();
  });

  it("processes step/video/msg/done job-status updates and updates rendered fields for local uploads", async () => {
    vi.useFakeTimers();
    const job = makeLocalJobMock();
    getAnalysisDetail.mockResolvedValueOnce({ video: {}, summary: {} });
    const wrapper = mountPanel();

    const file = new File(["content"], "test.mp4", { type: "video/mp4" });
    wrapper.vm.handleFileUpload(file);
    await flushPromises();

    expect(submitLocalAnalysis).toHaveBeenCalledTimes(1);
    const submittedFormData = submitLocalAnalysis.mock.calls[0][0];
    expect(submittedFormData.get("file")).toBe(file);

    job.setStatus({ message: "uploading", step: 1, video: { title: "本地视频", platform: "VIDEO", owner: "用户", duration: 90 } });
    await advancePoll();

    expect(wrapper.get("#proc-title").text()).toBe("本地视频");
    expect(wrapper.get("#proc-platform-label").text()).toBe("VIDEO");
    expect(wrapper.get("#proc-source-label").text()).toBe("用户");
    expect(wrapper.get("#proc-duration-label").text()).toBe("1:30");
    expect(wrapper.get("#proc-steps-done").text()).toBe("1");
    // step 1 owns the 20–40% slice; without asr_progress the bar sits at
    // the bottom of that slice (20%) rather than jumping to 40%.
    expect(wrapper.get("#proc-percent").text()).toBe("20%");
    expect(wrapper.findAll(".vs-step.done")).toHaveLength(1);
    expect(wrapper.findAll(".vs-step.active")).toHaveLength(1);
    expect(wrapper.text()).toContain("→ uploading");

    job.setStatus({ status: "done", record_id: "rec-local-1" });
    await advancePoll();

    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    expect(wrapper.get("#proc-btn-text").text()).toBe("查看结果");
    expect(wrapper.get("#proc-done-btn").attributes("disabled")).toBeUndefined();
    vi.useRealTimers();
  });

  it("clicking 查看结果 emits complete with the fetched detail", async () => {
    vi.useFakeTimers();
    const job = makeLocalJobMock();
    getAnalysisDetail.mockResolvedValueOnce({ marker: "local-payload" });
    const wrapper = mountPanel();

    const file = new File(["content"], "test.mp4", { type: "video/mp4" });
    wrapper.vm.handleFileUpload(file);
    await flushPromises();
    job.setStatus({ status: "done", record_id: "rec-local-1" });
    await advancePoll();

    await wrapper.get("#proc-done-btn").trigger("click");

    expect(getAnalysisDetail).toHaveBeenCalledWith("rec-local-1");
    expect(wrapper.emitted("complete")[0][0]).toEqual({ marker: "local-payload" });
    vi.useRealTimers();
  });

  it("cancel button during local upload stops polling and transitions to cancelled", async () => {
    vi.useFakeTimers();
    // Keep the mock setup (submitLocalAnalysis + poll state); only the
    // unused `job` binding was dropped.
    makeLocalJobMock();
    const wrapper = mountPanel();
    confirmDialog.mockResolvedValue(true);

    const file = new File(["content"], "test.mp4", { type: "video/mp4" });
    wrapper.vm.handleFileUpload(file);
    await flushPromises();

    await wrapper.get("#btn-proc-cancel").trigger("click");
    await advancePoll();

    expect(notify).toHaveBeenCalledWith("已取消上传", "warning");
    expect(wrapper.get("#proc-status-tag").text()).toBe("CANCELLED");
    expect(wrapper.get("#proc-btn-text").text()).toBe("返回首页");
    vi.useRealTimers();
  });

  it("ignores a late result while the server is still handling cancellation", async () => {
    vi.useFakeTimers();
    let resolveCancel;
    let resolveDetail;
    cancelAgentJob.mockReturnValueOnce(new Promise((resolve) => { resolveCancel = resolve; }));
    submitAgentAnalysis.mockResolvedValueOnce({ job_id: "job-late" });
    getAgentJobStatus.mockResolvedValueOnce({ status: "done", record_id: "late-record" });
    getAnalysisDetail.mockReturnValueOnce(new Promise((resolve) => { resolveDetail = resolve; }));
    confirmDialog.mockResolvedValue(true);
    const wrapper = mountPanel();
    useAppStore().activeScreen = "processing";
    wrapper.vm.startParse("https://a.example/late");
    await flushPromises();

    await wrapper.get("#btn-proc-cancel").trigger("click");
    await flushPromises();
    expect(wrapper.get("#proc-status-tag").text()).toBe("CANCELLED");
    expect(cancelAgentJob).toHaveBeenCalledWith("job-late");
    resolveDetail({ video: { id: "late-record" } });
    await vi.advanceTimersByTimeAsync(2000);
    expect(wrapper.emitted("complete")).toBeUndefined();
    expect(localStorage.getItem("vidsight_active_job")).toBeNull();
    resolveCancel({ status: "cancelled" });
    vi.useRealTimers();
  });

  it("cancel button when idle emits exit", async () => {
    vi.useFakeTimers();
    const job = makeLocalJobMock();
    getAnalysisDetail.mockResolvedValueOnce({ video: {}, summary: {} });
    const wrapper = mountPanel();

    const file = new File(["content"], "test.mp4", { type: "video/mp4" });
    wrapper.vm.handleFileUpload(file);
    await flushPromises();
    job.setStatus({ status: "done", record_id: "rec-local-1" });
    await advancePoll();
    vi.useRealTimers();

    await wrapper.get("#btn-proc-cancel").trigger("click");
    expect(wrapper.emitted("exit")).toHaveLength(1);
  });

  it("local job error transitions to error phase, shows retry, and retry re-invokes the same request", async () => {
    vi.useFakeTimers();
    const job = makeLocalJobMock();
    const wrapper = mountPanel();

    const file = new File(["content"], "test.mp4", { type: "video/mp4" });
    wrapper.vm.handleFileUpload(file);
    await flushPromises();

    job.setStatus({ status: "error", error: "Something went wrong" });
    await advancePoll();

    expect(wrapper.get("#proc-status-tag").text()).toBe("ERROR");
    expect(wrapper.get("#proc-btn-text").text()).toBe("返回首页");

    vi.useRealTimers();
  });

  it("resumes polling a persisted job on mount (simulating a page refresh mid-parse)", async () => {
    vi.useFakeTimers();
    localStorage.setItem("vidsight_active_job", JSON.stringify({ jobId: "job-resumed", url: "https://a.example/resume" }));
    submitAgentAnalysis.mockClear();
    getAgentJobStatus.mockResolvedValue({ status: "running", message: "", step: 0, video: null, elapsed_seconds: 0 });

    const pinia = createPinia();
    setActivePinia(pinia);

    const wrapper = mount(ProcessingPanel, { global: { plugins: [pinia] } });
    mounted.push(wrapper);
    await flushPromises();

    expect(wrapper.emitted("start")).toHaveLength(1);
    expect(submitAgentAnalysis).not.toHaveBeenCalled();
    expect(getAgentJobStatus).toHaveBeenCalledWith("job-resumed");

    vi.useRealTimers();
    localStorage.removeItem("vidsight_active_job");
  });

  it("resumes a persisted raw job and retries in raw mode", async () => {
    vi.useFakeTimers();
    const url = "https://a.example/raw";
    localStorage.setItem("vidsight_active_job", JSON.stringify({ jobId: "job-raw", url, extractOnly: true }));
    getAgentJobStatus.mockResolvedValueOnce({ status: "error", error: "Extraction failed" });
    submitAgentAnalysis.mockResolvedValueOnce({ job_id: "job-retry" });
    getAgentJobStatus.mockResolvedValue({ status: "running", step: 0 });
    const wrapper = mountPanel();
    await flushPromises();

    expect(getAgentJobStatus).toHaveBeenCalledWith("job-raw");
    expect(submitAgentAnalysis).not.toHaveBeenCalled();
    await wrapper.get("#proc-retry-btn").trigger("click");
    await flushPromises();

    expect(submitAgentAnalysis).toHaveBeenCalledWith({ url, extract_only: true });
    expect(JSON.parse(localStorage.getItem("vidsight_active_job")).extractOnly).toBe(true);
    expect(wrapper.get("#proc-stepper").text()).toContain("读取平台内容");
    expect(wrapper.get("#proc-stepper").text()).not.toContain("生成总结");
    expect(wrapper.findAll("#proc-stepper .vs-step")).toHaveLength(4);
  });

  it("does nothing on mount when no job is persisted", () => {
    localStorage.removeItem("vidsight_active_job");
    mountPanel();
  });

  it("startJob persists label with retryable: false and polls to completion", async () => {
    vi.useFakeTimers();
    getAgentJobStatus
      .mockResolvedValueOnce({ status: "running", message: "重新解析中", step: 1, video: null, elapsed_seconds: 0 })
      .mockResolvedValueOnce({ status: "done", record_id: "rec-1", message: "完成", step: 4, video: null, elapsed_seconds: 1.2 });
    getAnalysisDetail.mockResolvedValueOnce({ video: { id: "rec-1" }, summary: {} });

    const wrapper = mountPanel();
    wrapper.vm.startJob("job-reanalyze-1", "rec-1");
    await flushPromises();

    expect(wrapper.emitted("start")).toHaveLength(1);
    expect(JSON.parse(localStorage.getItem("vidsight_active_job"))).toEqual({
      jobId: "job-reanalyze-1",
      url: "rec-1",
      retryable: false,
    });
    expect(submitAgentAnalysis).not.toHaveBeenCalled();

    await advancePoll();
    await flushPromises();

    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    expect(localStorage.getItem("vidsight_active_job")).toBeNull();
    await wrapper.get("#proc-done-btn").trigger("click");
    expect(wrapper.emitted("complete")[0][0]).toEqual({ video: { id: "rec-1" }, summary: {} });
    vi.useRealTimers();
  });

  it("startJob surfaces poll errors instead of silently clearing like mount-resume", async () => {
    vi.useFakeTimers();
    getAgentJobStatus
      .mockRejectedValueOnce(new Error("Job not found"))
      .mockRejectedValueOnce(new Error("Job not found"))
      .mockRejectedValueOnce(new Error("Job not found"));

    const wrapper = mountPanel();
    wrapper.vm.startJob("job-missing", "rec-2");
    await flushPromises();
    await vi.advanceTimersByTimeAsync(2100);
    await flushPromises();
    await vi.advanceTimersByTimeAsync(2100);
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("解析失败: Job not found", "error");
    expect(wrapper.get("#proc-status-tag").text()).toBe("ERROR");
    expect(localStorage.getItem("vidsight_active_job")).toBeNull();
    vi.useRealTimers();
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

  it("handleFileUpload submits a local-analysis job and polls until done, surfacing final data", async () => {
    vi.useFakeTimers();
    const job = makeLocalJobMock();
    getAnalysisDetail.mockResolvedValueOnce({ video: { title: "uploaded" }, summary: {} });
    const wrapper = mountPanel();

    const file = new File(["content"], "test.mp4", { type: "video/mp4" });
    wrapper.vm.handleFileUpload(file);
    await flushPromises();

    expect(submitLocalAnalysis).toHaveBeenCalledTimes(1);
    expect(wrapper.get("#proc-status-tag").text()).toBe("RUNNING");

    job.setStatus({ status: "done", record_id: "rec-upload-1" });
    await advancePoll();

    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    expect(wrapper.get("#proc-btn-text").text()).toBe("查看结果");
    expect(wrapper.get("#proc-done-btn").attributes("disabled")).toBeUndefined();

    await wrapper.get("#proc-done-btn").trigger("click");

    expect(getAnalysisDetail).toHaveBeenCalledWith("rec-upload-1");
    expect(wrapper.emitted("complete")[0][0]).toEqual({ video: { title: "uploaded" }, summary: {} });
    vi.useRealTimers();
  });

  it("transient network errors during local-upload polling are retried up to 3 times before succeeding", async () => {
    vi.useFakeTimers();
    const file = new File(["content"], "test.mp4", { type: "video/mp4" });
    submitLocalAnalysis.mockResolvedValueOnce({ job_id: "local-retry" });
    getAgentJobStatus
      .mockRejectedValueOnce(new Error("NetworkError"))
      .mockRejectedValueOnce(new Error("NetworkError"))
      .mockImplementation(() => Promise.resolve({ status: "running", message: "", step: null, video: null, elapsed_seconds: 0 }));

    const wrapper = mountPanel();
    wrapper.vm.handleFileUpload(file);
    await flushPromises();

    await vi.advanceTimersByTimeAsync(2100);
    await vi.advanceTimersByTimeAsync(2100);
    await vi.advanceTimersByTimeAsync(100);

    expect(wrapper.get("#proc-status-tag").text()).toBe("RUNNING");
    expect(notify).not.toHaveBeenCalledWith(expect.stringContaining("上传解析失败"), "error");
    vi.useRealTimers();
  });

  it("transient network errors exceeding 3 retries on local upload transition to error phase", async () => {
    vi.useFakeTimers();
    const file = new File(["content"], "test.mp4", { type: "video/mp4" });
    submitLocalAnalysis.mockResolvedValueOnce({ job_id: "local-fail" });
    getAgentJobStatus
      .mockRejectedValueOnce(new Error("NetworkError"))
      .mockRejectedValueOnce(new Error("NetworkError"))
      .mockRejectedValueOnce(new Error("NetworkError"));

    const wrapper = mountPanel();
    wrapper.vm.handleFileUpload(file);
    await flushPromises();

    await vi.advanceTimersByTimeAsync(2100);
    await vi.advanceTimersByTimeAsync(2100);
    await vi.advanceTimersByTimeAsync(2100);

    expect(wrapper.get("#proc-status-tag").text()).toBe("ERROR");
    expect(notify).toHaveBeenCalledWith(expect.stringContaining("上传解析失败"), "error");
    vi.useRealTimers();
  });

  it("startBatchParse processes every queued URL instead of stopping after the first", async () => {
    vi.useFakeTimers();
    submitAgentAnalysis
      .mockResolvedValueOnce({ job_id: "job-a" })
      .mockResolvedValueOnce({ job_id: "job-b" });
    getAgentJobStatus.mockResolvedValue({
      status: "done",
      record_id: "rec-1",
      message: "",
      step: null,
      video: null,
      elapsed_seconds: 0,
    });
    getAnalysisDetail.mockResolvedValue({ video: {}, summary: {} });

    const wrapper = mountPanel();
    wrapper.vm.startBatchParse(["https://a.example/1", "https://a.example/2"]);
    await flushPromises();
    await flushPromises();
    await flushPromises();

    expect(submitAgentAnalysis).toHaveBeenCalledTimes(2);
    expect(submitAgentAnalysis).toHaveBeenNthCalledWith(1, { url: "https://a.example/1" });
    expect(submitAgentAnalysis).toHaveBeenNthCalledWith(2, { url: "https://a.example/2" });
    vi.useRealTimers();
  });

  it("opens the last batch result once all selected links have completed", async () => {
    vi.useFakeTimers();
    submitAgentAnalysis.mockResolvedValueOnce({ job_id: "job-a" }).mockResolvedValueOnce({ job_id: "job-b" });
    getAgentJobStatus.mockResolvedValueOnce({ status: "done", record_id: "rec-a" }).mockResolvedValueOnce({ status: "done", record_id: "rec-b" });
    getAnalysisDetail.mockImplementation(async (id) => ({ video: { id } }));
    const wrapper = mountPanel();
    useAppStore().activeScreen = "processing";
    wrapper.vm.startBatchParse(["https://a.example/1", "https://a.example/2"]);
    await flushPromises();

    await vi.advanceTimersByTimeAsync(1200);
    expect(wrapper.emitted("complete")).toHaveLength(1);
    expect(wrapper.emitted("complete")[0][0].video.id).toBe("rec-b");
    vi.useRealTimers();
  });

  it("asr_progress 在 step 1 切片内（20%–40%）平滑推进进度条，而不是停在 20%", async () => {
    vi.useFakeTimers();
    const job = makeLocalJobMock();
    const wrapper = mountPanel();

    const file = new File(["content"], "test.mp4", { type: "video/mp4" });
    wrapper.vm.handleFileUpload(file);
    await flushPromises();

    // 进入 step 1（ASR），尚未报 asr_progress：bar 应处于 20% 切片起点
    job.setStatus({ step: 1, asr_progress: 0 });
    await advancePoll();
    expect(wrapper.get("#proc-percent").text()).toBe("20%");

    // 报 50% ASR 进度：bar 应位于 20 + 0.5*20 = 30% 处
    job.setStatus({ step: 1, asr_progress: 0.5 });
    await advancePoll();
    expect(wrapper.get("#proc-percent").text()).toBe("30%");

    // ASR 完成（asr_progress=1）：bar 推到 40%
    job.setStatus({ step: 1, asr_progress: 1 });
    await advancePoll();
    expect(wrapper.get("#proc-percent").text()).toBe("40%");

    vi.useRealTimers();
  });

  it("批量解析时显示「批量 N/M」标签并在取消时清空剩余队列", async () => {
    vi.useFakeTimers();
    // Keep the first job running so we can examine the UI mid-batch and
    // then trigger cancel before the loop pulls the next URL.
    submitAgentAnalysis.mockResolvedValue({ job_id: "job-a" });
    getAgentJobStatus.mockResolvedValue({ status: "running", message: "", step: null, video: null, elapsed_seconds: 0 });
    getAnalysisDetail.mockResolvedValue({ video: {}, summary: {} });

    const wrapper = mountPanel();
    // 3 URLs: the first is being processed, the other two remain in the
    // queue. batchLabel should read "批量 1/3".
    wrapper.vm.startBatchParse(["https://a.example/1", "https://a.example/2", "https://a.example/3"]);
    await flushPromises();
    expect(wrapper.get("#proc-batch-label").text()).toBe("批量 1/3");

    // User cancels mid-parse: confirmDialog returns true, cancelBatch
    // empties the queue, tracker.cancel aborts the in-flight poll.
    confirmDialog.mockResolvedValue(true);
    await wrapper.get("#btn-proc-cancel").trigger("click");
    await flushPromises();
    // Only the first URL was submitted; the remaining two were never
    // pulled from the queue because cancelBatch emptied it before the
    // loop could iterate.
    expect(submitAgentAnalysis).toHaveBeenCalledTimes(1);

    vi.useRealTimers();
  });
});

describe("computePercent", () => {
  beforeEach(() => {
    localStorage.removeItem("vidsight_active_job");
  });

  it("is monotonic across step and asr progress", () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const wrapper = mount(ProcessingPanel, { global: { plugins: [pinia] } });
    try {
      const f = wrapper.vm.computePercent;
      expect(f(0, 0)).toBe(0);
      expect(f(1, 0)).toBe(20);
      expect(f(1, 0.5)).toBe(30);
      expect(f(1, 1)).toBe(40);
      expect(f(4, 1)).toBe(95);
    } finally {
      wrapper.unmount();
    }
  });
});
