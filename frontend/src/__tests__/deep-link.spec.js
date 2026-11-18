// 回归测试：带非 home 的 hash 直接打开页面（深链/刷新）时，App 必须等路由初始
// 导航完成再同步屏幕状态。否则 onMounted 读到 START_LOCATION（name=undefined）
// 会兜底 push('/')，与未完成的初始导航形成 showScreen ↔ afterEach 导航死循环
// （真实浏览器中主线程卡死、内存暴涨）。
//
// createWebHashHistory 在模块创建时快照 location，所以必须先设置 hash、再用
// vi.resetModules + 动态导入拿到"以该 hash 启动"的全新 router/App。
import { describe, it, expect, vi, afterEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { mount, flushPromises } from "@vue/test-utils";

vi.mock("../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
  copyToClipboard: vi.fn(),
}));
vi.mock("../lib/api.js", async (importOriginal) => {
  const actual = await importOriginal();
  return {
    proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
    listAnalyses: vi.fn(() => Promise.resolve({ items: [], total: 0 })),
    deleteAnalyses: vi.fn(() => Promise.resolve({})),
    clearAllAnalyses: vi.fn(() => Promise.resolve({})),
    createAnalyzePayload: vi.fn((url) => ({ url })),
    fetchAnalysisStream: vi.fn(() => Promise.resolve({ body: null })),
    uploadLocalAnalysis: vi.fn(() => Promise.resolve({ body: null })),
    getAnalysisDetail: vi.fn(() => Promise.resolve(null)),
    syncAnalysis: vi.fn(),
    getAnalysisConfig: vi.fn(() => ({})),
    rewriteSummary: vi.fn(),
    commitRewriteSummary: vi.fn(),
    askQuestion: vi.fn(),
    extractRawContent: vi.fn(() => Promise.resolve({ id: "new-1" })),
    getProviders: vi.fn(() => []),
    getActiveProvider: vi.fn(() => null),
    setActiveProvider: vi.fn(),
    saveProvider: vi.fn((p) => ({ ...p, id: "mock-id" })),
    deleteProvider: vi.fn(),
    DEFAULT_CONFIG: { temperature: 0.2 },
    PROVIDER_FIELDS: ["api_base", "api_key", "model", "temperature", "model_modality"],
    getConfigBool: actual.getConfigBool,
  };
});

async function mountAt(hash) {
  vi.resetModules();
  window.location.hash = hash;
  const { router } = await import("../router.js");
  const { default: App } = await import("../App.vue");
  const pinia = createPinia();
  setActivePinia(pinia);
  const wrapper = mount(App, { attachTo: document.body, global: { plugins: [router, pinia] } });
  window.__vidsightApp = wrapper.vm;
  await router.isReady();
  await flushPromises();
  await flushPromises();
  return { wrapper, router };
}

describe("deep-link initial navigation", () => {
  afterEach(() => {
    window.__vidsightApp = undefined;
    window.location.hash = "#/";
  });

  it("直接打开 #/library 时停留在 library，不被兜底 push 回 home", async () => {
    const { wrapper, router } = await mountAt("#/library");
    expect(router.currentRoute.value.name).toBe("library");
    expect(wrapper.get("#screen-library").isVisible()).toBe(true);
    expect(wrapper.get("#screen-home").isVisible()).toBe(false);
    wrapper.unmount();
  });

  it("直接打开 #/settings 时停留在 settings", async () => {
    const { wrapper, router } = await mountAt("#/settings");
    expect(router.currentRoute.value.name).toBe("settings");
    expect(wrapper.get("#screen-settings").isVisible()).toBe(true);
    wrapper.unmount();
  });

  it("直接打开 #/ 时正常进入 home", async () => {
    const { wrapper, router } = await mountAt("#/");
    expect(router.currentRoute.value.name).toBe("home");
    expect(wrapper.get("#screen-home").isVisible()).toBe(true);
    wrapper.unmount();
  });
});
