from __future__ import annotations

import json
import os
import sqlite3
import subprocess

import pytest
from unittest.mock import patch

import web.app
from web.app import app, init_db
from platforms.base import ContentInfo, ContentItem
from core import VideoSummaryError
from platforms.extractors import ytdlp


class _FakeCompleted:
    def __init__(self, stdout: str) -> None:
        self.stdout = stdout
        self.stderr = ""


@pytest.fixture
def test_db(tmp_path):
    db_file = tmp_path / "test_library.db"
    with patch("web.app.DB_PATH", db_file):
        init_db()
        yield str(db_file)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(test_db):
    import httpx
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


# ---- extract_playlist unit tests ----

def test_extract_playlist_returns_items(monkeypatch):
    entries = [
        {"title": "Video 1", "url": "https://youtube.com/watch?v=1", "duration": 120,
         "thumbnail": "https://i.ytimg.com/1.jpg", "extractor_key": "Youtube"},
        {"title": "Video 2", "url": "https://youtube.com/watch?v=2", "duration": None,
         "extractor": "youtube"},
        {"url": "https://youtube.com/watch?v=3", "extractor_key": "Youtube"},
    ]
    stdout = "\n".join(json.dumps(e) for e in entries) + "\n"

    monkeypatch.setattr(
        ytdlp.subprocess, "run", lambda command, **kwargs: _FakeCompleted(stdout)
    )

    items = ytdlp.extract_playlist("https://youtube.com/playlist?list=abc")

    assert len(items) == 3
    assert items[0] == {
        "title": "Video 1",
        "url": "https://youtube.com/watch?v=1",
        "duration": 120,
        "thumbnail": "https://i.ytimg.com/1.jpg",
        "platform": "Youtube",
    }
    assert items[1]["title"] == "Video 2"
    assert items[1]["duration"] is None
    assert items[1]["thumbnail"] is None
    assert items[2]["title"] == "https://youtube.com/watch?v=3"
    assert items[2]["platform"] == "Youtube"


def test_extract_playlist_called_process_error(monkeypatch):
    exc = subprocess.CalledProcessError(
        returncode=1, cmd=["yt-dlp"], output="", stderr="ERROR: Unsupported URL"
    )
    def fake_run(command, **kwargs):
        raise exc

    monkeypatch.setattr(ytdlp.subprocess, "run", fake_run)

    with pytest.raises(VideoSummaryError, match="无法解析播放列表"):
        ytdlp.extract_playlist("https://example.com/playlist")


def test_extract_playlist_timeout(monkeypatch):
    def fake_run(command, **kwargs):
        raise subprocess.TimeoutExpired(cmd=["yt-dlp"], timeout=60)

    monkeypatch.setattr(ytdlp.subprocess, "run", fake_run)

    with pytest.raises(VideoSummaryError, match="超时"):
        ytdlp.extract_playlist("https://example.com/playlist")


def test_extract_playlist_skips_invalid_json_lines(monkeypatch):
    stdout = json.dumps({"title": "ok", "url": "https://x.com/v", "extractor_key": "X"}) + "\nnot-json\n"

    monkeypatch.setattr(
        ytdlp.subprocess, "run", lambda command, **kwargs: _FakeCompleted(stdout)
    )

    items = ytdlp.extract_playlist("https://x.com/playlist")
    assert len(items) == 1
    assert items[0]["title"] == "ok"


# ---- /api/playlist/resolve endpoint tests ----

@pytest.mark.anyio
async def test_resolve_playlist_empty_url_returns_400(client):
    response = await client.post("/api/playlist/resolve", json={"url": ""})
    assert response.status_code == 400
    assert "播放列表链接" in response.json()["detail"]


@pytest.mark.anyio
async def test_resolve_playlist_calls_ytdlp_and_returns_items(monkeypatch, client):
    entries = [
        {"title": "V1", "url": "https://yt.com/v1", "duration": 10,
         "thumbnail": "https://t/1.jpg", "extractor_key": "Youtube"},
    ]
    stdout = "\n".join(json.dumps(e) for e in entries) + "\n"

    monkeypatch.setattr(
        ytdlp.subprocess, "run", lambda command, **kwargs: _FakeCompleted(stdout)
    )

    response = await client.post("/api/playlist/resolve", json={"url": "https://youtube.com/playlist?list=abc"})
    assert response.status_code == 200
    body = response.json()
    assert body["platform"] == "Youtube"
    assert len(body["items"]) == 1
    assert body["items"][0]["title"] == "V1"


@pytest.mark.anyio
async def test_resolve_playlist_falls_back_to_resolve_content(monkeypatch, client):
    def fake_run(command, **kwargs):
        raise subprocess.CalledProcessError(1, ["yt-dlp"], stderr="fail")

    monkeypatch.setattr(ytdlp.subprocess, "run", fake_run)

    from platforms.base import ContentInfo, ContentItem

    def fake_resolve(url):
        return ContentItem(
            platform="X",
            info=ContentInfo(title="Single", duration=30, pic="https://t/x.jpg"),
            source_url="https://x.com/v",
        )

    import platforms.resolver as resolver_mod
    monkeypatch.setattr(resolver_mod, "resolve_content", fake_resolve)

    response = await client.post("/api/playlist/resolve", json={"url": "https://x.com/video/1"})
    assert response.status_code == 200
    body = response.json()
    assert body["platform"] == "X"
    assert len(body["items"]) == 1
    assert body["items"][0]["title"] == "Single"
    assert body["items"][0]["duration"] == 30

