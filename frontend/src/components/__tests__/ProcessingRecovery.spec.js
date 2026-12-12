import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia } from "pinia";
import { flushPromises, mount } from "@vue/test-utils";
import ProcessingPanel from "../ProcessingPanel.vue";
import { cancelAgentJob, submitAgentAnalysis, getAgentJobStatus, getAnalysisDetail } from "../../lib/api.js";
import { notify } from "../../lib/ui.js";

vi.mock("../../lib/api.js", () => ({
  cancelAgentJob: vi.fn(), createAnalyzePayload: (url) => ({ url }),
  submitAgentAnalysis: vi.fn(), getAgentJobStatus: vi.fn(), getAnalysisDetail: vi.fn(),
}));
vi.mock("../../lib/ui.js", () => ({ notify: vi.fn(), confirmDialog: async () => true }));

const key = "vidsight_active_job";
const saved = () => JSON.parse(localStorage.getItem(key));
const done = { status: "done", record_id: "saved" };
const running = { status: "running", step: 1 };
const [a, b, c] = ["https://example.com/a", "https://example.com/b", "https://example.com/c"];
let wrapper;
let other;
const cancelKey = "vidsight_cancel_batch";
const leaseKey = "vidsight_batch_lock";
const openPanel = () => mount(ProcessingPanel, { global: { plugins: [createPinia()] } });
function panel() {
  wrapper?.unmount();
  wrapper = openPanel();
  return wrapper;
}

function simulateLocks() {
  let tail = Promise.resolve();
  let pending = 0;
  const request = vi.fn((name, options, callback) => {
    if (options.ifAvailable && pending) return Promise.resolve(callback(null));
    pending++;
    tail = tail.then(() => {
      if (!options.signal?.aborted) return callback({ name });
    }).finally(() => { pending--; });
    return tail;
  });
  vi.stubGlobal("navigator", { locks: { request } });
  return request;
}

function storageChanged(key) {
  window.dispatchEvent(new StorageEvent("storage", { key, newValue: localStorage.getItem(key) }));
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetAllMocks();
  localStorage.removeItem(key);
  getAgentJobStatus.mockResolvedValue(running);
  getAnalysisDetail.mockResolvedValue({ video: { id: "saved" } });
  submitAgentAnalysis.mockImplementation(async ({ url }) => ({ job_id: `id-${url}` }));
});
afterEach(() => {
  wrapper?.unmount();
  other?.unmount();
  wrapper = other = null;
  vi.unstubAllGlobals();
  localStorage.removeItem(cancelKey);
  localStorage.removeItem(leaseKey);
  localStorage.removeItem(key);
  vi.useRealTimers();
});

describe("任务恢复与取消", () => {
  it("刷新时断网不丢失 ID；网络恢复只查询原任务", async () => {
    localStorage.setItem(key, JSON.stringify({ jobId: "before-refresh", url: a }));
    getAgentJobStatus.mockRejectedValue(new TypeError("Failed to fetch"));
    panel();
    await vi.advanceTimersByTimeAsync(4500);
    expect(saved().jobId).toBe("before-refresh");
    expect(wrapper.get("#proc-retry-btn").text()).toContain("立即重连");
    getAgentJobStatus.mockResolvedValueOnce(done);
    window.dispatchEvent(new Event("online"));
    await flushPromises();
    expect(getAgentJobStatus.mock.calls.at(-1)[0]).toBe("before-refresh");
    expect(submitAgentAnalysis).not.toHaveBeenCalled();
    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    expect(saved()).toBeNull();
  });

  it("恢复时只有明确过期的任务才静默清除", async () => {
    localStorage.setItem(key, JSON.stringify({ jobId: "missing", url: a }));
    getAgentJobStatus.mockRejectedValueOnce(Object.assign(new Error("已过期"), { status: 404 }));
    panel();
    await flushPromises();
    expect(saved()).toBeNull();
    expect(wrapper.emitted("start")).toBeUndefined();
  });

  it("读取结果失败后重连不重复提交", async () => {
    getAgentJobStatus.mockResolvedValue(done);
    getAnalysisDetail.mockRejectedValue(new TypeError("断网"));
    panel().vm.startParse(a);
    await vi.advanceTimersByTimeAsync(4500);
    expect(saved().url).toBe(a);
    getAnalysisDetail.mockResolvedValue({ video: { id: "saved" } });
    await wrapper.get("#proc-retry-btn").trigger("click");
    await flushPromises();
    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    expect(submitAgentAnalysis).toHaveBeenCalledTimes(1);
  });

  it("收到服务端取消确认后才报告已取消", async () => {
    let resolve;
    cancelAgentJob.mockReturnValueOnce(new Promise((r) => { resolve = r; }));
    panel().vm.startParse(a);
    await flushPromises();
    await wrapper.get("#btn-proc-cancel").trigger("click");
    await flushPromises();
    expect(wrapper.get("#proc-status-title").text()).toBe("正在取消");
    expect(notify).not.toHaveBeenCalled();
    expect(saved().url).toBe(a);
    resolve({ status: "cancelled" });
    await flushPromises();
    expect(wrapper.get("#proc-status-title").text()).toBe("已取消");
    expect(saved()).toBeNull();
  });

  it("取消失败恢复轮询；服务端已保存时展示结果，不诱导重试", async () => {
    cancelAgentJob.mockRejectedValueOnce(new Error("断网")).mockResolvedValueOnce(done);
    panel().vm.startParse(a);
    await flushPromises();
    await wrapper.get("#btn-proc-cancel").trigger("click");
    await flushPromises();
    expect(saved().url).toBe(a);
    expect(getAgentJobStatus).toHaveBeenCalledTimes(2);
    expect(notify).toHaveBeenCalledWith(expect.stringContaining("未能确认取消"), "warning");
    await wrapper.get("#btn-proc-cancel").trigger("click");
    await flushPromises();
    expect(getAnalysisDetail).toHaveBeenCalledWith("saved");
    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    expect(wrapper.get("#proc-retry-btn").isVisible()).toBe(false);
  });

  it("切换任务不取消服务端任务，迟到的响应不能盖掉新任务", async () => {
    let resolve;
    getAgentJobStatus.mockReturnValueOnce(new Promise((r) => { resolve = r; }))
      .mockResolvedValueOnce({ status: "paused", extract_only: true });
    panel().vm.startJob("old");
    wrapper.vm.startJob("new");
    resolve(done);
    await flushPromises();
    expect(saved().jobId).toBe("new");
    expect(wrapper.get("#proc-status-title").text()).toBe("已暂停");
    expect(wrapper.findAll(".vs-step")).toHaveLength(4);
    expect(getAnalysisDetail).not.toHaveBeenCalled();
    expect(cancelAgentJob).not.toHaveBeenCalled();
  });

  it("批量刷新恢复当前项、待提交项和之前的失败项，重试只提交失败项且保留原文模式", async () => {
    getAgentJobStatus.mockResolvedValueOnce({ status: "error", error: "提取失败" });
    panel().vm.startBatchParse([a, b, c], { extractOnly: true });
    await flushPromises();
    expect(wrapper.get("#proc-batch-label").text()).toBe("批量 2/3");
    expect(saved().url).toBe(b);
    getAgentJobStatus.mockResolvedValue(done);
    panel();
    await flushPromises();
    expect(submitAgentAnalysis.mock.calls.map(([payload]) => payload.url)).toEqual([a, b, c]);
    expect(saved()).toBeNull();
    await wrapper.get("#proc-retry-btn").trigger("click");
    await flushPromises();
    expect(submitAgentAnalysis.mock.calls.map(([payload]) => payload.url)).toEqual([a, b, c, a]);
    expect(submitAgentAnalysis.mock.calls.every(([payload]) => payload.extract_only)).toBe(true);
  });

  it("批量提交断网时保留待提交项，刷新不会盲目重复提交", async () => {
    submitAgentAnalysis.mockRejectedValueOnce(new TypeError("断网"));
    panel().vm.startBatchParse([a, b]);
    await flushPromises();
    expect(saved().blocked).toBe(true);
    panel();
    await flushPromises();
    expect(submitAgentAnalysis).toHaveBeenCalledTimes(1);
    expect(wrapper.get("#proc-retry-btn").text()).toContain("重试当前项并继续");
    getAgentJobStatus.mockResolvedValue(done);
    await wrapper.get("#proc-retry-btn").trigger("click");
    await flushPromises();
    expect(submitAgentAnalysis.mock.calls.map(([payload]) => payload.url)).toEqual([a, a, b]);
    expect(saved()).toBeNull();
  });

  it("提交尚未响应时刷新只暂停，旧版无编号快照也不会重提", async () => {
    submitAgentAnalysis.mockReturnValueOnce(new Promise(() => {}));
    panel().vm.startBatchParse([a, b]);
    await flushPromises();
    expect(saved().blocked).toBe(true);
    const legacy = saved();
    delete legacy.blocked;
    delete legacy.batch.id;
    localStorage.setItem(key, JSON.stringify(legacy));
    panel();
    await flushPromises();
    expect(wrapper.get("#proc-status-tag").text()).toBe("PAUSED");
    expect(saved().batch.pending[0].url).toBe(b);
    expect(submitAgentAnalysis).toHaveBeenCalledTimes(1);
  });

  it("收到编号前取消并刷新，不重提，迟到的编号仍可用于取消且不覆盖新任务", async () => {
    let accept;
    submitAgentAnalysis.mockReturnValueOnce(new Promise((resolve) => { accept = resolve; }));
    cancelAgentJob.mockResolvedValueOnce({ status: "cancelled" });
    panel().vm.startBatchParse([a, b]);
    await flushPromises();
    await wrapper.get("#btn-proc-cancel").trigger("click");
    await flushPromises();
    expect(saved()).toBeNull();
    panel().vm.startJob("new");
    await flushPromises();
    accept({ job_id: "late" });
    await flushPromises();
    expect(cancelAgentJob).toHaveBeenCalledExactlyOnceWith("late");
    expect(saved().jobId).toBe("new");
    expect(submitAgentAnalysis).toHaveBeenCalledTimes(1);
  });

  it("两个空白窗口同时发起批次，只有一个窗口能提交", async () => {
    simulateLocks();
    panel();
    other = openPanel();
    wrapper.vm.startBatchParse([a, b]);
    other.vm.startBatchParse([a, b]);
    await flushPromises();
    expect(submitAgentAnalysis).toHaveBeenCalledExactlyOnceWith({ url: a });
    expect(saved().batch.total).toBe(2);
    expect(notify).toHaveBeenCalledWith(expect.stringContaining("执行权"), "warning");
  });

  it("未收到编号时其他窗口取消，执行页在通知到达前关闭也不会重提", async () => {
    simulateLocks();
    submitAgentAnalysis.mockReturnValueOnce(new Promise(() => {}));
    panel().vm.startBatchParse([a, b]);
    await flushPromises();
    other = openPanel();
    await other.get("#btn-proc-cancel").trigger("click");
    await flushPromises();
    wrapper.unmount();
    wrapper = null;
    await flushPromises();
    expect(saved()).toBeNull();
    expect(other.get("#proc-status-tag").text()).toBe("CANCELLED");
    expect(cancelAgentJob).not.toHaveBeenCalled();
    expect(submitAgentAnalysis).toHaveBeenCalledTimes(1);
  });

  it("两个窗口只有持锁者轮询，接管后重新读取已推进的队列", async () => {
    const request = simulateLocks();
    panel().vm.startBatchParse([a, b, c]);
    await flushPromises();
    other = openPanel();
    await flushPromises();
    expect(request).toHaveBeenCalledTimes(2);
    expect(other.get("#proc-status-tag").text()).toBe("WAITING");
    expect(getAgentJobStatus).toHaveBeenCalledTimes(1);
    getAgentJobStatus.mockResolvedValueOnce(done);
    await vi.advanceTimersByTimeAsync(1600);
    expect(saved().url).toBe(b);
    getAgentJobStatus.mockResolvedValue(done);
    wrapper.unmount();
    wrapper = null;
    await flushPromises();
    expect(submitAgentAnalysis.mock.calls.map(([payload]) => payload.url)).toEqual([a, b, c]);
    expect(other.get("#proc-status-tag").text()).toBe("DONE");
    expect(saved()).toBeNull();
  });

  it("多个窗口同时恢复同一快照，排队拿锁时批次已完成就不再重放", async () => {
    simulateLocks();
    localStorage.setItem(key, JSON.stringify({ jobId: "original", url: a,
      batch: { total: 2, pending: [{ url: b }], succeeded: 0, failed: [] } }));
    getAgentJobStatus.mockResolvedValue(done);
    panel();
    other = openPanel();
    await flushPromises();
    expect(getAgentJobStatus.mock.calls.map(([id]) => id)).toEqual(["original", `id-${b}`]);
    expect(submitAgentAnalysis).toHaveBeenCalledExactlyOnceWith({ url: b });
    expect(saved()).toBeNull();
  });

  it("其他窗口查看单个任务不会覆盖批次，取消由执行窗口发送一次", async () => {
    simulateLocks();
    panel().vm.startBatchParse([a, b]);
    await flushPromises();
    other = openPanel();
    other.vm.startJob("another");
    await flushPromises();
    expect(saved().url).toBe(a);
    await other.get(".vs-procbar").get("button").trigger("click");
    cancelAgentJob.mockResolvedValue({ status: "cancelled" });
    await other.get("#btn-proc-cancel").trigger("click");
    await flushPromises();
    expect(localStorage.getItem(cancelKey)).toBe(saved().batch.id);
    storageChanged(cancelKey);
    await flushPromises();
    expect(cancelAgentJob).toHaveBeenCalledExactlyOnceWith(`id-${a}`);
    expect(submitAgentAnalysis).toHaveBeenCalledTimes(1);
    expect(saved()).toBeNull();
    expect(other.get("#proc-status-tag").text()).toBe("END");
  });

  it("跨窗口取消通知晚于轮询返回，也不会继续提交下一项", async () => {
    panel().vm.startBatchParse([a, b]);
    await flushPromises();
    other = openPanel();
    await other.get("#btn-proc-cancel").trigger("click");
    await flushPromises();
    getAgentJobStatus.mockResolvedValue(done);
    await vi.advanceTimersByTimeAsync(1600);
    expect(submitAgentAnalysis).toHaveBeenCalledTimes(1);
    expect(saved()).toBeNull();
  });

  it("真实刷新时 pagehide 释放租约，新页面可立即接管已确认的任务", async () => {
    vi.stubGlobal("navigator", {});
    panel().vm.startBatchParse([a, b]);
    await flushPromises();
    window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: false }));
    expect(localStorage.getItem(leaseKey)).toBeNull();
    getAgentJobStatus.mockResolvedValue(done);
    other = openPanel();
    await flushPromises();
    expect(submitAgentAnalysis.mock.calls.map(([payload]) => payload.url)).toEqual([a, b]);
    expect(saved()).toBeNull();
  });

  it("无 Web Locks 时续租并检查执行权，失去执行权的旧轮询不能提交或覆盖进度", async () => {
    vi.stubGlobal("navigator", {});
    panel().vm.startBatchParse([a, b]);
    await flushPromises();
    const first = JSON.parse(localStorage.getItem(leaseKey));
    await vi.advanceTimersByTimeAsync(5000);
    expect(JSON.parse(localStorage.getItem(leaseKey)).until).toBeGreaterThan(first.until);
    localStorage.setItem(leaseKey, JSON.stringify({ owner: "other", until: Date.now() + 15000 }));
    getAgentJobStatus.mockResolvedValue(done);
    await vi.advanceTimersByTimeAsync(1500);
    expect(saved().url).toBe(a);
    expect(submitAgentAnalysis).toHaveBeenCalledTimes(1);
  });

  it("在任务中心取消当前项也会停止队列", async () => {
    getAgentJobStatus.mockResolvedValue({ status: "cancelled" });
    panel().vm.startBatchParse([a, b]);
    await flushPromises();
    expect(saved()).toBeNull();
    expect(submitAgentAnalysis).toHaveBeenCalledTimes(1);
  });

  it("批量后台处理时切换查看另一任务，刷新仍然排完原队列", async () => {
    panel().vm.startBatchParse([a, b]);
    await flushPromises();
    wrapper.vm.startJob("other");
    await flushPromises();
    expect(saved().backgroundBatch.url).toBe(a);
    getAgentJobStatus.mockImplementation(async (id) => id === "other" ? running : done);
    panel();
    await flushPromises();
    expect(submitAgentAnalysis.mock.calls.map(([payload]) => payload.url)).toEqual([a, b]);
    expect(saved().jobId).toBe("other");
    expect(saved().backgroundBatch).toBeUndefined();
    expect(cancelAgentJob).not.toHaveBeenCalled();
  });
});
