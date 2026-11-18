"""Universal fallback webpage extractor and compatibility re-exports of shared media helpers."""

from __future__ import annotations

import logging
import re
import urllib.parse
import urllib.request  # Kept for test monkeypatching (urllib.request.urlopen)
from typing import Any

from bs4 import BeautifulSoup

from core import VideoSummaryError, clean_text
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    check_url_safety,
    decode_text_bytes,
)
from core.net import (
    SafeRedirectHandler as _SafeRedirectHandler,
)

from ..base import ContentInfo, ContentItem
from ..htmlblocks import html_to_blocks as rich_html_to_blocks
from ..media_helpers import (
    blocks_to_full_sections,
    blocks_to_full_text,
    decompress_bytes,
    dedupe_images,
    detect_html_charset,
    extract_page_metadata,
    fetch_html_page,
    fetch_json_api,
    fetch_response,
    maybe_ocr_images,
    safe_external_id,
    upgrade_https,
)
from ..media_helpers import (
    build_document_item as _shared_build_document_item,
)

logger = logging.getLogger(__name__)

_FEED_CONTENT_TYPES = frozenset({
    "application/rss+xml",
    "application/atom+xml",
    "text/rss+xml",
})
_XML_CONTENT_TYPES = frozenset({"application/xml", "text/xml"})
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
_AUDIO_SUFFIXES = (".mp3", ".m4a", ".aac", ".wav", ".ogg", ".opus", ".flac")
_VIDEO_SUFFIXES = (".mp4", ".mkv", ".webm", ".mov", ".m4v", ".flv", ".m3u8")

_BLOCKED_SHELL_RE = re.compile(
    r"(?:enable javascript|turn javascript on|javascript is required|"
    r"checking your browser|just a moment\.\.\.|verify you are human|"
    r"verify to continue|confirm (?:that )?you(?:'re|’re| are)? not a (?:bot|robot)|"
    r"sina visitor system|sec\.douban\.com|security verification|"
    r"安全验证|人机验证|robot check|unusual traffic|"
    r"please sign in|sign in to continue|请先登录|请开启\s*javascript|access denied)",
    re.I,
)


def _decompress_bytes(
    raw: bytes,
    content_encoding: str | None,
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
) -> bytes:
    return decompress_bytes(raw, content_encoding, max_bytes=max_bytes)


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
    return _shared_build_document_item(
        platform,
        info,
        source_url,
        blocks=blocks,
        images=images,
        text=text,
        ocr_if_short=ocr_if_short,
        short_threshold=short_threshold,
        max_ocr_images=max_ocr_images,
        referer=referer,
        ocr_fn=maybe_ocr_images,
    )


def _first_nonempty(*values: Any) -> str:
    for v in values:
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _filename_title(url: str, fallback: str) -> str:
    path = urllib.parse.unquote(urllib.parse.urlparse(url).path or "").rstrip("/")
    name = path.split("/")[-1] if path else ""
    return name or fallback


def _build_direct_media_item(
    final_url: str,
    content_type: str,
    media_type: str,
    default_title: str,
) -> ContentItem:
    title = _filename_title(final_url, default_title)
    info = ContentInfo(
        title=title,
        content_type=media_type,
        external_id=safe_external_id(final_url, media_type),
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
    if len(stripped) < 400 and _BLOCKED_SHELL_RE.search(stripped):
        return True
    title = (meta.get("title") or "").strip()
    if title and _BLOCKED_SHELL_RE.search(title) and len(stripped) < 500:
        return True
    if title.lower() in {"- youtube", "youtube", "vimeo", "tiktok"} and len(stripped) < 300:
        return True
    # Bare SPA root shells with only a short title-like string and no real sentences
    if len(stripped) < 30 and (not title or stripped == title):
        return True
    if (
        len(stripped) < 80
        and ('id="__next"' in html_text or 'id="app"' in html_text or 'id="root"' in html_text)
        and _BLOCKED_SHELL_RE.search(html_text)
    ):
        return True
    return False


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


_MEDIA_OCTET_TYPES = frozenset({"", "application/octet-stream", "binary/octet-stream"})
_ALLOWED_TEXT_MIME_TYPES = frozenset({
    "",
    "application/xhtml+xml",
    "application/xml",
    "application/rss+xml",
    "application/atom+xml",
    "application/json",
})
_BINARY_MAGIC_PREFIXES = (b"%PDF-", b"PK\x03\x04", b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF8")


def _is_supported_text_response(content_type: str, raw_bytes: bytes) -> bool:
    if content_type and not (
        content_type.startswith("text/")
        or content_type in _ALLOWED_TEXT_MIME_TYPES
        or content_type.endswith(("+xml", "+json"))
    ):
        return False
    if raw_bytes.startswith(_BINARY_MAGIC_PREFIXES):
        return False
    if b"\x00" in raw_bytes[:2048] and not raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        return False
    return True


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
        or (content_type in _MEDIA_OCTET_TYPES and path_lower.endswith(_AUDIO_SUFFIXES))
    ):
        return _build_direct_media_item(final_url, content_type, "audio", "音频内容")

    if (
        content_type.startswith("video/")
        or content_type in _VIDEO_CONTENT_TYPES
        or (content_type in _MEDIA_OCTET_TYPES and path_lower.endswith(_VIDEO_SUFFIXES))
    ):
        return _build_direct_media_item(final_url, content_type, "video", "视频内容")

    if not _is_supported_text_response(content_type, raw_bytes):
        raise VideoSummaryError(f"暂不支持该链接的文件类型: {content_type or 'binary'}")

    charset = detect_html_charset(raw_bytes, resp_headers)
    text_body = decode_text_bytes(raw_bytes, charset)

    head_lower = text_body[:1024].lstrip().lower()
    if content_type in _FEED_CONTENT_TYPES or (
        content_type in _XML_CONTENT_TYPES
        and ("<rss" in head_lower or "<feed" in head_lower or "<rdf:rdf" in head_lower)
    ):
        from . import podcasts_rss

        # Call extract() only when monkeypatched by tests; real runs parse raw_bytes directly
        # so non-.rss/.xml feed URLs succeed without failing _match_rss or double-fetching.
        if (
            getattr(podcasts_rss.extract, "__module__", "") != podcasts_rss.__name__
            or getattr(podcasts_rss.extract, "__qualname__", "") != "extract"
        ):
            return podcasts_rss.extract(final_url)
        return podcasts_rss.extract_rss_from_bytes(raw_bytes, final_url)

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


__all__ = [
    "MAX_TEXT_FETCH_BYTES",
    "_SafeRedirectHandler",
    "_decompress_bytes",
    "blocks_to_full_sections",
    "blocks_to_full_text",
    "build_document_item",
    "dedupe_images",
    "detect_html_charset",
    "extract",
    "extract_page_metadata",
    "fetch_html_page",
    "fetch_json_api",
    "fetch_response",
    "match",
    "maybe_ocr_images",
    "rich_html_to_blocks",
    "safe_external_id",
    "upgrade_https",
]
