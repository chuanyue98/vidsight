from __future__ import annotations

import html as html_module
import http.client
import json
import logging
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable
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
from .cookies import cookie_header, parse_cookie_header
from .htmlblocks import images_from_blocks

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

_AUDIO_CONTENT_TYPES = frozenset({
    "audio/mpeg",
    "audio/mp3",
    "audio/mp4",
    "audio/m4a",
    "audio/x-m4a",
    "audio/aac",
    "audio/ogg",
    "audio/opus",
    "audio/wav",
    "audio/x-wav",
    "audio/flac",
    "audio/webm",
    "application/ogg",
})
_VIDEO_CONTENT_TYPES = frozenset({
    "video/mp4",
    "video/webm",
    "video/ogg",
    "video/quicktime",
    "video/x-flv",
    "video/x-matroska",
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
})

_META_TAG_RE = re.compile(r"<meta\b([^>]*)>", re.I)
_META_KEY_RE = re.compile(r"""(?:property|name)\s*=\s*(?:["']([^"']+)["']|([^\s>]+))""", re.I)
_META_CONTENT_RE = re.compile(r"""content\s*=\s*(?:["']([^"']*)["']|([^\s>]+))""", re.I)
_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.I)
_IMG_ATTR_RE = re.compile(
    r"""(\b(?:src|data-src|data-original|data-actualsrc|data-lazy-src)\s*=\s*)(["'])([^"']+)\2""",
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


def upgrade_https(url: Any, *, safe_only: bool = False) -> str | None:
    """Normalize protocol-relative or http:// URLs to https://."""
    if not isinstance(url, str):
        return None
    cleaned = html_module.unescape(url).strip()
    if not cleaned:
        return None
    if cleaned.startswith("//"):
        cleaned = "https:" + cleaned
    elif cleaned.startswith("http://"):
        cleaned = "https://" + cleaned[len("http://") :]
    if safe_only:
        if not cleaned.startswith("https://"):
            return None
        try:
            check_url_safety(cleaned)
        except VideoSummaryError:
            return None
    return cleaned


def dedupe_images(images: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for img in images:
        if isinstance(img, str):
            trimmed = img.strip()
            if trimmed.startswith(("http://", "https://")) and trimmed not in seen:
                seen.add(trimmed)
                out.append(trimmed)
    return out


def resolve_relative_images(content_html: str, base_url: str) -> str:
    """Resolve relative and protocol-relative image attributes in HTML against *base_url*."""

    def _repl_attr(match_obj: re.Match[str]) -> str:
        prefix, quote, raw_src = match_obj.group(1), match_obj.group(2), match_obj.group(3).strip()
        if raw_src.startswith(("http://", "https://", "data:", "javascript:")):
            return match_obj.group(0)
        if raw_src.startswith("//"):
            return f"{prefix}{quote}https:{raw_src}{quote}"
        resolved = urllib.parse.urljoin(base_url, raw_src)
        return f"{prefix}{quote}{resolved}{quote}"

    return _IMG_TAG_RE.sub(lambda m: _IMG_ATTR_RE.sub(_repl_attr, m.group(0)), content_html)


def safe_external_id(url: str, fallback: str = "webpage") -> str:
    parsed = urllib.parse.urlparse(url)
    slug = (parsed.path or "").strip("/").split("/")[-1]
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", slug)[:64]
    return cleaned or re.sub(r"[^A-Za-z0-9_-]", "", parsed.netloc)[:48] or fallback


def extract_meta_content(page_html: str, key_name: str) -> str | None:
    """Extract the content attribute for a single HTML <meta property|name=...> tag."""
    target = key_name.lower()
    for match_obj in _META_TAG_RE.finditer(page_html or ""):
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
            cleaned = html_module.unescape(raw or "").strip()
            if cleaned:
                return cleaned
    return None


def _normalize_charset(charset: str | None) -> str | None:
    if not charset:
        return None
    cleaned = charset.strip().strip("\"'").lower()
    if not cleaned:
        return None
    if cleaned in ("gb2312", "gbk", "x-gbk", "csgb2312", "cp936"):
        return "gb18030"
    return cleaned


def _get_header_charset(headers: Any) -> str | None:
    if headers is None:
        return None
    if isinstance(headers, str):
        return _normalize_charset(headers)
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


def detect_html_charset(data: bytes, headers_or_charset: Any = None) -> str:
    head = data[:4096].decode("ascii", errors="ignore")
    meta_match = _META_CHARSET_RE.search(head) or _XML_ENCODING_RE.search(head)
    meta_charset = _normalize_charset(meta_match.group(1)) if meta_match else None
    header_charset = _get_header_charset(headers_or_charset)

    if meta_charset and (
        not header_charset or header_charset in ("iso-8859-1", "latin-1", "latin1", "us-ascii")
    ):
        return meta_charset
    return header_charset or meta_charset or "utf-8"


_detect_html_charset = detect_html_charset


def _decompress_bounded(data: bytes, wbits: int, max_bytes: int, url: str) -> bytes:
    decompressor = zlib.decompressobj(wbits)
    head = decompressor.decompress(data, max_bytes + 1)
    remaining = max(0, max_bytes + 1 - len(head))
    tail = decompressor.flush(remaining) if remaining else b""
    out = head + tail
    if len(out) > max_bytes or decompressor.unconsumed_tail:
        raise VideoSummaryError(f"响应内容超过 {max_bytes // 1024 // 1024}MB 大小限制: {url}")
    return out


def decompress_bytes(
    data: bytes,
    content_encoding: str | None,
    *,
    url: str = "",
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
) -> bytes:
    encoding = (content_encoding or "").lower().strip()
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


def _maybe_decompress(data: bytes, headers: Any, url: str, max_bytes: int) -> bytes:
    get_hdr = getattr(headers, "get", None)
    encoding = ""
    if callable(get_hdr):
        raw_enc = get_hdr("Content-Encoding") or get_hdr("content-encoding") or ""
        if isinstance(raw_enc, str):
            encoding = raw_enc.lower().strip()
    return decompress_bytes(data, encoding, url=url, max_bytes=max_bytes)


def _headers_to_lower_dict(headers: Any) -> dict[str, str]:
    if not headers:
        return {}
    if isinstance(headers, dict):
        return {str(k).lower(): str(v) for k, v in headers.items()}
    items_fn = getattr(headers, "items", None)
    if callable(items_fn):
        return {str(k).lower(): str(v) for k, v in items_fn()}
    out: dict[str, str] = {}
    get_fn = getattr(headers, "get", None)
    if callable(get_fn):
        for key in ("Content-Type", "Content-Encoding", "Content-Length", "Location"):
            val = get_fn(key)
            if val:
                out[key.lower()] = str(val)
    return out


def fetch_response(
    url: str,
    *,
    referer: str | None = None,
    headers: dict[str, str] | None = None,
    cookies: str | None = None,
    cookie_platform: str | None = None,
    accept: str = "text/html,application/xhtml+xml,application/json,text/plain,*/*",
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
    timeout: int = 20,
    stream_media_shortcut: bool = False,
    cookie_domains: tuple[str, ...] = (),
    data: bytes | None = None,
) -> tuple[bytes, str, str, dict[str, str]]:
    """Fetch an HTTP(S) resource with pre/post-redirect SSRF and response-size protections."""
    check_url_safety(url)
    all_headers: dict[str, str] = {
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if referer:
        all_headers["Referer"] = referer
    if cookie_platform or cookies:
        cookie_hdr = (
            cookie_header(cookie_platform, cookies)
            if cookie_platform
            else parse_cookie_header(cookies)
        )
        if cookie_hdr:
            all_headers["Cookie"] = cookie_hdr
    if headers:
        all_headers.update(headers)

    request = urllib.request.Request(url, data=data, headers=all_headers)
    try:
        with safe_urlopen(request, timeout=timeout, cookie_domains=cookie_domains) as response:
            geturl = getattr(response, "geturl", None)
            raw_final = geturl() if callable(geturl) else url
            final_url = raw_final if isinstance(raw_final, str) and raw_final else url
            check_url_safety(final_url)
            raw_hdrs = getattr(response, "headers", None)
            resp_headers = _headers_to_lower_dict(raw_hdrs)
            content_type = resp_headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if stream_media_shortcut and (
                content_type.startswith(("audio/", "video/"))
                or content_type in _AUDIO_CONTENT_TYPES
                or content_type in _VIDEO_CONTENT_TYPES
            ):
                return b"", final_url, content_type, resp_headers
            raw_bytes = read_limited_response_bytes(response, final_url, max_bytes=max_bytes)
            raw_bytes = _maybe_decompress(raw_bytes, raw_hdrs or resp_headers, final_url, max_bytes)
            if not resp_headers.get("content-type") and raw_hdrs is not None:
                cs = _get_header_charset(raw_hdrs)
                if cs:
                    resp_headers["content-type"] = f"text/html; charset={cs}"
            return raw_bytes, final_url, content_type, resp_headers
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
    cookie_platform: str | None = None,
    cookie_domains: tuple[str, ...] = (),
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
    timeout: int = 20,
) -> tuple[str, str]:
    """Fetch an HTML page safely (SSRF-checked before & after redirects) and decode it."""
    data, final_url, _, resp_headers = fetch_response(
        url,
        referer=referer,
        headers=headers,
        cookies=cookies,
        cookie_platform=cookie_platform,
        cookie_domains=cookie_domains,
        accept="text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        max_bytes=max_bytes,
        timeout=timeout,
    )
    charset = detect_html_charset(data, resp_headers)
    return decode_text_bytes(data, charset), final_url


def fetch_json_api(
    url: str,
    *,
    referer: str | None = None,
    headers: dict[str, str] | None = None,
    cookies: str | None = None,
    cookie_platform: str | None = None,
    cookie_domains: tuple[str, ...] = (),
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
    timeout: int = 20,
) -> Any:
    """Fetch and parse a JSON endpoint safely (SSRF-checked before & after redirects)."""
    data, final_url, _, resp_headers = fetch_response(
        url,
        referer=referer,
        headers=headers,
        cookies=cookies,
        cookie_platform=cookie_platform,
        cookie_domains=cookie_domains,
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


def parse_duration_seconds(raw: Any) -> int | None:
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


_parse_duration_seconds = parse_duration_seconds


def extract_page_metadata(html_text: str, page_url: str = "") -> dict[str, Any]:
    """Extract OpenGraph, Twitter Card, standard meta, canonical URL, and JSON-LD."""
    soup = BeautifulSoup(html_text or "", "html.parser")
    og: dict[str, str] = {}
    twitter: dict[str, str] = {}
    article_meta: dict[str, str] = {}
    meta_by_name: dict[str, str] = {}
    meta_description = ""
    meta_author = ""

    for tag in soup.find_all("meta"):
        content = tag.get("content")
        if isinstance(content, list):
            content = " ".join(str(x) for x in content)
        if not isinstance(content, str) or not content.strip():
            continue
        val = html_module.unescape(content).strip()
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
        else:
            meta_by_name.setdefault(key, val)
            if key.startswith("article:"):
                subkey = key[8:]
                article_meta.setdefault(subkey, val)
            elif key == "description" and not meta_description:
                meta_description = val
            elif key == "author" and not meta_author:
                meta_author = val

    title_tag = soup.find("title")
    html_title = clean_text(title_tag.get_text(" ", strip=True)) if title_tag else ""
    h1_tag = soup.find("h1")
    h1_title = clean_text(h1_tag.get_text(" ", strip=True)) if h1_tag else ""

    canonical_link = ""
    for link_tag in soup.find_all("link"):
        rels = link_tag.get("rel") or []
        if isinstance(rels, str):
            rels = [rels]
        if any(str(r).lower() == "canonical" for r in rels):
            href = link_tag.get("href")
            if isinstance(href, str) and href.strip():
                canonical_link = _resolve_meta_url(href, page_url)
                if canonical_link:
                    break
    canonical_url = canonical_link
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
        if node.get("image") or node.get("thumbnailUrl"):
            ld_images.extend(_json_ld_images(node.get("image") or node.get("thumbnailUrl"), page_url))
        if not ld_media_url:
            enc = node.get("associatedMedia")
            if isinstance(enc, dict):
                ld_media_url = _resolve_meta_url(enc.get("contentUrl") or enc.get("url"), page_url)
            if not ld_media_url:
                ld_media_url = _resolve_meta_url(
                    node.get("contentUrl") or node.get("embedUrl"), page_url
                )
        if ld_duration is None and node.get("duration") is not None:
            ld_duration = parse_duration_seconds(node.get("duration"))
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

    title = clean_text(og.get("title") or twitter.get("title") or ld_title or html_title or h1_title)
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
        "canonical": canonical_link,
        "canonical_url": canonical_url,
        "site_name": clean_text(og.get("site_name") or ""),
        "published_time": article_meta.get("published_time") or ld_published,
        "media_url": media_url,
        "duration": ld_duration,
        "og": og,
        "twitter": twitter,
        "meta": meta_by_name,
        "json_ld": json_ld_items,
    }


def blocks_to_full_text(blocks: list[dict[str, Any]]) -> str:
    """Flatten text, heading, quote, ocr_text, and code blocks preserving code indentation."""
    parts: list[str] = []
    for block in blocks:
        btype = block.get("type")
        text = block.get("text")
        if btype in ("text", "heading", "quote", "ocr_text") and isinstance(text, str) and text.strip():
            parts.append(clean_text(text))
        elif btype == "code" and isinstance(text, str) and text.strip():
            parts.append(text.strip())
    return "\n\n".join(parts).strip()


def blocks_to_full_sections(blocks: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Group blocks under preceding headings, including quote, code, and ocr_text."""
    sections: list[dict[str, str]] = []
    current_title = ""
    current_parts: list[str] = []

    def flush() -> None:
        text = clean_text("\n".join(current_parts))
        if current_title or text:
            sections.append({"title": current_title, "text": text})

    for block in blocks:
        btype = block.get("type")
        text = block.get("text") or ""
        if btype == "heading":
            flush()
            current_title = str(text)
            current_parts = []
        elif btype in ("text", "quote", "code", "ocr_text") and text:
            current_parts.append(str(text))
    flush()
    return sections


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
    blocks: list[dict[str, Any]] | None = None,
    images: list[str] | None = None,
    text: str = "",
    ocr_if_short: bool = False,
    short_threshold: int = 120,
    max_ocr_images: int = 10,
    referer: str | None = None,
    ocr_fn: Callable[..., str] | None = None,
) -> ContentItem:
    """Build a standardized document ContentItem, running capped OCR when needed."""
    final_blocks = list(blocks) if blocks else []
    if images is not None:
        raw_imgs = list(images)
    else:
        raw_imgs = images_from_blocks(final_blocks)
    final_images = dedupe_images(raw_imgs)

    base_text = (text or "").strip()
    if not base_text and final_blocks:
        base_text = blocks_to_full_text(final_blocks).strip()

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
        sections = blocks_to_full_sections(final_blocks)
        if sections:
            info.metadata["sections"] = sections

    ocr_text = ""
    if final_images and ((ocr_if_short and len(base_text) < short_threshold) or not base_text):
        runner = ocr_fn or maybe_ocr_images
        ocr_text = runner(
            final_images,
            max_images=max_ocr_images,
            referer=referer or source_url,
        )
        if ocr_text:
            final_blocks.append({"type": "ocr_text", "text": ocr_text})

    text_parts: list[str] = []
    if base_text:
        text_parts.append(base_text)
    elif info.title:
        text_parts.append(info.title)
    if ocr_text:
        text_parts.append(ocr_text)
    combined_text = "\n\n".join(part for part in text_parts if part).strip()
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
