from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from core.main import build_parser, main
from core.models import SubtitleLine, VideoSummaryError

# resolve_content is imported *inside* main(), so patch at the real source:
PATCH_RESOLVE = "platforms.resolve_content"


# ---------------------------------------------------------------------------
# build_parser
# ---------------------------------------------------------------------------

class TestBuildParser:
    def test_creates_parser(self):
        parser = build_parser()
        assert parser.prog == "vidsight summarize"

    @pytest.mark.parametrize(
        "args",
        [
            ["https://example.com/video"],
            ["--transcript-file", "foo.txt"],
            ["--bullets", "8"],
            ["--output", "out.md"],
            ["--no-asr"],
            ["--asr-model", "small"],
            ["--asr-language", "English"],
            ["--work-dir", "/tmp/work"],
            ["--keep-files"],
            ["https://example.com/v", "--output", "out.md", "--bullets", "5"],
        ],
    )
    def test_known_args(self, args):
        parser = build_parser()
        parsed = parser.parse_args(args)
        # smoke: no exception raised
        assert parsed is not None

    def test_unknown_arg_raises(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["--nonexistent"])


# ---------------------------------------------------------------------------
# main() — error paths
# ---------------------------------------------------------------------------

class TestMainNoArgs:
    def test_no_url_and_no_transcript_file_calls_parser_error(self):
        with pytest.raises(SystemExit):
            main([])

    def test_no_url_and_no_transcript_file_exit_code(self):
        with pytest.raises(SystemExit) as exc:
            main([])
        assert exc.value.code == 2


class TestMainVideoSummaryError:
    def test_resolve_content_raises_returns_1(self):
        with patch(PATCH_RESOLVE, side_effect=VideoSummaryError("bad url")):
            assert main(["https://example.com/v"]) == 1

    def test_empty_lines_raises_returns_1(self):
        content = _content_item(transcript=[])
        with patch(PATCH_RESOLVE, return_value=content), \
             patch("core.main.summarize", side_effect=VideoSummaryError("no text")):
            assert main(["https://example.com/v"]) == 1


class TestMainKeyboardInterrupt:
    def test_keyboard_interrupt_returns_130(self):
        with patch(PATCH_RESOLVE, side_effect=KeyboardInterrupt):
            assert main(["https://example.com/v"]) == 130


class TestMainNoAsr:
    def test_no_asr_with_requires_asr_returns_1(self):
        content = _content_item(requires_asr=True, transcript=None)
        with patch(PATCH_RESOLVE, return_value=content):
            assert main(["https://example.com/v", "--no-asr"]) == 1

    def test_no_asr_stderr_message(self, capsys):
        content = _content_item(requires_asr=True, transcript=None)
        with patch(PATCH_RESOLVE, return_value=content):
            main(["https://example.com/v", "--no-asr"])
        _err = capsys.readouterr().err
        assert "错误" in _err


# ---------------------------------------------------------------------------
# main() — transcript-file path
# ---------------------------------------------------------------------------

class TestMainTranscriptFile:
    def test_happy_path(self):
        lines = [SubtitleLine(0, 0, "hello world")]
        summary_result = {"bullets": ["hello"], "keywords": [], "outline": [], "chars": 11}
        with patch("core.main.load_transcript_file", return_value=lines) as mock_load, \
             patch("core.main.summarize", return_value=summary_result) as mock_sum, \
             patch("core.main.render_summary", return_value="# rendered") as mock_render:
            rc = main(["--transcript-file", "/fake/path.txt"])

        assert rc == 0
        mock_load.assert_called_once_with("/fake/path.txt")
        mock_sum.assert_called_once()
        mock_render.assert_called_once()

    def test_output_file(self, tmp_path):
        out = tmp_path / "summary.md"
        lines = [SubtitleLine(0, 0, "hello world")]
        summary_result = {"bullets": ["hello"], "keywords": [], "outline": [], "chars": 11}
        with patch("core.main.load_transcript_file", return_value=lines), \
             patch("core.main.summarize", return_value=summary_result), \
             patch("core.main.render_summary", return_value="# rendered\n"):
            rc = main(["--transcript-file", "/fake/path.txt", "--output", str(out)])

        assert rc == 0
        assert out.read_text(encoding="utf-8") == "# rendered\n\n"

    def test_stdout_when_no_output_flag(self, capsys):
        lines = [SubtitleLine(0, 0, "hello world")]
        summary_result = {"bullets": ["hello"], "keywords": [], "outline": [], "chars": 11}
        with patch("core.main.load_transcript_file", return_value=lines), \
             patch("core.main.summarize", return_value=summary_result), \
             patch("core.main.render_summary", return_value="# rendered\n"):
            rc = main(["--transcript-file", "/fake/path.txt"])

        assert rc == 0
        out, _ = capsys.readouterr()
        assert "# rendered" in out


# ---------------------------------------------------------------------------
# main() — URL path
# ---------------------------------------------------------------------------

class TestMainUrl:
    def test_happy_path_with_transcript(self):
        content = _content_item(requires_asr=False, transcript=[SubtitleLine(0, 5, "hello")])
        summary_result = {"bullets": ["hello"], "keywords": [], "outline": [], "chars": 5}
        with patch(PATCH_RESOLVE, return_value=content) as mock_resolve, \
             patch("core.main.summarize", return_value=summary_result) as mock_sum, \
             patch("core.main.render_summary", return_value="# rendered"):
            rc = main(["https://example.com/v"])

        assert rc == 0
        mock_resolve.assert_called_once_with("https://example.com/v")
        mock_sum.assert_called_once()

    def test_with_asr_fallback(self):
        content = _content_item(requires_asr=True, transcript=None)
        summary_result = {"bullets": ["hello"], "keywords": [], "outline": [], "chars": 5}
        with patch(PATCH_RESOLVE, return_value=content), \
             patch("core.main.transcribe_video_url", return_value=[SubtitleLine(0, 1, "transcribed")]) as mock_asr, \
             patch("core.main.summarize", return_value=summary_result), \
             patch("core.main.render_summary", return_value="# rendered"):
            rc = main(["https://example.com/v"])

        assert rc == 0
        mock_asr.assert_called_once()

    def test_asr_passes_work_dir_and_keep_files(self):
        content = _content_item(requires_asr=True, transcript=None)
        summary_result = {"bullets": ["hello"], "keywords": [], "outline": [], "chars": 5}
        with patch(PATCH_RESOLVE, return_value=content), \
             patch("core.main.transcribe_video_url", return_value=[SubtitleLine(0, 1, "t")]) as mock_asr, \
             patch("core.main.summarize", return_value=summary_result), \
             patch("core.main.render_summary", return_value="# rendered"):
            rc = main([
                "https://example.com/v",
                "--work-dir", "/tmp/work",
                "--keep-files",
            ])

        assert rc == 0
        mock_asr.assert_called_once_with(
            content.media_url or content.source_url,
            work_dir="/tmp/work",
            keep_files=True,
            model="base",
            language="Chinese",
        )

    def test_asr_passes_none_media_url(self):
        content = _content_item(requires_asr=True, transcript=None, media_url=None)
        summary_result = {"bullets": ["hello"], "keywords": [], "outline": [], "chars": 5}
        with patch(PATCH_RESOLVE, return_value=content), \
             patch("core.main.transcribe_video_url", return_value=[SubtitleLine(0, 1, "t")]) as mock_asr, \
             patch("core.main.summarize", return_value=summary_result), \
             patch("core.main.render_summary", return_value="# rendered"):
            rc = main(["https://example.com/v"])

        assert rc == 0
        mock_asr.assert_called_once_with(
            content.source_url,
            work_dir=None,
            keep_files=False,
            model="base",
            language="Chinese",
        )

    def test_custom_asr_model_and_language(self):
        content = _content_item(requires_asr=True, transcript=None)
        summary_result = {"bullets": ["hello"], "keywords": [], "outline": [], "chars": 5}
        with patch(PATCH_RESOLVE, return_value=content), \
             patch("core.main.transcribe_video_url", return_value=[SubtitleLine(0, 1, "t")]) as mock_asr, \
             patch("core.main.summarize", return_value=summary_result), \
             patch("core.main.render_summary", return_value="# rendered"):
            rc = main([
                "https://example.com/v",
                "--asr-model", "small",
                "--asr-language", "English",
            ])

        assert rc == 0
        mock_asr.assert_called_once_with(
            content.media_url or content.source_url,
            work_dir=None,
            keep_files=False,
            model="small",
            language="English",
        )

    def test_info_is_None_for_transcript_file(self):
        lines = [SubtitleLine(0, 0, "text")]
        summary_result = {"bullets": ["text"], "keywords": [], "outline": [], "chars": 4}
        with patch("core.main.load_transcript_file", return_value=lines), \
             patch("core.main.summarize", return_value=summary_result), \
             patch("core.main.render_summary", return_value="# rendered") as mock_render:
            rc = main(["--transcript-file", "/fake/path.txt"])

        assert rc == 0
        # info should be None for transcript-file path
        mock_render.assert_called_once_with(None, summary_result, "/fake/path.txt")

    def test_info_passed_to_render_summary(self):
        content = _content_item(requires_asr=False, transcript=[SubtitleLine(0, 1, "hi")])
        summary_result = {"bullets": ["hi"], "keywords": [], "outline": [], "chars": 2}
        with patch(PATCH_RESOLVE, return_value=content), \
             patch("core.main.summarize", return_value=summary_result), \
             patch("core.main.render_summary", return_value="# rendered") as mock_render:
            rc = main(["https://example.com/v"])

        assert rc == 0
        mock_render.assert_called_once_with(content.info, summary_result, content.source_url)

    def test_output_file_url_path(self, tmp_path):
        out = tmp_path / "summary.md"
        content = _content_item(requires_asr=False, transcript=[SubtitleLine(0, 1, "hi")])
        summary_result = {"bullets": ["hi"], "keywords": [], "outline": [], "chars": 2}
        with patch(PATCH_RESOLVE, return_value=content), \
             patch("core.main.summarize", return_value=summary_result), \
             patch("core.main.render_summary", return_value="# rendered\n"):
            rc = main(["https://example.com/v", "--output", str(out)])

        assert rc == 0
        assert out.read_text(encoding="utf-8") == "# rendered\n\n"


# ---------------------------------------------------------------------------
# main() — edge cases
# ---------------------------------------------------------------------------

class TestMainEdgeCases:
    def test_bullets_at_least_1(self):
        """--bullets 0 should be treated as 1."""
        lines = [SubtitleLine(0, 0, "hello")]
        with patch("core.main.load_transcript_file", return_value=lines), \
             patch("core.main.summarize") as mock_sum, \
             patch("core.main.render_summary", return_value=""):
            main(["--transcript-file", "/f.txt", "--bullets", "0"])
        # summarize gets max(1, 0) == 1
        actual_bullets = mock_sum.call_args[0][1]
        assert actual_bullets == 1

    def test_video_summary_error_message_on_stderr(self, capsys):
        with patch(PATCH_RESOLVE, side_effect=VideoSummaryError("broken")):
            main(["https://example.com/v"])
        _out, err = capsys.readouterr()
        assert "错误: broken" in err

    def test_keyboard_interrupt_message_on_stderr(self, capsys):
        with patch(PATCH_RESOLVE, side_effect=KeyboardInterrupt):
            main(["https://example.com/v"])
        _out, err = capsys.readouterr()
        assert "已中断" in err


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _content_item(
    requires_asr: bool = False,
    transcript: list[SubtitleLine] | None = None,
    media_url: str | None = "https://media.example.com/v.mp4",
) -> MagicMock:
    """Build a fake ContentItem-like object using a MagicMock so all attribute
    access works without importing the real dataclass."""
    info = MagicMock()
    info.title = "Test Video"
    info.author = "Tester"
    info.metadata = {}

    item = MagicMock()
    item.platform = "test"
    item.info = info
    item.source_url = "https://example.com/v"
    item.media_url = media_url
    item.transcript = transcript
    item.requires_asr = requires_asr
    return item
