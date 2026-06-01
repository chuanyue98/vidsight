from __future__ import annotations

from dataclasses import dataclass

from summarize_video import SubtitleLine, VideoInfo


@dataclass
class ContentItem:
    platform: str
    info: VideoInfo
    source_url: str
    media_url: str | None = None
    embed_url: str | None = None
    images: list[str] | None = None
    transcript: list[SubtitleLine] | None = None
    transcript_source: str | None = None
    requires_asr: bool = False
