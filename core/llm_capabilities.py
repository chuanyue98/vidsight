"""Resolve multimodal capabilities of OpenAI-compatible LLM models."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

ModalityMode = Literal["auto", "text", "vision", "video"]
ResolvedModality = Literal["text", "vision", "video"]


@dataclass(frozen=True)
class ModelCapabilities:
    """Resolved modality capabilities for a target LLM model."""

    mode: ResolvedModality
    supports_images: bool
    supports_video: bool
    supports_audio: bool

    @property
    def is_multimodal(self) -> bool:
        """Return True if the model accepts any non-text media input."""
        return self.supports_images or self.supports_video or self.supports_audio


_TEXT_CAPABILITIES = ModelCapabilities("text", False, False, False)
_VISION_CAPABILITIES = ModelCapabilities("vision", True, False, False)
_VIDEO_CAPABILITIES = ModelCapabilities("video", True, True, True)

_TEXT_EXCLUSION_SUBSTRINGS = (
    "deepseek-chat",
    "deepseek-reasoner",
    "deepseek-coder",
    "deepseek-v3",
    "deepseek-r1",
    "o1-mini",
    "o1-preview",
    "o3-mini",
    "whisper",
    "transcribe",
    "embedding",
)

_TEXT_EXCLUSION_PATTERNS = (
    re.compile(r"(?:^|[-_/:])tts(?:$|[-_/:])"),
    re.compile(r"(?:^|[-_/:])aqa(?:$|[-_/:])"),
    re.compile(r"(?:^|[-_/:])imagen(?:$|[-_/:0-9])"),
)

_VIDEO_SUBSTRINGS = (
    "gemini-1.5",
    "gemini-2",
    "gemini-3",
    "gemini-exp",
    "gemini-flash",
    "gemini-pro",
    "qwen2.5-omni",
    "qwen-omni",
    "qwen3-omni",
)

_VISION_SUBSTRINGS = (
    "gpt-4o",
    "chatgpt-4o",
    "gpt-4.1",
    "gpt-4-turbo",
    "gpt-4-vision",
    "gemini-1.0-pro-vision",
    "gpt-5",
    "o4-mini",
    "claude-3",
    "claude-sonnet-4",
    "claude-opus-4",
    "claude-haiku-4",
    "claude-4",
    "qwen-vl",
    "qwen2-vl",
    "qwen2.5-vl",
    "qwen3-vl",
    "qvq",
    "deepseek-vl",
    "pixtral",
    "llava",
    "minicpm-v",
    "internvl",
    "yi-vision",
    "step-1v",
    "grok-2-vision",
    "grok-vision",
    "llama-3.2-11b-vision",
    "llama-3.2-90b-vision",
    "llama-4",
)

_VISION_PATTERNS = (
    re.compile(r"^o1(?:$|:|-20\d{2})"),
    re.compile(r"^o3(?:$|:|-20\d{2})"),
    re.compile(r"glm-4(?:\.\d+)?v"),
    re.compile(r"moonshot-v1-.*vision"),
    re.compile(r"doubao-.*vision"),
)


def resolve_model_capabilities(model: str, modality: str = "auto") -> ModelCapabilities:
    """Resolve effective modality capabilities from an explicit override or model name.

    Args:
        model: Model identifier, optionally prefixed with provider (e.g. ``openai/gpt-4o``).
        modality: Explicit modality mode (``"auto"``, ``"text"``, ``"vision"``, ``"video"``).
            Explicit non-auto values override model-name inference; unknown values fall
            back to ``"auto"``.
    """
    normalized_modality = (modality or "auto").strip().lower()
    if normalized_modality == "text":
        return _TEXT_CAPABILITIES
    if normalized_modality == "vision":
        return _VISION_CAPABILITIES
    if normalized_modality == "video":
        return _VIDEO_CAPABILITIES

    raw = (model or "").strip().lower()
    if not raw:
        return _TEXT_CAPABILITIES

    name = raw.rsplit("/", 1)[-1]

    if ("gemini-1.0" in name and "vision" not in name) or any(
        token in name for token in _TEXT_EXCLUSION_SUBSTRINGS
    ) or any(pat.search(name) for pat in _TEXT_EXCLUSION_PATTERNS):
        return _TEXT_CAPABILITIES

    if any(token in name for token in _VIDEO_SUBSTRINGS):
        return _VIDEO_CAPABILITIES

    if any(token in name for token in _VISION_SUBSTRINGS) or any(
        pat.search(name) for pat in _VISION_PATTERNS
    ):
        return _VISION_CAPABILITIES

    return _TEXT_CAPABILITIES
