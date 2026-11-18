from __future__ import annotations

import inspect
from typing import Any

from core import VideoSummaryError, normalize_url
from core.net import check_url_safety, url_has_domain

from .base import ContentItem
from .extractors import (
    bilibili,
    cn_communities,
    cn_tech_media,
    douyin,
    fediverse,
    gallerydl,
    github_ext,
    global_publishing,
    hackernews,
    instagram,
    knowledge_qa,
    kuaishou,
    netease,
    podcasts_rss,
    reddit,
    twitter,
    webpage,
    weibo,
    weixin,
    xiaohongshu,
    xiaoyuzhou,
    ytdlp,
    zhihu,
)
from .options import ocr_scope

EXTRACTORS = [
    douyin,
    bilibili,
    xiaohongshu,
    weixin,
    zhihu,
    netease,
    weibo,
    xiaoyuzhou,
    kuaishou,
    cn_tech_media,
    cn_communities,
    twitter,
    reddit,
    github_ext,
    hackernews,
    fediverse,
    instagram,
    global_publishing,
    knowledge_qa,
    podcasts_rss,
    gallerydl,
    ytdlp,
]


_DEDICATED_MEDIA_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "vimeo.com",
    "tiktok.com",
    "twitch.tv",
    "dailymotion.com",
    "soundcloud.com",
    "bandcamp.com",
    "ximalaya.com",
    "ixigua.com",
    "nicovideo.jp",
    "rumble.com",
    "odysee.com",
    "v.qq.com",
    "iqiyi.com",
    "youku.com",
)


def _is_dedicated_media_url(url: str) -> bool:
    return url_has_domain(url, *_DEDICATED_MEDIA_DOMAINS)


def _invoke_extractor(extractor: Any, url: str, raw_cookies: str | None) -> ContentItem:
    # Pass cookies only to extractors whose extract() accepts them, so an
    # unrelated TypeError from inside extract() isn't silently swallowed.
    if "raw_cookies" in inspect.signature(extractor.extract).parameters:
        return extractor.extract(url, raw_cookies=raw_cookies)
    return extractor.extract(url)


def resolve_content(url: str, raw_cookies: str | None = None, *, include_ocr: bool = True) -> ContentItem:
    normalized = normalize_url(url)
    check_url_safety(normalized)

    with ocr_scope(include_ocr):
        # Tier 1: Specialized platform extractors and gallery-dl
        for extractor in EXTRACTORS:
            if extractor is ytdlp or extractor is webpage:
                continue
            if extractor.match(normalized):
                return _invoke_extractor(extractor, normalized, raw_cookies)

        ytdlp_matches = ytdlp in EXTRACTORS and ytdlp.match(normalized)
        webpage_matches = webpage.match(normalized)

        # Tier 2: yt-dlp when a specific (non-generic) extractor or direct media matches
        # (or when webpage is disabled/unmatched). Dedicated video/audio domains never
        # fall back to webpage.extract so anti-bot/footer HTML is never returned as an article.
        if ytdlp_matches and (ytdlp.has_specific_extractor(normalized) or not webpage_matches):
            try:
                return _invoke_extractor(ytdlp, normalized, raw_cookies)
            except VideoSummaryError as yt_err:
                if webpage_matches and not _is_dedicated_media_url(normalized):
                    try:
                        return _invoke_extractor(webpage, normalized, raw_cookies)
                    except VideoSummaryError as web_err:
                        raise VideoSummaryError(
                            f"暂不支持该链接，或无法解析内容：{yt_err}"
                        ) from web_err
                raise

        # Tier 3: Universal webpage fallback first for general URLs, with yt-dlp last resort.
        if webpage_matches:
            try:
                return _invoke_extractor(webpage, normalized, raw_cookies)
            except VideoSummaryError as web_err:
                if ytdlp_matches:
                    try:
                        return _invoke_extractor(ytdlp, normalized, raw_cookies)
                    except VideoSummaryError as yt_err:
                        raise VideoSummaryError(
                            f"暂不支持该链接，无法从该网页提取公开内容：{web_err}"
                        ) from yt_err
                raise

        raise VideoSummaryError("暂不支持该链接，请输入可公开访问的视频、音频或网页链接。")


def extract_raw(url: str, raw_cookies: str | None = None) -> ContentItem:
    """Extract platform content without running OCR on images.

    Equivalent to resolve_content(url, raw_cookies=raw_cookies, include_ocr=False).
    """
    return resolve_content(url, raw_cookies=raw_cookies, include_ocr=False)
