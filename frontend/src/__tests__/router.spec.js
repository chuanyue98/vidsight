import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { router } from "../router.js";

describe("Router Module", () => {
  beforeEach(() => {
    // Reset window properties to standard clean state
    delete window.showScreen;
    delete window.viewDetail;
    delete window.currentVideoId;
    delete window.__vidsightApp;
    delete window.notify;
  });

  afterEach(async () => {
    vi.restoreAllMocks();
    // Return to home route to prevent test pollution
    await router.push("/").catch(() => {});
  });

  it("exports a configured vue-router instance", () => {
    expect(router).toBeDefined();
    expect(router.hasRoute("home")).toBe(true);
    expect(router.hasRoute("library")).toBe(true);
    expect(router.hasRoute("processing")).toBe(true);
    expect(router.hasRoute("workbench")).toBe(true);
  });

  it("calls window.showScreen when navigating to non-workbench routes", async () => {
    const showScreenSpy = vi.fn();
    window.showScreen = showScreenSpy;
    window.viewDetail = vi.fn();

    await router.push("/library");
    expect(showScreenSpy).toHaveBeenCalledWith("library");

    await router.push("/processing");
    expect(showScreenSpy).toHaveBeenCalledWith("processing");
  });

  it("calls window.viewDetail when navigating to a new workbench ID", async () => {
    const viewDetailSpy = vi.fn().mockResolvedValue(undefined);
    window.showScreen = vi.fn();
    window.viewDetail = viewDetailSpy;
    window.currentVideoId = null;

    await router.push("/workbench/123");
    expect(viewDetailSpy).toHaveBeenCalledWith("123");
  });

  it("calls window.showScreen('workbench') and does not call viewDetail if video is already loaded", async () => {
    const showScreenSpy = vi.fn();
    const viewDetailSpy = vi.fn().mockResolvedValue(undefined);
    window.showScreen = showScreenSpy;
    window.viewDetail = viewDetailSpy;
    window.currentVideoId = "123";

    await router.push("/workbench/123");
    expect(viewDetailSpy).not.toHaveBeenCalled();
    expect(showScreenSpy).toHaveBeenCalledWith("workbench");
  });

  it("cancels navigation if AI proofreading is in progress for a different video ID", async () => {
    window.showScreen = vi.fn();
    window.viewDetail = vi.fn().mockResolvedValue(undefined);
    window.notify = vi.fn();
    window.__vidsightApp = {
      isProofreading: true,
      proofreadingVideoId: "123"
    };

    // First go to the proofreading video (this should succeed)
    await router.push("/workbench/123");
    
    // Now try to go to a different video
    await router.push("/workbench/456").catch(() => {});
    
    // The navigation should be aborted and current route remains unchanged
    expect(router.currentRoute.value.path).toBe("/workbench/123");
    expect(window.notify).toHaveBeenCalledWith("AI 字幕校对进行中，请稍候再切换", "info");
  });

  it("handles string vs number comparisons correctly", async () => {
    const showScreenSpy = vi.fn();
    const viewDetailSpy = vi.fn().mockResolvedValue(undefined);
    window.showScreen = showScreenSpy;
    window.viewDetail = viewDetailSpy;
    window.notify = vi.fn();
    
    // Test case 1: currentVideoId is numeric, navigation target is equivalent string
    window.currentVideoId = 123;
    await router.push("/workbench/123");
    expect(viewDetailSpy).not.toHaveBeenCalled();
    expect(showScreenSpy).toHaveBeenCalledWith("workbench");

    // Test case 2: proofreadingVideoId is numeric, should allow same ID but block different ID
    window.__vidsightApp = {
      isProofreading: true,
      proofreadingVideoId: 123
    };
    
    // Allow same video ID navigation
    await expect(router.push("/workbench/123")).resolves.toBeDefined();

    // Block different video ID navigation
    await router.push("/workbench/456").catch(() => {});
    expect(router.currentRoute.value.path).toBe("/workbench/123");
    expect(window.notify).toHaveBeenCalledWith("AI 字幕校对进行中，请稍候再切换", "info");
  });

  it("does not throw if showScreen or viewDetail are undefined", async () => {
    await expect(router.push("/library")).resolves.toBeUndefined();
  });

  it("redirects unmatched routes to the home route", async () => {
    await router.push("/non-existent-route");
    expect(router.currentRoute.value.path).toBe("/");
  });

  it("does not result in duplicate viewDetail calls when navigating via viewDetail", async () => {
    let callCount = 0;
    window.showScreen = vi.fn();
    
    // Simulate legacy-app.js guarded viewDetail implementation
    let currentlyLoadingId = null;
    window.viewDetail = vi.fn().mockImplementation(async (id) => {
      if (currentlyLoadingId === id) return;
      currentlyLoadingId = id;
      callCount++;
      // Simulate pushing to router if not already there
      const currentRoute = router.currentRoute.value;
      if (currentRoute.name !== 'workbench' || String(currentRoute.params.id) !== String(id)) {
        await router.push({ name: 'workbench', params: { id } });
      }
      currentlyLoadingId = null;
    });

    await window.viewDetail("789");
    expect(callCount).toBe(1);
  });
});

