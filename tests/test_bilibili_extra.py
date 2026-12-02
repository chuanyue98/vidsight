from __future__ import annotations

import json
import urllib.error

import pytest

from core import (
    MissingSubtitleError,
    SubtitleLine,
    VideoSummaryError,
)
from platforms.base import ContentInfo
from platforms.extractors import bilibili

# ── _Redirected / _CaptureRedirect ──────────────────────────────────────────

def test_redirected_exception():
    exc = bilibili._Redirected("https://example.com")
    assert exc.url == "https://example.com"


def test_capture_redirect_raises_redirected():
    handler = bilibili._CaptureRedirect()
    import http.client
    req = urllib.request.Request("http://example.com")
    fp = object()
    headers = http.client.HTTPMessage()
    with pytest.raises(bilibili._Redirected) as exc_info:
        handler.redirect_request(req, fp, 302, "Found", headers, "https://target.com")
    assert exc_info.value.url == "https://target.com"


# ── resolve_b23_short_url ────────────────────────────────────────────────────

def test_resolve_b23_short_url_success_no_redirect(monkeypatch):
    monkeypatch.setattr(
        bilibili.urllib.request, "build_opener",
        lambda *a: _MockOpener(raise_on_open=None),
    )
    result = bilibili.resolve_b23_short_url("https://b23.tv/abc")
    assert result == "https://b23.tv/abc"


def test_resolve_b23_short_url_redirect(monkeypatch):
    monkeypatch.setattr(
        bilibili.urllib.request, "build_opener",
        lambda *a: _MockOpener(raise_on_open=bilibili._Redirected("https://www.bilibili.com/video/BV1xx")),
    )
    result = bilibili.resolve_b23_short_url("https://b23.tv/abc")
    assert result == "https://www.bilibili.com/video/BV1xx"


def test_resolve_b23_short_url_urlerror(monkeypatch):
    monkeypatch.setattr(
        bilibili.urllib.request, "build_opener",
        lambda *a: _MockOpener(raise_on_open=urllib.error.URLError("timeout")),
    )
    with pytest.raises(VideoSummaryError, match="b23.tv 短链解析失败"):
        bilibili.resolve_b23_short_url("https://b23.tv/abc")


# ── _host ────────────────────────────────────────────────────────────────────

def test_host_returns_lowercase_hostname():
    assert bilibili._host("https://Bilibili.com/video") == "bilibili.com"


def test_host_returns_empty_on_malformed():
    assert bilibili._host("") == ""
    assert bilibili._host("://") == ""


# ── _is_b23 / _is_bilibili ──────────────────────────────────────────────────

def test_is_b23_edge_cases():
    assert bilibili._is_b23("https://b23.tv/abc")
    assert bilibili._is_b23("https://xyz.b23.tv/abc")
    assert not bilibili._is_b23("https://b23.com/abc")
    assert not bilibili._is_b23("https://fakeb23.tv/abc")


def test_is_bilibili_edge_cases():
    assert bilibili._is_bilibili("https://www.bilibili.com/video/BV1xx")
    assert bilibili._is_bilibili("https://m.bilibili.com/video/BV1xx")
    assert not bilibili._is_bilibili("https://notbilibili.com/video/BV1xx")
    assert not bilibili._is_bilibili("https://bilibili.org/")
    assert not bilibili._is_bilibili("https://bilibili.com.attacker.com/")


# ── choose_page ─────────────────────────────────────────────────────────────

def test_choose_page_raises_on_empty():
    with pytest.raises(VideoSummaryError, match="未找到视频分 P"):
        bilibili.choose_page([], None)


def test_choose_page_returns_first_when_no_request():
    pages = [{"page": 2, "part": "P2"}, {"page": 3, "part": "P3"}]
    assert bilibili.choose_page(pages, None) == pages[0]


def test_choose_page_returns_requested():
    pages = [{"page": 1, "part": "P1"}, {"page": 2, "part": "P2"}]
    assert bilibili.choose_page(pages, 2) == pages[1]


def test_choose_page_raises_when_not_found():
    pages = [{"page": 1, "part": "P1"}]
    with pytest.raises(VideoSummaryError, match="未找到第 99 P"):
        bilibili.choose_page(pages, 99)


# ── canonical_bilibili_url ──────────────────────────────────────────────────

def test_canonical_url_without_page():
    assert bilibili.canonical_bilibili_url("BV1xx", None) == "https://www.bilibili.com/video/BV1xx/"


def test_canonical_url_with_page():
    url = bilibili.canonical_bilibili_url("BV1xx", 3)
    assert url == "https://www.bilibili.com/video/BV1xx/?p=3"


def test_canonical_url_with_page_1():
    url = bilibili.canonical_bilibili_url("BV1xx", 1)
    assert url == "https://www.bilibili.com/video/BV1xx/?p=1"


# ── parse_bilibili_url ──────────────────────────────────────────────────────

def test_parse_bilibili_url_non_integer_p(monkeypatch):
    def fake_resolve(u):
        return "https://www.bilibili.com/video/BV1xx?p=abc"
    monkeypatch.setattr(bilibili, "resolve_b23_short_url", fake_resolve)
    monkeypatch.setattr(bilibili, "normalize_url", lambda u: u)
    bvid, page = bilibili.parse_bilibili_url("https://b23.tv/abc")
    assert bvid == "BV1xx"
    assert page is None


def test_parse_bilibili_url_direct_av():
    bvid, page = bilibili.parse_bilibili_url("https://www.bilibili.com/video/av12345")
    assert bvid == "av12345"
    assert page is None


def test_parse_bilibili_url_with_p():
    bvid, page = bilibili.parse_bilibili_url("https://www.bilibili.com/video/BV1xx?p=2")
    assert bvid == "BV1xx"
    assert page == 2


# ── get_bilibili_info ────────────────────────────────────────────────────────

def test_get_info_av_id_path(monkeypatch):
    def fake_fetch(url, **kw):
        if "aid=12345" in url:
            return json.dumps({
                "code": 0,
                "data": {
                    "bvid": "BV1av",
                    "title": "av video",
                    "desc": "",
                    "pic": "https://example.com/pic.jpg",
                    "duration": 60,
                    "owner": {"name": "Owner", "face": "https://example.com/face.jpg"},
                    "pages": [{"page": 1, "part": "P1", "duration": 60, "cid": 200}],
                },
            })
        return json.dumps({"code": -1})
    monkeypatch.setattr(bilibili, "fetch_text", fake_fetch)
    monkeypatch.setattr(bilibili, "choose_page", lambda pages, req: pages[0])
    info = bilibili.get_bilibili_info("av12345", None)
    assert info.external_id == "BV1av"
    assert info.metadata["aid"] != 12345  # actual aid from response


def test_get_info_api_error(monkeypatch):
    monkeypatch.setattr(
        bilibili, "fetch_text", lambda url, **kw: json.dumps({"code": -404, "message": "啥都木有"}),
    )
    with pytest.raises(VideoSummaryError, match="啥都木有"):
        bilibili.get_bilibili_info("BV1fake", None)


def test_get_info_api_error_no_message(monkeypatch):
    monkeypatch.setattr(
        bilibili, "fetch_text", lambda url, **kw: json.dumps({"code": -1}),
    )
    with pytest.raises(VideoSummaryError, match="-1"):
        bilibili.get_bilibili_info("BV1fake", None)


def test_get_info_no_owner(monkeypatch):
    monkeypatch.setattr(
        bilibili, "fetch_text", lambda url, **kw: json.dumps({
            "code": 0,
            "data": {
                "bvid": "BV1xx",
                "title": "T",
                "desc": "D",
                "pic": "https://example.com/pic.jpg",
                "duration": 30,
                "pages": [{"page": 1, "part": "P1", "duration": 30, "cid": 100}],
            },
        }),
    )
    monkeypatch.setattr(bilibili, "choose_page", lambda pages, req: pages[0])
    info = bilibili.get_bilibili_info("BV1xx", None)
    assert info.owner is None
    assert info.owner_pic is None


def test_get_info_no_title(monkeypatch):
    monkeypatch.setattr(
        bilibili, "fetch_text", lambda url, **kw: json.dumps({
            "code": 0,
            "data": {
                "bvid": "BV1xx",
                "desc": "D",
                "pic": "https://example.com/pic.jpg",
                "duration": 30,
                "pages": [{"page": 1, "part": "P1", "duration": 30, "cid": 100}],
            },
        }),
    )
    monkeypatch.setattr(bilibili, "choose_page", lambda pages, req: pages[0])
    info = bilibili.get_bilibili_info("BV1xx", None)
    assert info.title == "未命名视频"


# ── get_subtitle_url ─────────────────────────────────────────────────────────

def test_get_subtitle_url_missing_bvid():
    info = ContentInfo(title="x", metadata={"cid": 100})
    with pytest.raises(VideoSummaryError, match="缺少 Bilibili 视频标识符"):
        bilibili.get_subtitle_url(info)


def test_get_subtitle_url_missing_cid():
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx"})
    with pytest.raises(VideoSummaryError, match="缺少 Bilibili 视频标识符"):
        bilibili.get_subtitle_url(info)


def test_get_subtitle_url_api_error(monkeypatch):
    monkeypatch.setattr(
        bilibili, "fetch_text", lambda url, **kw: json.dumps({"code": -1, "message": "error"}),
    )
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "aid": 1, "cid": 100})
    with pytest.raises(VideoSummaryError, match="字幕接口返回错误"):
        bilibili.get_subtitle_url(info)


def test_get_subtitle_url_no_subtitles(monkeypatch):
    monkeypatch.setattr(
        bilibili, "fetch_text", lambda url, **kw: json.dumps({
            "code": 0,
            "data": {"subtitle": {"subtitles": []}},
        }),
    )
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "aid": 1, "cid": 100})
    with pytest.raises(MissingSubtitleError, match="该视频没有公开字幕"):
        bilibili.get_subtitle_url(info)


def test_get_subtitle_url_no_subtitles_key(monkeypatch):
    monkeypatch.setattr(
        bilibili, "fetch_text", lambda url, **kw: json.dumps({
            "code": 0,
            "data": {},
        }),
    )
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "aid": 1, "cid": 100})
    with pytest.raises(MissingSubtitleError, match="该视频没有公开字幕"):
        bilibili.get_subtitle_url(info)


def test_get_subtitle_url_missing_subtitle_url(monkeypatch):
    monkeypatch.setattr(
        bilibili, "fetch_text", lambda url, **kw: json.dumps({
            "code": 0,
            "data": {"subtitle": {"subtitles": [{"lan": "en"}]}},
        }),
    )
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "aid": 1, "cid": 100})
    with pytest.raises(VideoSummaryError, match="没有可下载的字幕地址"):
        bilibili.get_subtitle_url(info)


def test_get_subtitle_url_protocol_relative(monkeypatch):
    monkeypatch.setattr(
        bilibili, "fetch_text", lambda url, **kw: json.dumps({
            "code": 0,
            "data": {"subtitle": {"subtitles": [{"lan": "en", "subtitle_url": "//example.com/sub.json"}]}},
        }),
    )
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "aid": 1, "cid": 100})
    result = bilibili.get_subtitle_url(info)
    assert result == "https://example.com/sub.json"


def test_get_subtitle_url_prefers_chinese(monkeypatch):
    monkeypatch.setattr(
        bilibili, "fetch_text", lambda url, **kw: json.dumps({
            "code": 0,
            "data": {
                "subtitle": {
                    "subtitles": [
                        {"lan": "en", "subtitle_url": "https://example.com/en.json"},
                        {"lan": "zh-cn", "subtitle_url": "https://example.com/zh.json"},
                        {"lan": "ja", "subtitle_url": "https://example.com/ja.json"},
                    ],
                },
            },
        }),
    )
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "aid": 1, "cid": 100})
    result = bilibili.get_subtitle_url(info)
    assert result == "https://example.com/zh.json"


def test_get_subtitle_url_falls_back_to_first(monkeypatch):
    monkeypatch.setattr(
        bilibili, "fetch_text", lambda url, **kw: json.dumps({
            "code": 0,
            "data": {
                "subtitle": {
                    "subtitles": [
                        {"lan": "en", "subtitle_url": "https://example.com/en.json"},
                        {"lan": "ja", "subtitle_url": "https://example.com/ja.json"},
                    ],
                },
            },
        }),
    )
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "aid": 1, "cid": 100})
    result = bilibili.get_subtitle_url(info)
    assert result == "https://example.com/en.json"


# ── load_bilibili_subtitles ──────────────────────────────────────────────────

def test_load_subtitles_success(monkeypatch):
    responses = {}

    def fake_fetch(url, **kw):
        return responses[url]

    monkeypatch.setattr(bilibili, "fetch_text", fake_fetch)

    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "aid": 1, "cid": 100})

    sub_url = "https://example.com/sub.json"
    responses[sub_url] = json.dumps({
        "body": [
            {"from": 0.0, "to": 1.5, "content": "hello"},
            {"from": 1.5, "to": 3.0, "content": "world"},
        ],
    })

    # Need to mock get_subtitle_url to return our URL
    monkeypatch.setattr(bilibili, "get_subtitle_url", lambda i, **kw: sub_url)

    lines = bilibili.load_bilibili_subtitles(info)
    assert len(lines) == 2
    assert lines[0] == SubtitleLine(start=0.0, end=1.5, text="hello")
    assert lines[1] == SubtitleLine(start=1.5, end=3.0, text="world")


def test_load_subtitles_filters_empty_content(monkeypatch):
    responses = {}

    def fake_fetch(url, **kw):
        return responses[url]

    monkeypatch.setattr(bilibili, "fetch_text", fake_fetch)

    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "aid": 1, "cid": 100})

    sub_url = "https://example.com/sub.json"
    responses[sub_url] = json.dumps({
        "body": [
            {"from": 0.0, "to": 1.0, "content": "valid"},
            {"from": 1.0, "to": 2.0, "content": ""},
            {"from": 2.0, "to": 3.0, "content": "   "},
        ],
    })

    monkeypatch.setattr(bilibili, "get_subtitle_url", lambda i, **kw: sub_url)

    lines = bilibili.load_bilibili_subtitles(info)
    assert len(lines) == 1
    assert lines[0].text == "valid"


def test_load_subtitles_empty_body_raises(monkeypatch):
    monkeypatch.setattr(bilibili, "fetch_text", lambda url, **kw: json.dumps({"body": []}))
    monkeypatch.setattr(bilibili, "get_subtitle_url", lambda i, **kw: "https://example.com/sub.json")
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "aid": 1, "cid": 100})
    with pytest.raises(VideoSummaryError, match="字幕文件为空"):
        bilibili.load_bilibili_subtitles(info)


def test_load_subtitles_no_body_key_raises(monkeypatch):
    monkeypatch.setattr(bilibili, "fetch_text", lambda url, **kw: json.dumps({}))
    monkeypatch.setattr(bilibili, "get_subtitle_url", lambda i, **kw: "https://example.com/sub.json")
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "aid": 1, "cid": 100})
    with pytest.raises(VideoSummaryError, match="字幕文件为空"):
        bilibili.load_bilibili_subtitles(info)


# ── video_embed_url ─────────────────────────────────────────────────────────

def test_video_embed_url_returns_embed_url_if_set():
    info = ContentInfo(title="x", embed_url="https://custom.example.com/embed")
    assert bilibili.video_embed_url(info) == "https://custom.example.com/embed"


def test_video_embed_url_missing_bvid():
    info = ContentInfo(title="x", metadata={"page_no": 1})
    with pytest.raises(VideoSummaryError, match="缺少 bvid"):
        bilibili.video_embed_url(info)


def test_video_embed_url_no_metadata():
    info = ContentInfo(title="x")
    with pytest.raises(VideoSummaryError, match="缺少 bvid"):
        bilibili.video_embed_url(info)


def test_video_embed_url_default_page():
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx"})
    url = bilibili.video_embed_url(info)
    assert "bvid=BV1xx" in url
    assert "page=1" in url


def test_video_embed_url_with_page():
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "page_no": 3})
    url = bilibili.video_embed_url(info)
    assert "bvid=BV1xx" in url
    assert "page=3" in url


# ── extract ──────────────────────────────────────────────────────────────────

def test_extract_full_success(monkeypatch):
    responses = {}

    def fake_fetch(url, **kw):
        if url in responses:
            return responses[url]
        if "api.bilibili.com/x/web-interface/view" in url:
            return json.dumps({
                "code": 0,
                "data": {
                    "bvid": "BV1xx",
                    "aid": 1,
                    "title": "Test",
                    "desc": "Description",
                    "pic": "https://example.com/pic.jpg",
                    "duration": 120,
                    "owner": {"name": "UP", "face": "https://example.com/face.jpg"},
                    "pages": [{"page": 1, "part": "P1", "duration": 120, "cid": 100}],
                },
            })
        if "api.bilibili.com/x/v2/dm/view" in url:
            return json.dumps({
                "code": 0,
                "data": {
                    "subtitle": {
                        "subtitles": [{"lan": "zh-cn", "subtitle_url": "https://example.com/sub.json"}],
                    },
                },
            })
        if url == "https://example.com/sub.json":
            return json.dumps({
                "body": [{"from": 0.0, "to": 1.0, "content": "hello world"}],
            })
        return json.dumps({"code": -1})

    monkeypatch.setattr(bilibili, "fetch_text", fake_fetch)

    item = bilibili.extract("https://www.bilibili.com/video/BV1xx")
    assert item.platform == "bilibili"
    assert item.info.title == "Test"
    assert item.transcript is not None
    assert len(item.transcript) == 1
    assert item.transcript[0].text == "hello world"
    assert item.transcript_source == "subtitle"
    assert not item.requires_asr
    assert "bvid=BV1xx" in item.embed_url


def test_extract_missing_subtitle_falls_to_asr(monkeypatch):
    def fake_fetch(url, **kw):
        if "api.bilibili.com/x/web-interface/view" in url:
            return json.dumps({
                "code": 0,
                "data": {
                    "bvid": "BV1xx",
                    "aid": 1,
                    "title": "Test",
                    "desc": "",
                    "pic": "https://example.com/pic.jpg",
                    "duration": 120,
                    "owner": {"name": "UP", "face": "https://example.com/face.jpg"},
                    "pages": [{"page": 1, "part": "P1", "duration": 120, "cid": 100}],
                },
            })
        if "api.bilibili.com/x/v2/dm/view" in url:
            return json.dumps({
                "code": 0,
                "data": {"subtitle": {"subtitles": []}},
            })
        return json.dumps({"code": -1})

    monkeypatch.setattr(bilibili, "fetch_text", fake_fetch)

    item = bilibili.extract("https://www.bilibili.com/video/BV1xx")
    assert item.platform == "bilibili"
    assert item.info.title == "Test"
    assert item.transcript is None
    assert item.requires_asr is True


# ── helpers ──────────────────────────────────────────────────────────────────

class _MockOpener:
    def __init__(self, raise_on_open=None):
        self._raise = raise_on_open

    def open(self, request, timeout=None):
        if self._raise:
            raise self._raise
        class _MockResponse:
            def __enter__(self_):
                return self_
            def __exit__(self_, *a):
                pass
        return _MockResponse()


def test_get_subtitle_url_uses_anonymous_dm_view(monkeypatch):
    seen = {}

    def fake_fetch(url, **kw):
        seen["url"], seen["kw"] = url, kw
        return json.dumps({
            "code": 0,
            "data": {"subtitle": {"subtitles": [
                {"lan": "ai-zh", "subtitle_url": "http://aisubtitle.hdslb.com/ai.json"},
                {"lan": "zh", "subtitle_url": "http://aisubtitle.hdslb.com/cc.json"},
            ]}},
        })

    monkeypatch.setattr(bilibili, "fetch_text", fake_fetch)
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "aid": 7, "cid": 100})
    # Uploader CC beats the AI track, and http:// is upgraded.
    assert bilibili.get_subtitle_url(info) == "https://aisubtitle.hdslb.com/cc.json"
    assert seen["url"] == "https://api.bilibili.com/x/v2/dm/view?type=1&oid=100&pid=7"
    assert "headers" not in seen["kw"]


def test_get_subtitle_url_missing_aid():
    info = ContentInfo(title="x", metadata={"bvid": "BV1xx", "cid": 100})
    with pytest.raises(VideoSummaryError, match="缺少 Bilibili 视频标识符"):
        bilibili.get_subtitle_url(info)
