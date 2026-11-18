from __future__ import annotations

from platforms import collections


def test_resolve_collection_dispatches_to_zhihu(monkeypatch):
    calls = []

    def fake_extract(url, raw_cookies=None):
        calls.append((url, raw_cookies))
        return [{"title": "T", "url": "https://www.zhihu.com/question/1/answer/2", "duration": None, "thumbnail": None, "platform": "zhihu"}]

    from platforms.extractors import zhihu

    monkeypatch.setattr(zhihu, "extract_collection", fake_extract)

    items = collections.resolve_collection("https://www.zhihu.com/collection/123", "raw=cookie")

    assert calls == [("https://www.zhihu.com/collection/123", "raw=cookie")]
    assert items[0]["platform"] == "zhihu"


def test_resolve_collection_returns_none_for_unmatched_url():
    assert collections.resolve_collection("https://www.bilibili.com/video/BV1xx") is None


def test_resolve_collection_dispatches_to_douyin_user_page(monkeypatch):
    calls = []

    def fake_extract(url, raw_cookies=None):
        calls.append((url, raw_cookies))
        return [
            {
                "title": "T",
                "url": "https://www.douyin.com/video/1",
                "duration": 5,
                "thumbnail": None,
                "platform": "douyin",
                "external_id": "1",
            }
        ]

    from platforms.extractors import douyin

    monkeypatch.setattr(douyin, "extract_collection", fake_extract)

    items = collections.resolve_collection(
        "https://www.douyin.com/user/MS4wLjABAAAAtest?from_tab_name=main", "raw=cookie"
    )

    assert calls == [("https://www.douyin.com/user/MS4wLjABAAAAtest?from_tab_name=main", "raw=cookie")]
    assert items[0]["platform"] == "douyin"
    assert items[0]["external_id"] == "1"


def test_resolve_collection_dispatches_to_xiaoyuzhou(monkeypatch):
    calls = []

    def fake_extract(url, raw_cookies=None):
        calls.append((url, raw_cookies))
        return [
            {
                "title": "Ep 1",
                "url": "https://www.xiaoyuzhoufm.com/episode/ep1",
                "duration": 1800,
                "thumbnail": "https://cdn.xiaoyuzhoufm.com/cover.jpg",
                "platform": "xiaoyuzhou",
                "external_id": "ep1",
            }
        ]

    from platforms.extractors import xiaoyuzhou

    monkeypatch.setattr(xiaoyuzhou, "extract_collection", fake_extract)

    items = collections.resolve_collection("https://www.xiaoyuzhoufm.com/podcast/pod123", "c=1")

    assert calls == [("https://www.xiaoyuzhoufm.com/podcast/pod123", "c=1")]
    assert items[0]["platform"] == "xiaoyuzhou"
    assert items[0]["external_id"] == "ep1"


def test_resolve_collection_dispatches_to_apple_podcasts_and_rss(monkeypatch):
    calls = []

    def fake_extract(url, raw_cookies=None):
        calls.append((url, raw_cookies))
        return [
            {
                "title": "Feed Item",
                "url": "https://example.com/ep1.mp3",
                "duration": 600,
                "thumbnail": None,
                "platform": "rss",
            }
        ]

    from platforms.extractors import podcasts_rss

    monkeypatch.setattr(podcasts_rss, "extract_collection", fake_extract)

    show_items = collections.resolve_collection("https://podcasts.apple.com/us/podcast/show/id123456")
    rss_items = collections.resolve_collection("https://example.com/feed.xml")

    assert len(calls) == 2
    assert show_items[0]["platform"] == "rss"
    assert rss_items[0]["url"] == "https://example.com/ep1.mp3"
    assert collections.resolve_collection("https://podcasts.apple.com/us/podcast/show/id123456?i=999") is None
