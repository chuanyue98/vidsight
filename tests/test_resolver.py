from __future__ import annotations

import pytest

from core import VideoSummaryError
from platforms.base import ContentInfo, ContentItem
from platforms.extractors import (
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
    podcasts_rss,
    reddit,
    twitter,
    webpage,
    weibo,
    xiaoyuzhou,
    ytdlp,
    zhihu,
)
from platforms.resolver import EXTRACTORS, resolve_content


def _make_item(platform: str = "test") -> ContentItem:
    return ContentItem(
        platform=platform,
        info=ContentInfo(title="t"),
        source_url="https://example.com/v",
    )


def _stub_all_match_false(monkeypatch):
    for mod in (*EXTRACTORS, webpage):
        monkeypatch.setattr(mod, "match", lambda url: False)


def test_extractor_without_raw_cookies_param(monkeypatch):
    _stub_all_match_false(monkeypatch)
    monkeypatch.setattr(douyin, "match", lambda url: True)
    monkeypatch.setattr(douyin, "extract", lambda url: _make_item("no_cookies"))

    item = resolve_content("https://douyin.com/video/123")

    assert item.platform == "no_cookies"


def test_extractor_with_raw_cookies_param(monkeypatch):
    _stub_all_match_false(monkeypatch)
    monkeypatch.setattr(zhihu, "match", lambda url: True)
    called: dict = {}

    def extract_with_cookies(url, raw_cookies=None):
        called["raw_cookies"] = raw_cookies
        return _make_item("has_cookies")

    monkeypatch.setattr(zhihu, "extract", extract_with_cookies)

    item = resolve_content("https://zhihu.com/article/1", raw_cookies="my_cookies")

    assert item.platform == "has_cookies"
    assert called["raw_cookies"] == "my_cookies"


def test_raw_cookies_none_passed_through(monkeypatch):
    _stub_all_match_false(monkeypatch)
    monkeypatch.setattr(zhihu, "match", lambda url: True)
    called: dict = {}

    def extract_with_cookies(url, raw_cookies=None):
        called["raw_cookies"] = raw_cookies
        return _make_item("none_cookies")

    monkeypatch.setattr(zhihu, "extract", extract_with_cookies)

    item = resolve_content("https://zhihu.com/article/2", raw_cookies=None)

    assert item.platform == "none_cookies"
    assert called["raw_cookies"] is None


def test_unsupported_url_raises(monkeypatch):
    _stub_all_match_false(monkeypatch)

    with pytest.raises(VideoSummaryError, match="暂不支持该链接"):
        resolve_content("https://unsupported.com/video")


@pytest.mark.parametrize(
    "url,expected_mod,expected_platform",
    [
        ("https://weibo.com/123456/AbCdEfGh", weibo, "weibo"),
        ("https://www.xiaoyuzhoufm.com/episode/65001122", xiaoyuzhou, "xiaoyuzhou"),
        ("https://www.kuaishou.com/short-video/3xabc", kuaishou, "kuaishou"),
        ("https://sspai.com/post/88001", cn_tech_media, "sspai"),
        ("https://www.v2ex.com/t/1024000", cn_communities, "v2ex"),
        ("https://vxtwitter.com/user/status/123456", twitter, "twitter"),
        ("https://www.reddit.com/r/python/comments/abc123/test/", reddit, "reddit"),
        ("https://github.com/octo/repo", github_ext, "github"),
        ("https://news.ycombinator.com/item?id=40000001", hackernews, "hackernews"),
        ("https://bsky.app/profile/alice.bsky.social/post/3kabc", fediverse, "bluesky"),
        ("https://www.instagram.com/p/C12345/", instagram, "instagram"),
        ("https://dev.to/alice/hello-world", global_publishing, "devto"),
        ("https://en.wikipedia.org/wiki/Python", knowledge_qa, "wikipedia"),
        ("https://example.com/feed.xml", podcasts_rss, "rss"),
    ],
)
def test_tier1_specialized_extractors_routing(monkeypatch, url, expected_mod, expected_platform):
    # Ensure Tier-1 URLs match their real match() and bypass gallerydl/ytdlp/webpage
    monkeypatch.setattr(gallerydl, "match", lambda u: False)
    monkeypatch.setattr(ytdlp, "extract", lambda u: (_ for _ in ()).throw(AssertionError("ytdlp should not run")))
    monkeypatch.setattr(webpage, "extract", lambda u: (_ for _ in ()).throw(AssertionError("webpage should not run")))
    monkeypatch.setattr(
        expected_mod,
        "extract",
        lambda u, **kw: _make_item(expected_platform),
    )

    item = resolve_content(url)
    assert item.platform == expected_platform


def test_gallerydl_tier1_fallback_routing(monkeypatch):
    _stub_all_match_false(monkeypatch)
    monkeypatch.setattr(gallerydl, "match", lambda u: "pixiv.net" in u)
    monkeypatch.setattr(gallerydl, "extract", lambda u: _make_item("pixiv"))
    monkeypatch.setattr(webpage, "match", lambda u: True)
    monkeypatch.setattr(webpage, "extract", lambda u: (_ for _ in ()).throw(AssertionError("webpage should not run")))

    item = resolve_content("https://www.pixiv.net/en/artworks/123456")
    assert item.platform == "pixiv"


def test_ytdlp_specific_tier2_runs_first_and_falls_back_to_webpage(monkeypatch):
    _stub_all_match_false(monkeypatch)
    monkeypatch.setattr(ytdlp, "match", lambda u: True)
    monkeypatch.setattr(ytdlp, "has_specific_extractor", lambda u: True)
    monkeypatch.setattr(webpage, "match", lambda u: True)

    calls: list[str] = []
    monkeypatch.setattr(ytdlp, "extract", lambda u: calls.append("ytdlp") or _make_item("Youtube"))
    monkeypatch.setattr(webpage, "extract", lambda u: calls.append("webpage") or _make_item("webpage"))

    item = resolve_content("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert item.platform == "Youtube"
    assert calls == ["ytdlp"]

    # Dedicated media domains (e.g. youtube.com / vimeo.com) do NOT fall back to webpage scraping
    calls.clear()
    monkeypatch.setattr(
        ytdlp,
        "extract",
        lambda u: calls.append("ytdlp") or (_ for _ in ()).throw(VideoSummaryError("ytdlp bot check")),
    )
    with pytest.raises(VideoSummaryError, match="ytdlp bot check"):
        resolve_content("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert calls == ["ytdlp"]
    calls.clear()
    with pytest.raises(VideoSummaryError, match="ytdlp bot check"):
        resolve_content("https://vimeo.com/76979871")
    assert calls == ["ytdlp"]

    # Direct .mp4 URL can still fall back to webpage's direct media handler
    calls.clear()
    mp4_fallback = resolve_content("https://cdn.example.com/demo.mp4")
    assert mp4_fallback.platform == "webpage"
    assert calls == ["ytdlp", "webpage"]

    # Non-dedicated media sites (e.g. ted.com) fall back to webpage when ytdlp fails
    calls.clear()
    fallback_item = resolve_content("https://www.ted.com/talks/demo-talk")
    assert fallback_item.platform == "webpage"
    assert calls == ["ytdlp", "webpage"]

    # If both fail, raises VideoSummaryError containing 暂不支持该链接
    monkeypatch.setattr(
        webpage,
        "extract",
        lambda u: (_ for _ in ()).throw(VideoSummaryError("webpage failed")),
    )
    with pytest.raises(VideoSummaryError, match="暂不支持该链接"):
        resolve_content("https://www.ted.com/talks/demo-talk")


def test_webpage_tier3_runs_first_and_falls_back_to_ytdlp(monkeypatch):
    _stub_all_match_false(monkeypatch)
    monkeypatch.setattr(ytdlp, "match", lambda u: True)
    monkeypatch.setattr(ytdlp, "has_specific_extractor", lambda u: False)
    monkeypatch.setattr(webpage, "match", lambda u: True)

    calls: list[str] = []
    monkeypatch.setattr(webpage, "extract", lambda u: calls.append("webpage") or _make_item("webpage"))
    monkeypatch.setattr(ytdlp, "extract", lambda u: calls.append("ytdlp") or _make_item("yt-dlp"))

    item = resolve_content("https://example.com/blog/post")
    assert item.platform == "webpage"
    assert calls == ["webpage"]

    # When webpage fails, falls back to ytdlp last resort
    calls.clear()
    monkeypatch.setattr(
        webpage,
        "extract",
        lambda u: calls.append("webpage") or (_ for _ in ()).throw(VideoSummaryError("empty html")),
    )
    fallback_item = resolve_content("https://example.com/embedded-player")
    assert fallback_item.platform == "yt-dlp"
    assert calls == ["webpage", "ytdlp"]

    # Dual failure raises VideoSummaryError containing 暂不支持该链接
    monkeypatch.setattr(
        ytdlp,
        "extract",
        lambda u: (_ for _ in ()).throw(VideoSummaryError("no video")),
    )
    with pytest.raises(VideoSummaryError, match="暂不支持该链接"):
        resolve_content("https://example.com/unextractable")
