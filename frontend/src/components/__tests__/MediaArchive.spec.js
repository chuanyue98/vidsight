import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { enableAutoUnmount, flushPromises, mount } from "@vue/test-utils";
import WorkbenchPlayer from "../WorkbenchPlayer.vue";
import { fetchJson } from "../../lib/api.js";
import { confirmDialog } from "../../lib/ui.js";

vi.mock("../../lib/api.js", () => ({ fetchJson: vi.fn() }));
vi.mock("../../lib/ui.js", () => ({ confirmDialog: vi.fn() }));
enableAutoUnmount(afterEach);
beforeEach(() => { vi.useFakeTimers(); vi.resetAllMocks(); });
afterEach(() => vi.useRealTimers());
const data = (status) => ({
  video: { id: "site:1", content_type: "video", media_url: "https://example.org/clip.mp4" },
  archive: status === "idle" ? null : { files: [{ type: "video", path: "/static/archives/example/video.mp4" }] },
  media_archive: { kind: "video", status, can_remove: status === "saved", size_bytes: 4096 },
});
const render = (status) => mount(WorkbenchPlayer, { props: { videoId: "site:1", data: data(status) } });

it("saves media and polls without asking for another analysis", async () => {
  fetchJson.mockResolvedValueOnce({ status: "pending" }).mockResolvedValueOnce({ status: "saved", size_bytes: 4096 });
  const w = render("idle");
  await w.get(".media-archive button").trigger("click");
  await flushPromises();
  expect(w.text()).toContain("正在保存");
  await vi.advanceTimersByTimeAsync(1500);
  expect(fetchJson.mock.calls.map(([path, options]) => [path, options.method])).toEqual([
    ["/api/media-archive/site%3A1", "POST"], ["/api/media-archive/site%3A1", "GET"],
  ]);
  expect(w.emitted("refresh")).toEqual([["site:1"]]);
});

it("does not load an online source when an archive is missing until explicitly requested", async () => {
  const w = render("missing");
  expect(w.find("video").exists()).toBe(false);
  expect(w.text()).toContain("本地副本缺失");
  await w.findAll("button").find(b => b.text() === "尝试在线播放").trigger("click");
  expect(w.get("video").attributes("src")).toBe("https://example.org/clip.mp4");
});

it("requires confirmation and ignores a stale confirmation after navigation", async () => {
  let finish;
  confirmDialog.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  const w = render("saved");
  expect(w.text()).toContain("4 KB");
  await w.get(".media-archive button").trigger("click");
  await w.setProps({ videoId: "site:2", data: data("idle") });
  finish(true);
  await flushPromises();
  expect(fetchJson).not.toHaveBeenCalled();
});

it("retains access to the source and retry after a failed background archive", async () => {
  fetchJson.mockResolvedValueOnce({ status: "failed" });
  const w = render("pending");
  await vi.advanceTimersByTimeAsync(1500);
  expect(w.text()).toContain("归档失败");
  expect(w.text()).toContain("重新下载");
  expect(w.text()).toContain("打开原网页");
});
