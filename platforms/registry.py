"""Ordered resolver registrations. Capabilities describe code, never live availability.

A module may handle many sites or discover new ones dynamically. Only match(url)
can claim an individual URL. In particular, the frontend sample notes are not a
routing table, and accepting raw_cookies does not imply that login is required.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Literal

from core.net import url_has_domain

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
from .metadata import PLATFORMS


def accepts_raw_cookies(extractor: Any) -> bool:
    # Inspect the current callable so replacing extract() also changes dispatch.
    return "raw_cookies" in inspect.signature(extractor.extract).parameters


@dataclass(frozen=True)
class ExtractorSpec:
    module: ModuleType
    platforms: tuple[str, ...]
    role: Literal["specialized", "gallery", "media", "webpage"] = "specialized"

    @property
    def accepts_raw_cookies(self) -> bool:
        return accepts_raw_cookies(self.module)

    @property
    def supports_collection(self) -> bool:
        return callable(getattr(self.module, "match_collection", None)) and callable(
            getattr(self.module, "extract_collection", None)
        )

    @property
    def supports_playlist(self) -> bool:
        return callable(getattr(self.module, "extract_playlist", None))


# Do not present the HTML shell of a dedicated player as an article. TED
# also publishes articles, so its ordinary webpage fallback remains available.
_MEDIA_ONLY = (
    "youtube", "vimeo", "tiktok", "twitch", "dailymotion", "soundcloud", "bandcamp",
    "ximalaya", "ixigua", "niconico", "rumble", "odysee", "vqqvideo", "iqiyi", "youku",
)
_MEDIA_DOMAINS = tuple(domain for key in _MEDIA_ONLY for domain in PLATFORMS[key].domains)


def is_dedicated_media_url(url: str) -> bool:
    return url_has_domain(url, *_MEDIA_DOMAINS)


# First match wins among specialized extractors and gallery-dl. The resolver
# determines the order of the two generic fallbacks for each URL.
REGISTRY = (
    ExtractorSpec(douyin, ("douyin",)),
    ExtractorSpec(bilibili, ("bilibili",)),
    ExtractorSpec(xiaohongshu, ("xiaohongshu",)),
    ExtractorSpec(weixin, ("weixin",)),
    ExtractorSpec(zhihu, ("zhihu",)),
    ExtractorSpec(netease, ("netease",)),
    ExtractorSpec(weibo, ("weibo",)),
    ExtractorSpec(xiaoyuzhou, ("xiaoyuzhou",)),
    ExtractorSpec(kuaishou, ("kuaishou",)),
    ExtractorSpec(cn_tech_media, tuple(site.platform for site in cn_tech_media.SITES)),
    ExtractorSpec(cn_communities, ("v2ex", "douban", "tieba", "hupu", "acfun")),
    ExtractorSpec(twitter, ("twitter",)),
    ExtractorSpec(reddit, ("reddit",)),
    ExtractorSpec(github_ext, ("github",)),
    ExtractorSpec(hackernews, ("hackernews",)),
    ExtractorSpec(fediverse, ("bluesky", "mastodon", "threads")),
    ExtractorSpec(instagram, ("instagram",)),
    ExtractorSpec(global_publishing, ("substack", "medium", "devto", "hashnode", "telegraph", "telegram")),
    ExtractorSpec(knowledge_qa, ("wikipedia", "stackoverflow", "arxiv", "huggingface", "discourse")),
    ExtractorSpec(podcasts_rss, ("rss", "apple_podcasts")),
    ExtractorSpec(gallerydl, (
        "gallery", "pixiv", "artstation", "flickr", "pinterest", "tumblr", "imgur", "lofter", "deviantart",
    ), "gallery"),
    ExtractorSpec(ytdlp, (*_MEDIA_ONLY, "ted", "ytdlp"), "media"),
    ExtractorSpec(webpage, ("webpage",), "webpage"),
)

EXTRACTOR_BY_PLATFORM = {key: spec for spec in REGISTRY for key in spec.platforms}
