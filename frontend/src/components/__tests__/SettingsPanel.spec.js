import { describe, it, expect, beforeEach, vi } from "vitest";
import { mount } from "@vue/test-utils";
import SettingsPanel from "../SettingsPanel.vue";

vi.mock("../../lib/ui.js", () => ({ notify: vi.fn() }));
import { notify } from "../../lib/ui.js";

describe("SettingsPanel", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
  });

  it("开关默认值：use_llm/allow_asr 勾选，allow_archive/show_emoji/sync_on_complete 不勾选", () => {
    const wrapper = mount(SettingsPanel, { props: { active: true } });
    expect(wrapper.get("#use_llm").element.checked).toBe(true);
    expect(wrapper.get("#allow_asr").element.checked).toBe(true);
    expect(wrapper.get("#allow_archive").element.checked).toBe(false);
    expect(wrapper.get("#show_emoji").element.checked).toBe(false);
    expect(wrapper.get("#sync_on_complete").element.checked).toBe(false);
  });

  it("激活时从 localStorage 加载已存值（含新字段）", () => {
    localStorage.setItem("api_base", "https://custom.example/v1");
    localStorage.setItem("custom_prompt", "突出要点");
    localStorage.setItem("key_point_count", "6");
    localStorage.setItem("show_emoji", "true");
    const wrapper = mount(SettingsPanel, { props: { active: true } });
    expect(wrapper.get("#api_base").element.value).toBe("https://custom.example/v1");
    expect(wrapper.get("#custom_prompt").element.value).toBe("突出要点");
    expect(wrapper.get("#key_point_count").element.value).toBe("6");
    expect(wrapper.get("#show_emoji").element.checked).toBe(true);
  });

  it("active 由 false 变 true 时重新读取 localStorage", async () => {
    const wrapper = mount(SettingsPanel, { props: { active: false } });
    localStorage.setItem("model", "gpt-x");
    await wrapper.setProps({ active: true });
    expect(wrapper.get("#model").element.value).toBe("gpt-x");
  });

  it("保存把全部字段写回 localStorage 并 notify", async () => {
    const wrapper = mount(SettingsPanel, { props: { active: true } });
    await wrapper.get("#api_base").setValue("https://new.example/v1");
    await wrapper.get("#custom_prompt").setValue("使用表格");
    await wrapper.get("#key_point_count").setValue("8");
    await wrapper.get("#show_emoji").setValue(true);
    await wrapper.get("#btn-settings-save").trigger("click");

    expect(localStorage.getItem("api_base")).toBe("https://new.example/v1");
    expect(localStorage.getItem("custom_prompt")).toBe("使用表格");
    expect(localStorage.getItem("key_point_count")).toBe("8");
    expect(localStorage.getItem("show_emoji")).toBe("true");
    expect(notify).toHaveBeenCalledWith("配置已保存", "success");
  });

  it("保存时空字段从 localStorage 移除而不是写入空串", async () => {
    localStorage.setItem("api_base", "https://old.example/v1");
    const wrapper = mount(SettingsPanel, { props: { active: true } });
    await wrapper.get("#api_base").setValue("");
    await wrapper.get("#btn-settings-save").trigger("click");
    expect(localStorage.getItem("api_base")).toBeNull();
  });

  it("渲染 5 个分组卡片和对应锚点", () => {
    const wrapper = mount(SettingsPanel, { props: { active: true } });
    const anchors = wrapper.findAll(".vs-settings-anchor");
    expect(anchors).toHaveLength(5);
    expect(wrapper.find("#sec-llm").exists()).toBe(true);
    expect(wrapper.find("#sec-asr").exists()).toBe(true);
    expect(wrapper.find("#sec-summary").exists()).toBe(true);
    expect(wrapper.find("#sec-cookies").exists()).toBe(true);
    expect(wrapper.find("#sec-sync").exists()).toBe(true);
  });

  it("点击锚点滚动到对应分组并高亮", async () => {
    const wrapper = mount(SettingsPanel, {
      props: { active: true },
      attachTo: document.body,
    });
    const anchors = wrapper.findAll(".vs-settings-anchor");
    await anchors[2].trigger("click");
    expect(anchors[2].classes()).toContain("active");
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
    wrapper.unmount();
  });
});
