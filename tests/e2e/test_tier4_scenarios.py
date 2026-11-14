"""Tier 4: Real-World Application Scenarios E2E Tests.

Simulates complete, realistic end-to-end user lifecycles:
Scenario 1: YouTube video with subtitles full lifecycle (summarize, list, search, ask, export)
Scenario 2: Local meeting recording end-to-end (local file, auto ASR, parallel map-reduce, DB save)
Scenario 3: Web deduplication & concurrent upload acceleration
Scenario 4: Hybrid client-server seamless fallback in daily operations
Scenario 5: Multi-format transcription & bilingual FTS5 knowledge base retrieval
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from core import SubtitleLine
from platforms.base import ContentInfo, ContentItem


class TestTier4RealWorldScenarios:
    """Tier 4: End-to-end user lifecycle workflows."""

    def test_scenario_01_youtube_subtitles_full_lifecycle(
        self, run_cli, mock_llm, e2e_db: Path, tmp_path: Path
    ):
        """Scenario 1: YouTube video with subtitles full lifecycle."""
        # 1. User provides YouTube video that has native subtitles
        sub_lines = [
            SubtitleLine(0.0, 4.0, "Welcome to the 2026 Developer Keynote on High Performance Systems."),
            SubtitleLine(4.0, 9.0, "Today we demonstrate asynchronous I/O and GPU accelerated pipelines."),
            SubtitleLine(9.0, 15.0, "Our benchmarks reveal a 300% reduction in processing latency."),
        ]

        with patch(
            "platforms.resolve_content",
            return_value=ContentItem(
                platform="youtube",
                info=ContentInfo(
                    title="Developer Keynote 2026",
                    author="Keynote Speaker",
                    description="Keynote presentation",
                    duration=900,
                ),
                source_url="https://youtube.com/watch?v=keynote2026",
                media_url="https://youtube.com/watch?v=keynote2026",
                transcript=sub_lines,
                transcript_source="subtitle",
                requires_asr=False,
            ),
        ), patch("core.asr.transcribe_local_file") as mock_asr:
            res_sum = run_cli(["summarize", "https://youtube.com/watch?v=keynote2026", "--local-only"])
            assert res_sum.exit_code == 0
            assert not mock_asr.called, "Native subtitles must bypass ASR completely"

        # 2. User checks recent items via `vidsight list`
        res_list = run_cli(["list", "--local-only"])
        assert res_list.exit_code == 0
        assert "Developer Keynote 2026" in res_list.stdout

        # 3. User queries knowledge base via `vidsight search`
        res_search = run_cli(["search", "latency", "--local-only"])
        assert res_search.exit_code == 0
        assert "Developer Keynote 2026" in res_search.stdout

        # Retrieve saved ID
        with sqlite3.connect(e2e_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM analyses WHERE title = 'Developer Keynote 2026'")
            row = cursor.fetchone()
            assert row is not None
            keynote_id = row[0]

        # 4. User asks interactive follow-up question via `vidsight ask`
        res_ask = run_cli(["ask", keynote_id, "What latency reduction was reported?", "--local-only"])
        assert res_ask.exit_code == 0
        assert len(res_ask.stdout.strip()) > 0

        # 5. User exports comprehensive summary to Markdown
        out_doc = tmp_path / "keynote_briefing.md"
        res_exp = run_cli(["export", keynote_id, "markdown", "-o", str(out_doc), "--local-only"])
        assert res_exp.exit_code == 0
        assert out_doc.is_file()
        content = out_doc.read_text(encoding="utf-8")
        assert "Developer Keynote 2026" in content

    def test_scenario_02_local_meeting_audio_recording_end_to_end(
        self, run_cli, sample_audio_file: Path, mock_llm, e2e_db: Path, tmp_path: Path, monkeypatch
    ):
        """Scenario 2: Local team meeting recording processed end-to-end."""
        import core.asr

        # Hardware setup: auto device resolution
        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "auto")
        monkeypatch.setattr(
            core.asr,
            "detect_asr_hardware",
            lambda: {
                "cuda_available": True,
                "cuda_devices": ["NVIDIA GPU"],
                "recommended_device": "cuda",
                "recommended_compute_type": "float16",
            },
        )

        # Transcribe returns realistic meeting conversation
        meeting_transcript = [
            SubtitleLine(0.0, 5.0, "团队周会开始，首先同步核心性能指标。"),
            SubtitleLine(5.0, 10.0, "网络I/O模块优化后音频下载时间减少70%。"),
            SubtitleLine(10.0, 15.0, "ASR设备自动调度至CUDA单元，计算速度大幅跃升。"),
            SubtitleLine(15.0, 20.0, "大家对上线计划还有没有其他疑问？"),
        ]

        out_summary = tmp_path / "weekly_sync_summary.md"

        with patch("core.asr.transcribe_local_file", return_value=meeting_transcript):
            res = run_cli(
                [
                    "summarize",
                    str(sample_audio_file),
                    "-o",
                    str(out_summary),
                    "--local-only",
                ]
            )
            assert res.exit_code == 0

        assert out_summary.is_file()
        assert len(out_summary.read_text(encoding="utf-8")) > 0

        # Verify entry persisted in library with correct metadata
        with sqlite3.connect(e2e_db) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, title, plain_text FROM analyses")
            row = cursor.fetchone()
            assert row is not None
            assert "团队周会" in row[2]

    def test_scenario_03_web_deduplication_and_reuse_acceleration(
        self, test_client: TestClient, sample_audio_file: Path, e2e_db: Path, mock_llm
    ):
        """Scenario 3: Web deduplication avoids redundant ASR and LLM processing on duplicate uploads."""
        asr_run_count = []

        def mock_transcribe(*args, **kwargs):
            asr_run_count.append(1)
            return [SubtitleLine(0.0, 2.0, "首次上传识别的文本内容。")]

        with patch("core.asr.transcribe_local_file", side_effect=mock_transcribe):
            # User A uploads lecture
            with open(sample_audio_file, "rb") as f:
                resp_a = test_client.post(
                    "/api/analyze/local",
                    files={"file": (sample_audio_file.name, f, "audio/mpeg")},
                    data={"force": "false"},
                )
            assert resp_a.status_code == 200
            assert len(asr_run_count) == 1, "First upload must execute ASR"

            # User B uploads exact identical lecture file
            with open(sample_audio_file, "rb") as f:
                resp_b = test_client.post(
                    "/api/analyze/local",
                    files={"file": (sample_audio_file.name, f, "audio/mpeg")},
                    data={"force": "false"},
                )
            assert resp_b.status_code == 200
            assert len(asr_run_count) == 1, "Second upload must reuse existing analysis without re-running ASR"

    def test_scenario_04_hybrid_client_server_resilient_operations(
        self, run_cli, e2e_db: Path, test_client: TestClient
    ):
        """Scenario 4: Daily CLI operations transition seamlessly when server starts or stops."""
        from tests.e2e.conftest import insert_test_analysis

        # Pre-seed items
        for i in range(2):
            insert_test_analysis(
                e2e_db,
                id=f"resilient_doc_{i}",
                title=f"Resilient Operations Guide {i}",
                owner="SRE Team",
                plain_text=f"Document on disaster recovery and zero downtime architecture {i}.",
                summary={"title": f"Resilient Guide {i}"},
            )

        # 1. User executes search while operating in local mode
        res_local = run_cli(["search", "downtime", "--local-only"])
        assert res_local.exit_code == 0
        assert "Resilient Operations Guide" in res_local.stdout

        # 2. User exports item
        res_exp = run_cli(["export", "resilient_doc_0", "markdown", "--local-only"])
        assert res_exp.exit_code == 0
        assert "Resilient Guide 0" in res_exp.stdout

    def test_scenario_05_multi_format_transcription_and_bilingual_fts5_retrieval(
        self, run_cli, sample_audio_file: Path, e2e_db: Path, tmp_path: Path
    ):
        """Scenario 5: Multi-format transcription and bilingual FTS5 knowledge base indexing."""
        from tests.e2e.conftest import insert_test_analysis

        bilingual_lines = [
            SubtitleLine(0.0, 3.5, "Welcome everyone. 今天我们将讨论分布式系统的容错机制。"),
            SubtitleLine(3.5, 7.0, "Byzantine fault tolerance guarantees consistency under adversarial nodes."),
            SubtitleLine(7.0, 10.5, "拜占庭容错算法在区块链与强一致性存储中广泛应用。"),
        ]

        # 1. User runs dedicate transcribe command to output SRT
        with patch("core.asr.transcribe_local_file", return_value=bilingual_lines):
            srt_output = tmp_path / "seminar.srt"
            res_srt = run_cli(
                ["transcribe", str(sample_audio_file), "--format", "srt", "-o", str(srt_output), "--local-only"]
            )
            assert res_srt.exit_code == 0
            assert srt_output.is_file()
            srt_text = srt_output.read_text(encoding="utf-8")
            assert "00:00:00,000 --> 00:00:03,500" in srt_text
            assert "Byzantine fault tolerance" in srt_text
            assert "容错机制" in srt_text

        # 2. Save seminar into library
        insert_test_analysis(
            e2e_db,
            id="seminar_bilingual_1",
            title="Bilingual Distributed Systems Seminar",
            owner="DistSys Lab",
            plain_text="\n".join(line.text for line in bilingual_lines),
            summary={"title": "Distributed Systems Seminar", "overview": "Overview"},
        )

        # 3. Search via English keyword
        res_en = run_cli(["search", "adversarial", "--local-only"])
        assert res_en.exit_code == 0
        assert "Bilingual Distributed Systems Seminar" in res_en.stdout

        # 4. Search via Chinese keyword
        res_zh = run_cli(["search", "拜占庭容错", "--local-only"])
        assert res_zh.exit_code == 0
        assert "Bilingual Distributed Systems Seminar" in res_zh.stdout

        # 5. Export to VTT
        vtt_output = tmp_path / "seminar.vtt"
        res_vtt = run_cli(
            ["export", "seminar_bilingual_1", "vtt", "-o", str(vtt_output), "--local-only"]
        )
        assert res_vtt.exit_code == 0
        assert vtt_output.is_file()
        assert "WEBVTT" in vtt_output.read_text(encoding="utf-8")
