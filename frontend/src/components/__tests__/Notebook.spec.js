import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { nextTick, ref } from "vue";
import { createPinia } from "pinia";
import KnowledgeSearch from "../KnowledgeSearch.vue";
import SummaryVersions from "../SummaryVersions.vue";
import WorkbenchPanel from "../WorkbenchPanel.vue";
import { fetchJson, getAnalysisConfig, syncAnalysis } from "../../lib/api.js";
import { useNoteSync } from "../../composables/useNoteSync.js";

vi.mock("../../lib/api.js", () => ({ fetchJson: vi.fn(), getAnalysisConfig: vi.fn(), syncAnalysis: vi.fn() }));
vi.mock("../../lib/ui.js", () => ({ notify: vi.fn() }));
let wrapper;
const proto = HTMLDialogElement.prototype;
const original = { showModal: proto.showModal, close: proto.close };
beforeEach(() => {
  vi.resetAllMocks();
  proto.showModal = vi.fn();
  proto.close = vi.fn();
  getAnalysisConfig.mockReturnValue({ api_key: "test", model: "example", zhihu_cookies: "private" });
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  Object.assign(proto, original);
  localStorage.removeItem("vidsight_record_progress");
});

it("retrieves locally first, asks only about selected sources and maps citations in answer order", async () => {
  const items = [{ id: "a", title: "A" }, { id: "b", title: "B" }];
  fetchJson.mockResolvedValueOnce({ items }).mockResolvedValueOnce({ items: [items[1]], answer: "依据[1]", used_llm: true });
  wrapper = mount(KnowledgeSearch);
  await wrapper.get("input").setValue(" 协作 ");
  await wrapper.get("form").trigger("submit");
  await flushPromises();
  expect(JSON.parse(fetchJson.mock.calls[0][1].body)).toEqual({ q: "协作" });
  expect(getAnalysisConfig).not.toHaveBeenCalled();
  await wrapper.get('input[type="checkbox"]').setValue(false);
  await wrapper.get("footer button").trigger("click");
  await flushPromises();
  expect(JSON.parse(fetchJson.mock.calls[1][1].body)).toEqual({
    question: "协作", ids: ["b"], use_llm: true, limit: 1, api_key: "test", model: "example",
  });
  await wrapper.get(".answer .cite").trigger("click");
  expect(wrapper.emitted("open")).toEqual([["b", items[1]]]);
});

it("keeps the original numbers when only the second of two sent records is cited", async () => {
  const items = ["甲", "乙", "丙"].map((title) => ({ id: title, title, excerpt: `${title}的原文` }));
  fetchJson.mockResolvedValueOnce({ items }).mockResolvedValueOnce({
    items, answer: "依据[2]和[2]", used_llm: true, context_count: 2, citations: [items[1]],
  });
  wrapper = mount(KnowledgeSearch);
  await wrapper.get("input").setValue("课程说明");
  await wrapper.get("form").trigger("submit");
  await flushPromises();
  await wrapper.get("footer button").trigger("click");
  await flushPromises();
  expect(wrapper.get(".answer").text()).toContain("已选 3 条记录，请求包含 2 条，回答引用 1 条");
  const records = wrapper.findAll("article");
  expect(records[0].text()).toContain("已发送，未引用");
  expect(records[1].text()).toContain("回答引用");
  expect(records[2].text()).toContain("未发送，超出输入上限");
  await wrapper.get(".answer .cite").trigger("click");
  expect(wrapper.emitted("open")).toEqual([["乙", items[1]]]);
});

it("does not present local fallback excerpts as model citations", async () => {
  const items = [{ id: "a", title: "A", excerpt: "课程原文" }];
  fetchJson.mockResolvedValueOnce({ items }).mockResolvedValueOnce({
    items, citations: items, answer: "[1] 课程原文", used_llm: false, fallback_reason: "模型调用失败",
  });
  wrapper = mount(KnowledgeSearch);
  await wrapper.get("input").setValue("课程说明");
  await wrapper.get("form").trigger("submit");
  await flushPromises();
  await wrapper.get("footer button").trigger("click");
  await flushPromises();
  expect(wrapper.text()).toContain("本地原文摘录");
  expect(wrapper.text()).not.toContain("回答引用");
  expect(wrapper.text()).not.toContain("已发送");
});

it("discards a search result when the question changes", async () => {
  let finish;
  fetchJson.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  wrapper = mount(KnowledgeSearch);
  await wrapper.get("input").setValue("旧问题");
  await wrapper.get("form").trigger("submit");
  await wrapper.get("input").setValue("新问题");
  expect(fetchJson.mock.calls[0][1].signal.aborted).toBe(true);
  finish({ items: [{ id: "a", title: "旧结果" }] });
  await flushPromises();
  expect(wrapper.text()).not.toContain("旧结果");
});

it("previews without writing and restores only the confirmed version", async () => {
  fetchJson.mockResolvedValueOnce({ items: [{ id: 7, summary: { overview: "旧摘要" } }] });
  wrapper = mount(SummaryVersions, { props: { recordId: "a:b" } });
  await flushPromises();
  await wrapper.get("article button").trigger("click");
  expect(fetchJson).toHaveBeenCalledTimes(1);
  await wrapper.get("footer .primary").trigger("click");
  await flushPromises();
  expect(fetchJson).toHaveBeenLastCalledWith("/api/analyses/a%3Ab/versions/7/restore", { method: "POST" });
  expect(wrapper.emitted("restored")).toEqual([["a:b"]]);
});

it("keeps the history dialog open during restoration and refreshes the workbench on success", async () => {
  let finish;
  fetchJson.mockResolvedValueOnce({ items: [{ id: 7, summary: { overview: "旧摘要" } }] })
    .mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  wrapper = mount(WorkbenchPanel, { props: { videoId: "a", data: { video: {} } }, global: { plugins: [createPinia()] } });
  await wrapper.get("#btn-wb-more").trigger("click");
  await wrapper.get("#btn-wb-history").trigger("click");
  await flushPromises();
  await wrapper.get("dialog article button").trigger("click");
  await wrapper.get("dialog footer .primary").trigger("click");
  const close = wrapper.get('dialog [aria-label="关闭"]');
  expect(close.element.disabled).toBe(true);
  await close.trigger("click");
  expect(proto.close).not.toHaveBeenCalled();
  const escape = new Event("cancel", { cancelable: true });
  wrapper.get("dialog").element.dispatchEvent(escape);
  expect(escape.defaultPrevented).toBe(true);
  expect(wrapper.emitted("refresh")).toBeUndefined();
  finish({});
  await flushPromises();
  expect(wrapper.emitted("refresh")).toEqual([["a"]]);
  expect(wrapper.find("dialog").exists()).toBe(false);
});

it("allows closing history again after restore fails", async () => {
  fetchJson.mockResolvedValueOnce({ items: [{ id: 7, summary: {} }] }).mockRejectedValueOnce(new Error("恢复失败"));
  wrapper = mount(SummaryVersions, { props: { recordId: "a" } });
  await flushPromises();
  await wrapper.get("article button").trigger("click");
  await wrapper.get("footer .primary").trigger("click");
  await flushPromises();
  expect(wrapper.get('[role="alert"]').text()).toBe("恢复失败");
  await wrapper.get('[aria-label="关闭"]').trigger("click");
  expect(proto.close).toHaveBeenCalledOnce();
});

it("ignores an old sync response after navigating to another record", async () => {
  const video = ref({ id: "a" });
  const { sync, syncBadge } = useNoteSync(video);
  let finish;
  syncAnalysis.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  const request = sync("a");
  video.value = { id: "b", sync_status: "stale" };
  await nextTick();
  finish({ notion: "url" });
  await request;
  expect(syncBadge.value.cls).toBe("stale");
});

it("remembers native media and reading positions independently for each record", async () => {
  const data = { video: { content_type: "audio", media_url: "https://example.org/audio.mp3" }, transcript: { lines: [] } };
  wrapper = mount(WorkbenchPanel, { props: { videoId: "a", data }, global: { plugins: [createPinia()] } });
  const audio = wrapper.get("audio");
  Object.defineProperties(audio.element, { duration: { value: 90 }, readyState: { value: 1 } });
  audio.element.currentTime = 25;
  await audio.trigger("pause");
  const col = wrapper.get(".col-right");
  const reading = wrapper.get("#wb-reading-col").element;
  Object.defineProperties(col.element, {
    scrollHeight: { get: () => reading.style.display === "none" ? 200 : 1000 },
    clientHeight: { value: 200 },
  });
  await wrapper.get('[data-tab="reading"]').trigger("click");
  await nextTick();
  col.element.scrollTop = 400;
  await col.trigger("scroll");
  await wrapper.setProps({ videoId: "b" });
  await wrapper.get('[data-tab="reading"]').trigger("click");
  await nextTick();
  expect(col.element.scrollTop).toBe(0);
  await wrapper.setProps({ videoId: "a" });
  await wrapper.get('[data-tab="reading"]').trigger("click");
  await nextTick();
  expect(col.element.scrollTop).toBe(400);
  const resumed = wrapper.get("audio");
  Object.defineProperty(resumed.element, "duration", { value: 90 });
  await resumed.trigger("loadedmetadata");
  expect(resumed.element.currentTime).toBe(25);
});
