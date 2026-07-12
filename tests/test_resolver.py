from __future__ import annotations

import pytest

from core import VideoSummaryError
from platforms.base import ContentInfo, ContentItem
from platforms.extractors import (
    bilibili,
    douyin,
    netease,
    twitter,
    weixin,
    xiaohongshu,
    ytdlp,
    zhihu,
)
from platforms.resolver import resolve_content


def _make_item(platform: str = "test") -> ContentItem:
    return ContentItem(
        platform=platform,
        info=ContentInfo(title="t"),
        source_url="https://example.com/v",
    )


def _stub_all_match_false(monkeypatch):
    for mod in (douyin, bilibili, xiaohongshu, weixin, zhihu, netease, twitter, ytdlp):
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
