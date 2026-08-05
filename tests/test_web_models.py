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
