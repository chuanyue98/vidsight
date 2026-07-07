import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount } from "@vue/test-utils";
import App from "../App.vue";
import { readingBridge } from "../lib/readingBridge.js";
import { router } from "../router.js";

vi.mock("../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
}));
vi.mock("../lib/api.js", () => ({
  proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
  listAnalyses: vi.fn(() => Promise.resolve({ items: [], total: 0 })),
  deleteAnalyses: vi.fn(() => Promise.resolve({})),
  clearAllAnalyses: vi.fn(() => Promise.resolve({})),
  createAnalyzePayload: vi.fn((url) => ({ url })),
  fetchAnalysisStream: vi.fn(() => Promise.resolve({ body: null })),
  uploadLocalAnalysis: vi.fn(() => Promise.resolve({ body: null })),
}));

import { flushPromises } from "@vue/test-utils";
import LibraryPanel from "../components/LibraryPanel.vue";
import ProcessingPanel from "../components/ProcessingPanel.vue";
import { libraryBridge } from "../lib/libraryBridge.js";
import { confirmDialog } from "../lib/ui.js";
import { proofreadSubtitles, listAnalyses, createAnalyzePayload, fetchAnalysisStream } from "../lib/api.js";

describe("App.vue ReadingPanel bridge", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    readingBridge.transcript = null;
    readingBridge.videoId = null;
  });

  it("can mount with the router", () => {
    const wrapper = mount(App, {
      global: {
        plugins: [router]
      }
    });
    expect(wrapper.vm.$route).toBeDefined();
    wrapper.unmount();
  });

  it("updatePlaybackTime delegates to the mounted ReadingPanel and affects its rendered output", async () => {
    // A no-op stub exposed method would pass a "doesn't throw" check but
    // could never make this assertion pass — this proves the call actually
    // reached ReadingPanel's internal state and re-rendered the DOM.
    readingBridge.transcript = { lines: [{ start: 0, text: "a" }, { start: 5, text: "b" }] };
    const wrapper = mount(App, {
      attachTo: document.body,
      global: {
        plugins: [router]
      }
    });

    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);

    wrapper.unmount();
  });

  it("requestProofread delegates to the mounted ReadingPanel's confirm/API flow, not a no-op stub", async () => {
    readingBridge.videoId = "vid-1";
    const wrapper = mount(App, {
      attachTo: document.body,
      global: {
        plugins: [router]
      }
    });

    const promise = wrapper.vm.requestProofread();
    expect(wrapper.vm.isProofreading).toBe(false); // still awaiting confirmDialog
    await promise;

    // A no-op stub could never call these — proves the call reached
    // ReadingPanel's actual requestProofread() implementation.
    expect(confirmDialog).toHaveBeenCalledTimes(1);
    expect(proofreadSubtitles).toHaveBeenCalledWith("vid-1");
    expect(wrapper.vm.isProofreading).toBe(false); // reset after completion

    wrapper.unmount();
  });

  it("mounts LibraryPanel inside #screen-library and it responds to refreshTick", async () => {
    const wrapper = mount(App, {
      attachTo: document.body,
      global: {
        plugins: [router]
      }
    });
    const panel = wrapper.findComponent(LibraryPanel);
    expect(panel.exists()).toBe(true);
    expect(wrapper.find("#screen-library").findComponent(LibraryPanel).exists()).toBe(true);

    // 桥接真的通：拨 refreshTick 触发面板拉数据
    libraryBridge.refreshTick++;
    await flushPromises();
    expect(listAnalyses).toHaveBeenCalled();

    wrapper.unmount();
  });

  it("mounts ProcessingPanel inside #screen-processing", () => {
    const wrapper = mount(App, {
      attachTo: document.body,
      global: {
        plugins: [router]
      }
    });
    expect(wrapper.find("#screen-processing").findComponent(ProcessingPanel).exists()).toBe(true);
    wrapper.unmount();
  });

  it("startParse delegates to the mounted ProcessingPanel, not a no-op stub", async () => {
    const wrapper = mount(App, {
      attachTo: document.body,
      global: {
        plugins: [router]
      }
    });

    wrapper.vm.startParse("https://example.com/video");
    await flushPromises();

    // A no-op stub could never reach these — proves the call reached
    // ProcessingPanel's real startParse/runPipeline implementation.
    expect(createAnalyzePayload).toHaveBeenCalledWith("https://example.com/video");
    expect(fetchAnalysisStream).toHaveBeenCalled();

    wrapper.unmount();
  });
});
