import { describe, it, expect } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { watchEffect } from "vue";
import { useAppStore } from "../../stores/app.js";

describe("app store reading state", () => {
  it("has the expected initial shape", () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const store = useAppStore();
    expect(store.transcript).toBeNull();
    expect(store.readingVideoId).toBeNull();
  });

  it("is reactive: mutating a field triggers watchers", () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const store = useAppStore();
    let seen = null;
    watchEffect(() => { seen = store.readingVideoId; }, { flush: 'sync' });
    expect(seen).toBeNull();
    store.readingVideoId = "abc123";
    expect(seen).toBe("abc123");
  });
});
