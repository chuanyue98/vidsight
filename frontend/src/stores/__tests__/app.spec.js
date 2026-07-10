import { describe, it, expect, beforeEach, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";
import { useAppStore } from "../app.js";
import * as api from "../../lib/api.js";

beforeEach(() => {
  setActivePinia(createPinia());
  vi.restoreAllMocks();
});

describe("useAppStore", () => {
  it("has initial state", () => {
    const store = useAppStore();
    expect(store.activeScreen).toBeNull();
    expect(store.currentVideoId).toBeNull();
    expect(store.workbenchData).toBeNull();
    expect(store.libraryItems).toEqual([]);
    expect(store.libraryTotal).toBe(0);
    expect(store.chatOpen).toBe(false);
    expect(store.rewriteOpen).toBe(false);
    expect(store.currentlyLoadingId).toBeNull();
    expect(store.libraryRefreshTick).toBe(0);
    expect(store.transcript).toBeNull();
    expect(store.readingVideoId).toBeNull();
    expect(store.isProofreading).toBe(false);
    expect(store.proofreadingTargetId).toBeNull();
  });

  it("registerViewDetail and viewDetail", () => {
    const store = useAppStore();
    const fn = vi.fn();
    store.registerViewDetail(fn);
    store.viewDetail("abc");
    expect(fn).toHaveBeenCalledWith("abc");
  });

  it("viewDetail is a no-op when no callback registered", () => {
    const store = useAppStore();
    expect(() => store.viewDetail("abc")).not.toThrow();
  });

  it("registerOnLibraryChanged and onLibraryChanged", () => {
    const store = useAppStore();
    const fn = vi.fn();
    store.registerOnLibraryChanged(fn);
    store.onLibraryChanged();
    expect(fn).toHaveBeenCalled();
  });

  it("registerOnProcessingStart and onProcessingStart", () => {
    const store = useAppStore();
    const fn = vi.fn();
    store.registerOnProcessingStart(fn);
    store.onProcessingStart();
    expect(fn).toHaveBeenCalled();
  });

  it("registerOnProcessingComplete and onProcessingComplete", () => {
    const store = useAppStore();
    const fn = vi.fn();
    store.registerOnProcessingComplete(fn);
    store.onProcessingComplete({ id: 1 }, 120);
    expect(fn).toHaveBeenCalledWith({ id: 1 }, 120);
  });

  it("registerOnProcessingExit and onProcessingExit", () => {
    const store = useAppStore();
    const fn = vi.fn();
    store.registerOnProcessingExit(fn);
    store.onProcessingExit();
    expect(fn).toHaveBeenCalled();
  });

  it("registerSeekTo and seekTo", () => {
    const store = useAppStore();
    const fn = vi.fn();
    store.registerSeekTo(fn);
    store.seekTo(42);
    expect(fn).toHaveBeenCalledWith(42);
  });

  it("registerUpdatePlayback and updatePlaybackTime", () => {
    const store = useAppStore();
    const fn = vi.fn();
    store.registerUpdatePlayback(fn);
    store.updatePlaybackTime(10.5);
    expect(fn).toHaveBeenCalledWith(10.5);
  });

  it("refreshLibrary increments libraryRefreshTick", () => {
    const store = useAppStore();
    expect(store.libraryRefreshTick).toBe(0);
    store.refreshLibrary();
    expect(store.libraryRefreshTick).toBe(1);
  });

  it("loadLibrary fetches items from API", async () => {
    const items = [{ id: 1 }];
    vi.spyOn(api, "listAnalyses").mockResolvedValue({ items, total: 1 });
    const store = useAppStore();
    await store.loadLibrary();
    expect(store.libraryItems).toEqual(items);
    expect(store.libraryTotal).toBe(1);
  });

  it("loadLibrary handles API errors silently", async () => {
    vi.spyOn(api, "listAnalyses").mockRejectedValue(new Error("network error"));
    const store = useAppStore();
    const result = await store.loadLibrary();
    expect(result).toEqual({ ok: false, error: "network error" });
    expect(store.libraryItems).toEqual([]);
    expect(store.libraryTotal).toBe(0);
  });

  it("callbacks are optional - no-ops when not registered", () => {
    const store = useAppStore();
    expect(() => store.onLibraryChanged()).not.toThrow();
    expect(() => store.onProcessingStart()).not.toThrow();
    expect(() => store.onProcessingComplete(null, null)).not.toThrow();
    expect(() => store.onProcessingExit()).not.toThrow();
    expect(() => store.seekTo(0)).not.toThrow();
    expect(() => store.updatePlaybackTime(0)).not.toThrow();
  });
});
