import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { nextTick } from "vue";
import { createPinia, setActivePinia } from "pinia";
import { useAppStore } from "../../stores/app.js";
import ChatDrawer from "../ChatDrawer.vue";

vi.mock("../../lib/api.js", () => ({ askQuestion: vi.fn() }));
import { askQuestion } from "../../lib/api.js";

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

    expect(askQuestion).toHaveBeenCalledWith("v1", "这是什么？", []);
    expect(wrapper.text()).toContain("这是答案");
    expect(wrapper.get("#chat-input").element.value).toBe("");

    askQuestion.mockResolvedValue({ answer: "第二个答案" });
    await wrapper.get("#chat-input").setValue("追问");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    expect(askQuestion).toHaveBeenLastCalledWith("v1", "追问", [
      { role: "user", content: "这是什么？" },
      { role: "assistant", content: "这是答案" },
    ]);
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
    expect(askQuestion).toHaveBeenCalledWith("v1", "enter 测试", []);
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
    expect(askQuestion).toHaveBeenLastCalledWith("v2", "v2 的问题", []);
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
    ]);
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

  it("ChatDrawer imports useAppStore so `store` is defined in component setup and template can access it", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const wrapper = mount(ChatDrawer, {
      props: { videoId: "v1", open: true },
      global: { plugins: [pinia] },
    });
    // Without `import { useAppStore }`, `store` is undefined in the
    // template; any expression like `store.currentVideoId` throws a
    // TypeError the moment the v-if branch is evaluated.
    expect(wrapper.vm.store).toBeDefined();
  });
});
