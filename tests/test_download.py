from unittest.mock import MagicMock, PropertyMock, patch

import pytest

from cli.download import download_content, main


def _fake_yt_dlp_command():
    return ["yt-dlp"]


def _make_content_item(*, platform="douyin", title="Test Video",
                       source_url="https://www.douyin.com/video/123",
                       media_url=None):
    info = MagicMock()
    info.title = title
    item = MagicMock()
    item.platform = platform
    item.source_url = source_url
    item.media_url = media_url
    item.info = info
    return item


class TestDownloadContent:
    @patch("cli.download.run_command")
    @patch("cli.download.yt_dlp_command", side_effect=_fake_yt_dlp_command)
    @patch("cli.download.resolve_content")
    def test_success_with_media_url(self, mock_resolve, mock_ytdlp, mock_run):
        item = _make_content_item(media_url="https://cdn.example.com/video.mp4")
        mock_resolve.return_value = item

        download_content("https://www.douyin.com/video/123", "/tmp/out")

        mock_resolve.assert_called_once_with("https://www.douyin.com/video/123")
        mock_run.assert_called_once()
        args = mock_run.call_args[0][0]
        assert args[0] == "yt-dlp"
        assert "--no-playlist" in args
        assert args[-1] == "https://cdn.example.com/video.mp4"

    @patch("cli.download.run_command")
    @patch("cli.download.yt_dlp_command", side_effect=_fake_yt_dlp_command)
    @patch("cli.download.resolve_content")
    def test_success_without_media_url_falls_back_to_source(self, mock_resolve, mock_ytdlp, mock_run):
        item = _make_content_item(media_url=None)
        mock_resolve.return_value = item

        download_content("https://www.douyin.com/video/123", "/tmp/out")

        mock_run.assert_called_once()
        args = mock_run.call_args[0][0]
        assert args[-1] == "https://www.douyin.com/video/123"

    @patch("cli.download.run_command")
    @patch("cli.download.yt_dlp_command", side_effect=_fake_yt_dlp_command)
    @patch("cli.download.resolve_content")
    def test_resolve_exception_falls_back_to_raw_url(self, mock_resolve, mock_ytdlp, mock_run):
        mock_resolve.side_effect = ValueError("unsupported platform")

        download_content("https://example.com/raw", "/tmp/out")

        mock_run.assert_called_once()
        args = mock_run.call_args[0][0]
        assert args[-1] == "https://example.com/raw"

    @patch("cli.download.run_command")
    @patch("cli.download.yt_dlp_command", side_effect=_fake_yt_dlp_command)
    @patch("cli.download.resolve_content")
    def test_output_template_uses_dot_as_default(self, mock_resolve, mock_ytdlp, mock_run):
        item = _make_content_item()
        mock_resolve.return_value = item

        download_content("https://www.douyin.com/video/123")

        mock_run.assert_called_once()
        args = mock_run.call_args[0][0]
        tmpl = args[args.index("-o") + 1]
        assert "%(title)s.%(ext)s" in tmpl

    @patch("cli.download.sys")
    @patch("cli.download.run_command")
    @patch("cli.download.yt_dlp_command", side_effect=_fake_yt_dlp_command)
    @patch("cli.download.resolve_content")
    def test_run_command_exception_exits(self, mock_resolve, mock_ytdlp, mock_run, mock_sys):
        mock_resolve.return_value = _make_content_item()
        mock_run.side_effect = Exception("download failed")

        download_content("https://www.douyin.com/video/123", "/tmp/out")

        mock_sys.exit.assert_called_once_with(1)

    @patch("cli.download.run_command")
    @patch("cli.download.yt_dlp_command", side_effect=_fake_yt_dlp_command)
    @patch("cli.download.resolve_content")
    def test_creates_output_directory(self, mock_resolve, mock_ytdlp, mock_run, tmp_path):
        item = _make_content_item()
        mock_resolve.return_value = item

        out_dir = tmp_path / "nested" / "dir"
        download_content("https://www.douyin.com/video/123", str(out_dir))

        assert out_dir.exists()


class TestMain:
    @patch("cli.download.download_content")
    def test_parses_url_arg(self, mock_download):
        ret = main(["https://www.bilibili.com/video/BV1xx"])

        assert ret == 0
        mock_download.assert_called_once_with("https://www.bilibili.com/video/BV1xx", ".")

    @patch("cli.download.download_content")
    def test_parses_output_flag(self, mock_download):
        ret = main(["https://example.com/v", "-o", "/tmp/vids"])

        assert ret == 0
        mock_download.assert_called_once_with("https://example.com/v", "/tmp/vids")

    @patch("cli.download.download_content")
    def test_output_flag_long_form(self, mock_download):
        ret = main(["https://example.com/v", "--output", "/tmp/vids"])

        assert ret == 0
        mock_download.assert_called_once_with("https://example.com/v", "/tmp/vids")

    def test_missing_url_exits_with_error(self):
        with pytest.raises(SystemExit):
            main([])


