import { fetchJson } from "./api.js";

export const listAgentJobs = (limit, offset, signal) =>
  fetchJson(`/api/agent/jobs?limit=${limit}&offset=${offset}`, { signal }, "读取任务列表失败");

function postAction(id, action, fallback) {
  return fetchJson(`/api/agent/jobs/${encodeURIComponent(id)}/${action}`, { method: "POST" }, fallback);
}

export const pauseAgentJob = (id) => postAction(id, "pause", "暂停任务失败");
export const resumeAgentJob = (id) => postAction(id, "resume", "继续任务失败");
export const retryAgentJob = (id) => postAction(id, "retry", "重试任务失败");

export function cancellationFeedback(result, label = "任务") {
  if (result.status === "cancelled") return [`已取消${label}`, "warning"];
  if (result.status === "done") return [result.message || "任务已完成，结果已保存。", "success"];
  return [result.message || "服务端尚未确认取消，请查看任务状态。", "warning"];
}
