import { describe, it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";
import App from "../App.vue";

vi.mock("../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(false)),
}));
vi.mock("../lib/api.js", () => ({
  proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
}));

describe("App.vue ReadingPanel bridge", () => {
  it("exposes requestProofread/updatePlaybackTime/isProofreading that delegate to ReadingPanel", async () => {
    const wrapper = mount(App, { attachTo: document.body });
    expect(wrapper.vm.isProofreading).toBe(false);
    expect(() => wrapper.vm.updatePlaybackTime(5)).not.toThrow();
    await wrapper.vm.requestProofread(); // confirmDialog mocked to resolve false -> no-op, must not throw
    expect(wrapper.vm.isProofreading).toBe(false);
    wrapper.unmount();
  });
});
