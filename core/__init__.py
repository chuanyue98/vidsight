"""Public API for the core package.

Implementation is split across focused modules (textproc / net / asr / archive /
main); they are re-exported here so existing ``from core import X`` call sites
keep working.
"""

from core.archive import archive_content, archive_cover
from core.asr import (
    detect_asr_hardware,
    get_whisper_model,
    normalize_asr_language,
    transcribe_audio,
    transcribe_local_file,
    transcribe_video_url,
)
from core.main import main
from core.models import MissingSubtitleError, SubtitleLine, VideoSummaryError
from core.models_store import (
    disk_usage,
    ensure,
    install,
    list_installed,
    load_manifest,
    models_dir,
    remove,
    resolve_funasr_model_id,
    resolve_whisper_model_id,
    verify,
)
from core.net import (
    USER_AGENT,
    build_ytdlp_download_command,
    build_ytdlp_metadata_command,
    download_audio,
    download_images_concurrent,
    download_video_and_audio,
    fetch_text,
    require_command,
    run_command,
    should_write_danmaku,
    yt_dlp_command,
    ytdlp_request_args,
)
from core.textproc import (
    STOPWORDS,
    build_document_outline,
    build_outline,
    clean_text,
    extract_keywords,
    format_time,
    is_douyin_url,
    load_transcript_file,
    normalize_url,
    render_summary,
    sentence_scores,
    split_sentences,
    summarize,
    tokenize,
    transcript_lines_to_prompt_text,
    transcript_lines_to_text,
    transcript_lines_to_timestamped_text,
)

__all__ = [
    # models
    "MissingSubtitleError",
    "SubtitleLine",
    "VideoSummaryError",
    # textproc
    "STOPWORDS",
    "build_document_outline",
    "build_outline",
    "clean_text",
    "extract_keywords",
    "format_time",
    "is_douyin_url",
    "load_transcript_file",
    "normalize_url",
    "render_summary",
    "sentence_scores",
    "split_sentences",
    "summarize",
    "tokenize",
    "transcript_lines_to_prompt_text",
    "transcript_lines_to_text",
    "transcript_lines_to_timestamped_text",
    # net
    "USER_AGENT",
    "build_ytdlp_download_command",
    "build_ytdlp_metadata_command",
    "download_audio",
    "download_video_and_audio",
    "fetch_text",
    "require_command",
    "run_command",
    "should_write_danmaku",
    "yt_dlp_command",
    "ytdlp_request_args",
    # asr
    "get_whisper_model",
    "normalize_asr_language",
    "transcribe_audio",
    "transcribe_local_file",
    "transcribe_video_url",
    # archive
    "archive_content",
    "archive_cover",
    # model store
    "disk_usage",
    "ensure",
    "install",
    "list_installed",
    "load_manifest",
    "models_dir",
    "remove",
    "resolve_funasr_model_id",
    "resolve_whisper_model_id",
    "verify",
    # cli
    "main",
]
