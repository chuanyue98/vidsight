import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import JobCenter from "../JobCenter.vue";
import { cancelAgentJob, fetchJson } from "../../lib/api.js";
import { confirmDialog, notify } from "../../lib/ui.js";

vi.mock("../../lib/api.js", () => ({ cancelAgentJob: vi.fn(), fetchJson: vi.fn() }));
vi.mock("../../lib/ui.js", () => ({ confirmDialog: vi.fn(), notify: vi.fn() }));

const items = [
  { id: "one", status: "running", label: "上传文件", can_cancel: true },
  { id: "two", status: "done", video: { title: "已保存" }, record_id: "rec", media_status: "failed" },
  { id: "three", status: "queued", queue_position: 2, can_pause: true, can_cancel: false },
  { id: "four", status: "paused", can_resume: true },
  { id: "five/a", status: "error", error: "没有字幕", label: "提取示例", can_retry: true, extract_only: true },
  { id: "six", status: "cancelled", can_retry: false },
];
let wrapper;
const button = (label) => wrapper.findAll("button").find((el) => el.text() === label);

beforeEach(async () => {
  vi.useFakeTimers();
  vi.resetAllMocks();
  fetchJson.mockResolvedValue({ items, total: items.length });
  wrapper = mount(JobCenter, { attachTo: document.body });
  await flushPromises();
});
afterEach(() => {
  wrapper.unmount();
  vi.useRealTimers();
});

describe("任务中心", () => {
  it("按能力展示操作，并向外发送打开记录和跟踪任务事件", async () => {
    expect(fetchJson.mock.calls[0][0]).toBe("/api/agent/jobs?limit=20&offset=0");
    const rows = wrapper.findAll("article");
    expect(rows[1].text()).toContain("已完成");
    expect(rows[1].text()).toContain("归档失败");
    expect(rows[2].text()).toContain("第 2 位");
    expect(rows[2].text()).not.toContain("取消");
    expect(rows[4].text()).toContain("没有字幕");
    expect(rows[5].text()).not.toContain("重试");
    await button("查看进度").trigger("click");
    expect(wrapper.emitted("track")).toEqual([["one", "上传文件"]]);
    await button("打开记录").trigger("click");
    expect(wrapper.emitted("open-record")).toEqual([["rec"]]);
    expect(wrapper.emitted("close")).toHaveLength(2);
  });

  it.each([["暂停", "three/pause"], ["继续", "four/resume"], ["重试", "five%2Fa/retry"]])("%s 只请求该任务", async (label, path) => {
    fetchJson.mockResolvedValueOnce({ job_id: "retry", message: "请求成功" });
    await button(label).trigger("click");
    await flushPromises();
    expect(fetchJson).toHaveBeenCalledWith(`/api/agent/jobs/${path}`, { method: "POST" }, expect.any(String));
    if (label === "重试") expect(wrapper.emitted("track")).toEqual([["retry", "提取示例"]]);
    else expect(notify).toHaveBeenCalledWith("请求成功", "success");
  });

  it("取消需确认，记录已保存时不能提示已取消", async () => {
    confirmDialog.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    cancelAgentJob.mockResolvedValue({ status: "done", message: "记录已保存" });
    await button("取消").trigger("click");
    await flushPromises();
    expect(cancelAgentJob).not.toHaveBeenCalled();
    await button("取消").trigger("click");
    await flushPromises();
    expect(cancelAgentJob).toHaveBeenCalledWith("one");
    expect(notify).toHaveBeenCalledWith("记录已保存", "success");
  });

  it("刷新断网仍显示旧任务，恢复后可翻页，关闭时中止刷新", async () => {
    fetchJson.mockRejectedValueOnce(new Error("断网")).mockResolvedValueOnce({ items, total: 21 });
    await vi.advanceTimersByTimeAsync(5000);
    expect(wrapper.get('[role="alert"]').text()).toContain("断网");
    expect(wrapper.findAll("article")).toHaveLength(6);
    await vi.advanceTimersByTimeAsync(5000);
    expect(wrapper.find('[role="alert"]').exists()).toBe(false);
    fetchJson.mockReturnValueOnce(new Promise(() => {}));
    await button("下一页").trigger("click");
    const [path, { signal }] = fetchJson.mock.calls.at(-1);
    expect(path).toMatch(/offset=20$/);
    await wrapper.get('button[aria-label="关闭任务中心"]').trigger("keydown", { key: "Escape" });
    expect(wrapper.emitted("close")).toHaveLength(1);
    wrapper.unmount();
    expect(signal.aborted).toBe(true);
  });
});
