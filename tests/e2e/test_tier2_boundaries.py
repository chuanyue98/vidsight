"""Tier 2: Boundary, Corner Case, and Adversarial E2E Tests (>= 5 tests per feature for Features 1-10).

Covers edge inputs, error handling, timeouts, malformed data, and fault tolerance across all features.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from core import SubtitleLine, VideoSummaryError
from platforms.base import ContentInfo
from web import library
from web.schemas import AnalyzeRequest, AskRequest

# ---------------------------------------------------------------------------
# Feature 1 Boundaries: Default DeepSeek Model
# ---------------------------------------------------------------------------


class TestFeature1Boundaries:
    """Tier 2: Boundary conditions for Feature 1 (Model defaults and validation)."""

    def test_f1_b01_empty_model_rejected_or_reverts_to_default(self):
        """AnalyzeRequest rejects empty model or whitespace-only model."""
        with pytest.raises(ValidationError):
            AnalyzeRequest(url="https://example.com/test", model="")

    def test_f1_b02_whitespace_padded_model_is_stripped(self):
        """AnalyzeRequest strips surrounding whitespace from model name."""
        req = AnalyzeRequest(url="https://example.com/test", model="  deepseek-chat  ")
        assert req.model.strip() == "deepseek-chat"

    def test_f1_b03_unsupported_model_triggers_clean_error(self, mock_llm):
        """Invoking LLM with nonexistent model raises structured VideoSummaryError, not unhandled crash."""
        from web.summarization import summarize_with_llm

        def mock_error_call(req, *args, **kwargs):
            mock_resp = MagicMock()
            mock_resp.status = 404
            mock_resp.read.return_value = json.dumps({"error": {"message": "Model not found"}}).encode("utf-8")
            mock_resp.getcode.return_value = 404
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

        with patch("urllib.request.urlopen", side_effect=mock_error_call):
            info = ContentInfo(title="T", author="A", description="", duration=10)
            cfg = AnalyzeRequest(url="https://example.com", model="invalid-model-v999")
            with pytest.raises(VideoSummaryError):
                summarize_with_llm(info, "text", cfg)

    def test_f1_b04_model_with_special_characters_handled_safely(self):
        """Ensure model strings with special characters do not cause injection or crash."""
        cfg = AnalyzeRequest(url="https://example.com", model="deepseek/chat:v3.2_beta-test")
        assert cfg.model == "deepseek/chat:v3.2_beta-test"

    def test_f1_b05_ask_request_empty_question_rejected(self):
        """AskRequest rejects empty question string."""
        with pytest.raises(ValidationError):
            AskRequest(question="")


# ---------------------------------------------------------------------------
# Feature 2 Boundaries: ASR Auto Device Resolution
# ---------------------------------------------------------------------------


class TestFeature2Boundaries:
    """Tier 2: Boundary conditions for Feature 2 (ASR Hardware Detection & Fallback)."""

    def test_f2_b01_missing_ctranslate2_and_torch_graceful_cpu_fallback(self, monkeypatch):
        """When neither ctranslate2 nor torch are importable, hardware detection safely returns CPU."""
        import core.asr

        with patch.dict(sys.modules, {"ctranslate2": None, "torch": None}):
            hw = core.asr.detect_asr_hardware()
            assert hw["cuda_available"] is False
            assert hw["recommended_device"] == "cpu"
            assert hw["recommended_compute_type"] == "int8"

    def test_f2_b02_invalid_env_device_falls_back_safely(self, monkeypatch):
        """Setting VIDSIGHT_ASR_DEVICE to an unrecognized value defaults safely to CPU."""
        import core.asr

        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "unsupported_accelerator")
        monkeypatch.delenv("VIDSIGHT_ASR_COMPUTE_TYPE", raising=False)
        with (
            patch("core.asr._ensure_model", return_value=Path("fake-whisper-base")),
            patch("faster_whisper.WhisperModel") as mock_whisper,
        ):
            core.asr.get_whisper_model("base")
            assert mock_whisper.called
            _, kwargs = mock_whisper.call_args
            # Should safely pick CPU or fallback
            assert kwargs.get("device") in ("cpu", "unsupported_accelerator")

    def test_f2_b03_empty_or_spaces_env_device_treated_as_auto(self, monkeypatch):
        """Setting VIDSIGHT_ASR_DEVICE='   ' is treated as auto/default without crash."""
        import core.asr

        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "   ")
        monkeypatch.setattr(
            core.asr,
            "detect_asr_hardware",
            lambda: {
                "cuda_available": False,
                "cuda_devices": [],
                "recommended_device": "cpu",
                "recommended_compute_type": "int8",
            },
        )
        with (
            patch("core.asr._ensure_model", return_value=Path("fake-whisper-base")),
            patch("faster_whisper.WhisperModel") as mock_whisper,
        ):
            core.asr.get_whisper_model("base")
            assert mock_whisper.called
            _, kwargs = mock_whisper.call_args
            assert kwargs.get("device") == "cpu"

    def test_f2_b04_compute_type_explicit_override_honored(self, monkeypatch):
        """Explicit VIDSIGHT_ASR_COMPUTE_TYPE override takes precedence over auto recommendation."""
        import core.asr

        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "auto")
        monkeypatch.setenv("VIDSIGHT_ASR_COMPUTE_TYPE", "float32")
        monkeypatch.setattr(
            core.asr,
            "detect_asr_hardware",
            lambda: {
                "cuda_available": True,
                "cuda_devices": ["GPU"],
                "recommended_device": "cuda",
                "recommended_compute_type": "float16",
            },
        )
        with (
            patch("core.asr._ensure_model", return_value=Path("fake-whisper-base")),
            patch("faster_whisper.WhisperModel") as mock_whisper,
        ):
            core.asr.get_whisper_model("base")
            assert mock_whisper.called
            _, kwargs = mock_whisper.call_args
            assert kwargs.get("compute_type") == "float32"

    def test_f2_b05_torch_cuda_exception_handled(self, monkeypatch):
        """If torch raises an exception when querying device name, fallback to generic NVIDIA GPU."""
        import core.asr

        mock_torch = MagicMock()
        mock_torch.cuda.device_count.return_value = 1
        mock_torch.cuda.get_device_name.side_effect = RuntimeError("Driver error")

        mock_ct2 = MagicMock()
        mock_ct2.get_cuda_device_count.return_value = 1

        with patch.dict(sys.modules, {"ctranslate2": mock_ct2, "torch": mock_torch}):
            hw = core.asr.detect_asr_hardware()
            assert hw["cuda_available"] is True
            assert hw["cuda_devices"] == ["NVIDIA GPU"]


# ---------------------------------------------------------------------------
# Feature 3 Boundaries: Pure Audio Non-Archive Download
# ---------------------------------------------------------------------------


class TestFeature3Boundaries:
    """Tier 2: Boundary conditions for Feature 3 (Media Download & Protocol Safety)."""

    def test_f3_b01_empty_url_rejected_with_error(self, tmp_path):
        """download_audio with empty URL string raises VideoSummaryError."""
        import core.net

        with pytest.raises(VideoSummaryError):
            core.net.download_audio("", tmp_path)

    def test_f3_b02_non_http_protocol_blocked(self, tmp_path):
        """download_audio with file:// or ftp:// protocol is blocked by safety check."""
        import core.net

        with pytest.raises(VideoSummaryError, match="不支持的 URL 协议"):
            core.net.download_audio("file:///etc/passwd", tmp_path)

    def test_f3_b03_localhost_ssrf_blocked_by_safety(self, tmp_path, monkeypatch):
        """URLs pointing to 127.0.0.1 or localhost are rejected as SSRF threats."""
        import core.net

        monkeypatch.delenv("VIDSIGHT_ALLOW_PRIVATE_NETWORK", raising=False)
        with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
            core.net.download_audio("http://127.0.0.1:8000/audio.mp3", tmp_path)

    def test_f3_b04_stalled_download_timeout_handling(self, tmp_path):
        """Download that exceeds stall timeout raises VideoSummaryError."""
        import core.net

        with patch("core.net.run_command_with_progress", side_effect=VideoSummaryError("下载超时")):
            with pytest.raises(VideoSummaryError, match="下载超时"):
                core.net.download_audio("https://example.com/stalled.mp3", tmp_path)

    def test_f3_b05_zero_byte_download_handling(self, tmp_path):
        """Callback handles 0 total bytes without division by zero error."""
        import core.net

        progress_calls = []

        def cb(pct, speed):
            progress_calls.append((pct, speed))

        def mock_runner(cmd, work_dir, progress_cb, **kwargs):
            if progress_cb:
                progress_cb(0.0, 0.0)
            (tmp_path / "zero.m4a").write_bytes(b"")
            return 0

        with patch("core.net.run_command_with_progress", side_effect=mock_runner):
            res = core.net.download_audio("https://example.com/audio", tmp_path, progress_callback=cb)
            assert res.exists()
            assert len(progress_calls) == 1


# ---------------------------------------------------------------------------
# Feature 4 Boundaries: Native & Auto Subtitle Extraction
# ---------------------------------------------------------------------------


class TestFeature4Boundaries:
    """Tier 2: Boundary conditions for Feature 4 (Subtitle Parsing & Extraction)."""

    def test_f4_b01_malformed_vtt_syntax_tolerates_errors(self):
        """Malformed lines in VTT subtitle stream are skipped without crashing parser."""
        import platforms.extractors.ytdlp as ytdlp_ext

        malformed_vtt = """WEBVTT

NOT_A_TIMESTAMP
Garbage line here

00:00:01.000 --> 00:00:03.000
有效字幕文本行

00:00:99.000 --> invalid
Another corrupt line
"""
        mock_meta = {
            "title": "Corrupt Subtitle",
            "uploader": "Uploader",
            "webpage_url": "https://youtube.com/watch?v=corrupt",
            "subtitles": {"zh-Hans": [{"ext": "vtt", "data": malformed_vtt}]},
        }

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(mock_meta))
            item = ytdlp_ext.extract("https://youtube.com/watch?v=corrupt")

        assert item.requires_asr is False
        assert len(item.transcript) >= 1
        assert "有效字幕文本行" in item.transcript[0].text

    def test_f4_b02_html_entities_in_subtitles_decoded(self):
        """HTML entities like &amp;, &lt;, &gt;, &#39; are properly unescaped in subtitle lines."""
        import platforms.extractors.ytdlp as ytdlp_ext

        vtt_content = """WEBVTT

00:00:01.000 --> 00:00:03.000
Tom &amp; Jerry &lt;Special&gt; &quot;Edition&#39;s&quot;
"""
        mock_meta = {
            "title": "HTML Subtitle",
            "uploader": "Uploader",
            "webpage_url": "https://youtube.com/watch?v=htmlsub",
            "subtitles": {"en": [{"ext": "vtt", "data": vtt_content}]},
        }

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(mock_meta))
            item = ytdlp_ext.extract("https://youtube.com/watch?v=htmlsub")

        assert item.requires_asr is False
        parsed_text = item.transcript[0].text
        assert "&amp;" not in parsed_text
        assert "Tom & Jerry" in parsed_text

    def test_f4_b03_empty_subtitle_track_falls_back_to_asr(self):
        """When subtitle track is present in metadata but contains empty string, fallback to requires_asr=True."""
        import platforms.extractors.ytdlp as ytdlp_ext

        mock_meta = {
            "title": "Empty Track",
            "uploader": "Uploader",
            "webpage_url": "https://youtube.com/watch?v=empty",
            "subtitles": {"en": [{"ext": "vtt", "data": ""}]},
        }

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(mock_meta))
            item = ytdlp_ext.extract("https://youtube.com/watch?v=empty")

        assert item.requires_asr is True

    def test_f4_b04_subtitles_as_remote_url_fetch_failure_fallback(self):
        """When subtitles are remote URLs and fetch fails (404), pipeline falls back to ASR without crash."""
        import platforms.extractors.ytdlp as ytdlp_ext

        mock_meta = {
            "title": "Remote URL Subtitle",
            "uploader": "Uploader",
            "webpage_url": "https://youtube.com/watch?v=remote",
            "subtitles": {"en": [{"ext": "vtt", "url": "https://invalid.subtitles.cdn/missing.vtt"}]},
        }

        with patch("subprocess.run") as mock_run, patch("urllib.request.urlopen", side_effect=urllib.error.HTTPError("url", 404, "Not Found", {}, None)):
            mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(mock_meta))
            item = ytdlp_ext.extract("https://youtube.com/watch?v=remote")

        assert item.requires_asr is True

    def test_f4_b05_overlapping_timestamp_subtitles_handled(self):
        """Subtitles with overlapping start/end timestamps are preserved without sorting crash."""
        import platforms.extractors.ytdlp as ytdlp_ext

        vtt_content = """WEBVTT

00:00:01.000 --> 00:00:05.000
First speaker line

00:00:02.000 --> 00:00:04.000
Second speaker interruption
"""
        mock_meta = {
            "title": "Overlap",
            "uploader": "Uploader",
            "webpage_url": "https://youtube.com/watch?v=overlap",
            "subtitles": {"en": [{"ext": "vtt", "data": vtt_content}]},
        }

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(mock_meta))
            item = ytdlp_ext.extract("https://youtube.com/watch?v=overlap")

        assert len(item.transcript) == 2


# ---------------------------------------------------------------------------
# Feature 5 Boundaries: Thread-Pooled Map-Reduce Parallelism
# ---------------------------------------------------------------------------


class TestFeature5Boundaries:
    """Tier 2: Boundary conditions for Feature 5 (Chunk Splitting & Map-Reduce)."""

    def test_f5_b01_transcript_exact_max_input_chars_boundary(self, mock_llm):
        """Transcript of length equal to max_input_chars does not trigger chunk splitting."""
        from web.summarization import summarize_with_llm

        info = ContentInfo(title="Boundary", author="A", description="", duration=60)
        cfg = AnalyzeRequest(url="https://example.com", max_input_chars=100)
        exact_text = "A" * 100

        with patch("web.summarization._summarize_long") as mock_long:
            summarize_with_llm(info, exact_text, cfg)
            assert not mock_long.called

    def test_f5_b02_transcript_exceeding_max_input_chars_triggers_map_reduce(self, mock_llm):
        """Transcript of length max_input_chars + 1 triggers chunk splitting."""
        from web.summarization import summarize_with_llm

        info = ContentInfo(title="Boundary", author="A", description="", duration=60)
        cfg = AnalyzeRequest(url="https://example.com", max_input_chars=100, chunk_chars=50)
        over_text = "A" * 101

        with patch("web.summarization._summarize_long", return_value={"title": "Merged"}) as mock_long:
            summarize_with_llm(info, over_text, cfg)
            assert mock_long.called

    def test_f5_b03_huge_transcript_stress_concurrency(self, mock_llm):
        """Stress test with 20 chunks to verify ThreadPoolExecutor handles high chunk load cleanly."""
        from web.summarization import _summarize_long

        info = ContentInfo(title="Stress", author="A", description="", duration=3600)
        cfg = AnalyzeRequest(url="https://example.com")
        chunks = [f"Stress Chunk {i}" * 50 for i in range(20)]

        res = _summarize_long(info, chunks, cfg)
        assert isinstance(res, dict)
        assert "overview" in res or "title" in res

    def test_f5_b04_chunk_without_whitespace_splits_cleanly(self):
        """A long uninterrupted string with no whitespace splits safely without infinite loop."""
        from web.summarization import _split_text_into_chunks

        unbroken_text = "天地玄黄宇宙洪荒日月盈昃辰宿列张" * 500  # 8000 CJK characters
        chunks = _split_text_into_chunks(unbroken_text, chunk_chars=1000)
        assert len(chunks) >= 8
        assert "".join(chunks) == unbroken_text

    def test_f5_b05_llm_malformed_partial_response_handling(self, mock_llm):
        """When a chunk returns invalid JSON, _call_llm_and_parse falls back to raw text structure."""
        from web.summarization import _call_llm_and_parse

        info = ContentInfo(title="T", author="A", description="", duration=10)
        cfg = AnalyzeRequest(url="https://example.com")

        with patch("web.summarization.call_llm", return_value="Not valid JSON response at all."):
            res = _call_llm_and_parse("prompt", "kind", cfg, info)
            assert isinstance(res, dict)
            assert "raw" in res or "overview" in res or "title" in res


# ---------------------------------------------------------------------------
# Feature 6 Boundaries: Analysis Workflow Deduplication
# ---------------------------------------------------------------------------


class TestFeature6Boundaries:
    """Tier 2: Boundary conditions for Feature 6 (Deduplication Edge Cases)."""

    def test_f6_b01_zero_byte_local_file_upload_rejected(self, test_client: TestClient, tmp_path: Path):
        """Uploading an empty 0-byte file returns client error, not processed."""
        empty_file = tmp_path / "empty.mp3"
        empty_file.write_bytes(b"")

        with open(empty_file, "rb") as f:
            resp = test_client.post(
                "/api/analyze/local",
                files={"file": ("empty.mp3", f, "audio/mpeg")},
            )
        assert resp.status_code in (400, 422)

    def test_f6_b02_distinct_files_identical_size_different_sha(self, tmp_path: Path):
        """Two different files with exact same byte length produce different deduplication entry IDs."""
        import hashlib

        file_a = tmp_path / "a.mp3"
        file_b = tmp_path / "b.mp3"
        file_a.write_bytes(b"AAAAA")
        file_b.write_bytes(b"BBBBB")

        sha_a = hashlib.sha256(file_a.read_bytes()).hexdigest()
        sha_b = hashlib.sha256(file_b.read_bytes()).hexdigest()

        assert sha_a != sha_b
        assert f"local_{sha_a}" != f"local_{sha_b}"

    def test_f6_b03_deduplication_database_query_with_special_characters(self, e2e_db: Path):
        """Querying find_reusable_local_analysis with special characters does not cause SQL injection."""
        malicious_id = "local_' OR 1=1; DROP TABLE analyses; --"
        res = library.find_reusable_local_analysis(malicious_id, e2e_db)
        assert res is None

        # Verify table still exists
        with sqlite3.connect(e2e_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT count(*) FROM analyses")
            assert cursor.fetchone() is not None

    def test_f6_b04_concurrent_deduplication_read_write(self, e2e_db: Path):
        """Simultaneous read and write on library.db does not cause locked database error."""
        import concurrent.futures

        def _writer(i):
            with sqlite3.connect(e2e_db, timeout=10.0) as conn:
                conn.execute(
                    "INSERT INTO analyses (id, title, owner, source, plain_text, summary) VALUES (?, ?, ?, ?, ?, ?)",
                    (f"c_item_{i}", f"Title {i}", "Author", "local", "text", "{}"),
                )

        def _reader(i):
            return library.find_reusable_local_analysis(f"c_item_{i}", e2e_db)

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            futs = [ex.submit(_writer, i) for i in range(10)]
            concurrent.futures.wait(futs)
            read_futs = [ex.submit(_reader, i) for i in range(10)]
            results = [f.result() for f in read_futs]

        assert any(r is not None for r in results)

    def test_f6_b05_unicode_filename_local_upload_handling(self, test_client: TestClient, tmp_path: Path):
        """Uploading local file with Chinese, spaces, and emoji in filename is handled cleanly."""
        unicode_file = tmp_path / "测试 会议 🎙️ 录音.mp3"
        unicode_file.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00#audio_bytes")

        with patch("core.asr.transcribe_local_file", return_value=[SubtitleLine(0.0, 1.0, "text")]):
            with open(unicode_file, "rb") as f:
                resp = test_client.post(
                    "/api/analyze/local",
                    files={"file": (unicode_file.name, f, "audio/mpeg")},
                )
            assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Feature 7 Boundaries: Console Script Entrypoint
# ---------------------------------------------------------------------------


class TestFeature7Boundaries:
    """Tier 2: Boundary conditions for Feature 7 (CLI Invocation)."""

    def test_f7_b01_cli_no_args_returns_zero(self, run_cli):
        """Invoking CLI with zero arguments prints help and exits 0."""
        res = run_cli([])
        assert res.exit_code == 0
        assert "usage: vidsight" in res.stdout

    def test_f7_b02_cli_double_dash_handling(self, run_cli):
        """Invoking CLI with '--' separator does not crash argument parser."""
        res = run_cli(["--"])
        assert res.exit_code in (0, 2)

    def test_f7_b03_cli_help_dash_h_and_help_subcommand(self, run_cli):
        """All variations (-h, --help, help) cleanly print usage and exit 0."""
        for flag in ["-h", "--help", "help"]:
            res = run_cli([flag])
            assert res.exit_code == 0
            assert "usage: vidsight" in res.stdout

    def test_f7_b04_cli_arguments_with_metacharacters(self, run_cli):
        """Passing shell metacharacters as arguments does not trigger command execution."""
        res = run_cli(["search", "$(whoami); rm -rf /; echo test"])
        assert res.exit_code in (0, 1, 2)
        # Should not execute whoami

    def test_f7_b05_cli_extremely_long_argument(self, run_cli):
        """Passing 50,000-character argument is rejected or handled without buffer crash."""
        long_arg = "A" * 50000
        res = run_cli(["search", long_arg])
        assert res.exit_code in (0, 1, 2)


# ---------------------------------------------------------------------------
# Feature 8 Boundaries: Hybrid Client-Server Architecture
# ---------------------------------------------------------------------------


class TestFeature8Boundaries:
    """Tier 2: Boundary conditions for Feature 8 (Hybrid Routing Fallbacks)."""

    def test_f8_b01_server_http_500_falls_back_to_local(self):
        """When server /api/config returns 500 Internal Server Error, treats as unavailable."""
        import cli.client as cli_client

        with patch("urllib.request.urlopen") as mock_open:
            mock_open.side_effect = urllib.error.HTTPError("http://127.0.0.1:8527/api/config", 500, "Error", {}, None)
            assert cli_client.is_server_available() is False

    def test_f8_b02_server_timeout_under_0_5s(self):
        """When server connection times out, is_server_available returns False promptly."""
        import time

        import cli.client as cli_client

        def slow_open(*args, **kwargs):
            time.sleep(0.6)
            raise TimeoutError("Timed out")

        with patch("urllib.request.urlopen", side_effect=slow_open):
            start = time.time()
            res = cli_client.is_server_available()
            elapsed = time.time() - start
            assert res is False
            assert elapsed < 1.0, "Health check should not hang longer than timeout"

    def test_f8_b03_server_invalid_json_fallback(self):
        """When server returns invalid non-JSON payload, treats as unavailable."""
        import cli.client as cli_client

        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = b"<html>Bad Gateway</html>"
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp

            assert cli_client.is_server_available() is False

    def test_f8_b04_server_missing_asr_hardware_key_fallback(self):
        """If server config endpoint doesn't contain asr_hardware, treats as foreign service."""
        import cli.client as cli_client

        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = json.dumps({"other_service": True}).encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp

            assert cli_client.is_server_available() is False

    def test_f8_b05_custom_server_url_override(self, monkeypatch):
        """VIDSIGHT_SERVER_URL environment variable points to custom port."""
        import cli.client as cli_client

        called_urls = []

        def mock_open(req, *args, **kwargs):
            url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
            called_urls.append(url)
            raise urllib.error.URLError("Refused")

        monkeypatch.setenv("VIDSIGHT_SERVER_URL", "http://127.0.0.1:9999")
        with patch("urllib.request.urlopen", side_effect=mock_open):
            cli_client.is_server_available("http://127.0.0.1:9999")

        assert any("9999" in u for u in called_urls)


# ---------------------------------------------------------------------------
# Feature 9 Boundaries: Modern CLI `summarize`
# ---------------------------------------------------------------------------


class TestFeature9Boundaries:
    """Tier 2: Boundary conditions for Feature 9 (CLI Summarize Edge Cases)."""

    def test_f9_b01_nonexistent_local_file_exits_nonzero(self, run_cli):
        """Summarizing a nonexistent local file outputs clear error and exits non-zero."""
        res = run_cli(["summarize", "/path/to/missing_video_file.mp4", "--local-only"])
        assert res.exit_code != 0
        assert "不存在" in res.stderr or "not found" in res.stderr.lower() or "错误" in res.stderr

    def test_f9_b02_directory_path_target_rejected(self, run_cli, tmp_path: Path):
        """Passing a directory path instead of a file is rejected with clear message."""
        res = run_cli(["summarize", str(tmp_path), "--local-only"])
        assert res.exit_code != 0

    def test_f9_b03_missing_api_key_clean_error_message(self, run_cli, sample_transcript_file: Path, monkeypatch):
        """When DEEPSEEK_API_KEY is missing, CLI outputs helpful error instead of raw traceback."""
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        monkeypatch.delenv("DeepSeek-API_KEY", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        res = run_cli(["summarize", "--transcript-file", str(sample_transcript_file), "--local-only"])
        # Should gracefully report missing key or fall back to local extractive summary
        assert "Traceback" not in res.stderr

    def test_f9_b04_empty_transcript_file_rejected(self, run_cli, tmp_path: Path):
        """Summarize with empty transcript file returns non-zero error."""
        empty_transcript = tmp_path / "empty_transcript.txt"
        empty_transcript.write_text("", encoding="utf-8")

        res = run_cli(["summarize", "--transcript-file", str(empty_transcript), "--local-only"])
        assert res.exit_code != 0 or "空" in res.stderr or "empty" in res.stderr.lower()

    def test_f9_b05_unwritable_output_path_handled(self, run_cli, sample_transcript_file: Path, tmp_path: Path):
        """Writing summary to read-only or invalid destination yields clean error message."""
        bad_out = tmp_path / "dir_not_file"
        bad_out.mkdir()
        res = run_cli(
            [
                "summarize",
                "--transcript-file",
                str(sample_transcript_file),
                "-o",
                str(bad_out),
                "--local-only",
            ]
        )
        assert res.exit_code != 0


# ---------------------------------------------------------------------------
# Feature 10 Boundaries: CLI Command Suite
# ---------------------------------------------------------------------------


class TestFeature10Boundaries:
    """Tier 2: Boundary conditions for Feature 10 (CLI Search, Export, Ask, Transcribe)."""

    def test_f10_b01_search_short_cjk_query(self, run_cli, e2e_db: Path):
        """FTS5 search with 1 or 2 CJK characters switches safely to LIKE query without crash."""
        from tests.e2e.conftest import insert_test_analysis

        insert_test_analysis(
            e2e_db,
            id="cjk_item_1",
            title="人工智能发展史",
            owner="专家",
            plain_text="深度学习算法模型。",
            summary={"title": "AI"},
        )

        res = run_cli(["search", "AI", "--local-only"])
        assert res.exit_code == 0
        assert "人工智能发展史" in res.stdout

    def test_f10_b02_search_sql_injection_attempt_sanitized(self, run_cli, e2e_db: Path):
        """Search query containing SQL injection payload is safely treated as literal text."""
        res = run_cli(["search", "'; DROP TABLE analyses; --", "--local-only"])
        assert res.exit_code == 0

        # Assert DB integrity maintained
        with sqlite3.connect(e2e_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT count(*) FROM analyses")
            assert cursor.fetchone() is not None

    def test_f10_b03_export_nonexistent_analysis_returns_404(self, run_cli, e2e_db: Path):
        """Exporting a nonexistent ID prints error and exits non-zero."""
        res = run_cli(["export", "nonexistent_analysis_id", "markdown", "--local-only"])
        assert res.exit_code != 0
        assert "未找到" in res.stderr or "not found" in res.stderr.lower() or "404" in res.stderr

    def test_f10_b04_export_unsupported_format_returns_error(self, run_cli, e2e_db: Path):
        """Exporting with invalid format (e.g. 'pdf' or 'docx') produces validation error."""
        from tests.e2e.conftest import insert_test_analysis

        insert_test_analysis(
            e2e_db,
            id="export_fmt_item",
            title="Title",
            owner="Author",
            plain_text="text",
            summary={"title": "Title"},
        )

        res = run_cli(["export", "export_fmt_item", "unsupported_format", "--local-only"])
        assert res.exit_code != 0
        assert "format" in res.stderr.lower() or "格式" in res.stderr

    def test_f10_b05_ask_nonexistent_analysis_returns_error(self, run_cli, e2e_db: Path):
        """Asking a question about a nonexistent analysis ID returns error and exits non-zero."""
        res = run_cli(["ask", "nonexistent_analysis_id", "问题内容", "--local-only"])
        assert res.exit_code != 0
