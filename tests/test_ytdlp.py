from __future__ import annotations

import json
import subprocess

import pytest

from core import VideoSummaryError
from platforms.extractors import ytdlp


def test_match_accepts_any_http_url():
    assert ytdlp.match("https://www.youtube.com/watch?v=abc")
    assert ytdlp.match("http://example.com/video/1")


def test_match_rejects_non_http_or_hostless():
    assert not ytdlp.match("ftp://example.com/x")
    assert not ytdlp.match("file:///etc/passwd")
    assert not ytdlp.match("not a url")
    assert not ytdlp.match("https://")


class _FakeCompleted:
    def __init__(self, stdout: str) -> None:
        self.stdout = stdout
        self.stderr = ""


def _patch_run(monkeypatch, *, stdout=None, exc=None):
    monkeypatch.setattr(
        ytdlp, "build_ytdlp_metadata_command", lambda url, user_agent: ["echo", url]
    )

    def fake_run(command, **kwargs):
        if exc is not None:
            raise exc
        return _FakeCompleted(stdout)

    monkeypatch.setattr(ytdlp.subprocess, "run", fake_run)


def test_extract_maps_metadata(monkeypatch):
    metadata = {
        "id": "abc123",
        "title": "示例视频",
        "uploader": "频道主",
        "description": "简介",
        "duration": 125,
        "webpage_url": "https://www.youtube.com/watch?v=abc123",
        "embed_url": "https://www.youtube.com/embed/abc123",
        "extractor": "youtube",
        "extractor_key": "Youtube",
    }
    _patch_run(monkeypatch, stdout=json.dumps(metadata))

    item = ytdlp.extract("https://youtu.be/abc123")

    assert item.platform == "Youtube"
    assert item.info.content_type == "video"
    assert item.info.title == "示例视频"
    assert item.info.external_id == "abc123"
    assert item.info.author == "频道主"
    assert item.info.duration == 125
    assert item.info.embed_url == "https://www.youtube.com/embed/abc123"
    assert item.media_url == "https://www.youtube.com/watch?v=abc123"
    assert item.requires_asr is True
    assert item.info.metadata["extractor"] == "youtube"


def test_extract_uses_fulltitle_and_channel_fallbacks(monkeypatch):
    metadata = {
        "fulltitle": "完整标题",
        "channel": "频道",
        "webpage_url": "https://x.com/v",
    }
    _patch_run(monkeypatch, stdout=json.dumps(metadata))

    item = ytdlp.extract("https://x.com/v")

    assert item.info.title == "完整标题"
    assert item.info.author == "频道"
    assert item.info.external_id == "ytdlp"
    assert item.platform == "yt-dlp"
    assert item.info.embed_url == "https://x.com/v"


def test_extract_called_process_error_raises(monkeypatch):
    exc = subprocess.CalledProcessError(
        returncode=1, cmd=["yt-dlp"], output="", stderr="ERROR: Unsupported URL"
    )
    _patch_run(monkeypatch, exc=exc)

    with pytest.raises(VideoSummaryError, match="无法解析"):
        ytdlp.extract("https://example.com/x")


def test_extract_timeout_raises(monkeypatch):
    _patch_run(monkeypatch, exc=subprocess.TimeoutExpired(cmd=["yt-dlp"], timeout=60))

    with pytest.raises(VideoSummaryError, match="超时"):
        ytdlp.extract("https://example.com/x")


def test_extract_invalid_json_raises(monkeypatch):
    _patch_run(monkeypatch, stdout="not json")

    with pytest.raises(VideoSummaryError, match="JSON"):
        ytdlp.extract("https://example.com/x")


def test_extract_playlist_rejects_non_http_url(monkeypatch):
    def fail_run(command, **kwargs):
        raise AssertionError("yt-dlp must not run for a non-http URL")

    monkeypatch.setattr(ytdlp.subprocess, "run", fail_run)

    with pytest.raises(VideoSummaryError, match="http"):
        ytdlp.extract_playlist("--exec=touch /tmp/pwned")


def test_extract_playlist_ends_options_before_url(monkeypatch):
    seen = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        return _FakeCompleted("")

    monkeypatch.setattr(ytdlp.subprocess, "run", fake_run)

    ytdlp.extract_playlist("https://example.com/list")

    assert seen["command"][-2:] == ["--", "https://example.com/list"]


def test_extract_native_subtitles_bypasses_asr(monkeypatch):
    metadata = {
        "title": "Subtitle Video",
        "uploader": "Channel",
        "webpage_url": "https://www.youtube.com/watch?v=sub1",
        "subtitles": {
            "zh-Hans": [
                {
                    "ext": "vtt",
                    "data": "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n测试字幕第一行\n",
                }
            ]
        },
    }
    _patch_run(monkeypatch, stdout=json.dumps(metadata))

    item = ytdlp.extract("https://youtu.be/sub1")
    assert item.requires_asr is False
    assert item.transcript_source == "subtitle"
    assert len(item.transcript) == 1
    assert item.transcript[0].text == "测试字幕第一行"
    assert item.transcript[0].start == 1.0
    assert item.transcript[0].end == 4.0


def test_extract_json3_subtitles(monkeypatch):
    json3_data = {
        "events": [
            {
                "tStartMs": 2500,
                "dDurationMs": 3000,
                "segs": [{"utf8": "JSON3 字幕测试"}],
            }
        ]
    }
    metadata = {
        "title": "JSON3 Video",
        "uploader": "Channel",
        "webpage_url": "https://www.youtube.com/watch?v=json3",
        "subtitles": {
            "zh-Hans": [
                {
                    "ext": "json3",
                    "data": json.dumps(json3_data),
                }
            ]
        },
    }
    _patch_run(monkeypatch, stdout=json.dumps(metadata))

    item = ytdlp.extract("https://youtu.be/json3")
    assert item.requires_asr is False
    assert len(item.transcript) == 1
    assert item.transcript[0].text == "JSON3 字幕测试"
    assert item.transcript[0].start == 2.5
    assert item.transcript[0].end == 5.5


def test_extract_auto_captions_fallback(monkeypatch):
    metadata = {
        "title": "Auto Caption Video",
        "uploader": "Channel",
        "webpage_url": "https://www.youtube.com/watch?v=auto",
        "subtitles": {},
        "automatic_captions": {
            "en": [
                {
                    "ext": "vtt",
                    "data": "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nAuto caption text\n",
                }
            ]
        },
    }
    _patch_run(monkeypatch, stdout=json.dumps(metadata))

    item = ytdlp.extract("https://youtu.be/auto")
    assert item.requires_asr is False
    assert item.transcript_source == "auto_subtitle"
    assert len(item.transcript) == 1
    assert item.transcript[0].text == "Auto caption text"
