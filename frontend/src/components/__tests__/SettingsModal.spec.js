import { describe, it, expect, beforeEach, vi } from "vitest";
import { mount } from "@vue/test-utils";
import SettingsModal from "../SettingsModal.vue";

vi.mock("../../lib/ui.js", () => ({ notify: vi.fn() }));
import { notify } from "../../lib/ui.js";

describe("SettingsModal", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
  });

  it("does not render when closed", () => {
    const wrapper = mount(SettingsModal, { props: { open: false } });
    expect(wrapper.find("#settings-modal").exists()).toBe(false);
  });

  it("defaults use_llm/allow_asr to checked and allow_archive/sync_on_complete to unchecked when nothing is stored", () => {
    const wrapper = mount(SettingsModal, { props: { open: true } });
    expect(wrapper.get("#use_llm").element.checked).toBe(true);
    expect(wrapper.get("#allow_asr").element.checked).toBe(true);
    expect(wrapper.get("#allow_archive").element.checked).toBe(false);
    expect(wrapper.get("#sync_on_complete").element.checked).toBe(false);
  });

  it("loads stored values into the form when opened", () => {
    localStorage.setItem("api_base", "https://custom.example/v1");
    localStorage.setItem("allow_asr", "false");
    localStorage.setItem("allow_archive", "true");
    const wrapper = mount(SettingsModal, { props: { open: true } });
    expect(wrapper.get("#api_base").element.value).toBe("https://custom.example/v1");
    expect(wrapper.get("#allow_asr").element.checked).toBe(false);
    expect(wrapper.get("#allow_archive").element.checked).toBe(true);
  });

  it("reloads from localStorage every time it is re-opened", async () => {
    const wrapper = mount(SettingsModal, { props: { open: false } });
    localStorage.setItem("model", "gpt-x");
    await wrapper.setProps({ open: true });
    expect(wrapper.get("#model").element.value).toBe("gpt-x");
  });

  it("saving writes every field back to localStorage, notifies, and emits close", async () => {
    const wrapper = mount(SettingsModal, { props: { open: true } });
    await wrapper.get("#api_base").setValue("https://new.example/v1");
    await wrapper.get("#allow_archive").setValue(true);
    await wrapper.get("#btn-settings-save").trigger("click");

    expect(localStorage.getItem("api_base")).toBe("https://new.example/v1");
    expect(localStorage.getItem("allow_archive")).toBe("true");
    expect(notify).toHaveBeenCalledWith("配置已保存", "success");
    expect(wrapper.emitted("close")).toHaveLength(1);
  });

  it("close button emits close without saving", async () => {
    const wrapper = mount(SettingsModal, { props: { open: true } });
    await wrapper.get("#btn-settings-close").trigger("click");
    expect(wrapper.emitted("close")).toHaveLength(1);
    expect(localStorage.getItem("api_base")).toBeNull();
  });
});
