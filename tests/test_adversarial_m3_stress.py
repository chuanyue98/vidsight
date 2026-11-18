"""Adversarial stress-testing suite for Milestone 3 Iteration 2 (Remediation).

Empirical verification of:
1. `vidsight transcribe` mutual recursion prevention and server online delegation.
2. `transcribe_local_file` and `summarize` work_dir=None and uncreated work_dir handling.
3. Hybrid client-server fallback on network errors across all 6 CLI commands.
4. `payload` binding resilience when library.db persistence fails.
"""

from __future__ import annotations

import http.client
import json
import sqlite3
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

import cli.ask as ask_cmd
import cli.client as cli_client
import cli.export_cmd as export_cmd
import cli.list_cmd as list_cmd
import cli.search as search_cmd
import cli.summarize as summarize_cmd
import cli.transcribe as transcribe_cmd
import core.asr
from core.models import SubtitleLine
from web.library import init_db, save_analysis


@pytest.fixture
def test_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create an isolated test SQLite database."""
    db_file = tmp_path / "stress_test_library.db"
    monkeypatch.setenv("VIDSIGHT_DB_PATH", str(db_file))
    init_db(db_file)
    return db_file


@pytest.fixture
def seed_test_record(test_db: Path) -> dict:
    """Seed sample record for search, list, export, ask tests."""
    payload = {
        "video": {
            "id": "stress_rec_1",
            "title": "Quantum Computing Fundamentals",
            "owner": "Dr. Feynman",
            "owner_pic": None,
            "description": "Introduction to qubits, superposition, and quantum algorithms.",
            "pic": None,
            "duration": 1800,
            "source_url": "https://example.com/quantum_101",
            "embed_url": "",
            "source": "bilibili",
            "platform": "bilibili",
            "external_id": "BV1quantum",
            "media_url": "https://example.com/quantum.mp4",
            "images": [],
            "content_type": "video",
        },
        "transcript": {
            "plain_text": "Quantum computers leverage superposition and entanglement.",
            "timestamped_text": "[00:00:00] Quantum computers leverage superposition and entanglement.",
            "lines": [
                {"start": 0.0, "end": 4.5, "text": "Quantum computers leverage superposition and entanglement."}
            ],
            "blocks": None,
        },
        "summary": {
            "title": "Quantum Computing Fundamentals",
            "overview": "Overview of quantum state vectors and quantum gates.",
            "key_points": [
                "Superposition enables exponential state space representation.",
                "Entanglement provides non-classical correlation.",
            ],
            "chapter_outline": [
                {"timestamp": "00:00", "title": "Introduction", "summary": "Qubits and Hilbert spaces"}
            ],
            "keywords": ["quantum", "qubit", "entanglement"],
            "action_items": [],
        },
    }
    save_analysis(payload, test_db)
    return payload


# ==============================================================================
# Suite 1: Transcribe Command & Mutual Recursion Stress Tests
# ==============================================================================


class TestTranscribeRecursionAndOnlineStress:
    """Stress test `vidsight transcribe` with server online simulation."""

    def test_transcribe_mutual_recursion_call_depth(self, tmp_path: Path, capsys):
        """Simulate server online and verify recursion depth never exceeds 2 frames."""
        dummy_media = tmp_path / "lecture.mp3"
        dummy_media.write_bytes(b"mock audio bytes")

        mock_lines = [
            SubtitleLine(0.0, 3.0, "第一行转写文本"),
            SubtitleLine(3.0, 6.0, "第二行转写文本"),
        ]

        delegate_call_count = 0
        original_delegate = cli_client.delegate_api_call

        def counting_delegate(*args, **kwargs):
            nonlocal delegate_call_count
            delegate_call_count += 1
            if delegate_call_count > 2:
                raise RecursionError("Excessive recursive calls detected in delegate_api_call!")
            return original_delegate(*args, **kwargs)

        with patch("cli.transcribe.is_server_available", return_value=True), \
             patch("cli.client.is_server_available", return_value=True), \
             patch("cli.transcribe.delegate_api_call", side_effect=counting_delegate), \
             patch("core.asr.transcribe_local_file", return_value=mock_lines):

            rc = transcribe_cmd.main([str(dummy_media)])
            assert rc == 0
            out, err = capsys.readouterr()
            assert "第一行转写文本" in out
            assert "第二行转写文本" in out
            assert "maximum recursion depth" not in err
            # delegate_api_call must be called exactly once
            assert delegate_call_count == 1

    def test_transcribe_local_only_bypasses_server_check(self, tmp_path: Path, capsys):
        """--local-only and --no-server execute locally without calling delegate_api_call."""
        dummy_media = tmp_path / "meeting.wav"
        dummy_media.write_bytes(b"audio bytes")

        mock_lines = [SubtitleLine(0.0, 1.0, "本地转写无服务介入")]

        with patch("cli.client.delegate_api_call") as mock_delegate, \
             patch("core.asr.transcribe_local_file", return_value=mock_lines):

            # Test --local-only
            rc1 = transcribe_cmd.main([str(dummy_media), "--local-only"])
            assert rc1 == 0
            mock_delegate.assert_not_called()

            # Test --no-server
            rc2 = transcribe_cmd.main([str(dummy_media), "--no-server"])
            assert rc2 == 0
            mock_delegate.assert_not_called()

    def test_transcribe_all_output_formats_with_server_online(self, tmp_path: Path, capsys):
        """Test all output formats (text, srt, vtt, json) under simulated server online."""
        dummy_media = tmp_path / "speech.mp4"
        dummy_media.write_bytes(b"media container bytes")

        mock_lines = [
            SubtitleLine(1.0, 4.2, "Artificial intelligence research."),
            SubtitleLine(4.5, 8.0, "Deep neural architectures."),
        ]

        with patch("cli.transcribe.is_server_available", return_value=True), \
             patch("cli.client.is_server_available", return_value=True), \
             patch("core.asr.transcribe_local_file", return_value=mock_lines):

            # 1. Text format
            rc_txt = transcribe_cmd.main([str(dummy_media), "--format", "text"])
            assert rc_txt == 0
            out_txt, _ = capsys.readouterr()
            assert "Artificial intelligence research." in out_txt

            # 2. SRT format
            rc_srt = transcribe_cmd.main([str(dummy_media), "--format", "srt"])
            assert rc_srt == 0
            out_srt, _ = capsys.readouterr()
            assert "00:00:01,000 --> 00:00:04,200" in out_srt
            assert "Artificial intelligence research." in out_srt

            # 3. VTT format
            rc_vtt = transcribe_cmd.main([str(dummy_media), "--format", "vtt"])
            assert rc_vtt == 0
            out_vtt, _ = capsys.readouterr()
            assert "WEBVTT" in out_vtt
            assert "00:00:01.000 --> 00:00:04.200" in out_vtt

            # 4. JSON format
            rc_json = transcribe_cmd.main([str(dummy_media), "--format", "json"])
            assert rc_json == 0
            out_json, _ = capsys.readouterr()
            parsed_json = json.loads(out_json)
            assert len(parsed_json) == 2
            assert parsed_json[0]["text"] == "Artificial intelligence research."

    def test_transcribe_output_to_deeply_nested_file(self, tmp_path: Path):
        """Transcribe -o creates all non-existent parent directories."""
        dummy_media = tmp_path / "voice.m4a"
        dummy_media.write_bytes(b"m4a bytes")
        nested_out = tmp_path / "dir1" / "dir2" / "dir3" / "transcript.srt"

        mock_lines = [SubtitleLine(0.0, 2.0, "自动建目录测试")]
        with patch("cli.transcribe.is_server_available", return_value=True), \
             patch("cli.client.is_server_available", return_value=True), \
             patch("core.asr.transcribe_local_file", return_value=mock_lines):

            rc = transcribe_cmd.main([str(dummy_media), "--format", "srt", "-o", str(nested_out)])
            assert rc == 0
            assert nested_out.is_file()
            content = nested_out.read_text(encoding="utf-8")
            assert "自动建目录测试" in content

    def test_transcribe_missing_or_dir_target_exits_1_without_recursion(self, tmp_path: Path, capsys):
        """Simulate server online with invalid target paths, verifying exit code 1 and no recursion."""
        missing_file = tmp_path / "not_existing_audio.mp3"
        dir_target = tmp_path / "some_folder"
        dir_target.mkdir()

        with patch("cli.transcribe.is_server_available", return_value=True), \
             patch("cli.client.is_server_available", return_value=True):

            # Missing file
            rc1 = transcribe_cmd.main([str(missing_file)])
            assert rc1 == 1
            _, err1 = capsys.readouterr()
            assert "本地文件不存在" in err1

            # Directory as target
            rc2 = transcribe_cmd.main([str(dir_target)])
            assert rc2 == 1
            _, err2 = capsys.readouterr()
            assert "目标路径是一个目录" in err2


# ==============================================================================
# Suite 2: work_dir=None and Non-existent Directory Stress Tests
# ==============================================================================


class TestWorkDirHandlingStress:
    """Stress test `transcribe_local_file` and `summarize` with None and non-existent work_dir."""

    def test_transcribe_local_file_work_dir_none(self, tmp_path: Path):
        """transcribe_local_file with work_dir=None creates temporary dir without TypeError."""
        audio_file = tmp_path / "test_tone.wav"
        audio_file.write_bytes(b"WAV RIFF DUMMY")

        created_work_dir = None

        def mock_transcribe_audio(path, work_dir, *args, **kwargs):
            nonlocal created_work_dir
            created_work_dir = work_dir
            assert work_dir is not None
            assert isinstance(work_dir, Path)
            assert work_dir.is_dir()
            # simulate writing transcript into work_dir
            out_txt = work_dir / f"{path.stem}.txt"
            out_txt.write_text("转写结果", encoding="utf-8")
            return [SubtitleLine(0.0, 1.0, "转写结果")]

        with patch("core.asr.transcribe_audio", side_effect=mock_transcribe_audio):
            lines = core.asr.transcribe_local_file(audio_file, work_dir=None)
            assert len(lines) == 1
            assert lines[0].text == "转写结果"
            assert not created_work_dir.exists()

    def test_transcribe_local_file_deeply_nested_nonexistent_work_dir(self, tmp_path: Path):
        """transcribe_local_file creates multi-level non-existent work_dir."""
        audio_file = tmp_path / "test_tone.wav"
        audio_file.write_bytes(b"WAV RIFF DUMMY")
        nested_work_dir = tmp_path / "a" / "b" / "c" / "d" / "work"
        assert not nested_work_dir.exists()

        with patch("core.asr.get_whisper_model") as mock_whisper:
            fake_model = MagicMock()
            fake_segment = MagicMock()
            fake_segment.start = 0.0
            fake_segment.end = 2.0
            fake_segment.text = "深度目录自动创建转写"
            fake_info = MagicMock()
            fake_info.duration = 2.0
            fake_model.transcribe.return_value = ([fake_segment], fake_info)
            mock_whisper.return_value = fake_model

            lines = core.asr.transcribe_local_file(audio_file, work_dir=nested_work_dir)
            assert len(lines) == 1
            assert lines[0].text == "深度目录自动创建转写"
            assert nested_work_dir.is_dir()
            transcript_txt = nested_work_dir / "test_tone.txt"
            assert transcript_txt.is_file()
            assert "深度目录自动创建转写" in transcript_txt.read_text(encoding="utf-8")

    def test_transcribe_with_cloud_asr_work_dir_none_and_nested(self, tmp_path: Path):
        """transcribe_with_cloud_asr handles work_dir=None and nested path."""
        audio_file = tmp_path / "cloud_test.mp3"
        audio_file.write_bytes(b"dummy mp3")

        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            "segments": [{"start": 0.0, "end": 1.5, "text": "云端 ASR 文本"}]
        }
        fake_resp.raise_for_status = MagicMock()

        # 1. work_dir = None
        with patch("httpx.Client.post", return_value=fake_resp):
            lines = core.asr.transcribe_with_cloud_asr(
                audio_file,
                work_dir=None,
                language="zh",
                api_base="https://api.openai.com/v1",
                api_key="test-key",
            )
            assert len(lines) == 1
            assert lines[0].text == "云端 ASR 文本"

        # 2. work_dir = deeply nested nonexistent path
        nested = tmp_path / "cloud_nested" / "deep" / "dir"
        assert not nested.exists()
        with patch("httpx.Client.post", return_value=fake_resp):
            lines2 = core.asr.transcribe_with_cloud_asr(
                audio_file,
                work_dir=nested,
                language="zh",
                api_base="https://api.openai.com/v1",
                api_key="test-key",
            )
            assert len(lines2) == 1
            assert nested.is_dir()
            assert (nested / "cloud_test.txt").is_file()

    def test_cli_summarize_local_file_no_work_dir(self, tmp_path: Path, capsys):
        """CLI summarize with local audio file and work-dir omitted executes cleanly."""
        audio_file = tmp_path / "speech.wav"
        audio_file.write_bytes(b"RIFF dummy wav")

        mock_lines = [
            SubtitleLine(0.0, 3.0, "人工智能正在深刻改变科技产业。"),
            SubtitleLine(3.0, 6.0, "大模型具备强大的语义理解与生成能力。"),
        ]

        with patch("core.asr.transcribe_local_file", return_value=mock_lines):
            rc = summarize_cmd.main([str(audio_file), "--local-only"])
            assert rc == 0
            out, err = capsys.readouterr()
            assert "人工智能正在深刻改变科技产业" in out

    def test_cli_summarize_local_file_nested_work_dir(self, tmp_path: Path, capsys):
        """CLI summarize with non-existent --work-dir creates it and passes without error."""
        audio_file = tmp_path / "speech2.wav"
        audio_file.write_bytes(b"RIFF dummy wav")
        nested_work_dir = tmp_path / "sub1" / "sub2" / "work_space"
        assert not nested_work_dir.exists()

        mock_lines = [SubtitleLine(0.0, 2.0, "总结工作目录测试")]
        with patch("core.asr.transcribe_local_file", return_value=mock_lines):
            rc = summarize_cmd.main([str(audio_file), "--work-dir", str(nested_work_dir), "--local-only"])
            assert rc == 0
            assert nested_work_dir.is_dir()


# ==============================================================================
# Suite 3: Hybrid Fallback Stress Tests Across All Commands
# ==============================================================================


class TestHybridFallbackStress:
    """Stress test network drop/timeout/disconnection fallback across all commands."""

    @pytest.mark.parametrize(
        "network_exc",
        [
            urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")),
            http.client.RemoteDisconnected("Remote end closed connection without response"),
            TimeoutError("The read operation timed out"),
            ConnectionResetError("Connection reset by peer"),
            OSError("Network is unreachable"),
        ],
    )
    def test_delegate_api_call_returns_none_on_network_errors(self, network_exc):
        """delegate_api_call returns None (triggering local fallback) for all network errors."""
        with patch("urllib.request.urlopen", side_effect=network_exc):
            rc_list = cli_client.delegate_api_call("list", [])
            assert rc_list is None

            rc_search = cli_client.delegate_api_call("search", ["query"])
            assert rc_search is None

            rc_export = cli_client.delegate_api_call("export", ["rec1", "markdown"])
            assert rc_export is None

            rc_ask = cli_client.delegate_api_call("ask", ["rec1", "question?"])
            assert rc_ask is None

    @pytest.mark.parametrize(
        "httpx_exc",
        [
            httpx.ConnectError("Connection refused on 127.0.0.1:8527"),
            httpx.ReadTimeout("Server did not send data within 120s"),
            httpx.RemoteProtocolError("Server disconnected unexpectedly"),
        ],
    )
    def test_summarize_delegation_returns_none_on_httpx_connection_failures(self, httpx_exc):
        """Only failures establishing a connection may retry locally."""
        with patch("httpx.Client.stream", side_effect=httpx_exc):
            rc = cli_client.delegate_api_call("summarize", ["https://example.com/stream_drop"])
            assert rc is None if isinstance(httpx_exc, httpx.ConnectError) else rc == 1

    def test_search_fallback_to_local_when_connection_drops(self, test_db: Path, seed_test_record, capsys):
        """vidsight search falls back to local SQLite FTS5 search on connection drop."""
        with patch("cli.search.is_server_available", return_value=True), \
             patch("urllib.request.urlopen", side_effect=ConnectionResetError("Socket reset")):

            rc = search_cmd.main(["quantum"])
            assert rc == 0
            out, err = capsys.readouterr()
            assert "将降级为本地直接处理" in err
            assert "Quantum Computing Fundamentals" in out

    def test_list_fallback_to_local_when_connection_times_out(self, test_db: Path, seed_test_record, capsys):
        """vidsight list falls back to local database query on connection timeout."""
        with patch("cli.list_cmd.is_server_available", return_value=True), \
             patch("urllib.request.urlopen", side_effect=TimeoutError("Request timed out")):

            rc = list_cmd.main([])
            assert rc == 0
            out, err = capsys.readouterr()
            assert "将降级为本地直接处理" in err
            assert "Quantum Computing Fundamentals" in out

    def test_export_fallback_to_local_when_connection_refused(self, test_db: Path, seed_test_record, tmp_path: Path):
        """vidsight export falls back to local database export on server connection refused."""
        out_file = tmp_path / "quantum_export.md"
        with patch("cli.export_cmd.is_server_available", return_value=True), \
             patch("urllib.request.urlopen", side_effect=urllib.error.URLError("Connection refused")):

            rc = export_cmd.main(["stress_rec_1", "markdown", "-o", str(out_file)])
            assert rc == 0
            assert out_file.is_file()
            content = out_file.read_text(encoding="utf-8")
            assert "Quantum Computing Fundamentals" in content
            assert "Superposition enables exponential state space" in content

    def test_ask_fallback_to_local_when_connection_drops(self, test_db: Path, seed_test_record, capsys):
        """vidsight ask falls back to local LLM response on server drop."""
        with patch("cli.ask.is_server_available", return_value=True), \
             patch("urllib.request.urlopen", side_effect=http.client.RemoteDisconnected("Drop")), \
             patch("web.summarization.openai_chat_completion", return_value="量子叠加态允许同时计算多个状态。"):

            rc = ask_cmd.main(["stress_rec_1", "什么是量子叠加态?", "--api-key", "test-key"])
            assert rc == 0
            out, err = capsys.readouterr()
            assert "将降级为本地直接处理" in err
            assert "量子叠加态允许同时计算多个状态" in out

    def test_summarize_fallback_to_local_on_server_drop(self, tmp_path: Path, capsys):
        """vidsight summarize falls back to local extraction when server drops connection."""
        audio_input = tmp_path / "notes.mp3"
        audio_input.write_bytes(b"fake-audio-bytes")

        with patch("cli.summarize.is_server_available", return_value=True), \
             patch("httpx.Client.stream", side_effect=httpx.ConnectError("Server crashed")) as mock_stream, \
             patch("core.asr.transcribe_local_file", return_value=[SubtitleLine(0.0, 2.0, "深度强化学习策略梯度算法研究。")]):

            rc = summarize_cmd.main([str(audio_input)])
            assert rc == 0
            mock_stream.assert_called_once()
            out, err = capsys.readouterr()
            assert "将降级为本地直接处理" in err
            assert "深度强化学习策略梯度算法研究" in out

    def test_server_http_status_errors_do_not_fallback(self, capsys):
        """When server explicitly returns HTTP 404 or HTTP 500, exit code is 1 and no fallback."""
        # 1. Export 404
        fake_http_404 = urllib.error.HTTPError("http://127.0.0.1:8527", 404, "Not Found", {}, None)
        with patch("urllib.request.urlopen", side_effect=fake_http_404):
            rc_exp = cli_client.delegate_api_call("export", ["nonexistent_id", "markdown"])
            assert rc_exp == 1
            _, err = capsys.readouterr()
            assert "未找到分析记录" in err

        # 2. Summarize HTTP 500
        req = httpx.Request("POST", "http://127.0.0.1:8527/api/analyze")
        resp = httpx.Response(500, request=req)
        fake_status_500 = httpx.HTTPStatusError("Internal Server Error", request=req, response=resp)
        with patch("httpx.Client.stream", side_effect=fake_status_500):
            rc_sum = cli_client.delegate_api_call("summarize", ["https://example.com/bad"])
            assert rc_sum == 1
            _, err2 = capsys.readouterr()
            assert "服务端请求失败 (HTTP 500)" in err2


# ==============================================================================
# Suite 4: `payload` Unbound Error Resilience Stress Tests
# ==============================================================================


class TestPayloadUnboundResilienceStress:
    """Stress test `payload` unbound error in `cli/summarize.py` under broken DB states."""

    def test_payload_renders_markdown_when_db_path_is_impossible(self, tmp_path: Path, capsys):
        """When db_path cannot be created (/dev/null/impossible), payload is rendered as markdown."""
        txt_input = tmp_path / "meeting_notes.txt"
        txt_input.write_text("分布式系统共识算法 Paxos 与 Raft 对比。", encoding="utf-8")

        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        impossible_db = str(blocker / "cannot_create_dir" / "library.db")

        rc = summarize_cmd.main([
            "--transcript-file", str(txt_input),
            "--db-path", impossible_db,
            "--local-only",
        ])
        assert rc == 0
        out, err = capsys.readouterr()
        assert "Warning: 无法保存到知识库" in err
        assert "cannot access local variable 'payload'" not in err
        assert "UnboundLocalError" not in err
        assert "Paxos 与 Raft 对比" in out
        assert "# meeting_notes" in out

    def test_payload_renders_json_when_db_init_raises(self, tmp_path: Path, capsys):
        """When db init raises sqlite3.OperationalError, --format json still outputs valid JSON."""
        txt_input = tmp_path / "data_notes.txt"
        txt_input.write_text("向量数据库与语义检索技术实践。", encoding="utf-8")

        with patch("web.library.init_db", side_effect=sqlite3.OperationalError("disk I/O error")):
            rc = summarize_cmd.main([
                "--transcript-file", str(txt_input),
                "--format", "json",
                "--local-only",
            ])
            assert rc == 0
            out, err = capsys.readouterr()
            assert "Warning: 无法保存到知识库: disk I/O error" in err
            parsed_summary = json.loads(out)
            assert "title" in parsed_summary
            assert "overview" in parsed_summary

    def test_payload_renders_to_file_when_db_save_raises(self, tmp_path: Path):
        """When save_analysis fails, output file is still written successfully."""
        txt_input = tmp_path / "notes3.txt"
        txt_input.write_text("微服务架构服务网格治理演进。", encoding="utf-8")
        out_summary = tmp_path / "rendered_summary.md"

        with patch("web.library.save_analysis", side_effect=sqlite3.DatabaseError("database disk image is malformed")):
            rc = summarize_cmd.main([
                "--transcript-file", str(txt_input),
                "-o", str(out_summary),
                "--local-only",
            ])
            assert rc == 0
            assert out_summary.is_file()
            content = out_summary.read_text(encoding="utf-8")
            assert "微服务架构服务网格治理演进" in content
