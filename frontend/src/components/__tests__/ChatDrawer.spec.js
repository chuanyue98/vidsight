import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import ChatDrawer from "../ChatDrawer.vue";

vi.mock("../../lib/api.js", () => ({ askQuestion: vi.fn() }));
import { askQuestion } from "../../lib/api.js";

describe("ChatDrawer", () => {
  beforeEach(() => vi.clearAllMocks());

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

  it("close button emits close", async () => {
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-chat-close").trigger("click");
    expect(wrapper.emitted("close")).toHaveLength(1);
  });
});
