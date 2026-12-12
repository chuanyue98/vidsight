from __future__ import annotations

import logging
import re
import urllib.parse
from typing import Any

from core import SubtitleLine, VideoSummaryError, clean_text
from core.net import SafeRedirectHandler, check_url_safety, url_has_domain

from ..base import ContentInfo, ContentItem
from ..browser_html import fetch_public_browser_html
from ..htmlblocks import blocks_to_sections
from ..media_helpers import (
    extract_meta_content,
    fetch_html_page,
    maybe_ocr_images,
    upgrade_https,
)
from . import extract_script_json, ytdlp

logger = logging.getLogger(__name__)

MAX_OCR_IMAGES = 10
_SHORT_CAPTION_THRESHOLD = 120
_IG_PATH_RE = re.compile(r"^/(?:[^/]+/)?(p|reel|reels|tv)/([A-Za-z0-9_-]+)(?:/|$)")


class _SafeRedirectHandler(SafeRedirectHandler):
    def __init__(self) -> None:
        super().__init__(cookie_domains=("instagram.com", "instagr.am"))


def _parse_ig_url(url: str) -> tuple[str, str] | None:
    if not url_has_domain(url, "instagram.com", "instagr.am"):
        return None
    path = urllib.parse.urlparse(url).path or ""
    m = _IG_PATH_RE.match(path)
    return (m.group(1), m.group(2)) if m else None


def match(url: str) -> bool:
    return _parse_ig_url(url) is not None


def _fetch_embed_html(url: str, raw_cookies: str | None = None) -> tuple[str, str]:
    return fetch_html_page(
        url,
        referer="https://www.instagram.com/",
        cookies=raw_cookies,
        cookie_platform="instagram",
        cookie_domains=("instagram.com", "instagr.am"),
    )


def _maybe_ocr(images: list[str], *, referer: str | None = None) -> str:
    return maybe_ocr_images(images, max_images=MAX_OCR_IMAGES, referer=referer)


def _upgrade_https(url: Any) -> str | None:
    return upgrade_https(url, safe_only=True)


def _meta_content(page_html: str, name: str) -> str | None:
    val = extract_meta_content(page_html, name)
    return (clean_text(val) or None) if val else None


def _extract_additional_data(page_html: str) -> dict[str, Any]:
    data = extract_script_json(
        page_html,
        r"window\.__additionalDataLoaded\s*\(\s*[^,]+,\s*",
    )
    if isinstance(data, dict):
        return data
    # Also check newer Polaris / ContextJSON blobs
    data2 = extract_script_json(
        page_html,
        r'"shortcode_media"\s*:\s*',
    )
    if isinstance(data2, dict):
        return {"shortcode_media": data2}
    return {}


def _find_shortcode_media(data: dict[str, Any]) -> dict[str, Any]:
    if not data:
        return {}
    if isinstance(data.get("graphql"), dict) and isinstance(data["graphql"].get("shortcode_media"), dict):
        return data["graphql"]["shortcode_media"]
    if isinstance(data.get("shortcode_media"), dict):
        return data["shortcode_media"]
    if isinstance(data.get("xdt_shortcode_media"), dict):
        return data["xdt_shortcode_media"]
    if isinstance(data.get("items"), list) and data["items"] and isinstance(data["items"][0], dict):
        return data["items"][0]
    return {}


def _best_display_url(node: dict[str, Any]) -> str | None:
    resources = node.get("display_resources")
    if isinstance(resources, list) and resources:
        last = resources[-1]
        if isinstance(last, dict):
            u = _upgrade_https(last.get("src"))
            if u:
                return u
    iv2 = node.get("image_versions2")
    if isinstance(iv2, dict) and isinstance(iv2.get("candidates"), list) and iv2["candidates"]:
        first = iv2["candidates"][0]
        if isinstance(first, dict):
            u = _upgrade_https(first.get("url"))
            if u:
                return u
    return _upgrade_https(node.get("display_url"))


def _slice_balanced_div(text: str, open_pattern: str) -> tuple[int, int] | None:
    open_m = re.search(open_pattern, text, re.I)
    if not open_m:
        return None
    start = open_m.end()
    depth = 1
    end = len(text)
    for tok in re.compile(r"<(/?)div\b", re.I).finditer(text, start):
        depth += -1 if tok.group(1) else 1
        if depth == 0:
            return open_m.start(), tok.end()
    return open_m.start(), end


def _extract_dom_caption(page_html: str) -> str:
    cap_span = _slice_balanced_div(page_html, r'<div[^>]*class="[^"]*\bCaption\b[^"]*"[^>]*>')
    if not cap_span:
        return ""
    raw = page_html[cap_span[0]:cap_span[1]]
    raw = re.sub(r'<a[^>]*class="[^"]*CaptionUsername[^"]*"[^>]*>.*?</a>', "", raw, flags=re.I | re.S)
    while True:
        cc_span = _slice_balanced_div(raw, r'<div[^>]*class="[^"]*CaptionComments[^"]*"[^>]*>')
        if not cc_span:
            break
        raw = raw[:cc_span[0]] + raw[cc_span[1]:]
    return clean_text(raw)


def _extract_dom_images(page_html: str) -> list[str]:
    images: list[str] = []
    for tag_m in re.finditer(r'<img\b([^>]*class="[^"]*EmbeddedMediaImage[^"]*"[^>]*)>', page_html, re.I):
        attrs = tag_m.group(1)
        srcset_m = re.search(r'srcset=["\']([^"\']+)["\']', attrs, re.I)
        best_src: str | None = None
        if srcset_m:
            candidates = [part.strip().split()[0] for part in srcset_m.group(1).split(",") if part.strip()]
            if candidates:
                best_src = _upgrade_https(candidates[-1])
        if not best_src:
            src_m = re.search(r'\bsrc=["\']([^"\']+)["\']', attrs, re.I)
            if src_m:
                best_src = _upgrade_https(src_m.group(1))
        if best_src and best_src not in images:
            images.append(best_src)
    return images


def _ytdlp_instagram(url: str, code: str) -> ContentItem:
    item = ytdlp.extract(url)
    item.platform = "instagram"
    item.info.content_type = "video"
    item.info.external_id = code
    if not item.transcript:
        item.requires_asr = True
    return item


def _extract_from_embed(canonical_url: str, kind: str, code: str, raw_cookies: str | None = None, *, tried_ytdlp: bool) -> ContentItem:
    embed_url = f"https://www.instagram.com/p/{code}/embed/captioned/"
    page_html, _ = _fetch_embed_html(embed_url, raw_cookies)

    media = _find_shortcode_media(_extract_additional_data(page_html))
    return _extract_from_html(page_html, media, canonical_url, kind, code, tried_ytdlp=tried_ytdlp)


def _extract_from_html(
    page_html: str, media: dict[str, Any], canonical_url: str, kind: str, code: str, *, tried_ytdlp: bool
) -> ContentItem:
    owner = media.get("owner") or media.get("user")
    owner_obj = owner if isinstance(owner, dict) else {}
    author = str(owner_obj.get("username") or owner_obj.get("full_name") or "").strip() or None
    if not author:
        user_m = re.search(r'<span[^>]*class="[^"]*UsernameText[^"]*"[^>]*>(.*?)</span>', page_html, re.I | re.S)
        if user_m:
            author = clean_text(user_m.group(1)) or None
    owner_pic = _upgrade_https(owner_obj.get("profile_pic_url"))
    if not owner_pic:
        av_m = re.search(r'<a[^>]*class="[^"]*\bAvatar\b[^"]*"[^>]*>.*?<img[^>]*\bsrc=["\']([^"\']+)["\']', page_html, re.I | re.S)
        if av_m:
            owner_pic = _upgrade_https(av_m.group(1))

    caption = ""
    cap_edges = ((media.get("edge_media_to_caption") or {}).get("edges")) if isinstance(media.get("edge_media_to_caption"), dict) else None
    if isinstance(cap_edges, list) and cap_edges and isinstance(cap_edges[0], dict):
        caption = clean_text(str(((cap_edges[0].get("node") or {}).get("text")) or ""))
    if not caption and isinstance(media.get("caption"), dict):
        caption = clean_text(str(media["caption"].get("text") or ""))
    if not caption:
        caption = _extract_dom_caption(page_html) or (_meta_content(page_html, "og:description") or "")

    images: list[str] = []
    video_url: str | None = None

    # Check carousel (EdgeSidecarToChildren)
    sidecar = media.get("edge_sidecar_to_children") or media.get("EdgeSidecarToChildren")
    sidecar_edges = sidecar.get("edges") if isinstance(sidecar, dict) else None
    if isinstance(sidecar_edges, list):
        for edge in sidecar_edges:
            node = edge.get("node") if isinstance(edge, dict) else None
            if not isinstance(node, dict):
                continue
            if node.get("is_video") and not video_url:
                video_url = _upgrade_https(node.get("video_url"))
            img_src = _best_display_url(node)
            if img_src and img_src not in images:
                images.append(img_src)

    if not video_url:
        video_url = _upgrade_https(media.get("video_url"))
    if not video_url and isinstance(media.get("video_versions"), list) and media["video_versions"]:
        first_vid = media["video_versions"][0]
        if isinstance(first_vid, dict):
            video_url = _upgrade_https(first_vid.get("url"))

    if not images:
        single = _best_display_url(media)
        if single:
            images.append(single)

    if not images:
        images = _extract_dom_images(page_html)
    if not images:
        og_img = _upgrade_https(_meta_content(page_html, "og:image"))
        if og_img:
            images.append(og_img)

    if not video_url:
        vid_tag = (
            re.search(r'<video[^>]*\bsrc=["\']([^"\']+)["\']', page_html, re.I)
            or re.search(r'<video[^>]*>.*?<source[^>]*\bsrc=["\']([^"\']+)["\']', page_html, re.I | re.S)
        )
        if vid_tag:
            video_url = _upgrade_https(vid_tag.group(1))
    if not video_url:
        video_url = _upgrade_https(_meta_content(page_html, "og:video:secure_url") or _meta_content(page_html, "og:video"))

    looks_like_video = bool(
        video_url
        or media.get("is_video")
        or re.search(r'class="[^"]*EmbeddedVideo[^"]*"', page_html, re.I)
    )

    if video_url:
        check_url_safety(video_url)
        title = (caption[:80] if caption else "") or (_meta_content(page_html, "og:title") or f"Instagram {code}")
        info = ContentInfo(
            title=title,
            content_type="video",
            external_id=code,
            author=author,
            owner=author,
            owner_pic=owner_pic,
            description=caption or None,
            pic=images[0] if images else None,
            embed_url=canonical_url,
            metadata={"code": code, "kind": kind},
        )
        return ContentItem(
            platform="instagram",
            info=info,
            source_url=canonical_url,
            media_url=video_url,
            embed_url=canonical_url,
            images=images or None,
            requires_asr=True,
        )

    if looks_like_video and not tried_ytdlp:
        try:
            return _ytdlp_instagram(canonical_url, code)
        except VideoSummaryError:
            pass

    if not caption and not images:
        if not tried_ytdlp:
            try:
                return _ytdlp_instagram(canonical_url, code)
            except VideoSummaryError as exc:
                raise VideoSummaryError(f"未能从 Instagram 页面提取公开内容: {exc}") from exc
        raise VideoSummaryError("未能从 Instagram embed 页面提取公开内容。")

    blocks: list[dict[str, Any]] = []
    for img_src in images:
        blocks.append({"type": "image", "src": img_src})
    for para in caption.splitlines():
        cleaned = clean_text(para)
        if cleaned:
            blocks.append({"type": "text", "text": cleaned})

    need_ocr = bool(images) and (len(caption) < _SHORT_CAPTION_THRESHOLD or len(images) > 1)
    ocr_text = _maybe_ocr(images, referer="https://www.instagram.com/") if need_ocr else ""
    if ocr_text:
        blocks.append({"type": "ocr_text", "text": ocr_text})

    text_parts = [p for p in (caption, ocr_text) if p]
    full_text = "\n\n".join(text_parts).strip()
    title = (caption[:80] if caption else "") or (_meta_content(page_html, "og:title") or f"Instagram {code}")
    if not full_text:
        full_text = title

    info = ContentInfo(
        title=title,
        content_type="note" if images else "post",
        external_id=code,
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=caption or None,
        pic=images[0] if images else None,
        embed_url=canonical_url,
        metadata={"code": code, "kind": kind, "sections": blocks_to_sections(blocks)},
    )
    return ContentItem(
        platform="instagram",
        info=info,
        source_url=canonical_url,
        media_url=canonical_url,
        embed_url=canonical_url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=full_text)] if full_text else None,
        transcript_source="text" if full_text else None,
        requires_asr=False,
    )


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    check_url_safety(url)
    parsed = _parse_ig_url(url)
    if not parsed:
        raise VideoSummaryError("未能识别的 Instagram 链接格式。")
    kind, code = parsed
    canonical_kind = "reel" if kind in ("reel", "reels") else kind
    canonical_url = f"https://www.instagram.com/{canonical_kind}/{code}/"

    if kind in ("reel", "reels", "tv"):
        try:
            return _ytdlp_instagram(url, code)
        except VideoSummaryError as ytdlp_err:
            logger.info("Instagram ytdlp failed (%s), falling back to embed/captioned", ytdlp_err)
            try:
                return _extract_from_embed(canonical_url, kind, code, raw_cookies, tried_ytdlp=True)
            except VideoSummaryError as embed_err:
                raise VideoSummaryError(
                    f"无法解析该 Instagram 视频链接。yt-dlp 错误: {ytdlp_err}; embed 错误: {embed_err}"
                ) from embed_err

    try:
        return _extract_from_embed(canonical_url, kind, code, raw_cookies, tried_ytdlp=False)
    except VideoSummaryError as embed_err:
        try:
            page_html, final_url = fetch_public_browser_html(canonical_url, hosts=("www.instagram.com", "instagram.com"))
            if _parse_ig_url(final_url) != (kind, code):
                raise VideoSummaryError("浏览器没有返回指定帖子页面。")
            post = extract_script_json(page_html, r'"xig_polaris_media"\s*:\s*')
            public_media = post.get("if_not_gated_logged_out") if isinstance(post, dict) else None
            if not isinstance(public_media, dict) or public_media.get("code") != code:
                raise VideoSummaryError("浏览器页面未提供公开帖子内容。")
            return _extract_from_html(page_html, public_media, canonical_url, kind, code, tried_ytdlp=True)
        except VideoSummaryError as browser_err:
            raise VideoSummaryError(
                f"未能从 Instagram 页面提取公开内容: {embed_err}；浏览器回退: {browser_err}"
            ) from browser_err
