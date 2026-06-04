from __future__ import annotations

from . import bilibili, douyin, xiaohongshu, ytdlp, zhihu
from .base import ContentItem
from core import VideoSummaryError, normalize_url


EXTRACTORS = [douyin, bilibili, xiaohongshu, zhihu, ytdlp]


def resolve_content(url: str, raw_cookies: str | None = None) -> ContentItem:
    normalized = normalize_url(url)
    for extractor in EXTRACTORS:
        if extractor.match(normalized):
            if hasattr(extractor, 'extract') and 'raw_cookies' in extractor.extract.__annotations__:
                return extractor.extract(normalized, raw_cookies=raw_cookies)
            # Fallback for extractors not yet updated or not accepting cookies
            try:
                return extractor.extract(normalized, raw_cookies=raw_cookies)
            except TypeError:
                return extractor.extract(normalized)
    raise VideoSummaryError("暂不支持该链接，请输入可公开访问的视频链接。")
