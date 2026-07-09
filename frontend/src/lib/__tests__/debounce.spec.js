import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { debounce } from "../debounce.js";

describe("debounce", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("calls the wrapped function once after the delay, using the last call's arguments", () => {
    const fn = vi.fn();
    const debounced = debounce(fn, 300);
    debounced("first");
    debounced("second");
    debounced("third");
    expect(fn).not.toHaveBeenCalled();
    vi.advanceTimersByTime(300);
    expect(fn).toHaveBeenCalledTimes(1);
    expect(fn).toHaveBeenCalledWith("third");
  });

  it("cancels the pending execution when cancel is called", () => {
    const fn = vi.fn();
    const debounced = debounce(fn, 300);
    debounced("test");
    debounced.cancel();
    vi.advanceTimersByTime(300);
    expect(fn).not.toHaveBeenCalled();
  });

  it("allows another call to fire after the delay elapses", () => {
    const fn = vi.fn();
    const debounced = debounce(fn, 300);
    debounced("a");
    vi.advanceTimersByTime(300);
    debounced("b");
    vi.advanceTimersByTime(300);
    expect(fn).toHaveBeenCalledTimes(2);
    expect(fn).toHaveBeenNthCalledWith(1, "a");
    expect(fn).toHaveBeenNthCalledWith(2, "b");
  });
});
