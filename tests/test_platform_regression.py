"""Offline platform regressions. Public spot checks are disabled by default.

Opt in with VIDSIGHT_LIVE_PLATFORM_SMOKE=1, then run
python -m pytest -q tests/test_platform_regression.py -k live_public
Append 'and threads' to the -k expression to select just the Threads sample.
"""

from __future__ import annotations

import json
import os
import socket
from urllib.error import HTTPError

import pytest

from core import VideoSummaryError
from core.platform_errors import PlatformError, classify_platform_error
from platforms import cookies, extract_raw
from platforms.browser_html import close_browser_pool
from platforms.collections import resolve_collection
from platforms.extractors import cn_tech_media, fediverse, instagram, ytdlp, zhihu


@pytest.fixture(autouse=True)
def offline_by_default(monkeypatch, request):
    if "live_public" in request.fixturenames and os.getenv("VIDSIGHT_LIVE_PLATFORM_SMOKE") == "1":
        return

    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected network or browser call during offline regression")

    monkeypatch.setattr(socket, "getaddrinfo", unexpected)
    monkeypatch.setattr(socket.socket, "connect", unexpected)
    for module in (fediverse, instagram, cn_tech_media):
        monkeypatch.setattr(module, "fetch_public_browser_html", unexpected)
    monkeypatch.setattr(ytdlp, "extract", unexpected)


def _script(data):
    return f'<script type="application/json" data-sjs>{json.dumps(data)}</script>'


@pytest.mark.parametrize("split_scripts", [True, False])
@pytest.mark.parametrize("via_browser", [True, False])
def test_threads_exact_match_wins_across_nested_posts_and_scripts(
    monkeypatch, split_scripts, via_browser
):
    url = "https://www.threads.net/@author/post/Ab_c-1"
    decoys = [
        {"post": {"caption": {"text": "unidentified reply"}}},
        {"user": {"username": "other"}, "caption": {"text": "recommendation"}},
        {"code": "AB_C-1", "user": {}, "caption": {"text": "case mismatch"}},
    ]
    target = {
        "thread_items": [
            {
                "post": {
                    "code": "Ab_c-1",
                    "user": {"username": "author"},
                    "caption": {"text": "original"},
                    "image_versions2": {"candidates": [{"url": "https://cdn.example/photo.jpg"}]},
                }
            }
        ]
    }
    html = _script(decoys) + _script(target) if split_scripts else _script([decoys, target])
    if via_browser:
        monkeypatch.setattr(fediverse, "_fetch_text_safe", lambda u: ("<title>Threads</title>", u))
        monkeypatch.setattr(fediverse, "fetch_public_browser_html", lambda u, **kw: (html, u))
    else:
        monkeypatch.setattr(fediverse, "_fetch_text_safe", lambda u: (html, u))
    item = extract_raw(url)
    assert item.platform == "threads" and item.info.external_id == "Ab_c-1"
    assert item.info.author == "author" and item.transcript[0].text == "original"
    assert item.images == ["https://cdn.example/photo.jpg"]


def test_threads_only_uses_unambiguous_legacy_fallback():
    legacy = {"caption": {"text": "untagged"}}
    assert fediverse._extract_threads_json(_script({"post": legacy}), "X") == legacy
    wrong = {"code": "Y", "user": {}, "caption": {"text": "other"}}
    for candidate in ({"post": legacy}, wrong):
        html = _script({"post": legacy}) + _script(candidate)
        assert fediverse._extract_threads_json(html, "X") is None
    assert fediverse._extract_threads_json(_script(wrong), "X") is None


@pytest.mark.parametrize("container", ["replies", "recommendations", "thread_items"])
def test_threads_lone_nested_post_needs_exact_code(container):
    post = {"user": {"username": "author"}, "caption": {"text": "reply"}}
    data = {container: [{"post": post}]}
    assert fediverse._extract_threads_json(_script(data), "X") is None
    post["code"] = "X"
    assert fediverse._extract_threads_json(_script(data), "X") == post


@pytest.mark.parametrize(
    "extra", [{"user": {"username": "other"}}, {"is_reply": True}, {"text_post_app_info": {"reply_to_id": "1"}}]
)
def test_threads_conflicting_legacy_post_does_not_mask_browser_target(monkeypatch, extra):
    url = "https://www.threads.net/@author/post/TARGET"
    html = _script({"post": {"caption": {"text": "reply"}, **extra}})
    target = _script({"post": {"code": "TARGET", "caption": {"text": "original"}}})
    monkeypatch.setattr(fediverse, "_fetch_text_safe", lambda u: (html, u))
    monkeypatch.setattr(fediverse, "fetch_public_browser_html", lambda u, **kw: (target, u))
    assert extract_raw(url).transcript[0].text == "original"


def test_threads_rejects_wrong_post_redirect_and_only_uses_target(monkeypatch):
    url = "https://www.threads.net/t/TARGET"
    html = '<meta property="og:description" content="other post">'
    monkeypatch.setattr(
        fediverse, "_fetch_text_safe", lambda u: (html, "https://threads.com/t/OTHER")
    )
    target = _script({"post": {"code": "TARGET", "caption": {"text": "correct"}}})
    monkeypatch.setattr(fediverse, "fetch_public_browser_html", lambda u, **kw: (target, u))
    assert extract_raw(url).transcript[0].text == "correct"


def test_instagram_mismatched_logged_out_post_is_not_public_content(monkeypatch):
    def unavailable(*args, **kwargs):
        raise VideoSummaryError("empty embed")

    monkeypatch.setattr(instagram, "_fetch_embed_html", unavailable)
    html = _script(
        {
            "xig_polaris_media": {
                "if_not_gated_logged_out": {
                    "code": "OTHER",
                    "caption": {"text": "unrelated"},
                }
            }
        }
    )
    monkeypatch.setattr(instagram, "fetch_public_browser_html", lambda u, **kw: (html, u))
    with pytest.raises(PlatformError) as caught:
        extract_raw("https://www.instagram.com/p/TARGET/")
    assert caught.value.code == "empty_content"


def test_toutiao_reports_actual_browser_dependency_error(monkeypatch):
    def missing(*args, **kwargs):
        raise PlatformError("dependency_missing", "Chromium 未安装")

    monkeypatch.setattr(cn_tech_media, "_http_fetch", lambda u, **kw: ("<body></body>", u))
    monkeypatch.setattr(cn_tech_media, "fetch_public_browser_html", missing)
    with pytest.raises(PlatformError, match="Chromium 未安装") as caught:
        extract_raw("https://www.toutiao.com/article/12345678/")
    assert caught.value.code == "dependency_missing"


@pytest.mark.parametrize(
    ("diagnostic", "code"),
    [
        ("无效的 URL 地址", "invalid_url"),
        ("禁止访问本地或私有内网地址", "unsafe_url"),
        ("yt-dlp Unsupported URL", "unsupported_url"),
        ("抓取知乎页面失败: HTTP 403。当前请求触发了知乎安全验证。", "verification_required"),
        ("请求失败: HTTP 403 https://example.org/captcha?timeout=5", "access_denied"),
        ("Sign in to confirm you're not a bot", "verification_required"),
        ("链接失效或需要登录", "login_required"),
        ("HTTP Error 429: Too Many Requests", "rate_limited"),
        ("HTTP 404", "not_found"),
        ("HTTP 503", "network_error"),
        ("请求失败: timed out", "timeout"),
        ("浏览器收到的 HTML 响应超过体积限制。", "response_too_large"),
        ("浏览器回退需要 Playwright", "dependency_missing"),
        ("未能从 Threads 页面提取公开内容: Unsupported URL", "empty_content"),
        ("未知解析异常", "extraction_failed"),
    ],
)
def test_legacy_diagnostics_map_to_public_codes_without_leaking_input(diagnostic, code):
    original = VideoSummaryError(f"{diagnostic} https://example.org/?token=SECRET Cookie: SECRET")
    err = classify_platform_error(original)
    assert isinstance(err, VideoSummaryError) and str(err) == str(original)
    assert err.code == err.error_code == code
    assert "SECRET" not in err.hint and "example.org" not in err.hint
    assert classify_platform_error(str(original)).hint == err.hint
    assert classify_platform_error(err) is err


def test_resolver_and_collection_classify_failures_without_masking_bugs(monkeypatch):
    with pytest.raises(PlatformError) as caught:
        extract_raw("file:///foo")
    assert caught.value.code == "invalid_url"

    def fail(*args, **kwargs):
        raise HTTPError("https://example.org", 429, "", {}, None)

    monkeypatch.setattr(zhihu, "extract_collection", fail)
    with pytest.raises(PlatformError) as caught:
        resolve_collection("https://www.zhihu.com/collection/123")
    assert caught.value.code == "rate_limited" and isinstance(caught.value.__cause__, HTTPError)

    def bug(*args, **kwargs):
        raise TypeError("programmer error")

    monkeypatch.setattr(zhihu, "extract", bug)
    with pytest.raises(TypeError, match="programmer error"):
        extract_raw("https://www.zhihu.com/question/123/answer/456")


@pytest.fixture
def live_public(monkeypatch):
    if os.getenv("VIDSIGHT_LIVE_PLATFORM_SMOKE") != "1":
        pytest.skip("public network opt-in only")
    monkeypatch.setattr(cookies, "_RUNTIME", {})
    for name in os.environ.copy():
        if name == "VIDSIGHT_ALLOW_PRIVATE_NETWORK" or (
            name.startswith("VIDSIGHT_") and name.endswith("_COOKIE_FILE")
        ):
            monkeypatch.delenv(name)
    # Keep external yt-dlp config (e.g. cookies-from-browser) out of this check.
    command = ytdlp.build_ytdlp_metadata_command

    def anonymous_command(*args, **kwargs):
        cmd = command(*args, **kwargs)
        cmd.insert(cmd.index("--"), "--ignore-config")
        return cmd

    monkeypatch.setattr(ytdlp, "build_ytdlp_metadata_command", anonymous_command)
    try:
        yield
    finally:
        close_browser_pool()


# Public examples from the smoke notes. No user URLs, login state, OCR or media downloads.
@pytest.mark.parametrize(
    ("platform", "url", "external_id", "want_image"),
    [
        (
            "threads",
            "https://www.threads.net/@quiverquantitative/post/CzcB-Gsgqow",
            "CzcB-Gsgqow",
            True,
        ),
        ("instagram", "https://www.instagram.com/p/BsOGulcndj-/", "BsOGulcndj-", True),
        (
            "toutiao",
            "https://www.toutiao.com/article/7476020957476438582/",
            "7476020957476438582",
            False,
        ),
        ("hackernews", "https://news.ycombinator.com/item?id=8863", "8863", False),
    ],
    ids=["threads", "instagram", "toutiao", "hackernews"],
)
def test_live_public_sample(live_public, platform, url, external_id, want_image):
    try:
        item = extract_raw(url)
    except PlatformError as exc:
        pytest.fail(f"{platform}: {exc.code} — {exc.hint}", pytrace=False)
    assert item.platform == platform and item.info.external_id == external_id
    assert any(len((block.get("text") or "").strip()) >= 20 for block in item.blocks or [])
    if want_image:
        assert item.images and item.images[0].startswith("https://")
