from __future__ import annotations

from .base import ContentItem
from summarize_video import get_douyin_info, is_douyin_url, video_embed_url


def match(url: str) -> bool:
    return is_douyin_url(url)


def extract(url: str) -> ContentItem:
    info, play_url = get_douyin_info(url)
    return ContentItem(
        platform="douyin",
        info=info,
        source_url=url,
        media_url=play_url,
        embed_url=video_embed_url(info),
        requires_asr=True,
    )
