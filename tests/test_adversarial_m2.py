"""Empirical Adversarial Test Suite for Milestone 2.
Testing Feature 4 (Subtitle Extraction & ASR Bypass) and Feature 5 (Map-Reduce Chunk Concurrency).
"""
import json
import random
import threading
import time
import urllib.error
from unittest.mock import MagicMock, patch

import pytest

import web.summarization as summarization
from core import VideoSummaryError
from core.textproc import (
    parse_json3_subtitles,
    parse_srt_subtitles,
    parse_vtt_subtitles,
)
from platforms.base import ContentInfo
from platforms.extractors import ytdlp
from web.schemas import AnalyzeRequest

# ==============================================================================
# Suite 1: Feature 4 - Subtitle Extraction, Parsing & ASR Bypass
# ==============================================================================


class TestFeature4AdversarialSubtitles:
    """Adversarial testing of subtitle parsers, formatting quirks, and ASR bypass."""

    def test_json3_realistic_youtube_captions(self):
        """Simulate realistic YouTube automatic captions json3 format."""
        yt_json3 = {
            "wireMagic": "pb3",
            "pens": [{"flags": 0}],
            "wsWinStyles": [{"flags": 0}],
            "wpWinPositions": [{"flags": 0}],
            "events": [
                {
                    "tStartMs": 1200,
                    "dDurationMs": 2400,
                    "segs": [
                        {"utf8": "Hello "},
                        {"utf8": "world", "tOffsetMs": 400},
                        {"utf8": "!\n"},
                    ],
                },
                {
                    "tStartMs": 3600,
                    "dDurationMs": 1800,
                    "segs": [
                        {"utf8": "Welcome to "},
                        {"utf8": "<b>Vidsight</b> &amp; AI"},
                    ],
                },
                # Empty / newline-only event should be ignored
                {
                    "tStartMs": 5400,
                    "dDurationMs": 500,
                    "segs": [{"utf8": "\n"}],
                },
                # Duplicate consecutive event should be deduplicated
                {
                    "tStartMs": 5900,
                    "dDurationMs": 1500,
                    "segs": [{"utf8": "Welcome to Vidsight & AI"}],
                },
                # New event
                {
                    "tStartMs": 7500,
                    "dDurationMs": 2000,
                    "segs": [{"utf8": "Next sentence here."}],
                },
            ],
        }

        lines = parse_json3_subtitles(yt_json3)
        assert len(lines) == 3
        # First event
        assert lines[0].start == 1.2
        assert lines[0].end == 3.6
        assert lines[0].text == "Hello world!"
        # Second event (tags stripped, HTML unescaped)
        assert lines[1].start == 3.6
        assert lines[1].end == 5.4
        assert lines[1].text == "Welcome to Vidsight & AI"
        assert "<b>" not in lines[1].text
        assert "&amp;" not in lines[1].text
        # Third event (duplicate was skipped, next sentence present)
        assert lines[2].start == 7.5
        assert lines[2].end == 9.5
        assert lines[2].text == "Next sentence here."

    def test_json3_malformed_and_boundary_cases(self):
        """Stress-test json3 parser with malformed structures."""
        # Empty dict
        assert parse_json3_subtitles({}) == []
        # Missing events
        assert parse_json3_subtitles({"other": 123}) == []
        # Events not a list
        assert parse_json3_subtitles({"events": "not a list"}) == []
        # Events containing non-dicts and malformed items
        corrupt_events = {
            "events": [
                None,
                123,
                "string",
                {"segs": None},
                {"segs": "not a list"},
                {"segs": []},
                {"segs": [{"utf8": ""}]},
                {"segs": [{"not_utf8": "foo"}]},
                {"tStartMs": None, "dDurationMs": None, "segs": [{"utf8": "Valid text"}]},
            ]
        }
        lines = parse_json3_subtitles(corrupt_events)
        assert len(lines) == 1
        assert lines[0].text == "Valid text"
        assert lines[0].start == 0.0
        assert lines[0].end == 0.0

    def test_vtt_cue_tags_styling_and_karaoke(self):
        """WebVTT with complex tags: styling, colors, intra-cue karaoke timestamps."""
        vtt_content = """WEBVTT
Kind: captions
Language: en

STYLE
::cue {
  color: #ff9900;
}

00:00:01.500 --> 00:00:04.200 position:10%,line:90% align:left
<c.yellow>This</c> is a <00:00:02.000><c.colorE5E5E5>karaoke</c> <00:00:03.000><b>test</b>.

00:00:05.000 --> 00:00:08.000
<v Speaker 1>Hello &amp; welcome to &lt;Vidsight&gt;!</v>

00:00:08.500 --> 00:00:10.500
Formula: 5 &lt; 10 &amp;&amp; 20 &gt; 15
"""
        lines = parse_vtt_subtitles(vtt_content)
        assert len(lines) == 3

        # Cue 1: tags stripped, intra-cue timestamps stripped
        assert lines[0].start == 1.5
        assert lines[0].end == 4.2
        assert lines[0].text == "This is a karaoke test."
        assert "<c" not in lines[0].text
        assert "00:00:02" not in lines[0].text

        # Cue 2: Speaker tag stripped, entities unescaped
        assert lines[1].start == 5.0
        assert lines[1].end == 8.0
        assert lines[1].text == "Hello & welcome to <Vidsight>!"
        assert "<v" not in lines[1].text

        # Cue 3: Math comparison operators properly restored
        assert lines[2].text == "Formula: 5 < 10 && 20 > 15"

    def test_vtt_timing_formats_and_identifiers(self):
        """WebVTT without hours (mm:ss.mmm) and with cue identifiers."""
        vtt_content = """WEBVTT

id-001
01:15.200 --> 01:20.800
Minutes and seconds only cue.

2
01:02:03.456 --> 01:02:07.890
Full hours timestamp with numeric ID.
"""
        lines = parse_vtt_subtitles(vtt_content)
        assert len(lines) == 2
        assert lines[0].start == 75.2
        assert lines[0].end == 80.8
        assert lines[0].text == "Minutes and seconds only cue."

        assert lines[1].start == 3600 + 120 + 3.456
        assert lines[1].end == 3600 + 120 + 7.890
        assert lines[1].text == "Full hours timestamp with numeric ID."

    def test_srt_multi_line_cues_and_formatting(self):
        """SubRip (.srt) with multi-line cues, commas in timestamps, and styling."""
        srt_content = """1
00:00:01,000 --> 00:00:04,500
<i>Line 1 of subtitle</i>
Line 2 of subtitle
<font color="#ffffff">Line 3 of subtitle</font>

2
00:00:05,000 --> 00:00:08,000
Second separate cue
with two lines
"""
        lines = parse_srt_subtitles(srt_content)
        assert len(lines) == 2
        assert lines[0].start == 1.0
        assert lines[0].end == 4.5
        # Multi-line should be merged cleanly with single space
        assert lines[0].text == "Line 1 of subtitle Line 2 of subtitle Line 3 of subtitle"
        assert "<i>" not in lines[0].text
        assert "<font" not in lines[0].text

        assert lines[1].start == 5.0
        assert lines[1].end == 8.0
        assert lines[1].text == "Second separate cue with two lines"

    def test_consecutive_rolling_deduplication(self):
        """Verify rolling duplicate lines are collapsed in VTT and SRT."""
        vtt_repeats = """WEBVTT

00:00:01.000 --> 00:00:02.000
Repeated line

00:00:02.000 --> 00:00:03.000
Repeated line

00:00:03.000 --> 00:00:04.000
Repeated line

00:00:04.000 --> 00:00:05.000
Different line

00:00:05.000 --> 00:00:06.000
Repeated line
"""
        lines = parse_vtt_subtitles(vtt_repeats)
        assert len(lines) == 3
        assert lines[0].text == "Repeated line"
        assert lines[1].text == "Different line"
        assert lines[2].text == "Repeated line"  # non-consecutive is preserved

    def test_ytdlp_subtitle_download_failure_graceful_asr_fallback(self):
        """When subtitle remote download encounters network error (404/500/timeout),
        it must catch error and fall back to requires_asr=True without raising."""
        meta = {
            "title": "Failing Subtitle Download",
            "uploader": "Uploader",
            "webpage_url": "https://youtube.com/watch?v=failsub",
            "subtitles": {
                "zh-Hans": [
                    {"ext": "vtt", "url": "https://cdn.example.com/subs/zh-hans.vtt"}
                ],
                "en": [
                    {"ext": "vtt", "url": "https://cdn.example.com/subs/en.vtt"}
                ],
            },
        }

        def fake_urlopen(req, timeout=None):
            raise urllib.error.HTTPError("https://cdn.example.com", 500, "Server Error", {}, None)

        with patch("platforms.extractors.ytdlp.subprocess.run") as mock_run, \
             patch("platforms.extractors.ytdlp.urllib.request.urlopen", side_effect=fake_urlopen):
            mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(meta))
            item = ytdlp.extract("https://youtube.com/watch?v=failsub")

        # Must fall back gracefully to ASR
        assert item.requires_asr is True
        assert not item.transcript
        assert item.transcript_source is None

    def test_ytdlp_empty_or_whitespace_subtitles_fallback(self):
        """When subtitle track is empty or only whitespace, fall back to ASR."""
        meta = {
            "title": "Empty Subtitle",
            "uploader": "Uploader",
            "webpage_url": "https://youtube.com/watch?v=emptysub",
            "subtitles": {
                "zh-Hans": [{"ext": "vtt", "data": "   \n\n\t  "}],
            },
            "automatic_captions": {
                "en": [{"ext": "vtt", "data": "WEBVTT\n\nNOTE Empty\n"}],
            },
        }

        with patch("platforms.extractors.ytdlp.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(meta))
            item = ytdlp.extract("https://youtube.com/watch?v=emptysub")

        assert item.requires_asr is True
        assert not item.transcript

    def test_ytdlp_corrupted_json3_falls_back_to_next_or_asr(self):
        """Corrupted JSON3 string in track should not crash extract."""
        meta = {
            "title": "Corrupt JSON3",
            "uploader": "Uploader",
            "webpage_url": "https://youtube.com/watch?v=badjson",
            "subtitles": {
                "zh-Hans": [{"ext": "json3", "data": "{unclosed_json: true"}],
                "en": [{"ext": "vtt", "data": "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nValid English\n"}],
            },
        }

        with patch("platforms.extractors.ytdlp.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(meta))
            item = ytdlp.extract("https://youtube.com/watch?v=badjson")

        # Should fall back to the valid English VTT track
        assert item.requires_asr is False
        assert len(item.transcript) == 1
        assert item.transcript[0].text == "Valid English"


# ==============================================================================
# Suite 2: Feature 5 - Map-Reduce Chunk Concurrency
# ==============================================================================


class TestFeature5AdversarialConcurrency:
    """Stress testing chunk concurrency, thread limits, out-of-order execution, and cancellations."""

    def test_worker_pool_respects_env_limit(self, monkeypatch):
        """Verify ThreadPoolExecutor worker count with various VIDSIGHT_SUMMARY_WORKERS values."""
        from concurrent.futures import ThreadPoolExecutor

        captured_workers = []
        orig_init = ThreadPoolExecutor.__init__

        def spy_init(self, *args, **kwargs):
            max_w = kwargs.get("max_workers") or (args[0] if args else None)
            captured_workers.append(max_w)
            orig_init(self, *args, **kwargs)

        monkeypatch.setattr(ThreadPoolExecutor, "__init__", spy_init)
        monkeypatch.setattr(summarization, "_call_llm_and_parse", lambda *a, **k: {"title": "OK"})

        info = ContentInfo(title="Test", duration=100)
        chunks = [f"Chunk_{i}" for i in range(20)]
        cfg = AnalyzeRequest(url="https://example.com")

        # 1. Default (no env var or standard): max 8
        captured_workers.clear()
        monkeypatch.delenv("VIDSIGHT_SUMMARY_WORKERS", raising=False)
        summarization._summarize_long(info, chunks, cfg)
        assert captured_workers[0] == 8

        # 2. Custom env var = 4
        captured_workers.clear()
        monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "4")
        summarization._summarize_long(info, chunks, cfg)
        assert captured_workers[0] == 4

        # 3. Custom env var = 16
        captured_workers.clear()
        monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "16")
        summarization._summarize_long(info, chunks, cfg)
        assert captured_workers[0] == 16

        # 4. Invalid env var string -> fallback to 8
        captured_workers.clear()
        monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "invalid_value")
        summarization._summarize_long(info, chunks, cfg)
        assert captured_workers[0] == 8

        # 5. Zero or negative env var -> minimum 1
        captured_workers.clear()
        monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "-5")
        summarization._summarize_long(info, chunks, cfg)
        assert captured_workers[0] == 1

    def test_active_thread_concurrency_bounded(self, monkeypatch):
        """Empirically measure that active concurrent threads never exceed the worker limit."""
        monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "4")

        active_threads = 0
        max_seen_threads = 0
        lock = threading.Lock()

        def slow_worker(prompt, kind_label, config, info):
            nonlocal active_threads, max_seen_threads
            with lock:
                active_threads += 1
                if active_threads > max_seen_threads:
                    max_seen_threads = active_threads
            time.sleep(0.02)
            with lock:
                active_threads -= 1
            return {"title": "OK"}

        monkeypatch.setattr(summarization, "_call_llm_and_parse", slow_worker)

        info = ContentInfo(title="Test", duration=100)
        chunks = [f"Chunk_{i}" for i in range(16)]
        cfg = AnalyzeRequest(url="https://example.com")

        summarization._summarize_long(info, chunks, cfg)
        assert max_seen_threads <= 4
        assert max_seen_threads >= 2  # Concurrency occurred

    def test_out_of_order_worker_completion_preserves_strict_chronological_order(self, monkeypatch):
        """Simulate wildly out-of-order worker completions (e.g., chunk 9 finishes first, chunk 0 finishes last).
        Assert that the reduce merge prompt receives chunks in exact 0..N-1 chronological sequence."""
        info = ContentInfo(title="Strict Order Test", duration=600)
        num_chunks = 12
        chunks = [f"Transcript_Section_{i}" for i in range(num_chunks)]
        cfg = AnalyzeRequest(url="https://example.com")

        # Inverted delays: Chunk 0 sleeps 0.05s, Chunk 11 sleeps 0.001s
        def inverted_delay_worker(prompt, kind_label, config, info):
            # Figure out which chunk this is (check in reverse to avoid prefix matches)
            for i in reversed(range(num_chunks)):
                if f"Transcript_Section_{i}" in prompt:
                    # Inverted sleep: higher index finishes much faster
                    delay = 0.001 * (num_chunks - i)
                    time.sleep(delay)
                    return {
                        "chunk_id": i,
                        "overview": f"Summary for chunk {i}",
                        "timestamp": f"{i:02d}:00",
                    }
            return {"title": "Final Merge Result"}

        passed_partials = []
        orig_merge = summarization._build_merge_prompt

        def spy_build_merge_prompt(info, partials, config):
            passed_partials.extend(partials)
            return orig_merge(info, partials, config)

        monkeypatch.setattr(summarization, "_call_llm_and_parse", inverted_delay_worker)
        monkeypatch.setattr(summarization, "_build_merge_prompt", spy_build_merge_prompt)

        res = summarization._summarize_long(info, chunks, cfg)

        assert res.get("title") == "Final Merge Result"
        assert len(passed_partials) == num_chunks
        # Verify strict chronological order in partials list
        actual_order = [p["chunk_id"] for p in passed_partials]
        expected_order = list(range(num_chunks))
        assert actual_order == expected_order, f"Order violated: {actual_order} != {expected_order}"

    def test_worker_exception_cancels_remaining_futures_cleanly(self, monkeypatch):
        """Verify that when a chunk fails, remaining tasks are cancelled, thread pool terminates cleanly,
        and the exception propagates immediately without hanging."""
        info = ContentInfo(title="Fail Video", duration=300)
        chunks = [f"Chunk_{i}" for i in range(10)]
        cfg = AnalyzeRequest(url="https://example.com")

        started_chunks = []
        lock = threading.Lock()

        def failing_worker(prompt, kind_label, config, info):
            for i in range(10):
                if f"Chunk_{i}" in prompt:
                    with lock:
                        started_chunks.append(i)
                    if i == 2:
                        # Chunk 2 fails fast
                        raise VideoSummaryError("Simulated LLM rate limit on Chunk 2")
                    time.sleep(0.05)
                    return {"title": f"Chunk {i}"}
            return {"title": "Done"}

        monkeypatch.setattr(summarization, "_call_llm_and_parse", failing_worker)

        start_time = time.time()
        with pytest.raises(VideoSummaryError, match="Simulated LLM rate limit on Chunk 2"):
            summarization._summarize_long(info, chunks, cfg)
        elapsed = time.time() - start_time

        # Should fail fast and not wait for all 10 chunks * 0.05s
        assert elapsed < 0.3
        # Not all chunks should have even started because unstarted ones get cancelled
        assert len(started_chunks) < 10

    def test_unexpected_exception_propagates_and_cleans_up(self, monkeypatch):
        """Verify unexpected exceptions (RuntimeError, MemoryError) also trigger cancellation and exit."""
        info = ContentInfo(title="Crash Video", duration=300)
        chunks = [f"CrashChunk_{i}" for i in range(8)]
        cfg = AnalyzeRequest(url="https://example.com")

        def crashing_worker(prompt, kind_label, config, info):
            if "CrashChunk_1" in prompt:
                raise RuntimeError("Unexpected memory failure in worker")
            time.sleep(0.02)
            return {"title": "OK"}

        monkeypatch.setattr(summarization, "_call_llm_and_parse", crashing_worker)

        with pytest.raises(RuntimeError, match="Unexpected memory failure in worker"):
            summarization._summarize_long(info, chunks, cfg)

    def test_language_preference_order(self):
        """Verify language ordering selects Chinese before English before others,
        and zh-Hans / zh-CN at top priority."""
        from platforms.extractors.ytdlp import _order_language_keys

        subs = {
            "fr": [],
            "en-US": [],
            "zh-TW": [],
            "zh-CN": [],
            "zh-Hans": [],
            "de": [],
            "zh": [],
            "en": [],
        }
        ordered = _order_language_keys(subs)
        # zh-Hans and zh-CN are top 2
        assert ordered[:2] == ["zh-Hans", "zh-CN"]
        # All Chinese come before English
        zh_part = ordered[:4]
        en_part = ordered[4:6]
        other_part = ordered[6:]
        assert set(zh_part) == {"zh-Hans", "zh-CN", "zh-TW", "zh"}
        assert set(en_part) == {"en-US", "en"}
        assert set(other_part) == {"fr", "de"}

    def test_format_preference_json3_over_vtt_over_srt(self):
        """When multiple formats exist for the same language, json3 is preferred over vtt over srt."""
        meta = {
            "title": "Multi Format",
            "uploader": "Uploader",
            "webpage_url": "https://youtube.com/watch?v=multiformat",
            "subtitles": {
                "zh-Hans": [
                    {"ext": "srt", "data": "1\n00:00:01,000 --> 00:00:02,000\nSRT Text\n"},
                    {"ext": "vtt", "data": "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nVTT Text\n"},
                    {
                        "ext": "json3",
                        "data": json.dumps({"events": [{"tStartMs": 1000, "dDurationMs": 1000, "segs": [{"utf8": "JSON3 Text"}]}]}),
                    },
                ]
            },
        }

        with patch("platforms.extractors.ytdlp.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(meta))
            item = ytdlp.extract("https://youtube.com/watch?v=multiformat")

        assert item.requires_asr is False
        assert len(item.transcript) == 1
        assert item.transcript[0].text == "JSON3 Text"

    def test_large_scale_map_reduce_stress_with_random_latencies(self, monkeypatch):
        """Stress-test Map-Reduce with 40 chunks under random concurrency latencies."""
        info = ContentInfo(title="Stress Video", duration=3600)
        num_chunks = 40
        chunks = [f"Section_{i:03d}" for i in range(num_chunks)]
        cfg = AnalyzeRequest(url="https://example.com")

        def random_latency_worker(prompt, kind_label, config, info):
            # Introduce random sleep to simulate network variability
            time.sleep(random.uniform(0.001, 0.01))
            for i in reversed(range(num_chunks)):
                if f"Section_{i:03d}" in prompt:
                    return {"chunk_id": i, "content": f"Summary {i}"}
            return {"title": "Merged All"}

        passed_partials = []
        orig_merge = summarization._build_merge_prompt

        def spy_merge(info, partials, config):
            passed_partials.extend(partials)
            return orig_merge(info, partials, config)

        monkeypatch.setattr(summarization, "_call_llm_and_parse", random_latency_worker)
        monkeypatch.setattr(summarization, "_build_merge_prompt", spy_merge)

        summarization._summarize_long(info, chunks, cfg)

        assert len(passed_partials) == num_chunks
        assert [p["chunk_id"] for p in passed_partials] == list(range(num_chunks))

    def test_single_and_empty_chunks_boundary(self, monkeypatch):
        """Verify boundary cases: 1 chunk and 0 chunks."""
        info = ContentInfo(title="Single", duration=10)
        cfg = AnalyzeRequest(url="https://example.com")

        monkeypatch.setattr(summarization, "_call_llm_and_parse", lambda *a, **k: {"title": "OK"})

        # 1 chunk
        res_1 = summarization._summarize_long(info, ["Only chunk"], cfg)
        assert res_1 == {"title": "OK"}

        # 0 chunks
        res_0 = summarization._summarize_long(info, [], cfg)
        assert res_0 == {"title": "OK"}
