from __future__ import annotations

import hashlib
import http.cookiejar
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from core import USER_AGENT, SubtitleLine, VideoSummaryError, clean_text, fetch_text, is_douyin_url
from core.net import check_url_safety, url_has_domain

from .. import signing
from ..base import ContentInfo, ContentItem
from ..cookies import cookie_header
from ..htmlblocks import blocks_to_text, images_from_blocks
from . import extract_script_json

# Douyin gates content by client. A current mobile Safari UA gets the full
# aweme detail; an old/desktop one is served a filtered shell (empty item_list).
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1"
)
DETAIL_API = "https://www.douyin.com/aweme/v1/web/aweme/detail/"
SHARE_PAGE = "https://www.iesdouyin.com/share/video/{aweme_id}/"
# Any iesdouyin page Set-Cookie's a fresh anonymous `ttwid` device token; the
# root is used because it needs no valid aweme id (see bootstrap_ttwid).
TTWID_BOOTSTRAP_URL = "https://www.iesdouyin.com/"


def match(url: str) -> bool:
    return is_douyin_url(url)


def extract(url: str) -> ContentItem:
    aweme_id, page_url = resolve_aweme(url)
    detail = fetch_detail(aweme_id)

    title = clean_text(detail.get("desc") or "") or "抖音内容"
    author_data = detail.get("author") or {}
    author = author_data.get("nickname")
    avatar = author_avatar_url(author_data)
    description = clean_text(detail.get("desc") or "") or None

    base_info = dict(
        title=title,
        external_id=aweme_id,
        author=author,
        owner=author,
        owner_pic=avatar,
        description=description,
        embed_url=page_url,
        metadata={"aweme_id": aweme_id},
    )

    # Order matters: a long-article post still carries a placeholder `video`
    # block (its header clip), so detect the article and the image album before
    # falling back to the timed-video path.
    article = article_markdown(detail)
    if article:
        return build_article(detail, base_info, page_url, article)

    images = image_album_urls(detail.get("images"))
    if images:
        return build_image_album(detail, base_info, page_url, images)

    return build_video(detail, base_info, page_url)


def build_video(detail: dict, base_info: dict, page_url: str) -> ContentItem:
    video = detail.get("video") or {}
    play_url = pick_play_url(((video.get("play_addr") or {}).get("url_list")) or [])
    aweme_id = base_info.get("external_id")
    if aweme_id and play_url:
        _cache_play_url(str(aweme_id), play_url, time.time())

    duration_ms = video.get("duration") or 0
    info = ContentInfo(
        content_type="video",
        pic=first_cover(video),
        duration=duration_ms // 1000 if duration_ms > 0 else None,
        **base_info,
    )
    return ContentItem(
        platform="douyin",
        info=info,
        source_url=page_url,
        media_url=play_url,
        embed_url=play_url,
        requires_asr=True,
    )


def build_article(detail: dict, base_info: dict, page_url: str, markdown: str) -> ContentItem:
    blocks = article_blocks(markdown)
    content_text = blocks_to_text(blocks) or clean_text(markdown)
    text = f"{base_info['title']}\n\n{content_text}" if base_info["title"] else content_text
    info = ContentInfo(
        content_type="article",
        pic=first_cover(detail.get("video") or {}),
        **base_info,
    )
    return ContentItem(
        platform="douyin",
        info=info,
        source_url=page_url,
        media_url=page_url,
        embed_url=page_url,
        images=images_from_blocks(blocks) or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=text)],
        transcript_source="text",
        requires_asr=False,
    )


def build_image_album(detail: dict, base_info: dict, page_url: str, images: list[str]) -> ContentItem:
    desc_clean = base_info.get("description") or ""
    raw_desc = detail.get("desc") or desc_clean
    blocks: list[dict] = [{"type": "image", "src": src} for src in images]
    for para in raw_desc.split("\n"):
        cleaned_para = clean_text(para)
        if cleaned_para:
            blocks.append({"type": "text", "text": cleaned_para})

    transcript = None
    if desc_clean:
        title = base_info.get("title") or ""
        if title and title != desc_clean:
            text = f"{title}\n\n{desc_clean}"
        else:
            text = desc_clean
        transcript = [SubtitleLine(start=0, end=0, text=text)]

    info = ContentInfo(content_type="note", pic=images[0], **base_info)
    return ContentItem(
        platform="douyin",
        info=info,
        source_url=page_url,
        media_url=page_url,
        embed_url=page_url,
        images=images,
        blocks=blocks or None,
        transcript=transcript,
        transcript_source="text" if transcript else None,
        requires_asr=False,
    )


# Douyin ships several CDN mirrors per play_addr and their order varies between
# responses. They are not equally permissive: v26-web.douyinvod.com (observed
# 2026-08-15) needs a douyin.com Referer and 403s without one, while its
# siblings serve the same file to anyone. The downloader does send that Referer
# (see net.ytdlp_request_args), but the browser player can't — it sends this
# app's own origin — so prefer a mirror that answers with no Referer at all.
_PLAY_PROBE_TIMEOUT = 8


def pick_play_url(url_list: list[str]) -> str:
    """Return the first play URL that answers unconditionally, from the mirrors."""
    candidates = [url.replace("http://", "https://", 1) for url in url_list if url]
    if not candidates:
        raise VideoSummaryError("未能获取抖音视频播放地址。")
    for url in candidates:
        if play_url_reachable(url):
            return url
    # Every mirror refused (offline, or Douyin rejecting the whole set). Return
    # the first so the downloader surfaces the real transport error instead of
    # a probe-flavoured one.
    return candidates[0]


def play_url_reachable(url: str) -> bool:
    # Ask for two bytes: enough to see the CDN's verdict without pulling video.
    # Deliberately Referer-less — that is the strict condition a mirror must
    # pass to also be playable from the browser.
    request = urllib.request.Request(
        url,
        headers={"User-Agent": MOBILE_UA, "Range": "bytes=0-1"},
    )
    try:
        with urllib.request.urlopen(request, timeout=_PLAY_PROBE_TIMEOUT) as response:
            return response.status < 400
    except (urllib.error.URLError, OSError):
        return False


def resolve_aweme(url: str) -> tuple[str, str]:
    """Return ``(aweme_id, canonical_page_url)`` for any Douyin link form."""
    target = url
    if url_has_domain(url, "v.douyin.com"):
        target = follow_short_link(url)

    match_obj = re.search(r"/(?:video|note|slides)/(\d+)", target) or re.search(
        r"(?:^|[?&])(?:modal_id|aweme_id|item_ids?)=(\d+)", target
    )
    if match_obj:
        aweme_id = match_obj.group(1)
        return aweme_id, f"https://www.douyin.com/video/{aweme_id}"

    # A user homepage URL has no single aweme to resolve — tell the user the
    # playlist/collection flow is the way to import it, instead of a cryptic
    # "no ID" error from the single-video path.
    if _USER_URL_RE.search(urllib.parse.urlparse(target).path):
        raise VideoSummaryError(
            "这是抖音用户主页链接，请使用首页「播放列表/收藏夹」模式导入视频列表。"
        )
    raise VideoSummaryError("未能从抖音链接中解析作品 ID。")


# Douyin's signed play URLs expire within minutes, so the address stored at
# analysis time is often dead by the time the user hits play. Re-resolve a
# fresh one on demand and cache it briefly to avoid hammering the API.
_PLAY_URL_CACHE: dict[str, tuple[float, str]] = {}
_PLAY_URL_TTL = 300
_PLAY_URL_MAX = 100
_PLAY_URL_LOCK = threading.Lock()


def _cache_play_url(aweme_id: str, play_url: str, now: float) -> None:
    with _PLAY_URL_LOCK:
        # Evict oldest entries when at capacity (amortized O(1) since we pop one per insert)
        if len(_PLAY_URL_CACHE) >= _PLAY_URL_MAX:
            oldest = min(_PLAY_URL_CACHE, key=lambda k: _PLAY_URL_CACHE[k][0])
            del _PLAY_URL_CACHE[oldest]
        _PLAY_URL_CACHE[aweme_id] = (now, play_url)


def fresh_play_url(aweme_id: str, now: float | None = None) -> str:
    """Return a current, playable ``play_addr`` URL for an aweme."""
    now = time.time() if now is None else now
    with _PLAY_URL_LOCK:
        cached = _PLAY_URL_CACHE.get(aweme_id)
        if cached and now - cached[0] < _PLAY_URL_TTL:
            return cached[1]
    detail = fetch_detail(aweme_id)
    video = detail.get("video") or {}
    play_url = pick_play_url((video.get("play_addr") or {}).get("url_list") or [])
    _cache_play_url(aweme_id, play_url, now)
    return play_url


def follow_short_link(url: str) -> str:
    """Follow ``v.douyin.com`` short link redirects without fetching the final
    target page (which 404s for unauthenticated clients)."""
    opener = urllib.request.build_opener(_NoRedirect)
    current = url
    for hop in range(3):
        check_url_safety(current)
        request = urllib.request.Request(current, headers={"User-Agent": MOBILE_UA})
        try:
            with opener.open(request, timeout=15):
                if hop == 0:
                    raise VideoSummaryError("抖音短链解析失败: 未发生重定向")
                return current
        except _RedirectError as exc:
            next_url = urllib.parse.urljoin(current, exc.url)
            check_url_safety(next_url)
            current = next_url
            if not url_has_domain(current, "v.douyin.com"):
                return current
        except urllib.error.HTTPError as exc:
            raise VideoSummaryError(f"抖音短链解析失败: HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise VideoSummaryError(f"抖音短链解析失败: {exc.reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise VideoSummaryError(f"抖音短链解析失败: {exc}") from exc
    return current


def fetch_detail(aweme_id: str) -> dict:
    """Try the cheap plain-HTTP paths first, then the headless browser.

    Since 2026-09 the detail API sits behind Douyin's ArgusSecurityPlugin and
    403s every client that can't produce a browser-grade fingerprint
    (uifid/verifyFp/a_bogus/x-tt-argus), and the share page has been an empty
    shell since 2026-08 — so in practice the browser path carries extraction.
    The HTTP paths stay first because they cost one request each and come
    back to life whenever Douyin loosens either gate.
    """
    try:
        return fetch_detail_from_api(aweme_id)
    except VideoSummaryError as api_error:
        try:
            return fetch_detail_from_share_page(aweme_id)
        except VideoSummaryError as share_error:
            if not _playwright_available():
                raise VideoSummaryError(
                    f"{api_error}（分享页回退也失败: {share_error}）\n"
                    f"抖音现在需要无头浏览器才能提取，请先安装：{_PLAYWRIGHT_INSTALL_HINT}"
                ) from share_error
            try:
                return fetch_detail_from_browser(aweme_id)
            except VideoSummaryError as browser_error:
                raise VideoSummaryError(
                    f"{api_error}（分享页回退也失败: {share_error}；无头浏览器也失败: {browser_error}）"
                ) from browser_error


def fetch_detail_from_api(aweme_id: str) -> dict:
    # signing.sign is a no-op until Douyin's API needs a_bogus and a signer is
    # registered; the seam keeps that future change to one place.
    query = signing.sign(
        "douyin",
        {"aweme_id": aweme_id, "device_platform": "webapp", "aid": "6383"},
        DETAIL_API,
    )
    url = f"{DETAIL_API}?{urllib.parse.urlencode(query)}"

    # The API answers cookie-less clients with an empty body. A logged-in
    # cookie is *not* required — an anonymous `ttwid` is enough — so fall back
    # to bootstrapping one when the user hasn't configured any cookies. A
    # stale ttwid also yields an empty body, hence the one forced refresh.
    cookies = cookie_header("douyin")
    raw = _request_detail(url, cookies or bootstrap_ttwid())
    if not raw.strip() and not cookies:
        raw = _request_detail(url, bootstrap_ttwid(force=True))
    if not raw.strip():
        raise VideoSummaryError(
            "抖音详情接口返回空响应（设备令牌被拒绝，可在设置中填入抖音 Cookie 重试）。"
        )

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError("抖音详情接口返回的不是有效 JSON。") from exc

    if not isinstance(payload, dict):
        raise VideoSummaryError("抖音详情接口返回的不是有效对象。")
    detail = payload.get("aweme_detail")
    if not isinstance(detail, dict):
        raise VideoSummaryError("抖音详情接口未返回作品信息（可能已被删除或需要登录）。")
    return detail


def _request_detail(url: str, cookies: str) -> str:
    headers = {"User-Agent": MOBILE_UA}
    if cookies:
        headers["Cookie"] = cookies
    return fetch_text(url, referer="https://www.douyin.com/", headers=headers)


# An anonymous ttwid stays valid for a long time, so one bootstrap serves many
# extractions; it is only re-fetched on TTL expiry or an explicit refresh.
_TTWID_TTL = 3600
_TTWID_CACHE: tuple[float, str] | None = None
_TTWID_LOCK = threading.Lock()


def bootstrap_ttwid(force: bool = False, now: float | None = None) -> str:
    """Return a ``ttwid=...`` cookie header obtained anonymously, or "".

    Douyin hands every visitor a `ttwid` device token via Set-Cookie, and the
    web detail API accepts it in place of a login session. Failure returns ""
    so the caller still attempts the request (and reports the real API error)
    rather than masking it with a bootstrap error.
    """
    global _TTWID_CACHE
    now = time.time() if now is None else now
    with _TTWID_LOCK:
        cached = _TTWID_CACHE
        if not force and cached and now - cached[0] < _TTWID_TTL:
            return cached[1]

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    request = urllib.request.Request(TTWID_BOOTSTRAP_URL, headers={"User-Agent": MOBILE_UA})
    try:
        with opener.open(request, timeout=15) as response:
            response.read(1024)
    except (urllib.error.URLError, OSError):
        return ""

    header = "; ".join(f"{c.name}={c.value}" for c in jar if c.name == "ttwid")
    if not header:
        return ""
    with _TTWID_LOCK:
        _TTWID_CACHE = (now, header)
    return header


def fetch_detail_from_share_page(aweme_id: str) -> dict:
    """Parse the aweme item out of the anonymous share page.

    The item, when present, sits in ``window._ROUTER_DATA`` and needs no
    signature or cookies. Its schema matches ``aweme_detail`` for every field
    we read: desc, author.nickname, video.play_addr/duration/cover, images.

    As of 2026-08-15 Douyin serves anonymous clients a routing shell whose
    ``_ROUTER_DATA`` holds only page context (itemId, AB flags) and no
    ``videoInfoRes``, so this path no longer resolves on its own — the ttwid
    bootstrap in ``fetch_detail_from_api`` is what carries extraction. It is
    kept as a fallback because it costs one request and still answers whenever
    Douyin serves the SSR payload.
    """
    html = fetch_text(SHARE_PAGE.format(aweme_id=aweme_id), headers={"User-Agent": MOBILE_UA})
    # First check the prefix is present so we can distinguish
    # # page layout changed (no _ROUTER_DATA) from JSON malformed.
    if not re.search(r"window\._ROUTER_DATA\s*=", html):
        raise VideoSummaryError("抖音分享页中未找到作品数据。")
    data = extract_script_json(html, r"window\._ROUTER_DATA\s*=\s*")
    if not isinstance(data, dict):
        raise VideoSummaryError("抖音分享页面数据解析失败。")
    for value in (data.get("loaderData") or {}).values():
        if not isinstance(value, dict):
            continue
        items = ((value.get("videoInfoRes") or {}).get("item_list")) or []
        if items and isinstance(items[0], dict):
            return items[0]
    raise VideoSummaryError("抖音分享页未返回作品信息（可能已被删除）。")


# The video page's own JS signs and sends the detail request (a_bogus, uifid,
# verifyFp, x-tt-argus — everything Argus checks), so we only have to load the
# page and read that response. Douyin fires it twice; either copy will do.
_BROWSER_DETAIL_TIMEOUT_MS = 20_000


def fetch_detail_from_browser(aweme_id: str) -> dict:
    """Load ``douyin.com/video/{id}`` in headless Chromium and capture the
    ``aweme_detail`` the page fetches for itself (verified 2026-10-03)."""
    from playwright.sync_api import sync_playwright

    page_url = f"https://www.douyin.com/video/{aweme_id}"
    cookies = _browser_cookies()
    responses: list[Any] = []
    try:
        with _BROWSER_SEMAPHORE, sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--disable-blink-features=AutomationControlled"],
            )
            try:
                context = browser.new_context(
                    user_agent=_browser_user_agent(browser),
                    viewport={"width": 1280, "height": 900},
                    locale="zh-CN",
                )
                if cookies:
                    context.add_cookies(cookies)
                page = context.new_page()
                page.on(
                    "response",
                    lambda r: responses.append(r) if _is_detail_response(r.url, aweme_id) else None,
                )
                page.goto(page_url, wait_until="domcontentloaded", timeout=60_000)
                waited = 0
                checked_idx = 0
                while waited < _BROWSER_DETAIL_TIMEOUT_MS:
                    while checked_idx < len(responses):
                        detail = _detail_from_body(_safe_body(responses[checked_idx]))
                        checked_idx += 1
                        if detail is not None:
                            return detail
                    page.wait_for_timeout(250)
                    waited += 250
            finally:
                browser.close()
    except VideoSummaryError:
        raise
    except Exception as exc:
        message = str(exc)
        hint = ""
        if "Executable doesn't exist" in message or "playwright install" in message:
            hint = f"\n请先安装浏览器内核：{_PLAYWRIGHT_INSTALL_HINT}"
        raise VideoSummaryError(f"无头浏览器加载抖音页面失败：{message}{hint}") from exc

    if responses:
        raise VideoSummaryError("抖音页面的详情请求返回为空（可能被风控拦截或作品已删除）。")
    raise VideoSummaryError("抖音页面没有发出详情请求（可能作品已删除或页面结构变了）。")


_NATIVE_BROWSER_UA: str | None = None
_BROWSER_UA_LOCK = threading.Lock()


def _browser_user_agent(browser: Any) -> str:
    """The browser's real UA minus the ``Headless`` marker.

    Argus cross-checks the UA against the JS-visible platform: spoofing a
    Windows UA from Linux Chromium gets an empty detail body, while the
    native UA passes (verified 2026-10-03). So keep the native OS/version and
    only drop the token that names headless mode.
    """
    global _NATIVE_BROWSER_UA
    with _BROWSER_UA_LOCK:
        if _NATIVE_BROWSER_UA:
            return _NATIVE_BROWSER_UA
    context = browser.new_context()
    try:
        page = context.new_page()
        native = page.evaluate("navigator.userAgent")
    finally:
        context.close()
    ua = str(native).replace("HeadlessChrome", "Chrome")
    with _BROWSER_UA_LOCK:
        _NATIVE_BROWSER_UA = ua
    return ua


def _is_detail_response(url: str, aweme_id: str) -> bool:
    return "/aweme/v1/web/aweme/detail/" in url and f"aweme_id={aweme_id}" in url


def _safe_body(response: Any) -> bytes:
    try:
        return response.body()
    except Exception:
        return b""


def _detail_from_body(body: bytes) -> dict | None:
    if not body:
        return None
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    detail = payload.get("aweme_detail") if isinstance(payload, dict) else None
    return detail if isinstance(detail, dict) else None


def article_markdown(detail: dict) -> str | None:
    article_info = detail.get("article_info")
    if not isinstance(article_info, dict):
        return None
    raw = article_info.get("article_content")
    if not raw:
        return None
    try:
        content = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    markdown = content.get("markdown")
    return markdown if isinstance(markdown, str) and markdown.strip() else None


def article_blocks(markdown: str) -> list[dict]:
    """Convert the article's markdown body into ordered reading blocks."""
    blocks: list[dict] = []
    for raw_line in markdown.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        image = re.match(r"!\[[^\]]*\]\(([^)\s]+)", line)
        if image and image.group(1).startswith("http"):
            blocks.append({"type": "image", "src": image.group(1)})
            continue
        heading = re.match(r"(#{1,4})\s+(.*)", line)
        if heading:
            text = clean_text(heading.group(2))
            if text:
                blocks.append({"type": "heading", "level": len(heading.group(1)), "text": text})
            continue
        text = clean_text(line)
        if text:
            blocks.append({"type": "text", "text": text})
    return blocks


def image_album_urls(images: object) -> list[str]:
    urls: list[str] = []
    if not isinstance(images, list):
        return urls
    for item in images:
        if not isinstance(item, dict):
            continue
        url_list = item.get("url_list") or []
        if url_list:
            urls.append(url_list[0].replace("http://", "https://", 1))
    return urls


def first_cover(video: dict) -> str | None:
    for key in ("cover", "origin_cover", "dynamic_cover"):
        url_list = ((video.get(key) or {}).get("url_list")) or []
        if url_list:
            return url_list[0].replace("http://", "https://", 1)
    return None


def author_avatar_url(author: dict) -> str | None:
    # avatar_larger only appears on the signed web-detail API response; the
    # unsigned share-page fallback (the actual path in use while a_bogus
    # signing is unimplemented, see fetch_detail_from_api) only has
    # avatar_medium/avatar_thumb, so all three must be tried in order.
    for key in ("avatar_larger", "avatar_medium", "avatar_thumb"):
        url_list = ((author.get(key) or {}).get("url_list")) or []
        if url_list:
            return url_list[0].replace("http://", "https://", 1)
    return None


class _RedirectError(Exception):
    def __init__(self, url: str):
        self.url = url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise _RedirectError(newurl)


# ---------------------------------------------------------------------------
# Douyin user-homepage video list (collection / playlist flow).
#
# A user page can't be listed with plain HTTP: /aweme/v1/web/aweme/post/
# answers unsigned clients with an empty body (it requires a_bogus), and the
# page itself is served as a JS-VM anti-bot shell that renders only in a real
# browser. The no-reverse-engineering path is to let Chromium run Douyin's own
# JS (which computes a_bogus/msToken and passes the challenge), then paginate
# the post API from *inside* the page context, where the server accepts the
# requests (verified 2026-08-09). Playwright is an opt-in dependency group
# (pyproject.toml); the chromium binary is a one-time `playwright install`.
# ---------------------------------------------------------------------------

_USER_URL_RE = re.compile(r"/user/([A-Za-z0-9_-]+)")
_PLAYWRIGHT_INSTALL_HINT = "uv run --group playwright python -m playwright install chromium"
_MAX_USER_POSTS = 500
_USER_POSTS_TTL = 1800  # seconds; repeat resolves of the same homepage hit the cache
_USER_POSTS_MAX = 50
_USER_POSTS_CACHE: dict[tuple[str, int, bytes], tuple[float, list[dict[str, Any]]]] = {}
_USER_POSTS_LOCK = threading.Lock()
# Serialise headless browser sessions (homepage lists and single-video
# details alike): each one is a full Chromium (hundreds of MB), so concurrent
# resolves must queue instead of multiplying memory use. A plain Semaphore(1)
# rather than a Lock so a future raise of the ceiling is a one-character change.
_BROWSER_SEMAPHORE = threading.Semaphore(1)

# Paginates the post API from inside the loaded page. The browser session
# (cookies set by the homepage visit + Douyin's own JS) is what makes the
# server answer; we just walk max_cursor until has_more flips.
_PAGINATE_POSTS_JS = r"""
async (args) => {
  const sec = args.sec, maxCount = args.max;
  const all = [];
  let cursor = 0;
  let failures = 0;
  for (let i = 0; i < 60; i++) {
    const params = new URLSearchParams({
      device_platform: 'webapp', aid: '6383', channel: 'channel_pc_web',
      sec_user_id: sec, max_cursor: String(cursor), locate_query: 'false',
      show_live_replay_strategy: '1', need_time_list: '1', time_list_query: '0',
      cut_version: '1', count: '18', publish_video_strategy_type: '2',
    });
    // Douyin intermittently throttles this IP; bound each request so a hung
    // response can't stall the whole resolve.
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    let text = '';
    try {
      const r = await fetch('/aweme/v1/web/aweme/post/?' + params.toString(), { credentials: 'include', signal: controller.signal });
      text = await r.text();
    } catch (e) { text = ''; }
    clearTimeout(timer);
    if (!text) { failures += 1; await new Promise(res => setTimeout(res, 1500)); continue; }
    let data;
    try { data = JSON.parse(text); } catch (e) { failures += 1; await new Promise(res => setTimeout(res, 1500)); continue; }
    const list = data.aweme_list || [];
    if (!list.length) { failures += 1; await new Promise(res => setTimeout(res, 1000)); continue; }
    // Slim each aweme down so a big account doesn't ship tens of MB of raw
    // JSON through the CDP bridge — we only need the playlist-picker fields.
    for (const a of list) {
      if (!a || !a.aweme_id) continue;
      const v = a.video || {};
      const covers = v.cover && v.cover.url_list ? v.cover.url_list : [];
      all.push({
        aweme_id: a.aweme_id,
        desc: a.desc || '',
        images: !!(a.images && a.images.length),
        video: {
          duration: v.duration || 0,
          cover: covers.length ? { url_list: [covers[0]] } : {},
        },
      });
    }
    if (!data.has_more || all.length >= maxCount || failures >= 3) break;
    cursor = data.max_cursor || 0;
    await new Promise(res => setTimeout(res, 400));
  }
  return all;
}
"""


def match_collection(url: str) -> bool:
    """Claim Douyin user-homepage URLs (``/user/{sec_user_id}``) for the
    collection/playlist flow. Single-video URLs keep using ``match``/``extract``."""
    if not is_douyin_url(url):
        return False
    parsed = urllib.parse.urlparse(url)
    if _USER_URL_RE.search(parsed.path) is None:
        return False
    return not re.search(r"(?:^|[?&])(?:modal_id|aweme_id|item_ids?)=\d+", url)


def extract_collection(url: str, raw_cookies: str | None = None) -> list[dict[str, Any]]:
    """Return the user's posted videos as flat ``{title, url, duration,
    thumbnail, platform, external_id}`` items (same shape as
    ``ytdlp.extract_playlist``) for the batch-parse picker."""
    sec_user_id = parse_sec_user_id(url)
    return fetch_user_posts(sec_user_id, raw_cookies=raw_cookies)


def parse_sec_user_id(url: str) -> str:
    match_obj = _USER_URL_RE.search(url)
    if match_obj:
        return match_obj.group(1)
    match_obj = re.search(r"[?&]sec_user_id=([A-Za-z0-9_-]+)", url)
    if match_obj:
        return match_obj.group(1)
    raise VideoSummaryError("未能从抖音主页链接中解析用户 ID。")


def fetch_user_posts(
    sec_user_id: str,
    raw_cookies: str | None = None,
    max_count: int = _MAX_USER_POSTS,
) -> list[dict[str, Any]]:
    """Return the user's posted videos, paginating the web post API from inside
    a headless browser session. Requires the optional playwright dependency
    group plus a one-time ``playwright install chromium``; otherwise a clear
    install hint is raised."""
    cookies = _browser_cookies(raw_cookies)
    cookie_digest = hashlib.sha256(json.dumps(cookies).encode()).digest()
    cache_key = (sec_user_id, max_count, cookie_digest)
    with _USER_POSTS_LOCK:
        cached = _USER_POSTS_CACHE.get(cache_key)
        if cached and time.time() - cached[0] < _USER_POSTS_TTL:
            return [dict(item) for item in cached[1]]

    if not _playwright_available():
        raise VideoSummaryError(
            "获取抖音用户主页需要 Playwright 无头浏览器，请先安装：\n"
            f"  {_PLAYWRIGHT_INSTALL_HINT}"
        )
    from playwright.sync_api import sync_playwright

    user_url = f"https://www.douyin.com/user/{sec_user_id}"
    try:
        with _BROWSER_SEMAPHORE:
            # Double-checked cache: an earlier resolve of this homepage may
            # have finished while we waited for the semaphore.
            with _USER_POSTS_LOCK:
                cached = _USER_POSTS_CACHE.get(cache_key)
            if cached and time.time() - cached[0] < _USER_POSTS_TTL:
                return [dict(item) for item in cached[1]]

            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=["--disable-blink-features=AutomationControlled"],
                )
                try:
                    context = browser.new_context(
                        user_agent=USER_AGENT,
                        viewport={"width": 1280, "height": 900},
                        locale="zh-CN",
                    )
                    if cookies:
                        context.add_cookies(cookies)
                    page = context.new_page()
                    # Prime the douyin session (ttwid & friends) on the homepage so
                    # the post API accepts our in-page requests.
                    page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=60_000)
                    page.wait_for_timeout(2_500)
                    page.goto(user_url, wait_until="domcontentloaded", timeout=60_000)
                    page.wait_for_timeout(4_000)
                    awemes = page.evaluate(_PAGINATE_POSTS_JS, {"sec": sec_user_id, "max": max_count})
                finally:
                    browser.close()
    except Exception as exc:
        hint = ""
        message = str(exc)
        if "Executable doesn't exist" in message or "playwright install" in message:
            hint = f"\n请先安装浏览器内核：{_PLAYWRIGHT_INSTALL_HINT}"
        raise VideoSummaryError(f"无头浏览器获取抖音用户视频列表失败：{message}{hint}") from exc

    items = user_post_items(awemes if isinstance(awemes, list) else [])
    if not items:
        raise VideoSummaryError(
            "未能获取到该用户的视频列表（可能是私密账号、或需要登录抖音 Cookie）。"
        )
    now = time.time()
    with _USER_POSTS_LOCK:
        expired = [k for k, (ts, _) in _USER_POSTS_CACHE.items() if now - ts >= _USER_POSTS_TTL]
        for k in expired:
            del _USER_POSTS_CACHE[k]
        while len(_USER_POSTS_CACHE) >= _USER_POSTS_MAX:
            oldest = min(_USER_POSTS_CACHE, key=lambda k: _USER_POSTS_CACHE[k][0])
            del _USER_POSTS_CACHE[oldest]
        _USER_POSTS_CACHE[cache_key] = (now, items)
    return [dict(item) for item in items]


def user_post_items(awemes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Map raw ``aweme_list`` entries to the shared flat playlist-item shape,
    deduped by aweme_id and preserving order."""
    items: dict[str, dict[str, Any]] = {}
    for aweme in awemes:
        if not isinstance(aweme, dict):
            continue
        aweme_id = str(aweme.get("aweme_id") or "")
        if not aweme_id or aweme_id in items:
            continue
        video = aweme.get("video") or {}
        covers = ((video.get("cover") or {}).get("url_list")) or []
        kind = "note" if aweme.get("images") else "video"
        items[aweme_id] = {
            "title": clean_text(aweme.get("desc") or "") or "抖音内容",
            "url": f"https://www.douyin.com/{kind}/{aweme_id}",
            "duration": (video.get("duration") or 0) // 1000 or None,
            "thumbnail": covers[0].replace("http://", "https://", 1) if covers else None,
            "platform": "douyin",
            "external_id": aweme_id,
        }
    return list(items.values())


def _playwright_available() -> bool:
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        return False


def _browser_cookies(raw_cookies: str | None = None) -> list[dict[str, str]]:
    """Convert the platform cookie header (explicit arg > runtime store > env
    files, see ``cookies.cookie_header``) into Playwright cookie dicts so a
    logged-in session can unlock private/complete user pages."""
    header = cookie_header("douyin", raw_cookies)
    cookies: list[dict[str, str]] = []
    for part in header.split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        name, _, value = part.partition("=")
        name = name.strip()
        if name:
            cookies.append(
                {"name": name, "value": value.strip(), "domain": ".douyin.com", "path": "/"}
            )
    return cookies
