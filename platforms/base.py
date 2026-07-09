from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.models import SubtitleLine


@dataclass
class ContentInfo:
    title: str
    content_type: str = "video"
    external_id: str | None = None
    author: str | None = None
    owner: str | None = None
    description: str | None = None
    pic: str | None = None
    owner_pic: str | None = None
    duration: int | None = None
    embed_url: str | None = None
    # Platform-specific extras (e.g. bilibili bvid/cid/page, zhihu sections) go
    # here so the model stays platform-agnostic.
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ContentItem:
    platform: str
    info: ContentInfo
    source_url: str
    media_url: str | None = None
    embed_url: str | None = None
    images: list[str] | None = None
    blocks: list[dict[str, Any]] | None = None
    transcript: list[SubtitleLine] | None = None
    transcript_source: str | None = None
    requires_asr: bool = False
