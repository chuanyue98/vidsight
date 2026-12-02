"""Regression tests for bugs and hardening fixed during the repository audit."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from pydantic import ValidationError

import core.net as net
import platforms.cookies as cookies
import platforms.extractors.douyin as douyin
import platforms.extractors.twitter as twitter
import platforms.extractors.ytdlp as ytdlp
import web.app as web_app
from core import VideoSummaryError, models_store
from core.archive import safe_archive_id
from core.models import SubtitleLine
from core.textproc import normalize_url
from platforms.base import ContentInfo, ContentItem
from web.library import (
    delete_analyses,
    find_reusable_analysis,
    infer_platform,
    init_db,
    save_analysis,
)
from web.schemas import AnalyzeRequest, validate_api_base


def test_models_store_file_lock_and_readonly_overview(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))

    # Read-only store_overview() must not eagerly create funasr/_cache directory
    overview = models_store.store_overview()
    assert "models" in overview
    assert not (tmp_path / "funasr" / "_cache").exists()

    # Cross-platform file lock should raise VideoSummaryError on non-blocking contention
    # and succeed cleanly after release.
    with models_store._model_file_lock("whisper-base", blocking=False):
        with pytest.raises(VideoSummaryError, match="正在被安装或更新"):
            with models_store._model_file_lock("whisper-base", blocking=False):
                pass
    with models_store._model_file_lock("whisper-base", blocking=False):
        pass


def test_net_download_audio_normalizes_share_text_before_safety_check(tmp_path: Path):
    with patch("core.net.run_command_with_progress") as mock_cmd:
        with pytest.raises(VideoSummaryError, match="安全限制|本地"):
            net.download_audio("快看这个视频 http://127.0.0.1\\/secret", tmp_path)
    mock_cmd.assert_not_called()


def test_cookies_parse_preserves_empty_netscape_value_and_httponly():
    raw = (
        "#HttpOnly_.zhihu.com\tTRUE\t/\tFALSE\t0\tempty_tok\t\n"
        ".zhihu.com\tTRUE\t/\tFALSE\t0\tz_c0\tabc\n"
    )
    assert cookies.parse_cookie_header(raw) == "empty_tok=; z_c0=abc"


def test_douyin_modal_id_on_user_url_is_single_video():
    url = "https://www.douyin.com/user/MS4wLjABAAAAabc?modal_id=7300001"
    assert douyin.match_collection(url) is False
    assert douyin.resolve_aweme(url) == ("7300001", "https://www.douyin.com/video/7300001")


def test_twitter_tombstone_falls_back_to_fxtwitter():
    fx_item = ContentItem(
        platform="twitter",
        info=ContentInfo(title="FX Title", external_id="123456"),
        source_url="https://x.com/user/status/123456",
        media_url="https://cdn.example.com/v.mp4",
        requires_asr=True,
    )
    with (
        patch.object(twitter, "try_fetch_tweet_result", return_value={"__typename": "TweetTombstone"}),
        patch.object(twitter, "fetch_fxtwitter_result", return_value={"id": "123456"}),
        patch.object(twitter, "content_item_from_fxtwitter", return_value=fx_item) as mock_from_fx,
    ):
        result = twitter.extract_from_public_metadata("https://x.com/user/status/123456", "123456")
    assert result is fx_item
    mock_from_fx.assert_called_once()


def test_ytdlp_synthesizes_youtube_embed_url():
    payload = {
        "id": "dQw4w9WgXcQ",
        "title": "Demo",
        "extractor": "youtube",
        "extractor_key": "Youtube",
        "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "duration": 212.4,
        "thumbnail": "https://img.example.com/thumb.jpg",
    }
    completed = subprocess.CompletedProcess(args=["yt-dlp"], returncode=0, stdout=json.dumps(payload), stderr="")
    with patch("platforms.extractors.ytdlp.subprocess.run", return_value=completed):
        item = ytdlp.extract("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert item.embed_url == "https://www.youtube.com/embed/dQw4w9WgXcQ"
    assert item.info.duration == 212
    assert item.info.pic == "https://img.example.com/thumb.jpg"


def test_web_library_infer_platform_reuse_and_delete_returning(tmp_path: Path):
    assert infer_platform("https://notx.com/foo") == "unknown"

    db_file = tmp_path / "lib.db"
    archive_dir = tmp_path / "archives"
    archive_dir.mkdir()
    init_db(db_file)

    save_analysis(
        {
            "video": {
                "id": "bilibili:BVbad",
                "title": "Failed",
                "owner": "UP",
                "description": "",
                "embed_url": "",
                "source": "subtitle",
                "platform": "bilibili",
                "source_url": "https://www.bilibili.com/video/BVbad",
            },
            "summary": {"raw": "unparsed error"},
            "transcript": {
                "lines": [{"start": 0.0, "end": 1.0, "text": "x"}],
                "plain_text": "x",
                "timestamped_text": "[00:00] x",
            },
        },
        db_file,
    )
    assert find_reusable_analysis("https://www.bilibili.com/video/BVbad", db_file) is None

    save_analysis(
        {
            "video": {
                "id": "bilibili:BVgood",
                "title": "Good",
                "owner": "UP",
                "description": "",
                "embed_url": "",
                "source": "subtitle",
                "platform": "bilibili",
                "source_url": "https://www.bilibili.com/video/BVgood",
            },
            "summary": {"overview": "Valid summary", "key_points": []},
            "transcript": {
                "lines": [{"start": 0.0, "end": 1.0, "text": "x"}],
                "plain_text": "x",
                "timestamped_text": "[00:00] x",
            },
        },
        db_file,
    )
    found = find_reusable_analysis("https://www.bilibili.com/video/BVgood/", db_file)
    assert found is not None
    assert found["id"] == "bilibili:BVgood"

    phantom_dir = archive_dir / "ghost_id"
    phantom_dir.mkdir()
    with patch("web.library.delete_archive") as mock_del_archive:
        deleted = delete_analyses(["ghost_id", "bilibili:BVgood"], db_file, archive_dir)
    assert deleted == {"status": "ok", "deleted": 1}
    mock_del_archive.assert_called_once_with("bilibili:BVgood", archive_dir)
    assert phantom_dir.exists()


def test_schemas_validate_api_base_rejects_non_http_schemes():
    assert validate_api_base("") == ""
    assert validate_api_base("https://api.deepseek.com/v1") == "https://api.deepseek.com/v1"
    with pytest.raises(ValueError):
        validate_api_base("ftp://example.com/v1")
    with pytest.raises(ValidationError):
        AnalyzeRequest(url="https://example.com", api_base="file:///etc/passwd")


@pytest.mark.anyio
async def test_archive_csp_headers_and_playlist_cookie_scoping(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "web.db"
    archive_dir = tmp_path / "archives"
    sample_dir = archive_dir / "item1"
    sample_dir.mkdir(parents=True)
    xml_file = sample_dir / "danmaku.xml"
    xml_file.write_text("<i/>", encoding="utf-8")
    video_dir = archive_dir / safe_archive_id("item1")
    video_dir.mkdir()
    (video_dir / "video.webm").write_bytes(b"webm")

    monkeypatch.setattr(web_app, "DB_PATH", db_file)
    monkeypatch.setattr(web_app, "ARCHIVE_DIR", archive_dir)
    init_db(db_file)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=web_app.app),
        base_url="http://testserver",
    ) as client:
        arch_resp = await client.get("/static/archives/item1/danmaku.xml")
        assert arch_resp.status_code == 200
        assert arch_resp.text == "<i/>"
        assert arch_resp.headers.get("x-content-type-options") == "nosniff"
        csp = arch_resp.headers.get("content-security-policy", "")
        assert "default-src 'none'" in csp

        video_response = await client.get(f"/static/archives/{video_dir.name}/video.webm")
        assert video_response.status_code == 200
        assert video_response.headers["content-type"] == "video/webm"
        assert video_response.content == b"webm"

        escape_resp = await client.get("/static/archives/..%2F..%2Fpyproject.toml")
        assert escape_resp.status_code == 404

        with patch(
            "platforms.collections.resolve_collection",
            return_value=[{"title": "Video 1", "url": "https://www.douyin.com/video/1", "platform": "douyin"}],
        ) as mock_col:
            resp = await client.post(
                "/api/playlist/resolve",
                json={
                    "url": "https://www.douyin.com/user/MS4wLjABAAAAabc",
                    "zhihu_cookies": "z_c0=top_secret",
                },
            )
            assert resp.status_code == 200
            mock_col.assert_called_once_with("https://www.douyin.com/user/MS4wLjABAAAAabc", None)


def test_normalize_url_preserves_balanced_parens_and_cli_share_text(tmp_path: Path):
    import cli.summarize as cli_summarize
    import cli.transcribe as cli_transcribe

    assert (
        normalize_url("https://en.wikipedia.org/wiki/Python_(programming_language)")
        == "https://en.wikipedia.org/wiki/Python_(programming_language)"
    )
    assert (
        normalize_url("参考(https://en.wikipedia.org/wiki/Python_(programming_language))。")
        == "https://en.wikipedia.org/wiki/Python_(programming_language)"
    )
    share_text = "7.56 复制打开抖音 https://v.douyin.com/abc/ 看看"
    assert normalize_url(share_text) == "https://v.douyin.com/abc/"

    dummy_item = ContentItem(
        platform="douyin",
        info=ContentInfo(
            title="Share Test",
            author="Tester",
            description="",
            duration=10,
            external_id="share123",
        ),
        source_url="https://v.douyin.com/abc/",
        media_url=None,
        transcript=[SubtitleLine(start=0.0, end=1.0, text="测试文本")],
        transcript_source="subtitle",
        requires_asr=False,
    )
    db_path = tmp_path / "cli_share.db"
    out_summary = tmp_path / "out.md"
    out_tx = tmp_path / "tx.txt"

    with (
        patch("platforms.resolve_content", return_value=dummy_item) as mock_resolve,
        patch("web.summarization.summarize_locally", return_value={"title": "Share Test", "summary": "OK", "key_points": []}),
    ):
        rc_sum = cli_summarize.main(
            [share_text, "--local-only", "--db-path", str(db_path), "-o", str(out_summary)]
        )
        rc_tx = cli_transcribe.main(
            [share_text, "--local-only", "-o", str(out_tx)]
        )

    assert rc_sum == 0
    assert rc_tx == 0
    assert [c.args[0] for c in mock_resolve.call_args_list] == [
        "https://v.douyin.com/abc/",
        "https://v.douyin.com/abc/",
    ]
    assert out_summary.exists()
    assert out_tx.read_text(encoding="utf-8").strip() == "测试文本"
