/**
 * Frontend model capability resolution.
 * Mirrors backend core/llm_capabilities.py for client-side awareness.
 */

// --- Pattern groups ---

const TEXT_EXCLUSIONS = [
  /deepseek-chat/,
  /deepseek-reasoner/,
  /deepseek-coder/,
  /deepseek-v3/,
  /deepseek-r1/,
  /\bo1-mini\b/,
  /\bo1-preview\b/,
  /\bo3-mini\b/,
  /whisper/,
  /-tts\b/,
  /-transcribe\b/,
  /embedding/,
];

const VIDEO_PATTERNS = [
  /gemini-1\.5/,
  /gemini-2/,
  /gemini-3/,
  /gemini-exp/,
  /gemini-flash/,
  /gemini-pro(?!.*embedding)/,
  /qwen2\.5-omni/,
  /qwen-omni/,
  /qwen3-omni/,
];

const VISION_PATTERNS = [
  /gpt-4o/,
  /chatgpt-4o/,
  /gpt-4\.1/,
  /gpt-4-turbo/,
  /gpt-4-vision/,
  /gpt-5/,
  /\bo4-mini\b/,
  /\bo1\b/,
  /\bo1-2/,
  /\bo3\b/,
  /\bo3-2/,
  /claude-3/,
  /claude-sonnet-4/,
  /claude-opus-4/,
  /claude-haiku-4/,
  /claude-4/,
  /qwen-vl/,
  /qwen2-vl/,
  /qwen2\.5-vl/,
  /qwen3-vl/,
  /\bqvq\b/,
  /deepseek-vl/,
  /glm-4v/,
  /glm-4\.1v/,
  /glm-4\.5v/,
  /pixtral/,
  /llava/,
  /minicpm-v/,
  /internvl/,
  /yi-vision/,
  /step-1v/,
  /moonshot-v1-.*vision/,
  /doubao-.*vision/,
  /grok-2-vision/,
  /grok-vision/,
  /llama-3\.2-11b-vision/,
  /llama-3\.2-90b-vision/,
  /llama-4/,
];

/**
 * Resolve capability for a given model and optional explicit modality.
 *
 * @param {string} model - Model identifier (may contain provider prefix e.g. "google/gemini-2.0-flash")
 * @param {"auto"|"text"|"vision"|"video"} modality - Explicit override or "auto"
 * @returns {{ mode: string, supportsImages: boolean, supportsVideo: boolean, supportsAudio: boolean }}
 */
export function resolveModelCapabilities(model, modality = "auto") {
  const m = String(modality).trim().toLowerCase();

  if (m === "text") {
    return { mode: "text", supportsImages: false, supportsVideo: false, supportsAudio: false };
  }
  if (m === "vision") {
    return { mode: "vision", supportsImages: true, supportsVideo: false, supportsAudio: false };
  }
  if (m === "video") {
    return { mode: "video", supportsImages: true, supportsVideo: true, supportsAudio: true };
  }

  // auto mode: strip provider prefix, lowercase
  const bare = String(model).toLowerCase().split("/").pop() || "";

  // 1. Text exclusions take priority
  if (TEXT_EXCLUSIONS.some((p) => p.test(bare))) {
    return { mode: "text", supportsImages: false, supportsVideo: false, supportsAudio: false };
  }

  // 2. Video models
  if (VIDEO_PATTERNS.some((p) => p.test(bare))) {
    return { mode: "video", supportsImages: true, supportsVideo: true, supportsAudio: true };
  }

  // 3. Vision models
  if (VISION_PATTERNS.some((p) => p.test(bare))) {
    return { mode: "vision", supportsImages: true, supportsVideo: false, supportsAudio: false };
  }

  // 4. Default fallback
  return { mode: "text", supportsImages: false, supportsVideo: false, supportsAudio: false };
}

/**
 * Returns a human-readable Chinese badge text for the model's capability.
 *
 * @param {string} model
 * @param {"auto"|"text"|"vision"|"video"} modality
 * @returns {string}
 */
export function modalityBadgeText(model, modality = "auto") {
  const { mode } = resolveModelCapabilities(model, modality);
  if (mode === "video") return "原生音视频 · 可直接理解视频/图像/文本";
  if (mode === "vision") return "视觉识图 (Vision) · 可直接分析图片与视频抽帧";
  return "纯文本 · 依赖字幕 / ASR / OCR 文本";
}
