import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { mount, flushPromises } from "@vue/test-utils";
import App from "../App.vue";
import { useAppStore } from "../stores/app.js";
import { router } from "../router.js";

vi.mock("../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
  copyToClipboard: vi.fn(),
}));
vi.mock("../lib/api.js", async (importOriginal) => {
  const actual = await importOriginal();
  return {
    fetchJson: vi.fn(() => Promise.resolve({ folders: [], tags: [] })),
    proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
    listAnalyses: vi.fn(() => Promise.resolve({ items: [], total: 0 })),
    deleteAnalyses: vi.fn(() => Promise.resolve({})),
    clearAllAnalyses: vi.fn(() => Promise.resolve({})),
    createAnalyzePayload: vi.fn((url) => ({ url })),
    submitAgentAnalysis: vi.fn(() => Promise.resolve({ job_id: "job-1" })),
    getAgentJobStatus: vi.fn(() => Promise.resolve({ status: "running" })),
    getAnalysisDetail: vi.fn(),
    reanalyzeAnalysis: vi.fn(),
    retranscribeAnalysis: vi.fn(),
    syncAnalysis: vi.fn(),
    getAnalysisConfig: vi.fn(() => ({})),
    rewriteSummary: vi.fn(),
    commitRewriteSummary: vi.fn(),
    askQuestion: vi.fn(),
    getProviders: vi.fn(() => []),
    getActiveProvider: vi.fn(() => null),
    setActiveProvider: vi.fn(),
    saveProvider: vi.fn((p) => ({ ...p, id: "mock-id" })),
    deleteProvider: vi.fn(),
    DEFAULT_CONFIG: { temperature: 0.2, use_llm: true },
    PROVIDER_FIELDS: ["api_base", "api_key", "model", "temperature", "model_modality"],
    getConfigBool: actual.getConfigBool,
    getServerConfig: vi.fn(() => Promise.resolve({ has_env_api_key: false })),
  };
});

import LibraryPanel from "../components/LibraryPanel.vue";
import ProcessingPanel from "../components/ProcessingPanel.vue";
import HomeScreen from "../components/HomeScreen.vue";
import WorkbenchPanel from "../components/WorkbenchPanel.vue";
import RewriteModal from "../components/RewriteModal.vue";
import SettingsPanel from "../components/SettingsPanel.vue";
import { confirmDialog, notify } from "../lib/ui.js";
import { reanalyzeAnalysis, retranscribeAnalysis, proofreadSubtitles, listAnalyses, createAnalyzePayload, submitAgentAnalysis, getAnalysisDetail, getServerConfig } from "../lib/api.js";

const DETAIL_FIXTURE = {
  video: { id: "vid-1", title: "示例标题", owner: "up主", platform: "bilibili", duration: 10 },
  summary: { overview: "摘要", chapter_outline: [], key_points: [], keywords: [], action_items: [] },
  transcript: { lines: [{ start: 0, text: "a" }, { start: 5, text: "b" }] },
  archive: null,
};

let mounted = [];
function mountApp() {
  const pinia = createPinia();
  setActivePinia(pinia);
  const wrapper = mount(App, { attachTo: document.body, global: { plugins: [pinia, router] } });
  mounted.push(wrapper);
  return wrapper;
}

describe("App.vue", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getAnalysisDetail.mockResolvedValue(DETAIL_FIXTURE);
    Element.prototype.scrollIntoView = vi.fn();
    localStorage.removeItem("vidsight_active_job");
    // use_llm is read by App's sidebar AI toggle and persisted on toggle;
    // clear it between tests so one test's "set to false" doesn't leak
    // into the next test's "default true" assertion.
    localStorage.removeItem("use_llm");
  });

  afterEach(async () => {
    mounted.forEach((w) => w.unmount());
    mounted = [];
    await router.push("/").catch(() => {});
  });

  it("uses server API key availability on initial home load", async () => {
    getServerConfig.mockResolvedValueOnce({ has_env_api_key: true });
    const wrapper = mountApp();
    await flushPromises();
    expect(useAppStore().hasEnvApiKey).toBe(true);
    expect(wrapper.find("#home-config-banner").exists()).toBe(false);
  });

  it("only labels disposable test libraries, including after navigation", async () => {
    getServerConfig.mockResolvedValueOnce({ sandbox: true });
    const wrapper = mountApp();
    await flushPromises();
    expect(wrapper.get(".sandbox-notice").text()).toContain("临时测试库");
    await wrapper.get("#btn-sidebar-lib").trigger("click");
    await flushPromises();
    expect(wrapper.get(".sandbox-notice").isVisible()).toBe(true);
  });

  it("mounts with the router and shows the home screen by default", async () => {
    const wrapper = mountApp();
    await flushPromises();
    expect(wrapper.find(".sandbox-notice").exists()).toBe(false);
    expect(wrapper.vm.$route).toBeDefined();
    expect(wrapper.find("#screen-home").isVisible()).toBe(true);
    expect(wrapper.find("#screen-home").findComponent(HomeScreen).exists()).toBe(true);
  });

  it("mounts LibraryPanel inside #screen-library and it responds to refreshTick", async () => {
    const wrapper = mountApp();
    await flushPromises();
    expect(wrapper.find("#screen-library").findComponent(LibraryPanel).exists()).toBe(true);
    const store = useAppStore();
    store.refreshLibrary();
    await flushPromises();
    expect(listAnalyses).toHaveBeenCalled();
  });

  it("mounts ProcessingPanel inside #screen-processing", async () => {
    const wrapper = mountApp();
    await flushPromises();
    expect(wrapper.find("#screen-processing").findComponent(ProcessingPanel).exists()).toBe(true);
  });

  it("mounts WorkbenchPanel inside #screen-workbench", async () => {
    const wrapper = mountApp();
    await flushPromises();
    expect(wrapper.find("#screen-workbench").findComponent(WorkbenchPanel).exists()).toBe(true);
  });

  it("startParse delegates to the mounted ProcessingPanel, not a no-op stub", async () => {
    const wrapper = mountApp();
    await flushPromises();
    wrapper.vm.startParse("https://example.com/video");
    await flushPromises();
    expect(createAnalyzePayload).toHaveBeenCalledWith("https://example.com/video");
    expect(submitAgentAnalysis).toHaveBeenCalled();
  });

  it("viewDetail fetches the record, stores it, and switches to the workbench screen", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();

    expect(getAnalysisDetail).toHaveBeenCalledWith("vid-1");
    expect(wrapper.vm.currentVideoId).toBe("vid-1");
    expect(wrapper.find("#screen-workbench").isVisible()).toBe(true);
    expect(wrapper.get("#wb-title").text()).toBe("示例标题");
  });

  it("blocks duplicate reruns while submitting and leaves a newer route alone", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();
    let finish;
    reanalyzeAnalysis.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    const panel = wrapper.findComponent(WorkbenchPanel);
    panel.vm.$emit("reanalyze", "vid-1");
    panel.vm.$emit("retranscribe", "vid-1");
    await flushPromises();
    expect(panel.props("submitting")).toBe("reanalyze");
    expect(reanalyzeAnalysis).toHaveBeenCalledTimes(1);
    expect(retranscribeAnalysis).not.toHaveBeenCalled();
    await router.push({ name: "library" });
    finish({ job_id: "late" });
    await flushPromises();
    expect(panel.props("submitting")).toBeNull();
    expect(useAppStore().activeScreen).toBe("library");
    expect(notify).toHaveBeenCalledWith(expect.stringContaining("任务中心"), "info");
  });

  it("HomeScreen's open event delegates to viewDetail", async () => {
    const wrapper = mountApp();
    wrapper.find("#screen-home").findComponent(HomeScreen).vm.$emit("open", "vid-1");
    await flushPromises();
    expect(getAnalysisDetail).toHaveBeenCalledWith("vid-1");
  });

  describe("router.afterEach screen sync (registered in onMounted, torn down in onUnmounted)", () => {
    // The afterEach hook used to be registered unconditionally at module
    // load time in router.js; it now lives in App.vue's onMounted/onUnmounted
    // instead. These tests navigate an already-mounted app through the
    // router (not through UI clicks or direct store/vm calls) so a
    // regression in that relocated hook would actually be caught.
    it("navigating to a workbench route fetches the record and shows the workbench screen", async () => {
      const wrapper = mountApp();
      await flushPromises();

      await router.push("/workbench/vid-1");
      await flushPromises();

      expect(getAnalysisDetail).toHaveBeenCalledWith("vid-1");
      expect(wrapper.find("#screen-workbench").isVisible()).toBe(true);
    });

    it("navigating to a non-workbench route shows the matching screen", async () => {
      mountApp();
      const store = useAppStore();
      await flushPromises();

      await router.push("/library");
      await flushPromises();

      expect(store.activeScreen).toBe("library");
    });
  });

  it("updatePlaybackTime delegates through WorkbenchPanel to the nested ReadingPanel, not a no-op stub", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();
    await wrapper.find('[data-tab="reading"]').trigger("click");

    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);
  });

  it("requestProofread delegates through WorkbenchPanel to the nested ReadingPanel's confirm/API flow", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();

    const promise = wrapper.vm.requestProofread();
    expect(wrapper.vm.isProofreading).toBe(false);
    await promise;

    expect(confirmDialog).toHaveBeenCalledTimes(1);
    expect(proofreadSubtitles).toHaveBeenCalledWith("vid-1");
  });

  it("ProcessingPanel start event switches to the processing screen", async () => {
    const wrapper = mountApp();
    await flushPromises();
    wrapper.findComponent(ProcessingPanel).vm.$emit("start");
    await wrapper.vm.$nextTick();
    expect(wrapper.find("#screen-processing").isVisible()).toBe(true);
  });

  it("ProcessingPanel complete event stores the data and switches to the workbench screen", async () => {
    const wrapper = mountApp();
    const store = useAppStore();
    await flushPromises();
    wrapper.findComponent(ProcessingPanel).vm.$emit("complete", { video: { id: "vid-2", title: "解析完成的标题" }, summary: {} }, "4.5");
    await flushPromises();
    expect(store.currentVideoId).toBe("vid-2");
    expect(wrapper.find("#screen-workbench").isVisible()).toBe(true);
    expect(wrapper.get("#wb-title").text()).toBe("解析完成的标题");
  });

  it("ProcessingPanel exit event switches back to the home screen", async () => {
    const wrapper = mountApp();
    await flushPromises();
    wrapper.findComponent(ProcessingPanel).vm.$emit("start");
    wrapper.findComponent(ProcessingPanel).vm.$emit("exit");
    await wrapper.vm.$nextTick();
    expect(wrapper.find("#screen-home").isVisible()).toBe(true);
  });

  it("opening rewrite from WorkbenchPanel shows RewriteModal, and success closes it and refetches the record", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();

    wrapper.find("#screen-workbench").findComponent(WorkbenchPanel).vm.$emit("open-rewrite");
    await flushPromises();
    expect(wrapper.find("#rewrite-modal").exists()).toBe(true);

    getAnalysisDetail.mockResolvedValueOnce({ ...DETAIL_FIXTURE, video: { ...DETAIL_FIXTURE.video, title: "改写后的标题" } });
    wrapper.findComponent(RewriteModal).vm.$emit("success");
    await flushPromises();

    expect(wrapper.find("#rewrite-modal").exists()).toBe(false);
    expect(wrapper.get("#wb-title").text()).toBe("改写后的标题");
  });

  it("the refresh event from WorkbenchPanel (proofread done) re-fetches the current record", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();

    getAnalysisDetail.mockResolvedValueOnce({ ...DETAIL_FIXTURE, video: { ...DETAIL_FIXTURE.video, title: "校对后的标题" } });
    wrapper.find("#screen-workbench").findComponent(WorkbenchPanel).vm.$emit("refresh");
    await flushPromises();

    expect(wrapper.get("#wb-title").text()).toBe("校对后的标题");
  });

  it("navigates to the library screen and refreshes it when the workbench emits deleted", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();
    expect(wrapper.find("#screen-workbench").isVisible()).toBe(true);

    listAnalyses.mockClear();
    wrapper.find("#screen-workbench").findComponent(WorkbenchPanel).vm.$emit("deleted");
    await flushPromises();

    expect(wrapper.find("#screen-library").isVisible()).toBe(true);
    expect(wrapper.find("#screen-workbench").isVisible()).toBe(false);
    expect(listAnalyses).toHaveBeenCalled();
  });

  it("keeps opening a new record when deletion of the previous record finishes", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    const workbench = wrapper.findComponent(WorkbenchPanel);
    let resolveDetail;
    getAnalysisDetail.mockImplementationOnce(() => new Promise((resolve) => { resolveDetail = resolve; }));
    const opening = wrapper.vm.viewDetail("vid-2");
    await flushPromises();
    expect(getAnalysisDetail).toHaveBeenLastCalledWith("vid-2");

    workbench.vm.$emit("deleted", "vid-1");
    resolveDetail({ ...DETAIL_FIXTURE, video: { ...DETAIL_FIXTURE.video, id: "vid-2", title: "新记录" } });
    await opening;
    await flushPromises();

    expect(wrapper.vm.$route.params.id).toBe("vid-2");
    expect(wrapper.get("#wb-title").text()).toBe("新记录");
  });

  it("ignores a late detail error after opening a different record", async () => {
    const wrapper = mountApp();
    await flushPromises();
    let rejectDetail;
    getAnalysisDetail.mockImplementationOnce(() => new Promise((_, reject) => { rejectDetail = reject; }));
    const stale = wrapper.vm.viewDetail("stale");
    await flushPromises();
    await wrapper.vm.viewDetail("vid-1");
    rejectDetail(new Error("stale record missing"));
    await stale;
    await flushPromises();

    expect(wrapper.vm.$route.params.id).toBe("vid-1");
    expect(wrapper.get("#wb-title").text()).toBe("示例标题");
  });

  it("open-chat from WorkbenchPanel opens the ChatDrawer", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();

    wrapper.find("#screen-workbench").findComponent(WorkbenchPanel).vm.$emit("open-chat");
    await flushPromises();
    expect(wrapper.get("#chat-drawer").attributes("style")).toContain("display: flex");
  });

  it("postMessage youtube progress events update the workbench's playback time", async () => {
    getAnalysisDetail.mockResolvedValueOnce({ ...DETAIL_FIXTURE, video: { ...DETAIL_FIXTURE.video,
      platform: "youtube", embed_url: "https://www.youtube.com/embed/fixture" } });
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();
    await wrapper.find('[data-tab="reading"]').trigger("click");

    const iframe = wrapper.get("#wb-player").element;
    window.dispatchEvent(new MessageEvent("message", {
      data: JSON.stringify({ event: "infoDelivery", info: { currentTime: 5 } }),
      origin: new URL(iframe.src).origin,
      source: iframe.contentWindow,
    }));
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);
  });

  it("点击侧边栏设置按钮切换到设置屏并高亮按钮", async () => {
    const wrapper = mountApp();
    await flushPromises();

    await wrapper.get("#btn-sidebar-settings").trigger("click");
    await flushPromises();

    expect(wrapper.find("#screen-settings").isVisible()).toBe(true);
    expect(wrapper.find("#screen-home").isVisible()).toBe(false);
    expect(wrapper.get("#btn-sidebar-settings").classes()).toContain("active");
    expect(wrapper.find("#screen-settings").findComponent(SettingsPanel).exists()).toBe(true);
    expect(router.currentRoute.value.path).toBe("/settings");
  });

  it("设置屏不再以弹窗形式存在", () => {
    const wrapper = mountApp();
    expect(wrapper.find("#settings-modal").exists()).toBe(false);
  });

  describe("sidebar browsing history loads on any initial route (regression)", () => {
    async function mountOnRoute(route) {
      listAnalyses.mockClear();
      await router.push(route).catch(() => {});
      const wrapper = mountApp();
      await flushPromises();
      return wrapper;
    }

    it("loads on default home route", async () => {
      await mountOnRoute("/");
      expect(listAnalyses).toHaveBeenCalled();
    });

    it("loads on settings route", async () => {
      const wrapper = await mountOnRoute("/settings");
      expect(listAnalyses).toHaveBeenCalled();
      expect(wrapper.find("#screen-settings").isVisible()).toBe(true);
    });

    it("loads on library route", async () => {
      const wrapper = await mountOnRoute("/library");
      expect(listAnalyses).toHaveBeenCalled();
      expect(wrapper.find("#screen-library").isVisible()).toBe(true);
    });
  });

  describe("sidebar AI toggle persistence", () => {
    it("默认从 localStorage 读取 use_llm（未设置时为 true）", async () => {
      const wrapper = mountApp();
      await flushPromises();
      expect(wrapper.get("#sidebar-ai-toggle").element.checked).toBe(true);
    });

    it("localStorage 中 use_llm=false 时侧边栏开关初始为关闭", async () => {
      localStorage.setItem("use_llm", "false");
      const wrapper = mountApp();
      await flushPromises();
      expect(wrapper.get("#sidebar-ai-toggle").element.checked).toBe(false);
    });

    it("保存设置中的 AI 总结开关后同步到侧栏和移动端", async () => {
      const wrapper = mountApp();
      await flushPromises();
      await wrapper.get("#btn-sidebar-settings").trigger("click");
      await flushPromises();
      await wrapper.get("#use_llm").setValue(false);
      await wrapper.get("#btn-settings-save").trigger("click");
      expect(localStorage.getItem("use_llm")).toBe("false");
      expect(wrapper.get("#sidebar-ai-toggle").element.checked).toBe(false);
      expect(wrapper.get('[aria-label="切换 AI 总结"]').attributes("aria-pressed")).toBe("false");
    });

    it("点击开关立即持久化到 localStorage", async () => {
      const wrapper = mountApp();
      await flushPromises();
      await wrapper.get("#sidebar-ai-toggle").setValue(false);
      expect(localStorage.getItem("use_llm")).toBe("false");
      expect(wrapper.get("#sidebar-ai-toggle").element.checked).toBe(false);
    });
  });

  it("shows the transcript sidebar button", async () => {
    const wrapper = mountApp();
    await flushPromises();
    expect(wrapper.find("#btn-sidebar-transcript").exists()).toBe(true);
  });

  describe("mobile bottom navigation", () => {
    it("渲染六个移动端导航按钮，包含任务中心", async () => {
      const wrapper = mountApp();
      await flushPromises();
      const nav = wrapper.find(".vs-mobile-nav");
      expect(nav.exists()).toBe(true);
      const buttons = nav.findAll(".vs-mobile-nav-btn");
      expect(buttons).toHaveLength(6);
      expect(buttons[5].attributes("aria-label")).toBe("任务中心");
      expect(wrapper.find("#btn-sidebar-jobs").exists()).toBe(true);
      const labels = buttons.map((b) => b.text());
      expect(labels[0]).toContain("新建");
      expect(labels[1]).toContain("内容库");
      expect(labels[2]).toContain("文案");
      expect(labels[3]).toContain("AI");
      expect(labels[4]).toContain("设置");
    });

    it("点击设置按钮切换到设置屏", async () => {
      const wrapper = mountApp();
      await flushPromises();
      const nav = wrapper.find(".vs-mobile-nav");
      const settingsBtn = nav.findAll(".vs-mobile-nav-btn")[4];
      await settingsBtn.trigger("click");
      await flushPromises();
      expect(wrapper.find("#screen-settings").isVisible()).toBe(true);
      expect(settingsBtn.classes()).toContain("active");
    });

    it("点击 AI 按钮切换 use_llm 并反映到 sidebar 开关", async () => {
      const wrapper = mountApp();
      await flushPromises();
      const nav = wrapper.find(".vs-mobile-nav");
      const aiBtn = nav.findAll(".vs-mobile-nav-btn")[3];
      expect(wrapper.get("#sidebar-ai-toggle").element.checked).toBe(true);
      await aiBtn.trigger("click");
      expect(localStorage.getItem("use_llm")).toBe("false");
      expect(wrapper.get("#sidebar-ai-toggle").element.checked).toBe(false);
    });
  });

  it("reattempts fetching a cached record after that record is deleted in the library", async () => {
    const wrapper = mountApp();
    await flushPromises();
    await wrapper.vm.viewDetail("vid-1");
    wrapper.vm.showScreen("library");
    await flushPromises();
    wrapper.findComponent(LibraryPanel).vm.$emit("changed", ["vid-1"]);
    expect(useAppStore().workbenchData).toBeNull();
    getAnalysisDetail.mockRejectedValueOnce(new Error("missing record"));
    await router.push({ name: "workbench", params: { id: "vid-1" } });
    await flushPromises();
    expect(getAnalysisDetail).toHaveBeenCalledTimes(2);
    expect(router.currentRoute.value.name).toBe("library");
  });

  it("reports a detail fetch error and returns home without a secondary exception", async () => {
    const wrapper = mountApp();
    await flushPromises();
    getAnalysisDetail.mockRejectedValueOnce(new Error("offline"));
    await wrapper.vm.viewDetail("missing");
    await flushPromises();
    expect(notify).toHaveBeenCalledWith("无法加载记录: offline", "error");
    expect(router.currentRoute.value.name).toBe("home");
  });


  it("keeps the active workbench visible when proofreading blocks a screen change", async () => {
    const wrapper = mountApp();
    await flushPromises();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();
    const store = useAppStore();
    store.isProofreading = true;
    store.proofreadingTargetId = "vid-1";
    wrapper.vm.showScreen("home");
    await flushPromises();
    expect(store.activeScreen).toBe("workbench");
    expect(router.currentRoute.value.name).toBe("workbench");
    expect(notify).toHaveBeenCalledWith("AI 字幕校对进行中，请稍候再切换", "info");
    store.isProofreading = false;
    store.proofreadingTargetId = null;
  });

  it("extract-raw event from HomeScreen immediately switches to processing and calls startExtract", async () => {
    submitAgentAnalysis.mockClear();
    const wrapper = mountApp();
    await flushPromises();
    wrapper.findComponent(HomeScreen).vm.$emit("extract-raw", "https://example.com/post/1");
    await flushPromises();
    expect(wrapper.find("#screen-processing").isVisible()).toBe(true);
    expect(submitAgentAnalysis).toHaveBeenCalledWith({ url: "https://example.com/post/1", extract_only: true });
  });

});
