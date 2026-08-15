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
