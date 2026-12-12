from __future__ import annotations

import json
import subprocess

import pytest

from core import VideoSummaryError
from core.platform_errors import PlatformError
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


@pytest.mark.parametrize("marker", [{"format_id": "hls_aac_96k_preview"}, {"is_preview": True}])
def test_selected_preview_is_not_an_asr_source(monkeypatch, marker):
    _patch_run(monkeypatch, stdout=json.dumps({"extractor_key": "Soundcloud", **marker}))
    with pytest.raises(PlatformError) as error:
        ytdlp.extract("https://soundcloud.com/example/song")
    assert error.value.code == "preview_only"


def test_unselected_preview_does_not_block_public_audio(monkeypatch):
    _patch_run(monkeypatch, stdout=json.dumps({
        "extractor": "soundcloud", "format_id": "hls_aac_96k", "title": "Preview",
        "formats": [{"format_id": "hls_aac_96k_preview"}, {"format_id": "hls_aac_96k"}],
    }))
    assert ytdlp.extract("https://soundcloud.com/example/song").requires_asr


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


def test_has_specific_extractor_matches_platforms_and_direct_media():
    assert ytdlp.has_specific_extractor("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert ytdlp.has_specific_extractor("https://vimeo.com/12345678")
    assert ytdlp.has_specific_extractor("https://soundcloud.com/artist/track-name")
    assert ytdlp.has_specific_extractor("https://cdn.example.com/media/podcast.mp3?token=1")
    assert ytdlp.has_specific_extractor("https://cdn.example.com/media/clip.mp4")
    assert ytdlp.has_specific_extractor("https://cdn.example.com/live/stream.m3u8")


def test_has_specific_extractor_rejects_generic_and_unsafe_urls():
    assert not ytdlp.has_specific_extractor("https://example.com/blog/some-article")
    assert not ytdlp.has_specific_extractor("http://127.0.0.1/video.mp4")
    assert not ytdlp.has_specific_extractor("file:///tmp/video.mp4")
    assert not ytdlp.has_specific_extractor("ftp://example.com/video.mp4")


@pytest.mark.parametrize(
    ("extra", "expected_type"),
    [
        ({"vcodec": "none", "acodec": "opus"}, "audio"),
        ({"ext": "mp3"}, "audio"),
        ({"extractor_key": "Soundcloud"}, "audio"),
        ({"extractor_key": "Bandcamp"}, "audio"),
        ({"extractor_key": "ApplePodcasts"}, "audio"),
        ({"vcodec": "avc1", "acodec": "mp4a", "ext": "mp4"}, "video"),
    ],
)
def test_extract_detects_audio_only_entries(monkeypatch, extra, expected_type):
    metadata = {
        "id": "track1",
        "title": "Sample Track",
        "webpage_url": "https://soundcloud.com/a/b",
        **extra,
    }
    _patch_run(monkeypatch, stdout=json.dumps(metadata))

    item = ytdlp.extract("https://soundcloud.com/a/b")
    assert item.info.content_type == expected_type


@pytest.mark.parametrize(
    ("extractor_key", "vid", "webpage_url", "expected_embed"),
    [
        ("Vimeo", "998877", "https://vimeo.com/998877", "https://player.vimeo.com/video/998877"),
        ("Dailymotion", "x8abc", "https://www.dailymotion.com/video/x8abc", "https://geo.dailymotion.com/player.html?video=x8abc"),
        ("TwitchVod", "123456", "https://www.twitch.tv/videos/123456", "https://player.twitch.tv/?video=123456&parent=localhost"),
        ("TedTalk", "42", "https://www.ted.com/talks/demo_talk", "https://embed.ted.com/talks/demo_talk"),
    ],
)
def test_extract_populates_platform_embed_urls(monkeypatch, extractor_key, vid, webpage_url, expected_embed):
    metadata = {
        "id": vid,
        "title": "Embed Test",
        "extractor_key": extractor_key,
        "webpage_url": webpage_url,
    }
    _patch_run(monkeypatch, stdout=json.dumps(metadata))

    item = ytdlp.extract(webpage_url)
    assert item.info.embed_url == expected_embed
    assert item.embed_url == expected_embed


def test_extract_handles_playlist_only_json_and_missing_duration(monkeypatch):
    metadata = {
        "_type": "playlist",
        "extractor_key": "Bandcamp:album",
        "uploader": "Artist",
        "entries": [
            {
                "id": "t1",
                "title": "Track One",
                "url": "https://artist.bandcamp.com/track/one",
                "ext": "mp3",
            }
        ],
    }
    _patch_run(monkeypatch, stdout=json.dumps(metadata))

    item = ytdlp.extract("https://artist.bandcamp.com/album/demo")
    assert item.info.title == "Track One"
    assert item.info.content_type == "audio"
    assert item.info.duration is None
    assert item.source_url == "https://artist.bandcamp.com/track/one"


def test_extract_empty_playlist_raises(monkeypatch):
    _patch_run(monkeypatch, stdout=json.dumps({"_type": "playlist", "entries": []}))

    with pytest.raises(VideoSummaryError, match="播放列表"):
        ytdlp.extract("https://example.com/playlist")


def test_extract_youtube_missing_embed_url_and_ted_spoof_rejected(monkeypatch):
    metadata = {
        "id": "yt999",
        "title": "YT No Embed",
        "extractor_key": "Youtube",
        "webpage_url": "https://www.youtube.com/watch?v=yt999",
    }
    _patch_run(monkeypatch, stdout=json.dumps(metadata))
    item = ytdlp.extract("https://www.youtube.com/watch?v=yt999")
    assert item.info.embed_url == "https://www.youtube.com/embed/yt999"

    # Spoofed evilted.com must not receive embed.ted.com rewrite
    spoof_meta = {
        "id": "1",
        "title": "Spoof",
        "extractor_key": "TedTalk",
        "webpage_url": "https://evilted.com/talks/fake",
    }
    _patch_run(monkeypatch, stdout=json.dumps(spoof_meta))
    spoof_item = ytdlp.extract("https://evilted.com/talks/fake")
    assert spoof_item.info.embed_url == "https://evilted.com/talks/fake"


def test_extract_subtitle_redirect_ssrf_is_skipped(monkeypatch):
    class _RedirectSubResp:
        def geturl(self) -> str:
            return "http://127.0.0.1/secret.vtt"

        def read(self, n: int = -1) -> bytes:
            return b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nleaked\n"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    metadata = {
        "id": "sub_ssrf",
        "title": "Sub SSRF",
        "webpage_url": "https://www.youtube.com/watch?v=sub_ssrf",
        "subtitles": {
            "en": [{"ext": "vtt", "url": "https://example.com/redir.vtt"}]
        },
    }
    _patch_run(monkeypatch, stdout=json.dumps(metadata))
    monkeypatch.setattr(ytdlp.urllib.request, "urlopen", lambda req, timeout=15: _RedirectSubResp())

    item = ytdlp.extract("https://www.youtube.com/watch?v=sub_ssrf")
    assert item.requires_asr is True
    assert item.transcript is None


def test_extract_ignores_malformed_tracks_and_uses_valid_subtitle(monkeypatch):
    url = "https://www.youtube.com/watch?v=captions"
    metadata = {
        "webpage_url": url,
        "subtitles": {"zh": [None, {"ext": 42}, {"ext": "VTT", "data": "WEBVTT\n\n00:01.000 --> 00:02.000\nCaption"}]},
    }
    _patch_run(monkeypatch, stdout=json.dumps(metadata))

    item = ytdlp.extract(url)

    assert item.transcript[0].text == "Caption"
    assert item.requires_asr is False


def test_ytdlp_bandcamp_album_audio_and_safe_derived_urls(monkeypatch):
    metadata = {
        "id": "album1",
        "title": "Ambient Album",
        "extractor": "Bandcamp:album",
        "extractor_key": "BandcampAlbum",
        "webpage_url": "https://artist.bandcamp.com/album/ambient",
        "thumbnail": "http://127.0.0.1/cover.jpg",
        "embed_url": "javascript:alert(1)",
    }
    _patch_run(monkeypatch, stdout=json.dumps(metadata))
    item = ytdlp.extract("https://artist.bandcamp.com/album/ambient")
    assert item.info.content_type == "audio"
    assert item.info.pic is None
    assert item.info.embed_url == "https://artist.bandcamp.com/album/ambient"
