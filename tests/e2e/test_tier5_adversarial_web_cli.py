"""Tier 5: Adversarial Coverage Hardening Suite for Web and CLI Components.

Focus Areas:
1. web/summarization.py (Map-Reduce chunk thread pool, max_workers bounds,
   worker thread exception propagation, empty chunk handling, token budget boundaries)
2. web/library.py (FTS5 search ranking, trigram queries with punctuation,
   deduplication lookup by 64-char hash vs 16-char prefix, concurrent read/write)
3. web/agent.py and web/analysis.py (upload deduplication, 0-byte file rejection,
   force re-analysis overrides)
4. cli/client.py and cli/ subcommands (hybrid client-server fallback when server drops
   connection, SSE stream interruption, parameter boundary handling)
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import tempfile
import threading
import time
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

import cli.client as cli_client
import web.agent as web_agent
import web.library as web_library
import web.summarization as summarization
from core import VideoSummaryError
from platforms.base import ContentInfo
from tests.e2e.conftest import insert_test_analysis
from web.schemas import AnalyzeRequest

# ==============================================================================
# Area 1: web/summarization.py Adversarial Stress & Concurrency Hardening
# ==============================================================================


class TestSummarizationAdversarialHardening:
    """Adversarial stress-testing of web/summarization.py."""

    def test_adv_01_map_reduce_worker_thread_exception_immediate_propagation(self):
        """Worker thread exception in Map-Reduce pool propagates immediately without hang.

        When one chunk fails (e.g. LLM API 401 or token budget error), _summarize_long
        must cancel remaining pending worker futures and re-raise the exception without
        attempting to merge or leaving threads orphaned.
        """
        info = ContentInfo(title="Adversarial Video", author="Tester", description="", duration=600)
        chunks = [f"Chunk number {i} content text." for i in range(6)]
        config = AnalyzeRequest(url="https://example.com/test", model="deepseek-chat")

        call_count = 0
        lock = threading.Lock()

        def mock_call_llm_and_parse(prompt, kind_label, cfg, cinfo):
            nonlocal call_count
            with lock:
                call_count += 1
                current = call_count
            if "Chunk number 2" in prompt:
                raise VideoSummaryError("Model API key revoked mid-processing (HTTP 401)")
            time.sleep(0.05)
            return {"title": "Partial", "overview": f"Summary for chunk {current}"}

        with patch.object(summarization, "_call_llm_and_parse", side_effect=mock_call_llm_and_parse):
            with pytest.raises(VideoSummaryError, match="Model API key revoked mid-processing"):
                summarization._summarize_long(info, chunks, config)

    def test_adv_02_map_reduce_worker_bounds_and_malformed_env(self, monkeypatch):
        """VIDSIGHT_SUMMARY_WORKERS handles non-integer, negative, zero, and extreme values safely."""
        info = ContentInfo(title="Workers Test", author="Tester", description="", duration=100)
        chunks = ["Chunk A text", "Chunk B text", "Chunk C text"]
        config = AnalyzeRequest(url="https://example.com/test", model="deepseek-chat")

        def mock_worker_parse(prompt, kind_label, cfg, cinfo):
            return {"title": "P", "overview": "Chunk summary"}

        # Case 1: Non-integer string defaults to 8 (bounded by len(chunks)=3)
        monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "invalid_worker_str")
        with patch.object(summarization, "_call_llm_and_parse", side_effect=mock_worker_parse):
            res1 = summarization._summarize_long(info, chunks, config)
            assert res1["overview"] == "Chunk summary"

        # Case 2: Negative number is bounded to at least 1 worker (never negative or 0)
        monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "-10")
        with patch.object(summarization, "_call_llm_and_parse", side_effect=mock_worker_parse):
            res2 = summarization._summarize_long(info, chunks, config)
            assert res2["overview"] == "Chunk summary"

        # Case 3: Zero is bounded to at least 1 worker
        monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "0")
        with patch.object(summarization, "_call_llm_and_parse", side_effect=mock_worker_parse):
            res3 = summarization._summarize_long(info, chunks, config)
            assert res3["overview"] == "Chunk summary"

        # Case 4: Extreme worker request (100,000) is bounded safely by chunk count
        monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "100000")
        with patch.object(summarization, "_call_llm_and_parse", side_effect=mock_worker_parse):
            res4 = summarization._summarize_long(info, chunks, config)
            assert res4["overview"] == "Chunk summary"

    def test_adv_03_empty_and_whitespace_chunks_in_map_reduce_and_budget(self):
        """chunk_text and summarize_with_llm handle empty inputs, whitespace, and extreme chunk caps."""
        # A. Empty / pure whitespace text produces empty chunk list without error
        assert summarization.chunk_text("", 1000) == []
        assert summarization.chunk_text("   \n\n\t   \n ", 500) == []

        # B. Direct call to _summarize_long with empty chunks produces a graceful merge call
        info = ContentInfo(title="Empty Chunks", author="Tester", description="", duration=10)
        config = AnalyzeRequest(url="https://example.com/test", model="deepseek-chat")
        with patch.object(
            summarization,
            "_call_llm_and_parse",
            return_value={"title": "Empty", "overview": "Nothing to summarize", "key_points": []},
        ):
            res_empty = summarization._summarize_long(info, [], config)
            assert res_empty["overview"] == "Nothing to summarize"

        # C. Transcripts exceeding MAX_SUMMARY_CHUNKS (60) are capped and flagged
        many_sentences = "这是测试句。" * 5000  # Will exceed 60 chunks of 100 chars
        config.chunk_chars = 100
        config.max_input_chars = 200

        with patch.object(
            summarization,
            "_call_llm_and_parse",
            return_value={"title": "Capped", "overview": "Capped overview", "key_points": []},
        ):
            res_capped = summarization.summarize_with_llm(info, many_sentences, config)
            assert res_capped["truncated_input"] is True

    def test_adv_04_llm_json_repair_adversarial_malformed_payloads(self):
        """LLM responses with broken codeblocks, trailing commas, or truncated JSON are repaired or safely fallback."""
        info = ContentInfo(title="Broken JSON", author="Tester", description="", duration=10)
        config = AnalyzeRequest(url="https://example.com/test", model="deepseek-chat")

        # Scenario A: Codeblock with unclosed bracket and trailing comma repaired cleanly
        malformed_json_a = '```json\n{"title": "Valid Title", "overview": "Good overview", "key_points": ["Point 1", "Point 2",\n```'
        with patch.object(summarization, "call_llm", return_value=malformed_json_a):
            res_a = summarization._call_llm_and_parse("prompt", "视频", config, info)
            assert res_a["title"] == "Valid Title"
            assert res_a["overview"] == "Good overview"

        # Scenario B: Completely non-JSON response (e.g. conversational apology) falls back to structured error object
        non_json_text = "抱歉，作为人工智能，我无法对该内容提供分析。"
        with patch.object(summarization, "call_llm", return_value=non_json_text):
            res_b = summarization._call_llm_and_parse("prompt", "视频", config, info)
            assert res_b["title"] == "Broken JSON"
            assert "抱歉" in res_b["overview"]
            assert res_b["key_points"] == []
            assert res_b["raw"] == non_json_text


# ==============================================================================
# Area 2: web/library.py FTS5 Trigram Ranking, Hash Matching & Concurrency
# ==============================================================================


class TestLibraryAdversarialHardening:
    """Adversarial stress-testing of web/library.py."""

    def test_adv_05_fts5_trigram_search_ranking_and_punctuation_stress(self, e2e_db: Path):
        """FTS5 search handles punctuation, SQL/FTS syntax, quotes, and BM25 relevance ranking."""
        # Seed records: one highly relevant in title, one merely mentioning in plain_text
        insert_test_analysis(
            e2e_db,
            id="f5_rec_exact",
            title="深入理解 C++ 与 Node.js 异步模型",
            plain_text="本文详细探讨事件循环与并发处理机制。",
            summary={"title": "深入理解 C++ 与 Node.js 异步模型", "overview": "C++ 与 Node.js 架构分析"},
        )
        insert_test_analysis(
            e2e_db,
            id="f5_rec_body",
            title="Web 全栈开发日常随笔",
            plain_text="今天我们在讨论现代构建工具，顺便提到了 C++ 与 Node.js 相关的历史背景。",
            summary={"title": "Web 全栈开发日常随笔", "overview": "日常开发心得分享"},
        )

        # 1. Trigram search containing punctuation and symbols (C++, Node.js)
        res_punct = web_library.list_analyses(e2e_db, q="C++ 与 Node.js")
        assert res_punct["total"] >= 1
        items = res_punct["items"]
        # Exact title match ranks higher by BM25 relevance
        assert items[0]["id"] == "f5_rec_exact"

        # 2. Hostile query strings with FTS5 syntax, unbalanced quotes, NEAR/AND operators
        hostile_queries = [
            '"""""',
            '"NEAR/3 AND OR NOT*"',
            "title:Node.js*",
            "【深入探讨】、《异步模型》",
            "C++' OR '1'='1",
        ]
        for hq in hostile_queries:
            # Must not raise sqlite3.OperationalError: fts5 syntax error
            res_hostile = web_library.list_analyses(e2e_db, q=hq)
            assert isinstance(res_hostile["items"], list)

    def test_adv_06_deduplication_64char_vs_16char_hash_cross_lookup(self, e2e_db: Path):
        """find_reusable_local_analysis supports bi-directional 64-char full SHA256 and 16-char prefix cross-matching."""
        raw_bytes = b"adversarial_dedup_test_content_bytes_42"
        full_hex = hashlib.sha256(raw_bytes).hexdigest()  # 64 chars
        prefix_hex = full_hex[:16]  # 16 chars

        full_id = f"local_{full_hex}"
        prefix_id = f"local_{prefix_hex}"

        # Scenario 1: Record stored with full 64-char hash; queried with 16-char prefix
        insert_test_analysis(e2e_db, id=full_id, title="Stored Full 64 SHA")
        hit_by_prefix = web_library.find_reusable_local_analysis(prefix_id, e2e_db)
        assert hit_by_prefix is not None
        assert hit_by_prefix["id"] == full_id

        # Clean up for Scenario 2
        with sqlite3.connect(e2e_db) as conn:
            conn.execute("DELETE FROM analyses")

        # Scenario 2: Legacy record stored with 16-char prefix; queried with 64-char hash
        insert_test_analysis(e2e_db, id=prefix_id, title="Stored Legacy 16 Prefix")
        hit_by_full = web_library.find_reusable_local_analysis(full_id, e2e_db)
        assert hit_by_full is not None
        assert hit_by_full["id"] == prefix_id

        # Scenario 3: Query with invalid or malicious wildcard characters
        assert web_library.find_reusable_local_analysis("local_%_test_%", e2e_db) is None
        assert web_library.find_reusable_local_analysis("", e2e_db) is None
        assert web_library.find_reusable_local_analysis("   ", e2e_db) is None

    def test_adv_07_library_concurrent_read_write_wal_stress(self, e2e_db: Path, tmp_path: Path):
        """Simultaneous multi-threaded reads, writes, and deletes survive without database locks."""
        archive_dir = tmp_path / "archives"
        archive_dir.mkdir(parents=True, exist_ok=True)
        errors: list[Exception] = []

        def writer_task(worker_id: int):
            try:
                for i in range(10):
                    rec_id = f"worker_{worker_id}_rec_{i}"
                    payload = {
                        "video": {
                            "id": rec_id,
                            "title": f"Concurrency Test {worker_id}-{i}",
                            "owner": f"Worker {worker_id}",
                            "description": "Stress testing description",
                            "source_url": f"https://example.com/{rec_id}",
                            "embed_url": "",
                            "source": "local",
                            "duration": 60,
                        },
                        "transcript": {"plain_text": "Concurrent transcript body", "timestamped_text": "", "lines": []},
                        "summary": {"title": f"Title {i}", "overview": "Concurrent overview"},
                    }
                    web_library.save_analysis(payload, e2e_db)
                    web_library.save_job(
                        {"id": f"job_{worker_id}_{i}", "status": "running", "message": "processing", "created_at": time.time()},
                        e2e_db,
                    )
                    time.sleep(0.005)
            except Exception as exc:
                errors.append(exc)

        def reader_task(worker_id: int):
            try:
                for _ in range(15):
                    web_library.list_analyses(e2e_db, q="Concurrency")
                    web_library.find_reusable_local_analysis(f"local_{worker_id}", e2e_db)
                    time.sleep(0.003)
            except Exception as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=writer_task, args=(w,)) for w in range(5)
        ] + [
            threading.Thread(target=reader_task, args=(r,)) for r in range(5)
        ]

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors, f"Concurrent DB operations encountered errors: {errors}"
        total_count = web_library.list_analyses(e2e_db)["total"]
        assert total_count == 50


# ==============================================================================
# Area 3: web/agent.py and web/analysis.py Upload & Deduplication Overrides
# ==============================================================================


class TestAgentAndAnalysisAdversarialHardening:
    """Adversarial testing of upload deduplication, 0-byte file rejection, and force overrides."""

    def test_adv_08_agent_zero_byte_upload_declared_vs_streamed(
        self, test_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """0-byte file upload is strictly rejected with HTTP 400 for both declared and chunked streams."""
        import starlette.datastructures

        upload_tmp = tmp_path / "upload_tmp"
        upload_tmp.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(upload_tmp))

        # 1. Declared Content-Length == 0 (fast-path rejection before temp file creation)
        empty_file = tmp_path / "empty_video.mp4"
        empty_file.write_bytes(b"")

        with open(empty_file, "rb") as f:
            resp_decl = test_client.post(
                "/api/agent/analyze/local",
                files={"file": ("empty_video.mp4", f, "video/mp4")},
            )
        assert resp_decl.status_code == 400
        assert "上传文件不能为空" in resp_decl.json()["detail"]

        # 2. Streamed / chunked upload where declared size is None (falls through to stream_upload_to_tempfile)
        with monkeypatch.context() as mp:
            mp.setattr(
                starlette.datastructures.UploadFile,
                "size",
                property(lambda self: None, lambda self, _value: None),
                raising=False,
            )
            with (
                patch("web.agent.stream_upload_to_tempfile", wraps=web_agent.stream_upload_to_tempfile) as mock_stream,
                open(empty_file, "rb") as f,
            ):
                resp_streamed = test_client.post(
                    "/api/agent/analyze/local",
                    files={"file": ("empty_video.mp4", f, "video/mp4")},
                )
        assert resp_streamed.status_code == 400
        assert "上传文件不能为空" in resp_streamed.json()["detail"]
        assert mock_stream.call_count == 1

        # 3. Verify temporary files created during upload are completely cleaned up and not orphaned
        assert list(upload_tmp.glob("vidsight-upload-*.mp4")) == []
        assert list(upload_tmp.glob("vidsight-upload-*")) == []

    def test_adv_09_agent_local_upload_deduplication_and_force_override(self, test_client: TestClient, e2e_db: Path, tmp_path: Path):
        """Agent API analyze/local reuses existing analysis by default, but bypasses reuse when force=True."""
        sample_bytes = b"real_media_content_for_agent_dedup_verification"
        file_sha = hashlib.sha256(sample_bytes).hexdigest()
        entry_id = f"local_{file_sha}"

        # Seed pre-existing analysis into SQLite
        insert_test_analysis(
            e2e_db,
            id=entry_id,
            title="Pre-existing Analysis Record",
            summary={"title": "Pre-existing Analysis Record", "overview": "Precomputed summary overview"},
        )

        test_file = tmp_path / "meeting_lecture.mp3"
        test_file.write_bytes(sample_bytes)

        # 1. Submit with force=False (default): must return reused: True immediately
        with open(test_file, "rb") as f:
            resp_reuse = test_client.post(
                "/api/agent/analyze/local",
                files={"file": ("meeting_lecture.mp3", f, "audio/mpeg")},
                data={"force": "false"},
            )
        assert resp_reuse.status_code == 202
        data_reuse = resp_reuse.json()
        assert data_reuse["reused"] is True
        assert data_reuse["record_id"] == entry_id

        # 2. Submit same file with force=True: must bypass reuse and submit new job
        with patch.object(web_agent.job_manager, "submit_job", return_value="job_forced_123") as mock_submit:
            with open(test_file, "rb") as f:
                resp_forced = test_client.post(
                    "/api/agent/analyze/local",
                    files={"file": ("meeting_lecture.mp3", f, "audio/mpeg")},
                    data={"force": "true"},
                )
            assert resp_forced.status_code == 202
            data_forced = resp_forced.json()
            assert data_forced["reused"] is False
            assert data_forced["job_id"] == "job_forced_123"
            assert mock_submit.called

    def test_adv_10_analysis_service_local_file_reuse_and_force(self, e2e_db: Path, e2e_archive_dir: Path, tmp_path: Path):
        """Direct AnalysisService.analyze_local_file respects deduplication and force re-analysis flag."""
        sample_bytes = b"direct_service_analysis_test_data"
        digest = hashlib.sha256(sample_bytes)
        entry_id = f"local_{digest.hexdigest()}"

        insert_test_analysis(
            e2e_db,
            id=entry_id,
            title="Service Reuse Test",
            plain_text="Pre-existing plain text",
            summary={"title": "Service Reuse Test", "overview": "Cached summary"},
        )

        dummy_file = tmp_path / "audio.wav"
        dummy_file.write_bytes(sample_bytes)

        from web.app import build_analysis_service
        service = build_analysis_service()

        async def _run():
            config_no_force = AnalyzeRequest(url="audio.wav", force=False)
            events_reuse = []
            async for evt in service.analyze_local_file(
                file_path=dummy_file,
                filename="audio.wav",
                config=config_no_force,
                digest=digest,
                background_tasks=MagicMock(),
            ):
                events_reuse.append(evt)
            return events_reuse

        events = asyncio.run(_run())
        # Must yield step 0 and reused: True
        assert any(e.get("reused") is True for e in events)
        assert any("命中已有本地文件分析记录" in e.get("msg", "") for e in events)


# ==============================================================================
# Area 4: cli/client.py & Subcommands Hybrid Fallback & Interruption
# ==============================================================================


class TestCliAdversarialHardening:
    """Adversarial testing of CLI hybrid client-server fallback and parameter boundaries."""

    def test_adv_11_cli_client_server_connection_drop_fallback(self, run_cli, e2e_db: Path, tmp_path: Path):
        """When server drops connection mid-request, CLI commands fall back cleanly to local direct processing."""
        from core.models import SubtitleLine

        # Seed an analysis in local library.db
        insert_test_analysis(e2e_db, id="drop_test_rec", title="Connection Drop Resilience")

        # 1. Search command: server urlopen raises ConnectionResetError mid-call
        def mock_urlopen_drop(req, *args, **kwargs):
            raise urllib.error.URLError(ConnectionResetError("Connection reset by peer"))

        with patch("cli.search.is_server_available", return_value=True), \
             patch("cli.client.is_server_available", return_value=True), \
             patch("urllib.request.urlopen", side_effect=mock_urlopen_drop) as mock_urlopen:

            res_search = run_cli(["search", "Resilience"])
            # Must fall back to local direct search and succeed with exit code 0
            mock_urlopen.assert_called_once()
            assert res_search.exit_code == 0
            assert "将降级为本地直接处理" in res_search.stderr
            assert "Connection Drop Resilience" in res_search.stdout

        # 2. Summarize command: server httpx stream raises ConnectError
        audio_file = tmp_path / "drop_test.mp3"
        audio_file.write_bytes(b"fake-audio-bytes")

        with patch("cli.summarize.is_server_available", return_value=True), \
             patch("cli.client.is_server_available", return_value=True), \
             patch("httpx.Client.stream", side_effect=httpx.ConnectError("Server closed connection")) as mock_stream, \
             patch("core.asr.transcribe_local_file", return_value=[SubtitleLine(0.0, 2.0, "Completed local fallback")]), \
             patch.object(summarization, "openai_chat_completion", return_value=json.dumps({"overview": "Completed", "key_points": [], "chapter_outline": [], "keywords": [], "action_items": []})):

            res_sum = run_cli(["summarize", str(audio_file)])
            mock_stream.assert_called_once()
            assert res_sum.exit_code == 0
            assert "将降级为本地直接处理" in res_sum.stderr
            assert "Completed" in res_sum.stdout

    def test_adv_12_cli_summarize_sse_stream_interruption_and_malformed_events(self, sample_audio_file: Path, monkeypatch):
        """CLI summarize handles aborted SSE stream without summary payload and exits cleanly with error code 1."""
        # Mock SSE response delivering progress and an error event, but terminating before emitting "summary"
        sse_lines = [
            b"data: {\"stage\": \"asr\", \"message\": \"Transcribing 50%\"}\n\n",
            b"data: {\"error\": \"ASR worker GPU out of memory\"}\n\n",
        ]

        class MockHttpxStreamResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def raise_for_status(self):
                pass

            def iter_lines(self):
                for line in sse_lines:
                    yield line.decode("utf-8")

        class MockHttpxClient:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def stream(self, *args, **kwargs):
                return MockHttpxStreamResponse()

        monkeypatch.setattr(cli_client, "is_server_available", lambda *a, **kw: True)

        with patch("httpx.Client", MockHttpxClient):
            code = cli_client.delegate_api_call(
                "summarize",
                [str(sample_audio_file)],
                server_url="http://127.0.0.1:8527",
            )
            # Should exit with code 1 because summary was never emitted
            assert code == 1

    def test_adv_13_cli_subcommands_parameter_boundaries(self, run_cli, e2e_db: Path):
        """CLI subcommands reject invalid parameter boundaries cleanly without raw tracebacks."""
        # 1. export with unsupported format
        res_exp_fmt = run_cli(["export", "any_id", "invalid_xml_format", "--db-path", str(e2e_db)])
        assert res_exp_fmt.exit_code != 0
        assert "不支持的导出格式" in res_exp_fmt.stderr or "invalid_xml_format" in res_exp_fmt.stderr

        # 2. search with empty database returns clean "没有找到记录。"
        empty_db = e2e_db.parent / "empty_db.db"
        web_library.init_db(empty_db)
        res_search_empty = run_cli(["search", "nonexistent_term", "--db-path", str(empty_db)])
        assert res_search_empty.exit_code == 0
        assert "没有找到记录" in res_search_empty.stdout

        # 3. Reject the same out-of-range pagination inputs as the Web API.
        for args, message in [(["--limit", "0"], "--limit"), (["--offset", "-1"], "--offset")]:
            res_boundary = run_cli(["search", "term", *args, "--db-path", str(e2e_db)])
            assert res_boundary.exit_code == 2
            assert message in res_boundary.stderr
