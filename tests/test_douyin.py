from __future__ import annotations

import json

import pytest

from core import VideoSummaryError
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


# --- New tests for uncovered paths ---

def test_build_video_no_url_list_raises():
    with pytest.raises(VideoSummaryError, match="未能获取抖音视频播放地址"):
        douyin.build_video({"video": {}}, {"title": "t"}, "https://example.com")


def test_build_video_empty_url_list_raises():
    with pytest.raises(VideoSummaryError, match="未能获取抖音视频播放地址"):
        douyin.build_video({"video": {"play_addr": {"url_list": []}}}, {"title": "t"}, "https://example.com")


def test_build_article_empty_blocks_uses_markdown(monkeypatch):
    from platforms.base import ContentItem

    monkeypatch.setattr(douyin, "blocks_to_text", lambda blocks: "")
    monkeypatch.setattr(douyin, "images_from_blocks", lambda blocks: [])
    item = douyin.build_article(
        {"desc": "title"},
        {"title": "标题", "description": "desc", "external_id": "1", "author": None, "owner": None, "owner_pic": None, "embed_url": "https://example.com", "metadata": {}},
        "https://example.com",
        "simple markdown text",
    )
    assert isinstance(item, ContentItem)
    assert "simple markdown" in item.transcript[0].text


def test_build_image_album_no_description():
    detail = {"author": {}, "images": [{"url_list": ["http://e.com/a.jpg"]}]}
    base_info = {
        "title": "图集", "description": "", "external_id": "1",
        "author": None, "owner": None, "owner_pic": None,
        "embed_url": "https://e.com", "metadata": {},
    }
    item = douyin.build_image_album(detail, base_info, "https://e.com", ["https://e.com/a.jpg"])
    assert item.transcript is None
    assert item.transcript_source is None
    assert item.images == ["https://e.com/a.jpg"]
    assert item.info.content_type == "note"


def test_resolve_aweme_from_query_param():
    aweme_id, page_url = douyin.resolve_aweme("https://www.douyin.com/aweme/detail?aweme_id=123456789")
    assert aweme_id == "123456789"
    assert "video/123456789" in page_url


def test_resolve_aweme_from_query_item_ids():
    aweme_id, page_url = douyin.resolve_aweme("https://www.douyin.com/feed?item_ids=999888777")
    assert aweme_id == "999888777"


def test_resolve_aweme_no_match_raises():
    with pytest.raises(VideoSummaryError, match="未能从抖音链接中解析作品 ID"):
        douyin.resolve_aweme("https://www.douyin.com/")


def test_follow_short_link_http_error(monkeypatch):
    import urllib.error

    class FakeOpener:
        def open(self, req, timeout=15):
            raise urllib.error.HTTPError(
                "https://v.douyin.com/abc/", 403, "Forbidden", {}, None,
            )

    monkeypatch.setattr(douyin.urllib.request, "build_opener", lambda *a: FakeOpener())
    with pytest.raises(VideoSummaryError, match="HTTP 403"):
        douyin.follow_short_link("https://v.douyin.com/abc/")


def test_follow_short_link_url_error(monkeypatch):
    import urllib.error

    class FakeOpener:
        def open(self, req, timeout=15):
            raise urllib.error.URLError("network error")

    monkeypatch.setattr(douyin.urllib.request, "build_opener", lambda *a: FakeOpener())
    with pytest.raises(VideoSummaryError, match="network error"):
        douyin.follow_short_link("https://v.douyin.com/abc/")


def test_follow_short_link_no_redirect(monkeypatch):
    class FakeResponse:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass

    class FakeOpener:
        def open(self, req, timeout=15):
            return FakeResponse()

    monkeypatch.setattr(douyin.urllib.request, "build_opener", lambda *a: FakeOpener())
    monkeypatch.setattr(douyin, "_RedirectError", type("_RedirectError", (Exception,), {}))
    # When there's no redirect and no error
    with pytest.raises(VideoSummaryError, match="未发生重定向"):
        douyin.follow_short_link("https://v.douyin.com/abc/")


def test_fetch_detail_from_api_json_error(monkeypatch):
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: "not json")
    monkeypatch.setattr(douyin.signing, "sign", lambda p, q, r="": q)
    with pytest.raises(VideoSummaryError, match="不是有效 JSON"):
        douyin.fetch_detail_from_api("1")


def test_fetch_detail_from_api_non_dict(monkeypatch):
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: "[]")
    monkeypatch.setattr(douyin.signing, "sign", lambda p, q, r="": q)
    with pytest.raises(VideoSummaryError, match="不是有效对象"):
        douyin.fetch_detail_from_api("1")


def test_fetch_detail_from_api_missing_detail(monkeypatch):
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: "{}")
    monkeypatch.setattr(douyin.signing, "sign", lambda p, q, r="": q)
    with pytest.raises(VideoSummaryError, match="未返回作品信息"):
        douyin.fetch_detail_from_api("1")


def test_fetch_detail_from_share_page_no_router_data(monkeypatch):
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: "<html>no data</html>")
    with pytest.raises(VideoSummaryError, match="未找到作品数据"):
        douyin.fetch_detail_from_share_page("1")


def test_fetch_detail_from_share_page_no_item_in_loader_data(monkeypatch):
    html = '<script>window._ROUTER_DATA = {"loaderData": {"x": {"videoInfoRes": {"item_list": []}}}}</script>'
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: html)
    with pytest.raises(VideoSummaryError, match="未返回作品信息"):
        douyin.fetch_detail_from_share_page("1")


def test_article_markdown_non_dict():
    assert douyin.article_markdown({"article_info": "string"}) is None


def test_article_markdown_empty_content():
    assert douyin.article_markdown({"article_info": {"article_content": ""}}) is None


def test_article_markdown_non_json_content():
    assert douyin.article_markdown({"article_info": {"article_content": "not json"}}) is None


def test_article_markdown_non_string_markdown():
    result = douyin.article_markdown(
        {"article_info": {"article_content": json.dumps({"markdown": 123})}}
    )
    assert result is None


def test_article_markdown_empty_string():
    result = douyin.article_markdown(
        {"article_info": {"article_content": json.dumps({"markdown": "  "})}}
    )
    assert result is None


def test_article_blocks_image_without_http():
    blocks = douyin.article_blocks("![](/local/image.png)")
    # Image without http is not added as image, falls through to text
    assert len(blocks) == 1
    assert blocks[0]["type"] == "text"


def test_article_blocks_heading_empty_text():
    blocks = douyin.article_blocks("#   ")
    # "#  " after split/strip becomes "#" which is added as text block
    assert len(blocks) == 1
    assert blocks[0] == {"type": "text", "text": "#"}


def test_image_album_urls_non_list():
    assert douyin.image_album_urls(None) == []


def test_image_album_urls_non_dict_item():
    assert douyin.image_album_urls(["not a dict"]) == []


def test_image_album_urls_missing_url_list():
    assert douyin.image_album_urls([{"no_url_list": True}]) == []


def test_first_cover_no_cover():
    assert douyin.first_cover({}) is None


def test_first_cover_empty_url_list():
    assert douyin.first_cover({"cover": {"url_list": []}}) is None


def test_author_avatar_url_no_avatar():
    assert douyin.author_avatar_url({"no_avatar": True}) is None


def test_extract_long_article_empty_markdown(monkeypatch):
    _stub_detail(
        monkeypatch,
        {
            "desc": "title",
            "author": {"nickname": "u", "avatar_larger": {"url_list": ["https://e.com/a.jpg"]}},
            "video": {"play_addr": {"url_list": ["https://e.com/v.mp4"]}, "duration": 0},
            "article_info": {"article_content": json.dumps({"markdown": ""})},
        },
    )
    # Empty markdown means article_markdown returns None -> falls through to video
    item = douyin.extract("https://v.douyin.com/abc/")
    assert item.info.content_type == "video"


def test_follow_short_link_redirect(monkeypatch):
    class FakeOpener:
        def open(self, req, timeout=15):
            raise douyin._RedirectError("https://www.douyin.com/video/12345")

    monkeypatch.setattr(douyin.urllib.request, "build_opener", lambda *a: FakeOpener())
    result = douyin.follow_short_link("https://v.douyin.com/abc/")
    assert result == "https://www.douyin.com/video/12345"


def test_fetch_detail_from_share_page_json_error(monkeypatch):
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: '<script>window._ROUTER_DATA = not json;</script>')
    with pytest.raises(VideoSummaryError, match="数据解析失败"):
        douyin.fetch_detail_from_share_page("1")


def test_resolve_aweme_with_v_douyin_and_short_code(monkeypatch):
    monkeypatch.setattr(
        douyin, "follow_short_link",
        lambda url: "https://www.douyin.com/video/7653132922644313829",
    )
    aweme_id, page_url = douyin.resolve_aweme("https://v.douyin.com/SyGZDomfHGU/")
    assert aweme_id == "7653132922644313829"
    assert "video/7653132922644313829" in page_url


def test_article_blocks_non_http_image_falls_through():
    blocks = douyin.article_blocks("![](/local/img.png)")
    assert len(blocks) == 1
    assert blocks[0]["type"] == "text"
