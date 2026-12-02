import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { nextTick } from "vue";
import { createPinia, setActivePinia } from "pinia";
import ChatDrawer from "../ChatDrawer.vue";

vi.mock("../../lib/api.js", () => ({ askQuestion: vi.fn() }));
vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn().mockResolvedValue(false),
}));
import { askQuestion } from "../../lib/api.js";
import { notify, confirmDialog } from "../../lib/ui.js";

describe("ChatDrawer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    setActivePinia(createPinia());
  });

  it("shows the greeting bubble on initial mount", () => {
    const wrapper = mount(ChatDrawer, { props: { open: false, videoId: null } });
    expect(wrapper.text()).toContain("嗨！关于这条记录，你想深入了解什么？");
  });

  it("does nothing when the question is empty", async () => {
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-chat-send").trigger("click");
    expect(askQuestion).not.toHaveBeenCalled();
  });

  it("without a videoId, shows a prompt to open a record first instead of calling the API", async () => {
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: null } });
    await wrapper.get("#chat-input").setValue("你好");
    await wrapper.get("#btn-chat-send").trigger("click");
    expect(askQuestion).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("请先打开一条记录再开始提问。");
  });

  it("sends a question, renders the answer, and accumulates history for the next call", async () => {
    askQuestion.mockResolvedValue({ answer: "这是答案" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("这是什么？");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    expect(askQuestion).toHaveBeenCalledWith("v1", "这是什么？", [], expect.any(AbortSignal));
    expect(wrapper.text()).toContain("这是答案");
    expect(wrapper.get("#chat-input").element.value).toBe("");

    askQuestion.mockResolvedValue({ answer: "第二个答案" });
    await wrapper.get("#chat-input").setValue("追问");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    expect(askQuestion).toHaveBeenLastCalledWith("v1", "追问", [
      { role: "user", content: "这是什么？" },
      { role: "assistant", content: "这是答案" },
    ], expect.any(AbortSignal));
  });

  it("shows an error bubble when the request rejects", async () => {
    askQuestion.mockRejectedValue(new Error("问答失败了"));
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    expect(wrapper.text()).toContain("问答失败了");
  });

  it("resets the conversation when videoId changes", async () => {
    askQuestion.mockResolvedValue({ answer: "答案" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("答案");

    await wrapper.setProps({ videoId: "v2" });
    expect(wrapper.text()).not.toContain("答案");
    expect(wrapper.text()).toContain("嗨！关于这条记录，你想深入了解什么？");
  });

  it("Enter sends the message, Shift+Enter does not", async () => {
    askQuestion.mockResolvedValue({ answer: "ok" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    const input = wrapper.get("#chat-input");
    await input.setValue("shift 测试");
    await input.trigger("keydown", { key: "Enter", shiftKey: true });
    expect(askQuestion).not.toHaveBeenCalled();

    await input.setValue("enter 测试");
    await input.trigger("keydown", { key: "Enter" });
    await flushPromises();
    expect(askQuestion).toHaveBeenCalledWith("v1", "enter 测试", [], expect.any(AbortSignal));
  });

  it("switching videoId while a query is in-flight does not pollute the new video's chat or leave it stuck busy", async () => {
    let resolveOld;
    askQuestion.mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }));
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("v1 的问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    expect(wrapper.text()).toContain("思考中");

    // Switch videos before the v1 request resolves.
    await wrapper.setProps({ videoId: "v2" });
    expect(wrapper.text()).not.toContain("思考中");
    expect(wrapper.text()).not.toContain("v1 的问题");

    // chatBusy must not be stuck true from the abandoned v1 request — a v2
    // question should be sendable right away.
    askQuestion.mockResolvedValueOnce({ answer: "v2 的答案" });
    await wrapper.get("#chat-input").setValue("v2 的问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();
    expect(askQuestion).toHaveBeenLastCalledWith("v2", "v2 的问题", [], expect.any(AbortSignal));
    expect(wrapper.text()).toContain("v2 的答案");

    // Now let the stale v1 request resolve late — it must not appear in the
    // UI and must not get prepended into v2's history for the next call.
    resolveOld({ answer: "v1 的迟到答案" });
    await flushPromises();
    expect(wrapper.text()).not.toContain("v1 的迟到答案");

    askQuestion.mockResolvedValueOnce({ answer: "v2 的第二个答案" });
    await wrapper.get("#chat-input").setValue("v2 追问");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();
    expect(askQuestion).toHaveBeenLastCalledWith("v2", "v2 追问", [
      { role: "user", content: "v2 的问题" },
      { role: "assistant", content: "v2 的答案" },
    ], expect.any(AbortSignal));
  });

  it("renders markdown formatting in the assistant's answer", async () => {
    askQuestion.mockResolvedValueOnce({ answer: "**bold** and `code`" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("hi");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    const lastBubble = wrapper.findAll(".bubble .txt").at(-1);
    expect(lastBubble.html()).toContain("<strong>bold</strong>");
    expect(lastBubble.html()).toContain("<code>code</code>");
  });

  it("close button emits close", async () => {
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-chat-close").trigger("click");
    expect(wrapper.emitted("close")).toHaveLength(1);
  });

  it("disables the send button while a request is in flight", async () => {
    let resolveAsk;
    askQuestion.mockReturnValueOnce(new Promise((r) => { resolveAsk = r; }));
    const wrapper = mount(ChatDrawer, { props: { videoId: "v1", open: true } });
    await wrapper.find("#chat-input").setValue("hi");
    await wrapper.find("#btn-chat-send").trigger("click");
    await nextTick();
    expect(wrapper.find("#btn-chat-send").attributes("disabled")).toBeDefined();
    resolveAsk({ answer: "done" });
    await flushPromises();
    expect(wrapper.find("#btn-chat-send").attributes("disabled")).toBeUndefined();
  });

  it("renders an error bubble using the --err token color when the request rejects", async () => {
    askQuestion.mockRejectedValue(new Error("问答失败了"));
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    const errorBubble = wrapper.findAll(".bubble .txt").at(-1);
    expect(errorBubble.html()).toContain("color:var(--err);");
    expect(errorBubble.text()).toContain("问答失败了");
  });

  // ── P1-23: 清空会话 ──────────────────────────────────────────────
  it("hides the clear button until the conversation has more than the greeting", async () => {
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    expect(wrapper.find("#btn-chat-clear").exists()).toBe(false);

    // Send a real question so the conversation has content beyond the
    // greeting — that should expose the clear button.
    askQuestion.mockResolvedValueOnce({ answer: "答案" });
    await wrapper.get("#chat-input").setValue("问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();
    expect(wrapper.find("#btn-chat-clear").exists()).toBe(true);
  });

  it("restores a persisted conversation on mount", async () => {
    localStorage.setItem("chat_v1", JSON.stringify([
      { role: "user", who: "你", html: "上次的问题" },
      { role: "assistant", who: "VIDSIGHT", html: "<p>上次的<strong>答案</strong></p>" },
    ]));
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await nextTick();

    expect(wrapper.text()).toContain("上次的问题");
    expect(wrapper.text()).toContain("上次的答案");
    // The greeting is replaced by the restored conversation, not appended to it.
    expect(wrapper.text()).not.toContain("嗨！关于这条记录，你想深入了解什么？");
  });

  it("strips disallowed tags and attributes from restored history", async () => {
    localStorage.setItem("chat_v1", JSON.stringify([
      {
        role: "assistant",
        who: "VIDSIGHT",
        html:
          '<p onclick="steal()">保留</p>' +
          '<iframe srcdoc="&lt;script&gt;alert(1)&lt;/script&gt;"></iframe>' +
          '<span style="behavior: url(#x)">文本</span>',
      },
    ]));
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await nextTick();

    const html = wrapper.get(".txt").html();
    expect(html).toContain("保留");
    // Allowlisted tags survive with their text, disallowed ones go entirely.
    expect(html).toContain("文本");
    expect(html).not.toContain("iframe");
    expect(html).not.toContain("onclick");
    expect(html).not.toContain("behavior");
  });

  it("restores the model history from localStorage so a follow-up after reload sees prior turns", async () => {
    localStorage.setItem("chat_v1", JSON.stringify([
      { role: "user", who: "你", html: "上次的问题" },
      { role: "assistant", who: "VIDSIGHT", html: "<p>上次的答案</p>" },
    ]));
    localStorage.setItem("chat_history_v1", JSON.stringify([
      { role: "user", content: "上次的问题" },
      { role: "assistant", content: "上次的答案" },
    ]));
    askQuestion.mockResolvedValueOnce({ answer: "追问的答案" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await nextTick();

    await wrapper.get("#chat-input").setValue("追问");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    expect(askQuestion).toHaveBeenCalledWith("v1", "追问", [
      { role: "user", content: "上次的问题" },
      { role: "assistant", content: "上次的答案" },
    ], expect.any(AbortSignal));
  });

  it("does not leak a restored history into a different record", async () => {
    localStorage.setItem("chat_history_v1", JSON.stringify([
      { role: "user", content: "v1 的问题" },
      { role: "assistant", content: "v1 的答案" },
    ]));
    localStorage.setItem("chat_v1", JSON.stringify([
      { role: "user", who: "你", html: "v1 的问题" },
      { role: "assistant", who: "VIDSIGHT", html: "<p>v1 的答案</p>" },
    ]));
    askQuestion.mockResolvedValueOnce({ answer: "v2 的答案" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await nextTick();

    await wrapper.setProps({ videoId: "v2" });
    await wrapper.get("#chat-input").setValue("v2 的问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    expect(askQuestion).toHaveBeenLastCalledWith("v2", "v2 的问题", [], expect.any(AbortSignal));
  });

  it("restores an actual answer containing the text 思考中", async () => {
    askQuestion.mockResolvedValueOnce({ answer: "‘思考中’是一个状态。" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("这是什么状态？");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();
    wrapper.unmount();

    const remounted = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    expect(remounted.text()).toContain("‘思考中’是一个状态。");
    remounted.unmount();
  });

  it("persists a successful answer immediately so it survives a reload", async () => {
    askQuestion.mockResolvedValueOnce({ answer: "持久化的答案" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();
    wrapper.unmount();

    expect(JSON.parse(localStorage.getItem("chat_history_v1"))).toEqual([
      { role: "user", content: "问题" },
      { role: "assistant", content: "持久化的答案" },
    ]);

    const remounted = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await nextTick();
    expect(remounted.text()).toContain("持久化的答案");
  });

  it("does not persist a failed question into the model history", async () => {
    askQuestion.mockRejectedValueOnce(new Error("问答失败了"));
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    expect(JSON.parse(localStorage.getItem("chat_history_v1"))).toEqual([]);
  });

  it("does not clear when the confirm dialog is cancelled", async () => {
    confirmDialog.mockResolvedValueOnce(false);
    askQuestion.mockResolvedValueOnce({ answer: "答案" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    await wrapper.get("#btn-chat-clear").trigger("click");
    await flushPromises();

    expect(notify).not.toHaveBeenCalled();
    // Conversation is untouched.
    expect(wrapper.text()).toContain("问题");
    expect(wrapper.text()).toContain("答案");
  });

  it("clears the in-memory conversation, persists the cleared state, and notifies on confirm", async () => {
    confirmDialog.mockResolvedValueOnce(true);
    askQuestion.mockResolvedValueOnce({ answer: "答案" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("答案");

    await wrapper.get("#btn-chat-clear").trigger("click");
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("已清空当前会话", "success");
    // Visible messages are reduced to just the fresh greeting.
    expect(wrapper.text()).not.toContain("问题");
    expect(wrapper.text()).not.toContain("答案");
    expect(wrapper.text()).toContain("嗨！关于这条记录，你想深入了解什么？");
    // The persisted state is overwritten with the greeting-only array, so a
    // re-open does not bring back the old conversation.
    const persisted = JSON.parse(localStorage.getItem("chat_v1"));
    expect(persisted).toHaveLength(1);
    expect(persisted[0].role).toBe("assistant");
  });

  it("aborts the request when clearing and ignores a late reply", async () => {
    confirmDialog.mockResolvedValueOnce(true);
    let resolveAsk;
    askQuestion.mockImplementationOnce(() => new Promise((resolve) => { resolveAsk = resolve; }));
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await nextTick();
    // Send button is disabled while the request is in flight.
    expect(wrapper.find("#btn-chat-send").attributes("disabled")).toBeDefined();
    expect(wrapper.text()).toContain("思考中");

    // Clear the conversation while the request is still pending.
    await wrapper.get("#btn-chat-clear").trigger("click");
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("已清空当前会话", "success");
    expect(wrapper.text()).not.toContain("思考中");
    expect(wrapper.text()).not.toContain("问题");
    // chatBusy must be reset so a new question is sendable right away.
    expect(wrapper.find("#btn-chat-send").attributes("disabled")).toBeUndefined();

    expect(askQuestion.mock.calls[0][3].aborted).toBe(true);
    resolveAsk({ answer: "迟到答案" });
    await flushPromises();
    expect(wrapper.text()).not.toContain("迟到答案");
    askQuestion.mockResolvedValueOnce({ answer: "第二个答案" });
    await wrapper.get("#chat-input").setValue("追问");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    expect(askQuestion).toHaveBeenLastCalledWith("v1", "追问", [], expect.any(AbortSignal));
    expect(wrapper.text()).toContain("第二个答案");
  });
});
