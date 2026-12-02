import builtins
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core.models import VideoSummaryError
from core.net import (
    DOWNLOAD_PROGRESS_PREFIX,
    DOWNLOAD_PROGRESS_TEMPLATE,
    MAX_IMAGE_DOWNLOAD_BYTES,
    build_ytdlp_download_command,
    build_ytdlp_metadata_command,
    download_audio,
    download_image,
    download_video_and_audio,
    fetch_text,
    parse_download_progress,
    require_command,
    run_command,
    run_command_with_progress,
    should_write_danmaku,
    yt_dlp_command,
    ytdlp_request_args,
)


class TestYtdlpRequestArgs:
    def test_default_user_agent(self):
        args = ytdlp_request_args("https://example.com")
        assert "--user-agent" in args

    def test_bilibili_referer(self):
        args = ytdlp_request_args("https://www.bilibili.com/video/BV123")
        assert "Referer:https://www.bilibili.com/" in args

    def test_douyin_referer(self):
        args = ytdlp_request_args("https://douyin.com/video/123")
        assert "Referer:https://www.douyin.com/" in args

    def test_twitter_referer(self):
        args = ytdlp_request_args("https://x.com/user/status/123")
        assert "Referer:https://x.com/" in args


class TestShouldWriteDanmaku:
    def test_bilibili_returns_true(self):
        assert should_write_danmaku("https://www.bilibili.com/video/BV123") is True

    def test_non_bilibili_returns_false(self):
        assert should_write_danmaku("https://douyin.com/video/123") is False


class TestBuildCommands:
    def test_download_command_includes_format_and_output(self):
        cmd = build_ytdlp_download_command(
            "https://example.com/video",
            output_template="/tmp/out.%(ext)s",
            format_selector="bestvideo+bestaudio/best",
        )
        assert "--no-playlist" in cmd
        assert "-f" in cmd
        assert "bestvideo+bestaudio/best" in cmd
        assert "-o" in cmd
        assert "/tmp/out.%(ext)s" in cmd
        assert cmd[-2:] == ["--", "https://example.com/video"]

    def test_download_command_with_danmaku(self):
        cmd = build_ytdlp_download_command(
            "https://www.bilibili.com/video/BV123",
            output_template="/tmp/out.%(ext)s",
            format_selector="best",
            write_danmaku=True,
        )
        assert "--write-subs" in cmd
        assert "--sub-langs" in cmd
        assert "danmaku" in cmd

    def test_metadata_command(self):
        cmd = build_ytdlp_metadata_command("https://example.com/video")
        assert "--dump-single-json" in cmd
        assert "--skip-download" in cmd
        assert "--no-playlist" in cmd
        assert cmd[-2:] == ["--", "https://example.com/video"]


class TestRequireCommand:
    def test_raises_when_not_found(self, monkeypatch):
        monkeypatch.setattr("shutil.which", lambda x: None)
        with patch.object(Path, "exists", return_value=False):
            with pytest.raises(VideoSummaryError, match="缺少命令"):
                require_command("nonexistent-tool", "请安装")


class TestFetchText:
    def test_rejects_non_http(self):
        with pytest.raises(VideoSummaryError, match="不支持的 URL 协议"):
            fetch_text("file:///etc/passwd")

    def test_rejects_ftp(self):
        with pytest.raises(VideoSummaryError, match="不支持的 URL 协议"):
            fetch_text("ftp://example.com/file")

    def test_successful_fetch(self):
        mock_response = MagicMock()
        mock_response.__enter__.return_value = mock_response
        mock_response.read.return_value = b"hello world"
        mock_response.headers.get_content_charset.return_value = "utf-8"
        with patch("urllib.request.urlopen", return_value=mock_response):
            result = fetch_text("https://example.com")
        assert result == "hello world"

    def test_http_error(self):
        def raise_http(*a, **kw):
            raise urllib.error.HTTPError("https://example.com", 404, "Not Found", {}, None)
        with patch("urllib.request.urlopen", side_effect=raise_http):
            with pytest.raises(VideoSummaryError, match="HTTP 404"):
                fetch_text("https://example.com")

    def test_url_error(self):
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("timeout")):
            with pytest.raises(VideoSummaryError, match="请求失败"):
                fetch_text("https://example.com")

    def test_includes_referer(self):
        mock_response = MagicMock()
        mock_response.__enter__.return_value = mock_response
        mock_response.read.return_value = b"ok"
        mock_response.headers.get_content_charset.return_value = "utf-8"
        captured = []
        def fake_urlopen(req, **kw):
            captured.append(req)
            return mock_response
        with patch("urllib.request.urlopen", fake_urlopen):
            fetch_text("https://example.com", referer="https://ref.com")
        assert captured[0].headers["Referer"] == "https://ref.com"

    def test_merges_extra_headers(self):
        mock_response = MagicMock()
        mock_response.__enter__.return_value = mock_response
        mock_response.read.return_value = b"ok"
        mock_response.headers.get_content_charset.return_value = "utf-8"
        captured = []
        def fake_urlopen(req, **kw):
            captured.append(req)
            return mock_response
        with patch("urllib.request.urlopen", fake_urlopen):
            fetch_text("https://example.com", headers={"X-Custom": "val"})
        assert captured[0].headers["X-custom"] == "val"

    def test_rejects_localhost_and_private_ips(self):
        with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
            fetch_text("http://127.0.0.1:8080/api")
        with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
            fetch_text("http://localhost/secret")
        with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
            fetch_text("http://192.168.1.1/router")
        with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
            fetch_text("http://169.254.169.254/latest/meta-data")

    def test_rejects_oversized_text(self):
        mock_response = MagicMock()
        mock_response.__enter__.return_value = mock_response
        mock_response.read.return_value = b"x" * 100
        mock_response.headers.get_content_charset.return_value = "utf-8"
        with patch("urllib.request.urlopen", return_value=mock_response):
            with pytest.raises(VideoSummaryError, match="大小限制"):
                fetch_text("https://example.com", max_bytes=50)


class TestDownloadImagesConcurrent:
    def test_downloads_in_order(self, tmp_path):
        from core.net import download_images_concurrent

        def fake_stream(url, dest, **kwargs):
            dest.write_text(f"content-of-{url}")

        with patch("core.net.stream_download", side_effect=fake_stream):
            urls = [
                "https://example.com/a.jpg",
                "https://example.com/b.png",
                "https://example.com/c.webp",
            ]
            paths = download_images_concurrent(urls, tmp_path)
            assert len(paths) == 3
            assert paths[0].read_text() == "content-of-https://example.com/a.jpg"
            assert paths[1].read_text() == "content-of-https://example.com/b.png"
            assert paths[2].read_text() == "content-of-https://example.com/c.webp"


class TestRunCommand:
    def test_success(self):
        with patch("subprocess.run") as mock_run:
            run_command(["echo", "hello"], "失败")
        mock_run.assert_called_once_with(
            ["echo", "hello"], check=True, timeout=1800.0
        )

    def test_failure_raises(self):
        import subprocess
        def raise_error(*a, **kw):
            raise subprocess.CalledProcessError(1, ["test"])
        with patch("subprocess.run", side_effect=raise_error):
            with pytest.raises(VideoSummaryError, match="失败"):
                run_command(["test"], "失败")


class TestYtDlpCommand:
    def test_uses_ytdlp_module_when_available(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "yt_dlp", MagicMock())
        monkeypatch.setattr("sys.executable", "/usr/bin/python3")
        cmd = yt_dlp_command()
        assert cmd == ["/usr/bin/python3", "-m", "yt_dlp"]

    def test_falls_back_to_binary_when_module_missing(self, monkeypatch):
        original_import = builtins.__import__
        def mock_import(name, *args, **kwargs):
            if name == "yt_dlp":
                raise ImportError(f"No module named {name}")
            return original_import(name, *args, **kwargs)
        monkeypatch.setattr(builtins, "__import__", mock_import)
        monkeypatch.delitem(sys.modules, "yt_dlp", raising=False)
        monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/yt-dlp" if name == "yt-dlp" else None)
        cmd = yt_dlp_command()
        assert cmd == ["/usr/bin/yt-dlp"]


class TestDownloadAudio:
    @patch.object(Path, "stat", return_value=MagicMock(st_size=1000))
    def test_returns_largest_audio_file(self, mock_stat):
        work_dir = Path("/tmp/test_audio")
        with (
            patch("core.net.build_ytdlp_download_command", return_value=["echo"]),
            patch("core.net.run_command_with_stall_timeout"),
            patch("core.net.normalize_url", return_value="https://example.com/audio"),
            patch.object(Path, "glob", return_value=[work_dir / "audio.mp3"]),
            patch.object(Path, "is_file", return_value=True),
        ):
            result = download_audio("https://example.com/audio", work_dir)
        assert result.name == "audio.mp3"

    def test_raises_when_no_audio_found(self):
        work_dir = Path("/tmp/test_audio_empty")
        with (
            patch("core.net.normalize_url", return_value="https://example.com/audio"),
            patch("core.net.build_ytdlp_download_command", return_value=["echo"]),
            patch("core.net.run_command_with_stall_timeout"),
            patch.object(Path, "glob", return_value=[]),
        ):
            with pytest.raises(VideoSummaryError, match="没有找到下载后的音频文件"):
                download_audio("https://example.com/audio", work_dir)

    @patch.object(Path, "stat", return_value=MagicMock(st_size=1000))
    def test_download_audio_with_progress_callback(self, mock_stat):
        work_dir = Path("/tmp/test_audio")
        cb = MagicMock()
        with (
            patch("core.net.build_ytdlp_download_command", return_value=["yt-dlp", "-o", "template", "--", "https://example.com/audio"]),
            patch("core.net.run_command_with_progress") as mock_run_prog,
            patch("core.net.normalize_url", return_value="https://example.com/audio"),
            patch.object(Path, "glob", return_value=[work_dir / "audio.m4a"]),
            patch.object(Path, "is_file", return_value=True),
        ):
            result = download_audio("https://example.com/audio", work_dir, progress_callback=cb)
        assert result.name == "audio.m4a"
        mock_run_prog.assert_called_once()
        cmd, prefix, passed_cb = mock_run_prog.call_args[0]
        assert "--newline" in cmd
        assert "--progress-template" in cmd
        assert passed_cb is cb


class TestDownloadImage:
    def test_downloads_within_limit(self, tmp_path):
        mock_response = MagicMock()
        mock_response.__enter__.return_value = mock_response
        mock_response.read.side_effect = [b"a" * 100, b""]
        with patch("urllib.request.urlopen", return_value=mock_response):
            result = download_image("https://example.com/pic.jpg", tmp_path)
        assert result.read_bytes() == b"a" * 100

    def test_rejects_oversized_response(self, tmp_path):
        chunk = b"a" * 65536
        chunks_needed = MAX_IMAGE_DOWNLOAD_BYTES // len(chunk) + 2
        mock_response = MagicMock()
        mock_response.__enter__.return_value = mock_response
        mock_response.read.side_effect = [chunk] * chunks_needed + [b""]
        with patch("urllib.request.urlopen", return_value=mock_response):
            with pytest.raises(VideoSummaryError, match="大小限制"):
                download_image("https://example.com/pic.jpg", tmp_path)
        # No partial file should be left behind from the aborted download.
        assert not any(tmp_path.iterdir())

    def test_url_error_raises(self, tmp_path):
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("boom")):
            with pytest.raises(VideoSummaryError, match="下载失败"):
                download_image("https://example.com/pic.jpg", tmp_path)


class TestDownloadVideoAndAudio:
    def test_returns_video_path(self):
        work_dir = Path("/tmp/test_video")
        with (
            patch("core.net.normalize_url", return_value="https://example.com/video"),
            patch("core.net.build_ytdlp_download_command", return_value=["echo"]),
            patch("core.net.run_command"),
            patch("core.net.should_write_danmaku", return_value=False),
            patch.object(Path, "exists", return_value=True),
        ):
            result = download_video_and_audio("https://example.com/video", work_dir)
        assert result[0].name == "video.mp4"

    def test_fallback_to_largest_file_when_no_mp4(self):
        work_dir = Path("/tmp/test_video_fallback")
        mkv = work_dir / "video.mkv"
        with (
            patch("core.net.normalize_url", return_value="https://example.com/video"),
            patch("core.net.build_ytdlp_download_command", return_value=["echo"]),
            patch("core.net.run_command"),
            patch("core.net.should_write_danmaku", return_value=False),
            patch.object(Path, "exists", return_value=False),
            patch.object(Path, "glob", return_value=[mkv]),
            patch.object(Path, "stat", return_value=MagicMock(st_size=2000)),
        ):
            result = download_video_and_audio("https://example.com/video", work_dir)
        assert result[0].name == "video.mkv"

    def test_raises_when_no_video_found(self):
        work_dir = Path("/tmp/test_video_missing")
        with (
            patch("core.net.normalize_url", return_value="https://example.com/video"),
            patch("core.net.build_ytdlp_download_command", return_value=["echo"]),
            patch("core.net.run_command"),
            patch("core.net.should_write_danmaku", return_value=False),
            patch.object(Path, "exists", return_value=False),
            patch.object(Path, "glob", return_value=[]),
        ):
            with pytest.raises(VideoSummaryError, match="未能找到下载的视频文件"):
                download_video_and_audio("https://example.com/video", work_dir)


def test_ytdlp_request_args_sends_referer_for_douyin_cdn():
    # Signed play URLs live on douyinvod.com, which does NOT contain the
    # substring "douyin.com"; that mirror 403s without a douyin.com Referer.
    args = ytdlp_request_args("https://v26-web.douyinvod.com/abc/video/tos/cn/x")
    assert "--add-header" in args
    assert "Referer:https://www.douyin.com/" in args


def test_ytdlp_request_args_adds_node_runtime_when_deno_missing(monkeypatch):
    monkeypatch.setattr("core.net.shutil.which", lambda cmd: "/usr/bin/node" if cmd == "node" else None)
    args = ytdlp_request_args("https://www.youtube.com/watch?v=123")
    assert "--js-runtimes" in args
    idx = args.index("--js-runtimes")
    assert args[idx + 1] == "node"

    # Does not force node when deno is already installed
    monkeypatch.setattr("core.net.shutil.which", lambda cmd: f"/usr/bin/{cmd}")
    args_with_deno = ytdlp_request_args("https://www.youtube.com/watch?v=123")
    assert "--js-runtimes" not in args_with_deno


# --- yt-dlp download progress (drives the UI's download bar) ---


def test_parse_download_progress_reads_exact_total():
    line = f"{DOWNLOAD_PROGRESS_PREFIX} 512 2048 NA"
    assert parse_download_progress(line) == (512.0, 2048.0)


def test_parse_download_progress_falls_back_to_estimate():
    # total_bytes is "NA" on streamed formats; the estimate keeps the bar alive.
    line = f"{DOWNLOAD_PROGRESS_PREFIX} 512 NA 4096"
    assert parse_download_progress(line) == (512.0, 4096.0)


def test_progress_ignores_nonfinite_and_invalid_fields():
    assert parse_download_progress(f"{DOWNLOAD_PROGRESS_PREFIX} nan 100 NA") is None
    assert parse_download_progress(f"{DOWNLOAD_PROGRESS_PREFIX} 10 inf 200") == (10.0, 200.0)
    assert parse_download_progress(f"{DOWNLOAD_PROGRESS_PREFIX}extra 10 100 NA") is None


def test_decode_text_falls_back_for_non_text_codec():
    from core.net import decode_text_bytes

    assert decode_text_bytes("字幕".encode(), "base64") == "字幕"


@pytest.mark.parametrize("url", ["https:///news", "https://example.com:wrong/news", "https://[broken/news"])
def test_check_url_safety_reports_malformed_urls_even_when_private_network_enabled(monkeypatch, url):
    from core.net import check_url_safety

    monkeypatch.setenv("VIDSIGHT_ALLOW_PRIVATE_NETWORK", "1")
    with pytest.raises(VideoSummaryError, match="无效的 URL 地址"):
        check_url_safety(url)


def test_parse_download_progress_ignores_other_output():
    assert parse_download_progress("[download] Destination: video.mp4") is None
    assert parse_download_progress("") is None


def test_parse_download_progress_ignores_unknown_total():
    # Before yt-dlp knows the size there is nothing to draw a bar against.
    assert parse_download_progress(f"{DOWNLOAD_PROGRESS_PREFIX} 0 NA NA") is None


def test_run_command_with_progress_reports_and_succeeds():
    seen = []

    class FakeProcess:
        returncode = 0
        stdout = iter([
            "[download] Destination: video.mp4\n",
            f"{DOWNLOAD_PROGRESS_PREFIX} 50 100 NA\n",
            f"{DOWNLOAD_PROGRESS_PREFIX} 100 100 NA\n",
        ])
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def wait(self, timeout=None):
            return self.returncode

    with patch("core.net.subprocess.Popen", return_value=FakeProcess()):
        run_command_with_progress(["yt-dlp"], "下载视频失败", lambda a, b: seen.append((a, b)))

    assert seen == [(50.0, 100.0), (100.0, 100.0)]


def test_run_command_with_progress_raises_on_nonzero_exit():
    class FakeProcess:
        returncode = 1
        stdout = iter([])
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def wait(self, timeout=None):
            return self.returncode

    with patch("core.net.subprocess.Popen", return_value=FakeProcess()):
        with pytest.raises(VideoSummaryError, match="退出码 1"):
            run_command_with_progress(["yt-dlp"], "下载视频失败", lambda a, b: None)


def test_run_command_times_out_hung_subprocess():
    """A hung child (network stall, dead CDN) must be killed after the
    timeout instead of occupying its executor thread forever."""
    with pytest.raises(VideoSummaryError, match="超时"):
        run_command(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            "下载失败",
            timeout=0.5,
        )


def test_run_command_succeeds_within_timeout():
    run_command(
        [sys.executable, "-c", "print('ok')"],
        "下载失败",
        timeout=30,
    )


def test_run_command_with_progress_kills_stalled_process():
    """A child that stops emitting output (hung transfer) must be killed
    after stall_timeout instead of blocking forever — while a child that
    keeps producing progress lines is never killed for taking long."""
    stall_cmd = [
        sys.executable,
        "-c",
        "print(f'VSDLPROGRESS 10 100 NA', flush=True); import time; time.sleep(30)",
    ]
    with pytest.raises(VideoSummaryError, match="无输出"):
        run_command_with_progress(
            stall_cmd, "下载视频失败", lambda a, b: None, stall_timeout=0.5
        )


def test_run_command_with_progress_reaps_a_stalled_child_after_output_eof():
    process = MagicMock()
    process.stdout = iter([])
    process.wait.side_effect = [subprocess.TimeoutExpired("yt-dlp", 1), 0]
    with patch("core.net.subprocess.Popen", return_value=process):
        with pytest.raises(VideoSummaryError, match="无输出"):
            run_command_with_progress(["yt-dlp"], "下载视频失败", lambda *_: None, stall_timeout=1)
    assert process.wait.call_count == 2
    process.kill.assert_called_once()


def test_run_command_with_progress_survives_slow_but_active_process():
    """Stall detection is based on output, not total runtime: a process
    that keeps emitting progress lines runs to completion even if slow."""
    slow_cmd = [
        sys.executable,
        "-c",
        "import time\n"
        "for i in range(3):\n"
        "    print(f'VSDLPROGRESS {i} 3 NA', flush=True)\n"
        "    time.sleep(0.2)\n",
    ]
    seen = []
    run_command_with_progress(
        slow_cmd, "下载视频失败", lambda a, b: seen.append((a, b)), stall_timeout=1.0
    )
    assert seen == [(0.0, 3.0), (1.0, 3.0), (2.0, 3.0)]


def test_run_command_with_progress_kills_process_when_callback_raises():
    """A raising progress_callback must not leave the child running: the
    `with process:` exit would otherwise block waiting for the child's full
    30s sleep. Assert the error surfaces fast (child was killed)."""
    import time as _time

    cmd = [
        sys.executable,
        "-c",
        "import time\n"
        "print('VSDLPROGRESS 1 100 NA', flush=True)\n"
        "time.sleep(30)\n",
    ]

    def bad_callback(a, b):
        raise RuntimeError("ui gone")

    started = _time.monotonic()
    with pytest.raises(RuntimeError):
        run_command_with_progress(cmd, "下载视频失败", bad_callback, stall_timeout=20)
    elapsed = _time.monotonic() - started
    assert elapsed < 10, f"child was not killed on callback failure ({elapsed:.1f}s)"


def test_download_video_and_audio_stays_silent_without_callback(tmp_path):
    # No callback => original non-streaming runner, unchanged behaviour.
    with patch("core.net.run_command") as run_mock, \
         patch("core.net.run_command_with_progress") as stream_mock:
        (tmp_path / "video.mp4").write_bytes(b"x")
        download_video_and_audio("https://example.com/v", tmp_path)
    run_mock.assert_called_once()
    stream_mock.assert_not_called()


def test_download_video_and_audio_adds_progress_flags(tmp_path):
    with patch("core.net.run_command_with_progress") as stream_mock:
        (tmp_path / "video.mp4").write_bytes(b"x")
        download_video_and_audio("https://example.com/v", tmp_path, progress_callback=lambda a, b: None)
    command = stream_mock.call_args[0][0]
    assert "--newline" in command
    assert DOWNLOAD_PROGRESS_TEMPLATE in command
    # Options must stay before the "--" that precedes the trailing URL.
    assert command[-2:] == ["--", "https://example.com/v"]
    assert command.index("--newline") < command.index("--")


def test_stream_download_blocks_ssrf_redirect(monkeypatch, tmp_path):
    import urllib.request

    from core import VideoSummaryError
    from core.net import stream_download

    class _BadRedirectResp:
        headers = {}

        def geturl(self):
            return "http://127.0.0.1/secret.jpg"

        def read(self, n=-1):
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=30: _BadRedirectResp())
    with pytest.raises(VideoSummaryError, match="禁止访问"):
        stream_download("https://cdn.example.com/img.jpg", tmp_path / "out.jpg")


def test_decompress_bytes_x_gzip_bomb_and_feed_normalize():
    import gzip

    from core import VideoSummaryError
    from core.net import decompress_bytes
    from core.textproc import normalize_url

    payload = gzip.compress(b"hello world")
    assert decompress_bytes(payload, "x-gzip", max_bytes=1024) == b"hello world"
    bomb = gzip.compress(b"x" * 2048)
    with pytest.raises(VideoSummaryError, match="大小限制"):
        decompress_bytes(bomb, "x-gzip", max_bytes=1024)

    assert normalize_url("feed:https://example.com/feed.xml") == "https://example.com/feed.xml"
    assert normalize_url("feed://example.com/feed.xml") == "https://example.com/feed.xml"
