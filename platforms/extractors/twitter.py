from __future__ import annotations

import http.client
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from typing import Any

from core import SubtitleLine, VideoSummaryError, clean_text
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    check_url_safety,
    decode_text_bytes,
    read_limited_response_bytes,
    safe_urlopen,
    url_has_domain,
)

from ..base import ContentInfo, ContentItem
from ..media_helpers import upgrade_https
from . import ytdlp

_ORIG_URLOPEN = urllib.request.urlopen


def _open_twitter_request(request: urllib.request.Request, *, timeout: int = 20) -> Any:
    """Open an X/Twitter HTTP request with redirect SSRF validation while honoring test mocks."""
    if urllib.request.urlopen is not _ORIG_URLOPEN:
        resp = urllib.request.urlopen(request, timeout=timeout)
    else:
        resp = safe_urlopen(request, timeout=timeout)
    final_url = resp.geturl() if callable(getattr(resp, "geturl", None)) else None
    if isinstance(final_url, str) and final_url:
        try:
            check_url_safety(final_url)
        except Exception:
            if callable(getattr(resp, "close", None)):
                resp.close()
            raise
    return resp

logger = logging.getLogger(__name__)

TWITTER_HOSTS = ("x.com", "twitter.com", "vxtwitter.com", "fixupx.com", "fxtwitter.com")
_PROXY_TWITTER_HOSTS = ("vxtwitter.com", "fixupx.com", "fxtwitter.com")
_META_TAG_RE = re.compile(r"<meta\b([^>]*)>", re.I)
_META_PROP_RE = re.compile(r"""(?:property|name)\s*=\s*(?:["']([^"']+)["']|([^\s>]+))""", re.I)
_META_CONTENT_RE = re.compile(r"""content\s*=\s*(?:["']([^"']*)["']|([^\s>]+))""", re.I)
_HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", flags=re.I | re.S)
_ARTICLE_ERROR_RE = re.compile(r"https://(?:x|twitter)\.com/i/article/\d+")
_ARTICLE_URL_RE = re.compile(r"https?://(?:x|twitter)\.com/i/article/\d+")


def match(url: str) -> bool:
    return url_has_domain(url, *TWITTER_HOSTS) and parse_status_id(url) is not None


def normalize_twitter_url(url: str) -> str:
    """Normalize proxy hosts (vxtwitter/fixupx/fxtwitter) to canonical x.com URLs."""
    if not url_has_domain(url, *_PROXY_TWITTER_HOSTS):
        return url
    parsed = urllib.parse.urlparse(url)
    return urllib.parse.urlunparse(("https", "x.com", parsed.path, parsed.params, parsed.query, parsed.fragment))


def _normalize_ytdlp_item(item: ContentItem, status_id: str) -> ContentItem:
    item.platform = "twitter"
    item.info.content_type = "video"
    item.info.external_id = status_id
    if not item.info.embed_url:
        item.info.embed_url = canonical_url(status_id)
    if not item.embed_url:
        item.embed_url = item.info.embed_url
    return item


def extract(url: str) -> ContentItem:
    check_url_safety(url)
    status_id = parse_status_id(url)
    if not status_id:
        raise VideoSummaryError("未能从 X/Twitter 链接中识别 status ID。")
    target_url = normalize_twitter_url(url)

    try:
        return extract_from_public_metadata(target_url, status_id)
    except VideoSummaryError as metadata_error:
        try:
            return _normalize_ytdlp_item(ytdlp.extract(target_url), status_id)
        except VideoSummaryError as ytdlp_error:
            art_url = article_url_from_error(ytdlp_error)
            if art_url:
                try:
                    return extract_from_public_metadata(target_url, status_id, article_url=art_url)
                except VideoSummaryError:
                    pass
            raise VideoSummaryError(
                "无法解析该 X/Twitter 链接。视频推文通常需要当前网络可访问 X，"
                f"或由 yt-dlp 支持的登录态；元数据错误: {metadata_error}; yt-dlp 错误: {ytdlp_error}"
            ) from ytdlp_error


def extract_from_public_metadata(url: str, status_id: str, article_url: str | None = None) -> ContentItem:
    data = try_fetch_tweet_result(status_id)
    article_url = article_url or article_url_from_data(data)
    fxtwitter_item = None
    fxtwitter_checked = False
    if not data or article_url:
        fxtwitter_checked = True
        fxtwitter_item = content_item_from_fxtwitter(fetch_fxtwitter_result(url), status_id)
        if fxtwitter_item and (
            not article_url or fxtwitter_item.info.metadata.get("article_id") == article_url.rsplit("/", 1)[-1]
        ):
            return fxtwitter_item

    article_meta = fetch_article_metadata(article_url) if article_url else {}
    text = clean_text(tweet_text(data) or article_meta.get("description") or "")
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    author = user.get("name") or user.get("screen_name")
    screen_name = user.get("screen_name")
    owner_pic = avatar_url_from_syndication_user(user)
    source_url = canonical_url(status_id, screen_name)

    raw_media = data.get("mediaDetails")
    media_details = [media for media in raw_media if isinstance(media, dict)] if isinstance(raw_media, list) else []
    images = [
        safe_img
        for media in media_details
        if media.get("type") == "photo"
        and (safe_img := upgrade_https(media.get("media_url_https") or media.get("media_url"), safe_only=True))
    ]
    video_url = best_video_url(media_details)
    if not video_url and any(
        media.get("type") in ("video", "animated_gif") or media.get("video_info") for media in media_details
    ):
        raise VideoSummaryError("公开元数据表明该推文含视频，但没有可用的 MP4 直链。")

    title = clean_text(article_meta.get("title") or text[:80] or f"X/Twitter status {status_id}")
    info = ContentInfo(
        title=title,
        content_type="video" if video_url else ("article" if article_url else "post"),
        external_id=status_id,
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=text or None,
        pic=images[0] if images else None,
        embed_url=source_url,
        metadata={
            "screen_name": screen_name, "tweet_id": status_id, "article_url": article_url,
            "preview_only": not video_url and bool(article_url or data.get("article") or data.get("article_results")),
        },
    )

    if video_url:
        check_url_safety(video_url)
        return ContentItem(
            platform="twitter",
            info=info,
            source_url=source_url,
            media_url=video_url,
            embed_url=source_url,
            images=images or None,
            transcript=None,
            transcript_source=None,
            requires_asr=True,
        )

    if not article_url and not video_url and not text and not images:
        if not fxtwitter_checked:
            fxtwitter_item = content_item_from_fxtwitter(fetch_fxtwitter_result(url), status_id)
            if fxtwitter_item:
                return fxtwitter_item
        raise VideoSummaryError("公开元数据中没有可总结的文字或媒体。")

    blocks: list[dict[str, str]] = []
    if text:
        blocks.append({"type": "text", "text": text})
    blocks.extend({"type": "image", "src": image} for image in images)

    return ContentItem(
        platform="twitter",
        info=info,
        source_url=source_url,
        media_url=source_url,
        embed_url=source_url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=text)] if text else [],
        transcript_source="text",
        requires_asr=False,
    )


def avatar_url_from_syndication_user(user: dict[str, Any]) -> str | None:
    # Syndication returns a 48x48 "_normal" thumbnail; upgrade to 400x400 like
    # yt-dlp's twitter extractor does for its own thumbnail field.
    url = user.get("profile_image_url_https")
    if not isinstance(url, str) or not url:
        return None
    return upgrade_https(url.replace("_normal", "_400x400"), safe_only=True)


def fetch_tweet_result(status_id: str) -> dict[str, Any]:
    query = urllib.parse.urlencode({"id": status_id, "lang": "zh-cn"})
    url = f"https://cdn.syndication.twimg.com/tweet-result?{query}"
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept": "application/json,text/plain,*/*",
            "Referer": "https://platform.twitter.com/",
        },
    )
    try:
        check_url_safety(url)
        with _open_twitter_request(request, timeout=20) as response:
            raw = read_limited_response_bytes(response, url, max_bytes=MAX_TEXT_FETCH_BYTES)
            data = json.loads(decode_text_bytes(raw, "utf-8"))
            return data if isinstance(data, dict) else {}
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"抓取 X/Twitter 公开元数据失败: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抓取 X/Twitter 公开元数据失败: {exc.reason}") from exc
    except (TimeoutError, http.client.HTTPException, OSError) as exc:
        raise VideoSummaryError(f"抓取 X/Twitter 公开元数据失败: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise VideoSummaryError("X/Twitter 公开元数据不是有效 JSON。") from exc


def try_fetch_tweet_result(status_id: str) -> dict[str, Any]:
    try:
        return fetch_tweet_result(status_id)
    except VideoSummaryError:
        return {}


def fetch_fxtwitter_result(url: str) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(url)
    api_url = f"https://api.fxtwitter.com{parsed.path}"
    request = urllib.request.Request(
        api_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept": "application/json,text/plain,*/*",
        },
    )
    try:
        check_url_safety(api_url)
        with _open_twitter_request(request, timeout=20) as response:
            raw = read_limited_response_bytes(response, api_url, max_bytes=MAX_TEXT_FETCH_BYTES)
            data = json.loads(decode_text_bytes(raw, "utf-8"))
            return data if isinstance(data, dict) else {}
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError, json.JSONDecodeError, VideoSummaryError):
        return {}


def _fxtwitter_video_info(media: dict[str, Any]) -> tuple[str | None, str | None, int | None]:
    videos = media.get("videos") if isinstance(media.get("videos"), list) else []
    for vid in videos:
        if not isinstance(vid, dict):
            continue
        vid_url = vid.get("url")
        if isinstance(vid_url, str) and vid_url:
            thumb = vid.get("thumbnail_url")
            safe_thumb = upgrade_https(thumb, safe_only=True) if isinstance(thumb, str) and thumb else None
            raw_dur = vid.get("duration")
            duration = (
                int(raw_dur)
                if not isinstance(raw_dur, bool) and isinstance(raw_dur, (int, float)) and raw_dur >= 0
                else None
            )
            return vid_url, safe_thumb, duration
    return None, None, None


def content_item_from_fxtwitter(data: dict[str, Any], status_id: str) -> ContentItem | None:
    tweet = data.get("tweet") if isinstance(data.get("tweet"), dict) else {}
    if not tweet:
        return None

    author_data = tweet.get("author") if isinstance(tweet.get("author"), dict) else {}
    author = author_data.get("name") or author_data.get("screen_name")
    screen_name = author_data.get("screen_name")
    owner_pic = upgrade_https(author_data.get("avatar_url"), safe_only=True)
    raw_source = tweet.get("url")
    source_url = canonical_url(status_id, screen_name)
    if isinstance(raw_source, str) and url_has_domain(raw_source, *TWITTER_HOSTS):
        if parse_status_id(raw_source) not in (None, status_id):
            return None
        safe_source = upgrade_https(raw_source, safe_only=True)
        if safe_source:
            source_url = safe_source
    article = tweet.get("article") if isinstance(tweet.get("article"), dict) else {}
    media = tweet.get("media") if isinstance(tweet.get("media"), dict) else {}

    if article:
        return article_item_from_fxtwitter_article(article, status_id, source_url, author, screen_name, owner_pic)

    raw_text = tweet.get("raw_text") if isinstance(tweet.get("raw_text"), dict) else {}
    text = clean_text(tweet.get("text") or raw_text.get("text") or "")
    images = fxtwitter_images(media)
    video_url, video_thumb, video_duration = _fxtwitter_video_info(media)
    if not video_url and not text and not images:
        return None

    if video_url:
        check_url_safety(video_url)
        title = text[:80] or f"X/Twitter status {status_id}"
        info = ContentInfo(
            title=title,
            content_type="video",
            external_id=status_id,
            author=author,
            owner=author,
            owner_pic=owner_pic,
            description=text or None,
            pic=video_thumb or (images[0] if images else None),
            duration=video_duration,
            embed_url=source_url,
            metadata={"screen_name": screen_name, "tweet_id": status_id, "source": "fxtwitter"},
        )
        return ContentItem(
            platform="twitter",
            info=info,
            source_url=source_url,
            media_url=video_url,
            embed_url=source_url,
            images=images or None,
            transcript=None,
            transcript_source=None,
            requires_asr=True,
        )

    title = text[:80] or f"X/Twitter status {status_id}"
    info = ContentInfo(
        title=title,
        content_type="post",
        external_id=status_id,
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=text or None,
        pic=images[0] if images else None,
        embed_url=source_url,
        metadata={"screen_name": screen_name, "tweet_id": status_id, "source": "fxtwitter"},
    )
    blocks: list[dict[str, str]] = []
    if text:
        blocks.append({"type": "text", "text": text})
    blocks.extend({"type": "image", "src": image} for image in images)
    return ContentItem(
        platform="twitter",
        info=info,
        source_url=source_url,
        media_url=source_url,
        embed_url=source_url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=text)] if text else [],
        transcript_source="text",
        requires_asr=False,
    )


def article_item_from_fxtwitter_article(
    article: dict[str, Any],
    status_id: str,
    source_url: str,
    author: str | None,
    screen_name: str | None,
    owner_pic: str | None = None,
) -> ContentItem:
    article_id = str(article.get("id") or "")
    article_url = f"https://x.com/i/article/{article_id}" if article_id else None
    title = clean_text(article.get("title") or f"X/Twitter Article {status_id}")
    body_blocks = fxtwitter_article_blocks(article)
    body_text = "\n".join(block["text"] for block in body_blocks if block.get("type") in {"heading", "text"}).strip()
    preview = clean_text(article.get("preview_text") or "")
    transcript_text = "\n".join(part for part in (title, body_text or preview) if part).strip()
    images = fxtwitter_article_images(article)

    blocks: list[dict[str, str]] = []
    if images:
        blocks.append({"type": "image", "src": images[0]})
    if title:
        blocks.append({"type": "heading", "text": title})
    blocks.extend(body_blocks)
    if not body_blocks and preview:
        blocks.append({"type": "text", "text": preview})

    info = ContentInfo(
        title=title,
        content_type="article",
        external_id=status_id,
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=(body_text or preview or None),
        pic=images[0] if images else None,
        embed_url=source_url,
        metadata={
            "screen_name": screen_name,
            "tweet_id": status_id,
            "article_id": article_id or None,
            "preview_only": not any(block["type"] == "text" for block in body_blocks),
            "article_url": article_url,
            "source": "fxtwitter",
            "sections": [{"title": block["text"], "text": ""} for block in body_blocks if block.get("type") == "heading"],
        },
    )
    return ContentItem(
        platform="twitter",
        info=info,
        source_url=source_url,
        media_url=source_url,
        embed_url=source_url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=transcript_text)] if transcript_text else [],
        transcript_source="text",
        requires_asr=False,
    )


def fxtwitter_article_blocks(article: dict[str, Any]) -> list[dict[str, str]]:
    content = article.get("content") if isinstance(article.get("content"), dict) else {}
    raw_blocks = content.get("blocks") if isinstance(content.get("blocks"), list) else []
    blocks: list[dict[str, str]] = []
    for block in raw_blocks:
        if not isinstance(block, dict):
            continue
        text = clean_text(block.get("text") or "")
        if not text:
            continue
        block_type = "heading" if str(block.get("type") or "").startswith("header-") else "text"
        blocks.append({"type": block_type, "text": text})
    return blocks


def fxtwitter_article_images(article: dict[str, Any]) -> list[str]:
    cover = article.get("cover_media") if isinstance(article.get("cover_media"), dict) else {}
    media_info = cover.get("media_info") if isinstance(cover.get("media_info"), dict) else {}
    image = upgrade_https(media_info.get("original_img_url") or media_info.get("url"), safe_only=True)
    return [image] if image else []


def fxtwitter_images(media: dict[str, Any]) -> list[str]:
    photos = media.get("photos") if isinstance(media.get("photos"), list) else []
    images = []
    for photo in photos:
        if isinstance(photo, dict):
            url = upgrade_https(photo.get("url") or photo.get("media_url_https"), safe_only=True)
            if url:
                images.append(url)
    return images


def fetch_article_metadata(article_url: str | None) -> dict[str, str]:
    if not article_url:
        return {}
    if not url_has_domain(article_url, *TWITTER_HOSTS):
        logger.warning("Rejected article URL from untrusted host: %s", article_url)
        return {}
    request = urllib.request.Request(
        article_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    )
    try:
        check_url_safety(article_url)
        with _open_twitter_request(request, timeout=20) as response:
            final_url = response.geturl() if callable(getattr(response, "geturl", None)) else None
            if isinstance(final_url, str) and final_url and not url_has_domain(final_url, *TWITTER_HOSTS):
                logger.warning("Rejected redirected article URL from untrusted host: %s", final_url)
                return {}
            raw = read_limited_response_bytes(response, article_url, max_bytes=MAX_TEXT_FETCH_BYTES)
            page = decode_text_bytes(raw, response.headers.get_content_charset())
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError, VideoSummaryError):
        return {}

    title = meta_content(page, "og:title") or meta_content(page, "twitter:title") or html_title(page)
    description = meta_content(page, "og:description") or meta_content(page, "twitter:description")
    return {
        "title": clean_text(title or ""),
        "description": clean_text(description or ""),
    }


def tweet_text(data: dict[str, Any]) -> str:
    note_result = nested_get(data, ("note_tweet", "note_tweet_results", "result"))
    for source in (note_result, data):
        if isinstance(source, dict):
            for field in ("full_text", "text"):
                value = source.get(field)
                if isinstance(value, str) and value.strip():
                    return value

    card_text = card_summary(data.get("card"))
    if card_text:
        return card_text

    article_text = article_summary(data)
    if article_text:
        return article_text

    return ""


def article_summary(value: Any) -> str:
    candidates: list[str] = []
    collect_article_strings(value, candidates)
    return "\n".join(dict.fromkeys(clean_text(item) for item in candidates if clean_text(item)))


def _article_children(value: dict[str, Any]) -> Iterator[Any]:
    # Syndication and GraphQL may embed a complete, unrelated status here.
    for key, child in value.items():
        field = str(key).replace("_", "").lower()
        if field == "quote" or field.startswith(("quoted", "retweetedstatus", "retweetedtweet")):
            continue
        yield child


def collect_article_strings(value: Any, candidates: list[str]) -> None:
    if isinstance(value, dict):
        typename = str(value.get("__typename") or value.get("type") or "").lower()
        looks_like_article = "article" in typename or any(key in value for key in ("article", "article_results", "cover_media"))
        for key in ("title", "subtitle", "description", "text", "body", "content"):
            item = value.get(key)
            if looks_like_article and isinstance(item, str) and item.strip():
                candidates.append(item)
        for item in _article_children(value):
            collect_article_strings(item, candidates)
    elif isinstance(value, list):
        for item in value:
            collect_article_strings(item, candidates)


def card_summary(card: Any) -> str:
    if not isinstance(card, dict):
        return ""
    values = card.get("binding_values") or card.get("bindingValues") or {}
    if isinstance(values, list):
        values = {item.get("key"): item.get("value") for item in values if isinstance(item, dict)}
    if not isinstance(values, dict):
        return ""
    parts: list[str] = []
    for key in ("title", "description", "card_url"):
        value = values.get(key)
        text = binding_value_text(value)
        if text and (key != "card_url" or "/i/article/" in text):
            parts.append(text)
    return "\n".join(parts)


def binding_value_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("string_value", "scribe_key", "url", "expanded_url"):
            item = value.get(key)
            if isinstance(item, str) and item.strip():
                return item
    return ""


def nested_get(data: dict[str, Any], path: tuple[str, ...]) -> Any:
    current: Any = data
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def meta_content(page: str, name: str) -> str | None:
    target = name.lower()
    for match_obj in _META_TAG_RE.finditer(page):
        attrs = match_obj.group(1)
        prop_match = _META_PROP_RE.search(attrs)
        if not prop_match:
            continue
        prop_val = (prop_match.group(1) or prop_match.group(2) or "").strip().lower()
        if prop_val != target:
            continue
        content_match = _META_CONTENT_RE.search(attrs)
        if content_match:
            raw_content = content_match.group(1) if content_match.group(1) is not None else content_match.group(2)
            cleaned = clean_text(raw_content or "")
            if cleaned:
                return cleaned
    return None


def html_title(page: str) -> str | None:
    match_obj = _HTML_TITLE_RE.search(page)
    return clean_text(match_obj.group(1)) if match_obj else None


def article_url_from_error(error: Exception) -> str | None:
    match_obj = _ARTICLE_ERROR_RE.search(str(error))
    return match_obj.group(0) if match_obj else None


def article_url_from_data(value: Any) -> str | None:
    if isinstance(value, str):
        if "/i/article/" in value:
            match_obj = _ARTICLE_URL_RE.search(value)
            if match_obj:
                return match_obj.group(0).replace("http://", "https://", 1)
    elif isinstance(value, dict):
        for item in _article_children(value):
            found = article_url_from_data(item)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = article_url_from_data(item)
            if found:
                return found
    return None


def best_video_url(media_details: list[dict[str, Any]]) -> str | None:
    candidates: list[tuple[int, str]] = []
    for media in media_details:
        video_info = media.get("video_info") if isinstance(media.get("video_info"), dict) else {}
        variants = video_info.get("variants") if isinstance(video_info.get("variants"), list) else []
        for variant in variants:
            if isinstance(variant, dict) and variant.get("content_type") == "video/mp4":
                variant_url = upgrade_https(variant.get("url"), safe_only=True)
                if variant_url:
                    candidates.append((safe_int(variant.get("bitrate")), variant_url))
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[0])[1]


def safe_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def parse_status_id(url: str) -> str | None:
    parsed = urllib.parse.urlparse(url)
    match_obj = re.search(r"/status(?:es)?/(\d+)", parsed.path)
    return match_obj.group(1) if match_obj else None


def canonical_url(status_id: str, screen_name: str | None = None) -> str:
    user = screen_name or "i"
    return f"https://x.com/{urllib.parse.quote(user)}/status/{status_id}"
