from __future__ import annotations

from .base import ContentItem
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
    info = get_bilibili_info(video_id, requested_page)
    try:
        lines = load_bilibili_subtitles(info)
    except MissingSubtitleError:
        return ContentItem(
            platform="bilibili",
            info=info,
            source_url=source_url,
            media_url=source_url,
            embed_url=video_embed_url(info),
            requires_asr=True,
        )

    return ContentItem(
        platform="bilibili",
        info=info,
        source_url=source_url,
        media_url=source_url,
        embed_url=video_embed_url(info),
        transcript=lines,
        transcript_source="subtitle",
    )
