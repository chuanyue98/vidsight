# ASR 模型统一管理（模型库 + 清单 + CLI/Web 管理）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Give Vidsight a project-owned ASR model store: a committed `models/manifest.json` describing every local model, one `core/models_store.py` that downloads/verifies/removes models into `models/`, plus CLI (`vidsight models …`) and Web (`/api/models`, SettingsPanel「模型管理」) management with visible byte progress. Transcription then hands frameworks a **local path**, so faster-whisper and funasr never hit their own caches again.

**Architecture:** A single module (`core/models_store.py`) is the only code that touches model directories. It reads a committed manifest (id → backend/source/locked-revision/size), computes status by scanning disk + a per-model marker file (not by writing state back to the manifest), downloads via `huggingface_hub.snapshot_download` / `modelscope.snapshot_download(…, local_dir=…)`, optionally adopts revision-matching models already in `~/.cache/huggingface/hub`, and reports progress through a `(downloaded, total)` callback fed by a watcher thread polling the destination dir size. `core/asr.py` becomes a pure consumer: it resolves the manifest id, calls `models_store.ensure(...)`, and passes the resulting local path to `WhisperModel`/funasr's `AutoModel`.

**Tech Stack:** Python 3.10+, FastAPI/Starlette, faster-whisper 1.2.1, huggingface_hub 1.16.1, modelscope 1.38.1, funasr 1.3.29, Vue 3 + Vite + vitest, pytest, ruff, fcntl (Linux file lock).

## Global Constraints

- Manifest ids and their real sources (locked at implementation; do NOT invent new repo ids):
  - `whisper-tiny` → `Systran/faster-whisper-tiny` @ `d90ca5fe260221311c53c58e660288d3deb8d356` (78,207,087 B)
  - `whisper-base` → `Systran/faster-whisper-base` @ `ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66` (147,886,409 B)
  - `whisper-small` → `Systran/faster-whisper-small` @ `536b0662742c02347bc0e980a01041f333bce120` (486,215,847 B)
  - `whisper-medium` → `Systran/faster-whisper-medium` @ `08e178d48790749d25932bbc082711ddcfdfbc4f` (1,530,575,217 B)
  - `whisper-large` → `Systran/faster-whisper-large-v3` @ `edaa852ec7e145841d8ffdb056a99866b5f0a478` (3,090,839,273 B)
  - `whisper-large-v3-turbo` → `mobiuslabsgmbh/faster-whisper-large-v3-turbo` @ `0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf` (1,621,668,947 B)
  - `funasr-paraformer-zh` → `iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch` @ `master` (998,940,750 B)
  - `funasr-sensevoice-small` → `iic/SenseVoiceSmall` @ `master` (940,019,376 B)
- **Deviations from the spec (factual corrections resolved during research — do not re-add the spec's values):**
  1. Spec table said `Systran/faster-whisper-large-v3-turbo`; that repo does not exist publicly (401). faster-whisper 1.2.1 itself maps `large-v3-turbo` → `mobiuslabsgmbh/faster-whisper-large-v3-turbo` (verified in installed `faster_whisper/utils.py::_MODELS`), and the local HF cache holds that repo. Use `mobiuslabsgmbh/…`.
  2. Spec table had no `whisper-large`. The UI offers `large` and faster-whisper maps it to `Systran/faster-whisper-large-v3`, so `whisper-large` is added (source `Systran/faster-whisper-large-v3`).
  3. Spec table's `funasr-paraformer-zh-spk` (source `iic/paraformer-zh-spk`) is **dropped**: neither `iic/paraformer-zh-spk` nor `iic/paraformer-zh` exist on ModelScope ("record not found"), and funasr's name maps have no `paraformer-zh-spk`. funasr's real paraformer source is `iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch` (from `funasr/download/name_maps_from_hub.py::name_maps_ms["paraformer-zh"]`). Speaker info is already produced by the existing worker via `spk_model="cam++"` on the same paraformer model.
  4. funasr models lock `revision: "master"` (ModelScope's branch-style revision; no commit SHA exposed). HF models lock the exact SHA above.
- `manifest.json` is committed to git: `.gitignore` ignores `models/` but re-includes `!models/manifest.json`.
- Other code never touches model dirs; only `core/models_store.py` does.
- Backend selection and duration-based model selection (`select_asr_model` / `normalize_backend`) stay unchanged.
- cloud ASR backend unchanged (remote API).
- Adoption from HF cache must NOT delete the old cache (other tools may use it).
- funasr sub-models (`fsmn-vad` / `ct-punc` / `cam++`) land in `models/funasr/_cache` via `MODELSCOPE_CACHE` set in the funasr worker subprocess env. They are not manifest entries.
- All new CLI/Web copy in the project's existing Chinese style (see existing `cli/`, `web/`, SettingsPanel).
- Python formatting/lint: ruff (`select = ["F", "E9", "I"]`, line-length 100, isort known-first-party `web, core, platforms`). Run `uv run ruff check` on changed files after each task.
- Commits trigger the pre-commit hook which runs a full frontend build (`vite build` + `postbuild`); expect each commit to take a little longer.
- Requirements are already present in `.venv` (huggingface_hub 1.16.1, modelscope 1.38.1, faster_whisper 1.2.1, funasr 1.3.29); no new dependencies.

---

## File Structure

- **Create `core/models_store.py`** — the only module allowed to touch `models/`. Owns manifest loading, status computation, install/ensure/remove, download, HF-cache adoption, concurrency locks, progress registry, and the alias maps `{bare id → manifest id}`. Built across Tasks 1–3.
- **Create `models/manifest.json`** — committed manifest (Task 1).
- **Modify `.gitignore`** — ignore `models/`, keep `models/manifest.json` (Task 1).
- **Modify `core/asr.py`** — `get_whisper_model` and the funasr path become store consumers (Task 4).
- **Modify `core/__init__.py`** — re-export the store API (Task 3).
- **Create `cli/models.py`; modify `cli/__main__.py`** — `vidsight models list/install/remove/verify` (Task 5).
- **Modify `web/schemas.py`, `web/app.py`** — `GET /api/models`, `POST /api/models/install`, `POST /api/models/remove` (Task 6).
- **Modify `frontend/src/lib/api.js`, `frontend/src/components/SettingsPanel.vue`** — 「模型管理」section (Task 7).
- **Modify `README.md`** — document the store, CLI, env var (Task 8).
- **Tests:** create `tests/test_models_store.py` (Tasks 1–3), `tests/test_cli_models.py` (Task 5), `tests/test_web_models.py` (Task 6); modify `tests/test_asr.py` (Task 4), `tests/test_cli.py` (Task 5), `frontend/src/lib/__tests__/api.spec.js` and `frontend/src/components/__tests__/SettingsPanel.spec.js` (Task 7).

---

### Task 1: Manifest + `.gitignore` + `core/models_store.py` (models_dir / manifest / aliases)

**Files:**
- Create: `models/manifest.json`
- Create: `core/models_store.py`
- Modify: `.gitignore`
- Test: `tests/test_models_store.py`

**Interfaces:**
- Consumes: `core.models.VideoSummaryError`.
- Produces: `models_dir() -> Path`, `manifest_path() -> Path`, `load_manifest() -> dict[str, ModelSpec]`, `get_spec(model_id: str) -> ModelSpec`, `resolve_whisper_model_id(model: str) -> str`, `resolve_funasr_model_id(model: str) -> str`, `MANIFEST_IDS: list[str]`. Later tasks (and Task 4) depend on these names and signatures.

- [x] **Step 1: Write the failing test**

Create `tests/test_models_store.py`:

```python
from __future__ import annotations

import pytest

from core import models_store
from core.models import VideoSummaryError


class TestManifest:
    def test_manifest_covers_expected_ids(self):
        manifest = models_store.load_manifest()
        assert set(models_store.MANIFEST_IDS) <= set(manifest)
        assert len(manifest) >= 8

    def test_manifest_entries_are_well_formed(self):
        manifest = models_store.load_manifest()
        for spec in manifest.values():
            assert spec.backend in ("faster-whisper", "funasr")
            assert spec.source
            assert spec.revision
            assert spec.size_bytes > 0

    def test_whisper_sources_match_faster_whisper_mapping(self):
        manifest = models_store.load_manifest()
        assert manifest["whisper-tiny"].source == "Systran/faster-whisper-tiny"
        assert manifest["whisper-base"].source == "Systran/faster-whisper-base"
        assert manifest["whisper-large"].source == "Systran/faster-whisper-large-v3"
        assert manifest["whisper-large-v3-turbo"].source == "mobiuslabsgmbh/faster-whisper-large-v3-turbo"

    def test_manifest_ids_match_spec_model_ids(self):
        manifest = models_store.load_manifest()
        for model_id, spec in manifest.items():
            assert spec.model_id == model_id


class TestModelsDir:
    def test_defaults_to_project_models(self, monkeypatch):
        monkeypatch.delenv("VIDSIGHT_MODELS_DIR", raising=False)
        assert models_store.models_dir().name == "models"

    def test_env_override(self, monkeypatch, tmp_path):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        assert models_store.models_dir() == tmp_path
        assert models_store.models_dir().is_dir()


class TestResolveModelId:
    def test_whisper_bare_id(self):
        assert models_store.resolve_whisper_model_id("base") == "whisper-base"
        assert models_store.resolve_whisper_model_id("large-v3-turbo") == "whisper-large-v3-turbo"
        assert models_store.resolve_whisper_model_id("large") == "whisper-large"

    def test_whisper_repo_id(self):
        assert models_store.resolve_whisper_model_id("Systran/faster-whisper-small") == "whisper-small"
        assert models_store.resolve_whisper_model_id("mobiuslabsgmbh/faster-whisper-large-v3-turbo") == "whisper-large-v3-turbo"

    def test_unknown_whisper_id_raises(self):
        with pytest.raises(VideoSummaryError, match="未知的 ASR 模型"):
            models_store.resolve_whisper_model_id("Systran/some-unknown-model")

    def test_unknown_whisper_id_lists_available(self):
        with pytest.raises(VideoSummaryError, match="whisper-base"):
            models_store.resolve_whisper_model_id("nope")

    def test_funasr_id(self):
        assert models_store.resolve_funasr_model_id("paraformer-zh") == "funasr-paraformer-zh"
        assert models_store.resolve_funasr_model_id("iic/SenseVoiceSmall") == "funasr-sensevoice-small"

    def test_unknown_funasr_id_raises(self):
        with pytest.raises(VideoSummaryError, match="未知的 ASR 模型"):
            models_store.resolve_funasr_model_id("iic/no-such-model")
```

- [x] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_models_store.py -v`
Expected: `ModuleNotFoundError: No module named 'core.models_store'` (plus a missing `models/manifest.json`).

- [x] **Step 3: Create `models/manifest.json`**

```json
{
  "whisper-tiny": {
    "backend": "faster-whisper",
    "source": "Systran/faster-whisper-tiny",
    "revision": "d90ca5fe260221311c53c58e660288d3deb8d356",
    "size_bytes": 78207087
  },
  "whisper-base": {
    "backend": "faster-whisper",
    "source": "Systran/faster-whisper-base",
    "revision": "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
    "size_bytes": 147886409
  },
  "whisper-small": {
    "backend": "faster-whisper",
    "source": "Systran/faster-whisper-small",
    "revision": "536b0662742c02347bc0e980a01041f333bce120",
    "size_bytes": 486215847
  },
  "whisper-medium": {
    "backend": "faster-whisper",
    "source": "Systran/faster-whisper-medium",
    "revision": "08e178d48790749d25932bbc082711ddcfdfbc4f",
    "size_bytes": 1530575217
  },
  "whisper-large": {
    "backend": "faster-whisper",
    "source": "Systran/faster-whisper-large-v3",
    "revision": "edaa852ec7e145841d8ffdb056a99866b5f0a478",
    "size_bytes": 3090839273
  },
  "whisper-large-v3-turbo": {
    "backend": "faster-whisper",
    "source": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "revision": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
    "size_bytes": 1621668947
  },
  "funasr-paraformer-zh": {
    "backend": "funasr",
    "source": "iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch",
    "revision": "master",
    "size_bytes": 998940750
  },
  "funasr-sensevoice-small": {
    "backend": "funasr",
    "source": "iic/SenseVoiceSmall",
    "revision": "master",
    "size_bytes": 940019376
  }
}
```

- [x] **Step 4: Update `.gitignore`**

Append to the end of `.gitignore`:

```
# Project-owned ASR model store: directory is ignored, manifest is committed.
models/
!models/manifest.json
```

- [x] **Step 5: Create `core/models_store.py` (scaffold)**

```python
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
```

- [x] **Step 6: Run test to verify it passes**

Run: `uv run pytest tests/test_models_store.py -v`
Expected: all pass. Note `test_defaults_to_project_models` asserts `models_dir().name == "models"` — run from the repo root (`conftest.py` puts the repo root on `sys.path`).

- [x] **Step 7: Lint + commit**

```bash
uv run ruff check core/models_store.py
git add models/manifest.json .gitignore core/models_store.py tests/test_models_store.py
git commit -m "feat(models): add ASR model manifest + core/models_store scaffold"
```

---

### Task 2: Status layer — `list_installed` / `verify` / `disk_usage`

**Files:**
- Modify: `core/models_store.py`
- Test: `tests/test_models_store.py`

**Interfaces:**
- Consumes: Task 1 (`load_manifest`, `get_spec`, `models_dir`, `ModelSpec`, `MANIFEST_IDS`).
- Produces: `list_installed() -> list[dict]`, `verify(model_id: str | None = None) -> list[dict]`, `disk_usage() -> int`, `funasr_cache_dir() -> Path`, plus module constants `STATUS_*` and helpers `model_dir()`, `_dir_size()`, `_write_marker()`, `_read_marker()`, `_check_dir()`. The dict shape produced by `list_installed()` is what Tasks 5–7 render:
  ```python
  {"id", "backend", "source", "revision", "expected_bytes", "installed_bytes",
   "status", "progress", "error"}
  ```
  Status values: `installed` / `not_installed` / `installing` / `corrupt` / `version_mismatch` / `error`.

- [x] **Step 1: Write the failing test**

Append to `tests/test_models_store.py`:

```python
class TestStatus:
    def test_not_installed(self):
        rows = models_store.list_installed()
        by_id = {r["id"]: r for r in rows}
        assert by_id["whisper-base"]["status"] == "not_installed"
        assert by_id["whisper-base"]["installed_bytes"] == 0

    def test_installed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * spec.size_bytes)
        models_store._write_marker("whisper-tiny", spec.revision)
        row = next(r for r in models_store.list_installed() if r["id"] == "whisper-tiny")
        assert row["status"] == "installed"
        assert row["installed_bytes"] == spec.size_bytes

    def test_corrupt_when_size_mismatch(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * (spec.size_bytes // 10))
        models_store._write_marker("whisper-tiny", spec.revision)
        row = next(r for r in models_store.list_installed() if r["id"] == "whisper-tiny")
        assert row["status"] == "corrupt"

    def test_version_mismatch(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * 1024)
        models_store._write_marker("whisper-tiny", "deadbeef")
        row = next(r for r in models_store.list_installed() if r["id"] == "whisper-tiny")
        assert row["status"] == "version_mismatch"

    def test_missing_marker_is_corrupt(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * 1024)
        row = next(r for r in models_store.list_installed() if r["id"] == "whisper-tiny")
        assert row["status"] == "corrupt"

    def test_disk_usage_includes_funasr_cache(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        cache = models_store.funasr_cache_dir()
        (cache / "vad").write_bytes(b"y" * 1024)
        assert models_store.disk_usage() == 1024

    def test_verify_reports_uninstalled(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        reports = models_store.verify()
        assert any(r["id"] == "whisper-tiny" and r["status"] == "not_installed" for r in reports)

    def test_verify_single_unknown_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        with pytest.raises(VideoSummaryError, match="未知的 ASR 模型"):
            models_store.verify("nope")
```

- [x] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_models_store.py::TestStatus -v`
Expected: FAIL — `AttributeError: module 'core.models_store' has no attribute 'list_installed'`.

- [x] **Step 3: Implement the status layer**

Append to `core/models_store.py` (after `resolve_funasr_model_id`):

```python
import threading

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
        if p.is_file():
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
```

- [x] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_models_store.py::TestStatus -v`
Expected: all pass. (`test_installed` writes a ~78 MB zero-filled file — a few hundred ms, acceptable.)

- [x] **Step 5: Lint + commit**

```bash
uv run ruff check core/models_store.py
git add core/models_store.py tests/test_models_store.py
git commit -m "feat(models): status layer (list_installed/verify/disk_usage)"
```

---

### Task 3: `install` / `ensure` / `remove` + download + adoption + locks + re-export

**Files:**
- Modify: `core/models_store.py`
- Modify: `core/__init__.py`
- Test: `tests/test_models_store.py`

**Interfaces:**
- Consumes: Task 2 status layer, `_hf_cache_root()` (defined here).
- Produces: `ensure(model_id: str, progress_cb=None) -> Path`, `install(model_id: str, progress_cb=None) -> Path`, `remove(model_id: str) -> None`, `get_spec()` stays public. `progress_cb` signature is `(current_bytes: int, total_bytes: int) -> None`. Task 4 uses `ensure`/`resolve_whisper_model_id`/`resolve_funasr_model_id`/`funasr_cache_dir`; Task 5 uses `list_installed`/`install`/`remove`/`verify`/`load_manifest`/`models_dir`; Task 6 uses `list_installed`/`disk_usage`/`models_dir`/`get_spec`/`install`/`remove`.

- [x] **Step 1: Write the failing test**

Append to `tests/test_models_store.py`:

```python
import threading
import time


class TestEnsureInstallRemove:
    def test_ensure_returns_existing_when_installed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * spec.size_bytes)
        models_store._write_marker("whisper-tiny", spec.revision)
        with patch("huggingface_hub.snapshot_download") as mock_dl:
            path = models_store.ensure("whisper-tiny")
        assert path == dest
        mock_dl.assert_not_called()

    def test_ensure_downloads_missing(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")

        def fake_hf(**kwargs):
            Path(kwargs["local_dir"]).mkdir(parents=True, exist_ok=True)
            (Path(kwargs["local_dir"]) / "model.bin").write_bytes(b"x" * spec.size_bytes)

        with patch("huggingface_hub.snapshot_download", side_effect=fake_hf) as mock_dl:
            path = models_store.ensure("whisper-tiny")
        assert path.is_dir()
        mock_dl.assert_called_once()
        assert models_store._read_marker("whisper-tiny") == spec.revision

    def test_ensure_failure_raises_actionable_error(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        with patch("huggingface_hub.snapshot_download", side_effect=OSError("offline")):
            with pytest.raises(VideoSummaryError, match="whisper-tiny"):
                models_store.ensure("whisper-tiny")

    def test_ensure_unknown_id_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        with pytest.raises(VideoSummaryError, match="未知的 ASR 模型"):
            models_store.ensure("nope")

    def test_install_registers_error_state(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        with patch("huggingface_hub.snapshot_download", side_effect=OSError("offline")):
            with pytest.raises(VideoSummaryError):
                models_store.install("whisper-tiny")
        row = next(r for r in models_store.list_installed() if r["id"] == "whisper-tiny")
        assert row["status"] == "error"
        assert "whisper-tiny" in (row["error"] or "")

    def test_install_progress_cb_reports(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        calls = []

        def fake_hf(**kwargs):
            Path(kwargs["local_dir"]).mkdir(parents=True, exist_ok=True)
            (Path(kwargs["local_dir"]) / "model.bin").write_bytes(b"x" * spec.size_bytes)
            time.sleep(1.5)

        with patch("huggingface_hub.snapshot_download", side_effect=fake_hf):
            models_store.install("whisper-tiny", progress_cb=lambda d, t: calls.append((d, t)))
        assert calls  # the watcher ticked at least once

    def test_funasr_download_uses_modelscope(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("funasr-sensevoice-small")

        def fake_ms(**kwargs):
            Path(kwargs["local_dir"]).mkdir(parents=True, exist_ok=True)
            (Path(kwargs["local_dir"]) / "model.pt").write_bytes(b"x" * spec.size_bytes)

        with patch("modelscope.hub.snapshot_download.snapshot_download", side_effect=fake_ms) as mock_ms:
            path = models_store.ensure("funasr-sensevoice-small")
        assert path.is_dir()
        mock_ms.assert_called_once()
        assert models_store._read_marker("funasr-sensevoice-small") == "master"

    def test_remove_deletes_dir(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * 1024)
        models_store.remove("whisper-tiny")
        assert not dest.exists()

    def test_remove_unknown_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        with pytest.raises(VideoSummaryError, match="未知的 ASR 模型"):
            models_store.remove("nope")


class TestAdoption:
    def test_adopts_from_hf_cache_when_revision_matches(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        cache_root = tmp_path / "hfhub"
        snapshot = cache_root / f"models--{spec.source.replace('/', '--')}" / "snapshots" / spec.revision
        snapshot.mkdir(parents=True)
        (snapshot / "model.bin").write_bytes(b"x" * spec.size_bytes)
        monkeypatch.setattr(models_store, "_hf_cache_root", lambda: cache_root)
        with patch("huggingface_hub.snapshot_download") as mock_dl:
            path = models_store.ensure("whisper-tiny")
        mock_dl.assert_not_called()
        assert (path / "model.bin").is_file()
        assert models_store._read_marker("whisper-tiny") == spec.revision

    def test_downloads_when_cache_revision_differs(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        cache_root = tmp_path / "hfhub"
        snapshot = cache_root / f"models--{spec.source.replace('/', '--')}" / "snapshots" / "stale"
        snapshot.mkdir(parents=True)
        (snapshot / "model.bin").write_bytes(b"x" * spec.size_bytes)
        monkeypatch.setattr(models_store, "_hf_cache_root", lambda: cache_root)

        def fake_hf(**kwargs):
            Path(kwargs["local_dir"]).mkdir(parents=True, exist_ok=True)
            (Path(kwargs["local_dir"]) / "model.bin").write_bytes(b"x" * spec.size_bytes)

        with patch("huggingface_hub.snapshot_download", side_effect=fake_hf) as mock_dl:
            models_store.ensure("whisper-tiny")
        mock_dl.assert_called_once()


class TestLocking:
    def test_file_lock_blocks_second_holder(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        entered = threading.Event()

        def worker():
            with models_store._file_lock():
                entered.set()

        with models_store._file_lock():
            t = threading.Thread(target=worker)
            t.start()
            assert entered.wait(1.0) is False  # blocked while main holds the lock
        t.join(timeout=2)
        assert entered.is_set()


def test_core_reexports_models_store_api():
    from core import ensure, install, list_installed, models_store, remove, verify
    assert install is models_store.install
    assert ensure is models_store.ensure
    assert remove is models_store.remove
    assert list_installed is models_store.list_installed
    assert verify is models_store.verify
```

Also add `from unittest.mock import patch` to the imports at the top of `tests/test_models_store.py`.

- [x] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_models_store.py::TestEnsureInstallRemove -v`
Expected: FAIL — `AttributeError: module 'core.models_store' has no attribute 'ensure'`.

- [x] **Step 3: Implement install/ensure/remove + download + adoption + locks**

Append to `core/models_store.py` (after `disk_usage`):

```python
import contextlib
import fcntl
import shutil
import time

_PROCESS_LOCK = threading.Lock()


def ensure(model_id: str, progress_cb=None) -> Path:
    """Guarantee a local copy of the model and return its directory path."""
    return _ensure_installed(model_id, progress_cb, track=False)


def install(model_id: str, progress_cb=None) -> Path:
    """Like ensure(), but also records installing/error state for list_installed()."""
    def _cb(current: int, total: int) -> None:
        ratio = (current / total) if total else 0.0
        with _INSTALLS_LOCK:
            if model_id in _INSTALLS:
                _INSTALLS[model_id]["progress"] = ratio
        if progress_cb is not None:
            progress_cb(current, total)

    return _ensure_installed(model_id, _cb, track=True)


def _ensure_installed(model_id: str, progress_cb, track: bool) -> Path:
    get_spec(model_id)  # validate the id before doing anything
    with _PROCESS_LOCK, _file_lock():
        dest = model_dir(model_id)
        state = _check_dir(model_id)["status"]
        if state == STATUS_INSTALLED:
            return dest
        if state == STATUS_VERSION_MISMATCH:
            shutil.rmtree(dest, ignore_errors=True)
        if track:
            with _INSTALLS_LOCK:
                _INSTALLS[model_id] = {"state": STATUS_INSTALLING, "progress": 0.0, "error": None}
        try:
            _download_if_needed(model_id, progress_cb)
            _write_marker(model_id, get_spec(model_id).revision)
            installed = _dir_size(dest)
            if not _size_ok(installed, get_spec(model_id).size_bytes):
                raise VideoSummaryError(
                    f"模型 {model_id} 下载后校验失败：实际 {installed} 字节，预期约 "
                    f"{get_spec(model_id).size_bytes} 字节。请重试 `vidsight models install {model_id}`。"
                )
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
            time.sleep(0.5)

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
def _file_lock():
    lock_path = models_dir() / ".lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def remove(model_id: str) -> None:
    get_spec(model_id)  # validate the id before doing anything
    with _INSTALLS_LOCK:
        _INSTALLS.pop(model_id, None)
    shutil.rmtree(model_dir(model_id), ignore_errors=True)
```

Then update `core/__init__.py` — add the store API to both the import block and `__all__`:

```python
from core.models_store import (
    disk_usage,
    ensure,
    install,
    list_installed,
    load_manifest,
    models_dir,
    remove,
    resolve_funasr_model_id,
    resolve_whisper_model_id,
    verify,
)
```

and in `__all__` (after the `# asr` section):

```python
    # model store
    "disk_usage",
    "ensure",
    "install",
    "list_installed",
    "load_manifest",
    "models_dir",
    "remove",
    "resolve_funasr_model_id",
    "resolve_whisper_model_id",
    "verify",
```

- [x] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_models_store.py -v`
Expected: all pass.

- [x] **Step 5: Lint + commit**

```bash
uv run ruff check core/models_store.py core/__init__.py
git add core/models_store.py core/__init__.py tests/test_models_store.py
git commit -m "feat(models): install/ensure/remove with download, HF-cache adoption, locks"
```

---

### Task 4: `core/asr.py` — hand frameworks a local path

**Files:**
- Modify: `core/asr.py`
- Modify: `tests/test_asr.py`

**Interfaces:**
- Consumes: `models_store.ensure` (Task 3), `resolve_whisper_model_id` / `resolve_funasr_model_id` / `funasr_cache_dir` (Task 1/2).
- Produces: `get_whisper_model(model: str, progress_callback=None) -> Any` — now downloads via the store and passes a local path to `WhisperModel`. `transcribe_with_funasr(...)` now passes the store's local path into the worker; the worker subprocess env gains `MODELSCOPE_CACHE`.

- [x] **Step 1: Write the failing test**

Append to `tests/test_asr.py`:

```python
class TestGetWhisperModelStorePath:
    def setup_method(self):
        _WHISPER_MODELS.clear()

    def test_first_call_resolves_manifest_id_and_passes_path(self):
        fake_path = Path("/tmp/fake/whisper-base")
        with (
            patch("core.asr.resolve_whisper_model_id", return_value="whisper-base") as mock_resolve,
            patch("core.asr._ensure_model", return_value=fake_path) as mock_ensure,
            patch("faster_whisper.WhisperModel") as MockWhisperModel,
        ):
            mock_instance = MagicMock()
            MockWhisperModel.return_value = mock_instance
            result = get_whisper_model("base")

        assert result is mock_instance
        mock_resolve.assert_called_once_with("base")
        mock_ensure.assert_called_once_with("whisper-base", progress_cb=None)
        MockWhisperModel.assert_called_once_with(str(fake_path), device="cpu", compute_type="int8")

    def test_second_call_returns_cached(self):
        fake_path = Path("/tmp/fake/whisper-base")
        with (
            patch("core.asr.resolve_whisper_model_id", return_value="whisper-base"),
            patch("core.asr._ensure_model", return_value=fake_path),
            patch("faster_whisper.WhisperModel") as MockWhisperModel,
        ):
            MockWhisperModel.return_value = MagicMock()
            r1 = get_whisper_model("base")
            r2 = get_whisper_model("base")

        assert r1 is r2
        assert MockWhisperModel.call_count == 1

    def test_respects_device_env(self, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cuda")
        fake_path = Path("/tmp/fake/whisper-large")
        with (
            patch("core.asr.resolve_whisper_model_id", return_value="whisper-large"),
            patch("core.asr._ensure_model", return_value=fake_path),
            patch("faster_whisper.WhisperModel") as MockWhisperModel,
        ):
            MockWhisperModel.return_value = MagicMock()
            get_whisper_model("large")
        MockWhisperModel.assert_called_once_with(str(fake_path), device="cuda", compute_type="int8")

    def test_download_progress_forwarded_on_first_load(self):
        fake_path = Path("/tmp/fake/whisper-base")
        cb = MagicMock()
        with (
            patch("core.asr.resolve_whisper_model_id", return_value="whisper-base"),
            patch("core.asr._ensure_model", return_value=fake_path) as mock_ensure,
            patch("faster_whisper.WhisperModel") as MockWhisperModel,
        ):
            MockWhisperModel.return_value = MagicMock()
            get_whisper_model("base", progress_callback=cb)
        mock_ensure.assert_called_once_with("whisper-base", progress_cb=cb)


class TestTranscribeWithFunasrStorePath:
    def test_worker_receives_local_path(self, tmp_path):
        audio_path = tmp_path / "a.mp3"
        audio_path.touch()
        fake_worker = MagicMock()
        fake_worker.transcribe.return_value = [{"start": 0.0, "end": 1.0, "text": "你好"}]
        with (
            patch("core.asr._get_funasr_worker", return_value=fake_worker),
            patch("core.asr.resolve_funasr_model", return_value="paraformer-zh"),
            patch("core.asr.resolve_funasr_model_id", return_value="funasr-paraformer-zh") as mock_resolve,
            patch("core.asr._ensure_model", return_value=Path("/store/funasr-paraformer-zh")) as mock_ensure,
        ):
            lines = transcribe_with_funasr(audio_path, tmp_path, "zh", model="paraformer-zh")
        assert lines == [SubtitleLine(start=0.0, end=1.0, text="你好")]
        mock_resolve.assert_called_once_with("paraformer-zh")
        mock_ensure.assert_called_once_with("funasr-paraformer-zh", progress_cb=None)
        fake_worker.transcribe.assert_called_once_with(audio_path, "/store/funasr-paraformer-zh")

    def test_funasr_worker_env_sets_modelscope_cache(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        cache = models_store.funasr_cache_dir()
        with patch("core.asr.subprocess.Popen") as MockPopen:
            proc = MagicMock()
            proc.poll.return_value = None
            proc.stderr = None
            proc.stdout = None
            proc.stdin = None
            MockPopen.return_value = proc
            worker = _FunASRWorker(python="python3")
            worker._ensure_alive()
        env = MockPopen.call_args.kwargs["env"]
        assert env["MODELSCOPE_CACHE"] == str(cache)


def test_transcribe_audio_forwards_progress_to_get_whisper_model(tmp_path):
    audio_path = tmp_path / "a.mp3"
    audio_path.touch()
    mock_whisper = MagicMock()
    mock_whisper.transcribe.return_value = ([], None)
    cb = MagicMock()
    with patch("core.asr.get_whisper_model", return_value=mock_whisper) as mock_get:
        transcribe_audio(audio_path, tmp_path, "base", "en", cb)
    mock_get.assert_called_once_with("base", cb)
```

Add imports to the top of `tests/test_asr.py`:

```python
from core.asr import (
    _WHISPER_MODELS,
    _FunASRWorker,
    get_whisper_model,
    transcribe_with_funasr,
    ...
)
```

(keep the existing import list, just add `_FunASRWorker` and `transcribe_with_funasr`) and `from core import models_store`.

- [x] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_asr.py -v`
Expected: `TestGetWhisperModelStorePath` FAILs (old signature / `ModuleNotFoundError` on `core.asr._ensure_model`); the existing `TestGetWhisperModel` tests also FAIL because `WhisperModel` is now called with a store path.

- [x] **Step 3: Update the existing `TestGetWhisperModel` tests**

Replace the body of the six tests that assert the `WhisperModel` call args so they patch the store instead. Replace `tests/test_asr.py` from `class TestGetWhisperModel:` through `test_cache_hit_keeps_model_resident` with:

```python
class TestGetWhisperModel:
    def setup_method(self):
        _WHISPER_MODELS.clear()

    def _patch_store(self, model_id="whisper-base", path="/tmp/fake/whisper-base"):
        return (
            patch("core.asr.resolve_whisper_model_id", return_value=model_id),
            patch("core.asr._ensure_model", return_value=Path(path)),
        )

    def test_import_error_raises_video_summary_error(self):
        original_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if name == "faster_whisper":
                raise ImportError("No module named faster_whisper")
            return original_import(name, *args, **kwargs)

        with patch.object(builtins, "__import__", mock_import):
            with pytest.raises(VideoSummaryError, match="缺少 Python 包"):
                get_whisper_model("base")

    def test_first_call_creates_model(self):
        with self._patch_store():
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                mock_instance = MagicMock()
                MockWhisperModel.return_value = mock_instance
                result = get_whisper_model("base")

        assert result is mock_instance
        MockWhisperModel.assert_called_once_with("/tmp/fake/whisper-base", device="cpu", compute_type="int8")

    def test_second_call_returns_cached(self):
        with self._patch_store():
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                mock_instance = MagicMock()
                MockWhisperModel.return_value = mock_instance

                result1 = get_whisper_model("base")
                result2 = get_whisper_model("base")

        assert result1 is result2
        assert MockWhisperModel.call_count == 1

    def test_different_models_not_cached_together(self):
        patches1 = self._patch_store("whisper-base", "/tmp/fake/whisper-base")
        patches2 = self._patch_store("whisper-small", "/tmp/fake/whisper-small")
        with patches1[0], patches1[1]:
            with patches2[0], patches2[1]:
                with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                    mock_base = MagicMock()
                    mock_small = MagicMock()
                    MockWhisperModel.side_effect = [mock_base, mock_small]

                    r1 = get_whisper_model("base")
                    r2 = get_whisper_model("small")

        assert r1 is mock_base
        assert r2 is mock_small
        assert MockWhisperModel.call_count == 2

    def test_respects_device_env(self, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cuda")
        with self._patch_store("whisper-large", "/tmp/fake/whisper-large"):
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                mock_instance = MagicMock()
                MockWhisperModel.return_value = mock_instance
                get_whisper_model("large")

        MockWhisperModel.assert_called_once_with("/tmp/fake/whisper-large", device="cuda", compute_type="int8")

    def test_respects_compute_type_env(self, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_ASR_COMPUTE_TYPE", "float16")
        with self._patch_store():
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                mock_instance = MagicMock()
                MockWhisperModel.return_value = mock_instance
                get_whisper_model("base")

        MockWhisperModel.assert_called_once_with("/tmp/fake/whisper-base", device="cpu", compute_type="float16")

    def test_cache_key_includes_device(self, monkeypatch):
        with self._patch_store():
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                mock_cpu = MagicMock()
                mock_cuda = MagicMock()
                MockWhisperModel.side_effect = [mock_cpu, mock_cuda]

                monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cpu")
                r1 = get_whisper_model("base")
                monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cuda")
                r2 = get_whisper_model("base")

        assert r1 is mock_cpu
        assert r2 is mock_cuda
        assert MockWhisperModel.call_count == 2

    def test_lock_held_during_model_creation(self):
        mock_lock = MagicMock()
        mock_lock.__enter__ = MagicMock(return_value=mock_lock)
        mock_lock.__exit__ = MagicMock(return_value=None)
        with self._patch_store():
            with patch("core.asr._WHISPER_MODELS_LOCK", mock_lock):
                with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                    MockWhisperModel.return_value = MagicMock()
                    get_whisper_model("base")

        mock_lock.__enter__.assert_called_once()
        mock_lock.__exit__.assert_called_once()

    def test_lru_eviction_bounds_cache_size(self):
        store_patches = [self._patch_store(f"whisper-{m}", f"/tmp/fake/{m}") for m in ("base", "small", "medium", "base")]
        for a, b in store_patches:
            a.start()
            b.start()
        try:
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                instances = [MagicMock() for _ in range(4)]
                MockWhisperModel.side_effect = instances

                get_whisper_model("base")
                get_whisper_model("small")
                get_whisper_model("medium")  # overflows cap, evicts oldest ("base")
                get_whisper_model("base")  # evicted -> must reload
        finally:
            for a, b in store_patches:
                a.stop()
                b.stop()

        assert MockWhisperModel.call_count == 4
        assert len(_WHISPER_MODELS) <= 2

    def test_cache_hit_keeps_model_resident(self):
        store_patches = [self._patch_store(f"whisper-{m}", f"/tmp/fake/{m}") for m in ("base", "base", "small")]
        for a, b in store_patches:
            a.start()
            b.start()
        try:
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                MockWhisperModel.return_value = MagicMock()

                get_whisper_model("base")
                get_whisper_model("base")  # hit, no new load
                get_whisper_model("small")  # second distinct model, still within cap
        finally:
            for a, b in store_patches:
                a.stop()
                b.stop()

        assert MockWhisperModel.call_count == 2
        assert len(_WHISPER_MODELS) == 2
```

- [x] **Step 4: Implement `core/asr.py` changes**

At the top of `core/asr.py`, after `from core.net import download_audio`, add:

```python
from core.models_store import (
    ensure as _ensure_model,
    funasr_cache_dir,
    resolve_funasr_model_id,
    resolve_whisper_model_id,
)
```

Replace `get_whisper_model`:

```python
def get_whisper_model(model: str, progress_callback=None) -> Any:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise VideoSummaryError(
            "缺少 Python 包 `faster-whisper`。\n安装参考:\n  ./install_local_deps.sh\n或手动执行: uv sync"
        ) from exc
    device = os.environ.get("VIDSIGHT_ASR_DEVICE", "cpu")
    compute_type = os.environ.get("VIDSIGHT_ASR_COMPUTE_TYPE", "int8")
    key = (model, device, compute_type)
    with _WHISPER_MODELS_LOCK:
        whisper = _WHISPER_MODELS.get(key)
        if whisper is not None:
            _WHISPER_MODELS.pop(key)
            _WHISPER_MODELS[key] = whisper
            return whisper
        model_path = _ensure_model(
            resolve_whisper_model_id(model),
            progress_cb=progress_callback,
        )
        new_whisper = WhisperModel(str(model_path), device=device, compute_type=compute_type)
        _WHISPER_MODELS[key] = new_whisper
        if len(_WHISPER_MODELS) > _MAX_CACHED_WHISPER_MODELS:
            oldest_key = next(iter(_WHISPER_MODELS))
            del _WHISPER_MODELS[oldest_key]
        return new_whisper
```

In `transcribe_audio`, change the whisper call to forward progress:

```python
    whisper = get_whisper_model(model, progress_callback)
```

Replace `transcribe_with_funasr`:

```python
def transcribe_with_funasr(
    audio_path: Path,
    work_dir: Path,
    language: str,
    progress_callback=None,
    model: str = "paraformer-zh",
) -> list[SubtitleLine]:
    worker = _get_funasr_worker()
    model_id = resolve_funasr_model(model)
    manifest_id = resolve_funasr_model_id(model_id)
    model_path = _ensure_model(manifest_id, progress_cb=progress_callback)
    try:
        payload = worker.transcribe(audio_path, str(model_path))
    except VideoSummaryError:
        raise
    except Exception as exc:
        raise VideoSummaryError(f"FunASR 转写失败: {exc}") from exc
    lines = [
        SubtitleLine(start=item["start"], end=item["end"], text=item["text"])
        for item in payload
        if item.get("text")
    ]
    transcript = "\n".join(item["text"] for item in payload)
    transcript_path = work_dir / f"{audio_path.stem}.txt"
    transcript_path.write_text(transcript, encoding="utf-8")
    return lines
```

In `_FunASRWorker._ensure_alive`, set `MODELSCOPE_CACHE` on the subprocess env. Change the `subprocess.Popen(...)` call to add the `env` keyword:

```python
                self._proc = subprocess.Popen(
                    [self._python, "-c", script],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    env=dict(os.environ, MODELSCOPE_CACHE=str(funasr_cache_dir())),
                )
```

- [x] **Step 5: Run the tests**

Run: `uv run pytest tests/test_asr.py -v`
Expected: all pass (both the rewritten `TestGetWhisperModel` and the new store-path tests).

- [x] **Step 6: Run the full suite + lint**

```bash
uv run pytest -q
uv run ruff check core/asr.py
```

Expected: full suite green (other modules patch `core.asr.get_whisper_model` / `web.analysis.transcribe_audio`, so they are unaffected).

- [x] **Step 7: Commit**

```bash
git add core/asr.py tests/test_asr.py
git commit -m "feat(asr): transcribe via project model store (local paths, no framework cache)"
```

---

### Task 5: CLI — `vidsight models list/install/remove/verify`

**Files:**
- Create: `cli/models.py`
- Modify: `cli/__main__.py`
- Modify: `tests/test_cli.py`
- Create: `tests/test_cli_models.py`

**Interfaces:**
- Consumes: `models_store.list_installed`, `models_store.install`, `models_store.remove`, `models_store.verify`, `models_store.load_manifest`, `models_store.models_dir` (Tasks 1–3).
- Produces: `cli.models.main(argv: list[str] | None = None) -> int`; `cli/__main__.py` dispatches `models` to it.

- [x] **Step 1: Write the failing test**

Create `tests/test_cli_models.py`:

```python
from unittest.mock import patch

from cli.models import main
from core.models import VideoSummaryError


class TestCliModels:
    def test_help(self, capsys):
        assert main(["--help"]) == 0
        assert "models" in capsys.readouterr().out

    def test_unknown_subcommand_returns_2(self, capsys):
        assert main(["bogus"]) == 2
        assert "未知子命令" in capsys.readouterr().err

    def test_list_prints_rows_and_status(self, capsys):
        rows = [
            {
                "id": "whisper-base", "backend": "faster-whisper", "source": "s", "revision": "r",
                "expected_bytes": 100, "installed_bytes": 100,
                "status": "installed", "progress": None, "error": None,
            },
        ]
        with patch("core.models_store.list_installed", return_value=rows) as mock_list:
            assert main(["list"]) == 0
        mock_list.assert_called_once()
        out = capsys.readouterr().out
        assert "whisper-base" in out
        assert "已安装" in out

    def test_install_all(self):
        manifest = {"whisper-base": object(), "whisper-tiny": object()}
        with (
            patch("core.models_store.load_manifest", return_value=manifest),
            patch("core.models_store.install") as mock_install,
        ):
            assert main(["install", "--all"]) == 0
        assert mock_install.call_count == 2

    def test_install_multiple_ids(self):
        with patch("core.models_store.install") as mock_install:
            assert main(["install", "whisper-base", "whisper-tiny"]) == 0
        assert mock_install.call_count == 2

    def test_install_no_args_returns_2(self, capsys):
        assert main(["install"]) == 2
        assert "usage" in capsys.readouterr().out

    def test_install_failure_returns_1(self, capsys):
        with patch("core.models_store.install", side_effect=VideoSummaryError("下载失败")):
            assert main(["install", "whisper-base"]) == 1
        assert "下载失败" in capsys.readouterr().err

    def test_remove(self):
        with patch("core.models_store.remove") as mock_remove:
            assert main(["remove", "whisper-base"]) == 0
        mock_remove.assert_called_once_with("whisper-base")

    def test_remove_failure_returns_1(self, capsys):
        with patch("core.models_store.remove", side_effect=VideoSummaryError("未知的 ASR 模型")):
            assert main(["remove", "nope"]) == 1
        assert "未知的 ASR 模型" in capsys.readouterr().err

    def test_verify_ok_returns_0(self):
        rows = [{"id": "whisper-base", "status": "installed", "installed_bytes": 1, "expected_bytes": 1}]
        with patch("core.models_store.verify", return_value=rows):
            assert main(["verify"]) == 0

    def test_verify_flags_corrupt_returns_1(self):
        rows = [{"id": "whisper-base", "status": "corrupt", "installed_bytes": 1, "expected_bytes": 1}]
        with patch("core.models_store.verify", return_value=rows):
            assert main(["verify"]) == 1
```

And append to `tests/test_cli.py`:

```python
    def test_models_dispatches(self):
        with patch("cli.__main__.models_main", return_value=0) as mock:
            assert main(["models", "list"]) == 0
            mock.assert_called_once_with(["list"])
```

- [x] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_cli_models.py tests/test_cli.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'cli.models'`.

- [x] **Step 3: Implement `cli/models.py`**

```python
from __future__ import annotations

import argparse
import sys

from core import models_store
from core.models import VideoSummaryError

STATUS_LABELS = {
    "installed": "已安装",
    "not_installed": "未安装",
    "installing": "安装中",
    "corrupt": "已损坏",
    "version_mismatch": "版本不符",
    "error": "安装失败",
}

HELP = """\
usage: vidsight models <command> [options]

Commands:
  list                 列出所有模型及其状态
  install <id...|--all> 安装模型（实时字节进度）
  remove <id>          删除模型
  verify [id]          对照清单校验模型完整性

Examples:
  vidsight models list
  vidsight models install whisper-base
  vidsight models install --all
  vidsight models remove whisper-base
  vidsight models verify
"""


def _fmt_bytes(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(n)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def _print_progress(current: int, total: int) -> None:
    pct = (current / total * 100) if total else 0.0
    sys.stdout.write(f"\r  下载中... {pct:5.1f}% ({_fmt_bytes(current)} / {_fmt_bytes(total)})")
    sys.stdout.flush()


def cmd_list(argv: list[str]) -> int:
    rows = models_store.list_installed()
    print(f"{'模型':<28} {'后端':<15} {'状态':<10} 已装大小")
    total = 0
    for r in rows:
        total += r["installed_bytes"]
        error = f"  {r['error']}" if r.get("error") else ""
        print(
            f"{r['id']:<28} {r['backend']:<15} "
            f"{STATUS_LABELS.get(r['status'], r['status']):<10} "
            f"{_fmt_bytes(r['installed_bytes'])}{error}"
        )
    print(f"\n合计: {_fmt_bytes(total)}   模型目录: {models_store.models_dir()}")
    return 0


def cmd_install(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="vidsight models install")
    parser.add_argument("ids", nargs="*", help="要安装的模型 id")
    parser.add_argument("--all", action="store_true", help="安装清单中的所有模型")
    args = parser.parse_args(argv)
    if args.all:
        ids = list(models_store.load_manifest())
    elif args.ids:
        ids = args.ids
    else:
        parser.print_help()
        return 2
    ok = True
    for model_id in ids:
        print(f"安装 {model_id} ...")
        try:
            models_store.install(model_id, _print_progress)
            sys.stdout.write("\n")
            print(f"完成: {model_id}")
        except VideoSummaryError as exc:
            sys.stdout.write("\n")
            print(f"错误: {exc}", file=sys.stderr)
            ok = False
    return 0 if ok else 1


def cmd_remove(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="vidsight models remove")
    parser.add_argument("model_id", help="要删除的模型 id")
    args = parser.parse_args(argv)
    try:
        models_store.remove(args.model_id)
    except VideoSummaryError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    print(f"已删除: {args.model_id}")
    return 0


def cmd_verify(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="vidsight models verify")
    parser.add_argument("model_id", nargs="?", help="只校验指定的模型")
    args = parser.parse_args(argv)
    try:
        rows = models_store.verify(args.model_id)
    except VideoSummaryError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    bad = 0
    for r in rows:
        label = STATUS_LABELS.get(r["status"], r["status"])
        print(f"{r['id']:<28} {label:<10} {_fmt_bytes(r['installed_bytes'])}")
        if r["status"] not in ("installed", "not_installed"):
            bad += 1
    return 0 if bad == 0 else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help", "help"}:
        print(HELP, end="")
        return 0
    command = args.pop(0)
    if command == "list":
        return cmd_list(args)
    if command == "install":
        return cmd_install(args)
    if command == "remove":
        return cmd_remove(args)
    if command == "verify":
        return cmd_verify(args)
    print(f"错误: 未知子命令 {command!r}", file=sys.stderr)
    print("运行 `vidsight models --help` 查看可用命令。", file=sys.stderr)
    return 2
```

- [x] **Step 4: Wire dispatch in `cli/__main__.py`**

Replace the imports block:

```python
from cli.download import main as download_main
from cli.models import main as models_main
from cli.summarize import main as summarize_main
```

Add to `main()` before the unknown-command branch:

```python
    if command == "models":
        return models_main(args)
```

Update `HELP`:

```python
HELP = """\
usage: vidsight <command> [options]

Commands:
  summarize    Summarize a supported video link or transcript
  download     Download a supported video link
  models       Manage the local ASR model store (list/install/remove/verify)

Examples:
  vidsight summarize 'https://www.bilibili.com/video/BV...'
  vidsight summarize --transcript-file transcript.txt
  vidsight download 'https://www.bilibili.com/video/BV...' -o downloads
  vidsight models list
  vidsight models install --all
"""
```

- [x] **Step 5: Run the tests**

Run: `uv run pytest tests/test_cli_models.py tests/test_cli.py -v`
Expected: all pass.

- [x] **Step 6: Lint + commit**

```bash
uv run ruff check cli/models.py cli/__main__.py
git add cli/models.py cli/__main__.py tests/test_cli_models.py tests/test_cli.py
git commit -m "feat(cli): vidsight models list/install/remove/verify"
```

---

### Task 6: Web API — `GET/POST /api/models`

**Files:**
- Modify: `web/schemas.py`
- Modify: `web/app.py`
- Create: `tests/test_web_models.py`

**Interfaces:**
- Consumes: `models_store.get_spec`, `models_store.list_installed`, `models_store.disk_usage`, `models_store.models_dir`, `models_store.install`, `models_store.remove` (Tasks 1–3); `run_in_threadpool` and `BackgroundTasks` (already used in `web/app.py`).
- Produces: `GET /api/models` → `{"models": [...], "total_bytes": int, "models_dir": str}`; `POST /api/models/install` `{model_id}` → `{"status": "started", "model_id"}` (validates id, then installs in a background task, error surfaces in the next `GET`); `POST /api/models/remove` `{model_id}` → `{"status": "ok", "model_id"}`. These are what Task 7's frontend calls.

- [x] **Step 1: Write the failing test**

Create `tests/test_web_models.py`:

```python
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from web.app import app


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


def _row(model_id="whisper-base", status="not_installed"):
    return {
        "id": model_id, "backend": "faster-whisper", "source": "s", "revision": "r",
        "expected_bytes": 10, "installed_bytes": 0, "status": status,
        "progress": None, "error": None,
    }


@pytest.mark.anyio
async def test_get_models_lists_store(client):
    rows = [_row()]
    with (
        patch("core.models_store.list_installed", return_value=rows) as mock_list,
        patch("core.models_store.disk_usage", return_value=42),
        patch("core.models_store.models_dir", return_value=Path("/tmp/models")),
    ):
        resp = await client.get("/api/models")
    assert resp.status_code == 200
    body = resp.json()
    assert body["models"] == rows
    assert body["total_bytes"] == 42
    assert body["models_dir"] == "/tmp/models"
    mock_list.assert_called_once()


@pytest.mark.anyio
async def test_install_model_returns_started(client):
    with (
        patch("core.models_store.get_spec") as mock_spec,
        patch("core.models_store.install") as mock_install,
    ):
        mock_spec.return_value = "spec"
        resp = await client.post("/api/models/install", json={"model_id": "whisper-base"})
    assert resp.status_code == 200
    assert resp.json() == {"status": "started", "model_id": "whisper-base"}
    mock_spec.assert_called_once_with("whisper-base")
    mock_install.assert_called_once_with("whisper-base")


@pytest.mark.anyio
async def test_install_unknown_model_400(client):
    with patch("core.models_store.get_spec", side_effect=__import__("core").models.VideoSummaryError("未知的 ASR 模型")):
        resp = await client.post("/api/models/install", json={"model_id": "nope"})
    assert resp.status_code == 400
    assert "未知的 ASR 模型" in resp.json()["detail"]


@pytest.mark.anyio
async def test_remove_model(client):
    with patch("core.models_store.remove") as mock_remove:
        resp = await client.post("/api/models/remove", json={"model_id": "whisper-base"})
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "model_id": "whisper-base"}
    mock_remove.assert_called_once_with("whisper-base")


@pytest.mark.anyio
async def test_remove_unknown_model_400(client):
    with patch("core.models_store.remove", side_effect=__import__("core").models.VideoSummaryError("未知的 ASR 模型")):
        resp = await client.post("/api/models/remove", json={"model_id": "nope"})
    assert resp.status_code == 400
    assert "未知的 ASR 模型" in resp.json()["detail"]
```

- [x] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_web_models.py -v`
Expected: FAIL — routes 404 (`No route matches those names` / assertion failures on 404).

- [x] **Step 3: Add request schemas to `web/schemas.py`**

Append at the end of `web/schemas.py`:

```python
class ModelInstallRequest(BaseModel):
    model_id: str


class ModelRemoveRequest(BaseModel):
    model_id: str
```

- [x] **Step 4: Add routes to `web/app.py`**

Add `models_store` to the `core` import block in `web/app.py`:

```python
from core import (
    SubtitleLine,
    VideoSummaryError,
    models_store,
    transcript_lines_to_text,
)
```

Add `ModelInstallRequest`, `ModelRemoveRequest` to the `web.schemas` import block.

Insert the three routes right after the `@app.post("/api/models/list")` handler (after line ~512):

```python
@app.get("/api/models")
async def get_store_models():
    models = await run_in_threadpool(models_store.list_installed)
    total = await run_in_threadpool(models_store.disk_usage)
    return {
        "models": models,
        "total_bytes": total,
        "models_dir": str(models_store.models_dir()),
    }


@app.post("/api/models/install")
async def install_store_model(request: ModelInstallRequest, background_tasks: BackgroundTasks):
    try:
        models_store.get_spec(request.model_id)
    except VideoSummaryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    background_tasks.add_task(models_store.install, request.model_id)
    return {"status": "started", "model_id": request.model_id}


@app.post("/api/models/remove")
async def remove_store_model(request: ModelRemoveRequest):
    try:
        await run_in_threadpool(models_store.remove, request.model_id)
    except VideoSummaryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"status": "ok", "model_id": request.model_id}
```

- [x] **Step 5: Run the test**

Run: `uv run pytest tests/test_web_models.py -v`
Expected: all pass.

- [x] **Step 6: Lint + commit**

```bash
uv run ruff check web/app.py web/schemas.py
git add web/app.py web/schemas.py tests/test_web_models.py
git commit -m "feat(web): /api/models list/install/remove for the ASR model store"
```

---

### Task 7: Frontend — `api.js` helpers + SettingsPanel「模型管理」section

**Files:**
- Modify: `frontend/src/lib/api.js`
- Modify: `frontend/src/components/SettingsPanel.vue`
- Modify: `frontend/src/lib/__tests__/api.spec.js`
- Modify: `frontend/src/components/__tests__/SettingsPanel.spec.js`

**Interfaces:**
- Consumes: `GET/POST /api/models` routes (Task 6).
- Produces: `listStoreModels()`, `installStoreModel(modelId)`, `removeStoreModel(modelId)` in `frontend/src/lib/api.js`; a `#sec-models` card in SettingsPanel listing every manifest model with a status badge, installed size, and 安装/删除 buttons, polling `GET /api/models` every 2 s while any install is running.

- [x] **Step 1: Write the failing tests**

In `frontend/src/lib/__tests__/api.spec.js`, add the three helpers to the import list and append a describe block:

```js
  listStoreModels, installStoreModel, removeStoreModel,
```

```js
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
```

In `frontend/src/components/__tests__/SettingsPanel.spec.js`:

1. Extend the `vi.mock("../../lib/api.js", ...)` factory to add `listStoreModels`, `installStoreModel`, `removeStoreModel` as `vi.fn()`.
2. Add them to the `import { ... } from "../../lib/api.js";` list.
3. In the main `beforeEach`, add `listStoreModels.mockResolvedValue({ models: [], total_bytes: 0, models_dir: "" });`.
4. Change the "渲染 6 个分组卡片和对应锚点" test to 7 anchors and add `expect(wrapper.find("#sec-models").exists()).toBe(true);`.
5. Append a new describe block:

```js
describe("SettingsPanel 模型管理", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    getProviders.mockReturnValue([MOCK_PROVIDER]);
    getActiveProvider.mockReturnValue(MOCK_PROVIDER);
    listStoreModels.mockResolvedValue({ models: [], total_bytes: 0, models_dir: "" });
  });

  it("渲染模型状态徽标", async () => {
    listStoreModels.mockResolvedValue({
      models: [
        { id: "whisper-base", backend: "faster-whisper", status: "installed", installed_bytes: 100, progress: null, error: null },
        { id: "whisper-tiny", backend: "faster-whisper", status: "not_installed", installed_bytes: 0, progress: null, error: null },
      ],
      total_bytes: 100,
      models_dir: "/tmp/models",
    });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    expect(wrapper.find("#sec-models").exists()).toBe(true);
    expect(wrapper.text()).toContain("whisper-base");
    expect(wrapper.text()).toContain("已安装");
    expect(wrapper.text()).toContain("未安装");
  });

  it("安装中显示进度百分比", async () => {
    listStoreModels.mockResolvedValue({
      models: [{ id: "whisper-base", backend: "faster-whisper", status: "installing", installed_bytes: 50, progress: 0.42, error: null }],
      total_bytes: 50,
      models_dir: "/tmp/models",
    });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    expect(wrapper.text()).toContain("42%");
  });

  it("安装按钮触发 installStoreModel 并刷新列表", async () => {
    listStoreModels.mockResolvedValue({
      models: [{ id: "whisper-tiny", backend: "faster-whisper", status: "not_installed", installed_bytes: 0, progress: null, error: null }],
      total_bytes: 0,
      models_dir: "/tmp/models",
    });
    installStoreModel.mockResolvedValue({ status: "started" });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    listStoreModels.mockClear();
    const btn = wrapper.findAll("button").find((b) => b.text() === "安装");
    expect(btn).toBeDefined();
    await btn.trigger("click");
    await flushPromises();
    expect(installStoreModel).toHaveBeenCalledWith("whisper-tiny");
    expect(listStoreModels).toHaveBeenCalled();
  });

  it("删除按钮触发 removeStoreModel", async () => {
    listStoreModels.mockResolvedValue({
      models: [{ id: "whisper-base", backend: "faster-whisper", status: "installed", installed_bytes: 100, progress: null, error: null }],
      total_bytes: 100,
      models_dir: "/tmp/models",
    });
    removeStoreModel.mockResolvedValue({ status: "ok" });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const btn = wrapper.findAll("button").find((b) => b.text() === "删除");
    expect(btn).toBeDefined();
    await btn.trigger("click");
    await flushPromises();
    expect(removeStoreModel).toHaveBeenCalledWith("whisper-base");
  });

  it("删除按钮使用 --err token", async () => {
    listStoreModels.mockResolvedValue({
      models: [{ id: "whisper-base", backend: "faster-whisper", status: "installed", installed_bytes: 100, progress: null, error: null }],
      total_bytes: 100,
      models_dir: "/tmp/models",
    });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const delBtn = wrapper.findAll("button").find((b) => b.text() === "删除");
    expect(delBtn.attributes("style")).toContain("var(--err)");
  });
});
```

- [x] **Step 2: Run tests to verify they fail**

Run: `npm test`
Expected: FAIL — `listStoreModels is not a function` / no `#sec-models` in SettingsPanel.

- [x] **Step 3: Add the api.js helpers**

Append to `frontend/src/lib/api.js`:

```js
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
```

- [x] **Step 4: Add the「模型管理」section to `SettingsPanel.vue`**

Script changes:

1. Extend the api.js import on line 6:
```js
import { listAvailableModels, listStoreModels, installStoreModel, removeStoreModel, getProviders, getActiveProvider, setActiveProvider, saveProvider, deleteProvider, PROVIDER_FIELDS, DEFAULT_CONFIG, getConfigBool } from "../lib/api.js";
```
2. Add the section to `SECTIONS` (right after the ASR entry):
```js
  { id: "sec-models", label: "模型管理" },
```
3. Add state + functions after `const KNOWN_LOCAL_ASR_MODELS = new Set(...)` (near line 119):

```js
const MODEL_STATUS_LABELS = {
  installed: "已安装",
  not_installed: "未安装",
  installing: "安装中",
  corrupt: "已损坏",
  version_mismatch: "版本不符",
  error: "安装失败",
};

const storeModels = ref([]);
const storeTotalBytes = ref(0);
const storeDir = ref("");
let storePollTimer = null;

function fmtBytes(n) {
  if (!Number.isFinite(n) || n <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
  return `${v.toFixed(1)} ${units[i]}`;
}

function modelStatusColor(status) {
  if (status === "installed") return "var(--ok)";
  if (status === "corrupt" || status === "error") return "var(--err)";
  if (status === "version_mismatch") return "var(--warn)";
  if (status === "installing") return "var(--accent)";
  return "var(--fg-dim)";
}

function anyInstalling() {
  return storeModels.value.some((m) => m.status === "installing");
}

async function fetchStoreModels() {
  try {
    const data = await listStoreModels();
    storeModels.value = data.models || [];
    storeTotalBytes.value = data.total_bytes || 0;
    storeDir.value = data.models_dir || "";
  } catch (err) {
    notify("获取模型列表失败: " + (err.message || ""), "error");
  }
}

function startStorePolling() {
  stopStorePolling();
  storePollTimer = setInterval(fetchStoreModels, 2000);
}

function stopStorePolling() {
  if (storePollTimer) {
    clearInterval(storePollTimer);
    storePollTimer = null;
  }
}

async function onInstallModel(id) {
  try {
    await installStoreModel(id);
    notify("开始安装 " + id, "success");
    await fetchStoreModels();
    if (anyInstalling()) startStorePolling();
  } catch (err) {
    notify(err.message || "安装失败", "error");
  }
}

async function onRemoveModel(id) {
  try {
    await removeStoreModel(id);
    notify("已删除 " + id, "success");
    await fetchStoreModels();
  } catch (err) {
    notify(err.message || "删除失败", "error");
  }
}
```

4. Add the active-watcher (near the existing `watch(() => props.active, ...)` on line 291) and stop polling on unmount:

```js
watch(() => props.active, (v) => {
  if (v) {
    fetchStoreModels();
    if (anyInstalling()) startStorePolling();
  } else {
    stopStorePolling();
  }
});
onBeforeUnmount(() => {
  stopStorePolling();
  window.removeEventListener("beforeunload", onBeforeUnload);
});
```

(`onBeforeUnmount` is already imported at the top of the component; if a second `onBeforeUnmount` block already exists for the `beforeunload` listener, keep it and add only the `stopStorePolling()` call there instead of a new block.)

5. After the existing `onMounted` block (line ~331), add an immediate fetch so the section renders on first open even when the panel mounts inactive:

```js
onMounted(() => {
  if (props.active) {
    fetchStoreModels();
    if (anyInstalling()) startStorePolling();
  }
});
```

Template: insert a new card right after the closing `</div>` of the `sec-asr` card (before the next `vs-card`) and before the save button block:

```html
      <div
        id="sec-models"
        class="vs-card"
        style="padding: 20px; display: flex; flex-direction: column; gap: 14px;"
      >
        <h3 style="font-size: 14px; font-weight: 600;">
          模型管理
        </h3>
        <p style="font-size: 12px; color: var(--fg-dim); margin: 0;">
          本地 ASR 模型存放在 <code style="font-size: 12px;">{{ storeDir || '…' }}</code>。
          首次转写时自动下载，也可在此或命令行 <code style="font-size: 12px;">vidsight models install --all</code> 预先安装。
        </p>
        <div style="display: flex; flex-direction: column; gap: 8px;">
          <div
            v-for="m in storeModels"
            :key="m.id"
            style="display: grid; grid-template-columns: 1fr 120px 110px 150px; align-items: center; gap: 10px; padding: 8px 12px; background: var(--ink-2); border-radius: 8px; font-size: 13px;"
          >
            <span style="color: var(--fg);">{{ m.id }}</span>
            <span style="color: var(--fg-dim);">{{ m.backend }}</span>
            <span style="color: var(--fg-dim);">{{ fmtBytes(m.installed_bytes) }}</span>
            <span style="display: flex; justify-content: flex-end; align-items: center; gap: 8px;">
              <span
                v-if="m.status === 'installing'"
                style="color: var(--accent); font-size: 12px; white-space: nowrap;"
              >
                安装中 {{ Math.round((m.progress || 0) * 100) }}%
              </span>
              <span
                v-else
                :style="{ color: modelStatusColor(m.status) }"
                style="font-size: 12px; white-space: nowrap;"
              >
                {{ MODEL_STATUS_LABELS[m.status] || m.status }}
              </span>
              <button
                v-if="m.status === 'installed'"
                style="padding: 4px 10px; font-size: 12px; border: 1px solid var(--err); color: var(--err); background: transparent; border-radius: 6px; cursor: pointer;"
                @click="onRemoveModel(m.id)"
              >删除</button>
              <button
                v-else-if="m.status !== 'installing'"
                style="padding: 4px 10px; font-size: 12px; border: 1px solid var(--accent); color: var(--accent); background: transparent; border-radius: 6px; cursor: pointer;"
                @click="onInstallModel(m.id)"
              >安装</button>
            </span>
          </div>
        </div>
        <span style="font-size: 12px; color: var(--fg-dim);">合计: {{ fmtBytes(storeTotalBytes) }}</span>
      </div>
```

Note: the design tokens `--ok` / `--warn` may not exist; check `frontend/src/tokens.css`. If they don't exist, use `var(--accent)` for installed and `var(--fg-dim)` for version_mismatch — do NOT invent new tokens.

- [x] **Step 5: Run the tests**

Run: `npm test`
Expected: all pass (including the updated 7-anchor assertion and the new 模型管理 describe).

- [x] **Step 6: Lint, typecheck, build**

```bash
npm run lint
npm run typecheck
npm run build
```

Expected: clean lint, typecheck passes, build succeeds (`vite build` + postbuild). This build populates `web/static/` for the manual check in Task 8.

- [x] **Step 7: Commit**

```bash
git add frontend/src/lib/api.js frontend/src/components/SettingsPanel.vue frontend/src/lib/__tests__/api.spec.js frontend/src/components/__tests__/SettingsPanel.spec.js
git commit -m "feat(web): SettingsPanel 模型管理 section + store api helpers"
```

---

### Task 8: README + end-to-end verification

**Files:**
- Modify: `README.md`

**Interfaces:**
- Consumes: everything from Tasks 1–7.

- [x] **Step 1: Document the model store in `README.md`**

In the `## 配置` section, add two env rows to the table:

```markdown
| `VIDSIGHT_MODELS_DIR` | `models/` | 本地 ASR 模型库目录（可覆盖） |
```

After the CLI code block in `## CLI`, add a subsection:

```markdown
### 模型管理（ASR 模型库）

本地 ASR 模型统一存放在项目 `models/` 目录（可用 `VIDSIGHT_MODELS_DIR` 覆盖），由 `core/models_store.py` 统一管理，faster-whisper 与 funasr 不再各自往 `~/.cache` 下载：

```bash
./vidsight models list               # 查看所有模型状态 / 已装大小
./vidsight models install --all      # 预装全部模型（首次自动下载，含字节进度）
./vidsight models install whisper-base
./vidsight models remove whisper-base
./vidsight models verify             # 对照清单校验完整性
```

- 首次转写命中未安装的模型会自动下载；下载失败会给出明确报错与重试命令。
- `vidsight models install` 会优先从 `~/.cache/huggingface/hub` 直接拷贝已存在的同版本模型（省去重新下载），不删除旧缓存。
- funasr 的 VAD/标点/说话人子模型会落在 `models/funasr/_cache`。
- Web 设置页「模型管理」也可查看状态、安装/删除，安装进度实时显示。
```

- [x] **Step 2: Full backend suite + lint**

```bash
uv run pytest -q
uv run ruff check .
```

Expected: all green, no ruff findings.

- [x] **Step 3: Frontend suite + build**

```bash
npm test
npm run build
```

Expected: all vitest pass; build succeeds.

- [x] **Step 4: Live CLI smoke test (uses the existing local HF cache — no network needed)**

```bash
./vidsight models list
./vidsight models install whisper-base
./vidsight models verify
./vidsight models list
```

Expected: `whisper-base` is first `not_installed`, then `install` adopts instantly from `~/.cache/huggingface/hub/models--Systran--faster-whisper-base` (no download), and `list`/`verify` report `已安装`/`installed`.

- [x] **Step 5: Manual Web smoke test**

Start the backend (`./serve` or uvicorn on 8527), open the SettingsPanel「模型管理」section, and confirm the manifest models render, install/remove buttons work, and an in-progress install shows a percentage.

- [x] **Step 6: Commit**

```bash
git add README.md
git commit -m "docs: document ASR model store CLI and env var"
```

---

## Self-Review

**Spec coverage:**
- 模型库 + 清单: Task 1 (`models/manifest.json`, `load_manifest`).
- `.gitignore` 豁免: Task 1.
- 状态不写回 manifest、运行时扫描: Task 2 (`list_installed`, `_check_dir`, marker file).
- `ensure`/`install`/`remove`/`verify`/`list_installed`: Tasks 2–3.
- 并发保护（内存锁 + 文件锁）: Task 3 (`_PROCESS_LOCK` + `_file_lock`).
- 下载中断残留（断点续传 + 大小校验）: Task 3 (`_download_if_needed` falls through to `snapshot_download`, `_size_ok`).
- 转写接入本地路径: Task 4 (`get_whisper_model` / funasr worker + `MODELSCOPE_CACHE`).
- CLI 子命令组: Task 5.
- Web 三接口 + 轮询进度: Tasks 6–7.
- 下载进度/报错可见性: Task 3 progress_cb; CLI 打印 (Task 5); Web 轮询 (Task 7); 解析任务命中未装模型 → `ensure` 自动下载、进度走现有 `asr_progress` 通道 (Task 4 wiring through `transcribe_audio`→`get_whisper_model`→`ensure(progress_cb=...)`).
- 错误处理（可执行下一步、离线缺模型、损坏重下）: Tasks 3–5 (`_download_error_message`, `VideoSummaryError`).
- 迁移/收养: Task 3 (`_adopt_from_hf_cache`), 旧缓存保留.
- 测试: Tasks 1–7; 现有 ASR 测试保持通过 (Task 4 rewrites the call-arg assertions).
- 明确不做: 统一后端调用层（未做）; 删除旧缓存（未做，收养保留）; cloud 后端（未做）。

**Placeholder scan:** every step carries concrete code; the only implementation-time unknowns (ModelScope `master` revisions, funasr repo ids) were resolved during research and pinned in Global Constraints. No TBDs.

**Type consistency:** `list_installed()` dict keys (`id/backend/source/revision/expected_bytes/installed_bytes/status/progress/error`) are produced once (Task 2) and consumed by CLI (Task 5) and Web/frontend (Tasks 6–7) with the same names. `progress_cb(current, total)` signature is consistent from `_download` watcher → `install`/`ensure` → `get_whisper_model(progress_callback)` → `transcribe_audio`. Manifest ids (`whisper-*`/`funasr-*`) are consistent across the manifest, `MANIFEST_IDS`, alias maps, CLI ids, and tests.
