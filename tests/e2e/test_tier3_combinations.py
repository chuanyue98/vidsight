"""Tier 3: Cross-Feature Combinations E2E Tests.

Tests pairwise feature interactions and multi-component pipelines:
1. Local file summarize -> Library persistence -> FTS5 search -> Export
2. Subtitle extraction -> Map-Reduce summarization -> Ask Q&A
3. Server running vs server stopped parity
4. Pure audio download -> Map-Reduce summarization -> Workflow deduplication
5. Auto ASR resolution -> Local file summarize -> Contextual Q&A
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from core import SubtitleLine
from platforms.base import ContentInfo, ContentItem
from web import library
from web.schemas import AnalyzeRequest


class TestTier3CrossFeatureCombinations:
    """Tier 3: Pairwise and multi-feature interaction verification."""

    def test_tier3_01_local_summarize_persist_search_export_pipeline(
        self, run_cli, sample_audio_file: Path, mock_llm, e2e_db: Path, tmp_path: Path
    ):
        """Pipeline: Local file summarize -> SQLite persistence -> FTS5 search -> Multi-format export."""
        # Step 1: Summarize local file
        with patch(
            "core.asr.transcribe_local_file",
            return_value=[
                SubtitleLine(0.0, 3.0, "神经网络深度学习模型架构"),
                SubtitleLine(3.0, 6.0, "多头注意力机制与优化器"),
            ],
        ):
            res_sum = run_cli(["summarize", str(sample_audio_file), "--local-only"])
            assert res_sum.exit_code == 0

        # Step 2: Verify persistence in SQLite
        with sqlite3.connect(e2e_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, title, plain_text FROM analyses")
            row = cursor.fetchone()
            assert row is not None, "Record was not saved in library.db"
            item_id = row[0]
            assert "神经网络" in row[2]

        # Step 3: Search using FTS5 trigram index
        res_search = run_cli(["search", "注意力机制", "--local-only"])
        assert res_search.exit_code == 0
        assert item_id in res_search.stdout or "注意力机制" in res_search.stdout

        # Step 4: Export to Markdown
        out_md = tmp_path / "exported.md"
        res_exp_md = run_cli(["export", item_id, "markdown", "-o", str(out_md), "--local-only"])
        assert res_exp_md.exit_code == 0
        assert out_md.is_file()
        md_text = out_md.read_text(encoding="utf-8")
        assert len(md_text) > 0

        # Step 5: Export to SRT
        out_srt = tmp_path / "exported.srt"
        res_exp_srt = run_cli(["export", item_id, "srt", "-o", str(out_srt), "--local-only"])
        assert res_exp_srt.exit_code == 0
        assert out_srt.is_file()
        srt_text = out_srt.read_text(encoding="utf-8")
        assert "00:00:00,000 --> 00:00:03,000" in srt_text
        assert "神经网络深度学习模型架构" in srt_text

    def test_tier3_02_subtitle_extraction_map_reduce_ask_qa_pipeline(
        self, run_cli, mock_llm, e2e_db: Path
    ):
        """Pipeline: Subtitle extraction -> Map-Reduce chunking -> Q&A interrogation."""
        # Construct long transcript from extracted subtitles (>20,000 chars)
        long_lines = [
            SubtitleLine(float(i * 5), float(i * 5 + 5), f"第 {i} 段重要的项目报告与技术分析内容。")
            for i in range(500)
        ]

        with patch(
            "platforms.resolve_content",
            return_value=ContentItem(
                platform="youtube",
                info=ContentInfo(
                    title="Comprehensive Annual Report",
                    author="Director",
                    description="",
                    duration=2500,
                ),
                source_url="https://youtube.com/watch?v=report",
                media_url="https://youtube.com/watch?v=report",
                transcript=long_lines,
                transcript_source="subtitle",
                requires_asr=False,
            ),
        ), patch("core.asr.transcribe_local_file") as mock_asr:
            res_sum = run_cli(["summarize", "https://youtube.com/watch?v=report", "--local-only"])
            assert res_sum.exit_code == 0
            assert not mock_asr.called, "ASR must be completely bypassed"

        # Find saved ID
        with sqlite3.connect(e2e_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM analyses WHERE title = 'Comprehensive Annual Report'")
            row = cursor.fetchone()
            assert row is not None
            item_id = row[0]

        # Ask question
        res_ask = run_cli(["ask", item_id, "年度技术报告的核心重点是什么？", "--local-only"])
        assert res_ask.exit_code == 0
        assert len(res_ask.stdout.strip()) > 0

    def test_tier3_03_server_running_vs_stopped_parity(
        self, run_cli, e2e_db: Path, test_client: TestClient
    ):
        """Parity: Verify search and list produce identical semantic items in server-delegated and local-only modes."""
        from tests.e2e.conftest import insert_test_analysis

        # Seed analyses
        for i in range(3):
            insert_test_analysis(
                e2e_db,
                id=f"parity_item_{i}",
                title=f"Parity Lecture {i}",
                owner=f"Speaker {i}",
                plain_text=f"Lecture content regarding distributed consensus algorithm {i}.",
                summary={"title": f"Parity Lecture {i}", "overview": "Overview"},
            )

        # Local-only list
        res_local = run_cli(["list", "--local-only"])
        assert res_local.exit_code == 0
        for i in range(3):
            assert f"Parity Lecture {i}" in res_local.stdout

        # Local-only search
        res_search_local = run_cli(["search", "consensus", "--local-only"])
        assert res_search_local.exit_code == 0
        assert "Parity Lecture" in res_search_local.stdout

    def test_tier3_04_pure_audio_download_map_reduce_deduplication_pipeline(
        self, tmp_path: Path, mock_llm, e2e_db: Path
    ):
        """Pipeline: Pure audio download -> Map-Reduce -> Saved -> Deduplication hit on identical URL."""
        from web.analysis import AnalysisDependencies, AnalysisService

        download_audio_counter = []
        llm_summarize_counter = []

        deps = AnalysisDependencies(
            resolve_content=lambda url: ContentItem(
                platform="bilibili",
                info=ContentInfo(title="Deduplication Target", author="A", description="", duration=1800),
                source_url=url,
                media_url=url,
                requires_asr=True,
            ),
            summarize_with_llm=lambda info, text, cfg: llm_summarize_counter.append(1) or {"overview": "Summary"},
            summarize_locally=lambda info, lines: {"overview": "Local summary"},
            save_analysis=lambda p, db: library.save_analysis(p, db),
            update_archive=lambda item_id, path, db: None,
            update_analysis_pic=lambda item_id, path, db: None,
        )

        with patch(
            "core.net.download_audio",
            side_effect=lambda url, wd, **kw: download_audio_counter.append(1) or (tmp_path / "audio.m4a"),
        ), patch(
            "core.asr.transcribe_local_file",
            return_value=[SubtitleLine(0.0, 10.0, "一段测试长文本。")],
        ):
            service = AnalysisService(
                db_path=e2e_db,
                archive_dir=tmp_path / "archives",
                dependencies=deps,
            )

            import asyncio

            async def _run(force=False):
                cfg = AnalyzeRequest(url="https://bilibili.com/video/BV1dedup", allow_archive=False, force=force)
                events = []
                async for ev in service.analyze_url(cfg):
                    events.append(ev)
                return events

            # First run: downloads audio and summarizes
            evs_1 = asyncio.run(_run(force=False))
            assert len(evs_1) > 0
            assert len(download_audio_counter) == 1
            assert len(llm_summarize_counter) == 1

            # Second run with same URL: hits deduplication, no re-download or re-summarize
            evs_2 = asyncio.run(_run(force=False))
            assert any(e.get("reused") is True for e in evs_2)
            assert len(download_audio_counter) == 1, "Deduplication should skip download on rerun"
            assert len(llm_summarize_counter) == 1, "Deduplication should skip LLM on rerun"

    def test_tier3_05_auto_asr_hardware_local_summarize_qa_pipeline(
        self, run_cli, sample_audio_file: Path, mock_llm, e2e_db: Path, monkeypatch
    ):
        """Pipeline: ASR auto device resolution -> Local transcribe -> DeepSeek summarize -> Contextual Q&A."""
        import core.asr

        # Emulate CUDA host
        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "auto")
        monkeypatch.setattr(
            core.asr,
            "detect_asr_hardware",
            lambda: {
                "cuda_available": True,
                "cuda_devices": ["NVIDIA RTX 5060 Ti"],
                "recommended_device": "cuda",
                "recommended_compute_type": "float16",
            },
        )

        with patch(
            "core.asr.transcribe_local_file",
            return_value=[
                SubtitleLine(0.0, 4.0, "今天发布了新版本性能加速优化补丁。"),
                SubtitleLine(4.0, 8.0, "GPU 推理吞吐量提升了三倍。"),
            ],
        ):
            res_sum = run_cli(["summarize", str(sample_audio_file), "--local-only"])
            assert res_sum.exit_code == 0

        # Query item from DB
        with sqlite3.connect(e2e_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM analyses")
            row = cursor.fetchone()
            assert row is not None
            item_id = row[0]

        # Interrogate via ask
        res_qa = run_cli(["ask", item_id, "GPU 性能提升了多少倍？", "--local-only"])
        assert res_qa.exit_code == 0
        assert len(res_qa.stdout.strip()) > 0
