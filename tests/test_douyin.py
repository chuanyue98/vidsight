from __future__ import annotations

import json

from platforms.extractors import douyin


def _stub_detail(monkeypatch, detail):
    monkeypatch.setattr(douyin, "resolve_aweme", lambda url: ("7653132922644313829", "https://www.douyin.com/video/7653132922644313829"))
    monkeypatch.setattr(douyin, "fetch_detail", lambda aweme_id: detail)


def test_match_url_forms():
    assert douyin.match("https://www.douyin.com/video/1234567")
    assert douyin.match("https://v.douyin.com/SyGZDomfHGU/")
    assert not douyin.match("https://www.bilibili.com/")
    assert not douyin.match("https://attacker.com/douyin.com/")
    assert not douyin.match("https://douyin.com.attacker.com/")


def test_extract_long_article(monkeypatch):
    markdown = " 1. 自我介绍\n 2. 为什么Agent经常出现幻觉？\n 3. 如何评价Agent系统？"
    _stub_detail(
        monkeypatch,
        {
            "desc": "阿里agent暑期实习一面。#阿里巴巴",
            "author": {
                "nickname": "懒大王成长日记",
                "avatar_larger": {"url_list": ["https://example.com/avatar.jpg"]},
            },
            "video": {"play_addr": {"url_list": ["https://example.com/header.mp4"]}, "duration": 0},
            "article_info": {"article_content": json.dumps({"markdown": markdown})},
        },
    )

    item = douyin.extract("https://v.douyin.com/SyGZDomfHGU/")

    assert item.platform == "douyin"
    assert item.info.content_type == "article"
    assert item.info.author == "懒大王成长日记"
    assert item.info.owner_pic == "https://example.com/avatar.jpg"
    assert item.requires_asr is False
    assert len(item.blocks) == 3
    assert item.blocks[0] == {"type": "text", "text": "1. 自我介绍"}
    assert "自我介绍" in item.transcript[0].text


def test_extract_image_album(monkeypatch):
    _stub_detail(
        monkeypatch,
        {
            "desc": "九宫格图集",
            "author": {
                "nickname": "摄影师",
                "avatar_larger": {"url_list": ["https://example.com/photo-avatar.jpg"]},
            },
            "images": [
                {"url_list": ["http://example.com/a.jpg"]},
                {"url_list": ["https://example.com/b.jpg"]},
            ],
        },
    )

    item = douyin.extract("https://v.douyin.com/abc/")

    assert item.info.content_type == "note"
    assert item.info.owner_pic == "https://example.com/photo-avatar.jpg"
    assert item.requires_asr is False
    # http is upgraded to https so the browser does not block it as mixed content
    assert item.images == ["https://example.com/a.jpg", "https://example.com/b.jpg"]
    assert {"type": "image", "src": "https://example.com/a.jpg"} in item.blocks
    assert {"type": "text", "text": "九宫格图集"} in item.blocks


def test_extract_video(monkeypatch):
    _stub_detail(
        monkeypatch,
        {
            "desc": "一条普通视频",
            "author": {
                "nickname": "UP主",
                "avatar_larger": {"url_list": ["https://example.com/video-avatar.jpg"]},
            },
            "video": {
                "play_addr": {"url_list": ["https://example.com/play.mp4"]},
                "cover": {"url_list": ["https://example.com/cover.jpg"]},
                "duration": 30000,
            },
        },
    )

    item = douyin.extract("https://www.douyin.com/video/123")

    assert item.info.content_type == "video"
    assert item.info.owner_pic == "https://example.com/video-avatar.jpg"
    assert item.media_url == "https://example.com/play.mp4"
    assert item.info.pic == "https://example.com/cover.jpg"
    assert item.info.duration == 30
    assert item.requires_asr is True
    assert item.blocks is None


def test_author_avatar_url_prefers_larger_and_upgrades_scheme():
    assert douyin.author_avatar_url(
        {"avatar_larger": {"url_list": ["http://a.example.com/large.jpg"]}}
    ) == "https://a.example.com/large.jpg"


def test_author_avatar_url_falls_back_when_larger_missing():
    assert douyin.author_avatar_url(
        {
            "avatar_medium": {"url_list": ["https://a.example.com/medium.jpg"]},
            "avatar_thumb": {"url_list": ["https://a.example.com/thumb.jpg"]},
        }
    ) == "https://a.example.com/medium.jpg"


def test_author_avatar_url_falls_back_to_thumb():
    assert douyin.author_avatar_url(
        {"avatar_thumb": {"url_list": ["https://a.example.com/thumb.jpg"]}}
    ) == "https://a.example.com/thumb.jpg"


def test_author_avatar_url_missing_returns_none():
    assert douyin.author_avatar_url({}) is None


def test_article_blocks_parses_headings_and_images():
    blocks = douyin.article_blocks("# 标题\n正文段落\n![alt](https://example.com/p.jpg)")
    assert blocks == [
        {"type": "heading", "level": 1, "text": "标题"},
        {"type": "text", "text": "正文段落"},
        {"type": "image", "src": "https://example.com/p.jpg"},
    ]


SHARE_PAGE_HTML = (
    '<html><script>window._ROUTER_DATA = '
    + json.dumps(
        {
            "loaderData": {
                "video_layout": None,
                "video_(id)/page": {
                    "videoInfoRes": {
                        "item_list": [
                            {
                                "desc": "分享页标题",
                                # The unsigned share page never includes avatar_larger (only
                                # the signed web-detail API does) — avatar_medium/avatar_thumb
                                # are what's actually available on this fallback path.
                                "author": {"nickname": "作者", "avatar_medium": {"url_list": ["http://example.com/share-avatar.jpg"]}},
                                "video": {
                                    "duration": 868843,
                                    "play_addr": {
                                        "uri": "v0300fg",
                                        "url_list": ["http://aweme.snssdk.com/aweme/v1/playwm/?video_id=v0300fg"],
                                    },
                                    "cover": {"url_list": ["http://p3.douyinpic.com/cover.jpg"]},
                                },
                            }
                        ],
                        "status_code": 0,
                    }
                },
            }
        },
        ensure_ascii=False,
    )
    + '</script></html>'
)


def test_fetch_detail_falls_back_to_share_page(monkeypatch):
    def api_fails(aweme_id):
        raise douyin.VideoSummaryError("抖音详情接口返回的不是有效 JSON。")

    monkeypatch.setattr(douyin, "fetch_detail_from_api", api_fails)
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: SHARE_PAGE_HTML)
    detail = douyin.fetch_detail("7658669664016338186")
    assert detail["desc"] == "分享页标题"
    assert detail["video"]["duration"] == 868843


def test_share_page_item_builds_video(monkeypatch):
    monkeypatch.setattr(
        douyin, "resolve_aweme", lambda url: ("7658669664016338186", "https://www.douyin.com/video/7658669664016338186")
    )

    def api_fails(aweme_id):
        raise douyin.VideoSummaryError("empty body")

    monkeypatch.setattr(douyin, "fetch_detail_from_api", api_fails)
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: SHARE_PAGE_HTML)
    item = douyin.extract("https://v.douyin.com/xgh8ng75dSg/")
    assert item.info.content_type == "video"
    assert item.info.title == "分享页标题"
    assert item.info.author == "作者"
    # Falls back to avatar_medium (share page has no avatar_larger) and
    # upgrades http -> https.
    assert item.info.owner_pic == "https://example.com/share-avatar.jpg"
    assert item.info.duration == 868
    assert item.media_url.startswith("https://aweme.snssdk.com/")
    assert item.requires_asr is True


def test_fetch_detail_combines_errors_when_both_fail(monkeypatch):
    def api_fails(aweme_id):
        raise douyin.VideoSummaryError("详情接口失败")

    monkeypatch.setattr(douyin, "fetch_detail_from_api", api_fails)
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: "<html>风控页面</html>")
    try:
        douyin.fetch_detail("123")
        assert False, "should raise"
    except douyin.VideoSummaryError as exc:
        assert "详情接口失败" in str(exc)
        assert "分享页" in str(exc)


def test_share_page_with_semicolon(monkeypatch):
    html_with_semicolon = SHARE_PAGE_HTML.replace("window._ROUTER_DATA = ", "window._ROUTER_DATA = ").replace("</script>", "; </script>")
    
    def api_fails(aweme_id):
        raise douyin.VideoSummaryError("api failed")

    monkeypatch.setattr(douyin, "fetch_detail_from_api", api_fails)
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: html_with_semicolon)
    detail = douyin.fetch_detail("7658669664016338186")
    assert detail["desc"] == "分享页标题"

