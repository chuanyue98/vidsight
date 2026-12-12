from __future__ import annotations

import sys
from contextlib import ExitStack
from pathlib import Path

root = Path(__file__).resolve().parents[1]
if str(root) not in sys.path:
    sys.path.insert(0, str(root))

import pytest

from web.sandbox import isolated_data

# Nested conftest modules may import web.app even before pytest_configure.
# Start isolation as soon as this parent conftest loads, then register cleanup.
_session_storage = ExitStack()
_session_storage.enter_context(isolated_data())


def pytest_configure(config):
    config.add_cleanup(_session_storage.close)


@pytest.fixture(autouse=True)
def _isolate_whisper_cache():
    from core.asr import _WHISPER_MODELS

    _WHISPER_MODELS.clear()
    try:
        yield
    finally:
        _WHISPER_MODELS.clear()


@pytest.fixture(autouse=True)
def _isolate_storage_paths(monkeypatch, tmp_path):
    test_root = tmp_path / "isolated"
    db_file = test_root / "library.db"
    archive_dir = test_root / "archives"
    legacy_dir = test_root / "legacy_archives"
    # Import while the session defaults still match the temporary root. This
    # also handles tests importing the app for the first time inside a fixture.
    from web import app as web_app

    monkeypatch.setenv("VIDSIGHT_SANDBOX_DIR", str(test_root))
    monkeypatch.setenv("VIDSIGHT_DB_PATH", str(db_file))
    monkeypatch.setenv("VIDSIGHT_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(test_root / "models"))
    monkeypatch.setattr(web_app, "DB_PATH", db_file)
    monkeypatch.setattr(web_app, "ARCHIVE_DIR", archive_dir)
    monkeypatch.setattr(web_app, "LEGACY_ARCHIVE_DIR", legacy_dir)
    monkeypatch.setattr(web_app.job_manager, "_db_path", None)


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
