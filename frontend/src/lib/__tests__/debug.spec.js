import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { debugLog, debugWarn, reportError } from "../debug.js";

beforeEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("debugLog", () => {
  it("calls console.log when debug is enabled via localStorage", () => {
    vi.stubEnv("DEV", false);
    localStorage.setItem("vidsight_debug", "true");
    const spy = vi.spyOn(console, "log").mockImplementation(() => {});
    debugLog("test message");
    expect(spy).toHaveBeenCalledWith("test message");
    vi.unstubAllEnvs();
  });

  it("does not call console.log when debug is disabled and DEV is false", () => {
    vi.stubEnv("DEV", false);
    const spy = vi.spyOn(console, "log").mockImplementation(() => {});
    debugLog("should not log");
    expect(spy).not.toHaveBeenCalled();
    vi.unstubAllEnvs();
  });
});

describe("debugWarn", () => {
  it("calls console.warn when debug is enabled", () => {
    vi.stubEnv("DEV", false);
    localStorage.setItem("vidsight_debug", "true");
    const spy = vi.spyOn(console, "warn").mockImplementation(() => {});
    debugWarn("warning");
    expect(spy).toHaveBeenCalledWith("warning");
    vi.unstubAllEnvs();
  });

  it("does not call console.warn when debug is disabled and DEV is false", () => {
    vi.stubEnv("DEV", false);
    const spy = vi.spyOn(console, "warn").mockImplementation(() => {});
    debugWarn("should not warn");
    expect(spy).not.toHaveBeenCalled();
    vi.unstubAllEnvs();
  });
});

describe("reportError", () => {
  it("always calls console.error regardless of debug setting", () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    reportError("error occurred");
    expect(spy).toHaveBeenCalledWith("error occurred");
  });
});
