from __future__ import annotations

import json
import re
import time
import threading

from dataclasses import dataclass, field
from typing import Any

from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from core import VideoSummaryError
from core.models import SubtitleLine

from .cookies import cookie_header
from .htmlblocks import blocks_to_text, images_from_blocks


@dataclass
class ContentInfo:
    title: str
    content_type: str = "video"
    external_id: str | None = None
    author: str | None = None
    owner: str | None = None
    description: str | None = None
    pic: str | None = None
    owner_pic: str | None = None
    duration: int | None = None
    embed_url: str | None = None
    # Platform-specific extras (e.g. bilibili bvid/cid/page, zhihu sections) go
    # here so the model stays platform-agnostic.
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


class BasePlatformExtractor:
    """Base class for all platform extractors providing common functionality."""

    # Common regex patterns for URL validation
    URL_PATTERNS = {}

    # Common HTTP headers
    DEFAULT_HEADERS = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
    }

    # Common error messages
    ERROR_MESSAGES = {
        "url_parsing": "无法解析URL",
        "content_not_found": "未找到内容",
        "authentication_required": "需要登录",
        "rate_limited": "请求过于频繁",
        "server_error": "服务器错误",
    }

    def __init__(self, platform_name: str):
        self.platform_name = platform_name
        self._play_url_cache = {}
        self._play_url_lock = threading.Lock()
        self._play_url_ttl = 300
        self._play_url_max_size = 100

    def validate_url(self, url: str) -> bool:
        """Validate URL format."""
        if not url or not isinstance(url, str):
            return False
        return self._validate_url_pattern(url)

    def normalize_url(self, url: str) -> str:
        """Normalize URL by replacing http with https and stripping spaces."""
        if not url:
            return url
        return url.strip().replace("http://", "https://")

    def fetch_text(self, url: str, headers=None, referrer=None, timeout: int = 30) -> str:
        """Fetch text content from URL with common error handling."""
        if not self.validate_url(url):
            raise VideoSummaryError(self.ERROR_MESSAGES["url_parsing"])

        fetch_headers = self.DEFAULT_HEADERS.copy()
        if headers:
            fetch_headers.update(headers)

        if referrer:
            fetch_headers["Referer"] = referrer

        try:
            request = urllib_request.Request(url, headers=fetch_headers)
            with urllib_request.urlopen(request, timeout=timeout) as response:
                charset = response.headers.get_content_charset() or "utf-8"
                return response.read().decode(charset)
        except urllib_error.HTTPError as e:
            if e.code == 401:
                raise VideoSummaryError(self.ERROR_MESSAGES["authentication_required"]) from e
            elif e.code == 429:
                raise VideoSummaryError(self.ERROR_MESSAGES["rate_limited"]) from e
            elif e.code == 500:
                raise VideoSummaryError(self.ERROR_MESSAGES["server_error"]) from e
            raise VideoSummaryError(f"请求失败: {e.code}") from e
        except urllib_error.URLError as e:
            raise VideoSummaryError(f"网络错误: {e.reason}") from e

    def fetch_json(self, url: str, headers=None, referrer=None, timeout: int = 30) -> dict:
        """Fetch and parse JSON content from URL."""
        text = self.fetch_text(url, headers, referrer, timeout)
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise VideoSummaryError(f"JSON 解析失败: {e.msg}") from e

    def get_headers_with_cookie(self) -> dict:
        """Get headers with platform-specific cookie support."""
        headers = self.DEFAULT_HEADERS.copy()
        cookies = cookie_header(self.platform_name)
        if cookies:
            headers["Cookie"] = cookies
        return headers

    def extract_external_id_from_url(self, url: str, patterns: list[str]) -> str | None:
        """Extract external ID from URL using provided regex patterns."""
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        return None

    def cache_play_url(self, aweme_id: str, play_url: str, now: float | None = None) -> None:
        """Cache play URL with TTL expiration and size limit."""
        if now is None:
            now = time.time()

        with self._play_url_lock:
            # Clean old cache entries
            self._clean_cache(now)

            # Evict oldest if at capacity
            if len(self._play_url_cache) >= self._play_url_max_size:
                oldest_key = min(self._play_url_cache.keys(), key=lambda k: self._play_url_cache[k][0])
                del self._play_url_cache[oldest_key]

            self._play_url_cache[aweme_id] = (now, play_url)

    def get_cached_play_url(self, aweme_id: str, now: float | None = None) -> str | None:
        """Get cached play URL if not expired."""
        if now is None:
            now = time.time()

        cached = self._play_url_cache.get(aweme_id)
        if cached and now - cached[0] < self._play_url_ttl:
            return cached[1]
        return None

    def fresh_play_url(self, aweme_id: str, fetch_detail_func, now: float | None = None) -> str:
        """Get a fresh play URL from the extractor-specific function."""
        # Check cache first
        cached = self.get_cached_play_url(aweme_id, now)
        if cached:
            return cached

        # Fetch fresh URL
        play_url = fetch_detail_func(aweme_id)

        # Cache for future use
        self.cache_play_url(aweme_id, play_url, now)
        return play_url

    def _clean_cache(self, now: float) -> None:
        """Remove expired cache entries."""
        expired_keys = [
            key for key, (cache_time, _) in self._play_url_cache.items()
            if now - cache_time >= self._play_url_ttl
        ]
        for key in expired_keys:
            del self._play_url_cache[key]

    def _validate_url_pattern(self, url: str) -> bool:
        """Validate URL pattern. Override in subclasses if needed."""
        return bool(url and len(url) > 0)

    def create_content_info(
        self,
        title: str,
        external_id: str,
        author: str | None = None,
        description: str | None = None,
        images: list[str] | None = None,
        video_url: str | None = None,
        duration_ms: int | None = None,
        **kwargs,
    ) -> ContentInfo:
        """Create ContentInfo object with common fields."""
        info = ContentInfo(
            platform=self.platform_name,
            external_id=external_id,
            title=title,
            author=author,
            description=description,
            images=images,
            duration_ms=duration_ms,
            **kwargs,
        )
        if video_url:
            info.media_url = video_url
        return info

    def create_content_item(
        self,
        info: ContentInfo,
        source_url: str,
        media_url: str | None = None,
        images: list[str] | None = None,
        **kwargs,
    ) -> ContentItem:
        """Create ContentItem object with common fields."""
        return ContentItem(
            platform=self.platform_name,
            info=info,
            source_url=source_url,
            media_url=media_url,
            images=images,
            **kwargs,
        )


def register_match_extract(match_func, extract_func):
    """Helper decorator to register match and extract functions."""
    def wrapper(url, **kwargs):
        if match_func(url):
            return extract_func(url, **kwargs)
        raise VideoSummaryError("URL not matched")
    return wrapper


def extract_numeric_id_from_url(url: str, patterns: list[str]) -> int | str | None:
    """Extract numeric ID from URL using provided patterns."""
    for pattern in patterns:
        match = re.search(pattern, url)
        if match and match.group(1).isdigit():
            return int(match.group(1))
    return None


def extract_text_content(html: str) -> str | None:
    """Extract text content from HTML."""
    return blocks_to_text(blocks_from_html(html))


def blocks_from_html(html: str) -> list[dict]:
    """Convert HTML to blocks."""
    # This function would need to be implemented based on the actual HTML parsing needs
    return []


class PlatformExtractorRegistry:
    """Registry for platform extractors."""

    def __init__(self):
        self.extractors = {}

    def register(self, platform_name: str, match_func, extract_func):
        """Register a platform extractor."""
        self.extractors[platform_name] = {
            "match": match_func,
            "extract": extract_func,
        }

    def resolve(self, platform_name: str, url: str, **kwargs):
        """Resolve content using registered extractor."""
        if platform_name in self.extractors:
            extractor = self.extractors[platform_name]
            if extractor["match"](url):
                return extractor["extract"](url, **kwargs)
        raise VideoSummaryError(f"Unsupported platform: {platform_name}")


# Global registry instance
_platform_registry = PlatformExtractorRegistry()


def get_platform_registry() -> PlatformExtractorRegistry:
    """Get the global platform registry."""
    return _platform_registry


def register_extractor(platform_name: str, match_func, extract_func):
    """Register a platform extractor with the global registry."""
    _platform_registry.register(platform_name, match_func, extract_func)


def resolve_content(platform_name: str, url: str, **kwargs):
    """Resolve content for a given platform using the global registry."""
    return _platform_registry.resolve(platform_name, url, **kwargs)