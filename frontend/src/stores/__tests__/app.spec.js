import { describe, it, expect, beforeEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { watchEffect } from "vue";
import { useAppStore } from "../app.js";

describe("useAppStore", () => {
  beforeEach(() => setActivePinia(createPinia()));

  it("holds serializable application state", () => {
    const store = useAppStore();
    expect(store.activeScreen).toBeNull();
    expect(store.workbenchData).toBeNull();
    expect(store.readingVideoId).toBeNull();
    expect(store.transcript).toBeUndefined();
    expect(store.hasEnvApiKey).toBe(false);
    expect(store.configVersion).toBe(0);
    store.currentVideoId = "video-1";
    store.chatOpen = true;
    expect(store.currentVideoId).toBe("video-1");
    expect(store.chatOpen).toBe(true);
  });

  it("readingVideoId mutates reactively for watchers", () => {
    const store = useAppStore();
    let seen = null;
    watchEffect(() => {
      seen = store.readingVideoId;
    }, { flush: "sync" });
    expect(seen).toBeNull();
    store.readingVideoId = "abc123";
    expect(seen).toBe("abc123");
  });

  it("increments library refresh ticks", () => {
    const store = useAppStore();
    store.refreshLibrary();
    expect(store.libraryRefreshTick).toBe(1);
  });
});
