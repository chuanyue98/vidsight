"""Project-owned ASR model store.

This module is the ONLY place that touches model directories. It owns the
manifest, model status, install/ensure/remove, download, HF-cache adoption and
concurrency locks. Everything else (core.asr, cli.models, web) calls into here
and never reaches into ``models/`` directly.
"""

from __future__ import annotations

import json
import os
import threading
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
    return Path(__file__).resolve().parents[1] / "models" / MANIFEST_FILENAME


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


STATUS_INSTALLED = "installed"
STATUS_NOT_INSTALLED = "not_installed"
STATUS_INSTALLING = "installing"
STATUS_CORRUPT = "corrupt"
STATUS_VERSION_MISMATCH = "version_mismatch"
STATUS_ERROR = "error"

_MARKER_FILENAME = ".vidsight-model.json"
_SIZE_TOLERANCE = 0.2

# Registry of in-flight installs (Web install path): model_id -> {"state", "progress", "error"}.
# list_installed() merges this with the on-disk state so the UI can show progress.
_INSTALLS: dict[str, dict] = {}
_INSTALLS_LOCK = threading.Lock()


def model_dir(model_id: str) -> Path:
    return models_dir() / model_id


def funasr_cache_dir() -> Path:
    cache = models_dir() / "funasr" / "_cache"
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def _dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file() and p.name != _MARKER_FILENAME:
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def _write_marker(model_id: str, revision: str) -> None:
    marker = model_dir(model_id) / _MARKER_FILENAME
    marker.write_text(json.dumps({"revision": revision}), encoding="utf-8")


def _read_marker(model_id: str) -> str | None:
    marker = model_dir(model_id) / _MARKER_FILENAME
    if not marker.is_file():
        return None
    try:
        return json.loads(marker.read_text(encoding="utf-8")).get("revision")
    except (OSError, json.JSONDecodeError, AttributeError):
        return None


def _size_ok(installed: int, expected: int) -> bool:
    if expected <= 0:
        return True
    return (1 - _SIZE_TOLERANCE) * expected <= installed <= (1 + _SIZE_TOLERANCE) * expected


def _check_dir(model_id: str) -> dict:
    """Inspect the on-disk state of one model (no install registry)."""
    spec = get_spec(model_id)
    dest = model_dir(model_id)
    if not dest.is_dir():
        return {"status": STATUS_NOT_INSTALLED, "installed_bytes": 0}
    installed = _dir_size(dest)
    revision = _read_marker(model_id)
    if revision is None:
        status = STATUS_CORRUPT
    elif revision != spec.revision:
        status = STATUS_VERSION_MISMATCH
    elif not _size_ok(installed, spec.size_bytes):
        status = STATUS_CORRUPT
    else:
        status = STATUS_INSTALLED
    return {"status": status, "installed_bytes": installed}


def _ordered_manifest_ids(manifest: dict[str, ModelSpec]) -> list[str]:
    return [k for k in MANIFEST_IDS if k in manifest] + [k for k in manifest if k not in MANIFEST_IDS]


def list_installed() -> list[dict]:
    manifest = load_manifest()
    with _INSTALLS_LOCK:
        installing = dict(_INSTALLS)
    rows = []
    for model_id in _ordered_manifest_ids(manifest):
        spec = manifest[model_id]
        entry = _check_dir(model_id)
        progress = None
        error = None
        if model_id in installing:
            info = installing[model_id]
            if info["state"] == STATUS_INSTALLING:
                entry["status"] = STATUS_INSTALLING
                progress = info["progress"]
            elif info["state"] == STATUS_ERROR:
                entry["status"] = STATUS_ERROR
                error = info["error"]
        rows.append({
            "id": model_id,
            "backend": spec.backend,
            "source": spec.source,
            "revision": spec.revision,
            "expected_bytes": spec.size_bytes,
            "installed_bytes": entry["installed_bytes"],
            "status": entry["status"],
            "progress": progress,
            "error": error,
        })
    return rows


def verify(model_id: str | None = None) -> list[dict]:
    manifest = load_manifest()
    if model_id is not None:
        if model_id not in manifest:
            raise VideoSummaryError(_unknown_model_message(model_id, manifest))
        ids = [model_id]
    else:
        ids = _ordered_manifest_ids(manifest)
    out = []
    for mid in ids:
        row = _check_dir(mid)
        out.append({
            "id": mid,
            "status": row["status"],
            "installed_bytes": row["installed_bytes"],
            "expected_bytes": manifest[mid].size_bytes,
        })
    return out


def disk_usage() -> int:
    return _dir_size(models_dir())
