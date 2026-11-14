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
def _isolate_service_credentials(monkeypatch):
    for name in (
        "DEEPSEEK_API_KEY", "DeepSeek-API_KEY", "OPENAI_API_KEY", "ASR_API_KEY",
        "VIDSIGHT_AGENT_TOKEN", "VIDSIGHT_ALLOWED_API_BASES",
    ):
        monkeypatch.delenv(name, raising=False)
