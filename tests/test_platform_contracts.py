"""Offline adapter contracts. No remote URL, browser, OCR or media process is needed."""

from __future__ import annotations

import json
import re
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import VideoSummaryError
from core.models import SubtitleLine
from core.platform_errors import PlatformError
from platforms import resolver
from platforms.base import ContentInfo, ContentItem
from platforms.collections import COLLECTION_EXTRACTORS
from platforms.extractors import cn_tech_media, gallerydl, podcasts_rss, webpage, ytdlp
from platforms.metadata import PLATFORM_DOMAINS, PLATFORMS, infer_platform, platform_label_for
from platforms.options import is_ocr_enabled
from platforms.quality import assess_quality
from platforms.registry import EXTRACTOR_BY_PLATFORM, REGISTRY, is_dedicated_media_url

URL = "https://example.org/item"
MEDIA = "https://media.example.org/clip.mp4"
IMAGE = "https://media.example.org/page.jpg"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected network or external adapter call")

    monkeypatch.setattr(socket, "getaddrinfo", unexpected)
    monkeypatch.setattr(socket.socket, "connect", unexpected)
    for module in (gallerydl, webpage, ytdlp):
        monkeypatch.setattr(module, "extract", unexpected)


def test_registry_contract_and_registration_order():
    assert [spec.module for spec in REGISTRY if spec.role != "webpage"] == resolver.EXTRACTORS
    assert len({spec.module for spec in REGISTRY}) == len(REGISTRY)
    assert [spec.module for spec in REGISTRY[-3:]] == [gallerydl, ytdlp, webpage]
    assert [spec.module for spec in REGISTRY if spec.supports_collection] == COLLECTION_EXTRACTORS
    assert [spec.module for spec in REGISTRY if spec.supports_playlist] == [ytdlp]
    assert EXTRACTOR_BY_PLATFORM["zhihu"].accepts_raw_cookies
    assert not EXTRACTOR_BY_PLATFORM["douyin"].accepts_raw_cookies
    assert all(callable(spec.module.match) and callable(spec.module.extract) for spec in REGISTRY)
    keys = [key for spec in REGISTRY for key in spec.platforms]
    assert len(set(keys)) == len(keys)
    assert set(keys) == set(PLATFORMS) - {"local", "unknown"}


@pytest.mark.parametrize(("key", "domains"), PLATFORM_DOMAINS)
def test_platform_identity_contract(key, domains):
    assert platform_label_for(key) == PLATFORMS[key].label
    for domain in domains:
        assert infer_platform(f"https://www.{domain.upper()}:443/path", "asr") == key
        assert infer_platform(f"https://{domain}.example.org") == "unknown"
        assert infer_platform(f"https://example.org/?q={domain}") == "unknown"


def test_aliases_and_more_specific_sites():
    assert infer_platform("https://discuss.huggingface.co/t/topic/1") == "discourse"
    assert infer_platform("https://huggingface.co/papers/1") == "huggingface"
    assert infer_platform(None, "asr") == "local"
    assert infer_platform(None, "custom") == "custom"
    assert infer_platform(None) == "unknown"
    assert platform_label_for("Youtube") == "YouTube"
    assert platform_label_for("TwitchClips:foo") == "Twitch"
    assert platform_label_for("Bilibili:Audio") == "B站"
    assert platform_label_for("custom:foo") == "custom:foo"
    assert platform_label_for(None) == "未知"
    assert is_dedicated_media_url("https://music.youtube.com/watch?v=1")
    assert not is_dedicated_media_url("https://www.ted.com/talks/demo")
    assert not is_dedicated_media_url("https://notyoutube.com/watch?v=1")
    for site in cn_tech_media.SITES:
        for domain in site.domains:
            assert infer_platform(f"https://{domain}/") == site.platform


def test_frontend_sample_names_have_registered_backends():
    # The dated anonymous observations are a subset. Check identity only, never
    # use sample success/failure, browser flags or notes as extractor capabilities.
    path = Path(__file__).resolve().parents[1] / "frontend/src/lib/platforms.js"
    js = path.read_text(encoding="utf-8")
    rows = js.split("export const platforms = ", 1)[1].split(".map(", 1)[0]
    samples = json.loads(re.sub(r",\s*\]$", "]", rows.strip()))
    names = [row[0] for row in samples]
    assert names and len(names) == len(set(names))
    labels = {site.label: key for key, site in PLATFORMS.items()}
    aliases = {
        "微信公众号": "weixin", "B 站": "bilibili", "今日头条": "toutiao",
        "SegmentFault": "segmentfault", "澎湃新闻": "thepaper", "网易云音乐": "netease",
        "X / Twitter": "twitter", "GitHub Gist": "github", "DEV Community": "devto",
        "Wikipedia": "wikipedia", "Stack Exchange": "stackoverflow",
        "Hugging Face Papers": "huggingface", "RSS / Atom": "rss", "普通网页": "webpage",
        "Apple Podcasts": "apple_podcasts", "直链视频": "ytdlp", "百度贴吧": "tieba",
    }
    missing = [name for name in names if aliases.get(name, labels.get(name)) not in EXTRACTOR_BY_PLATFORM]
    assert not missing, f"Unmapped frontend samples: {missing}"


@pytest.mark.parametrize("has_audio", [False, True])
def test_rss_sample_distinguishes_short_text_from_show_notes(monkeypatch, has_audio):
    enclosure = '<enclosure url="/episode.mp3" type="audio/mpeg"/>' if has_audio else ""
    xml = (
        '<rss version="2.0"><channel><title>节目</title><item><title>快讯</title>'
        f'<description>好</description>{enclosure}</item></channel></rss>'
    ).encode()
    monkeypatch.setattr(
        podcasts_rss, "fetch_response", lambda url, **kwargs: (xml, url, "application/rss+xml", {})
    )
    item = resolver.extract_raw("https://example.org/feed.xml")
    assert item.platform == "rss" and item.requires_asr is has_audio
    if has_audio:
        assert item.media_url == "https://example.org/episode.mp3"
        assert not item.transcript and assess_quality(item).status == "needs_asr"
    else:
        assert item.transcript[0].text == "好" and assess_quality(item).status == "text"


def _item(kind="article", *, metadata=None, **kwargs):
    info = ContentInfo(
        title="Preview / 需要登录", description="简介", pic=IMAGE, duration=12,
        content_type=kind, metadata=metadata or {},
    )
    return ContentItem("custom", info, URL, **kwargs)


@pytest.mark.parametrize(
    ("item", "status"),
    [
        (_item("post", transcript=[SubtitleLine(0, 0, "好")]), "text"),
        (_item(blocks=[{"type": "text", "text": "登录后可读这样的提示很常见。"}]), "text"),
        (_item(blocks=[{"type": "code", "text": "x"}]), "text"),
        (_item("note", images=[IMAGE]), "images"),
        (_item("note", blocks=[{"type": "image", "src": IMAGE}]), "images"),
        (_item("audio", blocks=[{"type": "text", "text": "节目说明"}], media_url=MEDIA), "needs_asr"),
        (_item("video", transcript=[SubtitleLine(0, 0, " ")], media_url=URL), "needs_asr"),
        (_item("video", transcript=[SubtitleLine(0, 1, "字")], media_url=URL), "text"),
        (_item("video", requires_asr=True), "unknown"),
        (_item("video", metadata={"preview_only": False}), "unknown"),
        (_item(media_url=URL, blocks=[{"type": "heading", "text": "标题"}]), "unknown"),
        (_item(metadata={"restricted": "false"}, images=[" "], transcript=[]), "unknown"),
    ],
)
def test_injected_adapter_quality(monkeypatch, item, status):
    calls = []

    def extract(url, raw_cookies=None):
        calls.append((url, raw_cookies, is_ocr_enabled()))
        return item

    adapter = SimpleNamespace(match=lambda url: True, extract=extract)
    monkeypatch.setattr(resolver, "EXTRACTORS", [adapter])
    before = item.requires_asr
    quality = assess_quality(item)
    assert quality.status == status and quality.error_code is None
    assert item.requires_asr == before
    assert resolver.extract_raw(URL, raw_cookies="demo") is item
    assert calls == [(URL, "demo", False)]
    assert item.requires_asr == (before or status == "needs_asr")


@pytest.mark.parametrize(
    ("metadata", "status", "code"),
    [
        ({"preview_only": True}, "preview_only", "preview_only"),
        ({"is_preview": True}, "preview_only", "preview_only"),
        ({"description_only": True}, "empty", "empty_content"),
        ({"restricted": True}, "restricted", "access_denied"),
        ({"verification_required": True}, "restricted", "verification_required"),
        ({"error_code": "login_required"}, "restricted", "login_required"),
        ({"session_required": True}, "restricted", "session_required"),
        ({"error_code": "rate_limited"}, "restricted", "rate_limited"),
    ],
)
def test_explicit_refusal_precedes_text_and_media(monkeypatch, metadata, status, code):
    item = _item("audio", metadata=metadata, transcript=[SubtitleLine(0, 0, "正文" * 300)], media_url=MEDIA)
    quality = assess_quality(item)
    assert (quality.status, quality.error_code) == (status, code)
    adapter = SimpleNamespace(match=lambda url: True, extract=lambda url: item)
    monkeypatch.setattr(resolver, "EXTRACTORS", [adapter])
    with pytest.raises(PlatformError) as caught:
        resolver.resolve_content(URL)
    assert caught.value.code == code


@pytest.mark.parametrize("media_first", [True, False])
@pytest.mark.parametrize("refusal_first", [True, False])
@pytest.mark.parametrize("code", [
    "preview_only", "verification_required", "login_required", "session_required", "access_denied", "rate_limited",
])
def test_general_fallback_preserves_typed_refusals(monkeypatch, media_first, refusal_first, code):
    monkeypatch.setattr(resolver, "EXTRACTORS", [ytdlp])
    monkeypatch.setattr(ytdlp, "has_specific_extractor", lambda url: media_first)
    first, second = (ytdlp, webpage) if media_first else (webpage, ytdlp)
    refusal = PlatformError(code)

    def refuse(url):
        raise refusal

    def miss(url):
        raise VideoSummaryError("no matching content")

    if refusal_first:
        monkeypatch.setattr(first, "extract", refuse)
    else:
        monkeypatch.setattr(first, "extract", miss)
        monkeypatch.setattr(second, "extract", refuse)
    with pytest.raises(PlatformError) as caught:
        resolver.extract_raw(URL)
    assert caught.value is refusal
