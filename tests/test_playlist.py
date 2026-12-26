from __future__ import annotations

import json
import subprocess
from unittest.mock import patch

import pytest

from core import VideoSummaryError
from platforms.base import ContentInfo, ContentItem
from platforms.extractors import ytdlp
from web.app import app, init_db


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
async def client(test_db):
    import httpx
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


def _insert_saved_record(test_db, entry_id: str, platform: str = "zhihu") -> None:
    import sqlite3
    with sqlite3.connect(test_db) as conn:
        conn.execute(
            "INSERT INTO analyses (id, title, platform) VALUES (?, ?, ?)",
            (entry_id, "已导入", platform),
        )


# ---- extract_playlist unit tests ----

def test_extract_playlist_returns_items(monkeypatch):
    entries = [
        {"title": "Video 1", "url": "https://youtube.com/watch?v=1", "duration": 120,
         "thumbnail": "https://i.ytimg.com/1.jpg", "extractor_key": "Youtube", "id": "v1"},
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
        "external_id": "v1",
    }
    assert items[1]["title"] == "Video 2"
    assert items[1]["duration"] is None
    assert items[1]["thumbnail"] is None
    assert items[1]["external_id"] is None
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


@pytest.mark.anyio
async def test_resolve_playlist_resolve_content_failure_returns_400(monkeypatch, client):
    def fake_run(command, **kwargs):
        raise subprocess.CalledProcessError(1, ["yt-dlp"], stderr="fail")

    monkeypatch.setattr(ytdlp.subprocess, "run", fake_run)

    def fake_resolve(url):
        raise VideoSummaryError("抓取失败: HTTP 403")

    import platforms.resolver as resolver_mod
    monkeypatch.setattr(resolver_mod, "resolve_content", fake_resolve)

    response = await client.post("/api/playlist/resolve", json={"url": "https://x.com/video/1"})
    assert response.status_code == 400
    assert "403" in response.json()["detail"]


@pytest.mark.anyio
async def test_youtube_playlist_does_not_fall_back_to_one_unrelated_entry(monkeypatch, client):
    from platforms import collections, resolver
    monkeypatch.setattr(collections, 'resolve_collection', lambda *a: None)
    monkeypatch.setattr(ytdlp, 'extract_playlist', lambda *_: [])
    monkeypatch.setattr(resolver, 'resolve_content', lambda *_: pytest.fail('not a single video'))
    response = await client.post('/api/playlist/resolve', json={'url': 'https://music.youtube.com/playlist?list=PL123'})
    assert response.status_code == 404
    assert '播放列表' in response.json()['detail']


@pytest.mark.anyio
async def test_explicit_feed_without_suffix_keeps_its_route(monkeypatch, client):
    from platforms import collections
    from platforms.extractors import podcasts_rss
    calls = []
    monkeypatch.setattr(collections, 'check_url_safety', calls.append)
    monkeypatch.setattr(ytdlp, 'extract_playlist', lambda *_: pytest.fail('not a video playlist'))
    def feed(url, **kwargs):
        assert podcasts_rss.match_collection(url)
        assert podcasts_rss._normalize_feed_url(url) == 'https://example.org/channel'
        return [{'title': '节目', 'url': 'https://example.org/show', 'platform': 'rss'}]
    monkeypatch.setattr(podcasts_rss, 'extract_collection', feed)
    response = await client.post('/api/playlist/resolve', json={'url': 'feed://example.org/channel'})
    assert response.status_code == 200 and response.json()['platform'] == 'rss'
    assert calls == ['https://example.org/channel']


# ---- /api/playlist/resolve zhihu collection tests ----

@pytest.mark.anyio
async def test_resolve_playlist_zhihu_collection_returns_items(monkeypatch, client):
    calls = []

    def fake_resolve_collection(url, raw_cookies=None):
        calls.append((url, raw_cookies))
        return [
            {"title": "Q1", "url": "https://www.zhihu.com/question/1/answer/2",
             "duration": None, "thumbnail": None, "platform": "zhihu"},
        ]

    import platforms.collections as collections_mod
    monkeypatch.setattr(collections_mod, "resolve_collection", fake_resolve_collection)

    response = await client.post(
        "/api/playlist/resolve",
        json={"url": "https://www.zhihu.com/collection/123", "zhihu_cookies": "z_c0=abc"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["platform"] == "zhihu"
    assert len(body["items"]) == 1
    assert calls == [("https://www.zhihu.com/collection/123", "z_c0=abc")]


@pytest.mark.anyio
async def test_resolve_playlist_zhihu_collection_empty_returns_404(monkeypatch, client):
    import platforms.collections as collections_mod
    monkeypatch.setattr(collections_mod, "resolve_collection", lambda url, raw_cookies=None: [])

    response = await client.post(
        "/api/playlist/resolve", json={"url": "https://www.zhihu.com/collection/123"}
    )
    assert response.status_code == 404


@pytest.mark.anyio
async def test_resolve_playlist_zhihu_collection_error_returns_400(monkeypatch, client):
    def fake_resolve_collection(url, raw_cookies=None):
        raise VideoSummaryError("知乎收藏夹接口返回的不是有效 JSON，可能触发了反爬或需要登录。")

    import platforms.collections as collections_mod
    monkeypatch.setattr(collections_mod, "resolve_collection", fake_resolve_collection)

    response = await client.post(
        "/api/playlist/resolve", json={"url": "https://www.zhihu.com/collection/123"}
    )
    assert response.status_code == 400
    assert "反爬" in response.json()["detail"]


# ---- /api/playlist/resolve xiaohongshu profile tests ----


def _xhs_profile_state(notes: list[dict]) -> dict:
    return {
        "user": {
            "userPageData": {
                "basicInfo": {"nickname": "测试用户"},
                "notes": notes,
            }
        }
    }


@pytest.mark.anyio
async def test_resolve_playlist_xiaohongshu_profile_returns_note_list(monkeypatch, client):
    from platforms.extractors import xiaohongshu
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/user/profile/68935df100000000280349f4"),
    )
    monkeypatch.setattr(
        xiaohongshu, "extract_initial_state",
        lambda html: _xhs_profile_state([
            {"noteId": "abc123", "title": "第一篇笔记"},
            {"noteId": "def456", "title": "第二篇视频", "type": "video"},
        ]),
    )

    response = await client.post(
        "/api/playlist/resolve",
        json={"url": "https://www.xiaohongshu.com/user/profile/68935df100000000280349f4"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["platform"] == "xiaohongshu"
    assert len(body["items"]) == 2
    assert body["items"][0] == {
        "title": "第一篇笔记",
        "url": "https://www.xiaohongshu.com/explore/abc123",
        "duration": None,
        "thumbnail": None,
        "platform": "xiaohongshu",
        "external_id": "abc123",
        "in_library": False,
    }
    assert body["items"][1]["external_id"] == "def456"


@pytest.mark.anyio
async def test_resolve_playlist_xiaohongshu_profile_empty_returns_404(monkeypatch, client):
    from platforms.extractors import xiaohongshu
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/user/profile/empty"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: {"user": {}})

    response = await client.post(
        "/api/playlist/resolve", json={"url": "https://www.xiaohongshu.com/user/profile/empty"}
    )
    assert response.status_code == 404
    assert "无法获取该主页的笔记列表" in response.json()["detail"]
    assert "复制链接" in response.json()["detail"]


@pytest.mark.anyio
async def test_resolve_playlist_xiaohongshu_profile_flags_library_items(monkeypatch, client, test_db):
    _insert_saved_record(test_db, "xiaohongshu:abc123")

    from platforms.extractors import xiaohongshu
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/user/profile/u1"),
    )
    monkeypatch.setattr(
        xiaohongshu, "extract_initial_state",
        lambda html: _xhs_profile_state([
            {"noteId": "abc123", "title": "已在库中"},
            {"noteId": "def456", "title": "新笔记"},
        ]),
    )

    response = await client.post(
        "/api/playlist/resolve", json={"url": "https://www.xiaohongshu.com/user/profile/u1"}
    )
    assert response.status_code == 200
    items = {item["external_id"]: item["in_library"] for item in response.json()["items"]}
    assert items == {"abc123": True, "def456": False}


@pytest.mark.anyio
async def test_resolve_playlist_profile_style_note_url_not_treated_as_profile(monkeypatch, client):
    """A note link copied from a profile page (/user/profile/{uid}/{nid}) is a
    single note — the playlist endpoint must NOT run the profile branch for it."""
    from platforms.extractors import xiaohongshu

    def boom(url):
        raise AssertionError("profile branch must not run for a note-style URL")
    monkeypatch.setattr(xiaohongshu, "fetch_page", boom)

    # 抖音 match_collection 会把 /user/profile/... 误认为抖音主页，这里跳过收藏夹分支
    import platforms.collections as collections_mod
    monkeypatch.setattr(collections_mod, "resolve_collection", lambda url, raw_cookies=None: None)

    def fake_run(command, **kwargs):
        raise subprocess.CalledProcessError(1, ["yt-dlp"], stderr="fail")
    monkeypatch.setattr(ytdlp.subprocess, "run", fake_run)

    def fake_resolve(url):
        return ContentItem(
            platform="xiaohongshu",
            info=ContentInfo(title="单条笔记", content_type="note"),
            source_url="https://www.xiaohongshu.com/user/profile/u1/n1?xsec_token=abc",
        )

    import platforms.resolver as resolver_mod
    monkeypatch.setattr(resolver_mod, "resolve_content", fake_resolve)

    response = await client.post(
        "/api/playlist/resolve",
        json={"url": "https://www.xiaohongshu.com/user/profile/u1/6a7b08d400000000280091d8?xsec_token=abc"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["platform"] == "xiaohongshu"
    assert len(body["items"]) == 1
    assert body["items"][0]["title"] == "单条笔记"


@pytest.mark.anyio
async def test_resolve_playlist_flags_items_already_in_library(monkeypatch, client, test_db):
    _insert_saved_record(test_db, "zhihu:222")

    def fake_resolve_collection(url, raw_cookies=None):
        return [
            {"title": "已导入的回答", "url": "https://www.zhihu.com/question/1/answer/222",
             "duration": None, "thumbnail": None, "platform": "zhihu", "external_id": "222"},
            {"title": "新回答", "url": "https://www.zhihu.com/question/1/answer/333",
             "duration": None, "thumbnail": None, "platform": "zhihu", "external_id": "333"},
        ]

    import platforms.collections as collections_mod
    monkeypatch.setattr(collections_mod, "resolve_collection", fake_resolve_collection)

    response = await client.post(
        "/api/playlist/resolve", json={"url": "https://www.zhihu.com/collection/123"}
    )
    assert response.status_code == 200
    items = {item["external_id"]: item["in_library"] for item in response.json()["items"]}
    assert items == {"222": True, "333": False}


@pytest.mark.anyio
async def test_resolve_playlist_flags_legacy_bare_id_records(monkeypatch, client, test_db):
    """Records saved before the platform-namespaced entry_id change keep
    their bare external_id primary key. Those are still "already imported" —
    flagging them False would invite re-summarizing (re-spending tokens)."""
    _insert_saved_record(test_db, "222")  # legacy bare id, no "zhihu:" prefix

    def fake_resolve_collection(url, raw_cookies=None):
        return [
            {"title": "旧格式已导入的回答", "url": "https://www.zhihu.com/question/1/answer/222",
             "duration": None, "thumbnail": None, "platform": "zhihu", "external_id": "222"},
        ]

    import platforms.collections as collections_mod
    monkeypatch.setattr(collections_mod, "resolve_collection", fake_resolve_collection)

    response = await client.post(
        "/api/playlist/resolve", json={"url": "https://www.zhihu.com/collection/123"}
    )
    assert response.status_code == 200
    items = {item["external_id"]: item["in_library"] for item in response.json()["items"]}
    assert items == {"222": True}


@pytest.mark.anyio
async def test_resolve_playlist_bare_id_no_cross_platform_false_positive(monkeypatch, client, test_db):
    """A legacy bare id belongs to ONE platform. Another platform's item
    that happens to share the external_id must NOT be flagged in_library —
    that pre-unchecks an item that isn't actually imported."""
    _insert_saved_record(test_db, "222")  # legacy zhihu record

    def fake_resolve_collection(url, raw_cookies=None):
        return [
            {"title": "B站同编号视频", "url": "https://www.bilibili.com/video/av222",
             "duration": None, "thumbnail": None, "platform": "bilibili", "external_id": "222"},
        ]

    import platforms.collections as collections_mod
    monkeypatch.setattr(collections_mod, "resolve_collection", fake_resolve_collection)

    response = await client.post(
        "/api/playlist/resolve", json={"url": "https://www.zhihu.com/collection/123"}
    )
    assert response.status_code == 200
    items = {item["external_id"]: item["in_library"] for item in response.json()["items"]}
    assert items == {"222": False}

