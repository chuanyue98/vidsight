import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia } from "pinia";
import SettingsPanel from "../SettingsPanel.vue";
import { useAppStore } from "../../stores/app.js";
import { getActiveProvider, getProviders, installStoreModel, listStoreModels } from "../../lib/api.js";
import { confirmDialog, promptDialog } from "../../lib/ui.js";

vi.mock("../../lib/ui.js", () => ({ notify: vi.fn(), promptDialog: vi.fn(), confirmDialog: vi.fn() }));
vi.mock("../../lib/api.js", async (importOriginal) => ({
  ...await importOriginal(),
  getServerConfig: vi.fn(async () => ({})),
  fetchJson: vi.fn(async () => ({})),
  listAvailableModels: vi.fn(async () => ({ models: [] })),
  listStoreModels: vi.fn(async () => ({ models: [] })),
  installStoreModel: vi.fn(),
  removeStoreModel: vi.fn(),
}));

let panel;
function openSettings() {
  panel = mount(SettingsPanel, { props: { active: true }, global: { plugins: [createPinia()] } });
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
});
afterEach(() => {
  panel?.unmount();
  panel = null;
  vi.useRealTimers();
  localStorage.clear();
});

it("新增、保存和删除服务商时保留其它设置的未保存状态", async () => {
  openSettings();
  await flushPromises();
  const store = useAppStore();
  const initial = getActiveProvider();
  const button = (label) => panel.findAll("#sec-llm button").find((b) => b.text() === label);
  promptDialog.mockResolvedValueOnce("  第二个  ");
  await button("新增").trigger("click");
  await flushPromises();
  expect(getActiveProvider().name).toBe("第二个");
  expect(store.settingsDirty).toBe(false);
  await panel.get("#model").setValue("sample-model");
  await panel.get("#btn-settings-save").trigger("click");
  expect(getActiveProvider().model).toBe("sample-model");
  expect(getProviders()[0]).toEqual(initial);

  await panel.get("#asr_language").setValue("English");
  confirmDialog.mockResolvedValueOnce(true);
  await button("删除").trigger("click");
  await flushPromises();
  expect(getActiveProvider()).toEqual(initial);
  expect(panel.get("#model").element.value).toBe(initial.model);
  expect(panel.get("#asr_language").element.value).toBe("English");
  expect(store.settingsDirty).toBe(true);
});

it("保留云端自定义模型并将本地引擎与模型一起保存", async () => {
  localStorage.setItem("asr_backend", "cloud");
  localStorage.setItem("asr_model", "sample-speech");
  openSettings();
  await flushPromises();
  expect(panel.get("#asr_model").element.value).toBe("sample-speech");
  expect(useAppStore().settingsDirty).toBe(false);
  await panel.get("#btn-asr-mode-local").trigger("click");
  await panel.get("#btn-asr-engine-funasr").trigger("click");
  expect(panel.get("#asr_model").element.value).toBe("paraformer-zh");
  await panel.get("#asr_model").setValue("SenseVoiceSmall");
  await panel.get("#btn-settings-save").trigger("click");
  expect(localStorage.getItem("asr_backend")).toBe("funasr");
  expect(localStorage.getItem("asr_model")).toBe("SenseVoiceSmall");
});

it("转写选项与管理列表共用一次刷新，卸载后不再轮询", async () => {
  vi.useFakeTimers();
  const id = "whisper-base";
  listStoreModels.mockResolvedValueOnce({ models: [{ id, status: "not_installed" }] })
    .mockResolvedValueOnce({ models: [{ id, status: "installing", progress: 0.36 }] });
  openSettings();
  await flushPromises();
  await panel.get("#sec-models button").trigger("click");
  await flushPromises();
  expect(installStoreModel).toHaveBeenCalledWith(id);
  expect(panel.get(".asr-model-status").text()).toContain("36%");
  expect(panel.get("#sec-models").text()).toContain("36%");
  expect(listStoreModels).toHaveBeenCalledTimes(2);
  panel.unmount();
  panel = null;
  await vi.advanceTimersByTimeAsync(6000);
  expect(listStoreModels).toHaveBeenCalledTimes(2);
});
