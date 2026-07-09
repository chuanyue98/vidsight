const DEFAULT_CONFIG = {
  api_base: "https://api.deepseek.com/v1",
  api_key: "",
  model: "deepseek-chat",
  temperature: 0.2,
  asr_model: "base",
  asr_language: "Chinese",
  zhihu_cookies: "",
  custom_prompt: "",
  key_point_count: 0,
  show_emoji: false,
  use_llm: true,
  allow_asr: true,
  allow_archive: false,
  notion_api_key: "",
  notion_parent_id: "",
  obsidian_vault_path: "",
  feishu_app_id: "",
  feishu_app_secret: "",
  feishu_folder_token: "",
  sync_on_complete: false,
};

const stored = (key, fallback) => localStorage.getItem(key) ?? fallback;
const storedNonEmpty = (key, fallback) => {
  const v = localStorage.getItem(key);
  return v === null || v.trim() === "" ? fallback : v;
};
const storedFloat = (key, fallback) => {
  const v = parseFloat(storedNonEmpty(key, String(fallback)));
  return Number.isFinite(v) ? v : fallback;
};

export const getAnalysisConfig = () => ({
  api_base: storedNonEmpty("api_base", DEFAULT_CONFIG.api_base),
  api_key: stored("api_key", DEFAULT_CONFIG.api_key),
  model: storedNonEmpty("model", DEFAULT_CONFIG.model),
  temperature: storedFloat("temperature", DEFAULT_CONFIG.temperature),
  asr_model: storedNonEmpty("asr_model", DEFAULT_CONFIG.asr_model),
  asr_language: storedNonEmpty("asr_language", DEFAULT_CONFIG.asr_language),
  zhihu_cookies: stored("zhihu_cookies", DEFAULT_CONFIG.zhihu_cookies),
  custom_prompt: stored("custom_prompt", DEFAULT_CONFIG.custom_prompt),
  key_point_count: parseInt(stored("key_point_count", String(DEFAULT_CONFIG.key_point_count)), 10) || 0,
  show_emoji: localStorage.getItem("show_emoji") === "true",
  use_llm: localStorage.getItem("use_llm") !== "false",
  allow_asr: localStorage.getItem("allow_asr") !== "false",
  allow_archive: localStorage.getItem("allow_archive") === "true",
  notion_api_key: stored("notion_api_key", DEFAULT_CONFIG.notion_api_key),
  notion_parent_id: stored("notion_parent_id", DEFAULT_CONFIG.notion_parent_id),
  obsidian_vault_path: stored("obsidian_vault_path", DEFAULT_CONFIG.obsidian_vault_path),
  feishu_app_id: stored("feishu_app_id", DEFAULT_CONFIG.feishu_app_id),
  feishu_app_secret: stored("feishu_app_secret", DEFAULT_CONFIG.feishu_app_secret),
  feishu_folder_token: stored("feishu_folder_token", DEFAULT_CONFIG.feishu_folder_token),
  sync_on_complete: localStorage.getItem("sync_on_complete") === "true",
});

export const createAnalyzePayload = (url) => ({
  url,
  ...getAnalysisConfig(),
});

export const createLocalAnalysisFormData = (file) => {
  const config = getAnalysisConfig();
  const formData = new FormData();
  formData.append("file", file);
  formData.append("api_base", config.api_base);
  formData.append("api_key", config.api_key);
  formData.append("model", config.model);
  formData.append("temperature", String(config.temperature));
  formData.append("asr_model", config.asr_model);
  formData.append("asr_language", config.asr_language);
  formData.append("use_llm", String(config.use_llm));
  formData.append("custom_prompt", config.custom_prompt);
  formData.append("key_point_count", String(config.key_point_count));
  formData.append("show_emoji", String(config.show_emoji));
  formData.append("notion_api_key", config.notion_api_key);
  formData.append("notion_parent_id", config.notion_parent_id);
  formData.append("obsidian_vault_path", config.obsidian_vault_path);
  formData.append("feishu_app_id", config.feishu_app_id);
  formData.append("feishu_app_secret", config.feishu_app_secret);
  formData.append("feishu_folder_token", config.feishu_folder_token);
  formData.append("sync_on_complete", String(config.sync_on_complete));
  return formData;
};

async function errorMessage(response, fallback) {
  const text = await response.text();
  try {
    const err = JSON.parse(text);
    return err.detail || fallback;
  } catch {
    return text || fallback;
  }
}

export async function checkedFetch(url, options = {}, fallback = "API Error") {
  const response = await fetch(url, options);
  if (!response.ok) {
    throw new Error(await errorMessage(response, fallback));
  }
  return response;
}

export const fetchJson = async (url, options = {}, fallback = "API Error") => {
  const response = await checkedFetch(url, options, fallback);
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
  const search = new URLSearchParams(params);
  const suffix = search.toString() ? `?${search.toString()}` : "";
  return fetchJson(`/api/analyses${suffix}`);
};

export const getAnalysisDetail = (id) => fetchJson(`/api/analyses/${id}`);

export const askQuestion = (id, question, history = []) => {
  const config = getAnalysisConfig();
  return fetchJson(
    `/api/analyses/${id}/ask`,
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
      }),
    },
    "问答失败",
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
    `/api/analyses/${id}/sync`,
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
    `/api/analyses/${id}/rewrite`,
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
    "AI 改写失败"
  );
};


export const proofreadSubtitles = (id) => {
  const config = getAnalysisConfig();
  return fetchJson(
    `/api/analyses/${id}/proofread`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        api_base: config.api_base,
        api_key: config.api_key,
        model: config.model,
      }),
    },
    "AI 字幕校对失败"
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
