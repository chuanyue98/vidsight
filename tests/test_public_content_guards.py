"""Offline regressions for anonymous extraction and upstream diagnostics."""

import json
import socket
from ssl import SSLEOFError
from types import SimpleNamespace

import pytest

from core import VideoSummaryError
from core.platform_errors import PlatformError, classify_platform_error, platform_error_scope
from platforms import extract_raw
from platforms.extractors import cn_tech_media, gallerydl, webpage

KR_URL = "https://36kr.com/p/12345678"
# Reconstruct the reported 56-character notice without depending on an exact suffix.
NOTICE = (
    "火山引擎 正在进行安全检测，请稍候…… "
    "为了保障您的正常访问，请您耐心等待片刻，检测通过后将自动跳转到原始页面。"
)
PIXIV_URL = "https://www.pixiv.net/artworks/123456"
LOGO = "https://s.pximg.net/www/images/pixiv_logo20250128.png"
ART = "https://i.pximg.net/img-original/img/2026/01/01/00/00/00/123456_p0.png"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected network, browser or OCR call")

    monkeypatch.setattr(socket, "getaddrinfo", unexpected)
    monkeypatch.setattr(socket.socket, "connect", unexpected)
    monkeypatch.setattr(cn_tech_media, "fetch_public_browser_html", unexpected)
    monkeypatch.setattr(webpage, "maybe_ocr_images", unexpected)


@pytest.mark.parametrize("source", ["selector", "state", "trafilatura", "empty"])
def test_36kr_rejects_verification_instead_of_storing_it(monkeypatch, source):
    assert len(NOTICE) == 56
    html = f"<body><div>{NOTICE}</div></body>"
    extracted = ""
    if source == "selector":
        html = f'<article>{NOTICE}<img src="/icon.png"></article>'
    elif source == "state":
        state = {"article": {"widgetContent": f"<p>{NOTICE}</p>"}}
        html = f"<script>window.initialState = {json.dumps(state)};</script>"
    elif source == "trafilatura":
        html, extracted = "<body></body>", f"<p>{NOTICE}</p>"
    monkeypatch.setattr(cn_tech_media, "_http_fetch", lambda u, **kw: (html, u))
    monkeypatch.setattr(webpage, "_extract_with_trafilatura", lambda *args: extracted)
    with pytest.raises(PlatformError) as caught:
        extract_raw(KR_URL)
    assert caught.value.code == "verification_required"


@pytest.mark.parametrize("use_generic", [False, True])
@pytest.mark.parametrize("brand_tag", ["title", "header"])
def test_notice_split_across_elements(monkeypatch, use_generic, brand_tag):
    text = NOTICE.removeprefix("火山引擎 ")
    brand = (
        "<title>火山引擎</title><body>"
        if brand_tag == "title"
        else "<body><header>火山引擎</header>"
    )
    html = f'{brand}<article>{text}</article><video src="/test.mp4"></video></body>'
    monkeypatch.setattr(webpage, "_extract_with_trafilatura", lambda *args: "")
    monkeypatch.setattr(
        webpage, "fetch_response", lambda u, **kw: (html.encode(), u, "text/html", {})
    )
    monkeypatch.setattr(cn_tech_media, "_http_fetch", lambda u, **kw: (html, u))
    with pytest.raises(PlatformError) as caught:
        (webpage if use_generic else cn_tech_media).extract(KR_URL)
    assert caught.value.code == "verification_required"


@pytest.mark.parametrize(
    "text",
    [
        "公司今日宣布完成融资。",
        "火山引擎正在进行安全检测技术的升级，预计明天发布新版。",
        "火山引擎正在进行安全检测，预计下午恢复服务。",
        "36氪获悉，多位用户反映页面出现“火山引擎 正在进行安全检测…”的提示。",
    ],
)
def test_short_news_is_still_public_content(monkeypatch, text):
    html = f"<title>快讯</title><body><article><p>{text}</p></article></body>"
    monkeypatch.setattr(cn_tech_media, "_http_fetch", lambda u, **kw: (html, u))
    monkeypatch.setattr(
        webpage, "fetch_response", lambda u, **kw: (html.encode(), u, "text/html", {})
    )
    monkeypatch.setattr(webpage, "_extract_with_trafilatura", lambda *args: "")
    assert extract_raw(KR_URL).transcript[0].text == text
    assert webpage.extract(KR_URL).transcript[0].text == text


@pytest.mark.parametrize("img", [LOGO, LOGO + "?v=1", "/www/images/icon.png", ""])
def test_gallery_description_is_available_but_not_a_complete_result(monkeypatch, img):
    html = '<meta property="og:description" content="Artwork description">'
    if img:
        html += f'<meta property="og:image" content="{img}">'
    monkeypatch.setattr(gallerydl, "_find_extractor", lambda u: SimpleNamespace(category="pixiv"))
    monkeypatch.setattr(gallerydl, "_run_gallery_dl_job", lambda u: ([], []))
    monkeypatch.setattr(gallerydl, "fetch_html_page", lambda u: (html, u))
    item = gallerydl._fallback_from_webpage_metadata(PIXIV_URL, "pixiv")
    assert not item.images and not item.info.pic
    assert item.info.metadata["description_only"] and item.info.metadata["image_count"] == 0
    assert item.transcript[0].text == "Artwork description"
    assert not any(block["type"] == "image" for block in item.blocks)
    with pytest.raises(PlatformError, match="仅有说明") as caught:
        extract_raw(PIXIV_URL)
    assert caught.value.code == "empty_content"


@pytest.mark.parametrize("from_job", [True, False])
def test_pixiv_preserves_artwork_after_logo(monkeypatch, from_job):
    images = [LOGO, ART] if from_job else [LOGO]
    html = f'<meta property="og:image" content="{LOGO}"><meta name="twitter:image" content="{ART}">'
    monkeypatch.setattr(gallerydl, "_find_extractor", lambda u: SimpleNamespace(category="pixiv"))
    monkeypatch.setattr(gallerydl, "_run_gallery_dl_job", lambda u: (images, []))
    if not from_job:
        monkeypatch.setattr(gallerydl, "fetch_html_page", lambda u: (html, u))
    monkeypatch.setattr(webpage, "maybe_ocr_images", lambda imgs, **kw: "")
    item = extract_raw(PIXIV_URL)
    assert item.images == [ART] and item.info.pic == ART
    assert item.info.metadata["image_count"] == 1
    assert item.blocks == [{"type": "image", "src": ART}]


@pytest.mark.parametrize(
    ("message", "code", "hint"),
    [
        ("[vimeo] The web client only works when logged-in", "login_required", "登录"),
        (
            "[IXiGua] Cookies (not necessarily logged in) are needed",
            "session_required",
            "会话 Cookie",
        ),
        ("[youku] TLS EOF", "network_error", "中断"),
        (
            "[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol",
            "network_error",
            "中断",
        ),
        ("Unexpected EOF while parsing JSON", "extraction_failed", "解析失败"),
        ("HTTP 403 https://example.org/TLS-EOF", "access_denied", "拒绝"),
    ],
)
def test_upstream_diagnostics(message, code, hint):
    diagnostic = f"{message} https://example.org/?token=SECRET"
    error = classify_platform_error(VideoSummaryError(diagnostic))
    assert error.code == code and hint in error.hint
    assert "SECRET" not in error.hint and str(error) == diagnostic


def test_typed_ssl_eof_is_normalized_at_the_public_boundary():
    with pytest.raises(PlatformError) as caught, platform_error_scope():
        raise SSLEOFError(8, "connection closed")
    assert caught.value.code == "network_error"
