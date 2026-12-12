import { describe, it, expect, beforeEach, vi } from "vitest";
import {
  getAnalysisConfig, createLocalAnalysisFormData, getConfigBool,
  getProviders, getActiveProvider, setActiveProvider,
  saveProvider, deleteProvider, createAnalyzePayload,
  checkedFetch, fetchJson,
  listAnalyses, getAnalysisDetail, askQuestion,
  deleteAnalyses, clearAllAnalyses, syncAnalysis,
  listAvailableModels, submitAgentAnalysis,
  getAgentJobStatus, submitLocalAnalysis, resolvePlaylist,
  isAgentEndpoint, listStoreModels, installStoreModel, removeStoreModel,
  fetchTranscriptExtract,
} from "../api.js";

beforeEach(() => {
  localStorage.clear();
});

describe("getAnalysisConfig", () => {
  beforeEach(() => localStorage.clear());

  it("default values for custom_prompt, key_point_count, show_emoji", () => {
    const config = getAnalysisConfig();
    expect(config.custom_prompt).toBe("");
    expect(config.key_point_count).toBe(0);
    expect(config.show_emoji).toBe(false);
  });

  it("reads three summary params from localStorage", () => {
    localStorage.setItem("custom_prompt", "突出技术细节");
    localStorage.setItem("key_point_count", "6");
    localStorage.setItem("show_emoji", "true");
    const config = getAnalysisConfig();
    expect(config.custom_prompt).toBe("突出技术细节");
    expect(config.key_point_count).toBe(6);
    expect(config.show_emoji).toBe(true);
  });

  it("falls back to 0 for invalid key_point_count", () => {
    localStorage.setItem("key_point_count", "abc");
    expect(getAnalysisConfig().key_point_count).toBe(0);
  });

  it("includes api_base/api_key/model from localStorage", () => {
    localStorage.setItem("api_base", "https://custom.api.com");
    localStorage.setItem("api_key", "sk-test");
    localStorage.setItem("model", "gpt-4");
    const config = getAnalysisConfig();
    expect(config.api_base).toBe("https://custom.api.com");
    expect(config.api_key).toBe("sk-test");
    expect(config.model).toBe("gpt-4");
  });

  it("falls back to defaults for empty strings in localStorage", () => {
    localStorage.setItem("api_base", "");
    localStorage.setItem("model", "");
    localStorage.setItem("temperature", "");
    const config = getAnalysisConfig();
    expect(config.api_base).toBe("https://api.deepseek.com/v1");
    expect(config.model).toBe("deepseek-chat");
    expect(config.temperature).toBe(0.2);
  });

  it("falls back to default for invalid temperature", () => {
    localStorage.setItem("temperature", "abc");
    expect(getAnalysisConfig().temperature).toBe(0.2);
    localStorage.setItem("temperature", "0");
    expect(getAnalysisConfig().temperature).toBe(0);
  });
});

describe("createLocalAnalysisFormData", () => {
  beforeEach(() => localStorage.clear());

  it("includes three summary params", () => {
    localStorage.setItem("custom_prompt", "要点加粗");
    localStorage.setItem("key_point_count", "8");
    localStorage.setItem("show_emoji", "true");
    const fd = createLocalAnalysisFormData(new File(["x"], "a.mp3"));
    expect(fd.get("custom_prompt")).toBe("要点加粗");
    expect(fd.get("key_point_count")).toBe("8");
    expect(fd.get("show_emoji")).toBe("true");
  });

  it("includes the local transcription setting and omits unsupported fields", () => {
    localStorage.setItem("allow_asr", "false");
    const fd = createLocalAnalysisFormData(new File(["x"], "a.mp3"));
    expect(fd.has("zhihu_cookies")).toBe(false);
    expect(fd.get("allow_asr")).toBe("false");
    expect(fd.has("allow_archive")).toBe(false);
    expect(fd.has("enable_ocr")).toBe(false);
    expect(fd.has("api_base")).toBe(true);
  });
});

describe("getConfigBool", () => {
  beforeEach(() => localStorage.clear());

  it("returns default when not set", () => {
    expect(getConfigBool("use_llm", true)).toBe(true);
    expect(getConfigBool("allow_archive", false)).toBe(false);
  });

  it("true-default: only 'false' string makes it false", () => {
    localStorage.setItem("use_llm", "false");
    expect(getConfigBool("use_llm", true)).toBe(false);
    localStorage.setItem("use_llm", "true");
    expect(getConfigBool("use_llm", true)).toBe(true);
  });

  it("false-default: only 'true' string makes it true", () => {
    localStorage.setItem("allow_archive", "true");
    expect(getConfigBool("allow_archive", false)).toBe(true);
    localStorage.setItem("allow_archive", "false");
    expect(getConfigBool("allow_archive", false)).toBe(false);
  });
});

describe("getProviders / getActiveProvider / setActiveProvider", () => {
  beforeEach(() => localStorage.clear());

  it("returns empty array when no providers in storage", () => {
    expect(getProviders()).toEqual([]);
  });

  it("returns empty array when storage has invalid JSON", () => {
    localStorage.setItem("vidsight_providers", "not-json");
    expect(getProviders()).toEqual([]);
  });

  it("returns empty array when storage has non-array", () => {
    localStorage.setItem("vidsight_providers", JSON.stringify({}));
    expect(getProviders()).toEqual([]);
  });

  it("migrates old-style config to providers", () => {
    localStorage.setItem("api_base", "https://old.api.com");
    localStorage.setItem("api_key", "old-key");
    localStorage.setItem("model", "old-model");
    localStorage.setItem("temperature", "0.5");
    const providers = getProviders();
    expect(providers).toHaveLength(1);
    expect(providers[0].api_base).toBe("https://old.api.com");
    expect(providers[0].api_key).toBe("old-key");
    expect(providers[0].model).toBe("old-model");
    expect(providers[0].temperature).toBe(0.5);
    expect(localStorage.getItem("api_base")).toBeNull();
  });

  it("sanitizes deepseek-v4-flash to deepseek-chat during migration and in existing providers", () => {
    localStorage.setItem("api_base", "https://api.deepseek.com/v1");
    localStorage.setItem("model", "deepseek-v4-flash");
    expect(getProviders()[0].model).toBe("deepseek-chat");

    localStorage.clear();
    localStorage.setItem("vidsight_providers", JSON.stringify([{ id: "p1", name: "P1", model: "deepseek-v4-flash" }]));
    expect(getProviders()[0].model).toBe("deepseek-chat");
  });

  it("getActiveProvider returns the active one", () => {
    const p1 = { id: "p1", name: "A" };
    const p2 = { id: "p2", name: "B" };
    localStorage.setItem("vidsight_providers", JSON.stringify([p1, p2]));
    localStorage.setItem("vidsight_active_provider", "p2");
    expect(getActiveProvider()).toEqual(p2);
  });

  it("getActiveProvider returns first provider if active is not set", () => {
    const p1 = { id: "p1", name: "A" };
    localStorage.setItem("vidsight_providers", JSON.stringify([p1]));
    expect(getActiveProvider()).toEqual(p1);
  });

  it("getActiveProvider returns null when no providers", () => {
    expect(getActiveProvider()).toBeNull();
  });

  it("setActiveProvider sets the active id", () => {
    setActiveProvider("p1");
    expect(localStorage.getItem("vidsight_active_provider")).toBe("p1");
  });
});

describe("saveProvider", () => {
  beforeEach(() => localStorage.clear());

  it("adds a new provider with generated id when no id given", () => {
    const saved = saveProvider({ name: "New" });
    expect(saved.id).toMatch(/^prov_/);
    expect(saved.name).toBe("New");
    const providers = JSON.parse(localStorage.getItem("vidsight_providers"));
    expect(providers).toHaveLength(1);
  });

  it("updates existing provider when id matches", () => {
    const p1 = { id: "prov_a", name: "Original" };
    localStorage.setItem("vidsight_providers", JSON.stringify([p1]));
    localStorage.setItem("vidsight_active_provider", "prov_a");
    const saved = saveProvider({ id: "prov_a", name: "Updated" });
    expect(saved.name).toBe("Updated");
    const providers = JSON.parse(localStorage.getItem("vidsight_providers"));
    expect(providers[0].name).toBe("Updated");
  });

  it("adds provider with existing id not in list", () => {
    const p1 = { id: "prov_a", name: "A" };
    localStorage.setItem("vidsight_providers", JSON.stringify([p1]));
    saveProvider({ id: "prov_b", name: "B" });
    const providers = JSON.parse(localStorage.getItem("vidsight_providers"));
    expect(providers).toHaveLength(2);
    expect(providers[1].name).toBe("B");
  });
});

describe("deleteProvider", () => {
  beforeEach(() => localStorage.clear());

  it("removes a provider from the list", () => {
    const p1 = { id: "p1", name: "A" };
    const p2 = { id: "p2", name: "B" };
    localStorage.setItem("vidsight_providers", JSON.stringify([p1, p2]));
    deleteProvider("p1");
    const providers = JSON.parse(localStorage.getItem("vidsight_providers"));
    expect(providers).toHaveLength(1);
    expect(providers[0].id).toBe("p2");
  });

  it("switches active to next when deleting active", () => {
    const p1 = { id: "p1", name: "A" };
    const p2 = { id: "p2", name: "B" };
    localStorage.setItem("vidsight_providers", JSON.stringify([p1, p2]));
    localStorage.setItem("vidsight_active_provider", "p1");
    deleteProvider("p1");
    expect(localStorage.getItem("vidsight_active_provider")).toBe("p2");
  });

  it("removes active key when deleting the last active provider", () => {
    const p1 = { id: "p1", name: "A" };
    localStorage.setItem("vidsight_providers", JSON.stringify([p1]));
    localStorage.setItem("vidsight_active_provider", "p1");
    deleteProvider("p1");
    expect(localStorage.getItem("vidsight_active_provider")).toBeNull();
  });
});

describe("createAnalyzePayload", () => {
  beforeEach(() => localStorage.clear());

  it("includes url and config values", () => {
    const payload = createAnalyzePayload("https://example.com/video");
    expect(payload.url).toBe("https://example.com/video");
    expect(payload.api_base).toBe("https://api.deepseek.com/v1");
    expect(payload.model).toBe("deepseek-chat");
  });
});

describe("checkedFetch / fetchJson", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    globalThis.fetch = vi.fn();
  });

  it("checkedFetch returns response on success", async () => {
    const resp = { ok: true, status: 200 };
    fetch.mockResolvedValue(resp);
    const result = await checkedFetch("https://api.example.com");
    expect(result).toBe(resp);
  });

  it("checkedFetch throws on error response", async () => {
    const resp = { ok: false, status: 400, text: vi.fn().mockResolvedValue("Bad Request") };
    fetch.mockResolvedValue(resp);
    await expect(checkedFetch("https://api.example.com")).rejects.toThrow("Bad Request");
  });

  it("checkedFetch throws fallback when error response body is empty", async () => {
    const resp = { ok: false, status: 500, text: vi.fn().mockResolvedValue("") };
    fetch.mockResolvedValue(resp);
    await expect(checkedFetch("https://api.example.com", {}, "Server Error")).rejects.toThrow("Server Error");
  });

  it("checkedFetch extracts detail from JSON error response", async () => {
    const resp = { ok: false, status: 422, text: vi.fn().mockResolvedValue(JSON.stringify({ detail: "Validation failed" })) };
    fetch.mockResolvedValue(resp);
    await expect(checkedFetch("https://api.example.com")).rejects.toThrow("Validation failed");
  });

  it("checkedFetch formats FastAPI 422 array detail entries into readable messages", async () => {
    const resp = {
      ok: false,
      status: 422,
      text: vi.fn().mockResolvedValue(JSON.stringify({
        detail: [
          { loc: ["body", "url"], msg: "Field required" },
          { loc: ["body", "model"], msg: "String should have at least 1 character" },
        ],
      })),
    };
    fetch.mockResolvedValue(resp);
    await expect(checkedFetch("https://api.example.com")).rejects.toThrow(/Field required.*String should/);
  });

  it("fetchJson returns parsed JSON", async () => {
    const data = { id: 1 };
    const resp = { ok: true, json: vi.fn().mockResolvedValue(data) };
    fetch.mockResolvedValue(resp);
    const result = await fetchJson("https://api.example.com");
    expect(result).toEqual(data);
  });

  it("times out while reading a JSON response body", async () => {
    vi.useFakeTimers();
    try {
      fetch.mockImplementation(async (_url, { signal }) => ({
        ok: true,
        json: () => new Promise((_resolve, reject) => {
          signal.addEventListener("abort", () => reject(signal.reason), { once: true });
        }),
      }));
      const rejection = expect(fetchJson("/api/config", {}, "API Error", 100)).rejects.toThrow("请求超时");
      await vi.advanceTimersByTimeAsync(100);
      await rejection;
    } finally {
      vi.useRealTimers();
    }
  });

  it("checkedFetch rewrites 401 on /api/agent/* to the Agent re-auth prompt", async () => {
    const resp = { ok: false, status: 401, text: vi.fn().mockResolvedValue("Unauthorized") };
    fetch.mockResolvedValue(resp);
    await expect(checkedFetch("/api/agent/jobs/123")).rejects.toThrow(/认证|Agent/);
  });

  it("checkedFetch passes through original error for 401 on non-agent endpoints", async () => {
    const resp = { ok: false, status: 401, text: vi.fn().mockResolvedValue("Unauthorized") };
    fetch.mockResolvedValue(resp);
    await expect(checkedFetch("/api/analyses")).rejects.toThrow("Unauthorized");
  });
});

describe("API endpoint functions", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    globalThis.fetch = vi.fn();
  });

  it("fetchTranscriptExtract calls /api/transcript/extract with POST", async () => {
    const resp = { ok: true };
    fetch.mockResolvedValue(resp);
    const payload = { url: "https://example.com/v", allow_asr: true };
    const signal = new AbortController().signal;
    const result = await fetchTranscriptExtract(payload, signal);
    expect(fetch).toHaveBeenCalledWith(
      "/api/transcript/extract",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
    );
    expect(result).toBe(resp);
  });

  it("resolvePlaylist posts url and stored zhihu_cookies", async () => {
    localStorage.setItem("zhihu_cookies", "z_c0=abc");
    const resp = { ok: true, json: vi.fn().mockResolvedValue({ items: [] }) };
    fetch.mockResolvedValue(resp);
    const result = await resolvePlaylist("https://www.zhihu.com/collection/123");
    expect(fetch).toHaveBeenCalledWith("/api/playlist/resolve", expect.objectContaining({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: "https://www.zhihu.com/collection/123", zhihu_cookies: "z_c0=abc" }),
    }));
    expect(result).toEqual({ items: [] });
  });

  it("listAnalyses calls /api/analyses", async () => {
    const resp = { ok: true, json: vi.fn().mockResolvedValue({ items: [] }) };
    fetch.mockResolvedValue(resp);
    const result = await listAnalyses();
    expect(fetch).toHaveBeenCalledWith("/api/analyses", expect.any(Object));
    expect(result).toEqual({ items: [] });
  });

  it("listAnalyses appends query string for non-empty params and omits empty/null/undefined values", async () => {
    const resp = { ok: true, json: vi.fn().mockResolvedValue([]) };
    fetch.mockResolvedValue(resp);
    await listAnalyses({ limit: "10", source: "", category: undefined, q: null });
    expect(fetch).toHaveBeenCalledWith("/api/analyses?limit=10", expect.any(Object));
  });

  it("getAnalysisDetail calls /api/analyses/:id", async () => {
    const resp = { ok: true, json: vi.fn().mockResolvedValue({ id: "123" }) };
    fetch.mockResolvedValue(resp);
    const result = await getAnalysisDetail("123");
    expect(fetch).toHaveBeenCalledWith("/api/analyses/123", expect.any(Object));
    expect(result).toEqual({ id: "123" });
  });

  it("loads a slash ID without confusing a repository named versions with history", async () => {
    fetch.mockResolvedValue({ ok: true, json: vi.fn().mockResolvedValue({}) });
    await getAnalysisDetail("github:org/versions");
    expect(fetch).toHaveBeenCalledWith("/api/analyses/github%3Aorg%2Fversions/detail", expect.any(Object));
  });

  it("askQuestion sends question with config", async () => {
    const resp = { ok: true, json: vi.fn().mockResolvedValue({ answer: "yes" }) };
    fetch.mockResolvedValue(resp);
    const result = await askQuestion("123", "what?");
    expect(fetch).toHaveBeenCalledWith(
      "/api/analyses/123/ask",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: "what?",
          history: [],
          api_base: "https://api.deepseek.com/v1",
          api_key: "",
          model: "deepseek-chat",
          temperature: 0.2,
          model_modality: "auto",
        }),
      }),
    );
    expect(result).toEqual({ answer: "yes" });
  });

  it("deleteAnalyses sends DELETE with ids", async () => {
    const resp = { ok: true, json: vi.fn().mockResolvedValue({}) };
    fetch.mockResolvedValue(resp);
    await deleteAnalyses(["1", "2"]);
    expect(fetch).toHaveBeenCalledWith(
      "/api/analyses",
      expect.objectContaining({
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids: ["1", "2"] }),
      }),
    );
  });

  it("clearAllAnalyses calls /api/analyses/all/clear", async () => {
    const resp = { ok: true, json: vi.fn().mockResolvedValue({}) };
    fetch.mockResolvedValue(resp);
    await clearAllAnalyses();
    expect(fetch).toHaveBeenCalledWith(
      "/api/analyses/all/clear",
      expect.objectContaining({ method: "DELETE" }),
    );
  });

  it("syncAnalysis sends POST with payload", async () => {
    const resp = { ok: true, json: vi.fn().mockResolvedValue({}) };
    fetch.mockResolvedValue(resp);
    await syncAnalysis("123", { key: "val" });
    expect(fetch).toHaveBeenCalledWith(
      "/api/analyses/123/sync",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key: "val" }),
      }),
    );
  });

  it("listAvailableModels sends POST with api_base and api_key", async () => {
    const resp = { ok: true, json: vi.fn().mockResolvedValue(["gpt-4"]) };
    fetch.mockResolvedValue(resp);
    const result = await listAvailableModels("https://api.openai.com", "sk-key");
    expect(fetch).toHaveBeenCalledWith(
      "/api/models/list",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ api_base: "https://api.openai.com", api_key: "sk-key" }),
      }),
    );
    expect(result).toEqual(["gpt-4"]);
  });

  it("submitAgentAnalysis sends POST with payload and defaults to deduplication reuse", async () => {
    const resp = { ok: true, json: vi.fn().mockResolvedValue({ job_id: "job1" }) };
    fetch.mockResolvedValue(resp);
    const result = await submitAgentAnalysis({ url: "https://x.com" });
    expect(fetch).toHaveBeenCalledWith(
      "/api/agent/analyze",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ force: false, url: "https://x.com" }),
      }),
    );
    expect(result).toEqual({ job_id: "job1" });
  });

  it("getAgentJobStatus calls /api/agent/jobs/:jobId", async () => {
    const resp = { ok: true, json: vi.fn().mockResolvedValue({ status: "running" }) };
    fetch.mockResolvedValue(resp);
    const signal = new AbortController().signal;
    const result = await getAgentJobStatus("job1", signal);
    expect(fetch).toHaveBeenCalledWith("/api/agent/jobs/job1", expect.objectContaining({ signal: expect.any(AbortSignal) }));
    expect(result).toEqual({ status: "running" });
  });

  // Regression test for a real-browser bug: submitLocalAnalysis previously used
  // checkedFetch (raw Response), while callers read `.job_id` straight off the
  // result as if it were already-parsed JSON, so job_id was always undefined.
  it("submitLocalAnalysis returns parsed JSON with job_id, not a raw Response", async () => {
    const resp = { ok: true, json: vi.fn().mockResolvedValue({ job_id: "local-job-1" }) };
    fetch.mockResolvedValue(resp);
    const formData = new FormData();
    const result = await submitLocalAnalysis(formData);
    expect(fetch).toHaveBeenCalledWith(
      "/api/agent/analyze/local",
      expect.objectContaining({ method: "POST", body: formData }),
    );
    expect(result).not.toBeInstanceOf(Response);
    expect(result.job_id).toBe("local-job-1");
  });
});

describe("isAgentEndpoint", () => {
  it("matches relative /api/agent/* URLs", () => {
    expect(isAgentEndpoint("/api/agent/analyze")).toBe(true);
    expect(isAgentEndpoint("/api/agent/jobs/abc")).toBe(true);
    expect(isAgentEndpoint("/api/agent/analyze/local")).toBe(true);
  });

  it("matches absolute http(s) URLs that contain /api/agent/", async () => {
    expect(isAgentEndpoint("http://localhost:8000/api/agent/analyze")).toBe(true);
    expect(isAgentEndpoint("https://example.com/api/agent/jobs/x")).toBe(true);
  });

  it("rejects non-agent /api/* URLs", () => {
    expect(isAgentEndpoint("/api/analyses")).toBe(false);
    expect(isAgentEndpoint("/api/analyses/123/ask")).toBe(false);
    expect(isAgentEndpoint("/api/models/list")).toBe(false);
    expect(isAgentEndpoint("/api/playlist/resolve")).toBe(false);
  });

  it("rejects non-string inputs", () => {
    expect(isAgentEndpoint(null)).toBe(false);
    expect(isAgentEndpoint(undefined)).toBe(false);
    expect(isAgentEndpoint(123)).toBe(false);
    expect(isAgentEndpoint({})).toBe(false);
  });
});

describe("checkedFetch 401 handling for agent endpoints", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    globalThis.fetch = vi.fn();
  });

  it("agent endpoint 401 is replaced with a friendly Agent Token prompt", async () => {
    // 后端在 401 时返回 "Bearer ..." 之类的原始 detail，会向用户泄露
    // 鉴权方案且不可操作；checkedFetch 应替换为可操作的中文提示。
    const resp = {
      ok: false,
      status: 401,
      text: vi.fn().mockResolvedValue(JSON.stringify({ detail: "Bearer token is missing or invalid" })),
    };
    fetch.mockResolvedValue(resp);
    await expect(checkedFetch("/api/agent/analyze")).rejects.toThrow(
      "Agent Token 鉴权失败：请在服务端配置有效的 Agent Token 后重试。",
    );
  });

  it("agent endpoint 401 message must not leak the Bearer detail from the backend", async () => {
    const resp = {
      ok: false,
      status: 401,
      text: vi.fn().mockResolvedValue(JSON.stringify({ detail: "Bearer xyz123 not authorized" })),
    };
    fetch.mockResolvedValue(resp);
    await expect(checkedFetch("/api/agent/jobs/job-1")).rejects.toThrow(
      "Agent Token 鉴权失败：请在服务端配置有效的 Agent Token 后重试。",
    );
    // 验证错误消息里不包含后端返回的 Bearer 字样
    try {
      await checkedFetch("/api/agent/analyze");
    } catch (e) {
      expect(e.message).not.toMatch(/Bearer/i);
    }
  });

  it("non-agent endpoint 401 surfaces the original detail transparently", async () => {
    const resp = {
      ok: false,
      status: 401,
      text: vi.fn().mockResolvedValue(JSON.stringify({ detail: "Not authenticated" })),
    };
    fetch.mockResolvedValue(resp);
    await expect(checkedFetch("/api/analyses/123/ask")).rejects.toThrow("Not authenticated");
  });

  it("non-agent endpoint 401 with empty body falls back to the fallback message", async () => {
    const resp = {
      ok: false,
      status: 401,
      text: vi.fn().mockResolvedValue(""),
    };
    fetch.mockResolvedValue(resp);
    await expect(checkedFetch("/api/analyses", {}, "API Error")).rejects.toThrow("API Error");
  });

  it("agent endpoint non-401 errors are NOT replaced (only 401 is special-cased)", async () => {
    const resp = {
      ok: false,
      status: 500,
      text: vi.fn().mockResolvedValue(JSON.stringify({ detail: "Internal server error" })),
    };
    fetch.mockResolvedValue(resp);
    await expect(checkedFetch("/api/agent/analyze")).rejects.toThrow("Internal server error");
  });
});

describe("模型库 store endpoints", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    globalThis.fetch = vi.fn();
  });

  it("listStoreModels GETs /api/models", async () => {
    const data = { models: [{ id: "whisper-base" }], total_bytes: 10, models_dir: "/tmp/models" };
    fetch.mockResolvedValue({ ok: true, json: vi.fn().mockResolvedValue(data) });
    const result = await listStoreModels();
    expect(fetch).toHaveBeenCalledWith("/api/models", expect.any(Object));
    expect(result).toEqual(data);
  });

  it("installStoreModel POSTs model_id", async () => {
    fetch.mockResolvedValue({ ok: true, json: vi.fn().mockResolvedValue({ status: "started" }) });
    await installStoreModel("whisper-base");
    expect(fetch).toHaveBeenCalledWith("/api/models/install", expect.objectContaining({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_id: "whisper-base" }),
    }));
  });

  it("removeStoreModel POSTs model_id", async () => {
    fetch.mockResolvedValue({ ok: true, json: vi.fn().mockResolvedValue({ status: "ok" }) });
    await removeStoreModel("whisper-base");
    expect(fetch).toHaveBeenCalledWith("/api/models/remove", expect.objectContaining({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_id: "whisper-base" }),
    }));
  });
});
