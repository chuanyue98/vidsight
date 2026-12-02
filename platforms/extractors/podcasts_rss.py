"""Extractors for Apple Podcasts and RSS / Atom feeds (single item and collections)."""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

import feedparser

from core import VideoSummaryError, clean_text
from core.net import check_url_safety, url_has_domain

from ..base import ContentInfo, ContentItem
from ..htmlblocks import html_to_blocks as rich_html_to_blocks
from ..media_helpers import (
    blocks_to_full_text,
    fetch_json_api,
    fetch_response,
    safe_external_id,
    upgrade_https,
)
from .webpage import build_document_item

_APPLE_PODCAST_ID_RE = re.compile(r"/id(\d+)")
_AUDIO_ENCLOSURE_EXTS = (".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac")
_MAX_COLLECTION_ITEMS = 50


def _normalize_feed_url(url: str) -> str:
    stripped = url.strip()
    lower = stripped.lower()
    if lower.startswith("feed:https://") or lower.startswith("feed:http://"):
        return stripped[5:]
    if lower.startswith("feed://"):
        return "https://" + stripped[7:]
    return stripped


def _match_apple_podcasts(url: str) -> bool:
    if not url_has_domain(url, "podcasts.apple.com"):
        return False
    parsed = urllib.parse.urlparse(url)
    return _APPLE_PODCAST_ID_RE.search(parsed.path or "") is not None


def _match_rss(url: str) -> bool:
    if url.strip().lower().startswith("feed:"):
        norm = _normalize_feed_url(url)
        parsed = urllib.parse.urlparse(norm)
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    if url_has_domain(url, "feeds.feedburner.com", "feeds2.feedburner.com"):
        return True
    path_lower = (parsed.path or "").lower()
    if "sitemap" in path_lower:
        return False
    return path_lower.endswith((
        ".rss",
        ".atom",
        ".xml",
        "/feed",
        "/feed/",
        "/rss",
        "/rss/",
    ))


def match(url: str) -> bool:
    return _match_apple_podcasts(url) or _match_rss(url)


def match_collection(url: str) -> bool:
    if _match_apple_podcasts(url):
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        return not (qs.get("i") and qs["i"][0].strip())
    return _match_rss(url)


def extract_rss_from_bytes(raw_bytes: bytes, url: str) -> ContentItem:
    """Parse pre-fetched RSS/Atom XML bytes for non-feed URLs discovered via Content-Type."""
    check_url_safety(url)
    parsed = _parse_feed_bytes(raw_bytes)
    return _rss_entry_to_item(parsed.entries[0], parsed.feed, url)


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    if _match_apple_podcasts(url):
        return _extract_apple_podcast(url)
    if _match_rss(url):
        return _extract_rss_single(url)
    raise VideoSummaryError(f"暂不支持该链接: {url}")


def extract_collection(url: str, raw_cookies: str | None = None) -> list[dict[str, Any]]:
    if _match_apple_podcasts(url):
        return _extract_apple_podcast_collection(url)
    if _match_rss(url):
        return _extract_rss_collection(url)
    raise VideoSummaryError(f"不支持的播客/订阅源集合链接: {url}")


# ── Helpers ──────────────────────────────────────────────────────────────────

def _parse_duration_seconds(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)) and raw > 0:
        return int(raw)
    if not isinstance(raw, str):
        return None
    val = raw.strip()
    if not val:
        return None
    if val.isdigit():
        return int(val)
    parts = val.split(":")
    if 2 <= len(parts) <= 3 and all(p.isdigit() for p in parts):
        nums = [int(p) for p in parts]
        if len(nums) == 2:
            return nums[0] * 60 + nums[1]
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    return None


def _fetch_parsed_feed(url: str) -> tuple[Any, str]:
    norm_url = _normalize_feed_url(url)
    raw_bytes, final_url, _, _ = fetch_response(
        norm_url,
        headers={"Accept": "application/rss+xml,application/atom+xml,application/xml,text/xml,*/*"},
    )
    return _parse_feed_bytes(raw_bytes), final_url


def _parse_feed_bytes(raw_bytes: bytes) -> Any:
    # Preserve opaque feed GUIDs (feedparser treats them as relative URLs
    # when given a Content-Location); resolve actual links separately.
    parsed = feedparser.parse(raw_bytes)
    if not parsed.entries:
        raise VideoSummaryError("RSS/Atom 订阅源中没有找到可用条目。")
    return parsed


def _entry_audio_enclosure(entry: Any, feed_url: str) -> str | None:
    candidates: list[tuple[str, str]] = []
    for enc in entry.get("enclosures") or []:
        if isinstance(enc, dict) and enc.get("href"):
            candidates.append((str(enc.get("type") or "").lower(), str(enc["href"]).strip()))
        elif isinstance(enc, dict) and enc.get("url"):
            candidates.append((str(enc.get("type") or "").lower(), str(enc["url"]).strip()))
    for link in entry.get("links") or []:
        if isinstance(link, dict) and link.get("rel") == "enclosure" and link.get("href"):
            candidates.append((str(link.get("type") or "").lower(), str(link["href"]).strip()))

    for mime, href in candidates:
        if not href:
            continue
        resolved = urllib.parse.urljoin(feed_url, href)
        if not resolved.startswith(("http://", "https://")):
            continue
        path_lower = urllib.parse.urlparse(resolved).path.lower()
        if mime.startswith("audio/") or mime == "application/ogg" or path_lower.endswith(_AUDIO_ENCLOSURE_EXTS):
            return resolved
    return None


def _entry_thumbnail(entry: Any, feed: Any) -> str | None:
    for key in ("image", "media_thumbnail"):
        val = entry.get(key)
        if isinstance(val, dict) and val.get("href"):
            return upgrade_https(val["href"], safe_only=True)
        if isinstance(val, dict) and val.get("url"):
            return upgrade_https(val["url"], safe_only=True)
        if isinstance(val, list) and val and isinstance(val[0], dict) and val[0].get("url"):
            return upgrade_https(val[0]["url"], safe_only=True)
    feed_img = feed.get("image") if isinstance(feed, dict) else getattr(feed, "image", None)
    if isinstance(feed_img, dict) and (feed_img.get("href") or feed_img.get("url")):
        return upgrade_https(feed_img.get("href") or feed_img.get("url"), safe_only=True)
    return None


def _entry_body_html(entry: Any) -> str:
    content = entry.get("content")
    if isinstance(content, list) and content:
        first = content[0]
        if isinstance(first, dict) and first.get("value"):
            return str(first["value"])
    summary_detail = entry.get("summary_detail")
    if isinstance(summary_detail, dict) and summary_detail.get("value"):
        return str(summary_detail["value"])
    return str(entry.get("summary") or entry.get("description") or "")


def _safe_entry_link(raw_link: Any, feed_url: str, fallback: str = "") -> str:
    if not isinstance(raw_link, str) or not raw_link.strip():
        return fallback
    resolved = urllib.parse.urljoin(feed_url, raw_link.strip())
    if not resolved.startswith(("http://", "https://")):
        return fallback
    try:
        check_url_safety(resolved)
        return resolved
    except VideoSummaryError:
        return fallback


def _rss_entry_to_item(entry: Any, feed: Any, feed_url: str) -> ContentItem:
    feed_title = clean_text(str(feed.get("title") or "")) or "RSS 订阅"
    entry_title = clean_text(str(entry.get("title") or "")) or feed_title
    entry_link = _safe_entry_link(entry.get("link"), feed_url, fallback=feed_url)
    entry_author = clean_text(str(entry.get("author") or feed.get("author") or "")) or feed_title
    entry_id = str(entry.get("id") or entry.get("guid") or safe_external_id(entry_link, "rss"))
    thumb = _entry_thumbnail(entry, feed)
    body_html = _entry_body_html(entry)
    blocks = rich_html_to_blocks(body_html, base_url=entry_link) if body_html else []
    body_text = blocks_to_full_text(blocks)
    audio_url = _entry_audio_enclosure(entry, feed_url)

    if audio_url:
        check_url_safety(audio_url)
        duration = _parse_duration_seconds(entry.get("itunes_duration"))
        info = ContentInfo(
            title=entry_title,
            content_type="audio",
            external_id=entry_id,
            author=entry_author,
            owner=feed_title,
            description=body_text[:500] or None,
            pic=thumb,
            duration=duration,
            embed_url=entry_link,
            metadata={"feed_url": feed_url, "published": entry.get("published")},
        )
        return ContentItem(
            platform="rss",
            info=info,
            source_url=entry_link,
            media_url=audio_url,
            embed_url=entry_link,
            blocks=blocks or None,
            requires_asr=True,
        )

    if not body_text:
        raise VideoSummaryError("该 RSS/Atom 条目没有可用的正文或音频内容。")

    info = ContentInfo(
        title=entry_title,
        content_type="article",
        external_id=entry_id,
        author=entry_author,
        owner=feed_title,
        description=body_text[:300] or None,
        pic=thumb,
        embed_url=entry_link,
        metadata={"feed_url": feed_url, "published": entry.get("published")},
    )
    return build_document_item("rss", info, entry_link, blocks=blocks, text=body_text)


# ── RSS / Atom Public Entrypoints ────────────────────────────────────────────

def _extract_rss_single(url: str) -> ContentItem:
    parsed, final_url = _fetch_parsed_feed(url)
    feed = getattr(parsed, "feed", {}) or {}
    return _rss_entry_to_item(parsed.entries[0], feed, final_url)


def _extract_rss_collection(url: str) -> list[dict[str, Any]]:
    parsed, final_url = _fetch_parsed_feed(url)
    feed = getattr(parsed, "feed", {}) or {}
    items: list[dict[str, Any]] = []
    for idx, entry in enumerate(parsed.entries[:_MAX_COLLECTION_ITEMS], 1):
        entry_link = _safe_entry_link(entry.get("link"), final_url)
        audio_url = _entry_audio_enclosure(entry, final_url)
        if audio_url:
            try:
                check_url_safety(audio_url)
            except VideoSummaryError:
                audio_url = None
        target_url = entry_link or audio_url
        if not target_url:
            continue
        title = clean_text(str(entry.get("title") or "")) or f"条目 #{idx}"
        items.append({
            "title": title,
            "url": target_url,
            "duration": _parse_duration_seconds(entry.get("itunes_duration")),
            "thumbnail": _entry_thumbnail(entry, feed),
            "platform": "rss",
            "external_id": str(entry.get("id") or entry.get("guid") or safe_external_id(target_url, str(idx))),
        })
    return items


# ── Apple Podcasts ───────────────────────────────────────────────────────────

def _parse_apple_podcast_ids(url: str) -> tuple[str, str | None]:
    parsed = urllib.parse.urlparse(url)
    m = _APPLE_PODCAST_ID_RE.search(parsed.path or "")
    if not m:
        raise VideoSummaryError("未能从 Apple Podcasts 链接中解析节目 ID。")
    pid = m.group(1)
    qs = urllib.parse.parse_qs(parsed.query)
    eid = (qs.get("i") or [None])[0]
    if isinstance(eid, str):
        eid = eid.strip() or None
    return pid, eid


def _lookup_itunes_podcast(pid: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    api_url = f"https://itunes.apple.com/lookup?id={urllib.parse.quote(pid)}&entity=podcastEpisode&limit=50"
    payload = fetch_json_api(api_url)
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list) or not results:
        raise VideoSummaryError(f"未在 Apple Podcasts 找到节目 id{pid}。")

    show: dict[str, Any] = {}
    episodes: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        wtype = item.get("wrapperType")
        kind = item.get("kind")
        if wtype == "collection" or kind == "podcast":
            show = item
        elif wtype == "podcastEpisode" or kind == "podcast-episode":
            episodes.append(item)
    return show, episodes


def _extract_apple_podcast(url: str) -> ContentItem:
    pid, eid = _parse_apple_podcast_ids(url)
    show, episodes = _lookup_itunes_podcast(pid)

    show_name = clean_text(str(show.get("collectionName") or show.get("trackName") or "")) or f"Apple Podcasts #{pid}"
    artist = clean_text(str(show.get("artistName") or "")) or show_name
    show_artwork = upgrade_https(show.get("artworkUrl600") or show.get("artworkUrl100"), safe_only=True)
    feed_url = str(show.get("feedUrl") or "").strip()

    target_ep: dict[str, Any] | None = None
    if eid:
        target_ep = next((ep for ep in episodes if str(ep.get("trackId")) == str(eid)), None)
    elif episodes:
        target_ep = episodes[0]

    if target_ep and target_ep.get("episodeUrl"):
        audio_url = str(target_ep["episodeUrl"]).strip()
        check_url_safety(audio_url)
        ep_id = str(target_ep.get("trackId") or eid or pid)
        ep_title = clean_text(str(target_ep.get("trackName") or "")) or show_name
        notes_raw = str(target_ep.get("description") or target_ep.get("shortDescription") or "")
        blocks = rich_html_to_blocks(notes_raw) if "<" in notes_raw else (
            [{"type": "text", "text": clean_text(notes_raw)}] if clean_text(notes_raw) else []
        )
        notes_text = blocks_to_full_text(blocks) or clean_text(notes_raw)
        duration_ms = target_ep.get("trackTimeMillis")
        duration_sec = (
            int(duration_ms // 1000)
            if not isinstance(duration_ms, bool) and isinstance(duration_ms, (int, float)) and duration_ms > 0
            else None
        )
        pic = upgrade_https(target_ep.get("artworkUrl600") or target_ep.get("artworkUrl160"), safe_only=True) or show_artwork
        source_url = f"https://podcasts.apple.com/podcast/id{pid}?i={ep_id}" if ep_id != pid else url

        info = ContentInfo(
            title=ep_title,
            content_type="audio",
            external_id=ep_id,
            author=artist,
            owner=show_name,
            description=notes_text[:500] or None,
            pic=pic,
            duration=duration_sec,
            embed_url=source_url,
            metadata={"podcast_id": pid, "episode_id": ep_id, "feed_url": feed_url},
        )
        return ContentItem(
            platform="apple_podcasts",
            info=info,
            source_url=source_url,
            media_url=audio_url,
            embed_url=source_url,
            blocks=blocks or None,
            requires_asr=True,
        )

    # Fallback to podcast RSS feedUrl if episode wasn't in iTunes top 50 or lacks episodeUrl
    if feed_url:
        check_url_safety(feed_url)
        parsed, final_feed_url = _fetch_parsed_feed(feed_url)
        feed = getattr(parsed, "feed", {}) or {}
        entries = parsed.entries
        chosen_entry = entries[0] if entries and not eid else None
        if eid:
            for entry in entries:
                entry_id = str(entry.get("id") or "").strip()
                link = urllib.parse.urlsplit(str(entry.get("link") or ""))
                if entry_id in (eid, f"ep-{eid}") or eid in urllib.parse.parse_qs(link.query).get("i", []):
                    chosen_entry = entry
                    break
            if chosen_entry is None and target_ep and target_ep.get("trackName"):
                target_title = clean_text(str(target_ep["trackName"])).casefold()
                matches = [
                    entry for entry in entries
                    if clean_text(str(entry.get("title") or "")).casefold() == target_title
                ]
                if len(matches) == 1:
                    chosen_entry = matches[0]
        if chosen_entry is None:
            raise VideoSummaryError("Apple Podcasts 的 RSS 中未找到指定单集。")
        item = _rss_entry_to_item(chosen_entry, feed, final_feed_url)
        item.platform = "apple_podcasts"
        if not item.info.pic:
            item.info.pic = show_artwork
        return item

    raise VideoSummaryError("未能从 Apple Podcasts 获取单集音频地址。")


def _extract_apple_podcast_collection(url: str) -> list[dict[str, Any]]:
    pid, _ = _parse_apple_podcast_ids(url)
    show, episodes = _lookup_itunes_podcast(pid)
    show_artwork = upgrade_https(show.get("artworkUrl600") or show.get("artworkUrl100"), safe_only=True)
    feed_url = str(show.get("feedUrl") or "").strip()

    items: list[dict[str, Any]] = []
    for ep in episodes[:_MAX_COLLECTION_ITEMS]:
        ep_id = ep.get("trackId")
        if not ep_id:
            continue
        duration_ms = ep.get("trackTimeMillis")
        duration = (
            int(duration_ms // 1000)
            if not isinstance(duration_ms, bool) and isinstance(duration_ms, (int, float)) and duration_ms > 0
            else None
        )
        items.append({
            "title": clean_text(str(ep.get("trackName") or "")) or f"单集 #{ep_id}",
            "url": f"https://podcasts.apple.com/podcast/id{pid}?i={ep_id}",
            "duration": duration,
            "thumbnail": upgrade_https(ep.get("artworkUrl600") or ep.get("artworkUrl160"), safe_only=True) or show_artwork,
            "platform": "apple_podcasts",
            "external_id": str(ep_id),
        })

    if items:
        return items

    if feed_url:
        check_url_safety(feed_url)
        rss_items = _extract_rss_collection(feed_url)
        for entry in rss_items:
            entry["platform"] = "apple_podcasts"
            if not entry.get("thumbnail"):
                entry["thumbnail"] = show_artwork
        return rss_items

    return []
