from __future__ import annotations

import tempfile
import urllib.request
from pathlib import Path

from core.archive import _resolve_archive_base_dir, _safe_id, archive_content, archive_cover
from core.net import MAX_IMAGE_DOWNLOAD_BYTES


class FakeResponse:
    headers = {}

    def __init__(self):
        self._consumed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self, size=-1):
        if self._consumed:
            return b""
        self._consumed = True
        return b"image_data"


def test_safe_id_removes_dangerous_chars():
    assert _safe_id("abc-123_XYZ") == "abc-123_XYZ"
    assert _safe_id("../../etc/passwd") == "etcpasswd"
    assert _safe_id("") == "unknown"


def test_resolve_archive_base_dir_default():
    result = _resolve_archive_base_dir(None)
    assert isinstance(result, Path)
    assert str(result).endswith("archives")


def test_resolve_archive_base_dir_custom():
    p = Path("/tmp/test_archive_dir")
    assert _resolve_archive_base_dir(p) == p


def test_resolve_archive_base_dir_env(monkeypatch):
    # Use a genuinely absolute path for the current platform: "/tmp/..." is only
    # absolute on POSIX — on Windows the env path gets re-anchored onto the
    # current drive by _resolve_archive_base_dir, which is correct behavior there.
    archive_dir = str(Path(tempfile.gettempdir()) / "vidsight_archives_env")
    monkeypatch.setenv("VIDSIGHT_ARCHIVE_DIR", archive_dir)
    result = _resolve_archive_base_dir(None)
    assert result == Path(archive_dir)


def test_archive_bilibili_video_download_and_danmaku(tmp_path, monkeypatch):
    calls = []

    def fake_run_command(cmd, err):
        calls.append(cmd)
        video_out = Path(cmd[cmd.index("-o") + 1])
        video_out.write_bytes(b"fake_video")
        danmaku = video_out.parent / "video.zh-Hans.danmaku.xml"
        danmaku.write_text("danmaku")

    monkeypatch.setattr("core.archive.run_command", fake_run_command)
    monkeypatch.setattr("core.archive.build_ytdlp_download_command", lambda url, output_template, format_selector, write_danmaku: [
        "yt-dlp", "--no-playlist", "-f", format_selector, "-o", output_template, url,
    ])
    monkeypatch.setattr("core.archive.should_write_danmaku", lambda url: True)

    result = archive_content(
        "https://www.bilibili.com/video/BV1xx",
        "bilibili",
        "BV1xx",
        archive_base_dir=tmp_path,
    )
    assert len(calls) >= 1
    assert result["files"][0]["type"] == "video"
    assert result["files"][1]["type"] == "danmaku"


def test_archive_video_already_exists(tmp_path):
    archive_dir = tmp_path / "vid123"
    archive_dir.mkdir(parents=True)
    (archive_dir / "video.mp4").write_bytes(b"existing")
    result = archive_content(
        "https://example.com/v",
        "bilibili",
        "vid123",
        archive_base_dir=tmp_path,
    )
    assert result["files"][0]["type"] == "video"
    assert "/static/archives/vid123/video.mp4" in result["files"][0]["path"]


def test_archive_twitter_with_existing_video(tmp_path):
    archive_dir = tmp_path / "tweet1"
    archive_dir.mkdir(parents=True)
    existing_dir = tmp_path / "existing_src"
    existing_dir.mkdir(parents=True)
    existing_video = existing_dir / "orig.mp4"
    existing_video.write_bytes(b"orig_video")
    (existing_dir / "subs.danmaku.xml").write_text("danmaku")

    result = archive_content(
        "https://x.com/user/status/1",
        "twitter",
        "tweet1",
        archive_base_dir=tmp_path,
        existing_video=existing_video,
    )
    assert result["files"][0]["type"] == "video"
    assert (archive_dir / "video.mp4").exists()


def test_archive_non_video_platform_skips_video(tmp_path):
    result = archive_content(
        "https://zhihu.com/article/1",
        "zhihu",
        "article1",
        archive_base_dir=tmp_path,
    )
    assert result["files"] == []


def test_archive_images_success(tmp_path, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=10: FakeResponse())
    result = archive_content(
        "https://example.com/page",
        "twitter",
        "imgtest",
        images=["https://example.com/img1.jpg", "https://example.com/img2.png"],
        archive_base_dir=tmp_path,
    )
    assert len(result["images"]) == 2
    assert result["image_map"]["https://example.com/img1.jpg"].endswith("image_0.jpg")
    assert result["image_map"]["https://example.com/img2.png"].endswith("image_1.png")


def test_archive_images_already_exists(tmp_path):
    archive_dir = tmp_path / "existing_img"
    archive_dir.mkdir(parents=True)
    (archive_dir / "image_0.jpg").write_bytes(b"present")
    result = archive_content(
        "https://example.com/p",
        "twitter",
        "existing_img",
        images=["https://example.com/img.jpg"],
        archive_base_dir=tmp_path,
    )
    assert result["images"] == ["/static/archives/existing_img/image_0.jpg"]


def test_archive_image_unsafe_scheme_skipped(tmp_path, monkeypatch):
    urlopen_calls = []

    def tracking_urlopen(req, timeout=10):
        urlopen_calls.append(req.full_url)
        return FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", tracking_urlopen)
    result = archive_content(
        "https://example.com/p",
        "twitter",
        "safecheck",
        images=["file:///etc/passwd", "https://example.com/ok.jpg"],
        archive_base_dir=tmp_path,
    )
    assert len(urlopen_calls) == 1
    assert "file://" not in urlopen_calls[0]
    assert len(result["images"]) == 1


def test_archive_image_download_failure_skipped(tmp_path, monkeypatch):
    def failing_urlopen(req, timeout=10):
        raise urllib.error.URLError("fail")

    monkeypatch.setattr(urllib.request, "urlopen", failing_urlopen)
    result = archive_content(
        "https://example.com/p",
        "twitter",
        "failimg",
        images=["https://example.com/bad.jpg"],
        archive_base_dir=tmp_path,
    )
    assert "images" in result
    assert result["images"] == []


def test_archive_image_oversize_skipped(tmp_path, monkeypatch):
    """Images exceeding the download size limit are skipped, not written to disk."""
    oversized_chunk = b"x" * (MAX_IMAGE_DOWNLOAD_BYTES + 1)

    class OversizeResponse:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self, size=-1):
            return oversized_chunk

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=10: OversizeResponse())
    result = archive_content(
        "https://example.com/p",
        "twitter",
        "oversize",
        images=["https://example.com/big.jpg"],
        archive_base_dir=tmp_path,
    )
    assert result["images"] == []
    assert not (tmp_path / "oversize" / "image_0.jpg").exists()


def test_archive_cover_oversize_returns_none(tmp_path, monkeypatch):
    oversized_chunk = b"x" * (MAX_IMAGE_DOWNLOAD_BYTES + 1)

    class OversizeResponse:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self, size=-1):
            return oversized_chunk

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=10: OversizeResponse())
    result = archive_cover(
        "https://example.com/cover.jpg",
        "oversize_cover",
        archive_base_dir=tmp_path,
    )
    assert result is None


def test_archive_cover_success(tmp_path, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=10: FakeResponse())
    result = archive_cover(
        "https://example.com/cover.jpg",
        "cover_test",
        referer="https://example.com",
        archive_base_dir=tmp_path,
    )
    assert result is not None
    assert "cover.jpg" in result


def test_archive_cover_already_exists(tmp_path):
    archive_dir = tmp_path / "existing_cover"
    archive_dir.mkdir(parents=True)
    (archive_dir / "cover.jpg").write_bytes(b"existing")
    result = archive_cover(
        "https://example.com/cover.jpg",
        "existing_cover",
        archive_base_dir=tmp_path,
    )
    assert result is not None
    assert "cover.jpg" in result


def test_archive_cover_unsafe_scheme(tmp_path):
    result = archive_cover(
        "file:///etc/passwd",
        "unsafe",
        archive_base_dir=tmp_path,
    )
    assert result is None


def test_archive_cover_download_failure(tmp_path, monkeypatch):
    def failing(req, timeout=10):
        raise urllib.error.URLError("fail")

    monkeypatch.setattr(urllib.request, "urlopen", failing)
    result = archive_cover(
        "https://example.com/cover.jpg",
        "failcover",
        archive_base_dir=tmp_path,
    )
    assert result is None


def test_archive_cover_unknown_ext_uses_jpg(tmp_path, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=10: FakeResponse())
    result = archive_cover(
        "https://example.com/cover",
        "no_ext",
        archive_base_dir=tmp_path,
    )
    assert result is not None
    assert result.endswith("cover.jpg")


def test_archive_video_for_all_video_platforms(tmp_path, monkeypatch):
    def fake_run_command(cmd, err):
        video_out = Path(cmd[cmd.index("-o") + 1])
        video_out.write_bytes(b"ig_video")

    monkeypatch.setattr("core.archive.run_command", fake_run_command)
    result = archive_content(
        "https://www.instagram.com/reel/abc/",
        "instagram",
        "ig_abc",
        archive_base_dir=tmp_path,
        content_type="video",
    )
    assert result["files"] == [{"type": "video", "path": "/static/archives/ig_abc/video.mp4"}]


def test_archive_audio_existing_and_downloaded(tmp_path, monkeypatch):
    # 1. Existing downloaded audio file passed via existing_video
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    src_audio = src_dir / "ep.mp3"
    src_audio.write_bytes(b"mp3data")
    res1 = archive_content(
        "https://www.xiaoyuzhoufm.com/episode/ep1",
        "xiaoyuzhou",
        "ep1",
        archive_base_dir=tmp_path,
        existing_video=src_audio,
        content_type="audio",
    )
    assert res1["files"] == [{"type": "audio", "path": "/static/archives/ep1/audio.mp3"}]
    assert (tmp_path / "ep1" / "audio.mp3").read_bytes() == b"mp3data"

    # 2. Re-entry reuses existing archived audio file without calling download_audio
    res2 = archive_content(
        "https://www.xiaoyuzhoufm.com/episode/ep1",
        "xiaoyuzhou",
        "ep1",
        archive_base_dir=tmp_path,
        content_type="audio",
    )
    assert res2["files"] == [{"type": "audio", "path": "/static/archives/ep1/audio.mp3"}]

    # 3. Downloading audio via download_audio when not yet cached
    def fake_download_audio(url, work_dir):
        out = Path(work_dir) / "track.m4a"
        out.write_bytes(b"m4adata")
        return out

    monkeypatch.setattr("core.archive.download_audio", fake_download_audio)
    res3 = archive_content(
        "https://www.xiaoyuzhoufm.com/episode/ep2",
        "xiaoyuzhou",
        "ep2",
        archive_base_dir=tmp_path,
        content_type="audio",
        media_url="https://media.xyzcdn.net/ep2.m4a",
    )
    assert res3["files"] == [{"type": "audio", "path": "/static/archives/ep2/audio.m4a"}]
    assert (tmp_path / "ep2" / "audio.m4a").read_bytes() == b"m4adata"


def test_ytdlp_request_args_platform_referers():
    from core.net import ytdlp_request_args

    cases = [
        ("https://weibo.com/tv/show/1", "https://weibo.com/"),
        ("https://f.video.weibocdn.com/a.mp4", "https://weibo.com/"),
        ("https://www.xiaohongshu.com/explore/1", "https://www.xiaohongshu.com/"),
        ("https://sns-video-bd.xhscdn.com/v.mp4", "https://www.xiaohongshu.com/"),
        ("https://www.xiaoyuzhoufm.com/episode/1", "https://www.xiaoyuzhoufm.com/"),
        ("https://www.kuaishou.com/short-video/1", "https://www.kuaishou.com/"),
        ("https://www.instagram.com/reel/1/", "https://www.instagram.com/"),
        ("https://www.tiktok.com/@u/video/1", "https://www.tiktok.com/"),
    ]
    for url, expected_referer in cases:
        args = ytdlp_request_args(url)
        assert f"Referer:{expected_referer}" in args


def test_download_audio_direct_http_fast_path_and_fallback(tmp_path, monkeypatch):
    import pytest

    from core.models import VideoSummaryError
    from core.net import download_audio

    class AudioResp:
        headers = {"Content-Type": "audio/mpeg", "Content-Length": "10"}

        def __init__(self, final_url="https://cdn.example.com/ep.mp3"):
            self._chunks = [b"12345", b"67890", b""]
            self._final_url = final_url

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def geturl(self):
            return self._final_url

        def read(self, n=-1):
            return self._chunks.pop(0)

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=20: AudioResp())
    progress = []
    out = download_audio(
        "https://cdn.example.com/ep.mp3?token=1",
        tmp_path,
        progress_callback=lambda cur, tot: progress.append((cur, tot)),
    )
    assert out.name == "audio.mp3"
    assert out.read_bytes() == b"1234567890"
    assert progress == [(5.0, 10.0), (10.0, 10.0)]

    # SSRF redirect target must raise immediately and not fall back to yt-dlp
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=20: AudioResp(final_url="http://127.0.0.1/secret.mp3"),
    )
    with pytest.raises(VideoSummaryError, match="内网"):
        download_audio("https://cdn.example.com/redirect.mp3", tmp_path)

    # HTML error page or HTTP error on .mp3 URL falls back to yt-dlp
    class HtmlResp(AudioResp):
        headers = {"Content-Type": "text/html; charset=utf-8"}

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=20: HtmlResp())
    fallback_dir = tmp_path / "fb"
    fallback_dir.mkdir()
    monkeypatch.setattr("core.net.build_ytdlp_download_command", lambda url, **kw: ["yt-dlp", "--", url])

    def fake_stall(cmd, err):
        (fallback_dir / "audio.m4a").write_bytes(b"fallback")

    monkeypatch.setattr("core.net.run_command_with_stall_timeout", fake_stall)
    fb_out = download_audio("https://cdn.example.com/protected.mp3", fallback_dir)
    assert fb_out.name == "audio.m4a"

    # Oversize direct audio must raise VideoSummaryError directly (never fall back to yt-dlp)
    monkeypatch.setattr("core.net.MAX_AUDIO_DOWNLOAD_BYTES", 8)
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=10: AudioResp())
    with pytest.raises(VideoSummaryError, match="大小限制"):
        download_audio("https://cdn.example.com/too_big.mp3", tmp_path)


def test_netease_lyric_song_skips_video_archive(tmp_path):
    from unittest.mock import patch

    from core.archive import archive_content

    with patch("core.archive.build_ytdlp_download_command") as mock_ytdlp_cmd:
        res = archive_content(
            "https://music.163.com/song?id=1",
            "netease",
            "netease_song_1",
            content_type="video",
            images=None,
            archive_base_dir=tmp_path,
        )
    mock_ytdlp_cmd.assert_not_called()
    assert res["files"] == []
