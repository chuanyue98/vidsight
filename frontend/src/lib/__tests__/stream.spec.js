import { describe, it, expect } from "vitest";
import { abortableSleep, createRunTracker } from "../stream.js";

describe("createRunTracker", () => {
  it("begin returns incrementing runId and AbortSignal", () => {
    const t = createRunTracker();
    const a = t.begin();
    const b = t.begin();
    expect(typeof a.runId).toBe("number");
    expect(a.signal instanceof AbortSignal).toBe(true);
    expect(b.runId).toBeGreaterThan(a.runId);
  });

  it("begin aborts the previous signal", () => {
    const t = createRunTracker();
    const first = t.begin();
    expect(first.signal.aborted).toBe(false);
    t.begin();
    expect(first.signal.aborted).toBe(true);
  });

  it("isActive is true only for the latest run", () => {
    const t = createRunTracker();
    const first = t.begin();
    expect(t.isActive(first.runId)).toBe(true);
    const second = t.begin();
    expect(t.isActive(first.runId)).toBe(false);
    expect(t.isActive(second.runId)).toBe(true);
  });

  it("hasActive reflects whether any run started", () => {
    const t = createRunTracker();
    expect(t.hasActive()).toBe(false);
    t.begin();
    expect(t.hasActive()).toBe(true);
  });

  it("cancel aborts the active signal and clears it", () => {
    const t = createRunTracker();
    const { runId, signal } = t.begin();
    expect(signal.aborted).toBe(false);
    t.cancel();
    expect(signal.aborted).toBe(true);
    expect(t.hasActive()).toBe(false);
    expect(t.isActive(runId)).toBe(false);
  });

  it("cancel is a no-op when no run is active", () => {
    const t = createRunTracker();
    expect(() => t.cancel()).not.toThrow();
  });
});

describe("abortableSleep", () => {
  it("resolves after the delay when not aborted", async () => {
    const c = new AbortController();
    await expect(abortableSleep(c.signal, 10)).resolves.toBeUndefined();
  });

  it("rejects immediately when signal already aborted", async () => {
    const c = new AbortController();
    c.abort();
    await expect(abortableSleep(c.signal, 100)).rejects.toMatchObject({ name: "AbortError" });
  });

  it("rejects when signal fires mid-sleep", async () => {
    const c = new AbortController();
    const p = abortableSleep(c.signal, 1000);
    c.abort();
    await expect(p).rejects.toMatchObject({ name: "AbortError" });
  });
});
