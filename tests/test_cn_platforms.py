from __future__ import annotations

import json
import urllib.parse
import urllib.request

import pytest

from core import VideoSummaryError
from platforms.extractors import (
    cn_communities,
    cn_tech_media,
    kuaishou,
    weibo,
    xiaoyuzhou,
    zhihu,
)

# ── Zhihu Pins ───────────────────────────────────────────────────────────────


def test_zhihu_pin_from_initial_state_and_ocr(monkeypatch):
    state = {
        "entities": {
            "pins": {
                "123456": {
                    "id": "123456",
                    "author": {"name": "想法作者", "avatarUrl": "http://pic.zhimg.com/ava.jpg"},
                    "content": [
                        {"type": "text", "content": "<p>短想法</p>"},
                        {"type": "image", "originalUrl": "http://pic.zhimg.com/img1.jpg"},
                        {"type": "link", "title": "参考资料", "url": "https://example.com/ref"},
                    ],
                    "originPin": {
                        "author": {"name": "原作者"},
                        "content": [{"type": "text", "content": "<p>原始观点</p>"}],
                    },
                }
            }
        }
    }
    html_doc = f'<script id="js-initialData" type="application/json">{json.dumps({"initialState": state})}</script>'
    seen = {}

    def fake_fetch(url, raw_cookies=None):
        seen["raw_cookies"] = raw_cookies
        return html_doc, url

    monkeypatch.setattr(zhihu, "fetch_page", fake_fetch)
    monkeypatch.setattr(zhihu, "_ocr_pin_images", lambda imgs, referer: "图片识别内容")

    item = zhihu.extract("https://www.zhihu.com/pin/123456", raw_cookies="z_c0=abc")
    assert seen["raw_cookies"] == "z_c0=abc"
    assert item.platform == "zhihu"
    assert item.info.content_type == "post"
    assert item.info.external_id == "123456"
    assert item.info.author == "想法作者"
    assert item.info.owner_pic == "https://pic.zhimg.com/ava.jpg"
    assert item.images == ["https://pic.zhimg.com/img1.jpg"]
    assert "短想法" in item.transcript[0].text
    assert "原始观点" in item.transcript[0].text
    assert "图片识别内容" in item.transcript[0].text
    assert item.requires_asr is False


def test_zhihu_pin_api_fallback(monkeypatch):
    def fake_fetch(url, raw_cookies=None):
        if "/api/v4/pins/999" in url:
            return json.dumps({
                "id": "999",
                "author": {"name": "答主"},
                "contentHtml": "<p>API 返回的想法正文内容。</p>",
            }), url
        return "<html>no state</html>", url

    monkeypatch.setattr(zhihu, "fetch_page", fake_fetch)
    item = zhihu.extract("https://www.zhihu.com/pin/999")
    assert item.info.content_type == "post"
    assert item.info.external_id == "999"
    assert "API 返回的想法正文内容" in item.transcript[0].text


# ── Weibo ────────────────────────────────────────────────────────────────────


def test_weibo_match_and_ssrf_boundaries():
    assert weibo.match("https://weibo.com/1234567890/O2abcDEFg")
    assert weibo.match("https://m.weibo.cn/detail/5012345678901234")
    assert weibo.match("https://m.weibo.cn/status/5012345678901234")
    assert weibo.match("https://weibo.com/tv/show/1034:50123456")
    assert weibo.match("https://video.weibo.com/show?fid=1034:50123456")
    assert weibo.match("https://card.weibo.com/article/m/show/id/230940123")
    assert weibo.match("https://weibo.com/ttarticle/p/show?id=230940123")

    assert not weibo.match("https://weibo.com/")
    assert not weibo.match("https://weibo.com/u/123456")
    assert not weibo.match("https://weibo.com/123456/profile")
    assert not weibo.match("https://attacker.com/weibo.com/123/O2abcDEFg")
    assert not weibo.match("https://weibo.com.attacker.com/123/O2abcDEFg")


def test_weibo_extract_long_note_with_images_and_ocr(monkeypatch):
    seen_cookies = []

    def fake_http(url, *, referer="", raw_cookies=None, **kw):
        seen_cookies.append(raw_cookies)
        if "statuses/show" in url:
            return json.dumps({
                "ok": 1,
                "data": {
                    "id": "5012345",
                    "isLongText": True,
                    "text": "短文本...",
                    "user": {"screen_name": "博主A", "avatar_hd": "http://tvax1.sinaimg.cn/ava.jpg"},
                    "pics": [
                        {"url": "http://wx1.sinaimg.cn/orj360/a.jpg", "large": {"url": "http://wx1.sinaimg.cn/large/a.jpg"}},
                        {"url": "http://wx2.sinaimg.cn/orj360/b.jpg", "large": {"url": "http://wx2.sinaimg.cn/large/b.jpg"}},
                    ],
                },
            }), url
        if "statuses/extend" in url:
            return json.dumps({"ok": 1, "data": {"longTextContent": "第一段完整正文<br/>第二段内容"}}), url
        raise AssertionError(url)

    monkeypatch.setattr(weibo, "_http_request", fake_http)
    monkeypatch.setattr(weibo, "_ocr_image_urls", lambda imgs, referer: "九宫格图片文字")

    item = weibo.extract("https://weibo.com/123456/O2abcDEFg", raw_cookies="SUB=xyz")
    assert seen_cookies == ["SUB=xyz", "SUB=xyz"]
    assert item.platform == "weibo"
    assert item.info.content_type == "note"
    assert item.info.author == "博主A"
    assert item.info.owner_pic == "https://tvax1.sinaimg.cn/ava.jpg"
    assert item.images == ["https://wx1.sinaimg.cn/large/a.jpg", "https://wx2.sinaimg.cn/large/b.jpg"]
    assert "第一段完整正文" in item.transcript[0].text
    assert "九宫格图片文字" in item.transcript[0].text
    assert item.requires_asr is False


def test_weibo_extract_video_status_and_ssrf_check(monkeypatch):
    monkeypatch.setattr(
        weibo,
        "_http_request",
        lambda url, **kw: (
            json.dumps({
                "ok": 1,
                "data": {
                    "id": "888",
                    "text": "看这个视频",
                    "user": {"screen_name": "视频主"},
                    "page_info": {
                        "type": "video",
                        "title": "微博短视频标题",
                        "page_pic": {"url": "http://wx1.sinaimg.cn/cover.jpg"},
                        "urls": {"mp4_720p_mp4": "http://f.video.weibocdn.com/720p.mp4"},
                        "media_info": {"duration": 45, "stream_url": "http://f.video.weibocdn.com/sd.mp4"},
                    },
                },
            }),
            url,
        ),
    )
    item = weibo.extract("https://m.weibo.cn/detail/888")
    assert item.platform == "weibo"
    assert item.info.content_type == "video"
    assert item.media_url == "https://f.video.weibocdn.com/720p.mp4"
    assert item.info.duration == 45
    assert item.requires_asr is True


def test_weibo_extract_retweet_post_and_html_fallback(monkeypatch):
    render_data = [
        {
            "status": {
                "id": "999",
                "text": "转发支持一下",
                "user": {"screen_name": "转发者"},
                "retweeted_status": {
                    "text": "原博长文内容",
                    "user": {"screen_name": "原博主"},
                },
            }
        }
    ]

    def fake_http(url, **kw):
        if "statuses/show" in url or "ajax/statuses" in url:
            raise VideoSummaryError("403")
        return f"<script>var $render_data = {json.dumps(render_data)}[0] || {{}};</script>".replace("[0] || {}", ""), url

    monkeypatch.setattr(weibo, "_http_request", fake_http)
    item = weibo.extract("https://m.weibo.cn/status/999")
    assert item.info.content_type == "post"
    assert "转发支持一下" in item.transcript[0].text
    assert "转发 @原博主: 原博长文内容" in item.transcript[0].text


def test_weibo_extract_ttarticle(monkeypatch):
    monkeypatch.setattr(
        weibo,
        "_http_request",
        lambda url, **kw: (
            json.dumps({
                "data": {
                    "title": "头条长文章",
                    "summary": "文章简介",
                    "cover_img": "http://wx1.sinaimg.cn/art.jpg",
                    "userinfo": {"screen_name": "专栏作者"},
                    "content": "<h2>章节一</h2><p>文章详细内容。</p>",
                }
            }),
            url,
        ),
    )
    item = weibo.extract("https://weibo.com/ttarticle/p/show?id=230940123")
    assert item.platform == "weibo"
    assert item.info.content_type == "article"
    assert item.info.title == "头条长文章"
    assert "文章详细内容" in item.transcript[0].text


def test_weibo_ssrf_blocks_private_url():
    with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
        weibo.extract("http://127.0.0.1/detail/123")


# ── Xiaoyuzhou ───────────────────────────────────────────────────────────────


def test_xiaoyuzhou_match_and_episode_next_data(monkeypatch):
    assert xiaoyuzhou.match("https://www.xiaoyuzhoufm.com/episode/65abc123")
    assert not xiaoyuzhou.match("https://www.xiaoyuzhoufm.com/podcast/60abc")
    assert xiaoyuzhou.match_collection("https://www.xiaoyuzhoufm.com/podcast/60abc")

    next_data = {
        "props": {
            "pageProps": {
                "episode": {
                    "eid": "65abc123",
                    "title": "第42期：AI 与工程师",
                    "duration": 2700,
                    "enclosure": {"url": "http://media.xyzcdn.net/ep42.m4a"},
                    "image": {"picUrl": "http://image.xyzcdn.net/ep.jpg"},
                    "shownotes": "<h2>Timeline</h2><p>00:00 开场</p><p>10:00 正题</p>",
                    "podcast": {
                        "pid": "60abc",
                        "title": "科技杂谈",
                        "author": "主播团队",
                        "image": {"picUrl": "http://image.xyzcdn.net/pod.jpg"},
                    },
                }
            }
        }
    }
    html_doc = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script>'
    monkeypatch.setattr(xiaoyuzhou, "_fetch_html", lambda url, raw_cookies=None: (html_doc, url))

    item = xiaoyuzhou.extract("https://www.xiaoyuzhoufm.com/episode/65abc123")
    assert item.platform == "xiaoyuzhou"
    assert item.info.content_type == "audio"
    assert item.info.external_id == "65abc123"
    assert item.info.title == "第42期：AI 与工程师"
    assert item.info.owner == "科技杂谈"
    assert item.info.duration == 2700
    assert item.media_url == "https://media.xyzcdn.net/ep42.m4a"
    assert item.requires_asr is True
    assert "00:00 开场" in item.info.description
    assert any(b["type"] == "heading" and b["text"] == "Timeline" for b in item.blocks)


def test_xiaoyuzhou_og_jsonld_fallback(monkeypatch):
    ld = {
        "@type": "PodcastEpisode",
        "name": "备用解析单集",
        "timeRequired": "PT12M30S",
        "associatedMedia": {"contentUrl": "https://media.xyzcdn.net/fallback.mp3"},
        "partOfSeries": {"name": "独立播客"},
    }
    html_doc = (
        f'<meta property="og:description" content="单集简介">'
        f'<meta property="og:image" content="https://image.xyzcdn.net/c.jpg">'
        f'<script type="application/ld+json">{json.dumps(ld)}</script>'
    )
    monkeypatch.setattr(xiaoyuzhou, "_fetch_html", lambda url, raw_cookies=None: (html_doc, url))

    item = xiaoyuzhou.extract("https://www.xiaoyuzhoufm.com/episode/ep999")
    assert item.info.title == "备用解析单集"
    assert item.info.duration == 750
    assert item.media_url == "https://media.xyzcdn.net/fallback.mp3"
    assert item.requires_asr is True


def test_xiaoyuzhou_collection_episodes(monkeypatch):
    next_data = {
        "props": {
            "pageProps": {
                "podcast": {
                    "image": {"picUrl": "https://image.xyzcdn.net/pod.jpg"},
                    "episodes": [
                        {"eid": "e1", "title": "第一期", "duration": 1800},
                        {"eid": "e2", "title": "第二期", "duration": 2400, "image": {"picUrl": "https://image.xyzcdn.net/e2.jpg"}},
                    ],
                }
            }
        }
    }
    html_doc = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script>'
    monkeypatch.setattr(xiaoyuzhou, "_fetch_html", lambda url, raw_cookies=None: (html_doc, url))

    entries = xiaoyuzhou.extract_collection("https://www.xiaoyuzhoufm.com/podcast/60abc")
    assert len(entries) == 2
    assert entries[0]["url"] == "https://www.xiaoyuzhoufm.com/episode/e1"
    assert entries[0]["thumbnail"] == "https://image.xyzcdn.net/pod.jpg"
    assert entries[1]["duration"] == 2400
    assert entries[1]["platform"] == "xiaoyuzhou"


def test_xiaoyuzhou_ssrf_blocks_private_enclosure(monkeypatch):
    next_data = {
        "props": {
            "pageProps": {
                "episode": {
                    "eid": "e1",
                    "title": "Evil",
                    "enclosure": {"url": "http://127.0.0.1:8080/internal.mp3"},
                }
            }
        }
    }
    html_doc = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script>'
    monkeypatch.setattr(xiaoyuzhou, "_fetch_html", lambda url, raw_cookies=None: (html_doc, url))
    with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
        xiaoyuzhou.extract("https://www.xiaoyuzhoufm.com/episode/e1")


# ── Kuaishou ─────────────────────────────────────────────────────────────────


def test_kuaishou_match_and_apollo_video(monkeypatch):
    assert kuaishou.match("https://v.kuaishou.com/xyz123")
    assert kuaishou.match("https://www.kuaishou.com/short-video/3xabc")
    assert kuaishou.match("https://www.kuaishou.com/fw/photo/3xabc")
    assert not kuaishou.match("https://www.kuaishou.com/")
    assert not kuaishou.match("https://attacker.com/kuaishou.com/short-video/1")

    apollo = {
        "defaultClient": {
            "VisionVideoDetailPhoto:3xabc": {
                "id": "3xabc",
                "caption": "快手精彩短视频",
                "photoUrl": "http://txmov2.a.kwimgs.com/v.mp4",
                "coverUrl": "http://p1.a.yximgs.com/c.jpg",
                "duration": 35000,
            },
            "VisionVideoDetailAuthor:u1": {
                "name": "快手创作者",
                "headerUrl": "http://p1.a.yximgs.com/ava.jpg",
            },
        }
    }
    html_doc = f"<script>window.__APOLLO_STATE__ = {json.dumps(apollo)};(function(){{}})();</script>"
    monkeypatch.setattr(kuaishou, "_fetch_page", lambda url, raw_cookies=None: (html_doc, "https://www.kuaishou.com/short-video/3xabc"))

    item = kuaishou.extract("https://v.kuaishou.com/xyz123")
    assert item.platform == "kuaishou"
    assert item.info.content_type == "video"
    assert item.info.duration == 35
    assert item.info.author == "快手创作者"
    assert item.media_url == "https://txmov2.a.kwimgs.com/v.mp4"
    assert item.requires_asr is True


def test_kuaishou_atlas_photo_note_with_ocr(monkeypatch):
    init_state = {
        "tusimple": {
            "photo": {
                "photoId": "p777",
                "caption": "图集分享",
                "userName": "图集作者",
                "ext_params": {
                    "atlas": {
                        "cdn": ["p1.a.yximgs.com"],
                        "list": ["/upic/1.jpg", "/upic/2.jpg"],
                    }
                },
            }
        }
    }
    html_doc = f"<script>window.INIT_STATE = {json.dumps(init_state)};</script>"
    monkeypatch.setattr(kuaishou, "_fetch_page", lambda url, raw_cookies=None: (html_doc, url))
    monkeypatch.setattr(kuaishou, "_ocr_image_urls", lambda imgs, referer: "图集文字")

    item = kuaishou.extract("https://www.kuaishou.com/short-video/p777")
    assert item.platform == "kuaishou"
    assert item.info.content_type == "note"
    assert item.images == ["https://p1.a.yximgs.com/upic/1.jpg", "https://p1.a.yximgs.com/upic/2.jpg"]
    assert "图集文字" in item.transcript[0].text
    assert item.requires_asr is False


def test_kuaishou_redirect_ssrf_handler():
    handler = kuaishou._SafeRedirectHandler()
    req = urllib.request.Request("https://v.kuaishou.com/abc")
    with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
        handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1/secret")


# ── Chinese Tech Media (11 platforms) ────────────────────────────────────────


@pytest.mark.parametrize(
    "url,expected_platform,html_or_json",
    [
        (
            "https://sspai.com/post/88001",
            "sspai",
            json.dumps({
                "error": 0,
                "data": {
                    "id": 88001,
                    "title": "少数派效率指南",
                    "author": {"nickname": "少数派作者"},
                    "body": "<h2>工具</h2><p>少数派正文内容。</p><img src=\"https://cdn.sspai.com/1.png\">",
                },
            }),
        ),
        (
            "https://juejin.cn/post/7312345",
            "juejin",
            '<html><h1 class="article-title">掘金实战</h1><span class="username">掘金作者</span>'
            '<div id="article-root"><p>稀土掘金正文。</p></div></html>',
        ),
        (
            "https://blog.csdn.net/user1/article/details/139000",
            "csdn",
            '<html><h1 id="articleContentId">CSDN 教程</h1><a class="follow-nickName">博主</a>'
            '<div id="content_views"><p>CSDN 正文内容。</p></div></html>',
        ),
        (
            "https://www.cnblogs.com/devuser/p/180000.html",
            "cnblogs",
            '<html><a id="cb_post_title_url">博客园随笔</a>'
            '<div id="cnblogs_post_body"><p>博客园技术笔记。</p></div></html>',
        ),
        (
            "https://my.oschina.net/u/100/blog/556677",
            "oschina",
            '<html><h1 class="article-box__title">开源中国博客</h1>'
            '<div class="article-detail"><p>开源社区分享。</p></div></html>',
        ),
        (
            "https://segmentfault.com/a/1190000044",
            "segmentfault",
            '<html><h1>思否问答总结</h1><meta name="author" content="SF作者">'
            "<article><p>SegmentFault 正文。</p></article></html>",
        ),
        (
            "https://www.infoq.cn/article/abcdef123",
            "infoq",
            '<html><h1 class="article-title">InfoQ 架构解析</h1>'
            '<div class="article-main"><p>InfoQ 深度内容。</p></div></html>',
        ),
        (
            "https://36kr.com/p/2700001",
            "36kr",
            "<script>window.initialState = "
            + json.dumps({
                "articleDetail": {
                    "articleDetailData": {
                        "data": {
                            "widgetTitle": "36氪快讯",
                            "user": {"name": "氪作者"},
                            "widgetContent": "<p>36氪行业观察。</p>",
                        }
                    }
                }
            })
            + ";</script>",
        ),
        (
            "https://www.huxiu.com/article/2900001.html",
            "huxiu",
            "<script>window.__INITIAL_STATE__ = "
            + json.dumps({
                "articleDetail": {
                    "articleDetail": {
                        "title": "虎嗅商业分析",
                        "user_info": {"username": "虎嗅作者"},
                        "content": "<p>虎嗅正文。</p>",
                    }
                }
            })
            + ";</script>",
        ),
        (
            "https://www.thepaper.cn/newsDetail_forward_271234",
            "thepaper",
            '<script id="__NEXT_DATA__" type="application/json">'
            + json.dumps({
                "props": {
                    "pageProps": {
                        "detailData": {
                            "contentDetail": {
                                "name": "澎湃深度报道",
                                "authorInfo": {"sname": "澎湃记者"},
                                "content": "<p>澎湃新闻正文。</p>",
                            }
                        }
                    }
                }
            })
            + "</script>",
        ),
        (
            "https://www.toutiao.com/article/735000111/",
            "toutiao",
            '<script id="RENDER_DATA" type="application/json">'
            + urllib.parse.quote(
                json.dumps({
                    "data": {
                        "title": "头条资讯",
                        "source": "头条号",
                        "content": "<p>今日头条正文。</p>",
                    }
                })
            )
            + "</script>",
        ),
    ],
)
def test_cn_tech_media_all_11_platforms(monkeypatch, url, expected_platform, html_or_json):
    assert cn_tech_media.match(url)
    monkeypatch.setattr(cn_tech_media, "_http_fetch", lambda u, **kw: (html_or_json, url))

    item = cn_tech_media.extract(url)
    assert item.platform == expected_platform
    assert item.info.content_type == "article"
    assert item.transcript_source == "text"
    assert item.requires_asr is False
    assert item.transcript and item.transcript[0].text


def test_toutiao_falls_back_to_rendered_article(monkeypatch):
    url = "https://www.toutiao.com/article/735000111/"
    monkeypatch.setattr(cn_tech_media, "_http_fetch", lambda u, **kw: ("<html><body></body></html>", u))

    def browser_html(request_url, *, hosts, rendered_selector):
        assert request_url == url
        assert hosts == ("www.toutiao.com",)
        assert rendered_selector == "article.syl-article-base"
        return '<h1>头条资讯</h1><article class="syl-article-base"><p>匿名可见的正文。</p></article>', f"{url}?wid=1"

    monkeypatch.setattr(cn_tech_media, "fetch_public_browser_html", browser_html)
    item = cn_tech_media.extract(url)

    assert item.info.title == "头条资讯"
    assert item.source_url == url
    assert item.transcript[0].text == "匿名可见的正文。"


def test_huxiu_reports_verification_page(monkeypatch):
    monkeypatch.setattr(
        cn_tech_media,
        "_http_fetch",
        lambda u, **kw: ('<meta name="aliyun_waf_aa" content="challenge"><title></title>'
                         '<script>document.title = "滑动验证页面";</script>', u),
    )
    with pytest.raises(VideoSummaryError, match="虎嗅返回了访问验证页面"):
        cn_tech_media.extract("https://www.huxiu.com/article/2900001.html")


def test_cn_tech_media_gbk_decoding_and_relative_images(monkeypatch):
    gbk_html = (
        '<html><head><meta charset="gbk"><title>GBK 中文标题</title></head>'
        '<body><div id="cnblogs_post_body"><p>中文GBK正文测试</p>'
        '<img src="/images/pic.png"></div></body></html>'
    ).encode("gb18030")

    class _FakeResp:
        def __init__(self):
            self.headers = type("H", (), {
                "get": lambda s, k, d=None: None,
                "get_content_charset": lambda s: None,
            })()

        def geturl(self):
            return "https://www.cnblogs.com/u/p/123.html"

        def read(self, n=-1):
            return gbk_html

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    class _FakeOpener:
        def open(self, req, timeout=20):
            return _FakeResp()

    monkeypatch.setattr(cn_tech_media.urllib.request, "build_opener", lambda *a: _FakeOpener())
    item = cn_tech_media.extract("https://www.cnblogs.com/u/p/123.html")
    assert item.platform == "cnblogs"
    assert item.info.title == "GBK 中文标题"
    assert "中文GBK正文测试" in item.transcript[0].text
    assert item.images == ["https://www.cnblogs.com/images/pic.png"]


def test_cn_tech_media_spoofed_host_and_ssrf():
    assert not cn_tech_media.match("https://attacker.com/juejin.cn/post/123")
    assert not cn_tech_media.match("https://juejin.cn.attacker.com/post/123")
    assert not cn_tech_media.match("https://juejin.cn/")
    with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
        cn_tech_media.extract("http://127.0.0.1/post/123")


# ── Chinese Communities (5 platforms) ────────────────────────────────────────


def test_cn_communities_v2ex_api_and_html_fallback(monkeypatch):
    assert cn_communities.match("https://www.v2ex.com/t/1024000")

    def fake_api(url, **kw):
        if "topics/show.json" in url:
            return json.dumps([{
                "id": 1024000,
                "title": "V2EX 讨论主题",
                "member": {"username": "livid", "avatar_large": "//cdn.v2ex.com/ava.png"},
                "content_rendered": "<p>主楼讨论内容</p>",
            }]), url
        if "replies/show.json" in url:
            return json.dumps([
                {"member": {"username": "replyer1"}, "content_rendered": "<p>很有道理</p>"}
            ]), url
        raise AssertionError(url)

    monkeypatch.setattr(cn_communities, "_http_fetch", fake_api)
    item = cn_communities.extract("https://www.v2ex.com/t/1024000")
    assert item.platform == "v2ex"
    assert item.info.content_type == "post"
    assert item.info.author == "livid"
    assert item.info.owner_pic == "https://cdn.v2ex.com/ava.png"
    assert "主楼讨论内容" in item.transcript[0].text
    assert "@replyer1: 很有道理" in item.transcript[0].text

    # HTML fallback
    def fake_html_fallback(url, **kw):
        if "/api/" in url:
            raise VideoSummaryError("rate limit")
        return (
            '<html><div class="header"><h1>HTML 标题</h1><a href="/member/op">op</a></div>'
            '<div class="topic_content"><p>HTML 主楼</p></div>'
            '<div class="reply_content">HTML 回复</div></html>',
            url,
        )

    monkeypatch.setattr(cn_communities, "_http_fetch", fake_html_fallback)
    item2 = cn_communities.extract("https://www.v2ex.com/t/1024000")
    assert item2.info.title == "HTML 标题"
    assert "HTML 主楼" in item2.transcript[0].text
    assert "HTML 回复" in item2.transcript[0].text


def test_cn_communities_douban_variants(monkeypatch):
    assert cn_communities.match("https://www.douban.com/note/8600001/")
    assert cn_communities.match("https://movie.douban.com/review/1500001/")
    assert cn_communities.match("https://www.douban.com/group/topic/3000001/")

    monkeypatch.setattr(
        cn_communities,
        "_http_fetch",
        lambda url, **kw: (
            '<html><h1>小组热帖</h1><div class="topic-content"><p>小组讨论正文</p></div>'
            '<div class="reply-doc"><h4>豆友1</h4><p class="reply-content">赞同楼主</p></div></html>',
            url,
        ),
    )
    topic_item = cn_communities.extract("https://www.douban.com/group/topic/3000001/")
    assert topic_item.platform == "douban"
    assert topic_item.info.content_type == "post"
    assert "小组讨论正文" in topic_item.transcript[0].text
    assert "赞同楼主" in topic_item.transcript[0].text

    note_item = cn_communities.extract("https://www.douban.com/note/8600001/")
    assert note_item.info.content_type == "article"


def test_cn_communities_tieba_hupu_acfun(monkeypatch):
    # Tieba
    tieba_html = (
        "<html><h1 class=\"core_title_txt\">贴吧神贴</h1>"
        "<div class=\"l_post\" data-field='{\"author\":{\"user_name\":\"楼主\"}}'>"
        "<div class=\"d_post_content\">一楼正文<img src=\"https://tiebapic.baidu.com/1.jpg\"></div></div>"
        "<div class=\"l_post\" data-field='{\"author\":{\"user_name\":\"二楼用户\"}}'>"
        "<div class=\"d_post_content\">前排围观</div></div></html>"
    )
    monkeypatch.setattr(cn_communities, "_http_fetch", lambda url, **kw: (tieba_html, url))
    tieba_item = cn_communities.extract("https://tieba.baidu.com/p/8900001")
    assert tieba_item.platform == "tieba"
    assert tieba_item.info.content_type == "post"
    assert tieba_item.info.author == "楼主"
    assert tieba_item.images == ["https://tiebapic.baidu.com/1.jpg"]
    assert "前排围观" in tieba_item.transcript[0].text

    # Hupu
    hupu_next = {
        "props": {
            "pageProps": {
                "detail": {
                    "thread": {
                        "title": "虎扑热议",
                        "content": "<p>如何评价这场比赛？</p>",
                        "author": {"nickname": "JR1"},
                    },
                    "lightReplies": [
                        {"author": {"nickname": "亮评JR"}, "content": "<p>神仙打架</p>"}
                    ],
                }
            }
        }
    }
    hupu_html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(hupu_next)}</script>'
    monkeypatch.setattr(cn_communities, "_http_fetch", lambda url, **kw: (hupu_html, url))
    hupu_item = cn_communities.extract("https://bbs.hupu.com/62000001.html")
    assert hupu_item.platform == "hupu"
    assert hupu_item.info.content_type == "post"
    assert hupu_item.info.author == "JR1"
    assert "神仙打架" in hupu_item.transcript[0].text

    # AcFun
    acfun_info = {
        "title": "A站专栏文章",
        "user": {"name": "ACUp主", "headUrl": "http://imgs.aixifan.com/u.jpg"},
        "coverUrl": "http://imgs.aixifan.com/cover.jpg",
        "parts": [{"content": "<p>AcFun 正文内容。</p>"}],
    }
    acfun_html = f"<script>window.pageInfo = {json.dumps(acfun_info)};</script>"
    monkeypatch.setattr(cn_communities, "_http_fetch", lambda url, **kw: (acfun_html, url))
    acfun_item = cn_communities.extract("https://www.acfun.cn/a/ac445566")
    assert acfun_item.platform == "acfun"
    assert acfun_item.info.content_type == "article"
    assert acfun_item.info.author == "ACUp主"
    assert "AcFun 正文内容" in acfun_item.transcript[0].text


def test_cn_communities_ssrf_and_invalid_url():
    assert not cn_communities.match("https://attacker.com/v2ex.com/t/1")
    with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
        cn_communities.extract("http://127.0.0.1/t/1")


def test_fallback_paths_across_extractors(monkeypatch):
    # Weibo TV show video
    monkeypatch.setattr(
        weibo,
        "_http_request",
        lambda url, **kw: (
            json.dumps({
                "data": {
                    "Component_Play_Playinfo": {
                        "title": "TV 视频",
                        "author": "TV 作者",
                        "duration": 90,
                        "urls": {"超清 720p": "//f.video.weibocdn.com/tv720.mp4"},
                    }
                }
            }),
            url,
        ),
    )
    tv_item = weibo.extract("https://weibo.com/tv/show/1034:50123456")
    assert tv_item.info.content_type == "video"
    assert tv_item.media_url == "https://f.video.weibocdn.com/tv720.mp4"
    assert tv_item.requires_asr is True

    # Juejin __NUXT__ markdown fallback
    nuxt = {
        "state": {
            "article": {
                "articleInfo": {
                    "article_info": {
                        "title": "Markdown 文章",
                        "mark_content": "## 小标题\n\n这是 Markdown 正文。",
                    },
                    "author_user_info": {"user_name": "MD作者"},
                }
            }
        }
    }
    monkeypatch.setattr(
        cn_tech_media,
        "_http_fetch",
        lambda url, **kw: (f"<script>window.__NUXT__ = {json.dumps(nuxt)};</script>", url),
    )
    jj_item = cn_tech_media.extract("https://juejin.cn/post/999")
    assert jj_item.platform == "juejin"
    assert "Markdown 正文" in jj_item.transcript[0].text

    # InfoQ API fallback when HTML body lacks content
    def fake_infoq(url, data=None, **kw):
        if "getDetail" in url:
            return json.dumps({
                "data": {
                    "article_title": "InfoQ API 标题",
                    "author": [{"nickname": "InfoQ作者"}],
                    "content": "<p>InfoQ API 正文</p>",
                }
            }), url
        return "<html><head><title>InfoQ</title></head><body></body></html>", url

    monkeypatch.setattr(cn_tech_media, "_http_fetch", fake_infoq)
    iq_item = cn_tech_media.extract("https://www.infoq.cn/article/xyz")
    assert iq_item.platform == "infoq"
    assert "InfoQ API 正文" in iq_item.transcript[0].text

    # Empty tech media raises VideoSummaryError
    monkeypatch.setattr(cn_tech_media, "_http_fetch", lambda url, **kw: ("<html><body></body></html>", url))
    with pytest.raises(VideoSummaryError):
        cn_tech_media.extract("https://segmentfault.com/a/1190001")

    # Kuaishou OpenGraph fallback
    og_html = (
        '<meta property="og:title" content="OG 快手">'
        '<meta property="og:video" content="https://txmov2.a.kwimgs.com/og.mp4">'
    )
    monkeypatch.setattr(kuaishou, "_fetch_page", lambda url, raw_cookies=None: (og_html, url))
    ks_item = kuaishou.extract("https://www.kuaishou.com/short-video/og1")
    assert ks_item.info.content_type == "video"
    assert ks_item.media_url == "https://txmov2.a.kwimgs.com/og.mp4"

    # Hupu & AcFun HTML fallback
    monkeypatch.setattr(
        cn_communities,
        "_http_fetch",
        lambda url, **kw: (
            '<html><h1 class="post-title">虎扑HTML</h1>'
            '<div class="thread-content-detail"><p>虎扑HTML正文</p></div></html>',
            url,
        ),
    )
    assert "虎扑HTML正文" in cn_communities.extract("https://bbs.hupu.com/111.html").transcript[0].text

    monkeypatch.setattr(
        cn_communities,
        "_http_fetch",
        lambda url, **kw: (
            '<html><h1 class="article-title">AC HTML</h1>'
            '<div class="article-content"><p>AcFun HTML正文</p></div></html>',
            url,
        ),
    )
    assert "AcFun HTML正文" in cn_communities.extract("https://www.acfun.cn/a/ac111").transcript[0].text


def test_review_regressions_edge_cases(monkeypatch):
    # 1. Zhihu /pin/ with sidebar answers must NOT hijack the Pin; snake_case & // URLs work
    sidebar_state = {
        "entities": {
            "answers": {"99": {"question": {"title": "Sidebar Q"}, "content": "<p>Sidebar</p>"}},
            "pins": {},
        }
    }

    def fake_zhihu_fetch(url, raw_cookies=None):
        if "/api/v4/pins/555" in url:
            return json.dumps({
                "id": "555",
                "excerpt_title": "API 想法标题",
                "author": {"name": "作者", "avatar_url": "//pic.zhimg.com/ava.jpg"},
                "content": [{"type": "image", "original_url": "//pic.zhimg.com/p1.jpg"}],
                "origin_pin": {
                    "author": {"name": "原OP"},
                    "content": [{"type": "text", "own_text": "<p>蛇形命名字段</p>"}],
                },
            }), url
        return (
            f'<script id="js-initialData" type="application/json">{json.dumps({"initialState": sidebar_state})}</script>',
            url,
        )

    monkeypatch.setattr(zhihu, "fetch_page", fake_zhihu_fetch)
    monkeypatch.setattr(zhihu, "_ocr_pin_images", lambda imgs, referer: "")
    pin_item = zhihu.extract("https://www.zhihu.com/pin/555")
    assert pin_item.info.content_type == "post"
    assert pin_item.info.title == "API 想法标题"
    assert pin_item.info.owner_pic == "https://pic.zhimg.com/ava.jpg"
    assert pin_item.images == ["https://pic.zhimg.com/p1.jpg"]
    assert "蛇形命名字段" in pin_item.transcript[0].text

    # 2. Kuaishou atlas where photoUrl is .jpg cover + <10s duration in ms (5000 -> 5s)
    init_state = {
        "photo": {
            "photoId": "atlas1",
            "caption": "图集封面误当视频回归测试",
            "photoUrl": "https://p1.a.yximgs.com/cover.jpg",
            "duration": 5000,
            "atlas": {"cdn": ["p1.a.yximgs.com"], "list": ["/a.jpg"]},
        }
    }
    monkeypatch.setattr(
        kuaishou,
        "_fetch_page",
        lambda url, raw_cookies=None: (f"<script>window.INIT_STATE = {json.dumps(init_state)};</script>", url),
    )
    monkeypatch.setattr(kuaishou, "_ocr_image_urls", lambda imgs, referer: "OCR")
    ks_atlas = kuaishou.extract("https://www.kuaishou.com/short-video/atlas1")
    assert ks_atlas.info.content_type == "note"
    assert ks_atlas.requires_asr is False
    assert kuaishou._parse_duration(5000) == 5

    # 3. cn_tech_media: multi-attribute lazy img + GBK header charset normalization
    resolved_html = cn_tech_media._resolve_relative_images(
        '<img src="/placeholder.gif" data-original="/real.jpg" data-actualsrc="/hi.jpg">',
        "https://www.cnblogs.com/u/p/1.html",
    )
    assert 'data-original="https://www.cnblogs.com/real.jpg"' in resolved_html
    assert 'data-actualsrc="https://www.cnblogs.com/hi.jpg"' in resolved_html
    assert cn_tech_media._detect_charset(b"", "gbk") == "gb18030"
    assert cn_tech_media._detect_charset(b"", "gb2312") == "gb18030"

    # 4. cn_communities: reply heading count matches actual non-empty rendered count
    blocks: list[dict] = []
    cn_communities._append_replies_blocks(
        blocks,
        [("a", ""), ("b", "<p>有效回复1</p>"), ("c", "<p>有效回复2</p>")],
        base_url="https://www.v2ex.com/t/1",
    )
    assert blocks[0] == {"type": "heading", "level": 2, "text": "热门回复 (2)"}

    # 5. Weibo ttarticle HTML fallback + _pick_best_video_url SSRF check
    monkeypatch.setattr(
        weibo,
        "_http_request",
        lambda url, **kw: (
            "<html><title>Fallback Article</title><div class=\"WB_editor_iframe_new\"><p>HTML 头条</p></div></html>",
            url,
        )
        if "show/id" in url
        else (_ for _ in ()).throw(VideoSummaryError("api fail")),
    )
    wb_art = weibo.extract("https://card.weibo.com/article/m/show/id/123")
    assert wb_art.info.content_type == "article"
    assert "HTML 头条" in wb_art.transcript[0].text
    with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
        weibo._pick_best_video_url({"urls": {"mp4_720p_mp4": "http://127.0.0.1/v.mp4"}})


def test_weibo_hd_priority_and_kuaishou_none_atlas_handling(monkeypatch):
    # 720p must win over 480p and 360p in urls named quality map
    picked = weibo._pick_best_video_url({
        "urls": {
            "标清 360p": "https://cdn.weibo.com/360.mp4",
            "高清 480p": "https://cdn.weibo.com/480.mp4",
            "超清 720p": "https://cdn.weibo.com/720.mp4",
        }
    })
    assert picked == "https://cdn.weibo.com/720.mp4"

    # Kuaishou atlas with None entries and // protocol-relative CDN host
    ks_state = {
        "visionVideoDetail": {
            "status": 1,
            "author": {"name": "KSUser"},
            "photo": {
                "caption": "图集测试",
                "manifest": {},
                "atlas": {
                    "cdn": [None, "//p2.a.yximgs.com/"],
                    "list": [None, "/ufile/img1.jpg", "http://127.0.0.1/evil.jpg"],
                },
            },
        }
    }
    monkeypatch.setattr(
        kuaishou,
        "_fetch_page",
        lambda u, raw_cookies=None: (f"<script>window.__APOLLO_STATE__={json.dumps(ks_state)}</script>", u),
    )
    monkeypatch.setattr(kuaishou, "_ocr_image_urls", lambda imgs, referer: "Atlas OCR")
    ks_item = kuaishou.extract("https://www.kuaishou.com/short-video/3xtest")
    assert ks_item.images == ["https://p2.a.yximgs.com/ufile/img1.jpg"]


def test_cn_anti_bot_challenges_and_trafilatura_fallback(monkeypatch):
    # 1. Douban sec.douban.com redirect & inline challenge raise clear error, while topic post mentioning sec.douban.com succeeds
    monkeypatch.setattr(
        cn_communities,
        "_http_fetch",
        lambda url, **kw: ("<html><title>豆瓣</title></html>", "https://sec.douban.com/c?r=1"),
    )
    with pytest.raises(VideoSummaryError, match="反爬安全验证"):
        cn_communities.extract("https://movie.douban.com/review/17906731/")

    monkeypatch.setattr(
        cn_communities,
        "_http_fetch",
        lambda url, **kw: (
            "<html><title>豆瓣</title><form action='https://sec.douban.com/c?r=https://www.douban.com/note/123/'></form></html>",
            "https://www.douban.com/note/123/",
        ),
    )
    with pytest.raises(VideoSummaryError, match="反爬安全验证"):
        cn_communities.extract("https://www.douban.com/note/123/")

    monkeypatch.setattr(
        cn_communities,
        "_http_fetch",
        lambda url, **kw: (
            "<html><title>讨论</title><div class='topic-content'><p>今天遇到了 sec.douban.com 的跳转。</p></div></html>",
            "https://www.douban.com/group/topic/456/",
        ),
    )
    db_topic = cn_communities.extract("https://www.douban.com/group/topic/456/")
    assert "sec.douban.com" in db_topic.transcript[0].text

    # 2. Weibo Sina Visitor System HTML raises clear cookie guidance, but JSON post mentioning it does not false-positive
    monkeypatch.setattr(
        weibo,
        "fetch_response",
        lambda url, **kw: (b"<html><head><title>Sina Visitor System</title></head></html>", url, "text/html", {}),
    )
    with pytest.raises(VideoSummaryError, match="Sina Visitor System"):
        weibo.extract("https://m.weibo.cn/detail/5100000000000000")

    json_ok = json.dumps({"ok": 1, "data": {"id": "51", "text": "关于 Sina Visitor System 的技术分析", "user": {"screen_name": "博主"}}})
    monkeypatch.setattr(
        weibo,
        "fetch_response",
        lambda url, **kw: (json_ok.encode("utf-8"), url, "application/json", {}),
    )
    wb_ok = weibo.extract("https://m.weibo.cn/detail/51")
    assert "Sina Visitor System" in wb_ok.transcript[0].text

    # 3. cn_tech_media falls back to trafilatura when site selectors change
    article_html = (
        "<html><head><title>36Kr Changed Layout</title></head><body>"
        "<div class='new-dynamic-body'>"
        "<p>这是一篇结构改版后的深度科技报道，包含足够长的正文内容用于通用提取器识别并保留文章完整性。</p>"
        "<p>第二段继续详细阐述行业趋势与技术演进路线，确保正文长度满足通用提取阈值。</p>"
        "</div></body></html>"
    )
    monkeypatch.setattr(cn_tech_media, "_http_fetch", lambda url, **kw: (article_html, url))
    kr_item = cn_tech_media.extract("https://36kr.com/p/1234567890")
    assert kr_item.platform == "36kr"
    assert kr_item.info.content_type == "article"
    assert "结构改版后的深度科技报道" in kr_item.transcript[0].text
