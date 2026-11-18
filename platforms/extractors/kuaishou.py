from __future__ import annotations

import gzip
import html as html_module
import logging
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path
from typing import Any

from core import USER_AGENT, SubtitleLine, VideoSummaryError, clean_text
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    check_url_safety,
    decode_text_bytes,
    download_images_concurrent,
    read_limited_response_bytes,
    url_has_domain,
)
from core.ocr import ocr_images

from ..base import ContentInfo, ContentItem
from ..cookies import cookie_header
from . import extract_script_json

logger = logging.getLogger(__name__)

MAX_OCR_IMAGES = 10
_META_TAG_RE = re.compile(r"<meta\b([^>]*)>", re.I)
_META_KEY_RE = re.compile(r"""(?:property|name)\s*=\s*(?:["']([^"']+)["']|([^\s>]+))""", re.I)
_META_CONTENT_RE = re.compile(r"""content\s*=\s*(?:["']([^"']*)["']|([^\s>]+))""", re.I)
_TITLE_TAG_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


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


def _is_short_link(url: str) -> bool:
    return url_has_domain(url, "v.kuaishou.com")


def _parse_photo_id(url: str) -> str | None:
    parsed = urllib.parse.urlparse(url)
    query = urllib.parse.parse_qs(parsed.query)
    if query.get("photoId"):
        return query["photoId"][0]
    m = re.search(r"/(?:short-video|fw/photo|photo|video)/([A-Za-z0-9_-]+)", parsed.path)
    return m.group(1) if m else None


def match(url: str) -> bool:
    if _is_short_link(url):
        return bool(urllib.parse.urlparse(url).path.strip("/"))
    return url_has_domain(url, "kuaishou.com") and _parse_photo_id(url) is not None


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


def _fetch_page(url: str, raw_cookies: str | None = None) -> tuple[str, str]:
    check_url_safety(url)
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Referer": "https://www.kuaishou.com/",
    }
    cookies = cookie_header("kuaishou", raw_cookies)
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
        raise VideoSummaryError(f"抓取快手页面失败: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抓取快手页面失败: {exc.reason}") from exc
    except (TimeoutError, OSError, zlib.error) as exc:
        raise VideoSummaryError(f"抓取快手页面失败: {exc}") from exc


def _extract_embedded_state(page_html: str) -> dict[str, Any]:
    def _normalize(raw: str) -> str:
        return re.sub(r"(?<=[:\[,])\s*undefined(?=\s*[,}\]])", "null", raw)

    for prefix in (
        r"window\.__APOLLO_STATE__\s*=\s*",
        r"window\.__INIT_STATE__\s*=\s*",
        r"window\.INIT_STATE\s*=\s*",
        r"window\.__INITIAL_STATE__\s*=\s*",
    ):
        data = extract_script_json(page_html, prefix)
        if isinstance(data, dict):
            return data
        data = extract_script_json(page_html, prefix, raw_processor=_normalize)
        if isinstance(data, dict):
            return data
    return {}


def _find_photo_and_author(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    photo: dict[str, Any] = {}
    author: dict[str, Any] = {}

    apollo_client = (
        state.get("defaultClient")
        or ((state.get("clients") or {}).get("defaultClient") if isinstance(state.get("clients"), dict) else None)
    )
    if isinstance(apollo_client, dict):
        for key, val in apollo_client.items():
            if not isinstance(val, dict):
                continue
            if key.startswith("VisionVideoDetailPhoto:") and not photo:
                photo = val
            elif key.startswith("VisionVideoDetailAuthor:") and not author:
                author = val
        if not photo:
            for val in apollo_client.values():
                if isinstance(val, dict) and any(
                    k in val for k in ("videoUrl", "photoUrl", "mainMvUrls", "ext_params", "atlas")
                ):
                    photo = val
                    break

    if not photo:
        # Walk INIT_STATE recursively to find a "photo" dict with media fields.
        stack: list[Any] = [state]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                cand = cur.get("photo")
                if isinstance(cand, dict) and any(
                    k in cand for k in ("videoUrl", "photoUrl", "mainMvUrls", "ext_params", "atlas", "caption")
                ):
                    photo = cand
                    if isinstance(cur.get("author"), dict):
                        author = cur["author"]
                    break
                for v in cur.values():
                    if isinstance(v, (dict, list)):
                        stack.append(v)
            elif isinstance(cur, list):
                for item in cur:
                    if isinstance(item, (dict, list)):
                        stack.append(item)

    return photo, author


_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp"})


def _looks_like_image_url(url: str) -> bool:
    path = urllib.parse.urlparse(url).path.lower()
    return any(path.endswith(ext) for ext in _IMAGE_EXTENSIONS)


def _extract_video_url(photo: dict[str, Any]) -> str | None:
    candidates: list[object] = [photo.get("videoUrl")]
    for key in ("mainMvUrls", "mvUrls"):
        items = photo.get(key)
        if isinstance(items, list):
            for entry in items:
                if isinstance(entry, dict):
                    candidates.append(entry.get("url"))
                elif isinstance(entry, str):
                    candidates.append(entry)

    manifest = photo.get("manifest") if isinstance(photo.get("manifest"), dict) else {}
    for aset in manifest.get("adaptationSet") or []:
        if isinstance(aset, dict):
            for rep in aset.get("representation") or []:
                if isinstance(rep, dict):
                    candidates.append(rep.get("url"))

    candidates.append(photo.get("photoUrl"))

    for candidate in candidates:
        upgraded = _upgrade_https(candidate)
        if upgraded and upgraded.startswith(("http://", "https://")) and not _looks_like_image_url(upgraded):
            check_url_safety(upgraded)
            return upgraded
    return None


def _extract_atlas_images(photo: dict[str, Any]) -> list[str]:
    images: list[str] = []
    ext_params = photo.get("ext_params") if isinstance(photo.get("ext_params"), dict) else {}
    atlas = photo.get("atlas") or ext_params.get("atlas") or {}
    if isinstance(atlas, dict):
        cdns = atlas.get("cdn") or atlas.get("cdnList") or []
        cdn_host = ""
        if isinstance(cdns, list) and cdns:
            first_cdn = cdns[0]
            cdn_host = first_cdn.get("cdn") if isinstance(first_cdn, dict) else str(first_cdn)
        elif isinstance(cdns, str):
            cdn_host = cdns
        cdn_host = cdn_host.strip().rstrip("/")
        for entry in atlas.get("list") or []:
            raw_path = entry.get("url") if isinstance(entry, dict) else str(entry or "")
            raw_path = raw_path.strip()
            if not raw_path:
                continue
            if raw_path.startswith(("http://", "https://", "//")):
                url = _upgrade_https(raw_path)
            elif cdn_host:
                prefix = cdn_host if cdn_host.startswith(("http://", "https://")) else f"https://{cdn_host}"
                url = prefix + (raw_path if raw_path.startswith("/") else "/" + raw_path)
            else:
                continue
            if url and url not in images:
                images.append(url)

    for key in ("atlasImages", "imageUrls", "images"):
        items = photo.get(key)
        if isinstance(items, list):
            for entry in items:
                raw_url = entry.get("url") if isinstance(entry, dict) else entry
                upgraded = _upgrade_https(raw_url)
                if upgraded and upgraded.startswith(("http://", "https://")) and upgraded not in images:
                    images.append(upgraded)
    return images


def _extract_cover(photo: dict[str, Any], page_html: str) -> str | None:
    for key in ("coverUrl", "webpCoverUrl"):
        val = _upgrade_https(photo.get(key))
        if val:
            return val
    for key in ("coverUrls", "webpCoverUrls"):
        items = photo.get(key)
        if isinstance(items, list) and items and isinstance(items[0], dict):
            val = _upgrade_https(items[0].get("url"))
            if val:
                return val
    return _upgrade_https(_meta_content(page_html, "og:image"))


def _ocr_image_urls(images: list[str], referer: str) -> str:
    if not images:
        return ""
    safe_urls: list[str] = []
    for img_url in images[:MAX_OCR_IMAGES]:
        try:
            check_url_safety(img_url)
            safe_urls.append(img_url)
        except VideoSummaryError:
            continue
    if not safe_urls:
        return ""
    with tempfile.TemporaryDirectory(prefix="vidsight-kuaishou-ocr-") as temp_dir:
        try:
            paths = download_images_concurrent(safe_urls, Path(temp_dir), max_workers=4, referer=referer)
            return ocr_images(paths) if paths else ""
        except Exception:
            logger.warning("Kuaishou OCR failed", exc_info=True)
            return ""


def _parse_duration(raw_dur: object) -> int | None:
    if isinstance(raw_dur, (int, float)) and not isinstance(raw_dur, bool) and raw_dur > 0:
        val = int(raw_dur)
        return val // 1000 if val >= 1000 else val
    return None


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    page_html, final_url = _fetch_page(url, raw_cookies=raw_cookies)
    photo_id = _parse_photo_id(final_url) or _parse_photo_id(url) or "kuaishou"

    state = _extract_embedded_state(page_html)
    photo, author_obj = _find_photo_and_author(state)

    caption = clean_text(
        str(
            photo.get("caption")
            or _meta_content(page_html, "og:description")
            or _meta_content(page_html, "description")
            or ""
        )
    )
    author = clean_text(
        str(
            author_obj.get("name")
            or photo.get("userName")
            or _meta_content(page_html, "author")
            or ""
        )
    ) or None
    owner_pic = _upgrade_https(author_obj.get("headerUrl") or photo.get("headUrl"))
    cover = _extract_cover(photo, page_html)
    duration = _parse_duration(photo.get("duration"))
    external_id = str(photo.get("id") or photo.get("photoId") or photo_id)

    og_title = clean_text(str(_meta_content(page_html, "og:title") or ""))
    if not og_title:
        title_m = _TITLE_TAG_RE.search(page_html)
        og_title = clean_text(title_m.group(1)) if title_m else ""
    title = caption[:60].strip() if caption else (og_title or f"快手作品 {external_id}")

    atlas_images = _extract_atlas_images(photo)
    video_url = _extract_video_url(photo)
    if not video_url and not atlas_images:
        og_video = _upgrade_https(_meta_content(page_html, "og:video") or _meta_content(page_html, "og:video:url"))
        if og_video:
            check_url_safety(og_video)
            video_url = og_video

    if atlas_images and not video_url:
        blocks: list[dict[str, Any]] = [{"type": "image", "src": src} for src in atlas_images]
        if caption:
            blocks.append({"type": "text", "text": caption})

        ocr_text = ""
        if len(caption) < 120 or len(atlas_images) > 1 or not caption:
            ocr_text = _ocr_image_urls(atlas_images, referer=final_url)
            if ocr_text:
                blocks.append({"type": "ocr_text", "text": ocr_text})

        full_text = "\n\n".join(part for part in (caption, ocr_text) if part).strip() or title
        info = ContentInfo(
            title=title,
            content_type="note",
            external_id=external_id,
            author=author,
            owner=author,
            owner_pic=owner_pic,
            description=caption or None,
            pic=cover or atlas_images[0],
            embed_url=final_url,
            metadata={"photo_id": external_id},
        )
        return ContentItem(
            platform="kuaishou",
            info=info,
            source_url=final_url,
            media_url=final_url,
            embed_url=final_url,
            images=atlas_images,
            blocks=blocks,
            transcript=[SubtitleLine(start=0, end=0, text=full_text)],
            transcript_source="text",
            requires_asr=False,
        )

    if not video_url:
        raise VideoSummaryError("未能从快手页面中提取到视频或图文内容。")

    info = ContentInfo(
        title=title,
        content_type="video",
        external_id=external_id,
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=caption or None,
        pic=cover,
        duration=duration,
        embed_url=final_url,
        metadata={"photo_id": external_id},
    )
    return ContentItem(
        platform="kuaishou",
        info=info,
        source_url=final_url,
        media_url=video_url,
        embed_url=final_url,
        requires_asr=True,
    )
