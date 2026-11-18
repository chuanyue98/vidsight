"""Project-owned ASR model store.

This module is the ONLY place that touches model directories. It owns the
manifest, model status, install/ensure/remove, download, HF-cache adoption and
concurrency locks. Everything else (core.asr, cli.models, web) calls into here
and never reaches into ``models/`` directly.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from core.models import VideoSummaryError

MANIFEST_FILENAME = "manifest.json"
_ENV_MODELS_DIR = "VIDSIGHT_MODELS_DIR"

# The HuggingFace Xet transport has been observed to deadlock (threads parked in
# futex_wait_queue forever) while downloading large model shards, which would
# otherwise hang `_file_lock()` for every model operation. The flag is read once
# at import time, so set it before huggingface_hub is ever imported (that import
# happens lazily inside `_download`).
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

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
    "sense-voice": "funasr-sensevoice-small",
    "iic/SenseVoiceSmall": "funasr-sensevoice-small",
}


PROJECT_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    backend: str
    source: str
    revision: str
    size_bytes: int


def models_dir() -> Path:
    env = os.environ.get(_ENV_MODELS_DIR, "").strip()
    if env:
        candidate = Path(env).expanduser()
        root = candidate if candidate.is_absolute() else PROJECT_ROOT / candidate
    else:
        root = PROJECT_ROOT / "models"
    root.mkdir(parents=True, exist_ok=True)
    return root


def manifest_path() -> Path:
    return PROJECT_ROOT / "models" / MANIFEST_FILENAME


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


def _check_dir(model_id: str, spec: ModelSpec | None = None) -> dict:
    """Inspect the on-disk state of one model (no install registry)."""
    spec = spec or get_spec(model_id)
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
        entry = _check_dir(model_id, spec)
        progress = None
        error = None
        if model_id in installing:
            info = installing[model_id]
            if info["state"] == STATUS_INSTALLING:
                entry["status"] = STATUS_INSTALLING
                progress = info["progress"]
            elif info["state"] == STATUS_ERROR and entry["status"] != STATUS_INSTALLED:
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
        row = _check_dir(mid, manifest[mid])
        out.append({
            "id": mid,
            "status": row["status"],
            "installed_bytes": row["installed_bytes"],
            "expected_bytes": manifest[mid].size_bytes,
        })
    return out


def disk_usage() -> int:
    return _dir_size(models_dir())


def store_overview() -> dict:
    """list_installed + total disk usage, computed from one set of per-model
    scans. The /api/models polling route used to walk the whole tree twice
    (list_installed, then disk_usage), doubling the IO on every poll while
    large models were installed."""
    rows = list_installed()
    total = sum(r["installed_bytes"] for r in rows)
    root = models_dir()
    cache_root = root / "funasr" / "_cache"
    if cache_root.is_dir():
        total += _dir_size(cache_root)
    return {
        "models": rows,
        "total_bytes": total,
        "models_dir": str(root),
    }


_MODEL_LOCK_GUARD = threading.Lock()
_MODEL_LOCKS: dict[str, threading.Lock] = {}


def _model_lock(model_id: str) -> threading.Lock:
    """In-process lock that only serialises operations on *this* model. A model
    whose download hangs therefore never blocks installs/removes of unrelated
    models (the original global-lock design deadlocked the whole store)."""
    with _MODEL_LOCK_GUARD:
        lock = _MODEL_LOCKS.get(model_id)
        if lock is None:
            lock = threading.Lock()
            _MODEL_LOCKS[model_id] = lock
        return lock


def ensure(model_id: str, progress_cb=None) -> Path:
    """Guarantee a local copy of the model and return its directory path."""
    return _ensure_installed(model_id, progress_cb, track=False)


def install(model_id: str, progress_cb=None) -> Path:
    """Like ensure(), but also records installing/error state for list_installed()."""
    get_spec(model_id)  # validate before reserving _INSTALLS slot
    # Dedup: a repeat request while this model is already installing must not
    # pretend success (the model isn't on disk yet) nor queue another thread
    # behind the running (possibly hung) download's lock.
    with _INSTALLS_LOCK:
        info = _INSTALLS.get(model_id)
        if info is not None and info["state"] == STATUS_INSTALLING:
            raise VideoSummaryError(
                f"模型 {model_id} 正在安装中，请稍后重试（可用 `vidsight models list` 查看进度）。"
            )
        _INSTALLS[model_id] = {"state": STATUS_INSTALLING, "progress": 0.0, "error": None}

    def _cb(current: int, total: int) -> None:
        ratio = (current / total) if total else 0.0
        with _INSTALLS_LOCK:
            if model_id in _INSTALLS:
                _INSTALLS[model_id]["progress"] = ratio
        if progress_cb is not None:
            progress_cb(current, total)

    try:
        return _ensure_installed(model_id, _cb, track=True)
    finally:
        with _INSTALLS_LOCK:
            if _INSTALLS.get(model_id, {}).get("state") == STATUS_INSTALLING:
                _INSTALLS.pop(model_id, None)


def _clear_stale_error(model_id: str) -> None:
    with _INSTALLS_LOCK:
        if _INSTALLS.get(model_id, {}).get("state") == STATUS_ERROR:
            _INSTALLS.pop(model_id, None)


def _ensure_installed(model_id: str, progress_cb, track: bool) -> Path:
    get_spec(model_id)  # validate the id before doing anything
    with _model_lock(model_id), _model_file_lock(model_id):
        dest = model_dir(model_id)
        state = _check_dir(model_id)["status"]
        if state == STATUS_INSTALLED:
            _clear_stale_error(model_id)
            return dest
        if state == STATUS_VERSION_MISMATCH:
            shutil.rmtree(dest, ignore_errors=True)
        if track:
            with _INSTALLS_LOCK:
                _INSTALLS[model_id] = {"state": STATUS_INSTALLING, "progress": 0.0, "error": None}
        try:
            _download_if_needed(model_id, progress_cb)
            installed = _dir_size(dest)
            if not _size_ok(installed, get_spec(model_id).size_bytes):
                raise VideoSummaryError(
                    f"模型 {model_id} 下载后校验失败：实际 {installed} 字节，预期约 "
                    f"{get_spec(model_id).size_bytes} 字节。请重试 `vidsight models install {model_id}`。"
                )
            _write_marker(model_id, get_spec(model_id).revision)
            _clear_stale_error(model_id)
            return dest
        except VideoSummaryError as exc:
            _mark_install_error(model_id, str(exc), track)
            raise
        except Exception as exc:
            message = _download_error_message(model_id, exc)
            _mark_install_error(model_id, message, track)
            raise VideoSummaryError(message) from exc
        finally:
            if track:
                with _INSTALLS_LOCK:
                    if _INSTALLS.get(model_id, {}).get("state") == STATUS_INSTALLING:
                        _INSTALLS.pop(model_id, None)


def _mark_install_error(model_id: str, message: str, track: bool) -> None:
    if track:
        with _INSTALLS_LOCK:
            _INSTALLS[model_id] = {"state": STATUS_ERROR, "progress": 0.0, "error": message}


def _download_error_message(model_id: str, exc: Exception) -> str:
    return (
        f"模型 {model_id} 下载失败：{exc}\n"
        f"请检查网络后重试：`vidsight models install {model_id}`（或在设置页「模型管理」安装）。"
    )


def _download_if_needed(model_id: str, progress_cb) -> None:
    spec = get_spec(model_id)
    dest = model_dir(model_id)
    dest.mkdir(parents=True, exist_ok=True)
    if _is_empty_dir(dest) and _adopt_from_hf_cache(spec, dest):
        if _size_ok(_dir_size(dest), spec.size_bytes):
            return
    # Partial/corrupt/not-adoptable: snapshot_download resumes and only fetches
    # what is missing (it verifies existing files).
    _download(spec, dest, progress_cb)


def _is_empty_dir(path: Path) -> bool:
    try:
        return path.is_dir() and not any(path.iterdir())
    except OSError:
        return False


def _download(spec: ModelSpec, dest: Path, progress_cb) -> None:
    stop = threading.Event()

    def _watcher() -> None:
        while not stop.is_set():
            if progress_cb is not None:
                try:
                    progress_cb(_dir_size(dest), spec.size_bytes)
                except Exception:
                    pass
            # 1.5s: the UI polls /api/models every 2s, so a faster rescan
            # only multiplies disk IO during large downloads.
            time.sleep(1.5)

    thread = threading.Thread(target=_watcher, name=f"model-dl-{spec.model_id}", daemon=True)
    thread.start()
    try:
        if spec.backend == "faster-whisper":
            from huggingface_hub import snapshot_download

            snapshot_download(
                repo_id=spec.source,
                revision=spec.revision,
                local_dir=str(dest),
            )
        elif spec.backend == "funasr":
            from modelscope.hub.snapshot_download import snapshot_download

            snapshot_download(
                model_id=spec.source,
                revision=spec.revision,
                local_dir=str(dest),
            )
        else:
            raise VideoSummaryError(f"不支持的模型后端: {spec.backend}")
    except ImportError as exc:
        install_hint = "uv sync --group funasr" if spec.backend == "funasr" else "uv sync"
        raise VideoSummaryError(
            f"缺少安装模型 {spec.model_id} 所需的依赖（{exc.name or exc}），请先运行 `{install_hint}`。"
        ) from exc
    finally:
        stop.set()
        thread.join(timeout=2)


def _hf_cache_root() -> Path:
    return Path.home() / ".cache" / "huggingface" / "hub"


def _adopt_from_hf_cache(spec: ModelSpec, dest: Path) -> bool:
    """Copy a revision-matching model out of the huggingface_hub cache instead of
    re-downloading. Returns True when adopted. The old cache is left in place so
    other tools keep working."""
    if spec.backend != "faster-whisper":
        return False
    repo_dir = f"models--{spec.source.replace('/', '--')}"
    snapshot = _hf_cache_root() / repo_dir / "snapshots" / spec.revision
    if not snapshot.is_dir():
        return False
    try:
        shutil.copytree(snapshot, dest, dirs_exist_ok=True, symlinks=False)
    except OSError:
        return False
    return True


@contextlib.contextmanager
def _model_file_lock(model_id: str, blocking: bool = True):
    """Cross-process lock for a single model (per-model lock file).

    Uses ``msvcrt.locking`` on Windows and ``fcntl.flock`` on POSIX so native
    Windows hosts don't crash on ``import fcntl``. With ``blocking=False`` a
    contended lock raises ``VideoSummaryError`` instead of waiting.
    """
    lock_path = models_dir() / ".locks" / f"{model_id}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        if os.name == "nt":
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            locked = False
            while True:
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if not blocking:
                        raise VideoSummaryError(
                            f"模型 {model_id} 正在被安装或更新，请稍后再试。"
                        ) from None
                    time.sleep(0.05)
            try:
                yield
            finally:
                if locked:
                    handle.seek(0)
                    with contextlib.suppress(OSError):
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
            try:
                fcntl.flock(handle.fileno(), flags)
            except OSError:
                raise VideoSummaryError(
                    f"模型 {model_id} 正在被安装或更新，请稍后再试。"
                ) from None
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def remove(model_id: str) -> None:
    get_spec(model_id)  # validate the id before doing anything
    lock = _model_lock(model_id)
    if not lock.acquire(blocking=False):
        raise VideoSummaryError(
            f"模型 {model_id} 正在被安装或更新，请稍后再试。"
        )
    try:
        # Non-blocking: never queue an executor thread behind a possibly
        # hung install download — fail fast with an actionable error.
        with _model_file_lock(model_id, blocking=False):
            with _INSTALLS_LOCK:
                _INSTALLS.pop(model_id, None)
            shutil.rmtree(model_dir(model_id), ignore_errors=True)
    finally:
        lock.release()
