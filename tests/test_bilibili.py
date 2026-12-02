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


def test_extract_video_passes_cookies_and_falls_back_when_subtitle_download_fails(monkeypatch):
    import json

    requests = []

    def fake_fetch(url, **kwargs):
        requests.append((url, kwargs.get("headers")))
        if "/web-interface/view?" in url:
            return json.dumps({"code": 0, "data": {
                "bvid": "BV1xx", "aid": 1, "pages": [{"page": 1, "cid": 100}],
            }})
        if "/x/v2/dm/view?" in url:
            return json.dumps({"code": 0, "data": {"subtitle": {"subtitles": [
                {"subtitle_url": "https://cdn.example.com/sub.json"},
            ]}}})
        raise VideoSummaryError("subtitle download failed")

    monkeypatch.setattr(bilibili, "fetch_text", fake_fetch)
    item = bilibili.extract("https://www.bilibili.com/video/BV1xx", raw_cookies="SESSDATA=example")

    assert [headers for _, headers in requests] == [{"Cookie": "SESSDATA=example"}] * 2 + [None]
    assert item.info.external_id == "BV1xx"
    assert item.requires_asr is True
    assert item.transcript is None


def test_match_extended_url_shapes():
    assert bilibili.match("https://www.bilibili.com/read/cv123456")
    assert bilibili.match("https://www.bilibili.com/read/mobile/123456")
    assert bilibili.match("https://www.bilibili.com/opus/987654321")
    assert bilibili.match("https://t.bilibili.com/987654321")
    assert bilibili.match("https://www.bilibili.com/audio/au5566")
    assert bilibili.match("https://www.bilibili.com/bangumi/play/ep12345")
    assert bilibili.match("https://www.bilibili.com/bangumi/play/ss67890")
    assert not bilibili.match("https://t.bilibili.com/")
    assert not bilibili.match("https://live.bilibili.com/123")
    assert not bilibili.match("https://attacker.com/t.bilibili.com/123")


def test_extract_column_from_initial_state(monkeypatch):
    import json

    state = {
        "readInfo": {
            "title": "专栏标题",
            "summary": "文章摘要",
            "banner_url": "http://i0.hdslb.com/banner.jpg",
            "author": {"name": "作者甲", "face": "http://i0.hdslb.com/face.jpg"},
            "content": "<h2>小节</h2><p>专栏正文内容。</p><img src=\"http://i0.hdslb.com/img.png\">",
        }
    }
    html_doc = f"<script>window.__INITIAL_STATE__ = {json.dumps(state)};</script>"
    monkeypatch.setattr(bilibili, "fetch_text", lambda url, **kw: html_doc)

    item = bilibili.extract("https://www.bilibili.com/read/cv12345")
    assert item.platform == "bilibili"
    assert item.info.content_type == "article"
    assert item.info.external_id == "cv12345"
    assert item.info.title == "专栏标题"
    assert item.info.author == "作者甲"
    assert item.info.pic == "https://i0.hdslb.com/banner.jpg"
    assert item.info.owner_pic == "https://i0.hdslb.com/face.jpg"
    assert item.images == ["https://i0.hdslb.com/img.png"]
    assert "专栏正文内容" in item.transcript[0].text
    assert item.requires_asr is False


def test_extract_column_mobile_html_fallback(monkeypatch):
    html_doc = (
        "<html><head><title>移动端专栏</title></head>"
        "<body><div id=\"read-article-holder\"><p>HTML 回退正文</p></div></body></html>"
    )
    monkeypatch.setattr(bilibili, "fetch_text", lambda url, **kw: html_doc)

    item = bilibili.extract("https://www.bilibili.com/read/mobile/7788")
    assert item.info.content_type == "article"
    assert item.info.external_id == "cv7788"
    assert "HTML 回退正文" in item.transcript[0].text


def test_extract_dynamic_opus_with_images_triggers_ocr(monkeypatch):
    import json

    payload = {
        "code": 0,
        "data": {
            "item": {
                "id_str": "987654",
                "modules": {
                    "module_author": {"name": "动态作者", "face": "http://i0.hdslb.com/a.jpg"},
                    "module_dynamic": {
                        "major": {
                            "opus": {
                                "title": "动态标题",
                                "summary": {"text": "短配文"},
                                "pics": [{"url": "http://i0.hdslb.com/p1.jpg"}],
                            }
                        }
                    },
                },
            }
        },
    }
    monkeypatch.setattr(bilibili, "fetch_text", lambda url, **kw: json.dumps(payload))
    monkeypatch.setattr(bilibili, "_ocr_image_urls", lambda imgs, referer: "图片里的文字")

    item = bilibili.extract("https://t.bilibili.com/987654")
    assert item.platform == "bilibili"
    assert item.info.content_type == "note"
    assert item.info.title == "动态标题"
    assert item.images == ["https://i0.hdslb.com/p1.jpg"]
    assert any(b.get("type") == "ocr_text" and b.get("text") == "图片里的文字" for b in item.blocks)
    assert "图片里的文字" in item.transcript[0].text


def test_extract_dynamic_text_only_post(monkeypatch):
    import json

    payload = {
        "code": 0,
        "data": {
            "item": {
                "id_str": "112233",
                "modules": {
                    "module_author": {"name": "作者乙"},
                    "module_dynamic": {"desc": {"text": "纯文本动态内容很长" * 20}},
                },
                "orig": {
                    "modules": {
                        "module_author": {"name": "原作者"},
                        "module_dynamic": {"desc": {"text": "被转发内容"}},
                    }
                },
            }
        },
    }
    monkeypatch.setattr(bilibili, "fetch_text", lambda url, **kw: json.dumps(payload))

    item = bilibili.extract("https://www.bilibili.com/opus/112233")
    assert item.info.content_type == "post"
    assert item.images is None
    assert "被转发内容" in item.transcript[0].text


def test_extract_audio_with_and_without_lyric(monkeypatch):
    import json

    def fake_fetch_no_lyric(url, **kw):
        if "song/info" in url:
            return json.dumps({
                "code": 0,
                "data": {"title": "有声节目", "author": "主播", "cover": "http://i0.hdslb.com/c.jpg", "duration": 300, "lyric": ""},
            })
        if "web/url" in url:
            return json.dumps({"code": 0, "data": {"cdns": ["https://upos.bilivideo.com/audio.m4a"]}})
        return "{}"

    monkeypatch.setattr(bilibili, "fetch_text", fake_fetch_no_lyric)
    item = bilibili.extract("https://www.bilibili.com/audio/au5566")
    assert item.platform == "bilibili"
    assert item.info.content_type == "audio"
    assert item.info.external_id == "au5566"
    assert item.media_url == "https://upos.bilivideo.com/audio.m4a"
    assert item.requires_asr is True

    def fake_fetch_with_lyric(url, **kw):
        if "song/info" in url:
            return json.dumps({
                "code": 0,
                "data": {"title": "歌曲", "author": "歌手", "lyric": "https://i0.hdslb.com/lrc.lrc"},
            })
        if "web/url" in url:
            return json.dumps({"code": 0, "data": {"cdns": ["https://upos.bilivideo.com/song.m4a"]}})
        if "lrc.lrc" in url:
            return "[00:01.00]第一句歌词\n[00:05.00]第二句歌词"
        return "{}"

    monkeypatch.setattr(bilibili, "fetch_text", fake_fetch_with_lyric)
    item2 = bilibili.extract("https://www.bilibili.com/audio/au7788")
    assert item2.requires_asr is False
    assert item2.transcript_source == "lyric"
    assert [l.text for l in item2.transcript] == ["第一句歌词", "第二句歌词"]


def test_extract_audio_ssrf_rejected(monkeypatch):
    import json

    def fake_fetch(url, **kw):
        if "song/info" in url:
            return json.dumps({"code": 0, "data": {"title": "t", "lyric": "http://127.0.0.1/secret.lrc"}})
        return json.dumps({"code": 0, "data": {"cdns": ["https://upos.bilivideo.com/a.m4a"]}})

    monkeypatch.setattr(bilibili, "fetch_text", fake_fetch)
    item = bilibili.extract("https://www.bilibili.com/audio/au999")
    # Private lyric URL is rejected safely, falling back to ASR
    assert item.requires_asr is True


def test_extract_bangumi_delegates_to_ytdlp(monkeypatch):
    from platforms.base import ContentInfo, ContentItem
    from platforms.extractors import ytdlp

    called = []

    def fake_ytdlp(url):
        called.append(url)
        return ContentItem(
            platform="BiliBili",
            info=ContentInfo(title="番剧第1话", external_id="ep123"),
            source_url=url,
            media_url=url,
            requires_asr=True,
        )

    monkeypatch.setattr(ytdlp, "extract", fake_ytdlp)
    item = bilibili.extract("https://www.bilibili.com/bangumi/play/ep123")
    assert called == ["https://www.bilibili.com/bangumi/play/ep123"]
    assert item.platform == "bilibili"
    assert item.requires_asr is True


def test_b23_resolves_once_to_column_and_rejects_live(monkeypatch):
    import json

    calls = []

    def fake_resolve(u):
        calls.append(u)
        return "https://www.bilibili.com/read/cv999"

    state = {"readInfo": {"title": "短链专栏", "content": "<p>内容</p>"}}
    monkeypatch.setattr(bilibili, "resolve_b23_short_url", fake_resolve)
    monkeypatch.setattr(bilibili, "fetch_text", lambda url, **kw: f"<script>window.__INITIAL_STATE__ = {json.dumps(state)};</script>")

    item = bilibili.extract("https://b23.tv/abc123")
    assert len(calls) == 1
    assert item.info.content_type == "article"
    assert item.info.external_id == "cv999"

    monkeypatch.setattr(bilibili, "resolve_b23_short_url", lambda u: "https://live.bilibili.com/123")
    with pytest.raises(VideoSummaryError):
        bilibili.extract("https://b23.tv/live123")

    monkeypatch.setattr(bilibili, "resolve_b23_short_url", lambda u: "https://evil.example/bangumi/play/ep123")
    with pytest.raises(VideoSummaryError, match="不是有效的 Bilibili 页面"):
        bilibili.extract("https://b23.tv/evil")


def test_extract_dynamic_initial_state_preserves_order_and_headings(monkeypatch):
    import json

    state = {
        "detail": {
            "modules": [
                {"module_type": "MODULE_TYPE_AUTHOR", "module_author": {"name": "作者S"}},
                {"module_type": "MODULE_TYPE_TITLE", "module_title": {"text": "SSR 标题"}},
                {
                    "module_type": "MODULE_TYPE_CONTENT",
                    "module_content": {
                        "paragraphs": [
                            {"para_type": 3, "text": {"nodes": [{"word": {"words": "小节标题"}}]}},
                            {"para_type": 2, "pic": {"pics": [{"url": "http://i0.hdslb.com/inline.jpg"}]}},
                            {"para_type": 1, "text": {"nodes": [{"word": {"words": "最后段落"}}]}},
                        ]
                    },
                },
            ]
        }
    }

    def fake_fetch(url, **kw):
        if "web-dynamic" in url:
            return json.dumps({"code": -1})
        return f"<script>window.__INITIAL_STATE__ = {json.dumps(state)};</script>"

    monkeypatch.setattr(bilibili, "fetch_text", fake_fetch)
    monkeypatch.setattr(bilibili, "_ocr_image_urls", lambda imgs, referer: "")

    item = bilibili.extract("https://www.bilibili.com/opus/777")
    assert item.info.content_type == "note"
    assert item.blocks[0] == {"type": "heading", "level": 2, "text": "小节标题"}
    assert item.blocks[1] == {"type": "image", "src": "https://i0.hdslb.com/inline.jpg"}
    assert item.blocks[2] == {"type": "text", "text": "最后段落"}


def test_safe_redirect_strips_cookie_off_domain():
    import http.client
    import urllib.request

    handler = bilibili._SafeRedirectHandler()
    req = urllib.request.Request(
        "https://www.bilibili.com/audio/au1",
        headers={"Cookie": "SESSDATA=secret"},
    )
    redirected = handler.redirect_request(
        req, None, 302, "Found", http.client.HTTPMessage(), "https://cdn.example.com/lrc.lrc"
    )
    assert "Cookie" not in redirected.headers
    with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
        handler.redirect_request(
            req, None, 302, "Found", http.client.HTTPMessage(), "http://127.0.0.1/secret"
        )


def test_bilibili_subtitle_audio_and_opus_edge_cases(monkeypatch):
    import json

    from core import MissingSubtitleError

    # Non-dict data in subtitle & audio payloads raises VideoSummaryError safely
    monkeypatch.setattr(bilibili, "fetch_text", lambda url, raw_cookies=None, **kw: json.dumps({"code": 0, "data": []}))
    with pytest.raises(MissingSubtitleError):
        bilibili.get_subtitle_url(
            bilibili.ContentInfo(title="T", external_id="BV1xx", metadata={"bvid": "BV1xx", "aid": 1, "cid": 2})
        )
    with pytest.raises(VideoSummaryError, match="Bilibili 音频接口返回错误"):
        bilibili._extract_audio("https://www.bilibili.com/audio/au999")

    # Audio CDN SSRF must raise directly rather than being swallowed
    calls = {"n": 0}

    def fake_audio_fetch(url, raw_cookies=None, **kw):
        calls["n"] += 1
        if "song/web/info" in url:
            return json.dumps({"code": 0, "data": {"title": "Song", "uid": 1, "uname": "Artist", "lyric": ""}})
        return json.dumps({"code": 0, "data": {"cdns": ["http://127.0.0.1/secret.m4a"]}})

    monkeypatch.setattr(bilibili, "fetch_text", fake_audio_fetch)
    with pytest.raises(VideoSummaryError, match="禁止访问"):
        bilibili._extract_audio("https://www.bilibili.com/audio/au888")

    # Opus detail["modules"] must not duplicate blocks across modules
    opus_state = {
        "detail": {
            "id": "888",
            "modules": [
                {"module_type": "MODULE_TYPE_AUTHOR", "module_author": {"name": "Up"}},
                {
                    "module_type": "MODULE_TYPE_CONTENT",
                    "module_content": {
                        "paragraphs": [
                            {"para_type": 1, "text": {"nodes": [{"word": {"words": "唯一段落"}}]}}
                        ]
                    },
                },
                {
                    "module_type": "MODULE_TYPE_CONTENT",
                    "module_content": {
                        "paragraphs": [
                            {"para_type": 1, "text": {"nodes": [{"word": {"words": "第二段"}}]}}
                        ]
                    },
                },
            ],
        }
    }
    monkeypatch.setattr(
        bilibili,
        "fetch_text",
        lambda url, raw_cookies=None, **kw: (
            json.dumps({"code": -1})
            if "web-dynamic" in url
            else f"<script>window.__INITIAL_STATE__ = {json.dumps(opus_state)};</script>"
        ),
    )
    monkeypatch.setattr(bilibili, "_ocr_image_urls", lambda imgs, referer: "")
    item = bilibili.extract("https://www.bilibili.com/opus/888")
    texts = [b["text"] for b in item.blocks if b.get("type") == "text"]
    assert texts == ["唯一段落", "第二段"]


def test_extract_column_redirected_to_opus_detail_state(monkeypatch):
    import json

    opus_state = {
        "detail": {
            "id": "38554821905721204",
            "modules": [
                {"module_type": "MODULE_TYPE_AUTHOR", "module_author": {"name": "碧诗", "face": "http://i0.hdslb.com/f.jpg"}},
                {"module_type": "MODULE_TYPE_TITLE", "module_title": {"text": "新版 Opus 专栏标题"}},
                {
                    "module_type": "MODULE_TYPE_CONTENT",
                    "module_content": {
                        "paragraphs": [
                            {"para_type": 1, "text": {"nodes": [{"word": {"words": "转向 opus 后的专栏正文。"}}]}}
                        ]
                    },
                },
            ],
        }
    }
    monkeypatch.setattr(
        bilibili,
        "fetch_text",
        lambda url, raw_cookies=None, **kw: f"<script>window.__INITIAL_STATE__ = {json.dumps(opus_state)};</script>",
    )
    item = bilibili.extract("https://www.bilibili.com/read/cv1")
    assert item.platform == "bilibili"
    assert item.info.content_type == "article"
    assert item.info.external_id == "cv1"
    assert item.info.title == "新版 Opus 专栏标题"
    assert item.info.author == "碧诗"
    assert "转向 opus 后的专栏正文" in item.transcript[0].text

    # Redirected /opus/{id} client-rendered shell with generic <title> falls back to dynamic API before OG
    monkeypatch.setattr(
        bilibili,
        "_fetch_text_with_url_optional_cookies",
        lambda url, referer="", raw_cookies=None: (
            "<html><head><title>动态-哔哩哔哩</title><meta property='og:description' content='壳描述'></head></html>",
            "https://www.bilibili.com/opus/777888999",
        ),
    )
    monkeypatch.setattr(
        bilibili,
        "fetch_text",
        lambda url, raw_cookies=None, **kw: json.dumps({
            "code": 0,
            "data": {
                "item": {
                    "id_str": "777888999",
                    "modules": {
                        "module_author": {"name": "作者"},
                        "module_dynamic": {"major": {"opus": {"title": "动态API正文标题", "summary": {"text": "动态API完整正文。"}}}},
                    },
                }
            },
        }),
    )
    dyn_fallback = bilibili.extract("https://www.bilibili.com/read/cv999")
    assert dyn_fallback.info.content_type == "article"
    assert dyn_fallback.info.external_id == "cv999"
    assert dyn_fallback.info.title == "动态API正文标题"
    assert "动态API完整正文" in dyn_fallback.transcript[0].text
