from __future__ import annotations

import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
if str(root) not in sys.path:
    sys.path.insert(0, str(root))

import pytest


@pytest.fixture(autouse=True)
def _isolate_whisper_cache():
    try:
        from core.asr import _WHISPER_MODELS

        _WHISPER_MODELS.clear()
        yield
        _WHISPER_MODELS.clear()
    except Exception:
        yield



@pytest.fixture(autouse=True)
def _isolate_storage_paths(monkeypatch, tmp_path):
    db_file = tmp_path / "isolated_default.db"
    archive_dir = tmp_path / "isolated_archives"
    legacy_dir = tmp_path / "isolated_legacy_archives"
    monkeypatch.setenv("VIDSIGHT_DB_PATH", str(db_file))
    monkeypatch.setenv("VIDSIGHT_ARCHIVE_DIR", str(archive_dir))
    web_app = sys.modules.get("web.app")
    if web_app is not None:
        monkeypatch.setattr(web_app, "DB_PATH", db_file, raising=False)
        monkeypatch.setattr(web_app, "ARCHIVE_DIR", archive_dir, raising=False)
        monkeypatch.setattr(web_app, "LEGACY_ARCHIVE_DIR", legacy_dir, raising=False)
        if hasattr(web_app, "job_manager"):
            monkeypatch.setattr(web_app.job_manager, "_db_path", None, raising=False)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def _isolate_service_credentials(monkeypatch):
    for name in (
        "DEEPSEEK_API_KEY", "DeepSeek-API_KEY", "OPENAI_API_KEY", "ASR_API_KEY",
        "VIDSIGHT_AGENT_TOKEN", "VIDSIGHT_ALLOWED_API_BASES",
    ):
        monkeypatch.delenv(name, raising=False)
