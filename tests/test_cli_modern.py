"""Comprehensive modern CLI unit tests covering Features 7, 8, 9, and 10."""

from __future__ import annotations

import http.client
import json
import sqlite3
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

import cli.__main__ as cli_main
import cli.ask as ask_cmd
import cli.client as cli_client
import cli.export_cmd as export_cmd
import cli.extract_cmd as extract_cmd
import cli.list_cmd as list_cmd
import cli.search as search_cmd
import cli.summarize as summarize_cmd
import cli.transcribe as transcribe_cmd
import core.asr
from core.models import SubtitleLine
from platforms.base import ContentInfo, ContentItem
from web.library import init_db, save_analysis


def test_extract_markdown_preserves_article_blocks_and_srt_requires_cues(capsys):
    source = "https://example.com/article"
    image = "https://example.com/picture.png"
    item = ContentItem(
        platform="web", source_url=source,
        info=ContentInfo(title="Example", content_type="article"),
        images=[image],
        transcript=[SubtitleLine(0, 0, "Intro\nCitation\nConclusion")],
        blocks=[
            {"type": "heading", "level": 2, "text": "Intro"},
            {"type": "image", "src": image},
            {"type": "quote", "text": "Citation"},
            {"type": "text", "text": "Conclusion"},
        ],
    )
    with patch("platforms.extract_raw", return_value=item):
        assert extract_cmd.main([source, "--format", "markdown"]) == 0
        out = capsys.readouterr().out
        assert f"## Intro\n\n![]({image})\n\n> Citation\n\nConclusion" in out
        assert extract_cmd.main([source, "--format", "srt"]) == 1
        assert "没有带时间戳" in capsys.readouterr().err


@pytest.mark.parametrize("end", [0, 2.5])
def test_extract_markdown_preserves_native_and_ocr_text(end, capsys):
    url = "https://example.com/article"
    item = ContentItem(
        platform="web", source_url=url, info=ContentInfo(title="Example"),
        images=["https://example.com/scan.png"],
        transcript=[SubtitleLine(0, end, "Source paragraph")],
    )
    with (
        patch("platforms.extract_raw", return_value=item),
        patch("core.perception.enrich_with_ocr", return_value="Text from scan"),
    ):
        assert extract_cmd.main([url, "--format", "markdown", "--ocr"]) == 0
    out = capsys.readouterr().out
    assert out.count("Source paragraph") == 1
    assert out.count("Text from scan") == 1


def test_ask_server_http_error_with_incomplete_body_never_retries(capsys):
    response = MagicMock(closed=False)
    response.read.side_effect = http.client.IncompleteRead(b"partial")
    error = urllib.error.HTTPError("https://example.com", 500, "Failed", {}, response)
    with patch("urllib.request.urlopen", side_effect=error):
        assert cli_client.delegate_api_call("ask", ["id", "Question"]) == 1
    response.read.assert_called_once_with(2048)
    err = capsys.readouterr().err
    assert "HTTP 500" in err
    assert "降级" not in err


def test_local_summarize_retains_asr_files_when_requested(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    audio = tmp_path / "meeting.wav"
    audio.write_bytes(b"test audio")

    def transcribe(_file_path, work_dir, **kwargs):
        assert work_dir.is_dir()
        (work_dir / "meeting.txt").write_text("meeting notes", encoding="utf-8")
        return [SubtitleLine(0, 1, "meeting notes")]

    with (
        patch("cli.summarize.is_server_available") as probe,
        patch("core.asr.transcribe_local_file", side_effect=transcribe),
    ):
        assert summarize_cmd.main([str(audio), "--keep-files"]) == 0
    probe.assert_not_called()
    assert len(list((tmp_path / "video-summarizer-work").glob("*/meeting.txt"))) == 1


def test_remote_summarize_keeps_each_asr_run_separately(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    url = "https://example.com/video"
    item = ContentItem(
        platform="web", source_url=url, info=ContentInfo(title="Example"), requires_asr=True,
    )

    def transcribe(_url, work_dir, **kwargs):
        (work_dir / "audio.txt").write_text("retained notes", encoding="utf-8")
        return [SubtitleLine(0, 1, "retained notes")]

    with (
        patch("platforms.resolve_content", return_value=item),
        patch("core.asr.transcribe_video_url", side_effect=transcribe),
    ):
        assert summarize_cmd.main([url, "--keep-files"]) == 0
        assert summarize_cmd.main([url, "--keep-files"]) == 0
    assert len(list((tmp_path / "video-summarizer-work").glob("*/audio.txt"))) == 2


def test_ask_requires_api_key_for_custom_provider(seed_analysis, capsys):
    with patch("cli.ask.answer_question") as ask_model:
        result = ask_cmd.main([
            "test_video_1", "Question", "--local-only", "--api-base", "https://example.com/v1",
        ])
    assert result == 1
    ask_model.assert_not_called()
    assert "未配置 API Key" in capsys.readouterr().err


@pytest.fixture
def mock_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create an isolated test database and set VIDSIGHT_DB_PATH."""
    db_file = tmp_path / "cli_test_library.db"
    monkeypatch.setenv("VIDSIGHT_DB_PATH", str(db_file))
    init_db(db_file)
    return db_file


@pytest.fixture
def seed_analysis(mock_db: Path):
    """Seed sample analysis record into test database."""
    payload = {
        "video": {
            "id": "test_video_1",
            "title": "Modern Machine Learning Lecture",
            "owner": "Prof. Alan Turing",
            "owner_pic": None,
            "description": "Comprehensive overview of deep learning and reinforcement learning.",
            "pic": None,
            "duration": 3600,
            "source_url": "https://example.com/video/ml_101",
            "embed_url": "",
            "source": "youtube",
            "platform": "youtube",
            "external_id": "ml_101",
            "media_url": "https://example.com/video/ml_101.mp4",
            "images": [],
            "content_type": "video",
        },
        "transcript": {
            "plain_text": "Welcome to machine learning. Today we study deep neural networks and attention mechanisms.",
            "timestamped_text": "[00:00:00] Welcome to machine learning. [00:00:05] Today we study deep neural networks and attention mechanisms.",
            "lines": [
                {"start": 0.0, "end": 5.0, "text": "Welcome to machine learning."},
                {"start": 5.0, "end": 12.0, "text": "Today we study deep neural networks and attention mechanisms."},
            ],
            "blocks": None,
        },
        "summary": {
            "title": "Machine Learning Foundations",
            "overview": "Detailed overview of deep neural networks and transformers.",
            "key_points": [
                "Neural networks approximate continuous functions.",
                "Attention mechanisms allow long-range dependency modeling.",
            ],
            "chapter_outline": [
                {"timestamp": "00:00", "title": "Introduction", "summary": "Introductory remarks"}
            ],
            "keywords": ["neural networks", "deep learning", "attention"],
            "action_items": [],
        },
    }
    save_analysis(payload, mock_db)
    return payload


# ===========================================================================
# 1. Feature 7: Console Script Entry Point & Main Router Tests
# ===========================================================================


class TestCliMainRouter:
    def test_help_no_args(self, capsys):
        assert cli_main.main([]) == 0
        out, _ = capsys.readouterr()
        assert "usage: vidsight" in out
        assert "summarize" in out
        assert "transcribe" in out
        assert "search" in out
        assert "list" in out
        assert "export" in out
        assert "ask" in out

    def test_help_flags(self, capsys):
        for flag in ["-h", "--help", "help", "--"]:
            assert cli_main.main([flag]) == 0
            out, _ = capsys.readouterr()
            assert "usage: vidsight" in out

    def test_unknown_command_returns_2(self, capsys):
        assert cli_main.main(["unknown_cmd_xyz"]) == 2
        _, err = capsys.readouterr()
        assert "未知命令" in err

    @pytest.mark.parametrize(
        ("subcmd", "module_name", "target_func"),
        [
            ("summarize", "cli.__main__.summarize_main", ["--help"]),
            ("transcribe", "cli.__main__.transcribe_main", ["--help"]),
            ("search", "cli.__main__.search_main", ["query"]),
            ("list", "cli.__main__.list_main", ["--limit", "5"]),
            ("export", "cli.__main__.export_main", ["id1", "srt"]),
            ("ask", "cli.__main__.ask_main", ["id1", "q?"]),
            ("download", "cli.__main__.download_main", ["https://example.com"]),
            ("models", "cli.__main__.models_main", ["list"]),
        ],
    )
    def test_subcommand_dispatching(self, subcmd, module_name, target_func):
        with patch(module_name, return_value=0) as mock_dispatch:
            res = cli_main.main([subcmd, *target_func])
            assert res == 0
            mock_dispatch.assert_called_once_with(target_func)


# ===========================================================================
# 2. Feature 8: Hybrid Client-Server Architecture Tests
# ===========================================================================


class TestHybridClientServer:
    def test_get_server_url(self, monkeypatch):
        assert cli_client.get_server_url("http://localhost:9000/") == "http://localhost:9000"
        monkeypatch.setenv("VIDSIGHT_SERVER_URL", "http://127.0.0.1:8888/")
        assert cli_client.get_server_url() == "http://127.0.0.1:8888"
        monkeypatch.delenv("VIDSIGHT_SERVER_URL", raising=False)
        assert cli_client.get_server_url() == cli_client.DEFAULT_SERVER_URL

    def test_is_server_available_success(self):
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = json.dumps({"asr_hardware": {"device": "cuda"}}).encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp
            assert cli_client.is_server_available("http://127.0.0.1:8527") is True

    def test_is_server_available_failures(self):
        # Network error
        with patch("urllib.request.urlopen", side_effect=OSError("Refused")):
            assert cli_client.is_server_available() is False

        # Non-200 status
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 502
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp
            assert cli_client.is_server_available() is False

        # Missing asr_hardware
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = b'{"other": true}'
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp
            assert cli_client.is_server_available() is False

    def test_delegate_list_and_search(self, capsys):
        mock_payload = {
            "total": 1,
            "items": [
                {
                    "id": "delegated_1",
                    "title": "Delegated Analysis Title",
                    "source": "bilibili",
                    "duration": 120,
                    "created_at": "2026-11-10 12:00:00",
                }
            ],
        }
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = json.dumps(mock_payload).encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp

            # list
            rc = cli_client.delegate_api_call("list", ["--limit", "10"])
            assert rc == 0
            out, _ = capsys.readouterr()
            assert "Delegated Analysis Title" in out

            # search
            rc_search = cli_client.delegate_api_call("search", ["delegated", "--limit", "10"])
            assert rc_search == 0
            out_search, _ = capsys.readouterr()
            assert "Delegated Analysis Title" in out_search

    def test_delegate_export(self, tmp_path: Path):
        out_file = tmp_path / "delegated.md"
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = b"# Delegated Export Content\n"
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp

            rc = cli_client.delegate_api_call("export", ["item1", "markdown", "-o", str(out_file)])
            assert rc == 0
            assert out_file.read_text(encoding="utf-8") == "# Delegated Export Content\n"

    def test_delegate_ask(self, capsys):
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = json.dumps({"answer": "Delegated Answer"}).encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp

            rc = cli_client.delegate_api_call("ask", ["item1", "question?"])
            assert rc == 0
            out, _ = capsys.readouterr()
            assert "Delegated Answer" in out


# ===========================================================================
# 3. Feature 10: List, Search, Export, Ask, Transcribe Command Tests
# ===========================================================================


class TestCliListAndSearchCommands:
    def test_list_command_table_and_json(self, mock_db, seed_analysis, capsys):
        # Table output
        rc = list_cmd.main(["--local-only"])
        assert rc == 0
        out, _ = capsys.readouterr()
        assert "Modern Machine Learning Lecture" in out
        assert "test_video_1" in out

        # JSON output
        rc_json = list_cmd.main(["--json", "--local-only"])
        assert rc_json == 0
        out_json, _ = capsys.readouterr()
        parsed = json.loads(out_json)
        assert parsed["total"] >= 1
        assert parsed["items"][0]["id"] == "test_video_1"

    def test_search_command_matching_and_miss(self, mock_db, seed_analysis, capsys):
        # Match by text
        rc = search_cmd.main(["neural", "--local-only"])
        assert rc == 0
        out, _ = capsys.readouterr()
        assert "Modern Machine Learning Lecture" in out

        # Match by title keyword
        rc_title = search_cmd.main(["Machine", "--local-only"])
        assert rc_title == 0
        out_title, _ = capsys.readouterr()
        assert "Modern Machine Learning Lecture" in out_title

        # No match
        rc_miss = search_cmd.main(["quantum_physics_unrelated", "--local-only"])
        assert rc_miss == 0
        out_miss, _ = capsys.readouterr()
        assert "没有找到记录" in out_miss


class TestCliExportCommand:
    def test_export_all_formats(self, mock_db, seed_analysis, tmp_path: Path):
        for fmt, ext in [("markdown", ".md"), ("srt", ".srt"), ("vtt", ".vtt"), ("text", ".txt")]:
            out_file = tmp_path / f"exported{ext}"
            rc = export_cmd.main(["test_video_1", fmt, "-o", str(out_file), "--local-only"])
            assert rc == 0
            assert out_file.is_file()
            content = out_file.read_text(encoding="utf-8")
            assert len(content) > 0
            if fmt == "srt":
                assert "00:00:00,000 --> 00:00:05,000" in content
            elif fmt == "vtt":
                assert "WEBVTT" in content
            elif fmt == "markdown":
                assert "# Modern Machine Learning Lecture" in content

    def test_export_errors(self, mock_db, seed_analysis, capsys):
        # Unsupported format
        rc_fmt = export_cmd.main(["test_video_1", "pdf", "--local-only"])
        assert rc_fmt == 1
        _, err = capsys.readouterr()
        assert "不支持的导出格式" in err

        # Nonexistent ID
        rc_id = export_cmd.main(["nonexistent_id", "markdown", "--local-only"])
        assert rc_id == 1
        _, err_id = capsys.readouterr()
        assert "未找到该分析记录" in err_id


class TestCliAskCommand:
    def test_ask_command_success(self, mock_db, seed_analysis, monkeypatch, capsys):
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-mock-key")
        with patch("web.summarization.openai_chat_completion", return_value="深度学习的核心优势在于自动特征提取。"):
            rc = ask_cmd.main(["test_video_1", "深度学习的核心优势是什么？", "--local-only"])
            assert rc == 0
            out, _ = capsys.readouterr()
            assert "自动特征提取" in out

    def test_ask_command_nonexistent_id(self, mock_db, capsys):
        rc = ask_cmd.main(["missing_id", "question?", "--local-only"])
        assert rc == 1
        _, err = capsys.readouterr()
        assert "未找到该分析记录" in err


class TestCliTranscribeCommand:
    def test_transcribe_local_file(self, tmp_path: Path, capsys):
        audio_file = tmp_path / "test_audio.mp3"
        audio_file.write_bytes(b"dummy audio content")

        mock_lines = [
            SubtitleLine(0.0, 3.0, "欢迎参加会议"),
            SubtitleLine(3.0, 6.0, "下面开始讨论技术方案"),
        ]
        with patch("core.asr.transcribe_local_file", return_value=mock_lines):
            rc = transcribe_cmd.main([str(audio_file), "--format", "srt", "--local-only"])
            assert rc == 0
            out, _ = capsys.readouterr()
            assert "00:00:00,000 --> 00:00:03,000" in out
            assert "欢迎参加会议" in out

    def test_transcribe_remote_url(self, capsys):
        mock_content = ContentItem(
            platform="youtube",
            info=ContentInfo(title="Web Video", author="Presenter", description="", duration=60),
            source_url="https://youtube.com/watch?v=sample",
            media_url="https://youtube.com/watch?v=sample",
            transcript=[SubtitleLine(0.0, 2.0, "Online subtitle text")],
            transcript_source="subtitle",
            requires_asr=False,
        )
        with patch("platforms.resolve_content", return_value=mock_content):
            rc = transcribe_cmd.main(["https://youtube.com/watch?v=sample", "--format", "text", "--local-only"])
            assert rc == 0
            out, _ = capsys.readouterr()
            assert "Online subtitle text" in out

    def test_transcribe_nonexistent_file(self, capsys):
        rc = transcribe_cmd.main(["/nonexistent/path/media.mp3", "--local-only"])
        assert rc == 1
        _, err = capsys.readouterr()
        assert "不存在" in err


# ===========================================================================
# 4. Feature 9: Modern Summarize Command Tests
# ===========================================================================


class TestCliSummarizeModern:
    def test_summarize_local_file_persists(self, mock_db, tmp_path: Path, capsys):
        media_file = tmp_path / "meeting_record.wav"
        media_file.write_bytes(b"wav media bytes")

        mock_lines = [
            SubtitleLine(0.0, 4.0, "第一阶段系统设计评审"),
            SubtitleLine(4.0, 8.0, "完成微服务拆分与接口定义"),
        ]
        with patch("core.asr.transcribe_local_file", return_value=mock_lines):
            rc = summarize_cmd.main([str(media_file), "--local-only"])
            assert rc == 0
            out, _ = capsys.readouterr()
            assert "meeting_record" in out

        # Verify persisted in database
        with sqlite3.connect(mock_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, title, plain_text FROM analyses WHERE title = 'meeting_record'")
            row = cursor.fetchone()
            assert row is not None
            assert "微服务拆分" in row[2]

    def test_summarize_transcript_file(self, mock_db, tmp_path: Path, capsys):
        txt_file = tmp_path / "lecture.txt"
        txt_file.write_text("这是文本讲义内容，涵盖人工智能与数据挖掘算法。\n第二段讨论分布式训练系统。", encoding="utf-8")

        rc = summarize_cmd.main(["--transcript-file", str(txt_file), "--local-only"])
        assert rc == 0
        out, _ = capsys.readouterr()
        assert "lecture" in out

        with sqlite3.connect(mock_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, title, plain_text FROM analyses WHERE title = 'lecture'")
            row = cursor.fetchone()
            assert row is not None
            assert "分布式训练系统" in row[2]

    def test_summarize_with_real_llm_call(self, mock_db, tmp_path: Path, monkeypatch, capsys):
        txt_file = tmp_path / "ai_symposium.txt"
        txt_file.write_text("研讨会记录：大模型微调策略与长上下文优化。", encoding="utf-8")

        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-mock-key")
        mock_summary = {
            "title": "AI Symposium Summary",
            "overview": "研讨会重点讨论了大模型微调技术与长上下文处理。",
            "key_points": ["微调提升垂直领域性能", "长上下文优化加速检索"],
            "chapter_outline": [],
            "keywords": ["LLM", "Fine-tuning"],
            "action_items": [],
        }
        with patch("web.summarization.summarize_with_llm", return_value=mock_summary):
            rc = summarize_cmd.main(["--transcript-file", str(txt_file), "--local-only"])
            assert rc == 0
            out, _ = capsys.readouterr()
            assert "AI Symposium Summary" in out or "研讨会" in out

    def test_summarize_missing_target_exits_2(self):
        with pytest.raises(SystemExit) as exc:
            summarize_cmd.main(["--local-only"])
        assert exc.value.code == 2

    def test_summarize_nonexistent_file_exits_1(self, capsys):
        rc = summarize_cmd.main(["/nonexistent/missing_file.mp4", "--local-only"])
        assert rc == 1
        _, err = capsys.readouterr()
        assert "不存在" in err or "not found" in err.lower()


# ===========================================================================
# 5. Milestone 3 Iteration 2 Remediation & Regression Tests
# ===========================================================================


class TestM3RemediationRegressions:
    @pytest.mark.parametrize("options", [[], ["--local-only"], ["--no-server"]])
    def test_transcribe_does_not_probe_server(self, options, tmp_path: Path, capsys):
        audio_file = tmp_path / "voice_memo.mp3"
        audio_file.write_bytes(b"mock voice data")

        mock_lines = [SubtitleLine(0.0, 2.5, "本地转写测试通过")]
        with (
            patch("urllib.request.urlopen") as probe,
            patch("core.asr.transcribe_local_file", return_value=mock_lines),
        ):
            assert transcribe_cmd.main([str(audio_file), *options]) == 0
        probe.assert_not_called()
        assert "本地转写测试通过" in capsys.readouterr().out

    def test_transcribe_and_summarize_without_work_dir(self, tmp_path: Path, mock_db: Path, capsys):
        """Calling summarize and transcribe without --work-dir does not raise NoneType TypeError."""
        audio_file = tmp_path / "meeting_audio.wav"
        audio_file.write_bytes(b"riff wav bytes")

        # Directly verify transcribe_local_file works with work_dir=None
        with patch("core.asr.transcribe_audio", return_value=[SubtitleLine(0.0, 1.0, "本地音频转写")]) as mock_ta:
            lines = core.asr.transcribe_local_file(audio_file, work_dir=None)
            assert len(lines) == 1
            # The wrapper owns and cleans the generated working directory.
            passed_work_dir = mock_ta.call_args[0][1]
            assert isinstance(passed_work_dir, Path)
            assert not passed_work_dir.exists()

        # Test CLI summarize with work_dir=None
        with patch("core.asr.transcribe_local_file", return_value=[SubtitleLine(0.0, 2.0, "总结内容")]):
            rc_sum = summarize_cmd.main([str(audio_file), "--local-only"])
            assert rc_sum == 0

        # Test CLI transcribe with uncreated --work-dir
        new_work_dir = tmp_path / "auto_created_sub_dir"
        with patch("core.asr.transcribe_local_file", return_value=[SubtitleLine(0.0, 2.0, "转写内容")]):
            rc_trans = transcribe_cmd.main([str(audio_file), "--work-dir", str(new_work_dir), "--local-only"])
            assert rc_trans == 0
            assert new_work_dir.is_dir()

    def test_payload_unbound_error_prevented_when_db_init_fails(self, tmp_path: Path, capsys):
        """If database persistence fails, summary markdown is still rendered without UnboundLocalError."""
        txt_file = tmp_path / "notes.txt"
        txt_file.write_text("项目复盘会议记录。", encoding="utf-8")

        # Target an invalid db directory whose parent path is a regular file
        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        bad_db_path = str(blocker / "impossible_dir" / "library.db")
        rc = summarize_cmd.main(["--transcript-file", str(txt_file), "--db-path", bad_db_path, "--local-only"])
        assert rc == 0
        out, err = capsys.readouterr()
        assert "Warning: 无法保存到知识库" in err
        assert "# notes" in out
        assert "项目复盘会议记录" in out

    def test_hybrid_fallback_on_server_failure(self, mock_db: Path, seed_analysis, tmp_path: Path, capsys):
        """When server delegation encounters connection drops or errors, CLI transparently falls back to local."""
        # 1. Search fallback
        with patch("cli.search.is_server_available", return_value=True), \
             patch("urllib.request.urlopen", side_effect=OSError("Server connection reset")):
            rc_search = search_cmd.main(["machine"])
            assert rc_search == 0
            out, err = capsys.readouterr()
            assert "将降级为本地直接处理" in err
            assert "Modern Machine Learning Lecture" in out

        # 2. List fallback
        with patch("cli.list_cmd.is_server_available", return_value=True), \
             patch("urllib.request.urlopen", side_effect=OSError("Server connection timeout")):
            rc_list = list_cmd.main([])
            assert rc_list == 0
            out_list, err_list = capsys.readouterr()
            assert "将降级为本地直接处理" in err_list
            assert "Modern Machine Learning Lecture" in out_list

        # 3. Export fallback
        export_out = tmp_path / "fallback_export.md"
        with patch("cli.export_cmd.is_server_available", return_value=True), \
             patch("urllib.request.urlopen", side_effect=OSError("Server dropped connection")):
            rc_exp = export_cmd.main(["test_video_1", "markdown", "-o", str(export_out)])
            assert rc_exp == 0
            assert export_out.is_file()
            assert "Modern Machine Learning Lecture" in export_out.read_text(encoding="utf-8")

        # 4. Ask fallback
        with patch("cli.ask.is_server_available", return_value=True), \
             patch("urllib.request.urlopen", side_effect=ConnectionRefusedError("Server unreachable")), \
             patch("web.summarization.openai_chat_completion", return_value="本地降级回答成功"):
            rc_ask = ask_cmd.main(["test_video_1", "问题?", "--api-key", "sk-mock"])
            assert rc_ask == 0
            out_ask, err_ask = capsys.readouterr()
            assert "将降级为本地直接处理" in err_ask
            assert "本地降级回答成功" in out_ask

        # 5. Summarize fallback
        audio_file = tmp_path / "fallback_input.mp3"
        audio_file.write_bytes(b"fake-audio-bytes")
        with patch("cli.summarize.is_server_available", return_value=True), \
             patch("httpx.Client.stream", side_effect=httpx.ConnectError("Server closed socket")) as mock_stream, \
             patch("core.asr.transcribe_local_file", return_value=[SubtitleLine(0.0, 2.0, "降级总结文本内容。")]):
            rc_sum = summarize_cmd.main([str(audio_file)])
            assert rc_sum == 0
            mock_stream.assert_called_once()
            out_sum, err_sum = capsys.readouterr()
            assert "将降级为本地直接处理" in err_sum
            assert "降级总结文本内容" in out_sum

    def test_summarize_sse_error_exits_1(self, capsys):
        """Server SSE error payload exits with code 1 and prints error message."""
        mock_stream = MagicMock()
        mock_stream.__enter__.return_value = mock_stream
        mock_stream.iter_lines.return_value = ["data: {\"error\": \"Remote transcription failed\"}"]

        with patch("httpx.Client.stream", return_value=mock_stream):
            rc = cli_client.delegate_api_call("summarize", ["https://example.com/failed"])
            assert rc == 1
            _, err = capsys.readouterr()
            assert "Remote transcription failed" in err

    def test_summarize_sse_empty_summary_exits_1(self, capsys):
        """Server stream finishing without summary returns code 1."""
        mock_stream = MagicMock()
        mock_stream.__enter__.return_value = mock_stream
        mock_stream.iter_lines.return_value = ["data: {\"stage\": \"done\", \"message\": \"finished\"}"]

        with patch("httpx.Client.stream", return_value=mock_stream):
            rc = cli_client.delegate_api_call("summarize", ["https://example.com/no_summary"])
            assert rc == 1
            _, err = capsys.readouterr()
            assert "未返回有效总结内容" in err

    def test_option_parity_search_offset(self):
        """Delegated search includes offset parameter in query string."""
        captured_urls = []

        def mock_open(req, *args, **kwargs):
            captured_urls.append(req.full_url)
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = json.dumps({"items": []}).encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            return mock_resp

        with patch("urllib.request.urlopen", side_effect=mock_open):
            rc = cli_client.delegate_api_call("search", ["keyword", "--limit", "15", "--offset", "30"])
            assert rc == 0
            assert "offset=30" in captured_urls[0]
            assert "limit=15" in captured_urls[0]

    def test_option_parity_ask_api_base(self):
        """Delegated ask includes custom api_base in request body."""
        captured_payloads = []

        def mock_open(req, *args, **kwargs):
            captured_payloads.append(json.loads(req.data.decode("utf-8")))
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = json.dumps({"answer": "42"}).encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            return mock_resp

        with patch("urllib.request.urlopen", side_effect=mock_open):
            rc = cli_client.delegate_api_call("ask", ["item1", "question?", "--api-base", "https://custom.ai/v1"])
            assert rc == 0
            assert captured_payloads[0]["api_base"] == "https://custom.ai/v1"

    def test_option_parity_summarize_format_json(self, capsys):
        """Delegated summarize with --format json produces valid JSON output."""
        mock_stream = MagicMock()
        mock_stream.__enter__.return_value = mock_stream
        mock_stream.iter_lines.return_value = [
            'data: {"done": true, "payload": {"video": {"title": "JSON Summary"}, "summary": {"title": "JSON Summary", "overview": "Overview text"}}}'
        ]

        with patch("httpx.Client.stream", return_value=mock_stream):
            rc = cli_client.delegate_api_call("summarize", ["https://example.com/item", "--format", "json"])
            assert rc == 0
            out, _ = capsys.readouterr()
            parsed = json.loads(out)
            assert parsed["title"] == "JSON Summary"

    def test_export_write_failure_does_not_fall_back_to_another_database(self, tmp_path, capsys):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b"# Remote record\n"
        with patch("urllib.request.urlopen", return_value=response):
            result = cli_client.delegate_api_call("export", ["item1", "markdown", "-o", str(tmp_path)])
        assert result == 1
        err = capsys.readouterr().err
        assert "写入文件失败" in err
        assert "降级" not in err

    def test_output_parent_dir_auto_created(self, tmp_path: Path):
        """Exporting to a nested non-existent directory creates all parent folders."""
        nested_out = tmp_path / "deep" / "nested" / "path" / "export.md"
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.read.return_value = b"# Nested Export\n"
        mock_resp.__enter__.return_value = mock_resp

        with patch("urllib.request.urlopen", return_value=mock_resp):
            rc = cli_client.delegate_api_call("export", ["item1", "markdown", "-o", str(nested_out)])
            assert rc == 0
            assert nested_out.is_file()
            assert nested_out.read_text(encoding="utf-8") == "# Nested Export\n"
