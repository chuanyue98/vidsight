"""Project-owned ASR model store.

This module is the ONLY place that touches model directories. It owns the
manifest, model status, install/ensure/remove, download, HF-cache adoption and
concurrency locks. Everything else (core.asr, cli.models, web) calls into here
and never reaches into ``models/`` directly.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from core.models import VideoSummaryError

MANIFEST_FILENAME = "manifest.json"
_ENV_MODELS_DIR = "VIDSIGHT_MODELS_DIR"

# Order in which the manifest ids are shown in CLI / Web (stable, not dict order).
MANIFEST_IDS = [
    "whisper-tiny",
    "whisper-base",
    "whisper-small",
    "whisper-medium",
    "whisper-large",
    "whisper-large-v3-turbo",
    "funasr-paraformer-zh",
    "funasr-sensevoice-small",
]

# Bare ids / canonical HF repo ids -> manifest ids. Anything not listed here is
# refused with an actionable error (models come from the store only).
WHISPER_MODEL_ALIASES = {
    "tiny": "whisper-tiny",
    "base": "whisper-base",
    "small": "whisper-small",
    "medium": "whisper-medium",
    "large": "whisper-large",
    "large-v3": "whisper-large",
    "large-v3-turbo": "whisper-large-v3-turbo",
    "turbo": "whisper-large-v3-turbo",
    "Systran/faster-whisper-tiny": "whisper-tiny",
    "Systran/faster-whisper-base": "whisper-base",
    "Systran/faster-whisper-small": "whisper-small",
    "Systran/faster-whisper-medium": "whisper-medium",
    "Systran/faster-whisper-large-v3": "whisper-large",
    "mobiuslabsgmbh/faster-whisper-large-v3-turbo": "whisper-large-v3-turbo",
}

FUNASR_MODEL_ALIASES = {
    "paraformer-zh": "funasr-paraformer-zh",
    "iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch": "funasr-paraformer-zh",
    "SenseVoiceSmall": "funasr-sensevoice-small",
    "sensevoicesmall": "funasr-sensevoice-small",
    "iic/SenseVoiceSmall": "funasr-sensevoice-small",
}


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    backend: str
    source: str
    revision: str
    size_bytes: int


def models_dir() -> Path:
    env = os.environ.get(_ENV_MODELS_DIR, "").strip()
    root = Path(env).expanduser() if env else Path(__file__).resolve().parents[1] / "models"
    root.mkdir(parents=True, exist_ok=True)
    return root


def manifest_path() -> Path:
    return models_dir() / MANIFEST_FILENAME


def load_manifest() -> dict[str, ModelSpec]:
    path = manifest_path()
    if not path.is_file():
        raise VideoSummaryError(f"模型清单缺失: {path}。请检查安装是否完整。")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise VideoSummaryError(f"模型清单无法解析: {path}: {exc}") from exc
    specs: dict[str, ModelSpec] = {}
    for model_id, data in raw.items():
        try:
            specs[model_id] = ModelSpec(
                model_id=model_id,
                backend=str(data["backend"]),
                source=str(data["source"]),
                revision=str(data["revision"]),
                size_bytes=int(data["size_bytes"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise VideoSummaryError(f"模型清单条目无效: {model_id}: {exc}") from exc
    return specs


def get_spec(model_id: str) -> ModelSpec:
    manifest = load_manifest()
    try:
        return manifest[model_id]
    except KeyError:
        raise VideoSummaryError(_unknown_model_message(model_id, manifest)) from None


def _unknown_model_message(model_id: str, manifest: dict[str, ModelSpec]) -> str:
    ids = "、".join(k for k in MANIFEST_IDS if k in manifest) or "、".join(manifest)
    return f"未知的 ASR 模型: {model_id!r}。可用模型: {ids}。"


def resolve_whisper_model_id(model: str) -> str:
    key = (model or "").strip()
    if key in WHISPER_MODEL_ALIASES:
        return WHISPER_MODEL_ALIASES[key]
    manifest = load_manifest()
    if key in manifest and manifest[key].backend == "faster-whisper":
        return key
    raise VideoSummaryError(_unknown_model_message(key, manifest))


def resolve_funasr_model_id(model: str) -> str:
    key = (model or "").strip()
    if key in FUNASR_MODEL_ALIASES:
        return FUNASR_MODEL_ALIASES[key]
    manifest = load_manifest()
    if key in manifest and manifest[key].backend == "funasr":
        return key
    raise VideoSummaryError(_unknown_model_message(key, manifest))
