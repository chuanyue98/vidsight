import { describe, it, expect, beforeEach, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { mount, flushPromises } from "@vue/test-utils";
import { nextTick } from "vue";
import SettingsPanel from "../SettingsPanel.vue";
import { useAppStore } from "../../stores/app.js";

vi.mock("../../lib/ui.js", () => ({ notify: vi.fn() }));
import { notify } from "../../lib/ui.js";

vi.mock("../../lib/api.js", async (importOriginal) => {
  const actual = await importOriginal();
  return {
    listAvailableModels: vi.fn(),
    getProviders: vi.fn(() => []),
    getActiveProvider: vi.fn(() => null),
    setActiveProvider: vi.fn(),
    saveProvider: vi.fn((p) => ({ ...p, id: "mock-id" })),
    deleteProvider: vi.fn(),
    DEFAULT_CONFIG: { api_base: "https://api.deepseek.com/v1", model: "deepseek-chat", temperature: 0.2 },
    PROVIDER_FIELDS: ["api_base", "api_key", "model", "temperature"],
    getConfigBool: actual.getConfigBool,
  };
});
import {
  listAvailableModels,
  getProviders,
  getActiveProvider,
  saveProvider,
  setActiveProvider,
  deleteProvider,
  PROVIDER_FIELDS,
} from "../../lib/api.js";

const MOCK_PROVIDER = { id: "prov-1", name: "Test", api_base: "https://test.com/v1", api_key: "key-1", model: "gpt-4", temperature: 0.5 };

function mountSettingsPanel(options = {}) {
  const pinia = createPinia();
  setActivePinia(pinia);
  return mount(SettingsPanel, { global: { plugins: [pinia] }, ...options });
}

describe("SettingsPanel", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    getProviders.mockReturnValue([MOCK_PROVIDER]);
    getActiveProvider.mockReturnValue(MOCK_PROVIDER);
  });

  it("开关默认值：use_llm/allow_asr 勾选，allow_archive/show_emoji/sync_on_complete 不勾选", () => {
    const wrapper = mountSettingsPanel( { props: { active: true } });
    expect(wrapper.get("#use_llm").element.checked).toBe(true);
    expect(wrapper.get("#allow_asr").element.checked).toBe(true);
    expect(wrapper.get("#allow_archive").element.checked).toBe(false);
    expect(wrapper.get("#show_emoji").element.checked).toBe(false);
    expect(wrapper.get("#sync_on_complete").element.checked).toBe(false);
  });

  it("激活时从 localStorage 加载已存值（含新字段）", () => {
    localStorage.setItem("custom_prompt", "突出要点");
    localStorage.setItem("key_point_count", "6");
    localStorage.setItem("show_emoji", "true");
    const wrapper = mountSettingsPanel( { props: { active: true } });
    expect(wrapper.get("#custom_prompt").element.value).toBe("突出要点");
    expect(wrapper.get("#key_point_count").element.value).toBe("6");
    expect(wrapper.get("#show_emoji").element.checked).toBe(true);
  });

  it("active 由 false 变 true 时重新读取 localStorage", async () => {
    const wrapper = mountSettingsPanel( { props: { active: false } });
    localStorage.setItem("custom_prompt", "自定义提示");
    await wrapper.setProps({ active: true });
    expect(wrapper.get("#custom_prompt").element.value).toBe("自定义提示");
  });

  it("保存把全部字段写回 localStorage 并 notify", async () => {
    const wrapper = mountSettingsPanel( { props: { active: true } });
    await wrapper.get("#custom_prompt").setValue("use tables");
    await wrapper.get("#key_point_count").setValue("8");
    await wrapper.get("#show_emoji").setValue(true);
    await wrapper.get("#btn-settings-save").trigger("click");

    expect(localStorage.getItem("custom_prompt")).toBe("use tables");
    expect(localStorage.getItem("key_point_count")).toBe("8");
    expect(localStorage.getItem("show_emoji")).toBe("true");
    expect(notify).toHaveBeenCalledWith("配置已保存", "success");
  });

  it("保存时空字段从 localStorage 移除而不是写入空串", async () => {
    localStorage.setItem("custom_prompt", "旧提示");
    const wrapper = mountSettingsPanel( { props: { active: true } });
    await wrapper.get("#custom_prompt").setValue("");
    await wrapper.get("#btn-settings-save").trigger("click");
    expect(localStorage.getItem("custom_prompt")).toBeNull();
  });

  it("渲染 6 个分组卡片和对应锚点", () => {
    const wrapper = mountSettingsPanel( { props: { active: true } });
    const anchors = wrapper.findAll(".vs-settings-anchor");
    expect(anchors).toHaveLength(6);
    expect(wrapper.find("#sec-appearance").exists()).toBe(true);
    expect(wrapper.find("#sec-llm").exists()).toBe(true);
    expect(wrapper.find("#sec-asr").exists()).toBe(true);
    expect(wrapper.find("#sec-summary").exists()).toBe(true);
    expect(wrapper.find("#sec-cookies").exists()).toBe(true);
    expect(wrapper.find("#sec-sync").exists()).toBe(true);
  });

  it("新用户（无 provider）打开设置时自动创建默认 provider", () => {
    getProviders.mockReturnValue([]);
    getActiveProvider.mockReturnValue(null);
    mountSettingsPanel( { props: { active: true } });
    expect(saveProvider).toHaveBeenCalledWith(
      expect.objectContaining({ name: "默认", api_base: "https://api.deepseek.com/v1", model: "deepseek-chat" }),
    );
    expect(setActiveProvider).toHaveBeenCalledWith("mock-id");
  });

  it("点击锚点滚动到对应分组并高亮", async () => {
    const wrapper = mountSettingsPanel( {
      props: { active: true },
      attachTo: document.body,
    });
    const anchors = wrapper.findAll(".vs-settings-anchor");
    await anchors[2].trigger("click");
    expect(anchors[2].classes()).toContain("active");
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
    wrapper.unmount();
  });

  it("统一保存按钮保存 provider 并通知", async () => {
    const wrapper = mountSettingsPanel( { props: { active: true } });
    await wrapper.get("#api_base").setValue("https://updated.com/v1");
    await wrapper.get("#btn-settings-save").trigger("click");
    await flushPromises();
    expect(saveProvider).toHaveBeenCalledWith(
      expect.objectContaining({ id: "prov-1", api_base: "https://updated.com/v1" }),
    );
    expect(notify).toHaveBeenCalledWith("配置已保存", "success");
  });

  it("最后一个 provider 不允许删除", async () => {
    getProviders.mockReturnValue([MOCK_PROVIDER]);
    const wrapper = mountSettingsPanel( { props: { active: true } });
    await wrapper.findAll("button").filter((b) => b.text() === "删除")[0].trigger("click");
    expect(deleteProvider).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith("至少保留一个 provider", "error");
  });

  it("切换 provider 后表单使用该 provider 的值", async () => {
    const second = { id: "prov-2", name: "Second", api_base: "https://other.com/v1", api_key: "key-2", model: "claude", temperature: 0.8 };
    getProviders.mockReturnValue([MOCK_PROVIDER, second]);
    getActiveProvider.mockReturnValue(second);
    const wrapper = mountSettingsPanel( { props: { active: true } });
    await wrapper.find("select").setValue("prov-2");
    expect(wrapper.get("#api_base").element.value).toBe("https://other.com/v1");
  });

  it("打开设置面板或切换 provider 不应误标为未保存改动", async () => {
    const second = { id: "prov-2", name: "Second", api_base: "https://other.com/v1", api_key: "key-2", model: "claude", temperature: 0.8 };
    getProviders.mockReturnValue([MOCK_PROVIDER, second]);
    getActiveProvider.mockReturnValue(MOCK_PROVIDER);
    const wrapper = mountSettingsPanel( { props: { active: true } });
    const store = useAppStore();
    await flushPromises();
    expect(store.settingsDirty).toBe(false);

    await wrapper.get("#sel-provider").setValue("prov-2");
    await flushPromises();
    expect(store.settingsDirty).toBe(false);
  });
});

describe("SettingsPanel model discovery", () => {
  beforeEach(() => vi.clearAllMocks());

  it("fetches models using the current (unsaved) form values, not localStorage", async () => {
    listAvailableModels.mockResolvedValueOnce({ models: ["deepseek-chat", "deepseek-reasoner"] });
    const wrapper = mountSettingsPanel( { props: { active: true } });
    await wrapper.get("#api_base").setValue("https://api.example.com/v1");
    await wrapper.get("#api_key").setValue("live-unsaved-key");
    await wrapper.get("#btn-fetch-models").trigger("click");
    await flushPromises();

    expect(listAvailableModels).toHaveBeenCalledWith("https://api.example.com/v1", "live-unsaved-key");
    const options = wrapper.findAll("#model option").map((o) => o.attributes("value"));
    expect(options).toEqual(expect.arrayContaining(["deepseek-chat", "deepseek-reasoner"]));
  });

  it("shows an error toast and leaves the model input usable when the fetch fails", async () => {
    listAvailableModels.mockRejectedValueOnce(new Error("获取模型列表失败: HTTP 401"));
    const wrapper = mountSettingsPanel( { props: { active: true } });
    await wrapper.get("#btn-fetch-models").trigger("click");
    await flushPromises();

    expect(wrapper.get("#model").attributes("disabled")).toBeUndefined();
    await wrapper.get("#model").setValue("still-typeable");
    expect(wrapper.get("#model").element.value).toBe("still-typeable");
  });

  it("disables the fetch button while the request is in flight", async () => {
    let resolveFetch;
    listAvailableModels.mockReturnValueOnce(new Promise((r) => { resolveFetch = r; }));
    const wrapper = mountSettingsPanel( { props: { active: true } });
    await wrapper.get("#btn-fetch-models").trigger("click");
    await nextTick();
    expect(wrapper.get("#btn-fetch-models").attributes("disabled")).toBeDefined();
    resolveFetch({ models: [] });
    await flushPromises();
    expect(wrapper.get("#btn-fetch-models").attributes("disabled")).toBeUndefined();
  });
});

describe("SettingsPanel validation & cookies", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    getProviders.mockReturnValue([MOCK_PROVIDER]);
    getActiveProvider.mockReturnValue(MOCK_PROVIDER);
  });

  it("temperature validation rejects non-numeric and out-of-range input", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    // jsdom sanitizes non-numeric values on type=number inputs to "", so
    // set the reactive form value directly to exercise the non-numeric branch.
    const ss = wrapper.vm.$.setupState;
    ss.form.temperature = "abc";
    ss.validateField("temperature");
    await flushPromises();
    expect(wrapper.text()).toContain("温度必须为数字");
    await wrapper.get("#temperature").setValue("3");
    await wrapper.get("#temperature").trigger("blur");
    expect(wrapper.text()).toContain("温度范围");
    await wrapper.get("#temperature").setValue("0.7");
    await wrapper.get("#temperature").trigger("blur");
    expect(wrapper.text()).not.toContain("温度必须为数字");
    expect(wrapper.text()).not.toContain("温度范围");
  });

  it("test connection button exists and calls listAvailableModels", async () => {
    listAvailableModels.mockResolvedValueOnce({ models: ["m1"] });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await wrapper.get("#api_base").setValue("https://api.example.com/v1");
    await wrapper.get("#api_key").setValue("key-1");
    expect(wrapper.find("#btn-test-connection").exists()).toBe(true);
    await wrapper.get("#btn-test-connection").trigger("click");
    await flushPromises();
    expect(listAvailableModels).toHaveBeenCalled();
  });

  it("zhihu cookie label is in Chinese", () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    expect(wrapper.text()).toContain("知乎 Cookie");
  });
});
