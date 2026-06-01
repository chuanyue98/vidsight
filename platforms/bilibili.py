from __future__ import annotations

from .base import ContentItem, content_info_from_video
from summarize_video import (
    MissingSubtitleError,
    canonical_bilibili_url,
    get_bilibili_info,
    load_bilibili_subtitles,
    parse_bilibili_url,
    video_embed_url,
)


def match(url: str) -> bool:
    return "bilibili.com/video/" in url


def extract(url: str) -> ContentItem:
    video_id, requested_page = parse_bilibili_url(url)
    source_url = canonical_bilibili_url(video_id, requested_page)
    video_info = get_bilibili_info(video_id, requested_page)
    embed_url = video_embed_url(video_info)
    info = content_info_from_video(video_info)
    try:
        lines = load_bilibili_subtitles(video_info)
    except MissingSubtitleError:
        return ContentItem(
            platform="bilibili",
            info=info,
            source_url=source_url,
            media_url=source_url,
            embed_url=embed_url,
            requires_asr=True,
        )

    return ContentItem(
        platform="bilibili",
        info=info,
        source_url=source_url,
        media_url=source_url,
        embed_url=embed_url,
        transcript=lines,
        transcript_source="subtitle",
    )
