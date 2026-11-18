from __future__ import annotations

import inspect

from core import VideoSummaryError, normalize_url
from core.net import check_url_safety

from .base import ContentItem
from .extractors import bilibili, douyin, netease, twitter, weixin, xiaohongshu, ytdlp, zhihu

EXTRACTORS = [douyin, bilibili, xiaohongshu, weixin, zhihu, netease, twitter, ytdlp]


def resolve_content(url: str, raw_cookies: str | None = None) -> ContentItem:
    normalized = normalize_url(url)
    check_url_safety(normalized)
    for extractor in EXTRACTORS:
        if extractor.match(normalized):
            # Pass cookies only to extractors whose extract() accepts them, so an
            # unrelated TypeError from inside extract() isn't silently swallowed.
            if "raw_cookies" in inspect.signature(extractor.extract).parameters:
                return extractor.extract(normalized, raw_cookies=raw_cookies)
            return extractor.extract(normalized)
    raise VideoSummaryError("暂不支持该链接，请输入可公开访问的视频链接。")
