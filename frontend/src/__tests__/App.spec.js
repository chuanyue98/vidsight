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
    proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
    listAnalyses: vi.fn(() => Promise.resolve({ items: [], total: 0 })),
    deleteAnalyses: vi.fn(() => Promise.resolve({})),
    clearAllAnalyses: vi.fn(() => Promise.resolve({})),
    createAnalyzePayload: vi.fn((url) => ({ url })),
    fetchAnalysisStream: vi.fn(() => Promise.resolve({ body: null })),
    uploadLocalAnalysis: vi.fn(() => Promise.resolve({ body: null })),
    submitAgentAnalysis: vi.fn(() => Promise.resolve({ job_id: "job-1" })),
    getAgentJobStatus: vi.fn(() => Promise.resolve({ status: "running" })),
    getAnalysisDetail: vi.fn(),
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
    DEFAULT_CONFIG: { temperature: 0.2 },
    getConfigBool: actual.getConfigBool,
  };
});

import LibraryPanel from "../components/LibraryPanel.vue";
import ProcessingPanel from "../components/ProcessingPanel.vue";
import HomeScreen from "../components/HomeScreen.vue";
import WorkbenchPanel from "../components/WorkbenchPanel.vue";
import RewriteModal from "../components/RewriteModal.vue";
import SettingsPanel from "../components/SettingsPanel.vue";
import { confirmDialog } from "../lib/ui.js";
import { proofreadSubtitles, listAnalyses, createAnalyzePayload, submitAgentAnalysis, getAnalysisDetail } from "../lib/api.js";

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
  });

  afterEach(async () => {
    mounted.forEach((w) => w.unmount());
    mounted = [];
    await router.push("/").catch(() => {});
  });

  it("mounts with the router and shows the home screen by default", async () => {
    const wrapper = mountApp();
    await flushPromises();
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

  it("open-chat from WorkbenchPanel opens the ChatDrawer", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();

    wrapper.find("#screen-workbench").findComponent(WorkbenchPanel).vm.$emit("open-chat");
    await flushPromises();
    expect(wrapper.get("#chat-drawer").attributes("style")).toContain("display: flex");
  });

  it("postMessage youtube progress events update the workbench's playback time", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();
    await wrapper.find('[data-tab="reading"]').trigger("click");

    window.dispatchEvent(new MessageEvent("message", {
      data: JSON.stringify({ event: "infoDelivery", info: { currentTime: 5 } }),
      origin: window.location.origin,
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
});
