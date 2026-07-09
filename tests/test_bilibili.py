from __future__ import annotations

import pytest

from core import VideoSummaryError
from platforms.extractors import bilibili


def test_match_accepts_video_and_b23():
    assert bilibili.match("https://www.bilibili.com/video/BV1xK4y1A7Wz")
    assert bilibili.match("https://b23.tv/abcd")
    assert bilibili.match("https://m.bilibili.com/video/BV1xK4y1A7Wz")
    assert not bilibili.match("https://www.bilibili.com/")


def test_match_rejects_spoofed_hosts():
    # Substring spoofing must not match (would otherwise be an SSRF vector).
    assert not bilibili.match("https://attacker.com/b23.tv/abcd")
    assert not bilibili.match("https://attacker.com/bilibili.com/video/BV1xK4y1A7Wz")
    assert not bilibili.match("https://b23.tv.attacker.com/abcd")
    assert not bilibili.match("https://notbilibili.com/video/BV1")


def test_parse_b23_short_url_resolves_then_parses(monkeypatch):
    monkeypatch.setattr(
        bilibili,
        "resolve_b23_short_url",
        lambda u: "https://www.bilibili.com/video/BV1xK4y1A7Wz?p=3",
    )
    bvid, page = bilibili.parse_bilibili_url("https://b23.tv/abcd")
    assert bvid == "BV1xK4y1A7Wz"
    assert page == 3


def test_parse_non_video_b23_raises(monkeypatch):
    monkeypatch.setattr(
        bilibili, "resolve_b23_short_url", lambda u: "https://live.bilibili.com/123"
    )
    with pytest.raises(VideoSummaryError):
        bilibili.parse_bilibili_url("https://b23.tv/xyz")


def test_get_info_extracts_owner_pic(monkeypatch):
    import json

    def fake_fetch(url, **kw):
        return json.dumps({
            "code": 0,
            "data": {
                "bvid": "BV1xx",
                "title": "测试视频",
                "desc": "描述",
                "pic": "https://example.com/cover.jpg",
                "duration": 120,
                "owner": {
                    "name": "UP主名",
                    "face": "https://example.com/face.jpg",
                },
                "pages": [{"page": 1, "part": "P1", "duration": 120, "cid": 100}],
            },
        })

    monkeypatch.setattr(bilibili, "fetch_text", fake_fetch)
    monkeypatch.setattr(bilibili, "choose_page", lambda pages, req: pages[0])
    info = bilibili.get_bilibili_info("BV1xx", None)
    assert info.owner == "UP主名"
    assert info.owner_pic == "https://example.com/face.jpg"
