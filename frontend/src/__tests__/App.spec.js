import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount } from "@vue/test-utils";
import App from "../App.vue";
import { readingBridge } from "../lib/readingBridge.js";

vi.mock("../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
}));
vi.mock("../lib/api.js", () => ({
  proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
}));

import { confirmDialog } from "../lib/ui.js";
import { proofreadSubtitles } from "../lib/api.js";

describe("App.vue ReadingPanel bridge", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    readingBridge.transcript = null;
    readingBridge.videoId = null;
  });

  it("updatePlaybackTime delegates to the mounted ReadingPanel and affects its rendered output", async () => {
    // A no-op stub exposed method would pass a "doesn't throw" check but
    // could never make this assertion pass — this proves the call actually
    // reached ReadingPanel's internal state and re-rendered the DOM.
    readingBridge.transcript = { lines: [{ start: 0, text: "a" }, { start: 5, text: "b" }] };
    const wrapper = mount(App, { attachTo: document.body });

    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);

    wrapper.unmount();
  });

  it("requestProofread delegates to the mounted ReadingPanel's confirm/API flow, not a no-op stub", async () => {
    readingBridge.videoId = "vid-1";
    const wrapper = mount(App, { attachTo: document.body });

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
});
