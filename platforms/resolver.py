from __future__ import annotations

from typing import Any

from core import VideoSummaryError, normalize_url
from core.net import check_url_safety
from core.platform_errors import PlatformError, platform_error_scope

from .base import ContentItem
from .extractors import webpage, ytdlp
from .options import ocr_scope
from .quality import stops_fallback, validate_content
from .registry import REGISTRY, accepts_raw_cookies, is_dedicated_media_url

# Preserve the mutable module list for callers injecting adapters. As before,
# webpage is an implicit fallback and ytdlp can be disabled by removing it.
EXTRACTORS = [spec.module for spec in REGISTRY if spec.role != "webpage"]


def _invoke_extractor(extractor: Any, url: str, raw_cookies: str | None) -> ContentItem:
    # Never retry a TypeError raised inside an adapter as a signature mismatch.
    if accepts_raw_cookies(extractor):
        item = extractor.extract(url, raw_cookies=raw_cookies)
    else:
        item = extractor.extract(url)
    return validate_content(item)


def resolve_content(url: str, raw_cookies: str | None = None, *, include_ocr: bool = True) -> ContentItem:
    with platform_error_scope(), ocr_scope(include_ocr):
        normalized = normalize_url(url)
        check_url_safety(normalized)

        for extractor in EXTRACTORS:
            if extractor is ytdlp or extractor is webpage:
                continue
            if extractor.match(normalized):
                return _invoke_extractor(extractor, normalized, raw_cookies)

        media = ytdlp in EXTRACTORS and ytdlp.match(normalized)
        page = webpage.match(normalized) and not is_dedicated_media_url(normalized)
        if not media and not page:
            raise PlatformError("unsupported_url", "暂不支持该链接，请输入可公开访问的视频、音频或网页链接。")
        if not media or not page:
            return _invoke_extractor(ytdlp if media else webpage, normalized, raw_cookies)

        # Prefer yt-dlp for direct media and specific extractors, HTML otherwise.
        if ytdlp.has_specific_extractor(normalized):
            first, second = ytdlp, webpage
            message = "暂不支持该链接，或无法解析内容"
        else:
            first, second = webpage, ytdlp
            message = "暂不支持该链接，无法从该网页提取公开内容"
        try:
            return _invoke_extractor(first, normalized, raw_cookies)
        except VideoSummaryError as first_error:
            if stops_fallback(first_error):
                raise
            try:
                return _invoke_extractor(second, normalized, raw_cookies)
            except PlatformError:
                raise
            except VideoSummaryError as second_error:
                raise VideoSummaryError(f"{message}：{first_error}") from second_error


def extract_raw(url: str, raw_cookies: str | None = None) -> ContentItem:
    """Extract platform content without running OCR on images.

    Equivalent to resolve_content(url, raw_cookies=raw_cookies, include_ocr=False).
    """
    return resolve_content(url, raw_cookies=raw_cookies, include_ocr=False)
