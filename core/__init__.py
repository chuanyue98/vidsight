"""Public API for the core package.

Implementation is split across focused modules (textproc / net / asr / archive /
main / models_store); exports are loaded lazily so lightweight consumers such as
extractors don't trigger httpx / Whisper / subprocess imports at import time.
"""

from __future__ import annotations

import importlib
from typing import Any

_EXPORTS: dict[str, str] = {
    # models
    "MissingSubtitleError": "core.models",
    "SubtitleLine": "core.models",
    "VideoSummaryError": "core.models",
    # textproc
    "STOPWORDS": "core.textproc",
    "build_document_outline": "core.textproc",
    "build_outline": "core.textproc",
    "clean_text": "core.textproc",
    "extract_keywords": "core.textproc",
    "format_time": "core.textproc",
    "is_douyin_url": "core.textproc",
    "load_transcript_file": "core.textproc",
    "normalize_url": "core.textproc",
    "render_summary": "core.textproc",
    "sentence_scores": "core.textproc",
    "split_sentences": "core.textproc",
    "summarize": "core.textproc",
    "tokenize": "core.textproc",
    "transcript_lines_to_prompt_text": "core.textproc",
    "transcript_lines_to_text": "core.textproc",
    "transcript_lines_to_timestamped_text": "core.textproc",
    # net
    "USER_AGENT": "core.net",
    "build_ytdlp_download_command": "core.net",
    "build_ytdlp_metadata_command": "core.net",
    "download_audio": "core.net",
    "download_images_concurrent": "core.net",
    "download_video_and_audio": "core.net",
    "fetch_text": "core.net",
    "require_command": "core.net",
    "run_command": "core.net",
    "should_write_danmaku": "core.net",
    "yt_dlp_command": "core.net",
    "ytdlp_request_args": "core.net",
    # asr
    "detect_asr_hardware": "core.asr",
    "get_whisper_model": "core.asr",
    "normalize_asr_language": "core.asr",
    "transcribe_audio": "core.asr",
    "transcribe_local_file": "core.asr",
    "transcribe_video_url": "core.asr",
    # archive
    "archive_content": "core.archive",
    "archive_cover": "core.archive",
    # model store
    "disk_usage": "core.models_store",
    "ensure": "core.models_store",
    "install": "core.models_store",
    "list_installed": "core.models_store",
    "load_manifest": "core.models_store",
    "models_dir": "core.models_store",
    "remove": "core.models_store",
    "resolve_funasr_model_id": "core.models_store",
    "resolve_whisper_model_id": "core.models_store",
    "verify": "core.models_store",
    # cli
    "main": "core.main",
}

_SUBMODULES = frozenset({
    "archive",
    "asr",
    "export",
    "main",
    "models",
    "models_store",
    "net",
    "ocr",
    "textproc",
})

__all__ = list(_EXPORTS)


def __getattr__(name: str) -> Any:
    if name in _EXPORTS:
        module = importlib.import_module(_EXPORTS[name])
        value = getattr(module, name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        module = importlib.import_module(f"core.{name}")
        globals()[name] = module
        return module
    raise AttributeError(f"module 'core' has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__) | set(_SUBMODULES))
