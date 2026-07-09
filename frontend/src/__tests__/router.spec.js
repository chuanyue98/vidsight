import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { router } from "../router.js";

vi.mock("../lib/ui.js", () => ({ notify: vi.fn() }));
import { notify } from "../lib/ui.js";

describe("Router Module", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    delete window.__vidsightApp;
  });

  afterEach(async () => {
    vi.restoreAllMocks();
    await router.push("/").catch(() => {});
  });

  it("exports a configured vue-router instance", () => {
    expect(router).toBeDefined();
    expect(router.hasRoute("home")).toBe(true);
    expect(router.hasRoute("library")).toBe(true);
    expect(router.hasRoute("processing")).toBe(true);
    expect(router.hasRoute("workbench")).toBe(true);
    expect(router.hasRoute("settings")).toBe(true);
  });

  it("calls window.__vidsightApp.showScreen when navigating to non-workbench routes", async () => {
    const showScreenSpy = vi.fn();
    window.__vidsightApp = { showScreen: showScreenSpy, viewDetail: vi.fn() };

    await router.push("/library");
    expect(showScreenSpy).toHaveBeenCalledWith("library");

    await router.push("/processing");
    expect(showScreenSpy).toHaveBeenCalledWith("processing");

    await router.push("/settings");
    expect(showScreenSpy).toHaveBeenCalledWith("settings");
  });

  it("calls window.__vidsightApp.viewDetail when navigating to a new workbench ID", async () => {
    const viewDetailSpy = vi.fn().mockResolvedValue(undefined);
    window.__vidsightApp = { showScreen: vi.fn(), viewDetail: viewDetailSpy, currentVideoId: null };

    await router.push("/workbench/123");
    expect(viewDetailSpy).toHaveBeenCalledWith("123");
  });

  it("calls showScreen('workbench') and does not call viewDetail if video is already loaded", async () => {
    const showScreenSpy = vi.fn();
    const viewDetailSpy = vi.fn().mockResolvedValue(undefined);
    window.__vidsightApp = { showScreen: showScreenSpy, viewDetail: viewDetailSpy, currentVideoId: "123" };

    await router.push("/workbench/123");
    expect(viewDetailSpy).not.toHaveBeenCalled();
    expect(showScreenSpy).toHaveBeenCalledWith("workbench");
  });

  it("cancels navigation if AI proofreading is in progress for a different video ID", async () => {
    window.__vidsightApp = {
      showScreen: vi.fn(),
      viewDetail: vi.fn().mockResolvedValue(undefined),
      isProofreading: true,
      proofreadingVideoId: "123",
    };

    await router.push("/workbench/123");
    await router.push("/workbench/456").catch(() => {});

    expect(router.currentRoute.value.path).toBe("/workbench/123");
    expect(notify).toHaveBeenCalledWith("AI 字幕校对进行中，请稍候再切换", "info");
  });

  it("handles string vs number comparisons correctly", async () => {
    const showScreenSpy = vi.fn();
    const viewDetailSpy = vi.fn().mockResolvedValue(undefined);
    window.__vidsightApp = { showScreen: showScreenSpy, viewDetail: viewDetailSpy, currentVideoId: 123 };

    await router.push("/workbench/123");
    expect(viewDetailSpy).not.toHaveBeenCalled();
    expect(showScreenSpy).toHaveBeenCalledWith("workbench");

    window.__vidsightApp.isProofreading = true;
    window.__vidsightApp.proofreadingVideoId = 123;

    await expect(router.push("/workbench/123")).resolves.toBeDefined();

    await router.push("/workbench/456").catch(() => {});
    expect(router.currentRoute.value.path).toBe("/workbench/123");
    expect(notify).toHaveBeenCalledWith("AI 字幕校对进行中，请稍候再切换", "info");
  });

  it("does not throw if window.__vidsightApp is undefined", async () => {
    await expect(router.push("/library")).resolves.toBeUndefined();
  });

  it("redirects unmatched routes to the home route", async () => {
    await router.push("/non-existent-route");
    expect(router.currentRoute.value.path).toBe("/");
  });

  it("logs an error when viewDetail rejects during navigation", async () => {
    const consoleSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const viewDetailSpy = vi.fn().mockRejectedValue(new Error("网络错误"));
    window.__vidsightApp = { showScreen: vi.fn(), viewDetail: viewDetailSpy, currentVideoId: null };

    await router.push("/workbench/999");
    await new Promise((r) => setTimeout(r, 10)); // let the catch fire

    expect(consoleSpy).toHaveBeenCalledWith("Failed to load workbench video detail:", expect.any(Error));
    consoleSpy.mockRestore();
  });

  it("does not result in duplicate viewDetail calls when navigating via viewDetail", async () => {
    let callCount = 0;
    let currentlyLoadingId = null;
    const viewDetailSpy = vi.fn().mockImplementation(async (id) => {
      if (currentlyLoadingId === id) return;
      currentlyLoadingId = id;
      callCount++;
      const currentRoute = router.currentRoute.value;
      if (currentRoute.name !== 'workbench' || String(currentRoute.params.id) !== String(id)) {
        await router.push({ name: 'workbench', params: { id } });
      }
      currentlyLoadingId = null;
    });
    window.__vidsightApp = { showScreen: vi.fn(), viewDetail: viewDetailSpy };

    await window.__vidsightApp.viewDetail("789");
    expect(callCount).toBe(1);
  });
});
