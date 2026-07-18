import { describe, it, expect, beforeEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { useAppStore } from "../app.js";

describe("useAppStore", () => {
  beforeEach(() => setActivePinia(createPinia()));

  it("holds serializable application state", () => {
    const store = useAppStore();
    expect(store.activeScreen).toBeNull();
    expect(store.workbenchData).toBeNull();
    store.currentVideoId = "video-1";
    store.chatOpen = true;
    expect(store.currentVideoId).toBe("video-1");
    expect(store.chatOpen).toBe(true);
  });

  it("increments library refresh ticks", () => {
    const store = useAppStore();
    store.refreshLibrary();
    expect(store.libraryRefreshTick).toBe(1);
  });
});
