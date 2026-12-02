from __future__ import annotations

import gzip
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from core.models import SubtitleLine, VideoSummaryError
from platforms.base import ContentInfo
from platforms.media_helpers import (
    build_document_item,
    extract_page_metadata,
    fetch_html_page,
    fetch_json_api,
    maybe_ocr_images,
    parse_duration_seconds,
)


class _FakeResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None, final_url: str = "https://example.com/page"):
        self._body = body
        self._read = False
        self.headers = headers or {}
        self._final_url = final_url

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def geturl(self) -> str:
        return self._final_url

    def read(self, n: int = -1) -> bytes:
        if self._read:
            return b""
        self._read = True
        return self._body


def test_fetch_html_page_ssrf_pre_and_post_redirect(monkeypatch):
    with pytest.raises(VideoSummaryError, match="内网|不支持"):
        fetch_html_page("http://127.0.0.1/secret")

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeResponse(b"<html>ok</html>", final_url="http://127.0.0.1/internal"),
    )
    with pytest.raises(VideoSummaryError, match="内网"):
        fetch_html_page("https://example.com/redirect")


def test_fetch_html_page_detects_gbk_gb18030_and_gzip(monkeypatch):
    gbk_html = '<html><head><meta charset="gbk"></head><body>中文测试镕</body></html>'.encode("gb18030")
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeResponse(
            gzip.compress(gbk_html),
            headers={"Content-Encoding": "gzip", "Content-Type": "text/html; charset=ISO-8859-1"},
            final_url="https://example.com/gbk",
        ),
    )
    text, final_url = fetch_html_page("https://example.com/gbk", cookies="a=1; b=2", referer="https://example.com/")
    assert "中文测试镕" in text
    assert final_url == "https://example.com/gbk"


def test_fetch_html_page_http_error(monkeypatch):
    def fail(req, timeout=20):
        raise urllib.error.URLError("timeout")

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    with pytest.raises(VideoSummaryError, match="请求失败"):
        fetch_html_page("https://example.com/fail")


def test_fetch_json_api_success_and_invalid_json(monkeypatch):
    captured = {}

    def fake_open(req, timeout=20):
        captured["cookie"] = req.get_header("Cookie")
        captured["referer"] = req.get_header("Referer")
        return _FakeResponse(b'{"ok": true, "items": [1, 2]}', headers={"Content-Type": "application/json"})

    monkeypatch.setattr(urllib.request, "urlopen", fake_open)
    data = fetch_json_api("https://api.example.com/data", referer="https://example.com", cookies="session=xyz")
    assert data == {"ok": True, "items": [1, 2]}
    assert captured["cookie"] == "session=xyz"
    assert captured["referer"] == "https://example.com"

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeResponse(b"not-json"),
    )
    with pytest.raises(VideoSummaryError, match="有效 JSON"):
        fetch_json_api("https://api.example.com/bad")


def test_extract_page_metadata_all_sources():
    html = """
    <html>
      <head>
        <title>Fallback Title</title>
        <meta name="description" content="Meta desc">
        <meta name="author" content="Alice">
        <meta property="og:title" content="OG Title">
        <meta property="og:description" content="OG Desc">
        <meta property="og:image" content="/covers/og.jpg">
        <meta property="og:site_name" content="ExampleSite">
        <meta name="twitter:image" content="https://cdn.example.com/tw.jpg">
        <link rel="canonical" href="/posts/42">
        <script type="application/ld+json">{bad json</script>
        <script type="application/ld+json">
          {
            "@graph": [
              {
                "@type": "PodcastEpisode",
                "name": "Ep 1",
                "duration": "PT1H2M3S",
                "associatedMedia": {"contentUrl": "/media/ep1.mp3"},
                "author": {"name": "Bob"},
                "datePublished": "2026-01-02"
              }
            ]
          }
        </script>
      </head>
    </html>
    """
    meta = extract_page_metadata(html, page_url="https://example.com/posts/42?ref=1")
    assert meta["title"] == "OG Title"
    assert meta["description"] == "OG Desc"
    assert meta["author"] == "Alice"
    assert meta["canonical_url"] == "https://example.com/posts/42"
    assert meta["image"] == "https://example.com/covers/og.jpg"
    assert meta["images"] == [
        "https://example.com/covers/og.jpg",
        "https://cdn.example.com/tw.jpg",
    ]
    assert meta["media_url"] == "https://example.com/media/ep1.mp3"
    assert meta["duration"] == 3723
    assert meta["site_name"] == "ExampleSite"
    assert meta["published_time"] == "2026-01-02"
    assert len(meta["json_ld"]) == 1


def test_page_metadata_ignores_invalid_optional_json_ld_values():
    page = '''<title>Article</title><script type="application/ld+json">
        {"@type": "VideoObject", "contentUrl": {}, "image": {"url": ["invalid"]}, "duration": "PT1..2S"}
        </script>'''
    meta = extract_page_metadata(page, "https://example.com/article")
    assert meta["title"] == "Article"
    assert meta["images"] == []
    assert meta["media_url"] == ""
    assert meta["duration"] is None


def test_parse_duration_seconds_handles_nonfinite_fractional_and_invalid_values():
    assert parse_duration_seconds(float("inf")) is None
    assert parse_duration_seconds("²") is None
    assert parse_duration_seconds("P1DT2H3M4.99S") == 93784


def test_maybe_ocr_images_caps_filters_and_degrades(monkeypatch):
    downloaded = []

    def fake_concurrent(urls, work_dir, referer=None, raise_on_error=False):
        downloaded.extend(urls)
        p = Path(work_dir) / "img.jpg"
        p.write_bytes(b"x")
        return [p]

    monkeypatch.setattr("platforms.media_helpers.download_images_concurrent", fake_concurrent)
    monkeypatch.setattr("platforms.media_helpers.ocr_images", lambda paths: "识别文字")

    res = maybe_ocr_images(
        ["http://127.0.0.1/bad.jpg", "https://e.com/1.jpg", "https://e.com/2.jpg", "https://e.com/3.jpg"],
        max_images=2,
        referer="https://e.com/",
    )
    assert res == "识别文字"
    assert downloaded == ["https://e.com/1.jpg", "https://e.com/2.jpg"]

    # Degrades gracefully on OCR exception
    monkeypatch.setattr("platforms.media_helpers.ocr_images", MagicMock(side_effect=RuntimeError("ocr boom")))
    assert maybe_ocr_images(["https://e.com/1.jpg"]) == ""


def test_build_document_item_ocr_conditions(monkeypatch):
    ocr_calls = []

    def fake_ocr(images, **kwargs):
        ocr_calls.append(images)
        return "图片文字"

    monkeypatch.setattr("platforms.media_helpers.maybe_ocr_images", fake_ocr)

    # Long text with ocr_if_short=True does NOT trigger OCR
    info_long = ContentInfo(title="Long", content_type="article")
    long_text = "x" * 150
    item_long = build_document_item(
        "sspai",
        info_long,
        "https://sspai.com/post/1",
        text=long_text,
        images=["https://e.com/1.jpg"],
        ocr_if_short=True,
        short_threshold=120,
    )
    assert ocr_calls == []
    assert item_long.requires_asr is False
    assert item_long.transcript_source == "text"
    assert item_long.transcript == [SubtitleLine(start=0, end=0, text=long_text)]

    # Short text with ocr_if_short=True DOES trigger OCR and appends ocr_text block
    info_short = ContentInfo(title="Short", content_type="note")
    item_short = build_document_item(
        "weibo",
        info_short,
        "https://weibo.com/1/2",
        text="短文案",
        images=["https://e.com/1.jpg"],
        ocr_if_short=True,
        short_threshold=120,
    )
    assert len(ocr_calls) == 1
    assert {"type": "ocr_text", "text": "图片文字"} in (item_short.blocks or [])
    assert item_short.transcript == [SubtitleLine(start=0, end=0, text="短文案\n\n图片文字")]
    assert item_short.info.pic == "https://e.com/1.jpg"


def test_summarization_audio_prompts_and_library_platform_categories():
    from web.library import _compute_category, infer_platform
    from web.schemas import AnalyzeRequest
    from web.summarization import _build_merge_prompt, _build_summary_prompt, is_document

    audio_info = ContentInfo(title="Podcast Ep1", content_type="audio", author="Host")
    assert is_document(audio_info) is False

    cfg = AnalyzeRequest(url="https://www.xiaoyuzhoufm.com/episode/1")
    prompt, kind_label = _build_summary_prompt(audio_info, "[00:10] Hello world", cfg)
    assert kind_label == "音频/播客"
    assert "音频/播客" in prompt

    merge_prompt, merge_label = _build_merge_prompt(audio_info, [{"overview": "part"}], cfg)
    assert merge_label == "音频/播客"
    assert "音频/播客" in merge_prompt

    assert infer_platform("https://www.xiaoyuzhoufm.com/episode/1") == "xiaoyuzhou"
    assert infer_platform("https://github.com/owner/repo") == "github"
    assert infer_platform("https://www.reddit.com/r/python/comments/1") == "reddit"
    assert infer_platform("https://discuss.huggingface.co/t/abc/1") == "discourse"
    assert infer_platform("https://huggingface.co/papers/2501.00001") == "huggingface"
    assert infer_platform("https://example.com/unknown-page") == "unknown"

    assert _compute_category("xiaoyuzhou", "audio", None) == "小宇宙音频"
    assert _compute_category("netease", "audio", None) == "网易云音乐"
    assert _compute_category("Youtube", "video", None) == "YouTube视频"
    assert _compute_category("github", "article", None) == "GitHub文章"


def test_safe_redirect_handler_ssrf_and_cookie_stripping():
    from core.net import SafeRedirectHandler

    handler = SafeRedirectHandler("a.example.com")
    req = urllib.request.Request(
        "https://a.example.com/start",
        headers={"Cookie": "sid=secret", "Authorization": "Bearer tok", "User-Agent": "ua"},
    )
    with pytest.raises(VideoSummaryError, match="内网"):
        handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1/admin")

    same_host = handler.redirect_request(req, None, 302, "Found", {}, "https://a.example.com/next")
    assert same_host is not None
    assert same_host.get_header("Cookie") == "sid=secret"
    assert same_host.get_header("Authorization") == "Bearer tok"

    cross_host = handler.redirect_request(req, None, 302, "Found", {}, "https://cdn.other.com/file")
    assert cross_host is not None
    assert cross_host.get_header("Cookie") is None
    assert cross_host.get_header("Authorization") is None


def test_fetch_html_page_bounded_decompression_and_corrupt_gzip(monkeypatch):
    # Corrupt gzip payload raises VideoSummaryError instead of raw zlib.error
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeResponse(b"not-valid-gzip", headers={"Content-Encoding": "gzip"}),
    )
    with pytest.raises(VideoSummaryError, match="解压失败"):
        fetch_html_page("https://example.com/bad-gz")

    # Decompressed bomb exceeding max_bytes raises VideoSummaryError even without Content-Encoding
    bomb = gzip.compress(b"A" * 2048)
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeResponse(bomb, headers={}),
    )
    with pytest.raises(VideoSummaryError, match="大小限制"):
        fetch_html_page("https://example.com/bomb", max_bytes=512)


@pytest.mark.parametrize("content_type", ["audio/mpeg", "application/octet-stream", ""])
def test_shared_meta_upgrade_and_media_shortcut(monkeypatch, content_type):
    from platforms.media_helpers import extract_meta_content, fetch_response, upgrade_https

    assert extract_meta_content('<meta property="og:title" content="Hello &amp; World">', "og:title") == "Hello & World"
    assert upgrade_https("//cdn.example.com/a.jpg") == "https://cdn.example.com/a.jpg"
    assert upgrade_https("http://127.0.0.1/bad.jpg", safe_only=True) is None

    # stream_media_shortcut skips reading stream body for audio/video Content-Type
    class _UnreadResp(_FakeResponse):
        def read(self, n: int = -1) -> bytes:
            raise AssertionError("stream should not be read")

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=20: _UnreadResp(
            b"abc",
            headers={"Content-Type": content_type},
            final_url="https://cdn.example.com/ep.mp3",
        ),
    )
    raw, final_url, ctype, _ = fetch_response("https://cdn.example.com/ep.mp3", stream_media_shortcut=True)
    assert raw == b""
    assert final_url == "https://cdn.example.com/ep.mp3"
    assert ctype == content_type
