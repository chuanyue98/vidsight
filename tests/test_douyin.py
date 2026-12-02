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

    def browser_fails(aweme_id):
        raise douyin.VideoSummaryError("浏览器失败")

    monkeypatch.setattr(douyin, "fetch_detail_from_api", api_fails)
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: "<html>风控页面</html>")
    monkeypatch.setattr(douyin, "_playwright_available", lambda: True)
    monkeypatch.setattr(douyin, "fetch_detail_from_browser", browser_fails)
    try:
        douyin.fetch_detail("123")
        assert False, "should raise"
    except douyin.VideoSummaryError as exc:
        assert "详情接口失败" in str(exc)
        assert "分享页" in str(exc)
        assert "浏览器失败" in str(exc)


def test_fetch_detail_falls_back_to_browser(monkeypatch):
    def api_fails(aweme_id):
        raise douyin.VideoSummaryError("Blocked by ArgusSecurityPlugin")

    monkeypatch.setattr(douyin, "fetch_detail_from_api", api_fails)
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: "<html>风控页面</html>")
    monkeypatch.setattr(douyin, "_playwright_available", lambda: True)
    monkeypatch.setattr(douyin, "fetch_detail_from_browser", lambda aweme_id: {"desc": f"浏览器{aweme_id}"})
    assert douyin.fetch_detail("42") == {"desc": "浏览器42"}


def test_fetch_detail_without_playwright_gives_install_hint(monkeypatch):
    def api_fails(aweme_id):
        raise douyin.VideoSummaryError("详情接口失败")

    monkeypatch.setattr(douyin, "fetch_detail_from_api", api_fails)
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: "<html>风控页面</html>")
    monkeypatch.setattr(douyin, "_playwright_available", lambda: False)
    with pytest.raises(douyin.VideoSummaryError, match="playwright install chromium"):
        douyin.fetch_detail("123")


def test_is_detail_response_matches_only_this_aweme():
    base = "https://www.douyin.com/aweme/v1/web/aweme/detail/?device_platform=webapp"
    assert douyin._is_detail_response(f"{base}&aweme_id=111&a_bogus=x", "111")
    assert not douyin._is_detail_response(f"{base}&aweme_id=222", "111")
    assert not douyin._is_detail_response("https://www.douyin.com/aweme/v1/web/social/count?aweme_id=111", "111")


def test_detail_from_body():
    assert douyin._detail_from_body(b"") is None
    assert douyin._detail_from_body(b"not json") is None
    assert douyin._detail_from_body(b"[]") is None
    assert douyin._detail_from_body(b'{"status_code": 0}') is None
    body = json.dumps({"aweme_detail": {"desc": "标题"}}, ensure_ascii=False).encode()
    assert douyin._detail_from_body(body) == {"desc": "标题"}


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


# --- Douyin user-homepage video list (headless-browser collection) ---

def test_match_collection_claims_user_pages_only():
    assert douyin.match_collection(
        "https://www.douyin.com/user/MS4wLjABAAAAYm76d9GGKe-dHH79ms0Jrfmty9HIOdL2RIUSoVN4CjnVO6h1heIIp8gx0wmiEyXM"
    )
    assert not douyin.match_collection("https://www.douyin.com/video/1234567")
    assert not douyin.match_collection("https://www.douyin.com/note/1234567")
    assert not douyin.match_collection("https://www.zhihu.com/collection/123")


def test_parse_sec_user_id_from_path():
    assert douyin.parse_sec_user_id("https://www.douyin.com/user/ABC123def_-?from_tab_name=main&vid=1") == "ABC123def_-"


def test_parse_sec_user_id_from_query():
    assert douyin.parse_sec_user_id("https://www.douyin.com/?sec_user_id=QQQ999") == "QQQ999"


def test_parse_sec_user_id_missing_raises():
    with pytest.raises(VideoSummaryError, match="未能从抖音主页链接中解析用户 ID"):
        douyin.parse_sec_user_id("https://www.douyin.com/")


def test_user_post_items_maps_video_and_note():
    awemes = [
        {
            "aweme_id": "111",
            "desc": " 一条视频  ",
            "video": {
                "duration": 30000,
                "cover": {"url_list": ["http://e.com/cover.jpg"]},
            },
        },
        {"aweme_id": "222", "desc": "九宫格", "images": [{"url_list": ["http://e.com/i.jpg"]}]},
    ]
    items = douyin.user_post_items(awemes)
    assert [i["external_id"] for i in items] == ["111", "222"]
    assert items[0]["url"] == "https://www.douyin.com/video/111"
    assert items[0]["title"] == "一条视频"
    assert items[0]["duration"] == 30
    assert items[0]["thumbnail"] == "https://e.com/cover.jpg"
    assert items[1]["url"] == "https://www.douyin.com/note/222"
    assert items[1]["duration"] is None
    assert items[1]["platform"] == "douyin"


def test_user_post_items_handles_slim_js_shape():
    # The in-page JS slims each aweme down to this shape before returning it
    # across the CDP bridge; the Python mapper must not choke on it.
    items = douyin.user_post_items(
        [
            {
                "aweme_id": "1",
                "desc": "slim video",
                "images": False,
                "video": {"duration": 20000, "cover": {"url_list": ["http://e.com/c.jpg"]}},
            },
            {"aweme_id": "2", "desc": "slim note", "images": True, "video": {"duration": 0, "cover": {}}},
        ]
    )
    assert items[0]["url"] == "https://www.douyin.com/video/1"
    assert items[0]["duration"] == 20
    assert items[0]["thumbnail"] == "https://e.com/c.jpg"
    assert items[1]["url"] == "https://www.douyin.com/note/2"
    assert items[1]["duration"] is None


def test_user_post_items_dedupes_and_skips_garbage():
    items = douyin.user_post_items(
        [
            {"aweme_id": "1", "desc": "a"},
            {"aweme_id": "1", "desc": "dup"},
            {"no_id": True},
            "not a dict",
        ]
    )
    assert len(items) == 1
    assert items[0]["external_id"] == "1"


def test_browser_cookies_parses_flat_header():
    cookies = douyin._browser_cookies("sessionid=ABC; ttwid=XYZ")
    assert cookies == [
        {"name": "sessionid", "value": "ABC", "domain": ".douyin.com", "path": "/"},
        {"name": "ttwid", "value": "XYZ", "domain": ".douyin.com", "path": "/"},
    ]


def test_fetch_user_posts_requires_playwright(monkeypatch):
    monkeypatch.setattr(douyin, "_playwright_available", lambda: False)
    with pytest.raises(VideoSummaryError, match="Playwright"):
        douyin.fetch_user_posts("SEC_NO_PW")


def test_extract_collection_parses_url_and_passes_cookies(monkeypatch):
    calls = []

    def fake_fetch(sec_user_id, raw_cookies=None, max_count=douyin._MAX_USER_POSTS):
        calls.append((sec_user_id, raw_cookies))
        return [{"title": "T", "url": "https://www.douyin.com/video/1", "duration": 5, "thumbnail": None, "platform": "douyin", "external_id": "1"}]

    monkeypatch.setattr(douyin, "fetch_user_posts", fake_fetch)
    items = douyin.extract_collection(
        "https://www.douyin.com/user/ABC123?from_tab_name=main", raw_cookies="c=1"
    )
    assert calls == [("ABC123", "c=1")]
    assert items[0]["external_id"] == "1"


def _install_fake_playwright(monkeypatch, result):
    """Swap in a fake playwright.sync_api so fetch_user_posts runs hermetically
    (no chromium, no real playwright import — CI without the playwright group
    must still pass). Returns the fake playwright root."""
    import sys
    import types

    monkeypatch.setattr(douyin, "_playwright_available", lambda: True)

    class _FakePage:
        def __init__(self):
            self.gotos: list[str] = []
            self.eval_calls: list[tuple] = []

        def goto(self, url, **kwargs):
            self.gotos.append(url)

        def wait_for_timeout(self, ms):
            pass

        def evaluate(self, js, arg):
            self.eval_calls.append((js, arg))
            return result

    class _FakeContext:
        def __init__(self):
            self.page = _FakePage()
            self.added_cookies = None

        def new_page(self):
            return self.page

        def add_cookies(self, cookies):
            self.added_cookies = cookies

    class _FakeBrowser:
        def __init__(self):
            self.context = _FakeContext()
            self.closed = False

        def new_context(self, **kwargs):
            return self.context

        def close(self):
            self.closed = True

    class _FakeChromium:
        def __init__(self):
            self.browser = _FakeBrowser()

        def launch(self, **kwargs):
            return self.browser

    class _FakePlaywright:
        def __init__(self):
            self.chromium = _FakeChromium()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    fake = _FakePlaywright()
    sync_mod = types.ModuleType("playwright.sync_api")
    sync_mod.sync_playwright = lambda: fake
    root_mod = types.ModuleType("playwright")
    root_mod.sync_api = sync_mod
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_mod)
    monkeypatch.setitem(sys.modules, "playwright", root_mod)
    return fake


def test_fetch_user_posts_browser_wiring(monkeypatch):
    fake = _install_fake_playwright(
        monkeypatch,
        [{"aweme_id": "111", "desc": "A", "video": {"duration": 10000}}],
    )
    items = douyin.fetch_user_posts("SEC123", raw_cookies="a=1; b=2")

    page = fake.chromium.browser.context.page
    # Homepage priming first, then the user page.
    assert page.gotos == ["https://www.douyin.com/", "https://www.douyin.com/user/SEC123"]
    js, arg = page.eval_calls[0]
    assert "aweme/v1/web/aweme/post/" in js
    assert arg == {"sec": "SEC123", "max": douyin._MAX_USER_POSTS}
    # Injected cookies land in the browser context.
    cookies = fake.chromium.browser.context.added_cookies
    assert [c["name"] for c in cookies] == ["a", "b"]
    assert cookies[0]["domain"] == ".douyin.com"
    # Browser is always closed, and raw awemes are mapped to playlist items.
    assert fake.chromium.browser.closed
    assert items[0]["external_id"] == "111"
    assert items[0]["duration"] == 10


def test_fetch_user_posts_empty_result_raises(monkeypatch):
    _install_fake_playwright(monkeypatch, [])
    with pytest.raises(VideoSummaryError, match="未能获取到该用户的视频列表"):
        douyin.fetch_user_posts("SEC_EMPTY")


def test_fetch_user_posts_caches_result(monkeypatch):
    fake = _install_fake_playwright(monkeypatch, [{"aweme_id": "1", "desc": "a", "video": {}}])
    r1 = douyin.fetch_user_posts("CACHE_ID")
    # Second call for the same user must not launch another browser.
    fake.chromium.browser.context.page.gotos = []
    r2 = douyin.fetch_user_posts("CACHE_ID")
    assert r2 == r1
    assert fake.chromium.browser.context.page.gotos == []
    assert r1[0]["external_id"] == "1"


def test_fetch_user_posts_partitions_cache_by_cookies_and_limit(monkeypatch):
    fake = _install_fake_playwright(monkeypatch, [{"aweme_id": "1", "desc": "a"}])
    douyin.fetch_user_posts("CACHE_SCOPE", raw_cookies="a=1", max_count=1)
    page = fake.chromium.browser.context.page
    page.eval_calls.clear()

    douyin.fetch_user_posts("CACHE_SCOPE", raw_cookies="a=1", max_count=1)
    assert not page.eval_calls
    douyin.fetch_user_posts("CACHE_SCOPE", raw_cookies="a=2", max_count=1)
    douyin.fetch_user_posts("CACHE_SCOPE", raw_cookies="a=2", max_count=2)

    assert [arg["max"] for _, arg in page.eval_calls] == [1, 2]


def test_fetch_user_posts_never_runs_two_browsers_concurrently(monkeypatch):
    """Each homepage resolve launches a full headless Chromium (hundreds of
    MB). Two concurrent requests must not run two browser sessions at once
    — the second waits for the first instead of multiplying memory use."""
    import sys
    import threading
    import types

    monkeypatch.setattr(douyin, "_playwright_available", lambda: True)
    monkeypatch.setattr(douyin, "_browser_cookies", lambda raw: [])
    monkeypatch.setattr(douyin, "_USER_POSTS_CACHE", {})

    both_arrived = threading.Barrier(2)
    overlap_seen: list[bool] = []

    class _Page:
        def goto(self, url, **kw):
            pass

        def wait_for_timeout(self, ms):
            pass

        def evaluate(self, js, arg):
            try:
                # Only satisfiable if a second browser session is running
                # concurrently; a serialized implementation times out here.
                both_arrived.wait(timeout=1.0)
                overlap_seen.append(True)
            except threading.BrokenBarrierError:
                overlap_seen.append(False)
            return [{"aweme_id": arg["sec"], "desc": "t", "video": {"duration": 1000}}]

    class _Context:
        def new_page(self):
            return _Page()

        def add_cookies(self, cookies):
            pass

    class _Browser:
        def new_context(self, **kw):
            return _Context()

        def close(self):
            pass

    class _Chromium:
        def launch(self, **kw):
            return _Browser()

    class _Playwright:
        chromium = _Chromium()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    sync_mod = types.ModuleType("playwright.sync_api")
    sync_mod.sync_playwright = lambda: _Playwright()
    root_mod = types.ModuleType("playwright")
    root_mod.sync_api = sync_mod
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_mod)
    monkeypatch.setitem(sys.modules, "playwright", root_mod)

    errors: list[Exception] = []

    def run(sec):
        try:
            douyin.fetch_user_posts(sec)
        except Exception as exc:  # pragma: no cover - regression only
            errors.append(exc)

    t1 = threading.Thread(target=run, args=("SEC_A",))
    t2 = threading.Thread(target=run, args=("SEC_B",))
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)

    assert not errors
    assert not any(overlap_seen), "two browser sessions ran concurrently"


def test_resolve_aweme_user_page_gives_playlist_hint():
    with pytest.raises(VideoSummaryError, match="播放列表/收藏夹"):
        douyin.resolve_aweme("https://www.douyin.com/user/MS4wLjABAAAAtest")


# --- ttwid bootstrap (anonymous device token for the detail API) ---


class _FakeCookie:
    def __init__(self, name, value):
        self.name = name
        self.value = value


def _install_fake_bootstrap(monkeypatch, cookies, calls=None):
    """Make build_opener yield a cookie jar preloaded with ``cookies``."""
    class FakeResponse:
        def read(self, *args):
            return b""
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass

    class FakeOpener:
        def open(self, req, timeout=15):
            if calls is not None:
                calls.append(req.full_url)
            return FakeResponse()

    monkeypatch.setattr(douyin.http.cookiejar, "CookieJar", lambda: list(cookies))
    monkeypatch.setattr(douyin.urllib.request, "HTTPCookieProcessor", lambda jar: jar)
    monkeypatch.setattr(douyin.urllib.request, "build_opener", lambda *a: FakeOpener())


@pytest.fixture(autouse=True)
def _clear_ttwid_cache():
    douyin._TTWID_CACHE = None
    yield
    douyin._TTWID_CACHE = None


def test_bootstrap_ttwid_returns_header_and_caches(monkeypatch):
    calls: list[str] = []
    _install_fake_bootstrap(monkeypatch, [_FakeCookie("ttwid", "TOKEN"), _FakeCookie("other", "x")], calls)
    assert douyin.bootstrap_ttwid() == "ttwid=TOKEN"
    # Second call inside the TTL must not hit the network again.
    assert douyin.bootstrap_ttwid() == "ttwid=TOKEN"
    assert len(calls) == 1
    # force=True refreshes regardless of the cache.
    assert douyin.bootstrap_ttwid(force=True) == "ttwid=TOKEN"
    assert len(calls) == 2


def test_bootstrap_ttwid_expires_after_ttl(monkeypatch):
    calls: list[str] = []
    _install_fake_bootstrap(monkeypatch, [_FakeCookie("ttwid", "TOKEN")], calls)
    douyin.bootstrap_ttwid(now=1000.0)
    douyin.bootstrap_ttwid(now=1000.0 + douyin._TTWID_TTL + 1)
    assert len(calls) == 2


def test_bootstrap_ttwid_returns_empty_when_no_token(monkeypatch):
    _install_fake_bootstrap(monkeypatch, [_FakeCookie("__ac_nonce", "x")])
    assert douyin.bootstrap_ttwid() == ""


def test_bootstrap_ttwid_returns_empty_on_network_error(monkeypatch):
    class FailingOpener:
        def open(self, req, timeout=15):
            raise douyin.urllib.error.URLError("boom")

    monkeypatch.setattr(douyin.urllib.request, "build_opener", lambda *a: FailingOpener())
    assert douyin.bootstrap_ttwid() == ""


def test_fetch_detail_from_api_sends_bootstrapped_ttwid(monkeypatch):
    sent: list[str] = []

    def fake_fetch(url, referer=None, headers=None):
        sent.append((headers or {}).get("Cookie", ""))
        return json.dumps({"aweme_detail": {"desc": "标题"}})

    monkeypatch.setattr(douyin, "fetch_text", fake_fetch)
    monkeypatch.setattr(douyin.signing, "sign", lambda p, q, r="": q)
    monkeypatch.setattr(douyin, "cookie_header", lambda platform: "")
    monkeypatch.setattr(douyin, "bootstrap_ttwid", lambda force=False: "ttwid=TOKEN")

    assert douyin.fetch_detail_from_api("1")["desc"] == "标题"
    assert sent == ["ttwid=TOKEN"]


def test_fetch_detail_from_api_prefers_configured_cookies(monkeypatch):
    sent: list[str] = []

    def fake_fetch(url, referer=None, headers=None):
        sent.append((headers or {}).get("Cookie", ""))
        return json.dumps({"aweme_detail": {"desc": "标题"}})

    monkeypatch.setattr(douyin, "fetch_text", fake_fetch)
    monkeypatch.setattr(douyin.signing, "sign", lambda p, q, r="": q)
    monkeypatch.setattr(douyin, "cookie_header", lambda platform: "sessionid=abc")
    monkeypatch.setattr(douyin, "bootstrap_ttwid", lambda force=False: pytest.fail("should not bootstrap"))

    assert douyin.fetch_detail_from_api("1")["desc"] == "标题"
    assert sent == ["sessionid=abc"]


def test_fetch_detail_from_api_retries_once_with_fresh_ttwid(monkeypatch):
    sent: list[str] = []
    tokens = iter(["ttwid=STALE", "ttwid=FRESH"])

    def fake_fetch(url, referer=None, headers=None):
        cookie = (headers or {}).get("Cookie", "")
        sent.append(cookie)
        # A stale device token is rejected with an empty body.
        if cookie == "ttwid=STALE":
            return ""
        return json.dumps({"aweme_detail": {"desc": "标题"}})

    monkeypatch.setattr(douyin, "fetch_text", fake_fetch)
    monkeypatch.setattr(douyin.signing, "sign", lambda p, q, r="": q)
    monkeypatch.setattr(douyin, "cookie_header", lambda platform: "")
    monkeypatch.setattr(douyin, "bootstrap_ttwid", lambda force=False: next(tokens))

    assert douyin.fetch_detail_from_api("1")["desc"] == "标题"
    assert sent == ["ttwid=STALE", "ttwid=FRESH"]


def test_fetch_detail_from_api_empty_body_raises_clear_error(monkeypatch):
    monkeypatch.setattr(douyin, "fetch_text", lambda url, **kw: "")
    monkeypatch.setattr(douyin.signing, "sign", lambda p, q, r="": q)
    monkeypatch.setattr(douyin, "cookie_header", lambda platform: "")
    monkeypatch.setattr(douyin, "bootstrap_ttwid", lambda force=False: "ttwid=TOKEN")
    with pytest.raises(VideoSummaryError, match="返回空响应"):
        douyin.fetch_detail_from_api("1")


# --- play_addr mirror selection (Douyin ships several, not all permissive) ---


def test_pick_play_url_skips_unreachable_mirrors(monkeypatch):
    monkeypatch.setattr(
        douyin, "play_url_reachable", lambda url: "good" in url
    )
    picked = douyin.pick_play_url(
        ["https://bad1.douyinvod.com/a", "https://good.douyinvod.com/b", "https://bad2/c"]
    )
    assert picked == "https://good.douyinvod.com/b"


def test_pick_play_url_upgrades_http_to_https(monkeypatch):
    monkeypatch.setattr(douyin, "play_url_reachable", lambda url: True)
    assert douyin.pick_play_url(["http://v11.douyinvod.com/a"]) == "https://v11.douyinvod.com/a"


def test_pick_play_url_falls_back_to_first_when_all_refuse(monkeypatch):
    # Everything refused (offline / whole set rejected): hand back the first so
    # the downloader reports the real transport error.
    monkeypatch.setattr(douyin, "play_url_reachable", lambda url: False)
    assert douyin.pick_play_url(["https://a/1", "https://b/2"]) == "https://a/1"


def test_pick_play_url_empty_list_raises():
    with pytest.raises(VideoSummaryError, match="未能获取抖音视频播放地址"):
        douyin.pick_play_url([])


def test_play_url_reachable_sends_no_referer(monkeypatch):
    seen = {}

    class FakeResponse:
        status = 206
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass

    def fake_urlopen(request, timeout=None):
        seen["headers"] = dict(request.headers)
        return FakeResponse()

    monkeypatch.setattr(douyin.urllib.request, "urlopen", fake_urlopen)
    assert douyin.play_url_reachable("https://v11.douyinvod.com/a") is True
    # A mirror must pass the strict, Referer-less condition to be picked.
    assert not any(k.lower() == "referer" for k in seen["headers"])
    assert seen["headers"].get("Range") == "bytes=0-1"


def test_play_url_reachable_false_on_http_error(monkeypatch):
    def fake_urlopen(request, timeout=None):
        raise douyin.urllib.error.HTTPError("u", 403, "Forbidden", {}, None)

    monkeypatch.setattr(douyin.urllib.request, "urlopen", fake_urlopen)
    assert douyin.play_url_reachable("https://v26-web.douyinvod.com/a") is False
