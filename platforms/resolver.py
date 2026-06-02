from __future__ import annotations

from . import bilibili, douyin, xiaohongshu, ytdlp, zhihu
from .base import ContentItem
from summarize_video import VideoSummaryError, normalize_url


EXTRACTORS = [douyin, bilibili, xiaohongshu, zhihu, ytdlp]


def resolve_content(url: str) -> ContentItem:
    normalized = normalize_url(url)
    for extractor in EXTRACTORS:
        if extractor.match(normalized):
            return extractor.extract(normalized)
    raise VideoSummaryError("暂不支持该链接，请输入可公开访问的视频链接。")
