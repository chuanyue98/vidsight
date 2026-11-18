from __future__ import annotations

import gzip
import html as html_module
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any

from core import USER_AGENT, VideoSummaryError, clean_text
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    check_url_safety,
    decode_text_bytes,
    read_limited_response_bytes,
    url_has_domain,
)

from ..base import ContentInfo, ContentItem
from ..cookies import cookie_header
from ..htmlblocks import blocks_to_sections, blocks_to_text, html_to_blocks, images_from_blocks
from . import extract_script_json

__all__ = [
    "match",
    "extract",
    "match_collection",
    "extract_collection",
]

_NEXT_DATA_PREFIX_RE = r'<script[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>'
_LD_JSON_RE = re.compile(
    r'<script[^>]*\btype=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.I | re.S,
)
_META_TAG_RE = re.compile(r"<meta\b([^>]*)>", re.I)
_META_KEY_RE = re.compile(r"""(?:property|name)\s*=\s*(?:["']([^"']+)["']|([^\s>]+))""", re.I)
_META_CONTENT_RE = re.compile(r"""content\s*=\s*(?:["']([^"']*)["']|([^\s>]+))""", re.I)
_TITLE_TAG_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_AUDIO_TAG_RE = re.compile(r"""<audio[^>]*\bsrc\s*=\s*["']([^"']+)["']""", re.I)
_ISO_DUR_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$", re.I)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        check_url_safety(target)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _upgrade_https(url: object) -> str | None:
    if isinstance(url, str):
        cleaned = url.strip()
        if cleaned.startswith("//"):
            return "https:" + cleaned
        if cleaned.startswith("http://"):
            return "https://" + cleaned[len("http://") :]
        return cleaned or None
    return None


def _decode_body(data: bytes, encoding: str | None) -> bytes:
    if not encoding:
        return data
    enc = encoding.lower().strip()
    if enc == "gzip":
        return gzip.decompress(data)
    if enc == "deflate":
        try:
            return zlib.decompress(data)
        except zlib.error:
            return zlib.decompress(data, -zlib.MAX_WBITS)
    return data


def _fetch_html(url: str, raw_cookies: str | None = None) -> tuple[str, str]:
    check_url_safety(url)
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Referer": "https://www.xiaoyuzhoufm.com/",
    }
    cookies = cookie_header("xiaoyuzhou", raw_cookies)
    if cookies:
        headers["Cookie"] = cookies

    opener = urllib.request.build_opener(_SafeRedirectHandler())
    req = urllib.request.Request(url, headers=headers)
    try:
        with opener.open(req, timeout=20) as resp:
            final_url = resp.geturl()
            check_url_safety(final_url)
            raw = read_limited_response_bytes(resp, final_url, max_bytes=MAX_TEXT_FETCH_BYTES)
            decoded = _decode_body(raw, resp.headers.get("Content-Encoding"))
            return decode_text_bytes(decoded, resp.headers.get_content_charset()), final_url
    except VideoSummaryError:
        raise
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"抓取小宇宙页面失败: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抓取小宇宙页面失败: {exc.reason}") from exc
    except (TimeoutError, OSError, zlib.error) as exc:
        raise VideoSummaryError(f"抓取小宇宙页面失败: {exc}") from exc


def _meta_content(page_html: str, key_name: str) -> str | None:
    target = key_name.lower()
    for match_obj in _META_TAG_RE.finditer(page_html):
        attrs = match_obj.group(1)
        key_match = _META_KEY_RE.search(attrs)
        if not key_match:
            continue
        key = (key_match.group(1) or key_match.group(2) or "").strip().lower()
        if key != target:
            continue
        content_match = _META_CONTENT_RE.search(attrs)
        if content_match:
            raw = content_match.group(1) if content_match.group(1) is not None else content_match.group(2)
            return html_module.unescape(raw or "").strip() or None
    return None


def _parse_iso_duration(value: object) -> int | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return int(value)
    if isinstance(value, str):
        m = _ISO_DUR_RE.match(value.strip())
        if m:
            hours = int(m.group(1) or 0)
            minutes = int(m.group(2) or 0)
            seconds = int(float(m.group(3) or 0))
            total = hours * 3600 + minutes * 60 + seconds
            return total if total > 0 else None
    return None


def _extract_json_ld_episode(page_html: str) -> dict[str, Any]:
    for m in _LD_JSON_RE.finditer(page_html):
        raw = html_module.unescape(m.group(1)).strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        candidates = data if isinstance(data, list) else [data]
        for obj in candidates:
            if not isinstance(obj, dict):
                continue
            obj_type = obj.get("@type")
            if obj_type in ("PodcastEpisode", "AudioObject") or obj.get("associatedMedia"):
                return obj
    return {}


def parse_episode_id(url: str) -> str | None:
    match_obj = re.search(r"/episode/([A-Za-z0-9_-]+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None


def parse_podcast_id(url: str) -> str | None:
    match_obj = re.search(r"/podcast/([A-Za-z0-9_-]+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None


def match(url: str) -> bool:
    return url_has_domain(url, "xiaoyuzhoufm.com") and parse_episode_id(url) is not None


def match_collection(url: str) -> bool:
    return url_has_domain(url, "xiaoyuzhoufm.com") and parse_podcast_id(url) is not None


def _extract_image_url(obj: object) -> str | None:
    if isinstance(obj, str):
        return _upgrade_https(obj)
    if isinstance(obj, dict):
        for key in ("largePicUrl", "picUrl", "middlePicUrl", "smallPicUrl", "url"):
            val = _upgrade_https(obj.get(key))
            if val:
                return val
    return None


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    page_html, final_url = _fetch_html(url, raw_cookies=raw_cookies)
    episode_id = parse_episode_id(final_url) or parse_episode_id(url)

    next_data = extract_script_json(page_html, _NEXT_DATA_PREFIX_RE)
    page_props = ((next_data.get("props") or {}).get("pageProps") or {}) if isinstance(next_data, dict) else {}
    episode = page_props.get("episode") if isinstance(page_props.get("episode"), dict) else {}

    title = ""
    author: str | None = None
    owner: str | None = None
    pic: str | None = None
    owner_pic: str | None = None
    duration: int | None = None
    audio_url: str | None = None
    shownotes_html = ""
    fallback_desc = ""

    if episode:
        episode_id = str(episode.get("eid") or episode_id or "")
        title = clean_text(str(episode.get("title") or ""))
        podcast = episode.get("podcast") if isinstance(episode.get("podcast"), dict) else {}
        podcasters = podcast.get("podcasters") if isinstance(podcast.get("podcasters"), list) else []
        podcaster_names = [
            clean_text(str(p.get("nickname") or ""))
            for p in podcasters
            if isinstance(p, dict) and p.get("nickname")
        ]
        podcast_name = clean_text(str(podcast.get("title") or "")) or None
        author = (
            clean_text(str(podcast.get("author") or ""))
            or (" / ".join(n for n in podcaster_names if n))
            or podcast_name
            or None
        )
        owner = podcast_name or author
        pic = _extract_image_url(episode.get("image")) or _extract_image_url(podcast.get("image"))
        owner_pic = _extract_image_url(podcast.get("image"))
        duration = _parse_iso_duration(episode.get("duration"))
        enclosure = episode.get("enclosure") if isinstance(episode.get("enclosure"), dict) else {}
        media = episode.get("media") if isinstance(episode.get("media"), dict) else {}
        media_source = media.get("source") if isinstance(media.get("source"), dict) else {}
        audio_url = _upgrade_https(enclosure.get("url") or media_source.get("url"))
        shownotes_html = str(episode.get("shownotes") or "")
        fallback_desc = clean_text(str(episode.get("description") or ""))

    if not audio_url or not title:
        ld = _extract_json_ld_episode(page_html)
        if ld:
            title = title or clean_text(str(ld.get("name") or ""))
            series = ld.get("partOfSeries") if isinstance(ld.get("partOfSeries"), dict) else {}
            if not owner and series.get("name"):
                owner = clean_text(str(series["name"]))
            if not author:
                author = owner
            assoc = ld.get("associatedMedia") if isinstance(ld.get("associatedMedia"), dict) else {}
            audio_url = audio_url or _upgrade_https(assoc.get("contentUrl") or ld.get("contentUrl"))
            duration = duration or _parse_iso_duration(ld.get("timeRequired") or ld.get("duration"))
            fallback_desc = fallback_desc or clean_text(str(ld.get("description") or ""))

    if not title:
        title = clean_text(str(_meta_content(page_html, "og:title") or ""))
    if not title:
        title_m = _TITLE_TAG_RE.search(page_html)
        title = clean_text(title_m.group(1)) if title_m else ""
    if not pic:
        pic = _upgrade_https(_meta_content(page_html, "og:image"))
    if not fallback_desc:
        fallback_desc = clean_text(
            str(_meta_content(page_html, "og:description") or _meta_content(page_html, "description") or "")
        )
    if not audio_url:
        og_audio = _meta_content(page_html, "og:audio") or _meta_content(page_html, "og:audio:url")
        if og_audio:
            audio_url = _upgrade_https(og_audio)
        else:
            audio_m = _AUDIO_TAG_RE.search(page_html)
            if audio_m:
                audio_url = _upgrade_https(audio_m.group(1))

    if not audio_url:
        raise VideoSummaryError("未能从小宇宙页面中提取到音频播放地址。")
    check_url_safety(audio_url)

    blocks = html_to_blocks(shownotes_html) if shownotes_html.strip() else []
    shownotes_text = blocks_to_text(blocks)
    description = shownotes_text or fallback_desc or None
    if not blocks and description:
        blocks = [{"type": "text", "text": description}]

    images = images_from_blocks(blocks) if blocks else []
    sections = blocks_to_sections(blocks) if blocks else []

    info = ContentInfo(
        title=title or "小宇宙播客",
        content_type="audio",
        external_id=episode_id or "xiaoyuzhou",
        author=author,
        owner=owner,
        owner_pic=owner_pic,
        description=description,
        pic=pic,
        duration=duration,
        embed_url=final_url,
        metadata={
            "eid": episode_id,
            "podcast": owner,
            "sections": sections,
        },
    )
    return ContentItem(
        platform="xiaoyuzhou",
        info=info,
        source_url=final_url,
        media_url=audio_url,
        embed_url=final_url,
        images=images or None,
        blocks=blocks or None,
        requires_asr=True,
    )


def extract_collection(url: str, raw_cookies: str | None = None) -> list[dict[str, Any]]:
    podcast_id = parse_podcast_id(url)
    if not podcast_id:
        raise VideoSummaryError("未能从链接中解析出小宇宙播客 ID。")

    page_html, _ = _fetch_html(url, raw_cookies=raw_cookies)
    next_data = extract_script_json(page_html, _NEXT_DATA_PREFIX_RE)
    if not isinstance(next_data, dict):
        raise VideoSummaryError("未能解析小宇宙播客主页数据（未找到 __NEXT_DATA__）。")

    page_props = (next_data.get("props") or {}).get("pageProps") or {}
    podcast = page_props.get("podcast") if isinstance(page_props.get("podcast"), dict) else {}
    raw_episodes = podcast.get("episodes") or page_props.get("episodes") or []
    if not isinstance(raw_episodes, list):
        return []

    podcast_cover = _extract_image_url(podcast.get("image"))
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ep in raw_episodes:
        if not isinstance(ep, dict):
            continue
        eid = str(ep.get("eid") or ep.get("id") or "").strip()
        if not eid or eid in seen:
            continue
        seen.add(eid)
        ep_url = f"https://www.xiaoyuzhoufm.com/episode/{eid}"
        items.append({
            "title": clean_text(str(ep.get("title") or "")) or f"Episode {eid}",
            "url": ep_url,
            "duration": _parse_iso_duration(ep.get("duration")),
            "thumbnail": _extract_image_url(ep.get("image")) or podcast_cover,
            "platform": "xiaoyuzhou",
            "external_id": eid,
        })
    return items
