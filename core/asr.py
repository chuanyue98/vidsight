"""Local speech-to-text via faster-whisper, plus the URL/file transcribe flows."""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any

from core.models import SubtitleLine, VideoSummaryError
from core.net import download_audio

_WHISPER_MODELS: dict[tuple[str, str, str], Any] = {}
_WHISPER_MODELS_LOCK = threading.Lock()
# Each loaded Whisper model can be 100s of MB to several GB, so never keep more
# than this many resident; the least-recently-used one is evicted on overflow.
_MAX_CACHED_WHISPER_MODELS = 2


def transcribe_audio(
    audio_path: Path,
    work_dir: Path,
    model: str,
    language: str,
    progress_callback=None,
) -> list[SubtitleLine]:
    whisper = get_whisper_model(model)

    segments, info = whisper.transcribe(
        str(audio_path),
        language=normalize_asr_language(language),
        condition_on_previous_text=False,
        vad_filter=True,
    )

    total_duration = float(getattr(info, "duration", 0) or 0)
    lines = []
    transcript_parts = []

    for segment in segments:
        text = segment.text.strip()
        if not text:
            continue
        lines.append(SubtitleLine(start=segment.start, end=segment.end, text=text))
        transcript_parts.append(text)

        if progress_callback is not None and total_duration > 0:
            progress_callback(segment.end, total_duration)

    transcript = "\n".join(transcript_parts).strip()
    transcript_path = work_dir / f"{audio_path.stem}.txt"
    transcript_path.write_text(transcript, encoding="utf-8")
    return lines


def get_whisper_model(model: str) -> Any:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise VideoSummaryError(
            "缺少 Python 包 `faster-whisper`。\n安装参考:\n  ./install_local_deps.sh\n或手动执行: uv sync"
        ) from exc

    device = os.environ.get("VIDSIGHT_ASR_DEVICE", "cpu")
    compute_type = os.environ.get("VIDSIGHT_ASR_COMPUTE_TYPE", "int8")
    key = (model, device, compute_type)
    # Hold the lock across the load: a Whisper model is heavy, so letting two
    # threads load the same one concurrently risks transient OOM.
    with _WHISPER_MODELS_LOCK:
        whisper = _WHISPER_MODELS.get(key)
        if whisper is not None:
            # Mark as most-recently-used so eviction keeps the hot models.
            _WHISPER_MODELS.pop(key)
            _WHISPER_MODELS[key] = whisper
            return whisper
        new_whisper = WhisperModel(model, device=device, compute_type=compute_type)
        _WHISPER_MODELS[key] = new_whisper
        if len(_WHISPER_MODELS) > _MAX_CACHED_WHISPER_MODELS:
            oldest_key, oldest_model = next(iter(_WHISPER_MODELS.items()))
            del _WHISPER_MODELS[oldest_key]
            del oldest_model
        return new_whisper


def normalize_asr_language(language: str) -> str | None:
    value = language.strip().lower()
    if not value or value == "auto":
        return None
    aliases = {"chinese": "zh", "中文": "zh", "zh-cn": "zh", "mandarin": "zh"}
    return aliases.get(value, value)


def transcribe_video_url(
    url: str,
    work_dir: str | None,
    keep_files: bool,
    model: str,
    language: str,
    progress_callback=None,
) -> list[SubtitleLine]:
    if work_dir:
        directory = Path(work_dir)
        directory.mkdir(parents=True, exist_ok=True)
        audio_path = download_audio(url, directory)
        transcript = transcribe_audio(audio_path, directory, model, language, progress_callback)
    else:
        with tempfile.TemporaryDirectory(prefix="video-summarizer-") as temp_dir:
            directory = Path(temp_dir)
            audio_path = download_audio(url, directory)
            transcript = transcribe_audio(audio_path, directory, model, language, progress_callback)
            if keep_files:
                keep_dir = Path("video-summarizer-work")
                keep_dir.mkdir(exist_ok=True)
                for path in directory.iterdir():
                    shutil.copy2(path, keep_dir / path.name)

    if not transcript:
        raise VideoSummaryError("转写结果为空。")
    return transcript


def transcribe_local_file(
    file_path: Path,
    work_dir: Path,
    model: str,
    language: str,
    progress_callback=None,
) -> list[SubtitleLine]:
    """Transcribe a local audio/video file directly."""
    if not file_path.is_file():
        raise VideoSummaryError(f"文件不存在或不是有效文件: {file_path}")

    # transcribe_audio handles both audio and video files supported by ffmpeg/whisper
    return transcribe_audio(file_path, work_dir, model, language, progress_callback)
