from __future__ import annotations

import http.client
import json
import logging
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from core import SubtitleLine, VideoSummaryError, clean_text
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    USER_AGENT,
    check_url_safety,
    decode_text_bytes,
    download_images_concurrent,
    read_limited_response_bytes,
    safe_urlopen,
    sanitize_image_suffix,
    stream_download,
)
from core.ocr import ocr_images

from .base import ContentInfo, ContentItem
from .cookies import parse_cookie_header
from .htmlblocks import blocks_to_sections, blocks_to_text, images_from_blocks

logger = logging.getLogger(__name__)

_META_CHARSET_RE = re.compile(
    r"""<meta\b[^>]*\bcharset\s*=\s*["']?\s*([A-Za-z0-9._-]+)""",
    re.I,
)
_XML_ENCODING_RE = re.compile(
    r"""<\?xml\b[^>]*\bencoding\s*=\s*["']([A-Za-z0-9._-]+)["']""",
    re.I,
)
_CONTENT_TYPE_CHARSET_RE = re.compile(r"""charset\s*=\s*["']?\s*([A-Za-z0-9._-]+)""", re.I)
_ISO_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>[\d.]+)S)?)?$",
    re.I,
)

_JSON_LD_TYPES = frozenset({
    "article",
    "newsarticle",
    "blogposting",
    "videoobject",
    "audioobject",
    "podcastepisode",
})


def _normalize_charset(charset: str | None) -> str | None:
    if not charset:
        return None
    cleaned = charset.strip().strip("\"'").lower()
    if not cleaned:
        return None
    if cleaned in ("gb2312", "gbk", "x-gbk", "csgb2312"):
        return "gb18030"
    return cleaned


def _get_header_charset(headers: Any) -> str | None:
    if headers is None:
        return None
    get_cs = getattr(headers, "get_content_charset", None)
    if callable(get_cs):
        cs = get_cs()
        if isinstance(cs, str) and cs.strip():
            return _normalize_charset(cs)
    get_hdr = getattr(headers, "get", None)
    if callable(get_hdr):
        ctype = get_hdr("Content-Type") or get_hdr("content-type")
        if isinstance(ctype, str):
            m = _CONTENT_TYPE_CHARSET_RE.search(ctype)
            if m:
                return _normalize_charset(m.group(1))
    return None


def _detect_html_charset(data: bytes, headers: Any = None) -> str:
    head = data[:4096].decode("ascii", errors="ignore")
    meta_match = _META_CHARSET_RE.search(head) or _XML_ENCODING_RE.search(head)
    meta_charset = _normalize_charset(meta_match.group(1)) if meta_match else None
    header_charset = _get_header_charset(headers)

    if meta_charset and (not header_charset or header_charset in ("iso-8859-1", "latin-1", "latin1")):
        return meta_charset
    return header_charset or meta_charset or "utf-8"


def _decompress_bounded(data: bytes, wbits: int, max_bytes: int, url: str) -> bytes:
    decompressor = zlib.decompressobj(wbits)
    head = decompressor.decompress(data, max_bytes + 1)
    remaining = max(0, max_bytes + 1 - len(head))
    tail = decompressor.flush(remaining) if remaining else b""
    out = head + tail
    if len(out) > max_bytes or decompressor.unconsumed_tail:
        raise VideoSummaryError(f"响应内容超过 {max_bytes // 1024 // 1024}MB 大小限制: {url}")
    return out


def _maybe_decompress(data: bytes, headers: Any, url: str, max_bytes: int) -> bytes:
    get_hdr = getattr(headers, "get", None)
    encoding = ""
    if callable(get_hdr):
        raw_enc = get_hdr("Content-Encoding") or get_hdr("content-encoding") or ""
        if isinstance(raw_enc, str):
            encoding = raw_enc.lower().strip()
    if encoding == "gzip":
        try:
            return _decompress_bounded(data, 16 + zlib.MAX_WBITS, max_bytes, url)
        except zlib.error as exc:
            raise VideoSummaryError(f"响应解压失败: {url}") from exc
    if encoding == "deflate":
        try:
            return _decompress_bounded(data, zlib.MAX_WBITS, max_bytes, url)
        except zlib.error:
            try:
                return _decompress_bounded(data, -zlib.MAX_WBITS, max_bytes, url)
            except zlib.error as exc:
                raise VideoSummaryError(f"响应解压失败: {url}") from exc
    # Also sniff gzip magic bytes in case a mock or server omitted Content-Encoding
    if encoding == "" and data[:2] == b"\x1f\x8b":
        try:
            return _decompress_bounded(data, 16 + zlib.MAX_WBITS, max_bytes, url)
        except zlib.error:
            pass
    return data


def _fetch_bytes(
    url: str,
    *,
    referer: str | None = None,
    headers: dict[str, str] | None = None,
    cookies: str | None = None,
    accept: str = "text/html,application/xhtml+xml,application/json,text/plain,*/*",
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
    timeout: int = 20,
) -> tuple[bytes, Any, str]:
    check_url_safety(url)
    all_headers: dict[str, str] = {
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if referer:
        all_headers["Referer"] = referer
    if cookies:
        cookie_hdr = parse_cookie_header(cookies)
        if cookie_hdr:
            all_headers["Cookie"] = cookie_hdr
    if headers:
        all_headers.update(headers)

    request = urllib.request.Request(url, headers=all_headers)
    try:
        with safe_urlopen(request, timeout=timeout) as response:
            geturl = getattr(response, "geturl", None)
            raw_final = geturl() if callable(geturl) else url
            final_url = raw_final if isinstance(raw_final, str) and raw_final else url
            check_url_safety(final_url)
            raw_bytes = read_limited_response_bytes(response, final_url, max_bytes=max_bytes)
            resp_headers = getattr(response, "headers", None)
            raw_bytes = _maybe_decompress(raw_bytes, resp_headers, final_url, max_bytes)
            return raw_bytes, resp_headers, final_url
    except VideoSummaryError:
        raise
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"请求失败: HTTP {exc.code} {url}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"请求失败: {exc.reason} {url}") from exc
    except (TimeoutError, http.client.HTTPException, OSError) as exc:
        raise VideoSummaryError(f"请求失败: {exc} {url}") from exc


def fetch_html_page(
    url: str,
    *,
    referer: str | None = None,
    headers: dict[str, str] | None = None,
    cookies: str | None = None,
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
    timeout: int = 20,
) -> tuple[str, str]:
    """Fetch an HTML page safely (SSRF-checked before & after redirects) and decode it."""
    data, resp_headers, final_url = _fetch_bytes(
        url,
        referer=referer,
        headers=headers,
        cookies=cookies,
        accept="text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        max_bytes=max_bytes,
        timeout=timeout,
    )
    charset = _detect_html_charset(data, resp_headers)
    return decode_text_bytes(data, charset), final_url


def fetch_json_api(
    url: str,
    *,
    referer: str | None = None,
    headers: dict[str, str] | None = None,
    cookies: str | None = None,
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
    timeout: int = 20,
) -> Any:
    """Fetch and parse a JSON endpoint safely (SSRF-checked before & after redirects)."""
    data, resp_headers, final_url = _fetch_bytes(
        url,
        referer=referer,
        headers=headers,
        cookies=cookies,
        accept="application/json,text/plain,*/*",
        max_bytes=max_bytes,
        timeout=timeout,
    )
    charset = _get_header_charset(resp_headers) or "utf-8"
    text = decode_text_bytes(data, charset)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError(f"接口返回的不是有效 JSON: {final_url}") from exc


def _resolve_meta_url(raw_url: str | None, page_url: str) -> str:
    val = (raw_url or "").strip()
    if not val:
        return ""
    if val.startswith("//"):
        val = "https:" + val
    elif page_url and not val.startswith(("http://", "https://", "data:", "javascript:", "blob:")):
        val = urllib.parse.urljoin(page_url, val)
    return val if val.startswith(("http://", "https://")) else ""


def _parse_json_ld_nodes(payload: Any, found: list[dict[str, Any]]) -> None:
    if isinstance(payload, list):
        for item in payload:
            _parse_json_ld_nodes(item, found)
        return
    if not isinstance(payload, dict):
        return
    graph = payload.get("@graph")
    if isinstance(graph, list):
        _parse_json_ld_nodes(graph, found)
    raw_type = payload.get("@type")
    types = raw_type if isinstance(raw_type, list) else [raw_type]
    normalized_types = {
        str(t).split(":")[-1].split("/")[-1].lower()
        for t in types
        if isinstance(t, str) and t.strip()
    }
    if normalized_types & _JSON_LD_TYPES:
        found.append(payload)


def _json_ld_author(value: Any) -> str:
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, dict):
        return clean_text(str(value.get("name") or ""))
    if isinstance(value, list):
        names = [_json_ld_author(v) for v in value]
        return ", ".join(n for n in names if n)
    return ""


def _json_ld_images(value: Any, page_url: str) -> list[str]:
    urls: list[str] = []
    if isinstance(value, str):
        resolved = _resolve_meta_url(value, page_url)
        if resolved:
            urls.append(resolved)
    elif isinstance(value, dict):
        resolved = _resolve_meta_url(value.get("url") or value.get("contentUrl"), page_url)
        if resolved:
            urls.append(resolved)
    elif isinstance(value, list):
        for item in value:
            urls.extend(_json_ld_images(item, page_url))
    return urls


def _parse_duration_seconds(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)) and raw >= 0:
        return int(raw)
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.isdigit():
        return int(text)
    m = _ISO_DURATION_RE.match(text)
    if not m:
        return None
    days = int(m.group("days") or 0)
    hours = int(m.group("hours") or 0)
    minutes = int(m.group("minutes") or 0)
    seconds = float(m.group("seconds") or 0)
    total = int(days * 86400 + hours * 3600 + minutes * 60 + seconds)
    return total if total > 0 else None


def extract_page_metadata(html_text: str, page_url: str = "") -> dict[str, Any]:
    """Extract OpenGraph, Twitter Card, standard meta, canonical URL, and JSON-LD."""
    soup = BeautifulSoup(html_text or "", "html.parser")
    og: dict[str, str] = {}
    twitter: dict[str, str] = {}
    article_meta: dict[str, str] = {}
    meta_description = ""
    meta_author = ""

    for tag in soup.find_all("meta"):
        content = tag.get("content")
        if isinstance(content, list):
            content = " ".join(str(x) for x in content)
        if not isinstance(content, str) or not content.strip():
            continue
        val = content.strip()
        prop = tag.get("property") or tag.get("name") or ""
        if isinstance(prop, list):
            prop = prop[0] if prop else ""
        key = str(prop).strip().lower()
        if not key:
            continue
        if key.startswith("og:"):
            subkey = key[3:]
            og.setdefault(subkey, val)
        elif key.startswith("twitter:"):
            subkey = key[8:]
            twitter.setdefault(subkey, val)
        elif key.startswith("article:"):
            subkey = key[8:]
            article_meta.setdefault(subkey, val)
        elif key == "description" and not meta_description:
            meta_description = val
        elif key == "author" and not meta_author:
            meta_author = val

    title_tag = soup.find("title")
    html_title = clean_text(title_tag.get_text(" ", strip=True)) if title_tag else ""

    canonical_url = ""
    for link_tag in soup.find_all("link"):
        rels = link_tag.get("rel") or []
        if isinstance(rels, str):
            rels = [rels]
        if any(str(r).lower() == "canonical" for r in rels):
            href = link_tag.get("href")
            if isinstance(href, str) and href.strip():
                canonical_url = _resolve_meta_url(href, page_url)
                if canonical_url:
                    break
    if not canonical_url and og.get("url"):
        canonical_url = _resolve_meta_url(og["url"], page_url)
    if not canonical_url and page_url:
        canonical_url = page_url

    json_ld_items: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)}):
        raw_json = script.string or script.get_text() or ""
        if not raw_json.strip():
            continue
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError:
            continue
        _parse_json_ld_nodes(parsed, json_ld_items)

    ld_title = ""
    ld_desc = ""
    ld_author = ""
    ld_images: list[str] = []
    ld_media_url = ""
    ld_duration: int | None = None
    ld_published = ""

    for node in json_ld_items:
        if not ld_title:
            ld_title = clean_text(str(node.get("headline") or node.get("name") or ""))
        if not ld_desc:
            ld_desc = clean_text(str(node.get("description") or ""))
        if not ld_author and node.get("author"):
            ld_author = _json_ld_author(node.get("author"))
        if node.get("image"):
            ld_images.extend(_json_ld_images(node.get("image"), page_url))
        if not ld_media_url:
            enc = node.get("associatedMedia")
            if isinstance(enc, dict):
                ld_media_url = _resolve_meta_url(enc.get("contentUrl") or enc.get("url"), page_url)
            if not ld_media_url:
                ld_media_url = _resolve_meta_url(
                    node.get("contentUrl") or node.get("embedUrl"), page_url
                )
        if ld_duration is None and node.get("duration") is not None:
            ld_duration = _parse_duration_seconds(node.get("duration"))
        if not ld_published and node.get("datePublished"):
            ld_published = str(node.get("datePublished")).strip()

    images: list[str] = []
    seen_imgs: set[str] = set()
    for candidate in [
        _resolve_meta_url(og.get("image") or og.get("image:secure_url"), page_url),
        _resolve_meta_url(twitter.get("image") or twitter.get("image:src"), page_url),
        *ld_images,
    ]:
        if candidate and candidate not in seen_imgs:
            seen_imgs.add(candidate)
            images.append(candidate)

    title = clean_text(og.get("title") or twitter.get("title") or ld_title or html_title)
    description = clean_text(
        og.get("description") or twitter.get("description") or meta_description or ld_desc
    )
    author = clean_text(
        meta_author or ld_author or article_meta.get("author") or twitter.get("creator") or ""
    )
    media_url = ld_media_url or _resolve_meta_url(
        og.get("audio") or og.get("audio:secure_url") or og.get("video") or og.get("video:secure_url"),
        page_url,
    )

    return {
        "title": title,
        "description": description,
        "author": author,
        "image": images[0] if images else "",
        "images": images,
        "canonical_url": canonical_url,
        "site_name": clean_text(og.get("site_name") or ""),
        "published_time": article_meta.get("published_time") or ld_published,
        "media_url": media_url,
        "duration": ld_duration,
        "og": og,
        "twitter": twitter,
        "json_ld": json_ld_items,
    }


def _download_images_with_headers(
    urls: list[str],
    work_dir: Path,
    *,
    headers: dict[str, str],
    max_workers: int = 4,
) -> list[Path]:
    work_dir.mkdir(parents=True, exist_ok=True)
    dest_map: dict[int, Path] = {}

    def _task(idx: int, img_url: str) -> tuple[int, Path | None]:
        suffix = sanitize_image_suffix(img_url)
        dest = work_dir / f"image_{idx:03d}_{hash(img_url) & 0xFFFFFFFF}{suffix}"
        try:
            stream_download(img_url, dest, headers=headers, timeout=30)
            return idx, dest
        except Exception:
            return idx, None

    with ThreadPoolExecutor(max_workers=min(max_workers, len(urls))) as pool:
        futures = [pool.submit(_task, i, u) for i, u in enumerate(urls)]
        for fut in as_completed(futures):
            idx, path = fut.result()
            if path is not None:
                dest_map[idx] = path
    return [dest_map[i] for i in sorted(dest_map.keys())]


def maybe_ocr_images(
    images: list[str],
    *,
    max_images: int = 10,
    referer: str | None = None,
    headers: dict[str, str] | None = None,
) -> str:
    """Download up to *max_images* safely and run OCR, returning '' on any failure."""
    if not images or max_images <= 0:
        return ""

    safe_urls: list[str] = []
    for raw_url in images:
        if len(safe_urls) >= max_images:
            break
        if not isinstance(raw_url, str) or not raw_url.strip():
            continue
        candidate = raw_url.strip()
        try:
            check_url_safety(candidate)
        except VideoSummaryError:
            logger.warning("Skipping unsafe OCR image URL: %s", candidate)
            continue
        safe_urls.append(candidate)

    if not safe_urls:
        return ""

    try:
        with tempfile.TemporaryDirectory(prefix="vidsight-ocr-") as temp_dir:
            target_dir = Path(temp_dir)
            if headers:
                merged_headers = dict(headers)
                if referer and "Referer" not in merged_headers and "referer" not in merged_headers:
                    merged_headers["Referer"] = referer
                paths = _download_images_with_headers(safe_urls, target_dir, headers=merged_headers)
            else:
                paths = download_images_concurrent(
                    safe_urls, target_dir, referer=referer, raise_on_error=False
                )
            if not paths:
                return ""
            return ocr_images(paths)
    except Exception as exc:
        logger.warning("OCR skipped after failure: %s", exc)
        return ""


def build_document_item(
    platform: str,
    info: ContentInfo,
    source_url: str,
    *,
    blocks: list[dict] | None = None,
    images: list[str] | None = None,
    text: str = "",
    ocr_if_short: bool = False,
    short_threshold: int = 120,
    max_ocr_images: int = 10,
    referer: str | None = None,
) -> ContentItem:
    """Build a standardized document ContentItem, running capped OCR when needed."""
    final_blocks = list(blocks) if blocks else []
    if images is not None:
        final_images = list(dict.fromkeys(u for u in images if isinstance(u, str) and u.strip()))
    else:
        final_images = images_from_blocks(final_blocks)

    base_text = (text or "").strip()
    if not base_text and final_blocks:
        base_text = blocks_to_text(final_blocks).strip()

    if not final_blocks:
        if base_text:
            final_blocks.append({"type": "text", "text": base_text})
        for img_url in final_images:
            final_blocks.append({"type": "image", "src": img_url})

    if not info.pic and final_images:
        info.pic = final_images[0]
    if not info.embed_url:
        info.embed_url = source_url
    if isinstance(info.metadata, dict) and "sections" not in info.metadata:
        sections = blocks_to_sections(final_blocks)
        if sections:
            info.metadata["sections"] = sections

    ocr_text = ""
    if final_images and ((ocr_if_short and len(base_text) < short_threshold) or not base_text):
        ocr_text = maybe_ocr_images(
            final_images,
            max_images=max_ocr_images,
            referer=referer,
        )
        if ocr_text:
            final_blocks.append({"type": "ocr_text", "text": ocr_text})

    text_parts = [part for part in (base_text, ocr_text) if part]
    combined_text = "\n\n".join(text_parts).strip()
    transcript = [SubtitleLine(start=0, end=0, text=combined_text)] if combined_text else []

    return ContentItem(
        platform=platform,
        info=info,
        source_url=source_url,
        media_url=source_url,
        embed_url=info.embed_url or source_url,
        images=final_images or None,
        blocks=final_blocks or None,
        transcript=transcript,
        transcript_source="text",
        requires_asr=False,
    )
