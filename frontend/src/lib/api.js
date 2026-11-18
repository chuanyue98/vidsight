import { CONFIG_FIELDS } from "./analysisConfigSchema.js";

export const DEFAULT_CONFIG = {};
for (const f of CONFIG_FIELDS) {
  DEFAULT_CONFIG[f.key] = f.default;
}

const PROVIDERS_KEY = "vidsight_providers";
const ACTIVE_KEY = "vidsight_active_provider";

function generateId() {
  return "prov_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
}

function migrateOldConfig() {
  const oldBase = localStorage.getItem("api_base");
  if (oldBase && !localStorage.getItem(PROVIDERS_KEY)) {
    const oldTemp = parseFloat(localStorage.getItem("temperature"));
    let model = localStorage.getItem("model") || DEFAULT_CONFIG.model;
    if (model === "deepseek-v4-flash") {
      model = "deepseek-chat";
    }
    const provider = {
      id: generateId(),
      name: "默认",
      api_base: oldBase,
      api_key: localStorage.getItem("api_key") || "",
      model: model,
      temperature: Number.isFinite(oldTemp) ? oldTemp : DEFAULT_CONFIG.temperature,
    };
    localStorage.setItem(PROVIDERS_KEY, JSON.stringify([provider]));
    localStorage.setItem(ACTIVE_KEY, provider.id);
    localStorage.removeItem("api_base");
    localStorage.removeItem("api_key");
    localStorage.removeItem("model");
    localStorage.removeItem("temperature");
  }

  try {
    const rawProviders = localStorage.getItem(PROVIDERS_KEY);
    if (rawProviders) {
      const providers = JSON.parse(rawProviders);
      if (Array.isArray(providers)) {
        let changed = false;
        for (const p of providers) {
          if (p && p.model === "deepseek-v4-flash") {
            p.model = "deepseek-chat";
            changed = true;
          }
        }
        if (changed) {
          localStorage.setItem(PROVIDERS_KEY, JSON.stringify(providers));
        }
      }
    }
  } catch {
    // Ignore JSON parse errors
  }
}

export function getProviders() {
  migrateOldConfig();
  try {
    const data = JSON.parse(localStorage.getItem(PROVIDERS_KEY));
    return Array.isArray(data) ? data : [];
  } catch {
    return [];
  }
}

export function getActiveProvider() {
  const providers = getProviders();
  const activeId = localStorage.getItem(ACTIVE_KEY);
  return providers.find((p) => p.id === activeId) || providers[0] || null;
}

export function setActiveProvider(id) {
  localStorage.setItem(ACTIVE_KEY, id);
}

export function saveProvider(provider) {
  const providers = getProviders();
  if (provider.id) {
    const idx = providers.findIndex((p) => p.id === provider.id);
    if (idx >= 0) {
      providers[idx] = provider;
    } else {
      providers.push(provider);
    }
  } else {
    provider.id = generateId();
    providers.push(provider);
  }
  localStorage.setItem(PROVIDERS_KEY, JSON.stringify(providers));
  return provider;
}

export function deleteProvider(id) {
  let providers = getProviders();
  providers = providers.filter((p) => p.id !== id);
  localStorage.setItem(PROVIDERS_KEY, JSON.stringify(providers));
  const activeId = localStorage.getItem(ACTIVE_KEY);
  if (activeId === id) {
    const next = providers[0] || null;
    if (next) {
      localStorage.setItem(ACTIVE_KEY, next.id);
    } else {
      localStorage.removeItem(ACTIVE_KEY);
    }
  }
}

export function getConfigBool(key, defaultValue) {
  const raw = localStorage.getItem(key);
  if (raw === null) return defaultValue;
  return defaultValue ? raw !== "false" : raw === "true";
}

function readConfigField(field) {
  const raw = localStorage.getItem(field.key);
  if (field.type === "bool") {
    return getConfigBool(field.key, field.default);
  }
  if (field.type === "int") {
    if (raw === null || raw.trim() === "") return field.default;
    const v = parseInt(raw, 10);
    return Number.isFinite(v) ? v : field.default;
  }
  if (field.type === "float") {
    if (raw === null || raw.trim() === "") return field.default;
    const v = parseFloat(raw);
    return Number.isFinite(v) ? v : field.default;
  }
  // string
  if (raw === null) return field.default;
  if (field.nonEmpty && raw.trim() === "") return field.default;
  return raw;
}

export const PROVIDER_FIELDS = ["api_base", "api_key", "model", "temperature", "model_modality"];

export const getAnalysisConfig = () => {
  const active = getActiveProvider();
  const config = {};
  for (const field of CONFIG_FIELDS) {
    if (active && PROVIDER_FIELDS.includes(field.key)) {
      config[field.key] = field.key === "temperature"
        ? (Number.isFinite(active.temperature) ? active.temperature : field.default)
        : (active[field.key] || field.default);
    } else {
      config[field.key] = readConfigField(field);
    }
  }
  return config;
};

export const createAnalyzePayload = (url) => ({
  url,
  ...getAnalysisConfig(),
});

export const createLocalAnalysisFormData = (file) => {
  const config = getAnalysisConfig();
  const formData = new FormData();
  formData.append("file", file);
  for (const field of CONFIG_FIELDS) {
    if (field.formField === false) continue;
    formData.append(field.key, String(config[field.key]));
  }
  return formData;
};

async function errorMessage(response, fallback) {
  const text = await response.text();
  try {
    const err = JSON.parse(text);
    if (Array.isArray(err.detail)) {
      const msg = err.detail
        .map((d) => (typeof d === "string" ? d : d?.msg || JSON.stringify(d)))
        .filter(Boolean)
        .join("; ");
      return msg || fallback;
    }
    return err.detail || fallback;
  } catch {
    return text || fallback;
  }
}

// Agent endpoints (/api/agent/*) require a server-side Agent Token in the
// Authorization header. When that token is missing/wrong the backend
// responds 401 with a raw "Bearer ..." detail that would otherwise be
// surfaced verbatim to the user — which both leaks the scheme and gives
// an un-actionable error. isAgentEndpoint lets checkedFetch swap that
// detail for a friendly, actionable prompt.
export function isAgentEndpoint(url) {
  if (typeof url !== "string") return false;
  // Relative ("/api/agent/jobs/1") and absolute ("http://host/api/agent/x")
  // forms both need to match — strip everything up to the host first.
  const idx = url.indexOf("/api/agent/");
  return idx !== -1 && url.indexOf("/api/agent/", idx + 1) === -1;
}

export async function checkedFetch(url, options = {}, fallback = "API Error", timeoutMs = 30000) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

  const signal = options.signal;
  let onAbort = null;
  if (signal) {
    if (signal.aborted) {
      controller.abort();
    } else {
      onAbort = () => controller.abort();
      signal.addEventListener("abort", onAbort);
    }
  }

  try {
    const response = await fetch(url, { ...options, signal: controller.signal });
    if (!response.ok) {
      if (response.status === 401 && isAgentEndpoint(url)) {
        throw new Error("Agent Token 鉴权失败：请在服务端配置有效的 Agent Token 后重试。");
      }
      throw new Error(await errorMessage(response, fallback));
    }
    return response;
  } catch (err) {
    if (err.name === "AbortError") {
      if (options.signal?.aborted) {
        throw err;
      }
      throw new Error("请求超时，请检查网络或后端服务", { cause: err });
    }
    throw err;
  } finally {
    clearTimeout(timeoutId);
    if (signal && onAbort) {
      signal.removeEventListener("abort", onAbort);
    }
  }
}

export const fetchJson = async (url, options = {}, fallback = "API Error", timeoutMs = 30000) => {
  const response = await checkedFetch(url, options, fallback, timeoutMs);
  return response.json();
};

export const fetchAnalysisStream = (payload, signal) =>
  checkedFetch(
    "/api/analyze",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal,
    },
    "API Error",
  );

export const fetchTranscriptExtract = (payload, signal) =>
  checkedFetch(
    "/api/transcript/extract",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal,
    },
    "API Error",
  );

export const uploadLocalAnalysis = (file, signal) =>
  checkedFetch(
    "/api/analyze/local",
    {
      method: "POST",
      body: createLocalAnalysisFormData(file),
      signal,
    },
    "Upload Error",
  );

export const listAnalyses = (params = {}) => {
  const cleanParams = Object.fromEntries(
    Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== ""),
  );
  const search = new URLSearchParams(cleanParams);
  const suffix = search.toString() ? `?${search.toString()}` : "";
  return fetchJson(`/api/analyses${suffix}`);
};

export const getAnalysisDetail = (id) =>
  fetchJson(`/api/analyses/${encodeURIComponent(id)}`);

export const askQuestion = (id, question, history = [], signal = undefined) => {
  const config = getAnalysisConfig();
  return fetchJson(
    `/api/analyses/${encodeURIComponent(id)}/ask`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question,
        history,
        api_base: config.api_base,
        api_key: config.api_key,
        model: config.model,
        temperature: config.temperature,
        model_modality: config.model_modality,
      }),
      signal,
    },
    "问答失败",
    120000,
  );
};

export const deleteAnalyses = (ids) =>
  fetchJson(
    "/api/analyses",
    {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids }),
    },
    "删除失败",
  );

export const clearAllAnalyses = () =>
  fetchJson("/api/analyses/all/clear", { method: "DELETE" }, "清空失败");


export const syncAnalysis = (id, payload) =>
  fetchJson(
    `/api/analyses/${encodeURIComponent(id)}/sync`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    "同步失败"
  );


export const rewriteSummary = (id, payload) => {
  const config = getAnalysisConfig();
  return fetchJson(
    `/api/analyses/${encodeURIComponent(id)}/rewrite`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...payload,
        api_base: config.api_base,
        api_key: config.api_key,
        model: config.model,
        temperature: config.temperature,
      }),
    },
    "AI 改写失败",
    120000,
  );
};

export const commitRewriteSummary = (id, summary) =>
  fetchJson(
    `/api/analyses/${encodeURIComponent(id)}/rewrite/commit`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ summary }),
    },
    "保存改写失败",
  );


export const proofreadSubtitles = (id) => {
  const config = getAnalysisConfig();
  return fetchJson(
    `/api/analyses/${encodeURIComponent(id)}/proofread`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        api_base: config.api_base,
        api_key: config.api_key,
        model: config.model,
      }),
    },
    "AI 字幕校对失败",
    300000,
  );
};

export const listAvailableModels = (apiBase, apiKey) =>
  fetchJson(
    "/api/models/list",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_base: apiBase, api_key: apiKey }),
    },
    "获取模型列表失败",
  );

// Reuse existing results by default; the explicit reanalyze/retranscribe
// endpoints request a fresh run with the current settings.
export const submitAgentAnalysis = (payload) =>
  fetchJson(
    "/api/agent/analyze",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force: false, ...payload }),
    },
    "提交解析任务失败",
  );

// Large uploads (up to the server's configured limit) can take much longer than
// the default 30s fetch timeout to transfer, so this gets a generous ceiling.
const UPLOAD_TIMEOUT_MS = 30 * 60 * 1000;

export const submitLocalAnalysis = (formData, signal) =>
  fetchJson(
    "/api/agent/analyze/local",
    {
      method: "POST",
      body: formData,
      signal,
    },
    "提交本地文件解析失败",
    UPLOAD_TIMEOUT_MS,
  );

export const getAgentJobStatus = (jobId, signal) =>
  fetchJson(`/api/agent/jobs/${encodeURIComponent(jobId)}`, { signal });

export const cancelAgentJob = (jobId) =>
  fetchJson(`/api/agent/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" }, "取消任务失败");

export const reanalyzeAnalysis = (id) =>
  fetchJson(`/api/analyses/${encodeURIComponent(id)}/reanalyze`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(getAnalysisConfig()),
  }, "重新解析失败");

export const retranscribeAnalysis = (id) =>
  fetchJson(`/api/analyses/${encodeURIComponent(id)}/retranscribe`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(getAnalysisConfig()),
  }, "重新 ASR 失败");

export async function exportBatch(ids, format = "markdown") {
  const response = await checkedFetch(
    "/api/analyses/export/batch",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids, format }),
    },
    "批量导出失败",
    60000,
  );
  return response.blob();
}

// Douyin user-homepage lists resolve through a headless browser; Douyin
// intermittently rate-limits us so a resolve can take a minute+. The default
// 30s fetch timeout would abort mid-browser-launch, so give it a big ceiling.
export async function resolvePlaylist(url) {
  const { zhihu_cookies } = getAnalysisConfig();
  const response = await fetchJson(
    "/api/playlist/resolve",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, zhihu_cookies }),
    },
    "API Error",
    180000,
  );
  return response;
}

export const listStoreModels = () =>
  fetchJson("/api/models", {}, "获取模型列表失败");

export const installStoreModel = (modelId) =>
  fetchJson(
    "/api/models/install",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_id: modelId }),
    },
    "安装模型失败",
  );

export const removeStoreModel = (modelId) =>
  fetchJson(
    "/api/models/remove",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_id: modelId }),
    },
    "删除模型失败",
  );

export const getServerConfig = () =>
  fetchJson("/api/config", {}, "获取系统配置失败");

export const extractRawContent = (url, options = {}) => {
  const config = getAnalysisConfig();
  return fetchJson(
    "/api/extract",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        zhihu_cookies: config.zhihu_cookies,
        include_ocr: false,
        save_to_library: true,
        allow_archive: config.allow_archive,
        force: false,
        ...options,
      }),
    },
    "提取失败",
    60000,
  );
};

export const summarizeAnalysis = (id, overrides = {}) =>
  fetchJson(
    `/api/analyses/${encodeURIComponent(id)}/resummarize`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...getAnalysisConfig(), ...overrides }),
    },
    "生成摘要失败",
    180000,
  );

export const ocrAnalysis = (id, overrides = {}) =>
  fetchJson(
    `/api/analyses/${encodeURIComponent(id)}/ocr`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ zhihu_cookies: getAnalysisConfig().zhihu_cookies, ...overrides }),
    },
    "OCR 失败",
    120000,
  );

