from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.models import SubtitleLine, VideoInfo


@dataclass
class ContentInfo:
    title: str
    content_type: str = "video"
    external_id: str | None = None
    author: str | None = None
    owner: str | None = None
    description: str | None = None
    pic: str | None = None
    duration: int | None = None
    page_no: int = 1
    page_title: str | None = None
    bvid: str | None = None
    aid: int | None = None
    cid: int | None = None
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


def content_info_from_video(info: VideoInfo, content_type: str = "video") -> ContentInfo:
    return ContentInfo(
        title=info.title,
        content_type=content_type,
        external_id=info.bvid,
        author=info.owner,
        owner=info.owner,
        description=info.description,
        pic=info.pic,
        duration=info.duration,
        page_no=info.page_no,
        page_title=info.page_title,
        bvid=info.bvid,
        aid=info.aid,
        cid=info.cid,
        embed_url=info.embed_url,
    )
