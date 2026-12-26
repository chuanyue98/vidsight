from __future__ import annotations

from typing import Any

from core import normalize_url
from core.net import check_url_safety
from core.platform_errors import platform_error_scope

from .extractors import douyin, podcasts_rss, xiaoyuzhou, zhihu

# One-to-many "收藏夹"/collection listers, mirroring resolver.py's one-to-one
# match/extract pairing. A platform opts in by adding match_collection() and
# extract_collection() to its extractor module and registering it here.
# Douyin claims /user/{sec_user_id} homepage URLs (headless-browser based,
# see platforms/extractors/douyin.py) ahead of the zhihu collection extractor.
COLLECTION_EXTRACTORS = [douyin, zhihu, xiaoyuzhou, podcasts_rss]


def resolve_collection(url: str, raw_cookies: str | None = None) -> list[dict[str, Any]] | None:
    """Return a flat list of {title, url, duration, thumbnail, platform}
    dicts for a collection-listing URL, or None if no extractor claims it."""
    with platform_error_scope():
        normalized = normalize_url(url)
        check_url_safety(normalized)
        # Retain the explicit feed intent even when the HTTP path has no feed suffix.
        if url.strip().lower().startswith(('feed://', 'feed:http://', 'feed:https://')):
            return podcasts_rss.extract_collection('feed:' + normalized)
        for extractor in COLLECTION_EXTRACTORS:
            match_fn = getattr(extractor, "match_collection", None)
            extract_fn = getattr(extractor, "extract_collection", None)
            if match_fn and extract_fn and match_fn(normalized):
                return extract_fn(normalized, raw_cookies=raw_cookies)
        return None
