const DEFAULT_CONFIG = {
  api_base: "https://api.deepseek.com/v1",
  api_key: "",
  model: "deepseek-chat",
  temperature: 0.2,
  asr_model: "base",
  asr_language: "Chinese",
  zhihu_cookies: "",
  use_llm: true,
  allow_asr: true,
  allow_archive: false,
};

const stored = (key, fallback) => localStorage.getItem(key) ?? fallback;

export const getAnalysisConfig = () => ({
  api_base: stored("api_base", DEFAULT_CONFIG.api_base),
  api_key: stored("api_key", DEFAULT_CONFIG.api_key),
  model: stored("model", DEFAULT_CONFIG.model),
  temperature: parseFloat(stored("temperature", String(DEFAULT_CONFIG.temperature))),
  asr_model: stored("asr_model", DEFAULT_CONFIG.asr_model),
  asr_language: stored("asr_language", DEFAULT_CONFIG.asr_language),
  zhihu_cookies: stored("zhihu_cookies", DEFAULT_CONFIG.zhihu_cookies),
  use_llm: localStorage.getItem("use_llm") !== "false",
  allow_asr: localStorage.getItem("allow_asr") !== "false",
  allow_archive: localStorage.getItem("allow_archive") === "true",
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
