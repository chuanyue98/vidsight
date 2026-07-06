import { describe, it, expect } from "vitest";
import { watchEffect } from "vue";
import { readingBridge } from "../readingBridge.js";

describe("readingBridge", () => {
  it("has the expected initial shape", () => {
    expect(readingBridge.transcript).toBeNull();
    expect(readingBridge.videoId).toBeNull();
    expect(readingBridge.activeTab).toBe("summary");
    expect(readingBridge.seekTo).toBeNull();
  });

  it("is reactive: mutating a field triggers watchers", () => {
    let seen = null;
    watchEffect(() => { seen = readingBridge.videoId; }, { flush: 'sync' });
    expect(seen).toBeNull();
    readingBridge.videoId = "abc123";
    expect(seen).toBe("abc123");
  });
});
