"""Tier 5: Adversarial Coverage Hardening Suite for Core and Platforms.

Empirically challenges assumptions, edge cases, error fallbacks, and boundary
conditions across core/asr.py, core/net.py, core/textproc.py, and
platforms/extractors/ytdlp.py.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

from core.asr import (
    _MAX_CACHED_WHISPER_MODELS,
    _WHISPER_MODELS,
    _WHISPER_MODELS_LOCK,
    _resolve_funasr_python,
    get_whisper_model,
    normalize_asr_api_base,
    resolve_funasr_model,
    select_asr_model,
    transcribe_video_url,
    transcribe_with_cloud_asr,
)
from core.models import VideoSummaryError
from core.net import (
    DOWNLOAD_PROGRESS_PREFIX,
    check_url_safety,
    download_audio,
    is_private_or_local_host,
    parse_download_progress,
    stream_download,
)
from core.textproc import (
    clean_subtitle_text,
    normalize_url,
    parse_json3_subtitles,
    parse_vtt_subtitles,
    split_sentences,
    tokenize,
)
from platforms.extractors import ytdlp

# ===========================================================================
# 1. Adversarial Tests for core/asr.py
# ===========================================================================


class TestASRAdversarial:
    """Adversarial challenge suite for speech-to-text, model caching, and hardware resolution."""

    def test_whisper_cache_lru_eviction_strictly_bounds_and_preserves_mru(self, monkeypatch):
        """Verify LRU cache bound (_MAX_CACHED_WHISPER_MODELS=2) retains MRU when accessed out of order.

        Scenario: Load A -> Load B -> Re-access A (making A MRU) -> Load C.
        Expected: Capacity 2 overflow evicts B (oldest), while A and C remain cached.
        """
        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cpu")
        monkeypatch.setenv("VIDSIGHT_ASR_COMPUTE_TYPE", "int8")

        with _WHISPER_MODELS_LOCK:
            _WHISPER_MODELS.clear()

        fake_instances: dict[str, MagicMock] = {
            "tiny": MagicMock(name="model_tiny"),
            "base": MagicMock(name="model_base"),
            "small": MagicMock(name="model_small"),
        }

        call_counts: dict[str, int] = {"tiny": 0, "base": 0, "small": 0}

        def fake_whisper_init(model_path, device, compute_type):
            for name in ("tiny", "base", "small"):
                if name in str(model_path):
                    call_counts[name] += 1
                    return fake_instances[name]
            return MagicMock()

        with (
            patch("core.asr.resolve_whisper_model_id", side_effect=lambda m: f"whisper-{m}"),
            patch("core.asr._ensure_model", side_effect=lambda mid, progress_cb=None: Path(f"/fake/{mid}")),
            patch("faster_whisper.WhisperModel", side_effect=fake_whisper_init),
        ):
            # Step 1: Load tiny
            m1 = get_whisper_model("tiny")
            assert m1 is fake_instances["tiny"]
            assert call_counts["tiny"] == 1

            # Step 2: Load base
            m2 = get_whisper_model("base")
            assert m2 is fake_instances["base"]
            assert call_counts["base"] == 1

            # Step 3: Re-access tiny (MRU refresh)
            m1_again = get_whisper_model("tiny")
            assert m1_again is fake_instances["tiny"]
            assert call_counts["tiny"] == 1  # Cache hit, no new instance

            # Step 4: Load small -> capacity (2) exceeded, base must be evicted
            m3 = get_whisper_model("small")
            assert m3 is fake_instances["small"]
            assert call_counts["small"] == 1

            with _WHISPER_MODELS_LOCK:
                assert len(_WHISPER_MODELS) == _MAX_CACHED_WHISPER_MODELS
                keys = [k[0] for k in _WHISPER_MODELS.keys()]
                assert "base" not in keys
                assert "tiny" in keys
                assert "small" in keys

            # Step 5: Access tiny again -> still resident
            get_whisper_model("tiny")
            assert call_counts["tiny"] == 1

            # Step 6: Access base -> was evicted, must reload
            get_whisper_model("base")
            assert call_counts["base"] == 2

    def test_cloud_asr_resilience_to_malformed_and_edge_responses(self, tmp_path):
        """Transcribe with Cloud ASR against empty bodies, missing timestamps, and HTTP faults."""
        audio_file = tmp_path / "adversarial_sample.mp3"
        audio_file.write_bytes(b"dummy-mp3-bytes")

        # 1. Empty body returns empty list and creates empty text file without crash
        mock_resp_empty = MagicMock()
        mock_resp_empty.raise_for_status.return_value = None
        mock_resp_empty.json.return_value = {}

        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.post.return_value = mock_resp_empty

        with patch("core.asr.httpx.Client", return_value=mock_client):
            lines = transcribe_with_cloud_asr(
                audio_file,
                tmp_path,
                language="zh",
                api_base="https://cloud-asr.example.com/v1",
            )
            assert lines == []
            out_txt = tmp_path / f"{audio_file.stem}.txt"
            assert out_txt.exists()
            assert out_txt.read_text(encoding="utf-8") == ""

        # 2. Segments with None/missing start and end timestamps (safe default to 0.0)
        mock_resp_null_times = MagicMock()
        mock_resp_null_times.raise_for_status.return_value = None
        mock_resp_null_times.json.return_value = {
            "segments": [
                {"start": None, "end": None, "text": " 第一段无时间戳 "},
                {"start": 0, "end": 4.5, "text": " 第二段 "},
            ]
        }
        mock_client.post.return_value = mock_resp_null_times

        with patch("core.asr.httpx.Client", return_value=mock_client):
            lines2 = transcribe_with_cloud_asr(
                audio_file,
                tmp_path,
                language="zh",
                api_base="https://cloud-asr.example.com/v1",
            )
            assert len(lines2) == 2
            assert lines2[0].start == 0.0
            assert lines2[0].end == 0.0
            assert lines2[0].text == "第一段无时间戳"
            assert lines2[1].start == 0.0
            assert lines2[1].end == 4.5
            assert lines2[1].text == "第二段"

        # 3. HTTP 502 Bad Gateway raises structured VideoSummaryError
        mock_err_resp = MagicMock()
        mock_err_resp.status_code = 502
        mock_err_resp.text = "<html>502 Bad Gateway</html>"
        mock_client.post.side_effect = httpx.HTTPStatusError(
            "Bad Gateway", request=MagicMock(), response=mock_err_resp
        )

        with patch("core.asr.httpx.Client", return_value=mock_client):
            with pytest.raises(VideoSummaryError, match="HTTP 502"):
                transcribe_with_cloud_asr(
                    audio_file,
                    tmp_path,
                    language="en",
                    api_base="https://cloud-asr.example.com/v1",
                )

        # 4. Invalid protocol in api_base
        with pytest.raises(VideoSummaryError, match="不支持的 ASR 接口地址协议"):
            normalize_asr_api_base("ftp://asr.server.internal/v1")

    def test_funasr_model_resolution_and_fallback_for_whisper_aliases(self, monkeypatch):
        """Verify FunASR model selection fallbacks, alias mapping, and interpreter validation."""
        # 1. In FunASR backend, Whisper model names (e.g. tiny, large-v3) map to paraformer-zh
        assert select_asr_model(None, "zh", backend="funasr", model="tiny") == "paraformer-zh"
        assert select_asr_model(None, "zh", backend="funasr", model="large-v3") == "paraformer-zh"
        assert select_asr_model(None, "zh", backend="funasr", model=None) == "paraformer-zh"

        # 2. FunASR aliases resolve properly
        assert resolve_funasr_model("sensevoicesmall") == "iic/SenseVoiceSmall"
        assert resolve_funasr_model("sense-voice") == "iic/SenseVoiceSmall"
        assert resolve_funasr_model("paraformer-zh") == "paraformer-zh"

        # 3. Invalid VIDSIGHT_FUNASR_PYTHON path raises informative VideoSummaryError
        monkeypatch.setenv("VIDSIGHT_FUNASR_PYTHON", "/opt/nonexistent/python_funasr")
        with patch("core.asr._check_funasr_available", return_value=False):
            with pytest.raises(VideoSummaryError, match="无法 import funasr"):
                _resolve_funasr_python()

    def test_transcribe_video_url_cleans_up_temp_dir_on_unhandled_failure(self):
        """When work_dir is None, verify TemporaryDirectory is securely cleaned up even if transcription fails."""
        created_temp_dirs: list[str] = []

        real_mkdtemp = tempfile.mkdtemp

        def instrumented_mkdtemp(*args, **kwargs):
            d = real_mkdtemp(*args, **kwargs)
            created_temp_dirs.append(d)
            return d

        with (
            patch("core.asr.tempfile.mkdtemp", side_effect=instrumented_mkdtemp),
            patch("core.asr.download_audio", return_value=Path("/tmp/fake_audio.mp3")),
            patch("core.asr.transcribe_audio", side_effect=RuntimeError("Whisper OOM or driver crash")),
        ):
            with pytest.raises(RuntimeError, match="Whisper OOM"):
                transcribe_video_url(
                    url="https://example.com/fail_video",
                    work_dir=None,
                    keep_files=False,
                )

        assert len(created_temp_dirs) >= 1
        for temp_dir in created_temp_dirs:
            assert not Path(temp_dir).exists(), f"Temp directory leaked: {temp_dir}"


# ===========================================================================
# 2. Adversarial Tests for core/net.py
# ===========================================================================


class TestNetAdversarial:
    """Adversarial challenge suite for network operations, SSRF defense, and stream monitoring."""

    def test_ssrf_detector_blocks_all_private_loopback_and_link_local_addresses(self, monkeypatch):
        """Ensure check_url_safety blocks private IPs, loopback, link-local, and non-HTTP schemes."""
        monkeypatch.delenv("VIDSIGHT_ALLOW_PRIVATE_NETWORK", raising=False)

        # Loopback and private IPv4 hosts
        forbidden_ipv4 = [
            "127.0.0.1",
            "localhost",
            "0.0.0.0",
            "10.0.0.1",
            "10.254.254.1",
            "172.16.0.1",
            "172.31.255.254",
            "192.168.1.1",
            "192.168.254.254",
            "169.254.169.254",  # AWS/GCP metadata service
        ]

        for host in forbidden_ipv4:
            assert is_private_or_local_host(host) is True, f"Host {host} should be identified as private/local"
            with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
                check_url_safety(f"http://{host}/media.mp4")

        # Bracketed IPv6 hosts (RFC 3986)
        forbidden_ipv6 = [
            "::1",
            "fe80::1",
        ]
        for host in forbidden_ipv6:
            assert is_private_or_local_host(host) is True, f"IPv6 host {host} should be identified as private/local"
            with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
                check_url_safety(f"http://[{host}]/media.mp4")

        # Non-HTTP schemes
        bad_schemes = [
            "file:///etc/shadow",
            "gopher://127.0.0.1:6379/_flushall",
            "ftp://ftp.example.com/audio.mp3",
            "dict://127.0.0.1:11211/stat",
        ]
        for url in bad_schemes:
            with pytest.raises(VideoSummaryError, match="不支持的 URL 协议"):
                check_url_safety(url)

        # Permitted public hosts
        assert is_private_or_local_host("8.8.8.8") is False
        assert is_private_or_local_host("example.com") is False
        assert is_private_or_local_host("www.youtube.com") is False

        # VIDSIGHT_ALLOW_PRIVATE_NETWORK bypass
        monkeypatch.setenv("VIDSIGHT_ALLOW_PRIVATE_NETWORK", "true")
        check_url_safety("http://127.0.0.1:8000/internal_media.mp4")  # Should not raise

    def test_parse_download_progress_adversarial_and_corrupt_lines(self):
        """Stress parse_download_progress against truncated, non-numeric, or zero-total lines."""
        # 1. Truncated line without tokens
        assert parse_download_progress(DOWNLOAD_PROGRESS_PREFIX) is None
        assert parse_download_progress(f"{DOWNLOAD_PROGRESS_PREFIX} 1024") is None

        # 2. Malformed counters are ignored, not reported as a reset to zero.
        assert parse_download_progress(f"{DOWNLOAD_PROGRESS_PREFIX} abc def ghi") is None
        assert parse_download_progress(f"{DOWNLOAD_PROGRESS_PREFIX} bad 100 200") is None
        assert parse_download_progress(f"{DOWNLOAD_PROGRESS_PREFIX} 0 100 200") == (0.0, 100.0)

        # 3. Total is zero or negative
        assert parse_download_progress(f"{DOWNLOAD_PROGRESS_PREFIX} 1024 0 0") is None
        assert parse_download_progress(f"{DOWNLOAD_PROGRESS_PREFIX} 1024 -500 -1000") is None

        # 4. Total is NA but total_estimate is valid (streamed formats)
        res = parse_download_progress(f"{DOWNLOAD_PROGRESS_PREFIX} 1048576 NA 2097152")
        assert res == (1048576.0, 2097152.0)

        # 5. Normal line with exact total
        res2 = parse_download_progress(f"{DOWNLOAD_PROGRESS_PREFIX} 500000 1000000 1000000")
        assert res2 == (500000.0, 1000000.0)

    def test_download_audio_ignores_incomplete_and_metadata_files(self, tmp_path):
        """In download_audio, incomplete/metadata files (.part, .ytdl, .json) are ignored."""
        work_dir = tmp_path / "audio_download_test"
        work_dir.mkdir()

        # Create temporary non-audio files
        (work_dir / "audio.part").write_bytes(b"x" * 5000)
        (work_dir / "audio.ytdl").write_bytes(b"x" * 5000)
        (work_dir / "audio.info.json").write_bytes(b"{}")

        # 1. If only incomplete files exist, raise VideoSummaryError
        with (
            patch("core.net.build_ytdlp_download_command", return_value=["echo"]),
            patch("core.net.run_command_with_stall_timeout"),
            patch("core.net.normalize_url", side_effect=lambda u: u),
        ):
            with pytest.raises(VideoSummaryError, match="没有找到下载后的音频文件"):
                download_audio("https://example.com/audio", work_dir)

        # 2. When a valid .m4a file is present, select it even if smaller than a .part file
        valid_audio = work_dir / "audio.m4a"
        valid_audio.write_bytes(b"x" * 1000)

        with (
            patch("core.net.build_ytdlp_download_command", return_value=["echo"]),
            patch("core.net.run_command_with_stall_timeout"),
            patch("core.net.normalize_url", side_effect=lambda u: u),
        ):
            chosen = download_audio("https://example.com/audio", work_dir)
            assert chosen == valid_audio

        # 3. When multiple valid files exist, select the largest one
        larger_audio = work_dir / "audio_hq.opus"
        larger_audio.write_bytes(b"x" * 8000)

        with (
            patch("core.net.build_ytdlp_download_command", return_value=["echo"]),
            patch("core.net.run_command_with_stall_timeout"),
            patch("core.net.normalize_url", side_effect=lambda u: u),
        ):
            chosen_largest = download_audio("https://example.com/audio", work_dir)
            assert chosen_largest == larger_audio

    def test_stream_download_size_cap_aborts_without_persisting_partial(self, tmp_path):
        """stream_download aborts immediately when bytes exceed max_bytes."""
        dest_file = tmp_path / "streamed_cover.jpg"

        mock_resp = MagicMock()
        mock_resp.__enter__.return_value = mock_resp
        # Deliver 64KB chunks continuously
        mock_resp.read.side_effect = [b"A" * 65536, b"B" * 65536, b"C" * 65536]

        with patch("urllib.request.urlopen", return_value=mock_resp):
            with pytest.raises(VideoSummaryError, match="大小限制"):
                stream_download(
                    "https://example.com/huge.jpg",
                    dest_file,
                    max_bytes=100000,  # 100KB cap, tripped on second chunk
                )

        # File write should not occur if max_bytes was breached before completion
        assert not dest_file.exists()


# ===========================================================================
# 3. Adversarial Tests for core/textproc.py
# ===========================================================================


class TestTextProcAdversarial:
    """Adversarial challenge suite for subtitle parsing, text cleaning, and CJK tokenization."""

    def test_vtt_srt_parser_malformed_timestamps_and_rolling_captions(self):
        """Parse VTT/SRT subtitles with missing hours, comma milliseconds, and rolling duplicates."""
        vtt_adversarial = """WEBVTT
NOTE This is a commentary block that should be ignored
STYLE
::cue { color: yellow; }
REGION id=top

1
01:23.456 --> 01:28.789
缺少小时字段的字幕行

2
00:02:10,123 --> 00:02:15,678
使用逗号毫秒的 SRT 风格行

3
00:02:15,678 --> 00:02:20,000
使用逗号毫秒的 SRT 风格行

4
00:03:00.000 --> 00:03:05.000
紧邻下一行无空行测试
00:03:05.000 --> 00:03:10.000
紧邻下一行的文本
"""
        parsed = parse_vtt_subtitles(vtt_adversarial)

        assert len(parsed) >= 4

        # 1. Short timestamp (01:23.456 -> 1*60 + 23.456 = 83.456)
        assert parsed[0].start == pytest.approx(83.456, rel=1e-3)
        assert parsed[0].end == pytest.approx(88.789, rel=1e-3)
        assert parsed[0].text == "缺少小时字段的字幕行"

        # 2. Comma milliseconds (00:02:10,123 -> 130.123)
        assert parsed[1].start == pytest.approx(130.123, rel=1e-3)
        assert parsed[1].end == pytest.approx(135.678, rel=1e-3)
        assert parsed[1].text == "使用逗号毫秒的 SRT 风格行"

        # 3. Rolling captions: Cue 3 has exact duplicate text of Cue 2 -> deduplicated!
        # The next cue in parsed should NOT be a duplicate
        assert parsed[2].text == "紧邻下一行无空行测试"
        assert parsed[3].text == "紧邻下一行的文本"

    def test_clean_subtitle_text_complex_tags_entities_and_unclosed_tags(self):
        """Verify subtitle text cleaner strips styling/timing tags and unescapes entities."""
        # Nested formatting tags
        raw1 = "<c.colorE5E5E5><b.bold>重点强调文本</b></c>"
        assert clean_subtitle_text(raw1) == "重点强调文本"

        # Timing tags inside line (e.g. word-level karaoke tags)
        raw2 = "<00:00:01.000>Hello <00:00:02.500>World <00:00:03.000>!"
        assert clean_subtitle_text(raw2) == "Hello World !"

        # HTML entities
        raw3 = "&quot;引用文本&quot; &amp; &lt;标签&gt; &#39;单引号&#39;"
        assert clean_subtitle_text(raw3) == '"引用文本" & <标签> \'单引号\''

        # Whitespace collapsing
        raw4 = "第一段\t\t文字   第二段"
        assert clean_subtitle_text(raw4) == "第一段 文字 第二段"

    def test_json3_parser_extreme_and_corrupt_structures(self):
        """Parse YouTube json3 format with missing fields, None timestamps, and corrupt segments."""
        # 1. Missing events or not a list
        assert parse_json3_subtitles({}) == []
        assert parse_json3_subtitles({"events": None}) == []
        assert parse_json3_subtitles({"events": "not a list"}) == []

        # 2. Malformed events with None timestamps and empty segs
        json3_data = {
            "events": [
                {
                    "tStartMs": None,
                    "dDurationMs": None,
                    "segs": [{"utf8": "首行字幕"}],
                },
                {
                    # Missing segs
                    "tStartMs": 5000,
                    "dDurationMs": 2000,
                },
                {
                    # Non-dict segs
                    "tStartMs": 8000,
                    "dDurationMs": 3000,
                    "segs": ["invalid_seg", None, {"utf8": "有效第二行"}],
                },
                {
                    # Duplicate of previous line (deduplicated)
                    "tStartMs": 12000,
                    "dDurationMs": 3000,
                    "segs": [{"utf8": "有效第二行"}],
                },
            ]
        }
        parsed = parse_json3_subtitles(json3_data)
        assert len(parsed) == 2
        assert parsed[0].start == 0.0
        assert parsed[0].end == 0.0
        assert parsed[0].text == "首行字幕"
        assert parsed[1].start == 8.0
        assert parsed[1].end == 11.0
        assert parsed[1].text == "有效第二行"

    def test_cjk_sentence_splitting_and_tokenization_edge_cases(self):
        """Verify CJK sentence splitting fallback and Chinese bigram tokenization."""
        # 1. Pure CJK without sentence punctuation falls back to full string
        cjk_no_punct = "这是一段完全没有标点符号的纯中文文本用于测试算法的边界情况"
        sentences = split_sentences(cjk_no_punct)
        assert len(sentences) == 1
        assert sentences[0] == cjk_no_punct

        # 2. CJK with comma-only delimiters falls back to comma split
        cjk_commas = "第一小节，第二小节，第三小节"
        comma_split = split_sentences(cjk_commas)
        assert len(comma_split) == 3

        # 3. Tokenize generates Chinese bigrams and removes stopwords
        text = "我们今天在测试人工智能系统，其实效果非常显著"
        tokens = tokenize(text)
        # "测试", "人工", "智能", "系统" should be extracted
        assert "人工" in tokens
        assert "智能" in tokens
        assert "系统" in tokens
        # Stopwords "我们", "今天", "其实", "非常" must be excluded
        assert "我们" not in tokens
        assert "今天" not in tokens
        assert "其实" not in tokens
        assert "非常" not in tokens

    def test_normalize_url_terminal_escapes_and_share_strings(self):
        """Verify URL normalization handles shell backslashes and surrounding chat text."""
        # Shell backslashes
        escaped = r"https://example.com/watch\?v\=abc12345\&t\=30s\#chapter1"
        assert normalize_url(escaped) == "https://example.com/watch?v=abc12345&t=30s#chapter1"

        # Surrounding Chinese share message
        share_msg = "【独家视频】快来看看这个精彩内容！https://www.bilibili.com/video/BV1xx411c7mD 点击查看详细"
        assert normalize_url(share_msg) == "https://www.bilibili.com/video/BV1xx411c7mD"


# ===========================================================================
# 4. Adversarial Tests for platforms/extractors/ytdlp.py
# ===========================================================================


class TestYtDlpExtractorAdversarial:
    """Adversarial challenge suite for yt-dlp metadata extraction and subtitle bypass."""

    def test_ytdlp_subtitle_language_priority_ordering(self):
        """Verify _order_language_keys enforces Chinese dialect priority then English then others."""
        input_keys = {
            "fr": [],
            "en-US": [],
            "zh-Hant": [],
            "zh-CN": [],
            "ja": [],
            "zh-Hans": [],
            "de": [],
            "zh-TW": [],
            "en": [],
        }

        ordered = ytdlp._order_language_keys(input_keys)

        # Chinese dialect priority: zh-Hans (0), zh-CN (1), zh-Hant (3), zh-TW (4)
        zh_part = [k for k in ordered if k.lower().startswith("zh")]
        assert zh_part == ["zh-Hans", "zh-CN", "zh-Hant", "zh-TW"]

        # English comes after all Chinese
        en_part = [k for k in ordered if k.lower().startswith("en")]
        assert len(en_part) == 2
        assert ordered.index("en") > ordered.index("zh-TW")

        # Other languages come last
        other_part = [k for k in ordered if not k.lower().startswith(("zh", "en"))]
        assert set(other_part) == {"fr", "ja", "de"}

    def test_ytdlp_subtitle_format_and_network_failure_fallback_resilience(self):
        """_extract_subtitles_from_metadata gracefully skips unsupported formats, corrupt JSON, and network 404s."""
        # Track 1: Unsupported format ext="ttml"
        # Track 2: Corrupt JSON in json3
        # Track 3: Remote URL 404
        # Track 4: Valid VTT (fallback destination)
        meta = {
            "subtitles": {
                "zh-Hans": [
                    {"ext": "ttml", "data": "<tt>unsupported</tt>"},
                    {"ext": "json3", "data": "{this is not valid json!}"},
                    {"ext": "vtt", "url": "https://cdn.example.com/missing.vtt"},
                ]
            },
            "automatic_captions": {
                "zh-Hans": [
                    {
                        "ext": "vtt",
                        "data": "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n自动字幕成功回退\n",
                    }
                ]
            },
        }

        def mock_urlopen_fail(req, timeout=15):
            raise urllib.error.HTTPError("url", 404, "Not Found", {}, None)

        with patch("urllib.request.urlopen", side_effect=mock_urlopen_fail):
            lines, source_type = ytdlp._extract_subtitles_from_metadata(
                meta, user_agent="TestAgent"
            )

        assert lines is not None
        assert len(lines) == 1
        assert lines[0].text == "自动字幕成功回退"
        assert source_type == "auto_subtitle"

    def test_ytdlp_extract_content_item_asr_bypass_or_fallback(self):
        """extract() sets requires_asr=False when subtitles exist and requires_asr=True when absent."""
        # 1. Subtitles present -> requires_asr=False
        meta_with_sub = {
            "id": "vid123",
            "title": "Subtitle Test Video",
            "subtitles": {
                "en": [
                    {
                        "ext": "vtt",
                        "data": "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nNative Subtitle\n",
                    }
                ]
            },
        }
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(meta_with_sub))
            item = ytdlp.extract("https://youtube.com/watch?v=vid123")
            assert item.requires_asr is False
            assert item.transcript_source == "subtitle"
            assert len(item.transcript) == 1

        # 2. No subtitles -> requires_asr=True
        meta_no_sub = {
            "id": "vid456",
            "title": "No Subtitle Video",
            "subtitles": {},
            "automatic_captions": {},
        }
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(meta_no_sub))
            item2 = ytdlp.extract("https://youtube.com/watch?v=vid456")
            assert item2.requires_asr is True
            assert item2.transcript is None

        # 3. yt-dlp error -> VideoSummaryError
        with patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, ["yt-dlp"], stderr="Geo-blocked")):
            with pytest.raises(VideoSummaryError, match="yt-dlp 无法解析该链接"):
                ytdlp.extract("https://youtube.com/watch?v=blocked")

    def test_ytdlp_extract_playlist_adversarial_stdout(self):
        """extract_playlist handles non-HTTP URLs, warning lines, and corrupted JSON entries."""
        # 1. Non-HTTP scheme rejected
        with pytest.raises(VideoSummaryError, match="播放列表链接必须是 http"):
            ytdlp.extract_playlist("file:///tmp/playlist")

        # 2. Output contains warning lines and garbage interspersed with valid JSON
        stdout_mixed = """\
WARNING: [youtube:tab] Incomplete metadata detected, continuing...
{"id": "entry1", "title": "第一集", "webpage_url": "https://youtube.com/watch?v=e1", "duration": 120}
This is not a json line at all!
{"id": "entry2", "title": "第二集", "url": "https://youtube.com/watch?v=e2", "duration": 180}
"""
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=stdout_mixed)
            items = ytdlp.extract_playlist("https://youtube.com/playlist?list=PL123")

        assert len(items) == 2
        assert items[0]["external_id"] == "entry1"
        assert items[0]["title"] == "第一集"
        assert items[1]["external_id"] == "entry2"
        assert items[1]["title"] == "第二集"
