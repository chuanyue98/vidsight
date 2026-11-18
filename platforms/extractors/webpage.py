"""Universal fallback webpage extractor and shared HTTP/metadata/block helpers."""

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
)
from core.ocr import ocr_images

from ..base import ContentInfo, ContentItem
from ..cookies import cookie_header
from ..htmlblocks import html_to_blocks

logger = logging.getLogger(__name__)

_STDLIB_URLOPEN = urllib.request.urlopen

_META_CHARSET_RE = re.compile(
    rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9._-]+)""",
    re.I,
)
_BLOCK_PLACEHOLDER_PREFIX = "__VIDSIGHT_RICH_BLOCK_"
_BLOCK_PLACEHOLDER_RE = re.compile(r"(__VIDSIGHT_RICH_BLOCK_\d+__)")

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
_FEED_CONTENT_TYPES = frozenset({
    "application/rss+xml",
    "application/atom+xml",
    "text/rss+xml",
})
_XML_CONTENT_TYPES = frozenset({"application/xml", "text/xml"})
_AUDIO_SUFFIXES = (".mp3", ".m4a", ".aac", ".wav", ".ogg", ".opus", ".flac")
_VIDEO_SUFFIXES = (".mp4", ".mkv", ".webm", ".mov", ".m4v", ".flv", ".m3u8")

_BLOCKED_SHELL_RE = re.compile(
    r"(?:enable javascript|turn javascript on|javascript is required|"
    r"checking your browser|just a moment\.\.\.|verify you are human|"
    r"please sign in|sign in to continue|请先登录|请开启\s*javascript|access denied)",
    re.I,
)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Enforce SSRF checks and strip credentials across cross-host redirects."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        check_url_safety(newurl)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            orig_host = (urllib.parse.urlparse(req.full_url).hostname or "").lower()
            new_host = (urllib.parse.urlparse(newurl).hostname or "").lower()
            if orig_host != new_host:
                redirected.remove_header("Cookie")
                redirected.unredirected_hdrs.pop("Cookie", None)
        return redirected


def _open_url(request: urllib.request.Request, timeout: int = 20) -> Any:
    # Keep direct calls to urllib.request.urlopen when monkeypatched in tests;
    # otherwise enforce pre-connect redirect SSRF checks via _SafeRedirectHandler.
    if urllib.request.urlopen is not _STDLIB_URLOPEN:
        return urllib.request.urlopen(request, timeout=timeout)
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    return opener.open(request, timeout=timeout)


def upgrade_https(url: Any) -> str | None:
    if not isinstance(url, str):
        return None
    stripped = url.strip()
    if not stripped:
        return None
    if stripped.startswith("//"):
        return "https:" + stripped
    if stripped.startswith("http://"):
        return "https://" + stripped[len("http://") :]
    return stripped


def _decompress_bytes(raw: bytes, content_encoding: str | None, max_bytes: int = MAX_TEXT_FETCH_BYTES) -> bytes:
    encoding = (content_encoding or "").strip().lower()
    wbits: int | None = None
    if encoding == "gzip" or (not encoding and raw.startswith(b"\x1f\x8b")):
        wbits = 16 + zlib.MAX_WBITS
    elif encoding == "deflate":
        wbits = zlib.MAX_WBITS
    if wbits is None:
        return raw

    for try_wbits in ([wbits, -zlib.MAX_WBITS] if wbits == zlib.MAX_WBITS else [wbits]):
        try:
            decomp = zlib.decompressobj(try_wbits)
            out = decomp.decompress(raw, max_bytes + 1)
            if len(out) > max_bytes:
                raise VideoSummaryError(f"解压后响应内容超过 {max_bytes // 1024 // 1024}MB 大小限制。")
            return out
        except zlib.error:
            continue
    return raw


def detect_html_charset(raw_bytes: bytes, header_charset: str | None = None) -> str:
    head = raw_bytes[:4096]
    match = _META_CHARSET_RE.search(head)
    meta_charset = match.group(1).decode("ascii", errors="ignore").strip().lower() if match else ""
    hdr = (header_charset or "").strip().lower()
    if meta_charset and (not hdr or hdr in {"iso-8859-1", "latin-1", "us-ascii"}):
        chosen = meta_charset
    else:
        chosen = hdr or meta_charset or "utf-8"
    if chosen in {"gb2312", "gbk", "cp936"}:
        return "gb18030"
    return chosen


def fetch_response(
    url: str,
    *,
    referer: str | None = None,
    headers: dict[str, str] | None = None,
    cookies: str | None = None,
    cookie_platform: str | None = None,
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
    timeout: int = 20,
    stream_media_shortcut: bool = False,
) -> tuple[bytes, str, str, dict[str, str]]:
    """Fetch an HTTP(S) resource with SSRF and response-size protections."""
    check_url_safety(url)
    req_headers: dict[str, str] = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/json,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if referer:
        req_headers["Referer"] = referer
    if cookie_platform or cookies:
        cookie_val = cookie_header(cookie_platform or "generic", cookies)
        if cookie_val:
            req_headers["Cookie"] = cookie_val
    if headers:
        req_headers.update(headers)

    request = urllib.request.Request(url, headers=req_headers)
    try:
        with _open_url(request, timeout=timeout) as response:
            final_url = response.geturl() or url
            check_url_safety(final_url)
            resp_headers = {
                str(k).lower(): str(v)
                for k, v in (response.headers.items() if response.headers else [])
            }
            content_type = resp_headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if stream_media_shortcut and (
                content_type.startswith(("audio/", "video/"))
                or content_type in _AUDIO_CONTENT_TYPES
                or content_type in _VIDEO_CONTENT_TYPES
            ):
                return b"", final_url, content_type, resp_headers
            raw = read_limited_response_bytes(response, final_url, max_bytes=max_bytes)
            raw = _decompress_bytes(raw, resp_headers.get("content-encoding"), max_bytes=max_bytes)
            return raw, final_url, content_type, resp_headers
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
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
    timeout: int = 20,
) -> tuple[str, str]:
    raw, final_url, _, resp_headers = fetch_response(
        url,
        referer=referer,
        headers=headers,
        cookies=cookies,
        cookie_platform=cookie_platform,
        max_bytes=max_bytes,
        timeout=timeout,
    )
    header_ct = resp_headers.get("content-type", "")
    header_charset = None
    m = re.search(r"charset=([^\s;\"']+)", header_ct, re.I)
    if m:
        header_charset = m.group(1)
    charset = detect_html_charset(raw, header_charset)
    return decode_text_bytes(raw, charset), final_url


def fetch_json_api(
    url: str,
    *,
    referer: str | None = None,
    headers: dict[str, str] | None = None,
    cookies: str | None = None,
    cookie_platform: str | None = None,
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
    timeout: int = 20,
) -> Any:
    api_headers = {"Accept": "application/json,text/plain,*/*"}
    if headers:
        api_headers.update(headers)
    raw, _, _, resp_headers = fetch_response(
        url,
        referer=referer,
        headers=api_headers,
        cookies=cookies,
        cookie_platform=cookie_platform,
        max_bytes=max_bytes,
        timeout=timeout,
    )
    header_ct = resp_headers.get("content-type", "")
    m = re.search(r"charset=([^\s;\"']+)", header_ct, re.I)
    charset = m.group(1) if m else "utf-8"
    text = decode_text_bytes(raw, charset)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError(f"接口返回的不是有效 JSON: {url}") from exc


def _flatten_json_ld(node: Any, out: list[dict[str, Any]]) -> None:
    if isinstance(node, list):
        for item in node:
            _flatten_json_ld(item, out)
    elif isinstance(node, dict):
        if "@graph" in node and isinstance(node["@graph"], list):
            _flatten_json_ld(node["@graph"], out)
        out.append(node)


def _first_nonempty(*values: Any) -> str:
    for v in values:
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _json_ld_author_name(author_val: Any) -> str:
    if isinstance(author_val, str):
        return clean_text(author_val)
    if isinstance(author_val, dict):
        return clean_text(str(author_val.get("name") or ""))
    if isinstance(author_val, list):
        names = [_json_ld_author_name(a) for a in author_val]
        return ", ".join(n for n in names if n)
    return ""


def _json_ld_image_url(img_val: Any) -> str:
    if isinstance(img_val, str):
        return img_val.strip()
    if isinstance(img_val, dict):
        return str(img_val.get("url") or img_val.get("contentUrl") or "").strip()
    if isinstance(img_val, list) and img_val:
        return _json_ld_image_url(img_val[0])
    return ""


def extract_page_metadata(html_text: str, page_url: str = "") -> dict[str, Any]:
    """Extract OpenGraph, Twitter Card, standard HTML meta, and JSON-LD fields."""
    soup = BeautifulSoup(html_text or "", "html.parser")
    og: dict[str, str] = {}
    twitter: dict[str, str] = {}
    meta_by_name: dict[str, str] = {}

    for tag in soup.find_all("meta"):
        content = tag.get("content")
        if not isinstance(content, str):
            continue
        content = html_module.unescape(content).strip()
        if not content:
            continue
        prop = (tag.get("property") or "").strip().lower()
        name = (tag.get("name") or "").strip().lower()
        if prop.startswith("og:"):
            og.setdefault(prop[3:], content)
        elif prop:
            meta_by_name.setdefault(prop, content)
        if name.startswith("twitter:"):
            twitter.setdefault(name[8:], content)
        elif name:
            meta_by_name.setdefault(name, content)

    json_ld: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw_json = script.string or script.get_text() or ""
        if not raw_json.strip():
            continue
        try:
            parsed = json.loads(raw_json)
            _flatten_json_ld(parsed, json_ld)
        except json.JSONDecodeError:
            continue

    ld_title = ""
    ld_desc = ""
    ld_author = ""
    ld_image = ""
    for item in json_ld:
        ld_title = ld_title or _first_nonempty(item.get("headline"), item.get("name"))
        ld_desc = ld_desc or _first_nonempty(item.get("description"))
        ld_author = ld_author or _json_ld_author_name(item.get("author"))
        ld_image = ld_image or _json_ld_image_url(item.get("image") or item.get("thumbnailUrl"))

    html_title = clean_text(soup.title.get_text()) if soup.title else ""
    h1 = soup.find("h1")
    h1_text = clean_text(h1.get_text()) if h1 else ""
    canonical_tag = soup.find("link", attrs={"rel": lambda v: v and "canonical" in (v if isinstance(v, list) else [v])})
    canonical = ""
    if canonical_tag and canonical_tag.get("href"):
        canonical = urllib.parse.urljoin(page_url, str(canonical_tag["href"]).strip()) if page_url else str(canonical_tag["href"]).strip()

    raw_image = _first_nonempty(
        og.get("image"),
        og.get("image:secure_url"),
        twitter.get("image"),
        ld_image,
    )
    if raw_image and page_url:
        raw_image = urllib.parse.urljoin(page_url, raw_image)

    return {
        "title": clean_text(_first_nonempty(og.get("title"), twitter.get("title"), ld_title, html_title, h1_text)),
        "description": clean_text(_first_nonempty(og.get("description"), twitter.get("description"), meta_by_name.get("description"), ld_desc)),
        "author": clean_text(_first_nonempty(meta_by_name.get("author"), meta_by_name.get("article:author"), twitter.get("creator"), ld_author)),
        "image": raw_image,
        "canonical": canonical,
        "og": og,
        "twitter": twitter,
        "meta": meta_by_name,
        "json_ld": json_ld,
    }


def _pick_srcset_url(srcset: str) -> str:
    candidates: list[str] = []
    for part in srcset.split(","):
        tokens = part.strip().split()
        if tokens:
            candidates.append(tokens[0])
    return candidates[-1] if candidates else ""


def _resolve_img_src(tag: Any, base_url: str | None) -> str:
    raw = (
        tag.get("data-original")
        or tag.get("data-actualsrc")
        or tag.get("data-src")
        or tag.get("data-lazy-src")
        or tag.get("src")
        or ""
    )
    raw = str(raw).strip()
    if raw.startswith("data:"):
        raw = ""
    if not raw and tag.get("srcset"):
        raw = _pick_srcset_url(str(tag["srcset"]))
    if not raw and tag.parent and getattr(tag.parent, "name", None) == "picture":
        for source in tag.parent.find_all("source"):
            if source.get("srcset"):
                raw = _pick_srcset_url(str(source["srcset"]))
                if raw:
                    break
    raw = str(raw).strip()
    if not raw or raw.startswith("data:"):
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw
    elif base_url and not raw.startswith(("http://", "https://")):
        raw = urllib.parse.urljoin(base_url, raw)
    return raw if raw.startswith(("http://", "https://")) else ""


def _clean_code_text(raw: str) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def rich_html_to_blocks(content_html: str, base_url: str | None = None) -> list[dict[str, Any]]:
    """Convert article HTML to ordered blocks while preserving code, quotes, and resolved images."""
    if not content_html or not content_html.strip():
        return []

    soup = BeautifulSoup(content_html, "html.parser")
    for img in soup.find_all("img"):
        abs_src = _resolve_img_src(img, base_url)
        if abs_src:
            img["src"] = abs_src
            for lazy_attr in ("data-original", "data-actualsrc", "data-src", "data-lazy-src"):
                img.attrs.pop(lazy_attr, None)

    special_blocks: dict[str, dict[str, Any]] = {}
    counter = 0
    for tag in list(soup.find_all(["pre", "blockquote"])):
        if tag.find_parent(["pre", "blockquote"]) is not None:
            continue
        if tag.name == "pre":
            for br in tag.find_all("br"):
                br.replace_with("\n")
            code_text = _clean_code_text(tag.get_text())
            if not code_text:
                tag.decompose()
                continue
            block = {"type": "code", "text": code_text}
        else:
            quote_text = clean_text(tag.get_text(" ", strip=True))
            if not quote_text:
                tag.decompose()
                continue
            block = {"type": "quote", "text": quote_text}

        token = f"{_BLOCK_PLACEHOLDER_PREFIX}{counter}__"
        counter += 1
        special_blocks[token] = block
        placeholder = soup.new_tag("p")
        placeholder.string = token
        tag.replace_with(placeholder)

    raw_blocks = html_to_blocks(str(soup))
    if not special_blocks:
        return raw_blocks

    merged: list[dict[str, Any]] = []
    for block in raw_blocks:
        if block.get("type") == "text" and _BLOCK_PLACEHOLDER_PREFIX in block.get("text", ""):
            parts = _BLOCK_PLACEHOLDER_RE.split(block["text"])
            for part in parts:
                if part in special_blocks:
                    merged.append(special_blocks[part])
                else:
                    cleaned = clean_text(part)
                    if cleaned:
                        merged.append({"type": "text", "text": cleaned})
        else:
            merged.append(block)
    return merged


def blocks_to_full_text(blocks: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for b in blocks:
        btype = b.get("type")
        text = b.get("text")
        if btype in ("text", "heading", "quote", "ocr_text") and isinstance(text, str) and text.strip():
            parts.append(clean_text(text))
        elif btype == "code" and isinstance(text, str) and text.strip():
            parts.append(text.strip())
    return "\n\n".join(parts).strip()


def blocks_to_full_sections(blocks: list[dict[str, Any]]) -> list[dict[str, str]]:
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


def dedupe_images(images: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for img in images:
        if isinstance(img, str) and img.startswith(("http://", "https://")) and img not in seen:
            seen.add(img)
            out.append(img)
    return out


def maybe_ocr_images(
    images: list[str],
    *,
    max_images: int = 10,
    referer: str | None = None,
) -> str:
    safe_urls: list[str] = []
    for img_url in dedupe_images(images)[:max_images]:
        try:
            check_url_safety(img_url)
            safe_urls.append(img_url)
        except VideoSummaryError:
            continue
    if not safe_urls:
        return ""
    with tempfile.TemporaryDirectory(prefix="vidsight-ocr-") as temp_dir:
        try:
            paths = download_images_concurrent(
                safe_urls,
                Path(temp_dir),
                max_workers=min(4, len(safe_urls)),
                referer=referer,
            )
            return ocr_images(paths) if paths else ""
        except Exception:
            logger.warning("OCR failed for %d image(s)", len(safe_urls), exc_info=True)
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
) -> ContentItem:
    block_list = list(blocks or [])
    merged_images = dedupe_images(
        list(images or []) + [b["src"] for b in block_list if b.get("type") == "image" and b.get("src")]
    )
    body_text = text.strip() or blocks_to_full_text(block_list)

    ocr_text = ""
    if merged_images and (not body_text or (ocr_if_short and len(body_text) < short_threshold)):
        ocr_text = maybe_ocr_images(merged_images, max_images=max_ocr_images, referer=referer or source_url)
        if ocr_text:
            block_list.append({"type": "ocr_text", "text": ocr_text})

    text_parts: list[str] = []
    if body_text:
        text_parts.append(body_text)
    elif info.title:
        text_parts.append(info.title)
    if ocr_text:
        text_parts.append(ocr_text)
    full_text = "\n\n".join(p for p in text_parts if p).strip()

    if block_list and "sections" not in info.metadata:
        sections = blocks_to_full_sections(block_list)
        if sections:
            info.metadata["sections"] = sections
    if not info.embed_url:
        info.embed_url = source_url
    if not info.pic and merged_images:
        info.pic = merged_images[0]

    return ContentItem(
        platform=platform,
        info=info,
        source_url=source_url,
        media_url=source_url,
        embed_url=info.embed_url,
        images=merged_images or None,
        blocks=block_list or None,
        transcript=[SubtitleLine(start=0, end=0, text=full_text)] if full_text else [],
        transcript_source="text",
        requires_asr=False,
    )


def safe_external_id(url: str, fallback: str = "webpage") -> str:
    parsed = urllib.parse.urlparse(url)
    slug = (parsed.path or "").strip("/").split("/")[-1]
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", slug)[:64]
    return cleaned or re.sub(r"[^A-Za-z0-9_-]", "", parsed.netloc)[:48] or fallback


def _filename_title(url: str, fallback: str) -> str:
    path = urllib.parse.unquote(urllib.parse.urlparse(url).path or "").rstrip("/")
    name = path.split("/")[-1] if path else ""
    return name or fallback


def _extract_with_trafilatura(html_text: str, page_url: str) -> str:
    try:
        import trafilatura
    except ImportError:
        return ""
    try:
        extracted = trafilatura.extract(
            html_text,
            url=page_url,
            output_format="html",
            include_images=True,
            include_comments=False,
            favor_precision=False,
            include_tables=True,
            include_formatting=True,
        )
        return extracted or ""
    except Exception:
        logger.debug("trafilatura extraction failed for %s", page_url, exc_info=True)
        return ""


def _extract_container_html_bs4(html_text: str) -> str:
    soup = BeautifulSoup(html_text or "", "html.parser")
    for noise in soup.find_all(["script", "style", "noscript", "nav", "header", "footer", "aside"]):
        noise.decompose()

    for selector in (
        "article",
        "main",
        "[role='main']",
        ".post-content",
        ".entry-content",
        ".article-content",
        ".markdown-body",
        "#content",
    ):
        node = soup.select_one(selector)
        if node and len(clean_text(node.get_text(" ", strip=True))) >= 60:
            return str(node)

    best_node = None
    best_len = 0
    for candidate in soup.find_all(["div", "section"]):
        p_text = " ".join(clean_text(p.get_text(" ", strip=True)) for p in candidate.find_all("p", recursive=False))
        if len(p_text) > best_len:
            best_len = len(p_text)
            best_node = candidate
    if best_node is not None and best_len >= 40:
        return str(best_node)

    body = soup.body or soup
    return str(body)


def _find_jsonld_media(meta: dict[str, Any], soup: BeautifulSoup, page_url: str) -> tuple[str | None, str | None]:
    """Return (media_type, media_url) if JSON-LD / OG / HTML5 embeds direct audio or video."""
    for item in meta.get("json_ld") or []:
        raw_type = item.get("@type")
        types = [raw_type] if isinstance(raw_type, str) else (raw_type if isinstance(raw_type, list) else [])
        types_lower = {str(t).lower() for t in types}
        if "audioobject" in types_lower or "podcastepisode" in types_lower:
            assoc = item.get("associatedMedia") if isinstance(item.get("associatedMedia"), dict) else {}
            candidate = _first_nonempty(item.get("contentUrl"), assoc.get("contentUrl"))
            if candidate:
                abs_url = urllib.parse.urljoin(page_url, candidate)
                if abs_url.startswith(("http://", "https://")):
                    return "audio", abs_url
        if "videoobject" in types_lower:
            candidate = _first_nonempty(item.get("contentUrl"))
            if candidate:
                abs_url = urllib.parse.urljoin(page_url, candidate)
                if abs_url.startswith(("http://", "https://")):
                    return "video", abs_url

    og = meta.get("og") or {}
    for key in ("audio:secure_url", "audio:url", "audio"):
        if og.get(key):
            abs_url = urllib.parse.urljoin(page_url, og[key])
            if abs_url.startswith(("http://", "https://")):
                return "audio", abs_url
    for key in ("video:secure_url", "video:url", "video"):
        if og.get(key):
            abs_url = urllib.parse.urljoin(page_url, og[key])
            if abs_url.startswith(("http://", "https://")):
                if abs_url.lower().split("?", 1)[0].endswith(_VIDEO_SUFFIXES):
                    return "video", abs_url

    for tag_name, media_type in (("audio", "audio"), ("video", "video")):
        tag = soup.find(tag_name)
        if tag:
            src = tag.get("src")
            if not src:
                source = tag.find("source")
                src = source.get("src") if source else None
            if isinstance(src, str) and src.strip():
                abs_url = urllib.parse.urljoin(page_url, src.strip())
                if abs_url.startswith(("http://", "https://")):
                    return media_type, abs_url

    return None, None


def _is_empty_or_blocked(text: str, html_text: str, meta: dict[str, Any]) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if len(stripped) < 160 and _BLOCKED_SHELL_RE.search(stripped):
        return True
    # Bare SPA root shells with only a short title-like string and no real sentences
    title = (meta.get("title") or "").strip()
    if len(stripped) < 30 and (not title or stripped == title):
        return True
    if len(stripped) < 80 and ('id="__next"' in html_text or 'id="app"' in html_text or 'id="root"' in html_text) and _BLOCKED_SHELL_RE.search(html_text):
        return True
    return False


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    raw_bytes, final_url, content_type, resp_headers = fetch_response(
        url,
        cookies=raw_cookies,
        stream_media_shortcut=True,
    )
    path_lower = urllib.parse.urlparse(final_url).path.lower()

    if (
        content_type.startswith("audio/")
        or content_type in _AUDIO_CONTENT_TYPES
        or (not content_type and path_lower.endswith(_AUDIO_SUFFIXES))
    ):
        title = _filename_title(final_url, "音频内容")
        info = ContentInfo(
            title=title,
            content_type="audio",
            external_id=safe_external_id(final_url, "audio"),
            embed_url=final_url,
            metadata={"content_type": content_type},
        )
        return ContentItem(
            platform="webpage",
            info=info,
            source_url=final_url,
            media_url=final_url,
            embed_url=final_url,
            requires_asr=True,
        )

    if (
        content_type.startswith("video/")
        or content_type in _VIDEO_CONTENT_TYPES
        or (not content_type and path_lower.endswith(_VIDEO_SUFFIXES))
    ):
        title = _filename_title(final_url, "视频内容")
        info = ContentInfo(
            title=title,
            content_type="video",
            external_id=safe_external_id(final_url, "video"),
            embed_url=final_url,
            metadata={"content_type": content_type},
        )
        return ContentItem(
            platform="webpage",
            info=info,
            source_url=final_url,
            media_url=final_url,
            embed_url=final_url,
            requires_asr=True,
        )

    header_ct = resp_headers.get("content-type", "")
    charset_match = re.search(r"charset=([^\s;\"']+)", header_ct, re.I)
    charset = detect_html_charset(raw_bytes, charset_match.group(1) if charset_match else None)
    text_body = decode_text_bytes(raw_bytes, charset)

    head_lower = text_body[:1024].lstrip().lower()
    if content_type in _FEED_CONTENT_TYPES or (
        content_type in _XML_CONTENT_TYPES
        and ("<rss" in head_lower or "<feed" in head_lower or "<rdf:rdf" in head_lower)
    ):
        from . import podcasts_rss

        return podcasts_rss.extract(final_url)

    # Detect Substack custom domain articles/podcasts
    if 'content="Substack"' in text_body or ("substackcdn.com" in text_body and "_preloads" in text_body):
        from . import global_publishing

        substack_item = global_publishing.try_extract_substack_from_html(text_body, final_url)
        if substack_item is not None:
            return substack_item

    meta = extract_page_metadata(text_body, final_url)
    soup = BeautifulSoup(text_body, "html.parser")

    extracted_html = _extract_with_trafilatura(text_body, final_url)
    blocks = rich_html_to_blocks(extracted_html, base_url=final_url) if extracted_html else []
    body_text = blocks_to_full_text(blocks)

    if len(body_text) < 80:
        fallback_html = _extract_container_html_bs4(text_body)
        fallback_blocks = rich_html_to_blocks(fallback_html, base_url=final_url)
        fallback_text = blocks_to_full_text(fallback_blocks)
        if len(fallback_text) > len(body_text):
            blocks = fallback_blocks
            body_text = fallback_text

    media_type, media_url = _find_jsonld_media(meta, soup, final_url)
    if media_type and media_url and len(body_text) < 150:
        try:
            check_url_safety(media_url)
        except VideoSummaryError:
            media_url = None
        if media_url:
            title = meta.get("title") or _filename_title(final_url, "媒体内容")
            info = ContentInfo(
                title=title,
                content_type=media_type,
                external_id=safe_external_id(final_url),
                author=meta.get("author") or None,
                owner=meta.get("author") or None,
                description=meta.get("description") or None,
                pic=meta.get("image") or None,
                embed_url=final_url,
                metadata={"canonical_url": meta.get("canonical") or final_url},
            )
            return ContentItem(
                platform="webpage",
                info=info,
                source_url=final_url,
                media_url=media_url,
                embed_url=final_url,
                blocks=blocks or None,
                requires_asr=True,
            )

    if _is_empty_or_blocked(body_text, text_body, meta):
        raise VideoSummaryError("暂不支持该链接，或无法从该网页提取公开正文。")

    images = dedupe_images([b["src"] for b in blocks if b.get("type") == "image" and b.get("src")])
    title = meta.get("title") or "网页文章"
    info = ContentInfo(
        title=title,
        content_type="article",
        external_id=safe_external_id(final_url),
        author=meta.get("author") or None,
        owner=meta.get("author") or None,
        description=meta.get("description") or None,
        pic=meta.get("image") or (images[0] if images else None),
        embed_url=final_url,
        metadata={"canonical_url": meta.get("canonical") or final_url},
    )
    return build_document_item(
        "webpage",
        info,
        final_url,
        blocks=blocks,
        images=images,
        text=body_text,
    )
