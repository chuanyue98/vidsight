"""Tests for raw extraction decoupling + perception layer.

All tests use Mocks — no real network calls are made.
"""

from __future__ import annotations

import contextlib
import json
import threading
from pathlib import Path
from unittest.mock import patch

from core.models import SubtitleLine, VideoSummaryError
from platforms.base import ContentInfo, ContentItem
from platforms.options import is_ocr_enabled, ocr_scope

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_item(
    platform: str = "test",
    *,
    transcript: list[SubtitleLine] | None = None,
    images: list[str] | None = None,
    blocks: list[dict] | None = None,
    source_url: str = "https://example.com/v",
    requires_asr: bool = False,
    transcript_source: str | None = "text",
) -> ContentItem:
    return ContentItem(
        platform=platform,
        info=ContentInfo(title="Test Item", content_type="note"),
        source_url=source_url,
        images=images,
        blocks=blocks,
        transcript=transcript,
        transcript_source=transcript_source,
        requires_asr=requires_asr,
    )


# ---------------------------------------------------------------------------
# 1. OCR scope / options tests
# ---------------------------------------------------------------------------


class TestOcrScope:
    def test_default_is_true(self):
        assert is_ocr_enabled() is True

    def test_scope_disables_ocr(self):
        with ocr_scope(False):
            assert is_ocr_enabled() is False
        assert is_ocr_enabled() is True

    def test_scope_nested(self):
        with ocr_scope(True):
            assert is_ocr_enabled() is True
            with ocr_scope(False):
                assert is_ocr_enabled() is False
            assert is_ocr_enabled() is True

    def test_scope_exception_recovery(self):
        """OCR flag must be restored even if an exception is raised inside the scope."""
        with contextlib.suppress(RuntimeError):
            with ocr_scope(False):
                raise RuntimeError("simulated error")
        assert is_ocr_enabled() is True

    def test_concurrent_isolation(self):
        """Each thread gets its own OCR flag value."""
        results: dict[int, bool] = {}

        def worker(tid: int, enabled: bool) -> None:
            with ocr_scope(enabled):
                import time
                time.sleep(0.02)  # Let other threads run
                results[tid] = is_ocr_enabled()

        threads = [
            threading.Thread(target=worker, args=(0, True)),
            threading.Thread(target=worker, args=(1, False)),
            threading.Thread(target=worker, args=(2, True)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert results[0] is True
        assert results[1] is False
        assert results[2] is True


# ---------------------------------------------------------------------------
# 2. extract_raw / resolve_content OCR decoupling
# ---------------------------------------------------------------------------


class TestExtractRawDecoupling:
    def test_extract_raw_skips_ocr_in_media_helpers(self):
        """extract_raw sets OCR off; maybe_ocr_images should return '' immediately."""
        from platforms.media_helpers import maybe_ocr_images

        with ocr_scope(False):
            result = maybe_ocr_images(["https://example.com/img.jpg"])
        assert result == ""

    def test_resolve_content_ocr_true_allows_maybe_ocr(self):
        """resolve_content with include_ocr=True keeps OCR enabled inside extractor."""
        captured: list[bool] = []

        def fake_extractor(url: str, raw_cookies: str | None = None) -> ContentItem:
            captured.append(is_ocr_enabled())
            return _make_item()

        from platforms.extractors import xiaohongshu
        from platforms.resolver import resolve_content

        with patch.object(xiaohongshu, "match", return_value=True), \
                patch.object(xiaohongshu, "extract", fake_extractor):
            resolve_content("https://www.xiaohongshu.com/explore/abc123", include_ocr=True)

        assert captured == [True]

    def test_extract_raw_disables_ocr_inside_extractor(self):
        """extract_raw -> resolve_content(include_ocr=False) -> extractor sees OCR=False."""
        captured: list[bool] = []

        def fake_extractor(url: str, raw_cookies: str | None = None) -> ContentItem:
            captured.append(is_ocr_enabled())
            return _make_item()

        from platforms import extract_raw
        from platforms.extractors import xiaohongshu

        with patch.object(xiaohongshu, "match", return_value=True), \
                patch.object(xiaohongshu, "extract", fake_extractor):
            extract_raw("https://www.xiaohongshu.com/explore/abc123")

        assert captured == [False]

    def test_extract_raw_xiaohongshu_no_ocr(self):
        """When extract_raw is called, xiaohongshu OCR branch is skipped."""
        from platforms import extract_raw
        from platforms.extractors import xiaohongshu

        note_state = {
            "note": {
                "noteDetailMap": {
                    "abc": {
                        "note": {
                            "noteId": "abc",
                            "title": "Test Note",
                            "desc": "Hello world",
                            "imageList": [{"urlDefault": "https://sns.xhscdn.com/img.jpg"}],
                        }
                    }
                }
            }
        }

        with patch.object(xiaohongshu, "fetch_page", return_value=("<html></html>", "https://www.xiaohongshu.com/explore/abc")), \
                patch.object(xiaohongshu, "extract_initial_state", return_value=note_state), \
                patch("platforms.extractors.xiaohongshu.download_image"), \
                patch("platforms.extractors.xiaohongshu.ocr_images") as mock_ocr:
            item = extract_raw("https://www.xiaohongshu.com/explore/abc")

        # OCR should NOT have been called
        mock_ocr.assert_not_called()
        assert item.platform == "xiaohongshu"

    def test_extract_raw_reddit_no_ocr(self):
        """When extract_raw is called, reddit _maybe_ocr returns '' immediately."""
        from platforms.extractors.reddit import _maybe_ocr

        with ocr_scope(False):
            result = _maybe_ocr(["https://i.redd.it/abc.jpg"])
        assert result == ""

    def test_extract_raw_builds_document_item_no_ocr(self):
        """build_document_item with images but OCR disabled => no ocr_text block."""
        from platforms.media_helpers import build_document_item

        info = ContentInfo(title="Test Doc", content_type="note")
        with ocr_scope(False):
            item = build_document_item(
                "webpage",
                info,
                "https://example.com/doc",
                text="Short text",
                images=["https://example.com/img.jpg"],
                ocr_if_short=True,
            )

        assert item.blocks is not None
        ocr_blocks = [b for b in item.blocks if b.get("type") == "ocr_text"]
        assert ocr_blocks == []

    def test_resolve_content_still_runs_ocr_by_default(self):
        """The default resolve_content (include_ocr=True) must keep OCR enabled."""
        captured: list[bool] = []

        def fake_extractor(url: str) -> ContentItem:
            captured.append(is_ocr_enabled())
            return _make_item()

        from platforms.extractors import douyin
        from platforms.resolver import resolve_content

        with patch.object(douyin, "match", return_value=True), \
                patch.object(douyin, "extract", fake_extractor):
            resolve_content("https://www.douyin.com/video/123")

        assert captured == [True]


# ---------------------------------------------------------------------------
# 3. Perception: serialize_raw_content
# ---------------------------------------------------------------------------


class TestSerializeRawContent:
    def test_basic_serialization(self):
        from core.perception import serialize_raw_content

        item = _make_item(
            "bilibili",
            transcript=[SubtitleLine(0.0, 2.0, "Hello world")],
            images=["https://example.com/img.jpg"],
            source_url="https://bilibili.com/video/BV123",
        )
        result = serialize_raw_content(item, entry_id="bilibili:BV123")

        assert result["id"] == "bilibili:BV123"
        assert result["platform"] == "bilibili"
        assert result["source_url"] == "https://bilibili.com/video/BV123"
        assert result["images"] == ["https://example.com/img.jpg"]
        assert result["native_transcript"]["line_count"] == 1
        assert "Hello world" in result["native_transcript"]["plain_text"]
        assert result["capabilities_needed"]["has_images"] is True
        assert result["capabilities_needed"]["has_native_text"] is True
        assert result["capabilities_needed"]["requires_asr"] is False

    def test_requires_asr_flagged(self):
        from core.perception import serialize_raw_content

        item = _make_item("youtube", requires_asr=True, transcript_source=None)
        item.transcript = None
        result = serialize_raw_content(item)

        assert result["capabilities_needed"]["requires_asr"] is True
        assert result["capabilities_needed"]["has_native_text"] is False

    def test_has_native_subtitles(self):
        from core.perception import serialize_raw_content

        item = _make_item(
            "bilibili",
            transcript=[SubtitleLine(0.0, 2.0, "Sub line")],
            transcript_source="subtitle",
        )
        result = serialize_raw_content(item)
        assert result["capabilities_needed"]["has_native_subtitles"] is True


# ---------------------------------------------------------------------------
# 4. Perception: _resolve_archive_file
# ---------------------------------------------------------------------------


class TestResolveArchiveFile:
    def test_valid_archive_path(self, tmp_path: Path):
        from core.perception import _resolve_archive_file

        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        test_file = archive_dir / "abc" / "video.mp4"
        test_file.parent.mkdir(parents=True)
        test_file.write_bytes(b"fake video")

        result = _resolve_archive_file("/static/archives/abc/video.mp4", archive_dir)
        assert result == test_file.resolve()

    def test_path_traversal_rejected(self, tmp_path: Path):
        from core.perception import _resolve_archive_file

        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()

        # Attempt directory traversal
        result = _resolve_archive_file("/static/archives/../../etc/passwd", archive_dir)
        assert result is None

    def test_non_archive_url_returns_none(self, tmp_path: Path):
        from core.perception import _resolve_archive_file

        result = _resolve_archive_file("https://example.com/img.jpg", tmp_path)
        assert result is None

    def test_none_archive_dir_returns_none(self):
        from core.perception import _resolve_archive_file

        result = _resolve_archive_file("/static/archives/abc/img.jpg", None)
        assert result is None

    def test_missing_file_returns_none(self, tmp_path: Path):
        from core.perception import _resolve_archive_file

        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()

        result = _resolve_archive_file("/static/archives/missing.jpg", archive_dir)
        assert result is None


# ---------------------------------------------------------------------------
# 5. Perception: enrich_with_ocr
# ---------------------------------------------------------------------------


class TestEnrichWithOcr:
    def test_local_archive_ocr(self, tmp_path: Path):
        """Local archive images are read and passed to ocr_images."""
        from core.perception import enrich_with_ocr

        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        img_file = archive_dir / "img.jpg"
        img_file.write_bytes(b"\xff\xd8\xff fake-jpeg")

        with patch("core.perception.ocr_images", return_value="归档图片文字") as mock_ocr:
            result = enrich_with_ocr(
                ["/static/archives/img.jpg"],
                archive_dir=archive_dir,
            )

        mock_ocr.assert_called_once()
        assert result == "归档图片文字"

    def test_unsafe_url_rejected(self):
        """SSRF-unsafe URLs must be skipped."""
        from core.perception import enrich_with_ocr

        with patch("core.perception._download_remote_images_indexed", return_value={}), \
                patch("core.perception.check_url_safety", side_effect=VideoSummaryError("unsafe")):
            result = enrich_with_ocr(["http://localhost/secret.jpg"])

        assert result == ""

    def test_empty_images_returns_empty(self):
        from core.perception import enrich_with_ocr

        result = enrich_with_ocr([])
        assert result == ""

    def test_max_images_limit(self, tmp_path: Path):
        """Only up to max_images are processed."""
        from core.perception import enrich_with_ocr

        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        # Create 5 image files
        images = []
        for i in range(5):
            f = archive_dir / f"img{i}.jpg"
            f.write_bytes(b"\xff\xd8\xff x")
            images.append(f"/static/archives/img{i}.jpg")

        processed_paths: list = []

        def capture_ocr(paths):
            processed_paths.extend(paths)
            return "text"

        with patch("core.perception.ocr_images", side_effect=capture_ocr):
            enrich_with_ocr(images, archive_dir=archive_dir, max_images=3)

        assert len(processed_paths) == 3

    def test_ocr_failure_returns_empty(self, tmp_path: Path):
        """OCR failure should return '' without raising."""
        from core.perception import enrich_with_ocr

        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        img_file = archive_dir / "img.jpg"
        img_file.write_bytes(b"\xff\xd8\xff x")

        with patch("core.perception.ocr_images", side_effect=Exception("ocr boom")):
            result = enrich_with_ocr(["/static/archives/img.jpg"], archive_dir=archive_dir)

        assert result == ""


# ---------------------------------------------------------------------------
# 6. Perception: apply_ocr_to_blocks_and_lines
# ---------------------------------------------------------------------------


class TestApplyOcrToBlocksAndLines:
    def test_adds_ocr_text_block(self):
        from core.perception import apply_ocr_to_blocks_and_lines

        blocks = [{"type": "text", "text": "Hello"}]
        lines = [SubtitleLine(0, 0, "Hello")]
        new_blocks, new_lines = apply_ocr_to_blocks_and_lines(blocks, lines, "OCR text")

        ocr_blocks = [b for b in new_blocks if b.get("type") == "ocr_text"]
        assert len(ocr_blocks) == 1
        assert ocr_blocks[0]["text"] == "OCR text"

    def test_idempotent_no_duplicate_ocr(self):
        """Calling twice should not accumulate two OCR blocks."""
        from core.perception import apply_ocr_to_blocks_and_lines

        blocks = [{"type": "text", "text": "Base text"}]
        lines = [SubtitleLine(0, 0, "Base text")]

        # First application
        blocks1, lines1 = apply_ocr_to_blocks_and_lines(blocks, lines, "OCR result")

        # Second application with same OCR text
        blocks2, lines2 = apply_ocr_to_blocks_and_lines(blocks1, lines1, "OCR result")

        ocr_blocks = [b for b in blocks2 if b.get("type") == "ocr_text"]
        assert len(ocr_blocks) == 1

    def test_replaces_old_ocr_block(self):
        """Old ocr_text blocks are removed before adding the new one."""
        from core.perception import apply_ocr_to_blocks_and_lines

        blocks = [
            {"type": "text", "text": "Main content"},
            {"type": "ocr_text", "text": "Old OCR"},
        ]
        lines = [SubtitleLine(0, 0, "Main content\n\nOld OCR")]

        new_blocks, new_lines = apply_ocr_to_blocks_and_lines(blocks, lines, "New OCR")

        ocr_blocks = [b for b in new_blocks if b.get("type") == "ocr_text"]
        assert len(ocr_blocks) == 1
        assert ocr_blocks[0]["text"] == "New OCR"
        assert "Old OCR" not in "\n".join(b.get("text", "") for b in new_blocks if b.get("type") != "ocr_text")

    def test_timed_subtitles_remain_unchanged_when_ocr_is_replaced(self):
        from core.perception import apply_ocr_to_blocks_and_lines

        lines = [SubtitleLine(0, 2, "First"), SubtitleLine(2, 4, "Second")]
        blocks = [{"type": "ocr_text", "text": "Old OCR"}]

        new_blocks, new_lines = apply_ocr_to_blocks_and_lines(blocks, lines, "New OCR")

        assert new_lines == lines
        assert new_blocks == [{"type": "ocr_text", "text": "New OCR"}]

    def test_empty_ocr_text_no_ocr_block(self):
        from core.perception import apply_ocr_to_blocks_and_lines

        blocks = [{"type": "text", "text": "Content"}]
        lines = [SubtitleLine(0, 0, "Content")]

        new_blocks, new_lines = apply_ocr_to_blocks_and_lines(blocks, lines, "")

        ocr_blocks = [b for b in new_blocks if b.get("type") == "ocr_text"]
        assert len(ocr_blocks) == 0

    def test_none_blocks_and_lines(self):
        from core.perception import apply_ocr_to_blocks_and_lines

        new_blocks, new_lines = apply_ocr_to_blocks_and_lines(None, None, "New OCR")

        assert any(b.get("type") == "ocr_text" for b in new_blocks)
        assert new_lines[0].text == "New OCR"


# ---------------------------------------------------------------------------
# 7. Perception: prepare_vision_image_inputs
# ---------------------------------------------------------------------------


class TestPrepareVisionImageInputs:
    def test_local_archive_encoded(self, tmp_path: Path):
        from core.perception import prepare_vision_image_inputs

        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        # Create a fake PNG
        png_data = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
        img_file = archive_dir / "test.png"
        img_file.write_bytes(png_data)

        result = prepare_vision_image_inputs(
            ["/static/archives/test.png"],
            archive_dir=archive_dir,
        )

        assert len(result) == 1
        assert result[0]["type"] == "image_url"
        url = result[0]["image_url"]["url"]
        assert url.startswith("data:image/png;base64,")

    def test_oversized_image_skipped(self, tmp_path: Path):
        from core.perception import prepare_vision_image_inputs

        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        # Create a large fake image (over 1KB limit for this test)
        img_file = archive_dir / "big.jpg"
        img_file.write_bytes(b"\xff\xd8\xff" + b"x" * 2000)

        result = prepare_vision_image_inputs(
            ["/static/archives/big.jpg"],
            archive_dir=archive_dir,
            max_image_bytes=512,
        )

        assert result == []

    def test_remote_download_uses_requested_byte_cap_and_deduplicates_io(self, monkeypatch):
        from core import perception

        good = "https://example.com/small.png"
        oversized = "https://example.com/large.png"
        calls = []

        def fake_download(url, dest, *, headers, max_bytes):
            calls.append((url, headers, max_bytes))
            if url == oversized:
                raise VideoSummaryError("over budget")
            dest.write_bytes(b"\x89PNG\r\n\x1a\n")

        monkeypatch.setattr(perception, "stream_download", fake_download)
        result = perception.prepare_vision_image_inputs(
            [oversized, good, good], referer="https://example.com/", max_image_bytes=8,
        )
        assert calls == [(url, {"Referer": "https://example.com/"}, 8) for url in (oversized, good)]
        assert len(result) == 2
        assert result[0] == result[1]
        assert perception.prepare_vision_image_inputs([good, good], max_images=-1) == []

    def test_max_images_honored(self, tmp_path: Path):
        from core.perception import prepare_vision_image_inputs

        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        images = []
        for i in range(10):
            f = archive_dir / f"img{i}.jpg"
            f.write_bytes(b"\xff\xd8\xff" + b"x" * 100)
            images.append(f"/static/archives/img{i}.jpg")

        result = prepare_vision_image_inputs(images, archive_dir=archive_dir, max_images=3)
        assert len(result) == 3


# ---------------------------------------------------------------------------
# 8. Perception: sample_video_keyframes
# ---------------------------------------------------------------------------


class TestSampleVideoKeyframes:
    def test_missing_file_returns_empty(self):
        from core.perception import sample_video_keyframes

        result = sample_video_keyframes(Path("/nonexistent/video.mp4"))
        assert result == []

    def test_no_ffmpeg_no_av_returns_empty(self, tmp_path: Path):
        from core.perception import sample_video_keyframes

        video_file = tmp_path / "test.mp4"
        video_file.write_bytes(b"fake mp4 data")

        with patch("shutil.which", return_value=None):
            with patch.dict("sys.modules", {"av": None}):
                result = sample_video_keyframes(video_file)

        assert result == []

    def test_ffmpeg_keyframes(self, tmp_path: Path):
        """When ffmpeg succeeds, results should be base64 JPEG data URIs."""
        from core.perception import sample_video_keyframes

        video_file = tmp_path / "test.mp4"
        video_file.write_bytes(b"fake mp4")

        # Create fake frame files in temp dir
        fake_jpeg = b"\xff\xd8\xff" + b"x" * 100

        def mock_ffmpeg_run(cmd, **kwargs):
            # Find the output pattern from cmd and create fake frames
            for arg in cmd:
                if "frame_" in arg:
                    out_dir = Path(arg).parent
                    for i in range(1, 4):
                        (out_dir / f"frame_{i:03d}.jpg").write_bytes(fake_jpeg)
                    break

        with patch("shutil.which", return_value="/usr/bin/ffmpeg"), \
                patch("subprocess.run", side_effect=mock_ffmpeg_run), \
                patch("subprocess.check_output", side_effect=Exception("no ffprobe")):
            result = sample_video_keyframes(video_file, max_frames=3)

        assert len(result) > 0
        for frame in result:
            assert frame["type"] == "image_url"
            assert frame["image_url"]["url"].startswith("data:image/jpeg;base64,")


# ---------------------------------------------------------------------------
# 9. Perception: encode_media_file_for_native_video
# ---------------------------------------------------------------------------


class TestEncodeMediaFileForNativeVideo:
    def test_missing_file_returns_empty(self):
        from core.perception import encode_media_file_for_native_video

        result = encode_media_file_for_native_video(Path("/nonexistent/video.mp4"))
        assert result == []

    def test_small_video_encoded(self, tmp_path: Path):
        from core.perception import encode_media_file_for_native_video

        video_file = tmp_path / "test.mp4"
        video_file.write_bytes(b"fake mp4 data")

        result = encode_media_file_for_native_video(video_file)

        assert len(result) == 1
        assert result[0]["type"] == "video_url"
        url = result[0]["video_url"]["url"]
        assert url.startswith("data:video/mp4;base64,")

    def test_oversized_video_falls_back_to_keyframes(self, tmp_path: Path):
        from core.perception import encode_media_file_for_native_video

        video_file = tmp_path / "big.mp4"
        video_file.write_bytes(b"x" * 100)

        with patch("core.perception.sample_video_keyframes", return_value=[{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,abc"}}]) as mock_kf:
            result = encode_media_file_for_native_video(video_file, max_bytes=10)

        mock_kf.assert_called_once_with(video_file)
        assert len(result) == 1

    def test_mp3_audio_encoded(self, tmp_path: Path):
        from core.perception import encode_media_file_for_native_video

        audio_file = tmp_path / "test.mp3"
        audio_file.write_bytes(b"fake mp3 audio")

        result = encode_media_file_for_native_video(audio_file)

        assert len(result) == 1
        assert result[0]["type"] == "input_audio"
        assert result[0]["input_audio"]["format"] == "mp3"

    def test_ogg_audio_not_supported(self, tmp_path: Path):
        """OGG is not an OpenAI native format - returns []."""
        from core.perception import encode_media_file_for_native_video

        audio_file = tmp_path / "test.ogg"
        audio_file.write_bytes(b"fake ogg data")

        result = encode_media_file_for_native_video(audio_file)
        assert result == []


# ---------------------------------------------------------------------------
# 10. CLI extract command tests
# ---------------------------------------------------------------------------


class TestExtractCli:
    def _make_mock_item(self):
        return _make_item(
            "xiaohongshu",
            transcript=[SubtitleLine(0, 0, "这是正文内容")],
            images=["https://example.com/img.jpg"],
            source_url="https://www.xiaohongshu.com/explore/abc123",
            transcript_source="text",
        )

    def test_format_text(self, capsys):
        from cli.extract_cmd import main

        with patch("platforms.extract_raw", return_value=self._make_mock_item()):
            rc = main(["https://www.xiaohongshu.com/explore/abc123", "--format", "text"])

        assert rc == 0
        out, _ = capsys.readouterr()
        assert "这是正文内容" in out

    def test_format_json(self, capsys):
        from cli.extract_cmd import main

        with patch("platforms.extract_raw", return_value=self._make_mock_item()):
            rc = main(["https://www.xiaohongshu.com/explore/abc123", "--format", "json"])

        assert rc == 0
        out, _ = capsys.readouterr()
        data = json.loads(out)
        assert data["platform"] == "xiaohongshu"
        assert data["native_transcript"]["plain_text"] == "这是正文内容"

    def test_format_markdown(self, capsys):
        from cli.extract_cmd import main

        with patch("platforms.extract_raw", return_value=self._make_mock_item()):
            rc = main(["https://www.xiaohongshu.com/explore/abc123", "--format", "markdown"])

        assert rc == 0
        out, _ = capsys.readouterr()
        assert "这是正文内容" in out

    def test_format_srt_with_timed_cue(self, capsys):
        from cli.extract_cmd import main

        item = self._make_mock_item()
        item.transcript = [SubtitleLine(0, 2.5, "字幕正文"), SubtitleLine(0, 0, "无时间戳的正文")]
        with patch("platforms.extract_raw", return_value=item):
            rc = main(["https://www.xiaohongshu.com/explore/abc123", "--format", "srt"])

        assert rc == 0
        out, _ = capsys.readouterr()
        assert "00:00:00,000 --> 00:00:02,500" in out
        assert "字幕正文" in out
        assert "无时间戳的正文" not in out

    def test_format_srt_no_transcript(self, capsys):
        """SRT with no transcript should return error."""
        from cli.extract_cmd import main

        item = _make_item("test")  # No transcript set explicitly
        item.transcript = None

        with patch("platforms.extract_raw", return_value=item):
            rc = main(["https://example.com/v", "--format", "srt"])

        assert rc == 1
        _, err = capsys.readouterr()
        assert "没有字幕" in err or "无法输出" in err

    def test_ocr_flag_calls_enrich(self, capsys):
        from cli.extract_cmd import main

        item = self._make_mock_item()

        with patch("platforms.extract_raw", return_value=item), \
                patch("core.perception.enrich_with_ocr", return_value="OCR结果") as mock_enrich, \
                patch("core.perception.apply_ocr_to_blocks_and_lines",
                      return_value=([], [SubtitleLine(0, 0, "这是正文内容\n\nOCR结果")])) as mock_apply:
            rc = main(["https://www.xiaohongshu.com/explore/abc123", "--ocr"])

        assert rc == 0
        mock_enrich.assert_called_once()
        mock_apply.assert_called_once()

    def test_save_to_db(self, tmp_path: Path, capsys):
        from cli.extract_cmd import main

        db_file = tmp_path / "test.db"

        with patch("platforms.extract_raw", return_value=self._make_mock_item()):
            rc = main([
                "https://www.xiaohongshu.com/explore/abc123",
                "--save",
                "--db-path", str(db_file),
            ])

        assert rc == 0
        assert db_file.exists()

    def test_save_uses_bilibili_page_id_and_preserves_existing_summary(self, tmp_path: Path, capsys):
        from cli.extract_cmd import main
        from web.library import load_analysis_record, update_analysis_summary

        db_file = tmp_path / "test.db"
        url = "https://www.bilibili.com/video/BV1xx411c7Xz?p=2"
        entry_id = "bilibili:BV1xx411c7Xz:p2"
        item = _make_item("bilibili", source_url=url, transcript=[SubtitleLine(0, 3, "字幕")])
        item.info.external_id = "BV1xx411c7Xz"
        item.info.metadata = {"page_no": 2}
        args = [url, "--format", "json", "--save", "--db-path", str(db_file)]
        with patch("platforms.extract_raw", return_value=item):
            assert main(args) == 0
            assert json.loads(capsys.readouterr().out)["id"] == entry_id
            assert json.loads(load_analysis_record(entry_id, db_file)["summary"])["mode"] == "raw"

            summary = {"overview": "已有摘要", "mode": "llm"}
            update_analysis_summary(entry_id, summary, db_file)
            assert main(args) == 0

        assert json.loads(load_analysis_record(entry_id, db_file)["summary"]) == summary

    def test_output_to_file(self, tmp_path: Path, capsys):
        from cli.extract_cmd import main

        out_file = tmp_path / "output.txt"

        with patch("platforms.extract_raw", return_value=self._make_mock_item()):
            rc = main([
                "https://www.xiaohongshu.com/explore/abc123",
                "--output", str(out_file),
            ])

        assert rc == 0
        assert out_file.is_file()
        content = out_file.read_text(encoding="utf-8")
        assert "这是正文内容" in content

    def test_extraction_error(self, capsys):
        from cli.extract_cmd import main

        with patch("platforms.extract_raw", side_effect=VideoSummaryError("not supported")):
            rc = main(["https://example.com/unknown"])

        assert rc == 1
        _, err = capsys.readouterr()
        assert "not supported" in err


# ---------------------------------------------------------------------------
# 11. CLI __main__.py dispatch
# ---------------------------------------------------------------------------


class TestCliDispatch:
    def test_extract_dispatched(self):
        from cli.__main__ import main

        with patch("cli.__main__.extract_main", return_value=0) as mock_extract:
            rc = main(["extract", "https://example.com/v"])

        assert rc == 0
        mock_extract.assert_called_once_with(["https://example.com/v"])

    def test_help_mentions_extract(self, capsys):
        from cli.__main__ import main

        rc = main([])
        assert rc == 0
        out, _ = capsys.readouterr()
        assert "extract" in out
