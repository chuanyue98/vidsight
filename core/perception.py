"""Independent media-perception enhancement layer.

Provides pure functions for OCR enrichment, vision image preparation,
video keyframe sampling, and raw content serialization. Does NOT call
LLMs, run ASR, or write to any database — it is a stateless helper
layer consumed by the CLI and web API alike.
"""

from __future__ import annotations

import base64
import logging
import shutil
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from core.models import SubtitleLine
from core.net import (
    USER_AGENT,  # noqa: F401 (re-exported for callers)
    check_url_safety,
    read_limited_response_bytes,  # noqa: F401
    safe_urlopen,  # noqa: F401
    sanitize_image_suffix,
    stream_download,
)
from core.ocr import ocr_images
from core.textproc import transcript_lines_to_text, transcript_lines_to_timestamped_text
from platforms.base import ContentItem

logger = logging.getLogger(__name__)

_VIDEO_SUFFIXES = frozenset({".mp4", ".webm", ".mov", ".m4v", ".mkv"})
_AUDIO_SUFFIXES = frozenset({".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac"})


def _download_remote_images_indexed(
    urls: list[str],
    work_dir: Path,
    referer: str | None,
) -> dict[str, Path]:
    """Download each URL individually, returning a url -> Path map for successful ones."""
    result: dict[str, Path] = {}
    headers: dict[str, str] | None = {"Referer": referer} if referer else None
    for idx, url in enumerate(urls):
        suffix = sanitize_image_suffix(url)
        dest = work_dir / f"img_{idx:03d}{suffix}"
        try:
            stream_download(url, dest, headers=headers)
            result[url] = dest
        except Exception:
            pass  # Skip failed downloads silently
    return result


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------


def serialize_raw_content(
    item: ContentItem,
    entry_id: str | None = None,
) -> dict[str, Any]:
    """Serialize a ContentItem into a structured dict for storage or display.

    No OCR, ASR or LLM calls are made here — this is a pure data transform.
    """
    lines: list[SubtitleLine] = list(item.transcript or [])
    return {
        "id": entry_id,
        "platform": item.platform,
        "source_url": item.source_url,
        "media_url": item.media_url,
        "embed_url": item.embed_url,
        "info": asdict(item.info),
        "images": list(item.images or []),
        "blocks": list(item.blocks or []),
        "native_transcript": {
            "source": item.transcript_source,
            "line_count": len(lines),
            "plain_text": transcript_lines_to_text(lines),
            "timestamped_text": transcript_lines_to_timestamped_text(lines),
            "lines": [asdict(line) for line in lines],
        },
        "capabilities_needed": {
            "requires_asr": bool(item.requires_asr),
            "has_images": bool(item.images),
            "has_native_subtitles": bool(
                item.transcript and item.transcript_source in ("subtitle", "lyric")
            ),
            "has_native_text": bool(item.transcript or item.blocks),
        },
    }


# ---------------------------------------------------------------------------
# Archive path resolution (private helper)
# ---------------------------------------------------------------------------

_ARCHIVE_PREFIX = "/static/archives/"


def _resolve_archive_file(url_or_path: str, archive_dir: Path | None) -> Path | None:
    """Resolve a /static/archives/... URL to a local file path safely.

    Returns None if the path does not map to an accessible local file or if
    the resolved path would escape the archive directory (path-traversal guard).
    """
    if archive_dir is None:
        return None
    if not url_or_path.startswith(_ARCHIVE_PREFIX):
        return None
    rel = url_or_path[len(_ARCHIVE_PREFIX):]
    base_dir = archive_dir.resolve()
    target = (base_dir / rel).resolve()
    if not target.is_relative_to(base_dir):
        logger.warning("Path traversal attempt blocked: %s", url_or_path)
        return None
    if not target.is_file():
        return None
    return target


# ---------------------------------------------------------------------------
# OCR enrichment
# ---------------------------------------------------------------------------


def enrich_with_ocr(
    images: list[str],
    *,
    referer: str | None = None,
    archive_dir: Path | None = None,
    max_images: int = 10,
) -> str:
    """Run OCR on a list of image URLs / archive paths and return extracted text.

    Local archive files are read directly; remote URLs are SSRF-checked before
    downloading. Returns '' on any error — never raises.
    """
    if not images:
        return ""

    # Preserve insertion order while tracking position for merging.
    ordered: list[tuple[str, str]] = []  # (kind, url_or_path)

    for img in images[:max_images]:
        if not isinstance(img, str) or not img.strip():
            continue
        archive_path = _resolve_archive_file(img, archive_dir)
        if archive_path is not None:
            ordered.append(("local", img))
        else:
            try:
                check_url_safety(img)
            except Exception:
                logger.warning("Skipping unsafe OCR image URL: %s", img)
                continue
            ordered.append(("remote", img))

    if not ordered:
        return ""

    # Collect remote URLs for batch download
    remote_url_list = [url for kind, url in ordered if kind == "remote"]

    try:
        with tempfile.TemporaryDirectory(prefix="vidsight-perception-ocr-") as tmp_str:
            tmp_dir = Path(tmp_str)
            # Map URL -> downloaded Path; download individually to track failures correctly
            downloaded: dict[str, Path] = {}
            if remote_url_list:
                downloaded = _download_remote_images_indexed(remote_url_list, tmp_dir, referer)

            # Build ordered path list
            all_paths: list[Path] = []
            for kind, url in ordered:
                if kind == "local":
                    local_p = _resolve_archive_file(url, archive_dir)
                    if local_p is not None:
                        all_paths.append(local_p)
                else:
                    p = downloaded.get(url)
                    if p is not None:
                        all_paths.append(p)

            if not all_paths:
                return ""
            return ocr_images(all_paths)
    except Exception as exc:
        logger.warning("enrich_with_ocr failed: %s", exc)
        return ""


# ---------------------------------------------------------------------------
# Block / transcript merging
# ---------------------------------------------------------------------------


def apply_ocr_to_blocks_and_lines(
    blocks: list[dict[str, Any]] | None,
    lines: list[SubtitleLine] | None,
    ocr_text: str,
    fallback_title: str = "",
) -> tuple[list[dict[str, Any]], list[SubtitleLine]]:
    """Merge new OCR text into blocks and transcript lines idempotently.

    Removes existing ``type == "ocr_text"`` blocks before appending the new
    one so that repeated calls do not accumulate duplicate OCR segments.
    """
    # --- blocks ---
    base_blocks = [b for b in (blocks or []) if b.get("type") != "ocr_text"]
    if ocr_text.strip():
        base_blocks = list(base_blocks)
        base_blocks.append({"type": "ocr_text", "text": ocr_text.strip()})

    # --- lines ---
    # Rebuild base text from non-OCR blocks or existing non-pure-ocr lines
    base_text_parts: list[str] = []
    for block in [b for b in (blocks or []) if b.get("type") not in ("ocr_text", "image")]:
        t = (block.get("text") or "").strip()
        if t:
            base_text_parts.append(t)

    if not base_text_parts:
        # Fall back to existing lines that aren't pure OCR text
        for line in (lines or []):
            t = (line.text or "").strip()
            if t:
                base_text_parts.append(t)

    # Remove any trailing OCR segment from existing lines (idempotency)
    # We detect this by checking if the last part equals a previous OCR text.
    # Simpler: reconstruct cleanly.
    combined_parts = base_text_parts.copy()
    if not combined_parts and fallback_title:
        combined_parts.append(fallback_title)
    if ocr_text.strip():
        combined_parts.append(ocr_text.strip())

    combined_text = "\n\n".join(p for p in combined_parts if p).strip()
    new_lines: list[SubtitleLine] = (
        [SubtitleLine(start=0, end=0, text=combined_text)] if combined_text else []
    )

    return base_blocks, new_lines


# ---------------------------------------------------------------------------
# Vision image inputs
# ---------------------------------------------------------------------------

_MAGIC_BYTES: list[tuple[bytes, str]] = [
    (b"\x89PNG", "image/png"),
    (b"GIF8", "image/gif"),
    (b"RIFF", "image/webp"),  # RIFF....WEBP
    (b"\xff\xd8\xff", "image/jpeg"),
]


def _guess_mime(data: bytes, path: Path) -> str:
    for magic, mime in _MAGIC_BYTES:
        if data[: len(magic)] == magic:
            # Extra check for WEBP
            if magic == b"RIFF" and data[8:12] != b"WEBP":
                continue
            return mime
    ext = path.suffix.lower()
    if ext == ".png":
        return "image/png"
    if ext == ".gif":
        return "image/gif"
    if ext in (".webp",):
        return "image/webp"
    return "image/jpeg"


def prepare_vision_image_inputs(
    images: list[str],
    *,
    referer: str | None = None,
    archive_dir: Path | None = None,
    max_images: int = 6,
    max_image_bytes: int = 4 * 1024 * 1024,
) -> list[dict[str, Any]]:
    """Convert image URLs / archive paths to base64-encoded vision API inputs.

    Returns a list of ``{"type": "image_url", "image_url": {"url": "data:..."}}``.
    Skips images that are too large or unreadable.
    """
    if not images:
        return []

    ordered: list[tuple[str, str]] = []
    remote_urls: list[str] = []
    for img in images[:max_images]:
        if not isinstance(img, str) or not img.strip():
            continue
        archive_path = _resolve_archive_file(img, archive_dir)
        if archive_path is not None:
            ordered.append(("local", img))
        else:
            try:
                check_url_safety(img)
            except Exception:
                logger.warning("Skipping unsafe image URL: %s", img)
                continue
            ordered.append(("remote", img))
            remote_urls.append(img)

    if not ordered:
        return []

    result: list[dict[str, Any]] = []
    try:
        with tempfile.TemporaryDirectory(prefix="vidsight-vision-") as tmp_str:
            tmp_dir = Path(tmp_str)
            downloaded: dict[str, Path] = {}
            if remote_urls:
                downloaded = _download_remote_images_indexed(remote_urls, tmp_dir, referer)

            for kind, url in ordered:
                if kind == "local":
                    file_path = _resolve_archive_file(url, archive_dir)
                else:
                    file_path = downloaded.get(url)

                if file_path is None or not file_path.is_file():
                    continue
                size = file_path.stat().st_size
                if size == 0 or size > max_image_bytes:
                    continue

                data = file_path.read_bytes()
                if not data:
                    continue
                mime = _guess_mime(data, file_path)
                b64 = base64.b64encode(data).decode("ascii")
                result.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{b64}"},
                })
    except Exception as exc:
        logger.warning("prepare_vision_image_inputs failed: %s", exc)

    return result


# ---------------------------------------------------------------------------
# Video keyframe sampling
# ---------------------------------------------------------------------------


def sample_video_keyframes(
    media_path: Path,
    *,
    max_frames: int = 6,
) -> list[dict[str, Any]]:
    """Extract up to *max_frames* representative keyframes from a video file.

    Returns a list of ``{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,..."}}``.
    Falls back through ffmpeg → PyAV. Returns [] if neither is available or the file is absent.
    """
    if not media_path.is_file():
        return []

    # Try ffmpeg path
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        return _keyframes_via_ffmpeg(media_path, max_frames=max_frames, ffmpeg=ffmpeg)

    # Try PyAV path
    try:
        return _keyframes_via_av(media_path, max_frames=max_frames)
    except Exception as exc:
        logger.warning("sample_video_keyframes (PyAV) failed: %s", exc)
        return []


def _keyframes_via_ffmpeg(
    media_path: Path,
    *,
    max_frames: int,
    ffmpeg: str,
) -> list[dict[str, Any]]:
    try:
        with tempfile.TemporaryDirectory(prefix="vidsight-kf-") as tmp_str:
            tmp_dir = Path(tmp_str)

            # Try to get duration via ffprobe
            fps_filter = f"fps={max_frames}/60"  # default: spread over 60 s
            ffprobe = shutil.which("ffprobe")
            if ffprobe:
                try:
                    out = subprocess.check_output(
                        [ffprobe, "-v", "error", "-show_entries", "format=duration",
                         "-of", "default=noprint_wrappers=1:nokey=1", str(media_path)],
                        timeout=15,
                        text=True,
                        stderr=subprocess.DEVNULL,
                    ).strip()
                    duration = float(out)
                    if duration > 0:
                        fps_filter = f"fps={max_frames}/{duration}"
                except Exception:
                    pass

            output_pattern = str(tmp_dir / "frame_%03d.jpg")
            subprocess.run(
                [ffmpeg, "-i", str(media_path),
                 "-vf", f"{fps_filter},scale='min(1024,iw)':-2",
                 "-vframes", str(max_frames),
                 "-q:v", "3",
                 output_pattern],
                timeout=60,
                check=True,
                capture_output=True,
            )

            frames = sorted(tmp_dir.glob("frame_*.jpg"))[:max_frames]
            result: list[dict[str, Any]] = []
            for frame in frames:
                data = frame.read_bytes()
                if data:
                    b64 = base64.b64encode(data).decode("ascii")
                    result.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    })
            return result
    except Exception as exc:
        logger.warning("_keyframes_via_ffmpeg failed: %s", exc)
        return []


def _keyframes_via_av(media_path: Path, *, max_frames: int) -> list[dict[str, Any]]:
    import av  # type: ignore[import]

    result: list[dict[str, Any]] = []
    with av.open(str(media_path)) as container:
        video_stream = next(
            (s for s in container.streams if s.type == "video"), None
        )
        if video_stream is None:
            return []

        total = video_stream.frames or 0
        if total <= 0:
            # Estimate from duration
            dur = float(video_stream.duration or 0) * video_stream.time_base
            fps_val = float(video_stream.average_rate or 24)
            total = int(dur * fps_val) or 1

        step = max(1, total // max_frames)
        target_indices = {i * step for i in range(max_frames)}

        frame_idx = 0
        for frame in container.decode(video=0):
            if frame_idx in target_indices:
                # Convert to JPEG bytes
                img = frame.to_image()
                with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp_f:
                    tmp_path = Path(tmp_f.name)
                try:
                    img.save(tmp_path, format="JPEG", quality=85)
                    data = tmp_path.read_bytes()
                    if data:
                        b64 = base64.b64encode(data).decode("ascii")
                        result.append({
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                        })
                finally:
                    tmp_path.unlink(missing_ok=True)
                if len(result) >= max_frames:
                    break
            frame_idx += 1

    return result


# ---------------------------------------------------------------------------
# Media file encoding for native video/audio
# ---------------------------------------------------------------------------


def encode_media_file_for_native_video(
    media_path: Path,
    *,
    max_bytes: int = 15 * 1024 * 1024,
) -> list[dict[str, Any]]:
    """Encode a local media file as a base64 data URI for vision APIs.

    - Video files within *max_bytes*: ``{"type": "video_url", ...}``
    - Video files exceeding *max_bytes*: keyframe fallback via
      ``sample_video_keyframes``
    - Audio files within *max_bytes*: ``{"type": "input_audio", ...}``
    - Other / missing files: ``[]``
    """
    if not media_path.is_file():
        return []

    suffix = media_path.suffix.lower()
    size = media_path.stat().st_size

    if suffix in _VIDEO_SUFFIXES:
        if size > max_bytes:
            return sample_video_keyframes(media_path)
        mime_map = {
            ".mp4": "video/mp4",
            ".webm": "video/webm",
            ".mov": "video/quicktime",
            ".m4v": "video/mp4",
            ".mkv": "video/x-matroska",
        }
        mime = mime_map.get(suffix, "video/mp4")
        data = media_path.read_bytes()
        b64 = base64.b64encode(data).decode("ascii")
        return [{"type": "video_url", "video_url": {"url": f"data:{mime};base64,{b64}"}}]

    if suffix in _AUDIO_SUFFIXES:
        if size > max_bytes:
            return []
        # OpenAI native audio formats: mp3, wav
        ext = suffix.lstrip(".")
        if ext not in ("mp3", "wav"):
            return []
        data = media_path.read_bytes()
        b64 = base64.b64encode(data).decode("ascii")
        return [{"type": "input_audio", "input_audio": {"data": b64, "format": ext}}]

    return []
