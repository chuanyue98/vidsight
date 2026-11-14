import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import RewriteModal from "../RewriteModal.vue";

vi.mock("../../lib/api.js", () => ({ rewriteSummary: vi.fn(), commitRewriteSummary: vi.fn() }));
vi.mock("../../lib/ui.js", () => ({ notify: vi.fn() }));
import { commitRewriteSummary, rewriteSummary } from "../../lib/api.js";
import { notify } from "../../lib/ui.js";

describe("RewriteModal", () => {
  beforeEach(() => vi.clearAllMocks());

  it("does not render when closed", () => {
    const wrapper = mount(RewriteModal, { props: { open: false, videoId: "v1" } });
    expect(wrapper.find("#rewrite-modal").exists()).toBe(false);
  });

  it("submit does nothing without a videoId", async () => {
    const wrapper = mount(RewriteModal, { props: { open: true, videoId: null } });
    await wrapper.get("#btn-rewrite-submit").trigger("click");
    expect(rewriteSummary).not.toHaveBeenCalled();
  });

  it("submits style and custom prompt, shows preview, then approves and emits success", async () => {
    rewriteSummary.mockResolvedValue({ status: "ok", summary: "改写的总结" });
    const wrapper = mount(RewriteModal, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#rewrite_style").setValue("concise");
    await wrapper.get("#rewrite_custom_prompt").setValue("突出要点");
    await wrapper.get("#btn-rewrite-submit").trigger("click");
    await flushPromises();

    expect(rewriteSummary).toHaveBeenCalledWith("v1", { style: "concise", custom_prompt: "突出要点" });
    expect(wrapper.text()).toContain("改写的总结");
    expect(notify).not.toHaveBeenCalled();
    expect(wrapper.emitted("success")).toBeUndefined();

    await wrapper.get("#btn-rewrite-approve").trigger("click");
    await flushPromises();
    expect(commitRewriteSummary).toHaveBeenCalledWith("v1", "改写的总结");
    expect(notify).toHaveBeenCalledWith("改写成功", "success");
    // After approve the modal enters the "已保存 · 可撤销" state instead of
    // closing immediately, so success is not emitted until the user clicks
    // 完成 (or 撤销).
    expect(wrapper.emitted("success")).toBeUndefined();
    expect(wrapper.find("#rewrite-saved-state").exists()).toBe(true);

    await wrapper.get("#btn-rewrite-done").trigger("click");
    expect(wrapper.emitted("success")).toHaveLength(1);
  });

  it("notifies failure and does not emit success when status is not ok", async () => {
    rewriteSummary.mockResolvedValue({ status: "error" });
    const wrapper = mount(RewriteModal, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-rewrite-submit").trigger("click");
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("改写失败", "error");
    expect(wrapper.emitted("success")).toBeUndefined();
  });

  it("notifies an error message when the request rejects", async () => {
    rewriteSummary.mockRejectedValue(new Error("网络错误"));
    const wrapper = mount(RewriteModal, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-rewrite-submit").trigger("click");
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("改写错误: 网络错误", "error");
  });

  it("close button emits close", async () => {
    const wrapper = mount(RewriteModal, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-rewrite-close").trigger("click");
    expect(wrapper.emitted("close")).toHaveLength(1);
  });

  it("undo restores every original summary field from a frozen snapshot", async () => {
    const original = {
      overview: "Original", key_points: ["point"], chapter_outline: [{ title: "chapter" }],
      keywords: ["tag"], action_items: ["action"], mode: "local",
    };
    rewriteSummary.mockResolvedValue({ status: "ok", summary: { overview: "Rewritten" } });
    commitRewriteSummary.mockResolvedValue({ status: "ok" });
    const wrapper = mount(RewriteModal, {
      props: { open: true, videoId: "v1", originalSummary: original, originalOverview: original.overview },
    });
    await wrapper.get("#btn-rewrite-submit").trigger("click");
    await flushPromises();
    await wrapper.get("#btn-rewrite-approve").trigger("click");
    await flushPromises();
    await wrapper.setProps({ originalSummary: { overview: "Updated prop" } });
    await wrapper.get("#btn-rewrite-undo").trigger("click");
    await flushPromises();
    expect(commitRewriteSummary).toHaveBeenLastCalledWith("v1", original);
    expect(wrapper.emitted("success")).toHaveLength(1);
    wrapper.unmount();
  });

  it("refreshes the saved summary when closing the saved state", async () => {
    rewriteSummary.mockResolvedValue({ status: "ok", summary: { overview: "Rewritten" } });
    commitRewriteSummary.mockResolvedValue({ status: "ok" });
    const wrapper = mount(RewriteModal, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-rewrite-submit").trigger("click");
    await flushPromises();
    await wrapper.get("#btn-rewrite-approve").trigger("click");
    await flushPromises();
    await wrapper.get("#btn-rewrite-close").trigger("click");
    expect(wrapper.emitted("success")).toHaveLength(1);
    wrapper.unmount();
  });


  it("drops an old record's late preview and starts fresh when reopened", async () => {
    let finishOld;
    rewriteSummary.mockImplementationOnce(() => new Promise((resolve) => { finishOld = resolve; }));
    const wrapper = mount(RewriteModal, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-rewrite-submit").trigger("click");
    await wrapper.setProps({ open: false });
    await wrapper.setProps({ open: true, videoId: "v2" });
    finishOld({ status: "ok", summary: { overview: "Stale preview for v1" } });
    await flushPromises();
    expect(wrapper.text()).not.toContain("Stale preview for v1");
    expect(wrapper.find("#rewrite-saved-state").exists()).toBe(false);
    expect(wrapper.get("#btn-rewrite-submit").attributes("disabled")).toBeUndefined();
    wrapper.unmount();
  });

});
