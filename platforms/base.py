from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from core import VideoSummaryError
from core.models import SubtitleLine

from .htmlblocks import blocks_to_text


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


def register_match_extract(match_func, extract_func):
    """Helper decorator to register match and extract functions."""
    def wrapper(url, **kwargs):
        if match_func(url):
            return extract_func(url, **kwargs)
        raise VideoSummaryError("URL not matched")
    return wrapper


def extract_numeric_id_from_url(url: str, patterns: list[str]) -> int | str | None:
    """Extract numeric ID from URL using provided patterns."""
    for pattern in patterns:
        match = re.search(pattern, url)
        if match and match.group(1).isdigit():
            return int(match.group(1))
    return None


def extract_text_content(html: str) -> str | None:
    """Extract text content from HTML."""
    return blocks_to_text(blocks_from_html(html))


def blocks_from_html(html: str) -> list[dict]:
    """Convert HTML to blocks."""
    # This function would need to be implemented based on the actual HTML parsing needs
    return []
