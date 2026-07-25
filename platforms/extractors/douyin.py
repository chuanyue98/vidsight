from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from core import SubtitleLine, VideoSummaryError, clean_text, fetch_text, is_douyin_url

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


def match(url: str) -> bool:
    return is_douyin_url(url)


def extract(url: str) -> ContentItem:
    aweme_id, page_url = resolve_aweme(url)
    detail = fetch_detail(aweme_id)

    title = clean_text(detail.get("desc") or "抖音内容")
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
    url_list = ((video.get("play_addr") or {}).get("url_list")) or []
    if not url_list:
        raise VideoSummaryError("未能获取抖音视频播放地址。")
    play_url = url_list[0].replace("http://", "https://", 1)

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
    desc = base_info.get("description") or ""
    blocks: list[dict] = [{"type": "image", "src": src} for src in images]
    for para in desc.split("\n"):
        para = para.strip()
        if para:
            blocks.append({"type": "text", "text": para})

    transcript = None
    if desc:
        text = f"{base_info['title']}\n\n{desc}" if base_info["title"] else desc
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


def resolve_aweme(url: str) -> tuple[str, str]:
    """Return ``(aweme_id, canonical_page_url)`` for any Douyin link form."""
    target = url
    if "v.douyin.com" in url:
        target = follow_short_link(url)

    match_obj = re.search(r"/(?:video|note)/(\d+)", target) or re.search(
        r"(?:modal_id|aweme_id|item_ids?)=(\d+)", target
    )
    if not match_obj:
        raise VideoSummaryError("未能从抖音链接中解析作品 ID。")
    aweme_id = match_obj.group(1)
    return aweme_id, f"https://www.douyin.com/video/{aweme_id}"


# Douyin's signed play URLs expire within minutes, so the address stored at
# analysis time is often dead by the time the user hits play. Re-resolve a
# fresh one on demand and cache it briefly to avoid hammering the API.
_PLAY_URL_CACHE: dict[str, tuple[float, str]] = {}
_PLAY_URL_TTL = 300
_PLAY_URL_MAX = 100
_PLAY_URL_LOCK = threading.Lock()


def fresh_play_url(aweme_id: str, now: float | None = None) -> str:
    """Return a current, playable ``play_addr`` URL for an aweme."""
    now = time.time() if now is None else now
    with _PLAY_URL_LOCK:
        cached = _PLAY_URL_CACHE.get(aweme_id)
        if cached and now - cached[0] < _PLAY_URL_TTL:
            return cached[1]
    detail = fetch_detail(aweme_id)
    video = detail.get("video") or {}
    url_list = (video.get("play_addr") or {}).get("url_list") or []
    if not url_list:
        raise VideoSummaryError("未能获取抖音视频播放地址。")
    play_url = url_list[0].replace("http://", "https://", 1)
    with _PLAY_URL_LOCK:
        # Evict oldest entries when at capacity (amortized O(1) since we pop one per insert)
        if len(_PLAY_URL_CACHE) >= _PLAY_URL_MAX:
            oldest = min(_PLAY_URL_CACHE, key=lambda k: _PLAY_URL_CACHE[k][0])
            del _PLAY_URL_CACHE[oldest]
        _PLAY_URL_CACHE[aweme_id] = (now, play_url)
    return play_url


def follow_short_link(url: str) -> str:
    """Read the first redirect target of a ``v.douyin.com`` short link without
    fetching the final page (which 404s for unauthenticated clients)."""
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers={"User-Agent": MOBILE_UA})
    try:
        with opener.open(request, timeout=15):
            pass
    except _RedirectError as exc:
        return exc.url
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"抖音短链解析失败: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抖音短链解析失败: {exc.reason}") from exc
    raise VideoSummaryError("抖音短链解析失败: 未发生重定向")


def fetch_detail(aweme_id: str) -> dict:
    try:
        return fetch_detail_from_api(aweme_id)
    except VideoSummaryError as api_error:
        try:
            return fetch_detail_from_share_page(aweme_id)
        except VideoSummaryError as share_error:
            raise VideoSummaryError(f"{api_error}（分享页回退也失败: {share_error}）") from share_error


def fetch_detail_from_api(aweme_id: str) -> dict:
    # signing.sign is a no-op until Douyin's API needs a_bogus and a signer is
    # registered; the seam keeps that future change to one place.
    query = signing.sign(
        "douyin",
        {"aweme_id": aweme_id, "device_platform": "webapp", "aid": "6383"},
        DETAIL_API,
    )
    headers = {"User-Agent": MOBILE_UA}
    cookies = cookie_header("douyin")
    if cookies:
        headers["Cookie"] = cookies
    raw = fetch_text(
        f"{DETAIL_API}?{urllib.parse.urlencode(query)}",
        referer="https://www.douyin.com/",
        headers=headers,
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


def fetch_detail_from_share_page(aweme_id: str) -> dict:
    """Parse the aweme item out of the anonymous share page.

    The share page embeds the item in ``window._ROUTER_DATA`` and needs no
    signature or cookies, so it is the fallback for when the web detail API
    starts demanding a_bogus (it answers unsigned requests with an empty body).
    The item schema matches ``aweme_detail`` for every field we read: desc,
    author.nickname, video.play_addr/duration/cover, images.
    """
    html = fetch_text(SHARE_PAGE.format(aweme_id=aweme_id), headers={"User-Agent": MOBILE_UA})
    # First check the prefix is present so we can distinguish
    # # page layout changed (no _ROUTER_DATA) from JSON malformed.
    if not re.search(r"window\._ROUTER_DATA\s*=", html):
        raise VideoSummaryError("抛音分享页中未找到作品数据。")
    data = extract_script_json(html, r"window\._ROUTER_DATA\s*=\s*")
    if not isinstance(data, dict):
        raise VideoSummaryError("抛音分享页面数据解析失败。")
    for value in (data.get("loaderData") or {}).values():
        if not isinstance(value, dict):
            continue
        items = ((value.get("videoInfoRes") or {}).get("item_list")) or []
        if items and isinstance(items[0], dict):
            return items[0]
    raise VideoSummaryError("抖音分享页未返回作品信息（可能已被删除）。")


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
