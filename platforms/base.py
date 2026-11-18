from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.models import SubtitleLine

from .htmlblocks import blocks_to_text, html_to_blocks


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


def extract_text_content(html: str) -> str:
    """Extract text content from HTML."""
    return blocks_to_text(html_to_blocks(html))
