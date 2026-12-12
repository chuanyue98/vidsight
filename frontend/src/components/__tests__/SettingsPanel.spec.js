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
    listStoreModels: vi.fn(),
    installStoreModel: vi.fn(),
    removeStoreModel: vi.fn(),
    getProviders: vi.fn(() => []),
    getActiveProvider: vi.fn(() => null),
    setActiveProvider: vi.fn(),
    saveProvider: vi.fn((p) => ({ ...p, id: "mock-id" })),
    deleteProvider: vi.fn(),
    DEFAULT_CONFIG: { api_base: "https://api.deepseek.com/v1", model: "deepseek-chat", temperature: 0.2, model_modality: "auto" },
    PROVIDER_FIELDS: ["api_base", "api_key", "model", "temperature", "model_modality"],
    getConfigBool: actual.getConfigBool,
    getServerConfig: vi.fn(() => Promise.resolve({})),
    fetchJson: vi.fn(async () => ({ available: true, engine: "chrome", message: "已检测到 Google Chrome。" })),
  };
});
import {
  listAvailableModels,
  listStoreModels,
  installStoreModel,
  removeStoreModel,
  getProviders,
  getActiveProvider,
  saveProvider,
  setActiveProvider,
  deleteProvider,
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
    listStoreModels.mockResolvedValue({ models: [], total_bytes: 0, models_dir: "" });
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

  it("渲染 9 个分组卡片和对应锚点", () => {
    const wrapper = mountSettingsPanel( { props: { active: true } });
    const anchors = wrapper.findAll(".vs-settings-anchor");
    expect(anchors).toHaveLength(9);
    expect(wrapper.get("#sec-platforms").text()).toContain("平台支持");
    expect(wrapper.find("#sec-backup").exists()).toBe(true);
    expect(wrapper.find("#sec-appearance").exists()).toBe(true);
    expect(wrapper.find("#sec-llm").exists()).toBe(true);
    expect(wrapper.find("#sec-asr").exists()).toBe(true);
    expect(wrapper.find("#sec-models").exists()).toBe(true);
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
  beforeEach(() => {
    vi.clearAllMocks();
    listAvailableModels.mockReset().mockResolvedValue({ models: [] });
    const providerWithoutKey = { ...MOCK_PROVIDER, api_key: "" };
    getProviders.mockReturnValue([providerWithoutKey]);
    getActiveProvider.mockReturnValue(providerWithoutKey);
  });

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

  it("ignores a model list that arrives after switching to a provider without a key", async () => {
    let resolveFetch;
    listAvailableModels.mockReturnValueOnce(new Promise((resolve) => { resolveFetch = resolve; }));
    const second = { ...MOCK_PROVIDER, id: "prov-2", name: "Second", api_key: "" };
    getProviders.mockReturnValue([MOCK_PROVIDER, second]);
    getActiveProvider.mockReturnValue(MOCK_PROVIDER);
    const wrapper = mountSettingsPanel({ props: { active: true } });

    expect(wrapper.get("#btn-fetch-models").attributes("disabled")).toBeDefined();
    await wrapper.get("#sel-provider").setValue("prov-2");
    expect(wrapper.get("#btn-fetch-models").attributes("disabled")).toBeUndefined();
    resolveFetch({ models: ["stale-model"] });
    await flushPromises();

    expect(listAvailableModels).toHaveBeenCalledTimes(1);
    expect(wrapper.findAll("#model option")).toHaveLength(0);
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

describe("SettingsPanel 测试连接按钮", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getProviders.mockReturnValue([MOCK_PROVIDER]);
    getActiveProvider.mockReturnValue(MOCK_PROVIDER);
  });

  it("成功时 notify 模型数量", async () => {
    // mount-time onFetchModels(true) consumes the first resolved value, so
    // use mockResolvedValue (not Once) to keep the mock alive for the
    // subsequent "测试连接" click.
    listAvailableModels.mockResolvedValue({ models: ["m1", "m2", "m3"] });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    notify.mockClear();
    await wrapper.get("#btn-test-connection").trigger("click");
    await flushPromises();
    expect(notify).toHaveBeenCalledWith("连接成功：检测到 3 个可用模型", "success");
  });

  it("失败时透出错误消息", async () => {
    listAvailableModels.mockRejectedValue(new Error("HTTP 401"));
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    notify.mockClear();
    await wrapper.get("#btn-test-connection").trigger("click");
    await flushPromises();
    expect(notify).toHaveBeenCalledWith("连接失败：HTTP 401", "error");
  });

  it("api_base/api_key 为空时不发请求并提示", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    // 把 mount-time onFetchModels(true) 的调用记录清掉，确保后续断言
    // 只看 "测试连接" 按钮触发的调用。
    listAvailableModels.mockClear();
    await wrapper.get("#api_base").setValue("");
    await wrapper.get("#api_key").setValue("");
    await wrapper.get("#btn-test-connection").trigger("click");
    await flushPromises();
    expect(listAvailableModels).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith("请先填写 API Base 与 API Key", "error");
  });

  it("请求中禁用按钮", async () => {
    let resolveFetch;
    const pending = new Promise((r) => { resolveFetch = r; });
    // Use mockReturnValue so both mount-time onFetchModels(true) and the
    // test-connection click observe the same pending promise; the button's
    // disabled state is driven by the `testing` ref, which is only flipped
    // by onTestConnection, not by onFetchModels.
    listAvailableModels.mockReturnValue(pending);
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    await wrapper.get("#btn-test-connection").trigger("click");
    await nextTick();
    expect(wrapper.get("#btn-test-connection").attributes("disabled")).toBeDefined();
    resolveFetch({ models: [] });
    await flushPromises();
    expect(wrapper.get("#btn-test-connection").attributes("disabled")).toBeUndefined();
  });

  it("测试连接成功后不替换模型下拉，已选模型保留", async () => {
    listAvailableModels.mockResolvedValue({ models: ["m1", "m2"] });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const before = wrapper.get("#api_base").element.value;
    await wrapper.get("#btn-test-connection").trigger("click");
    await flushPromises();
    // api_base / model 不应被测试连接改动
    expect(wrapper.get("#api_base").element.value).toBe(before);
  });
});

describe("SettingsPanel 字段校验", () => {
  beforeEach(() => vi.clearAllMocks());

  it("api_base 不以 http:// 或 https:// 开头时报错", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await wrapper.get("#api_base").setValue("api.deepseek.com/v1");
    await wrapper.get("#api_base").trigger("blur");
    const errs = wrapper.findAll('[style*="color: var(--err); font-size: 11px"]');
    expect(errs.filter((e) => e.text().includes("URL"))).toHaveLength(1);
  });

  it("api_base 以 http:// 开头通过校验", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await wrapper.get("#api_base").setValue("http://localhost:8000/v1");
    await wrapper.get("#api_base").trigger("blur");
    const errs = wrapper.findAll('[style*="color: var(--err); font-size: 11px"]');
    expect(errs.filter((e) => e.text().includes("URL"))).toHaveLength(0);
  });

  it("temperature 非数字时报错", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await wrapper.get("#temperature").setValue("abc");
    await wrapper.get("#temperature").trigger("blur");
    expect(wrapper.text()).toContain("Temperature 必须是数字");
  });

  it("temperature 超出 0–2 范围时报错", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await wrapper.get("#temperature").setValue("3.5");
    await wrapper.get("#temperature").trigger("blur");
    expect(wrapper.text()).toContain("取值范围为 0–2");
  });

  it("temperature 为空时不报错（保存时回退到默认）", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await wrapper.get("#temperature").setValue("");
    await wrapper.get("#temperature").trigger("blur");
    expect(wrapper.text()).not.toContain("Temperature");
  });

  it("temperature 越界时保存不被拦截，但落盘的是默认值而非越界值", async () => {
    // 保存不再因 LLM 字段被拦截（见 81e34a5），可越界值也不能真的存进去：
    // 后端 schema 限定 0–2，存下 5 会让之后每次解析都 422。
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await wrapper.get("#temperature").setValue("5");
    await wrapper.get("#btn-settings-save").trigger("click");
    await flushPromises();
    expect(notify).toHaveBeenCalledWith("配置已保存", "success");
    expect(saveProvider).toHaveBeenCalledWith(
      expect.objectContaining({ temperature: 0.2 }),
    );
  });

  it("temperature 越界时输入框仍会标红提示", async () => {
    // 保存不拦截，但字段级校验仍要给出可见反馈。
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await wrapper.get("#temperature").setValue("5");
    await wrapper.get("#temperature").trigger("blur");
    expect(wrapper.text()).toContain("Temperature 取值范围为 0–2");
  });
});

describe("SettingsPanel 知乎 Cookie 标签", () => {
  it("标签文案明确「仅知乎平台使用」", () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    // 至少有一处提到「知乎」「仅」
    expect(wrapper.text()).toMatch(/知乎.*Cookie.*仅知乎/);
  });

  it("placeholder 提示 z_c0 示例", () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    expect(wrapper.get("#zhihu_cookies").attributes("placeholder")).toContain("z_c0");
  });
});

describe("SettingsPanel 视觉一致性", () => {
  it("删除按钮使用 --err token，而非硬编码 danger 颜色", () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    const deleteBtn = wrapper.findAll("button").find((b) => b.text() === "删除");
    expect(deleteBtn).toBeDefined();
    expect(deleteBtn.attributes("style")).toContain("var(--err)");
    expect(deleteBtn.attributes("style")).not.toContain("var(--danger");
  });

  it("主题 radio 共享同一个 name 形成 radio group", () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    const radios = wrapper.findAll('input[type="radio"]');
    expect(radios.length).toBeGreaterThanOrEqual(2);
    const names = new Set(radios.map((r) => r.attributes("name")));
    expect(names.size).toBe(1);
    expect([...names][0]).toBeTruthy();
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
    const ss = wrapper.vm.$.setupState;
    ss.form.temperature = "abc";
    ss.validateField("temperature");
    await flushPromises();
    expect(wrapper.text()).toContain("Temperature 必须是数字");
    await wrapper.get("#temperature").setValue("3");
    await wrapper.get("#temperature").trigger("blur");
    expect(wrapper.text()).toContain("取值范围为 0–2");
    await wrapper.get("#temperature").setValue("0.7");
    await wrapper.get("#temperature").trigger("blur");
    expect(wrapper.text()).not.toContain("Temperature 必须是数字");
    expect(wrapper.text()).not.toContain("取值范围为 0–2");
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

describe("SettingsPanel 模型管理", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    getProviders.mockReturnValue([MOCK_PROVIDER]);
    getActiveProvider.mockReturnValue(MOCK_PROVIDER);
    listStoreModels.mockResolvedValue({ models: [], total_bytes: 0, models_dir: "" });
  });

  it("渲染模型状态徽标", async () => {
    listStoreModels.mockResolvedValue({
      models: [
        { id: "whisper-base", backend: "faster-whisper", status: "installed", installed_bytes: 100, progress: null, error: null },
        { id: "whisper-tiny", backend: "faster-whisper", status: "not_installed", installed_bytes: 0, progress: null, error: null },
      ],
      total_bytes: 100,
      models_dir: "/tmp/models",
    });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    expect(wrapper.find("#sec-models").exists()).toBe(true);
    expect(wrapper.text()).toContain("whisper-base");
    expect(wrapper.text()).toContain("已安装");
    expect(wrapper.text()).toContain("未安装");
  });

  it("安装中显示进度百分比", async () => {
    listStoreModels.mockResolvedValue({
      models: [{ id: "whisper-base", backend: "faster-whisper", status: "installing", installed_bytes: 50, progress: 0.42, error: null }],
      total_bytes: 50,
      models_dir: "/tmp/models",
    });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    expect(wrapper.text()).toContain("42%");
  });

  it("安装按钮触发 installStoreModel 并刷新列表", async () => {
    listStoreModels.mockResolvedValue({
      models: [{ id: "whisper-tiny", backend: "faster-whisper", status: "not_installed", installed_bytes: 0, progress: null, error: null }],
      total_bytes: 0,
      models_dir: "/tmp/models",
    });
    installStoreModel.mockResolvedValue({ status: "started" });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    listStoreModels.mockClear();
    const btn = wrapper.findAll("button").find((b) => b.text() === "安装");
    expect(btn).toBeDefined();
    await btn.trigger("click");
    await flushPromises();
    expect(installStoreModel).toHaveBeenCalledWith("whisper-tiny");
    expect(listStoreModels).toHaveBeenCalled();
  });

  it("删除按钮触发 removeStoreModel", async () => {
    listStoreModels.mockResolvedValue({
      models: [{ id: "whisper-base", backend: "faster-whisper", status: "installed", installed_bytes: 100, progress: null, error: null }],
      total_bytes: 100,
      models_dir: "/tmp/models",
    });
    removeStoreModel.mockResolvedValue({ status: "ok" });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const btn = wrapper.find("#sec-models").findAll("button").find((b) => b.text() === "删除");
    expect(btn).toBeDefined();
    await btn.trigger("click");
    await flushPromises();
    expect(removeStoreModel).toHaveBeenCalledWith("whisper-base");
  });

  it("删除按钮使用 --err token", async () => {
    listStoreModels.mockResolvedValue({
      models: [{ id: "whisper-base", backend: "faster-whisper", status: "installed", installed_bytes: 100, progress: null, error: null }],
      total_bytes: 100,
      models_dir: "/tmp/models",
    });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const delBtn = wrapper.find("#sec-models").findAll("button").find((b) => b.text() === "删除");
    expect(delBtn.attributes("style")).toContain("var(--err)");
  });

  it("离开设置后迟到的模型列表不会重启轮询", async () => {
    vi.useFakeTimers();
    let resolveModels;
    listStoreModels.mockReturnValueOnce(new Promise((resolve) => { resolveModels = resolve; }));
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await wrapper.setProps({ active: false });
    resolveModels({ models: [{ id: "whisper-base", status: "installing" }] });
    await flushPromises();
    await vi.advanceTimersByTimeAsync(6000);
    expect(listStoreModels).toHaveBeenCalledTimes(1);
    wrapper.unmount();
    vi.useRealTimers();
  });

  it("无安装中模型时停止轮询", async () => {
    vi.useFakeTimers();
    const clearSpy = vi.spyOn(global, "clearInterval");
    const setSpy = vi.spyOn(global, "setInterval");
    listStoreModels
      .mockResolvedValueOnce({
        models: [{ id: "whisper-base", backend: "faster-whisper", status: "installing", installed_bytes: 50, progress: 0.42, error: null }],
        total_bytes: 50,
        models_dir: "/tmp/models",
      })
      .mockResolvedValueOnce({
        models: [{ id: "whisper-base", backend: "faster-whisper", status: "installed", installed_bytes: 100, progress: null, error: null }],
        total_bytes: 100,
        models_dir: "/tmp/models",
      });
    mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    expect(setSpy).toHaveBeenCalled();
    clearSpy.mockClear();
    await vi.runOnlyPendingTimers();
    await flushPromises();
    expect(clearSpy).toHaveBeenCalled();
    vi.useRealTimers();
  });

  it("轮询中的失败不弹错误通知", async () => {
    vi.useFakeTimers();
    listStoreModels
      .mockResolvedValueOnce({
        models: [{ id: "whisper-base", backend: "faster-whisper", status: "installing", installed_bytes: 50, progress: 0.42, error: null }],
        total_bytes: 50,
        models_dir: "/tmp/models",
      })
      .mockRejectedValueOnce(new Error("boom"));
    notify.mockClear();
    mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    await vi.runOnlyPendingTimers();
    await flushPromises();
    expect(notify).not.toHaveBeenCalled();
    vi.useRealTimers();
  });
});

describe("SettingsPanel ASR 卡片结构", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    getProviders.mockReturnValue([MOCK_PROVIDER]);
    getActiveProvider.mockReturnValue(MOCK_PROVIDER);
    listStoreModels.mockResolvedValue({ models: [], total_bytes: 0, models_dir: "" });
  });

  it("默认(本地)显示引擎/模型/语言,隐藏云端字段", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    expect(wrapper.find("#asr-local-fields").exists()).toBe(true);
    expect(wrapper.find("#asr-cloud-fields").exists()).toBe(false);
    expect(wrapper.find("#asr_language").exists()).toBe(true);
  });

  it("切到云端显示云端字段并把本地预设模型重置为 whisper-1", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    await wrapper.find("#btn-asr-mode-cloud").trigger("click");
    await flushPromises();
    expect(wrapper.find("#asr-cloud-fields").exists()).toBe(true);
    expect(wrapper.find("#asr-local-fields").exists()).toBe(false);
    expect(wrapper.find("#asr_model").element.value).toBe("whisper-1");
    expect(wrapper.find("#asr_api_base").exists()).toBe(true);
  });

  it("从云端切回本地恢复本地字段", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    await wrapper.find("#btn-asr-mode-cloud").trigger("click");
    await flushPromises();
    await wrapper.find("#btn-asr-mode-local").trigger("click");
    await flushPromises();
    expect(wrapper.find("#asr-local-fields").exists()).toBe(true);
    expect(wrapper.find("#asr-cloud-fields").exists()).toBe(false);
  });

  it("引擎分段切换模型列表并重置不允许的模型", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    expect(wrapper.find("#asr_model").element.value).toBe("base");
    await wrapper.find("#btn-asr-engine-funasr").trigger("click");
    await flushPromises();
    const options = wrapper.find("#asr_model").findAll("option").map((o) => o.element.value);
    expect(options).toEqual(["paraformer-zh", "SenseVoiceSmall"]);
    expect(wrapper.find("#asr_model").element.value).toBe("paraformer-zh");
  });
});

describe("SettingsPanel ASR 模型状态行", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    getProviders.mockReturnValue([MOCK_PROVIDER]);
    getActiveProvider.mockReturnValue(MOCK_PROVIDER);
    listStoreModels.mockResolvedValue({ models: [], total_bytes: 0, models_dir: "" });
  });

  it("模型下拉选项带状态标记", async () => {
    listStoreModels.mockResolvedValue({
      models: [
        { id: "whisper-tiny", backend: "faster-whisper", status: "not_installed", installed_bytes: 0, expected_bytes: 78207087, progress: null, error: null },
        { id: "whisper-base", backend: "faster-whisper", status: "installed", installed_bytes: 147887230, expected_bytes: 147886409, progress: null, error: null },
        { id: "whisper-small", backend: "faster-whisper", status: "installing", installed_bytes: 100, expected_bytes: 486215847, progress: 0.42, error: null },
      ],
      total_bytes: 0,
      models_dir: "",
    });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const labels = wrapper.findAll("#asr_model option").map((o) => o.element.textContent);
    expect(labels[0]).toContain("tiny");
    expect(labels[0]).toContain("未安装");
    expect(labels[1]).toContain("已安装");
    expect(labels[2]).toContain("安装中 42%");
  });

  it("选中已安装模型显示状态行与删除按钮", async () => {
    listStoreModels.mockResolvedValue({
      models: [
        { id: "whisper-base", backend: "faster-whisper", status: "installed", installed_bytes: 147887230, expected_bytes: 147886409, progress: null, error: null },
      ],
      total_bytes: 0,
      models_dir: "",
    });
    removeStoreModel.mockResolvedValue({ status: "ok" });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const status = wrapper.find(".asr-model-status");
    expect(status.exists()).toBe(true);
    expect(status.text()).toContain("已安装");
    const btn = status.findAll("button").find((b) => b.text() === "删除");
    expect(btn).toBeDefined();
    await btn.trigger("click");
    await flushPromises();
    expect(removeStoreModel).toHaveBeenCalledWith("whisper-base");
  });

  it("选中未安装模型显示安装按钮并触发安装", async () => {
    listStoreModels.mockResolvedValue({
      models: [
        { id: "whisper-base", backend: "faster-whisper", status: "not_installed", installed_bytes: 0, expected_bytes: 147886409, progress: null, error: null },
      ],
      total_bytes: 0,
      models_dir: "",
    });
    installStoreModel.mockResolvedValue({ status: "started" });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const status = wrapper.find(".asr-model-status");
    expect(status.exists()).toBe(true);
    const btn = status.findAll("button").find((b) => b.text() === "安装");
    expect(btn).toBeDefined();
    await btn.trigger("click");
    await flushPromises();
    expect(installStoreModel).toHaveBeenCalledWith("whisper-base");
    expect(listStoreModels).toHaveBeenCalled();
  });

  it("安装中显示进度百分比且无按钮", async () => {
    listStoreModels.mockResolvedValue({
      models: [
        { id: "whisper-base", backend: "faster-whisper", status: "installing", installed_bytes: 50, expected_bytes: 147886409, progress: 0.42, error: null },
      ],
      total_bytes: 0,
      models_dir: "",
    });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const status = wrapper.find(".asr-model-status");
    expect(status.text()).toContain("42%");
    expect(status.findAll("button")).toHaveLength(0);
  });

  it("已损坏显示错误文案与重新安装按钮", async () => {
    listStoreModels.mockResolvedValue({
      models: [
        { id: "whisper-base", backend: "faster-whisper", status: "corrupt", installed_bytes: 100, expected_bytes: 147886409, progress: null, error: "下载后校验失败" },
      ],
      total_bytes: 0,
      models_dir: "",
    });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const status = wrapper.find(".asr-model-status");
    expect(status.text()).toContain("已损坏");
    expect(status.text()).toContain("下载后校验失败");
    const btn = status.findAll("button").find((b) => b.text() === "重新安装");
    expect(btn).toBeDefined();
  });
});

describe("SettingsPanel model_modality and enable_ocr", () => {
  beforeEach(() => {
    localStorage.clear();
    getProviders.mockReturnValue([{ id: "prov-1", name: "Test", api_base: "https://test.com/v1", api_key: "key-1", model: "gpt-4", temperature: 0.5 }]);
    getActiveProvider.mockReturnValue({ id: "prov-1", name: "Test", api_base: "https://test.com/v1", api_key: "key-1", model: "gpt-4", temperature: 0.5 });
  });

  it("#model_modality select renders with auto default when provider has no model_modality", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const select = wrapper.find("#model_modality");
    expect(select.exists()).toBe(true);
    expect(select.element.value).toBe("auto");
  });

  it("#model_modality select renders with provider's saved model_modality", async () => {
    getActiveProvider.mockReturnValue({ id: "prov-1", name: "Test", api_base: "https://test.com/v1", api_key: "key-1", model: "gpt-4", temperature: 0.5, model_modality: "vision" });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const select = wrapper.find("#model_modality");
    expect(select.exists()).toBe(true);
    expect(select.element.value).toBe("vision");
  });

  it("model_modality is included in saveProvider call on save", async () => {
    getActiveProvider.mockReturnValue({ id: "prov-1", name: "Test", api_base: "https://test.com/v1", api_key: "key-1", model: "gpt-4", temperature: 0.5 });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const select = wrapper.find("#model_modality");
    await select.setValue("vision");
    const saveBtn = wrapper.findAll("button").find((b) => b.text().includes("保存"));
    expect(saveBtn).toBeDefined();
    await saveBtn.trigger("click");
    await flushPromises();
    expect(saveProvider).toHaveBeenCalledWith(
      expect.objectContaining({ model_modality: "vision" }),
    );
  });

  it("#enable_ocr checkbox renders and defaults to checked", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const checkbox = wrapper.find("#enable_ocr");
    expect(checkbox.exists()).toBe(true);
    expect(checkbox.element.checked).toBe(true);
  });

  it("#enable_ocr can be unchecked and saves to localStorage", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const checkbox = wrapper.find("#enable_ocr");
    await checkbox.setValue(false);
    const saveBtn = wrapper.findAll("button").find((b) => b.text().includes("保存"));
    await saveBtn.trigger("click");
    await flushPromises();
    expect(localStorage.getItem("enable_ocr")).toBe("false");
  });
});
