import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { useAppStore } from "../stores/app.js";
import { router } from "../router.js";

vi.mock("../lib/ui.js", () => ({ notify: vi.fn() }));
import { notify } from "../lib/ui.js";

describe("Router Module", () => {
  let store;

  beforeEach(() => {
    vi.clearAllMocks();
    setActivePinia(createPinia());
    store = useAppStore();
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

  it("calls store.showScreen when navigating to non-workbench routes", async () => {
    const showScreenSpy = vi.fn();
    store.activeScreen = "home";
    store.showScreen = showScreenSpy;
    store.viewDetail = vi.fn().mockResolvedValue(undefined);

    await router.push("/library");
    expect(showScreenSpy).toHaveBeenCalledWith("library");

    await router.push("/processing");
    expect(showScreenSpy).toHaveBeenCalledWith("processing");

    await router.push("/settings");
    expect(showScreenSpy).toHaveBeenCalledWith("settings");
  });

  it("calls store.viewDetail when navigating to a new workbench ID", async () => {
    const viewDetailSpy = vi.fn().mockResolvedValue(undefined);
    store.activeScreen = "home";
    store.currentVideoId = null;
    store.showScreen = vi.fn();
    store.viewDetail = viewDetailSpy;

    await router.push("/workbench/123");
    expect(viewDetailSpy).toHaveBeenCalledWith("123");
  });

  it("calls showScreen('workbench') and does not call viewDetail if video is already loaded", async () => {
    const showScreenSpy = vi.fn();
    const viewDetailSpy = vi.fn().mockResolvedValue(undefined);
    store.activeScreen = "home";
    store.showScreen = showScreenSpy;
    store.viewDetail = viewDetailSpy;
    store.currentVideoId = "123";

    await router.push("/workbench/123");
    expect(viewDetailSpy).not.toHaveBeenCalled();
    expect(showScreenSpy).toHaveBeenCalledWith("workbench");
  });

  it("cancels navigation if AI proofreading is in progress for a different video ID", async () => {
    store.activeScreen = "home";
    store.showScreen = vi.fn();
    store.viewDetail = vi.fn().mockResolvedValue(undefined);
    store.isProofreading = true;
    store.proofreadingTargetId = "123";

    await router.push("/workbench/123");
    await router.push("/workbench/456").catch(() => {});

    expect(router.currentRoute.value.path).toBe("/workbench/123");
    expect(notify).toHaveBeenCalledWith("AI 字幕校对进行中，请稍候再切换", "info");
  });

  it("handles string vs number comparisons correctly", async () => {
    const showScreenSpy = vi.fn();
    const viewDetailSpy = vi.fn().mockResolvedValue(undefined);
    store.activeScreen = "home";
    store.showScreen = showScreenSpy;
    store.viewDetail = viewDetailSpy;
    store.currentVideoId = 123;

    await router.push("/workbench/123");
    expect(viewDetailSpy).not.toHaveBeenCalled();
    expect(showScreenSpy).toHaveBeenCalledWith("workbench");

    store.isProofreading = true;
    store.proofreadingTargetId = 123;

    await expect(router.push("/workbench/123")).resolves.toBeDefined();

    await router.push("/workbench/456").catch(() => {});
    expect(router.currentRoute.value.path).toBe("/workbench/123");
    expect(notify).toHaveBeenCalledWith("AI 字幕校对进行中，请稍候再切换", "info");
  });

  it("does not throw if store is fresh (showScreen/viewDetail not yet registered)", async () => {
    await expect(router.push("/library")).resolves.toBeUndefined();
  });

  it("redirects unmatched routes to the home route", async () => {
    await router.push("/non-existent-route");
    expect(router.currentRoute.value.path).toBe("/");
  });

  it("logs an error when viewDetail rejects during navigation", async () => {
    const consoleSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const viewDetailSpy = vi.fn().mockRejectedValue(new Error("网络错误"));
    store.activeScreen = "home";
    store.showScreen = vi.fn();
    store.viewDetail = viewDetailSpy;
    store.currentVideoId = null;

    await router.push("/workbench/999");
    await new Promise((r) => setTimeout(r, 10));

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
    store.activeScreen = "home";
    store.showScreen = vi.fn();
    store.viewDetail = viewDetailSpy;

    await store.viewDetail("789");
    expect(callCount).toBe(1);
  });
});
