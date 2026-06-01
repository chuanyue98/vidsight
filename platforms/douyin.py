from __future__ import annotations

from .base import ContentItem, content_info_from_video
from summarize_video import get_douyin_info, is_douyin_url, video_embed_url


def match(url: str) -> bool:
    return is_douyin_url(url)


def extract(url: str) -> ContentItem:
    video_info, play_url = get_douyin_info(url)
    info = content_info_from_video(video_info)
    return ContentItem(
        platform="douyin",
        info=info,
        source_url=url,
        media_url=play_url,
        embed_url=video_embed_url(video_info),
        requires_asr=True,
    )
