import { describe, it, expect } from "vitest";
import { mount } from "@vue/test-utils";
import VidsightEmpty from "../VidsightEmpty.vue";

describe("VidsightEmpty", () => {
  it("renders icon, title and message", () => {
    const wrapper = mount(VidsightEmpty, {
      props: { icon: "inbox", title: "暂无记录", message: "去创建一个吧" },
    });
    expect(wrapper.get(".vs-empty-icon").text()).toBe("inbox");
    expect(wrapper.text()).toContain("暂无记录");
    expect(wrapper.text()).toContain("去创建一个吧");
  });

  it("omits message when not provided", () => {
    const wrapper = mount(VidsightEmpty, { props: { title: "空" } });
    expect(wrapper.find(".vs-empty-message").exists()).toBe(false);
  });

  it("renders action slot when provided", () => {
    const wrapper = mount(VidsightEmpty, {
      props: { title: "空" },
      slots: { actions: '<button id="act">行动</button>' },
    });
    expect(wrapper.get("#act").text()).toBe("行动");
  });
});
