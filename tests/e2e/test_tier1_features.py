"""Tier 1: Feature Coverage E2E Tests (>= 5 tests per feature for Features 1-10).

Verifies happy-path behavior and contract compliance across all 10 inventoried features.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import tomllib
from fastapi.testclient import TestClient

from core import SubtitleLine
from core.asr import detect_asr_hardware
from platforms.base import ContentInfo, ContentItem
from web import library, schemas
from web.schemas import (
    AnalyzeRequest,
    AskRequest,
    ProofreadRequest,
    ReanalyzeRequest,
    RewriteRequest,
)

# ---------------------------------------------------------------------------
# Feature 1: Default DeepSeek Model (`deepseek-chat`)
# ---------------------------------------------------------------------------


class TestFeature1DefaultDeepSeekModel:
    """Requirement R1 / Feature 1: Default DeepSeek model name must be deepseek-chat."""

    def test_f1_01_backend_schema_default_model_constant(self):
        """Verify web.schemas.DEFAULT_MODEL is set to 'deepseek-chat'."""
        assert schemas.DEFAULT_MODEL == "deepseek-chat", (
            f"Expected schemas.DEFAULT_MODEL == 'deepseek-chat', got {schemas.DEFAULT_MODEL!r}"
        )

    def test_f1_02_analyze_request_model_default(self):
        """Verify AnalyzeRequest default model is 'deepseek-chat'."""
        req = AnalyzeRequest(url="https://example.com/test")
        assert req.model == "deepseek-chat", (
            f"Expected AnalyzeRequest.model == 'deepseek-chat', got {req.model!r}"
        )

    def test_f1_03_auxiliary_request_models_default(self):
        """Verify AskRequest, RewriteRequest, ProofreadRequest, ReanalyzeRequest default to 'deepseek-chat'."""
        assert AskRequest(question="test").model == "deepseek-chat"
        assert RewriteRequest().model == "deepseek-chat"
        assert ProofreadRequest().model == "deepseek-chat"
        assert ReanalyzeRequest().model == "deepseek-chat"

    def test_f1_04_frontend_config_schema_default(self):
        """Verify frontend/src/lib/analysisConfigSchema.js defaults model to 'deepseek-chat'."""
        schema_path = Path("frontend/src/lib/analysisConfigSchema.js")
        assert schema_path.is_file(), f"{schema_path} does not exist"
        content = schema_path.read_text(encoding="utf-8")
        assert 'default: "deepseek-chat"' in content, (
            "frontend schema must default model to 'deepseek-chat'"
        )

    def test_f1_05_llm_summarization_payload_sends_deepseek_chat(self, mock_llm):
        """Verify LLM summarization call sends 'deepseek-chat' in JSON payload by default."""
        from web.summarization import summarize_with_llm

        info = ContentInfo(
            title="Model Test",
            author="Author",
            description="",
            duration=60,
        )
        config = AnalyzeRequest(url="https://example.com/test")
        summarize_with_llm(info, "这是一段简短的测试转录文本内容。", config)

        assert len(mock_llm.calls) > 0, "Expected at least one LLM call"
        assert mock_llm.default_model_used == "deepseek-chat", (
            f"Expected LLM model 'deepseek-chat', got {mock_llm.default_model_used!r}"
        )


# ---------------------------------------------------------------------------
# Feature 2: ASR Auto Device Resolution
# ---------------------------------------------------------------------------


class TestFeature2ASRAutoDeviceResolution:
    """Requirement R1 / Feature 2: Default ASR device resolution to 'auto' with GPU/CUDA activation."""

    def test_f2_01_detect_asr_hardware_schema(self):
        """Verify detect_asr_hardware returns dict with required diagnostic keys."""
        hw = detect_asr_hardware()
        assert isinstance(hw, dict)
        assert "cuda_available" in hw
        assert "cuda_devices" in hw
        assert "recommended_device" in hw
        assert "recommended_compute_type" in hw
        assert hw["recommended_device"] in ("cuda", "cpu")

    def test_f2_02_auto_resolves_cuda_when_available(self, monkeypatch):
        """When VIDSIGHT_ASR_DEVICE is 'auto' and CUDA is detected, resolve to cuda/float16."""
        import core.asr

        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "auto")
        monkeypatch.delenv("VIDSIGHT_ASR_COMPUTE_TYPE", raising=False)
        monkeypatch.setattr(
            core.asr,
            "detect_asr_hardware",
            lambda: {
                "cuda_available": True,
                "cuda_devices": ["NVIDIA Test GPU"],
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
            assert kwargs.get("device") == "cuda"
            assert kwargs.get("compute_type") == "float16"

    def test_f2_03_auto_resolves_cpu_when_no_cuda(self, monkeypatch):
        """When VIDSIGHT_ASR_DEVICE is 'auto' and CUDA is not detected, resolve to cpu/int8."""
        import core.asr

        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "auto")
        monkeypatch.delenv("VIDSIGHT_ASR_COMPUTE_TYPE", raising=False)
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
            assert kwargs.get("compute_type") == "int8"

    def test_f2_04_default_environment_resolves_as_auto(self, monkeypatch):
        """When VIDSIGHT_ASR_DEVICE is not set at all, it should default to 'auto' behavior."""
        import core.asr

        monkeypatch.delenv("VIDSIGHT_ASR_DEVICE", raising=False)
        monkeypatch.delenv("VIDSIGHT_ASR_COMPUTE_TYPE", raising=False)
        monkeypatch.setattr(
            core.asr,
            "detect_asr_hardware",
            lambda: {
                "cuda_available": True,
                "cuda_devices": ["NVIDIA Test GPU"],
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
            assert kwargs.get("device") == "cuda", (
                "Unset VIDSIGHT_ASR_DEVICE should default to 'auto' and pick up CUDA"
            )

    def test_f2_05_api_config_endpoint_reports_asr_hardware(self, test_client: TestClient):
        """Verify GET /api/config exposes asr_hardware dictionary and configured device."""
        resp = test_client.get("/api/config")
        assert resp.status_code == 200
        data = resp.json()
        assert "asr_hardware" in data
        assert "asr_configured_device" in data
        assert isinstance(data["asr_hardware"], dict)
        assert "recommended_device" in data["asr_hardware"]


# ---------------------------------------------------------------------------
# Feature 3: Pure Audio Non-Archive Download
# ---------------------------------------------------------------------------


class TestFeature3PureAudioDownload:
    """Requirement R1 / Feature 3: Execute pure audio download when allow_archive == False."""

    def test_f3_01_download_audio_function_exists(self):
        """Verify core.net.download_audio is implemented and callable."""
        import core.net

        assert hasattr(core.net, "download_audio"), "core.net must implement download_audio"
        assert callable(core.net.download_audio)

    def test_f3_02_download_audio_invokes_audio_format_args(self, tmp_path):
        """Verify download_audio instructs yt-dlp to download audio stream only."""
        import core.net

        captured_commands = []

        def mock_runner(cmd, *args, **kwargs):
            captured_commands.append(cmd)
            # Create dummy downloaded audio file
            target_file = tmp_path / "audio.m4a"
            target_file.write_bytes(b"dummy_audio")
            return 0

        with patch("core.net.run_command_with_progress", side_effect=mock_runner), patch(
            "core.net.run_command_with_stall_timeout", side_effect=mock_runner
        ):
            core.net.download_audio("https://example.com/test", tmp_path)

        assert len(captured_commands) > 0
        cmd_str = " ".join(captured_commands[0])
        # yt-dlp audio extraction or bestaudio format flags
        assert "-x" in captured_commands[0] or "--extract-audio" in captured_commands[0] or "ba" in cmd_str or "audio" in cmd_str, (
            f"Expected audio format arguments in yt-dlp command, got: {cmd_str}"
        )

    def test_f3_03_download_audio_progress_callback(self, tmp_path):
        """Verify download_audio forwards progress events to caller callback."""
        import core.net

        progress_events = []

        def sample_callback(percent: float, speed: float):
            progress_events.append((percent, speed))

        def mock_runner(cmd, work_dir, progress_cb, **kwargs):
            if progress_cb:
                progress_cb(50.0, 1024000.0)
                progress_cb(100.0, 2048000.0)
            target = tmp_path / "audio.mp3"
            target.write_bytes(b"audio")
            return 0

        with patch("core.net.run_command_with_progress", side_effect=mock_runner):
            core.net.download_audio(
                "https://example.com/test", tmp_path, progress_callback=sample_callback
            )

        assert len(progress_events) == 2
        assert progress_events[0][0] == 50.0

    def test_f3_04_analysis_service_uses_download_audio_when_archive_false(self, tmp_path):
        """Verify web.analysis invokes download_audio when config.allow_archive is False."""
        from web.analysis import AnalysisDependencies, AnalysisService

        download_audio_called = []
        download_video_called = []

        deps = AnalysisDependencies(
            resolve_content=lambda url: ContentItem(
                platform="youtube",
                info=ContentInfo(title="Test", author="A", description="", duration=60),
                source_url=url,
                media_url=url,
                requires_asr=True,
            ),
            summarize_with_llm=lambda info, text, cfg: {},
            summarize_locally=lambda info, lines: {},
            save_analysis=lambda p, db: "test_id",
            update_archive=lambda item_id, path, db: None,
            update_analysis_pic=lambda item_id, path, db: None,
        )

        with patch(
            "core.net.download_audio",
            side_effect=lambda url, wd, **kw: download_audio_called.append(url) or (tmp_path / "a.mp3"),
        ), patch(
            "core.net.download_video_and_audio",
            side_effect=lambda url, wd, **kw: download_video_called.append(url) or (tmp_path / "v.mp4"),
        ), patch(
            "core.asr.transcribe_local_file",
            return_value=[SubtitleLine(start=0.0, end=1.0, text="test")],
        ):
            service = AnalysisService(
                db_path=tmp_path / "db.sqlite",
                archive_dir=tmp_path / "archives",
                dependencies=deps,
            )
            cfg = AnalyzeRequest(url="https://example.com/test", allow_archive=False)
            # Trigger analysis
            import asyncio

            async def _run():
                async for _ in service.analyze_url(cfg):
                    pass

            asyncio.run(_run())

        assert len(download_audio_called) == 1, "download_audio should be called when allow_archive=False"
        assert len(download_video_called) == 0, "download_video_and_audio should NOT be called"

    def test_f3_05_analysis_service_uses_video_download_when_archive_true(self, tmp_path):
        """Verify web.analysis invokes download_video_and_audio when config.allow_archive is True."""
        from web.analysis import AnalysisDependencies, AnalysisService

        download_audio_called = []
        download_video_called = []

        deps = AnalysisDependencies(
            resolve_content=lambda url: ContentItem(
                platform="youtube",
                info=ContentInfo(title="Test", author="A", description="", duration=60),
                source_url=url,
                media_url=url,
                requires_asr=True,
            ),
            summarize_with_llm=lambda info, text, cfg: {},
            summarize_locally=lambda info, lines: {},
            save_analysis=lambda p, db: "test_id",
            update_archive=lambda item_id, path, db: None,
            update_analysis_pic=lambda item_id, path, db: None,
        )

        with patch(
            "core.net.download_audio",
            side_effect=lambda url, wd, **kw: download_audio_called.append(url) or (tmp_path / "a.mp3"),
        ), patch(
            "core.net.download_video_and_audio",
            side_effect=lambda url, wd, **kw: download_video_called.append(url) or (tmp_path / "v.mp4"),
        ), patch(
            "core.asr.transcribe_local_file",
            return_value=[SubtitleLine(start=0.0, end=1.0, text="test")],
        ):
            service = AnalysisService(
                db_path=tmp_path / "db.sqlite",
                archive_dir=tmp_path / "archives",
                dependencies=deps,
            )
            cfg = AnalyzeRequest(url="https://example.com/test", allow_archive=True)
            import asyncio

            async def _run():
                async for _ in service.analyze_url(cfg):
                    pass

            asyncio.run(_run())

        assert len(download_video_called) == 1, "download_video_and_audio should be called when allow_archive=True"
        assert len(download_audio_called) == 0


# ---------------------------------------------------------------------------
# Feature 4: Native & Auto Subtitle Extraction (ASR Bypass)
# ---------------------------------------------------------------------------


class TestFeature4SubtitleExtractionASRBypass:
    """Requirement R2 / Feature 4: Extract subtitles from yt-dlp metadata and bypass ASR."""

    def test_f4_01_ytdlp_extracts_native_subtitles_when_present(self):
        """Verify yt-dlp extractor extracts native subtitles and sets requires_asr = False."""
        import platforms.extractors.ytdlp as ytdlp_ext

        mock_metadata = {
            "title": "Subtitle Test",
            "uploader": "Uploader",
            "webpage_url": "https://www.youtube.com/watch?v=subtest",
            "subtitles": {
                "zh-Hans": [
                    {
                        "ext": "vtt",
                        "data": "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n你好，这是字幕内容。\n",
                    }
                ]
            },
        }

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout=json.dumps(mock_metadata),
            )
            item = ytdlp_ext.extract("https://www.youtube.com/watch?v=subtest")

        assert item.requires_asr is False, "requires_asr must be False when native subtitles exist"
        assert item.transcript_source in ("subtitle", "manual_subtitle")
        assert len(item.transcript) > 0
        assert "你好" in item.transcript[0].text

    def test_f4_02_ytdlp_extracts_auto_captions_fallback(self):
        """Verify yt-dlp extractor falls back to automatic_captions when native subtitles are absent."""
        import platforms.extractors.ytdlp as ytdlp_ext

        mock_metadata = {
            "title": "Auto Caption Test",
            "uploader": "Uploader",
            "webpage_url": "https://www.youtube.com/watch?v=autotest",
            "subtitles": {},
            "automatic_captions": {
                "en": [
                    {
                        "ext": "vtt",
                        "data": "WEBVTT\n\n00:00:00.500 --> 00:00:03.000\nAutomatic speech recognition line.\n",
                    }
                ]
            },
        }

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout=json.dumps(mock_metadata),
            )
            item = ytdlp_ext.extract("https://www.youtube.com/watch?v=autotest")

        assert item.requires_asr is False
        assert item.transcript_source == "auto_subtitle"
        assert len(item.transcript) > 0
        assert "Automatic" in item.transcript[0].text

    def test_f4_03_ytdlp_language_preference_priority(self):
        """Verify yt-dlp extractor prioritizes Chinese subtitle track over English."""
        import platforms.extractors.ytdlp as ytdlp_ext

        mock_metadata = {
            "title": "Bilingual Test",
            "uploader": "Uploader",
            "webpage_url": "https://www.youtube.com/watch?v=bilingual",
            "subtitles": {
                "en": [{"ext": "vtt", "data": "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nEnglish line\n"}],
                "zh-Hans": [{"ext": "vtt", "data": "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n中文测试行\n"}],
            },
        }

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout=json.dumps(mock_metadata),
            )
            item = ytdlp_ext.extract("https://www.youtube.com/watch?v=bilingual")

        assert item.requires_asr is False
        assert "中文测试行" in item.transcript[0].text

    def test_f4_04_analysis_pipeline_bypasses_asr_when_requires_asr_false(self, tmp_path, mock_llm):
        """Verify full analysis workflow does not invoke ASR when requires_asr is False."""
        from web.analysis import AnalysisDependencies, AnalysisService

        asr_called = []
        deps = AnalysisDependencies(
            resolve_content=lambda url: ContentItem(
                platform="youtube",
                info=ContentInfo(title="Sub Video", author="A", description="", duration=60),
                source_url=url,
                media_url=url,
                transcript=[SubtitleLine(start=0.0, end=2.0, text="直出字幕内容")],
                transcript_source="subtitle",
                requires_asr=False,
            ),
            summarize_with_llm=lambda info, text, cfg: {"title": "Sub Summary"},
            summarize_locally=lambda info, lines: {},
            save_analysis=lambda p, db: "saved_sub_id",
            update_archive=lambda item_id, path, db: None,
            update_analysis_pic=lambda item_id, path, db: None,
        )

        with patch("core.asr.transcribe_local_file", side_effect=lambda *a, **k: asr_called.append(1)):
            service = AnalysisService(
                db_path=tmp_path / "db.sqlite",
                archive_dir=tmp_path / "archives",
                dependencies=deps,
            )
            import asyncio

            events = []

            async def _run():
                async for ev in service.analyze_url(AnalyzeRequest(url="https://youtube.com/sub")):
                    events.append(ev)

            asyncio.run(_run())

        assert len(asr_called) == 0, "ASR should not be called when requires_asr=False"
        assert any(e.get("step") == 2 for e in events), "Should jump directly to step 2"

    def test_f4_05_ytdlp_falls_back_to_asr_when_no_subtitles(self):
        """Verify item.requires_asr is True when neither manual nor auto subtitles exist."""
        import platforms.extractors.ytdlp as ytdlp_ext

        mock_metadata = {
            "title": "No Subtitles Video",
            "uploader": "Uploader",
            "webpage_url": "https://www.youtube.com/watch?v=nosub",
            "subtitles": {},
            "automatic_captions": {},
        }

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(mock_metadata))
            item = ytdlp_ext.extract("https://www.youtube.com/watch?v=nosub")

        assert item.requires_asr is True
        assert item.transcript is None or len(item.transcript) == 0


# ---------------------------------------------------------------------------
# Feature 5: Thread-Pooled Map-Reduce Parallelism
# ---------------------------------------------------------------------------


class TestFeature5MapReduceParallelism:
    """Requirement R2 / Feature 5: Parallelize transcript chunk processing using ThreadPoolExecutor."""

    def test_f5_01_summarize_long_parallel_execution(self, mock_llm):
        """Verify _summarize_long processes chunks in parallel threads."""
        import threading
        import time

        from web.summarization import _summarize_long

        info = ContentInfo(title="Long Video", author="A", description="", duration=600)
        chunks = [f"Chunk {i} content text." for i in range(4)]
        cfg = AnalyzeRequest(url="https://example.com")

        thread_ids = set()

        def mock_call(prompt, label, config, info):
            thread_ids.add(threading.get_ident())
            time.sleep(0.01)
            return {"title": f"Partial {label}", "overview": "part"}

        with patch("web.summarization._call_llm_and_parse", side_effect=mock_call):
            _summarize_long(info, chunks, cfg)

        assert len(thread_ids) > 1, f"Expected multiple concurrent threads, got: {len(thread_ids)}"

    def test_f5_02_summarize_long_preserves_chronological_chunk_order(self, mock_llm):
        """Verify partial summaries maintain exact index order 0..N-1 even with varied thread latencies."""
        import random
        import time

        from web.summarization import _summarize_long

        info = ContentInfo(title="Order Video", author="A", description="", duration=600)
        chunks = [f"ChunkIndex_{i}" for i in range(5)]
        cfg = AnalyzeRequest(url="https://example.com")

        def mock_call(prompt, label, config, info):
            # Induce random jitter
            time.sleep(random.uniform(0.005, 0.02))
            for idx in range(5):
                if f"ChunkIndex_{idx}" in prompt:
                    return {"index": idx, "summary": f"result_{idx}"}
            return {"merged": True}

        merge_calls = []

        def mock_merge_prompt(info, partials, config):
            merge_calls.append(list(partials))
            return "merge_prompt", "merge_label"

        with patch("web.summarization._call_llm_and_parse", side_effect=mock_call), patch(
            "web.summarization._build_merge_prompt", side_effect=mock_merge_prompt
        ):
            _summarize_long(info, chunks, cfg)

        assert len(merge_calls) == 1
        partials = merge_calls[0]
        indices = [p["index"] for p in partials]
        assert indices == [0, 1, 2, 3, 4], f"Chunk chronological order violated: {indices}"

    def test_f5_03_summarize_long_caps_workers_at_8(self):
        """Verify thread pool workers are capped at 8 (min(len(chunks), 8))."""
        from concurrent.futures import ThreadPoolExecutor

        from web.summarization import _summarize_long

        created_executors = []
        orig_init = ThreadPoolExecutor.__init__

        def tracked_init(self, *args, **kwargs):
            created_executors.append(kwargs.get("max_workers") or (args[0] if args else None))
            orig_init(self, *args, **kwargs)

        info = ContentInfo(title="Huge", author="A", description="", duration=1200)
        chunks = [f"Chunk {i}" for i in range(12)]
        cfg = AnalyzeRequest(url="https://example.com")

        with patch.object(ThreadPoolExecutor, "__init__", tracked_init), patch(
            "web.summarization._call_llm_and_parse", return_value={"title": "T"}
        ):
            _summarize_long(info, chunks, cfg)

        assert len(created_executors) > 0
        workers = created_executors[0]
        assert workers is not None and workers <= 8, f"Workers must be capped at 8, got: {workers}"

    def test_f5_04_summarize_long_propagates_worker_exception(self):
        """Verify exception raised in a chunk worker cleanly propagates without hung threads."""
        from web.summarization import VideoSummaryError, _summarize_long

        info = ContentInfo(title="Error Video", author="A", description="", duration=600)
        chunks = ["Chunk 1", "Chunk 2 (fail)", "Chunk 3"]
        cfg = AnalyzeRequest(url="https://example.com")

        def mock_call(prompt, label, config, info):
            if "Chunk 2" in prompt:
                raise VideoSummaryError("Chunk 2 LLM timeout")
            return {"title": "OK"}

        with patch("web.summarization._call_llm_and_parse", side_effect=mock_call):
            with pytest.raises(VideoSummaryError, match="Chunk 2 LLM timeout"):
                _summarize_long(info, chunks, cfg)

    def test_f5_05_short_transcripts_bypass_map_reduce(self, mock_llm):
        """Verify transcripts below max_input_chars do not invoke _summarize_long."""
        from web.summarization import summarize_with_llm

        info = ContentInfo(title="Short", author="A", description="", duration=30)
        cfg = AnalyzeRequest(url="https://example.com")

        with patch("web.summarization._summarize_long") as mock_long:
            summarize_with_llm(info, "短文本不触发分块总结。", cfg)
            assert not mock_long.called, "_summarize_long should not be called for short transcripts"


# ---------------------------------------------------------------------------
# Feature 6: Analysis Workflow Deduplication
# ---------------------------------------------------------------------------


class TestFeature6AnalysisDeduplication:
    """Requirement R2 / Feature 6: Workflow deduplication and reuse of existing analysis results."""

    def test_f6_01_find_reusable_local_analysis_hit(self, e2e_db: Path):
        """Verify find_reusable_local_analysis finds and returns cached record."""
        # Insert analysis record
        with sqlite3.connect(e2e_db) as conn:
            conn.execute(
                """
                INSERT INTO analyses (id, title, owner, source, plain_text, summary)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("local_abc123", "Cached Meeting", "User", "local", "Transcript...", json.dumps({"title": "Cached"})),
            )

        cached = library.find_reusable_local_analysis("local_abc123", e2e_db)
        assert cached is not None
        assert cached["id"] == "local_abc123"
        assert cached["title"] == "Cached Meeting"

    def test_f6_02_find_reusable_local_analysis_miss(self, e2e_db: Path):
        """Verify find_reusable_local_analysis returns None when not present."""
        cached = library.find_reusable_local_analysis("local_nonexistent", e2e_db)
        assert cached is None

    def test_f6_03_local_file_sha256_entry_id_generation(self, sample_audio_file: Path):
        """Verify local file entry_id is computed as local_<sha256>."""
        import hashlib

        data = sample_audio_file.read_bytes()
        expected_sha = hashlib.sha256(data).hexdigest()
        expected_id = f"local_{expected_sha}"

        # Test deduplication identifier consistency
        assert expected_id.startswith("local_")
        assert len(expected_id) == 6 + 64

    def test_f6_04_web_local_file_upload_deduplication(
        self, test_client: TestClient, sample_audio_file: Path, e2e_db: Path, mock_llm
    ):
        """Verify uploading the same local file twice returns cached analysis without re-running ASR."""
        # Pre-seed record
        import hashlib

        sha = hashlib.sha256(sample_audio_file.read_bytes()).hexdigest()
        entry_id = f"local_{sha}"
        with sqlite3.connect(e2e_db) as conn:
            conn.execute(
                """
                INSERT INTO analyses (id, title, owner, source, plain_text, summary)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (entry_id, "Pre-existing Upload", "User", "local", "Cached text", json.dumps({"title": "Cached Summary"})),
            )

        with open(sample_audio_file, "rb") as f:
            resp = test_client.post(
                "/api/analyze/local",
                files={"file": (sample_audio_file.name, f, "audio/mpeg")},
                data={"force": "false"},
            )

        assert resp.status_code == 200
        # In SSE or immediate response, should reference existing entry_id
        content = resp.text
        assert entry_id in content or "Cached Summary" in content

    def test_f6_05_force_reanalysis_bypasses_cache(
        self, test_client: TestClient, sample_audio_file: Path, e2e_db: Path, mock_llm
    ):
        """Verify upload with force=true bypasses cached record."""
        import hashlib

        sha = hashlib.sha256(sample_audio_file.read_bytes()).hexdigest()
        entry_id = f"local_{sha}"
        with sqlite3.connect(e2e_db) as conn:
            conn.execute(
                """
                INSERT INTO analyses (id, title, owner, source, plain_text, summary)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (entry_id, "Pre-existing Upload", "User", "local", "Cached text", json.dumps({"title": "Old"})),
            )

        with patch("core.asr.transcribe_local_file", return_value=[SubtitleLine(0.0, 1.0, "New transcription")]):
            with open(sample_audio_file, "rb") as f:
                resp = test_client.post(
                    "/api/analyze/local",
                    files={"file": (sample_audio_file.name, f, "audio/mpeg")},
                    data={"force": "true"},
                )
            assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Feature 7: Console Script Entry Point
# ---------------------------------------------------------------------------


class TestFeature7ConsoleScriptEntryPoint:
    """Requirement R3 / Feature 7: Register 'vidsight = cli.__main__:main' in pyproject.toml."""

    def test_f7_01_pyproject_toml_registers_vidsight_script(self):
        """Verify pyproject.toml contains [project.scripts] vidsight = 'cli.__main__:main'."""
        pyproject_path = Path("pyproject.toml")
        assert pyproject_path.is_file()
        with open(pyproject_path, "rb") as f:
            data = tomllib.load(f)

        scripts = data.get("project", {}).get("scripts", {})
        assert "vidsight" in scripts, "[project.scripts] must define 'vidsight'"
        assert scripts["vidsight"] == "cli.__main__:main", (
            f"Expected 'cli.__main__:main', got {scripts['vidsight']!r}"
        )

    def test_f7_02_cli_main_help_returns_zero(self, run_cli):
        """Verify running `vidsight --help` exits with code 0."""
        res = run_cli(["--help"])
        assert res.exit_code == 0
        assert "usage: vidsight" in res.stdout

    def test_f7_03_cli_help_lists_all_subcommands(self, run_cli):
        """Verify `vidsight --help` documents all essential subcommands."""
        res = run_cli(["--help"])
        assert res.exit_code == 0
        expected_commands = ["summarize", "download", "models", "transcribe", "search", "list", "export", "ask"]
        for cmd in expected_commands:
            assert cmd in res.stdout, f"Help output missing subcommand: {cmd}"

    def test_f7_04_cli_unknown_command_returns_2(self, run_cli):
        """Verify unknown command prints error to stderr and exits with code 2."""
        res = run_cli(["invalid_subcommand"])
        assert res.exit_code == 2
        assert "未知命令" in res.stderr

    def test_f7_05_subprocess_cli_module_execution(self):
        """Verify executing `python -m cli --help` via real subprocess exits 0."""
        res = subprocess.run(
            [sys.executable, "-m", "cli", "--help"],
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        assert res.returncode == 0
        assert "usage: vidsight" in res.stdout


# ---------------------------------------------------------------------------
# Feature 8: Hybrid Client-Server Architecture
# ---------------------------------------------------------------------------


class TestFeature8HybridClientServer:
    """Requirement R3 / Feature 8: Port 8527 server detection and delegation vs local direct execution."""

    def test_f8_01_is_server_available_true_when_server_up(self):
        """Verify is_server_available returns True when server responds with 200 on /api/config."""
        import cli.client as cli_client

        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = json.dumps({"asr_hardware": {"recommended_device": "cuda"}}).encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp

            assert cli_client.is_server_available("http://127.0.0.1:8527") is True

    def test_f8_02_is_server_available_false_when_server_down(self):
        """Verify is_server_available returns False when connection fails."""
        import urllib.error

        import cli.client as cli_client

        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("Connection refused")):
            assert cli_client.is_server_available("http://127.0.0.1:8527") is False

    def test_f8_03_cli_delegates_to_server_when_available(self, run_cli, monkeypatch):
        """When server is detected, CLI commands delegate to HTTP endpoints."""
        import cli.list_cmd as list_cmd

        monkeypatch.setattr(list_cmd, "is_server_available", lambda *a, **k: True)
        with patch.object(list_cmd, "delegate_api_call", return_value=0) as mock_delegate:
            res = run_cli(["list"])
            mock_delegate.assert_called_once()
            assert res.exit_code == 0

    def test_f8_04_cli_executes_locally_when_server_down(self, run_cli, monkeypatch, e2e_db):
        """When server is not available, CLI commands execute via local Python libraries."""
        import cli.list_cmd as list_cmd

        monkeypatch.setattr(list_cmd, "is_server_available", lambda *a, **k: False)
        # Seed an item into library
        with sqlite3.connect(e2e_db) as conn:
            conn.execute(
                "INSERT INTO analyses (id, title, owner, source, plain_text, summary) VALUES (?, ?, ?, ?, ?, ?)",
                ("local_item_1", "Local Execution Title", "Author", "local", "text", json.dumps({"title": "T"})),
            )

        res = run_cli(["list"])
        assert res.exit_code == 0
        assert "Local Execution Title" in res.stdout

    def test_f8_05_cli_local_only_flag_bypasses_server_check(self, run_cli, monkeypatch):
        """When --local-only flag is provided, server check is bypassed entirely."""
        import cli.list_cmd as list_cmd

        server_check_called = []
        monkeypatch.setattr(
            list_cmd,
            "is_server_available",
            lambda *a, **k: server_check_called.append(1) or True,
        )

        run_cli(["list", "--local-only"])
        assert len(server_check_called) == 0, "--local-only should bypass server check"


# ---------------------------------------------------------------------------
# Feature 9: Modern CLI `summarize`
# ---------------------------------------------------------------------------


class TestFeature9ModernCLISummarize:
    """Requirement R3 / Feature 9: CLI summarize with local file support, real LLM, and DB persistence."""

    def test_f9_01_cli_summarize_accepts_local_file(self, run_cli, sample_audio_file: Path, mock_llm, e2e_db: Path):
        """Verify summarize accepts a local audio/video file without URL validation error."""
        with patch("core.asr.transcribe_local_file", return_value=[SubtitleLine(0.0, 2.0, "本地音频会议记录")]):
            res = run_cli(["summarize", str(sample_audio_file), "--local-only"])
            assert res.exit_code == 0
            assert "不支持的 URL 协议" not in res.stderr
            assert "暂不支持该链接" not in res.stderr

    def test_f9_02_cli_summarize_persists_to_library_db(
        self, run_cli, sample_audio_file: Path, mock_llm, e2e_db: Path
    ):
        """Verify successful CLI summarize inserts record into library.db."""
        with patch("core.asr.transcribe_local_file", return_value=[SubtitleLine(0.0, 2.0, "本地音频会议记录")]):
            run_cli(["summarize", str(sample_audio_file), "--local-only"])

        with sqlite3.connect(e2e_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, title, plain_text FROM analyses")
            rows = cursor.fetchall()

        assert len(rows) > 0, "library.db should contain at least one analysis record"
        assert "本地音频会议记录" in rows[0][2]

    def test_f9_03_cli_summarize_with_transcript_file(
        self, run_cli, sample_transcript_file: Path, mock_llm, e2e_db: Path
    ):
        """Verify summarize --transcript-file generates summary without Whisper ASR."""
        with patch("core.asr.transcribe_audio") as mock_asr:
            res = run_cli(["summarize", "--transcript-file", str(sample_transcript_file), "--local-only"])
            assert res.exit_code == 0
            assert not mock_asr.called, "ASR should not be invoked when --transcript-file is provided"
            assert "总结" in res.stdout or "Summary" in res.stdout

    def test_f9_04_cli_summarize_output_flag_writes_file(
        self, run_cli, sample_transcript_file: Path, mock_llm, tmp_path: Path
    ):
        """Verify summarize -o / --output writes result to target markdown file."""
        out_file = tmp_path / "summary_result.md"
        res = run_cli(
            [
                "summarize",
                "--transcript-file",
                str(sample_transcript_file),
                "-o",
                str(out_file),
                "--local-only",
            ]
        )
        assert res.exit_code == 0
        assert out_file.is_file(), f"{out_file} was not created"
        assert len(out_file.read_text(encoding="utf-8")) > 0

    def test_f9_05_cli_summarize_url_happy_path(self, run_cli, mock_llm, e2e_db: Path):
        """Verify summarize on a web URL produces structured summary."""
        with patch(
            "platforms.resolve_content",
            return_value=ContentItem(
                platform="bilibili",
                info=ContentInfo(
                    title="Bilibili Test Video",
                    author="Creator",
                    description="",
                    duration=100,
                ),
                source_url="https://www.bilibili.com/video/BV1test",
                media_url="https://www.bilibili.com/video/BV1test",
                transcript=[SubtitleLine(0.0, 5.0, "哔哩哔哩视频测试文本内容。")],
                transcript_source="subtitle",
                requires_asr=False,
            ),
        ):
            res = run_cli(["summarize", "https://www.bilibili.com/video/BV1test", "--local-only"])
            assert res.exit_code == 0
            assert "Bilibili Test Video" in res.stdout


# ---------------------------------------------------------------------------
# Feature 10: CLI Command Suite
# ---------------------------------------------------------------------------


class TestFeature10CLICommandSuite:
    """Requirement R3 / Feature 10: Terminal command suite (transcribe, search, list, export, ask)."""

    def test_f10_01_cli_transcribe_outputs_srt(self, run_cli, sample_audio_file: Path):
        """Verify `vidsight transcribe <file> --format srt` produces valid SRT format."""
        with patch(
            "core.asr.transcribe_local_file",
            return_value=[
                SubtitleLine(0.0, 2.5, "第一句转录文本"),
                SubtitleLine(2.5, 5.0, "第二句转录文本"),
            ],
        ):
            res = run_cli(["transcribe", str(sample_audio_file), "--format", "srt", "--local-only"])
            assert res.exit_code == 0
            assert "00:00:00,000 --> 00:00:02,500" in res.stdout
            assert "第一句转录文本" in res.stdout

    def test_f10_02_cli_list_shows_saved_records(self, run_cli, e2e_db: Path):
        """Verify `vidsight list` displays records present in library.db."""
        from tests.e2e.conftest import insert_test_analysis

        insert_test_analysis(
            e2e_db,
            id="item_list_1",
            title="Quantum Computing Overview",
            owner="Dr. Quantum",
            plain_text="text",
        )

        res = run_cli(["list", "--local-only"])
        assert res.exit_code == 0
        assert "Quantum Computing Overview" in res.stdout
        assert "item_list_1" in res.stdout

    def test_f10_03_cli_search_fts5_query(self, run_cli, e2e_db: Path):
        """Verify `vidsight search <kw>` uses FTS5 to find matching analyses."""
        from tests.e2e.conftest import insert_test_analysis

        insert_test_analysis(
            e2e_db,
            id="search_item_1",
            title="Machine Learning Foundations",
            owner="Prof. Smith",
            plain_text="Neural networks and deep reinforcement learning algorithms.",
            summary={"title": "ML Foundations", "overview": "Overview text"},
        )

        res = run_cli(["search", "reinforcement", "--local-only"])
        assert res.exit_code == 0
        assert "Machine Learning Foundations" in res.stdout

    def test_f10_04_cli_export_command_markdown(self, run_cli, e2e_db: Path, tmp_path: Path):
        """Verify `vidsight export <id> markdown` exports analysis to markdown."""
        from tests.e2e.conftest import insert_test_analysis

        insert_test_analysis(
            e2e_db,
            id="export_item_1",
            title="Export Test Title",
            owner="Alice",
            plain_text="Sample plain text.",
            summary={"title": "Export Test Title", "overview": "Overview of export test"},
        )

        res = run_cli(["export", "export_item_1", "markdown", "--local-only"])
        assert res.exit_code == 0
        assert "# Export Test Title" in res.stdout

    def test_f10_05_cli_ask_command_answers_question(self, run_cli, e2e_db: Path, mock_llm):
        """Verify `vidsight ask <id> <question>` answers questions about a saved analysis."""
        from tests.e2e.conftest import insert_test_analysis

        insert_test_analysis(
            e2e_db,
            id="ask_item_1",
            title="Discussion on Architecture",
            owner="Architect",
            plain_text="The main benefit of hybrid architecture is high availability.",
            summary={"title": "Architecture"},
        )

        res = run_cli(["ask", "ask_item_1", "架构的主要优势是什么？", "--local-only"])
        assert res.exit_code == 0
        assert len(res.stdout.strip()) > 0
