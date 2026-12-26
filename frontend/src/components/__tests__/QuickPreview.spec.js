import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { enableAutoUnmount, flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import HomeScreen from "../HomeScreen.vue";
import QuickPreview from "../QuickPreview.vue";
import { fetchJson } from "../../lib/api.js";

vi.mock("../../lib/api.js", async (original) => ({ ...await original(), fetchJson: vi.fn() }));
const url = "https://example.org/demo";
const proto = HTMLDialogElement.prototype;
const original = { showModal: proto.showModal, close: proto.close };
const snapshot = JSON.stringify({ payload: {
  video: { title: "这是一段速览" }, transcript: { plain_text: "原文片段" }, summary: { mode: "local", overview: "本地摘要" },
} });
const preview = { snapshot, signature: "fixture" };
function reply(payload) {
  return new Response(`data: ${JSON.stringify(payload)}\n\n`);
}
enableAutoUnmount(afterEach);
beforeEach(() => {
  setActivePinia(createPinia());
  localStorage.clear();
  proto.showModal = vi.fn();
  proto.close = vi.fn();
  vi.stubGlobal("fetch", vi.fn());
});
afterEach(() => {
  Object.assign(proto, original);
  vi.unstubAllGlobals();
  vi.resetAllMocks();
  localStorage.clear();
});

it("keeps preview separate from regular and batch imports", async () => {
  const w = mount(HomeScreen);
  const input = w.get("#home-url-input");
  await input.setValue(`分享 ${url}。`);
  await w.get("#btn-home-preview").trigger("click");
  expect(w.emitted("preview")).toEqual([[url]]);
  expect(w.emitted("parse")).toBeUndefined();
  expect(input.element.value).toBe("");
  await input.setValue("https://www.douyin.com/user/MS4wLjABAAAAabc");
  await w.get("#btn-home-preview").trigger("click");
  expect(w.emitted("preview")).toHaveLength(1);
  expect(w.get("[role=alert]").text()).toContain("单条");
});

it("only sends the URL to bookmark and does not run a job", async () => {
  const w = mount(HomeScreen);
  fetchJson.mockResolvedValueOnce({ record_id: "link" });
  await w.get("#home-url-input").setValue(url);
  await w.get("#btn-home-bookmark").trigger("click");
  await flushPromises();
  const [path, options] = fetchJson.mock.calls[0];
  expect(path).toBe("/api/bookmarks");
  expect(JSON.parse(options.body)).toEqual({ url });
  expect(w.emitted("bookmarked")).toHaveLength(1);
  expect(w.emitted("parse")).toBeUndefined();
});

it("discards results without transmitting sync settings or leaving browser history", async () => {
  localStorage.setItem("notion_api_key", "never-send");
  localStorage.setItem("allow_archive", "true");
  fetch.mockResolvedValueOnce(reply({ done: true, preview }));
  const w = mount(QuickPreview, { props: { input: url } });
  await flushPromises();
  expect(w.text()).toContain("原文片段");
  expect(fetch.mock.calls[0][1].body).not.toMatch(/never-send|allow_archive|sync_on_complete/);
  await w.get("dialog").trigger("cancel");
  expect(w.emitted("close")).toHaveLength(1);
  expect(fetchJson).not.toHaveBeenCalled();
  expect(localStorage.getItem("vidsight_active_job")).toBeNull();
  expect(localStorage.getItem("vidsight_record_progress")).toBeNull();
});

it("cancels an in-flight preview without scheduling a persistent job", async () => {
  fetch.mockImplementationOnce((_, { signal }) => new Promise((resolve, reject) => {
    signal.addEventListener("abort", () => reject(new Error("aborted")), { once: true });
  }));
  const w = mount(QuickPreview, { props: { input: url } });
  await w.get("header button").trigger("click");
  await flushPromises();
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
  expect(w.emitted("close")).toHaveLength(1);
  expect(w.emitted("saved")).toBeUndefined();
  expect(fetchJson).not.toHaveBeenCalled();
});

it("keeps the same snapshot for a save retry without another upload", async () => {
  fetch.mockResolvedValueOnce(reply({ done: true, preview }));
  fetchJson.mockRejectedValueOnce(new Error("写入失败")).mockResolvedValueOnce({ record_id: "a", reused: false });
  const input = new File(["test"], "source.wav");
  const w = mount(QuickPreview, { props: { input } });
  await flushPromises();
  expect(fetch.mock.calls[0][0]).toBe("/api/preview/local");
  expect(fetch.mock.calls[0][1].body.get("file").name).toBe(input.name);
  expect(w.text()).not.toContain("打开原网页");
  await w.get("footer .primary").trigger("click");
  await flushPromises();
  expect(w.text()).toContain("写入失败");
  await w.get("footer .primary").trigger("click");
  await flushPromises();
  expect(w.emitted("saved")).toEqual([[{ record_id: "a", reused: false }]]);
  expect(JSON.parse(fetchJson.mock.calls[1][1].body)).toEqual(preview);
  expect(fetch).toHaveBeenCalledOnce();
});
