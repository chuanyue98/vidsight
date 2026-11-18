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
from pathlib import Path
from typing import Any

from core import SubtitleLine, VideoSummaryError, clean_text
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
from ..htmlblocks import blocks_to_sections, html_to_blocks
from . import ytdlp

logger = logging.getLogger(__name__)

REDDIT_USER_AGENT = "Vidsight/1.0 (https://github.com/chuanyue98/vidsight)"
MAX_OCR_IMAGES = 10
_SHORT_TEXT_THRESHOLD = 120
_IMAGE_EXT_RE = re.compile(r"\.(?:jpg|jpeg|png|webp|gif)(?:\?|$)", re.I)
_COMMENT_ID_RE = re.compile(r"/(?:comments|gallery)/([A-Za-z0-9]+)")
_SHARE_PATH_RE = re.compile(r"^/r/[^/]+/s/[A-Za-z0-9]+/?$")
_POST_PATH_RE = re.compile(r"^/(?:r/[^/]+|u/[^/]+|user/[^/]+)?/?(?:comments|gallery)/[A-Za-z0-9]+")


class _Redirected(Exception):
    def __init__(self, url: str) -> None:
        self.url = url


class _CaptureRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise _Redirected(newurl)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        next_url = urllib.parse.urljoin(req.full_url, newurl)
        check_url_safety(next_url)
        new_req = super().redirect_request(req, fp, code, msg, headers, next_url)
        if new_req is not None and not url_has_domain(next_url, "reddit.com", "redd.it"):
            new_req.remove_header("Cookie")
            new_req.headers.pop("Cookie", None)
            new_req.unredirected_hdrs.pop("Cookie", None)
        return new_req


def match(url: str) -> bool:
    if not url_has_domain(url, "reddit.com", "redd.it"):
        return False
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if host == "out.reddit.com":
        return False
    path = parsed.path or ""
    if host in ("redd.it", "v.redd.it", "i.redd.it"):
        return bool(path.strip("/"))
    return bool(_POST_PATH_RE.match(path) or _SHARE_PATH_RE.match(path))


def _reddit_headers(raw_cookies: str | None = None, *, accept: str = "application/json") -> dict[str, str]:
    headers = {
        "User-Agent": REDDIT_USER_AGENT,
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.9",
    }
    cookies = cookie_header("reddit", raw_cookies)
    if cookies:
        headers["Cookie"] = cookies
    return headers


def _fetch_text_safe(url: str, headers: dict[str, str]) -> tuple[str, str]:
    check_url_safety(url)
    opener = urllib.request.build_opener(_SafeRedirectHandler)
    req = urllib.request.Request(url, headers=headers)
    try:
        with opener.open(req, timeout=20) as response:
            final_url = response.geturl()
            check_url_safety(final_url)
            raw = read_limited_response_bytes(response, final_url, max_bytes=MAX_TEXT_FETCH_BYTES)
            charset = response.headers.get_content_charset() or "utf-8"
            return decode_text_bytes(raw, charset), final_url
    except VideoSummaryError:
        raise
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"抓取 Reddit 页面失败: HTTP {exc.code} ({url})") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抓取 Reddit 页面失败: {exc.reason} ({url})") from exc
    except Exception as exc:
        raise VideoSummaryError(f"抓取 Reddit 页面失败: {exc}") from exc


def _resolve_redirects(url: str, headers: dict[str, str], max_hops: int = 5) -> str:
    opener = urllib.request.build_opener(_CaptureRedirect)
    current = url
    req_headers = dict(headers)
    for _ in range(max_hops):
        check_url_safety(current)
        if not url_has_domain(current, "reddit.com", "redd.it"):
            req_headers.pop("Cookie", None)
        req = urllib.request.Request(current, headers=req_headers)
        try:
            with opener.open(req, timeout=15) as response:
                final_url = response.geturl()
                check_url_safety(final_url)
                return final_url
        except _Redirected as exc:
            next_url = urllib.parse.urljoin(current, exc.url)
            check_url_safety(next_url)
            current = next_url
            if _COMMENT_ID_RE.search(urllib.parse.urlparse(current).path):
                return current
        except VideoSummaryError:
            raise
        except urllib.error.URLError as exc:
            raise VideoSummaryError(f"Reddit 链接跳转解析失败: {exc.reason}") from exc
        except (TimeoutError, http.client.HTTPException, OSError) as exc:
            raise VideoSummaryError(f"Reddit 链接跳转解析失败: {exc}") from exc
    return current


def _maybe_ocr(images: list[str], *, referer: str | None = None) -> str:
    if not images:
        return ""
    targets = images[:MAX_OCR_IMAGES]
    with tempfile.TemporaryDirectory(prefix="vidsight-reddit-ocr-") as tmp_dir:
        try:
            paths = download_images_concurrent(targets, Path(tmp_dir), referer=referer)
            return ocr_images(paths) if paths else ""
        except Exception:
            logger.warning("OCR failed for Reddit images", exc_info=True)
            return ""


def _upgrade_https(url: str | None) -> str | None:
    if not isinstance(url, str) or not url.strip():
        return None
    cleaned = html_module.unescape(url.strip())
    if cleaned.startswith("//"):
        cleaned = "https:" + cleaned
    elif cleaned.startswith("http://"):
        cleaned = "https://" + cleaned[len("http://") :]
    if not cleaned.startswith("https://"):
        return None
    try:
        check_url_safety(cleaned)
    except VideoSummaryError:
        return None
    return cleaned


def _parse_post_id(url: str) -> str | None:
    parsed = urllib.parse.urlparse(url)
    m = _COMMENT_ID_RE.search(parsed.path)
    if m:
        return m.group(1)
    host = (parsed.hostname or "").lower()
    if host == "redd.it":
        seg = parsed.path.strip("/").split("/")[0]
        return seg or None
    return None


def _canonical_post_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    post_id = _parse_post_id(url)
    path = parsed.path.rstrip("/")
    if post_id and "/gallery/" in path:
        return f"https://www.reddit.com/comments/{post_id}"
    if "/comments/" in path:
        return f"https://www.reddit.com{path}"
    if post_id:
        return f"https://www.reddit.com/comments/{post_id}"
    return f"https://www.reddit.com{path}"


def _blocks_plain_text(blocks: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for block in blocks:
        btype = block.get("type")
        if btype in ("heading", "text", "code", "quote", "ocr_text"):
            text = (block.get("text") or "").strip()
            if text:
                parts.append(text)
    return "\n\n".join(parts).strip()


def _extract_direct_image(url: str) -> ContentItem:
    post_id = urllib.parse.urlparse(url).path.strip("/").split("/")[-1] or "image"
    ocr_text = _maybe_ocr([url], referer="https://www.reddit.com/")
    blocks: list[dict[str, Any]] = [{"type": "image", "src": url}]
    if ocr_text:
        blocks.append({"type": "ocr_text", "text": ocr_text})
    info = ContentInfo(
        title=f"Reddit Image {post_id}",
        content_type="note",
        external_id=post_id,
        pic=url,
        embed_url=url,
        metadata={"post_id": post_id},
    )
    return ContentItem(
        platform="reddit",
        info=info,
        source_url=url,
        media_url=url,
        embed_url=url,
        images=[url],
        blocks=blocks,
        transcript=[SubtitleLine(start=0, end=0, text=ocr_text)] if ocr_text else None,
        transcript_source="text" if ocr_text else None,
        requires_asr=False,
    )


def _extract_gallery_images(post: dict[str, Any]) -> tuple[list[str], list[str]]:
    media_meta = post.get("media_metadata")
    if not isinstance(media_meta, dict) or not media_meta:
        return [], []

    ordered_ids: list[str] = []
    captions: list[str] = []
    gallery_data = post.get("gallery_data")
    if isinstance(gallery_data, dict) and isinstance(gallery_data.get("items"), list):
        for item in gallery_data["items"]:
            if isinstance(item, dict) and item.get("media_id"):
                ordered_ids.append(str(item["media_id"]))
                captions.append(clean_text(str(item.get("caption") or "")))
    if not ordered_ids:
        ordered_ids = [str(k) for k in media_meta.keys()]
        captions = [""] * len(ordered_ids)

    images: list[str] = []
    kept_captions: list[str] = []
    for media_id, caption in zip(ordered_ids, captions):
        meta = media_meta.get(media_id)
        if not isinstance(meta, dict):
            continue
        source = meta.get("s") if isinstance(meta.get("s"), dict) else {}
        candidate = source.get("u") or source.get("gif")
        if not candidate and isinstance(meta.get("p"), list) and meta["p"]:
            last = meta["p"][-1]
            if isinstance(last, dict):
                candidate = last.get("u")
        img_url = _upgrade_https(candidate)
        if img_url:
            images.append(img_url)
            kept_captions.append(caption)
    return images, kept_captions


def _extract_single_image(post: dict[str, Any]) -> str | None:
    dest_url = _upgrade_https(post.get("url_overridden_by_dest") or post.get("url"))
    if dest_url and (_IMAGE_EXT_RE.search(dest_url) or url_has_domain(dest_url, "i.redd.it", "i.imgur.com")):
        return dest_url
    preview = post.get("preview")
    if isinstance(preview, dict) and isinstance(preview.get("images"), list) and preview["images"]:
        first = preview["images"][0]
        if isinstance(first, dict):
            source = first.get("source")
            if isinstance(source, dict):
                return _upgrade_https(source.get("url"))
    return None


def _reddit_video_info(post: dict[str, Any]) -> tuple[str | None, int | None]:
    for key in ("secure_media", "media"):
        media = post.get(key)
        if isinstance(media, dict):
            rv = media.get("reddit_video")
            if isinstance(rv, dict):
                fallback = _upgrade_https(rv.get("fallback_url") or rv.get("hls_url"))
                dur = rv.get("duration")
                duration = int(dur) if isinstance(dur, (int, float)) and not isinstance(dur, bool) and dur > 0 else None
                return fallback, duration
    return None, None


def _collect_comments(
    children: list[Any],
    *,
    depth: int = 0,
    max_top: int = 15,
    max_replies: int = 3,
    max_depth: int = 3,
) -> list[dict[str, Any]]:
    if not isinstance(children, list) or depth > max_depth:
        return []

    valid: list[dict[str, Any]] = []
    for node in children:
        if not isinstance(node, dict) or node.get("kind") != "t1":
            continue
        data = node.get("data")
        if not isinstance(data, dict):
            continue
        author = str(data.get("author") or "").strip()
        if author.lower() == "automoderator":
            continue
        raw_body = str(data.get("body") or "").strip()
        if not raw_body or raw_body in ("[deleted]", "[removed]"):
            continue
        valid.append(data)

    valid.sort(
        key=lambda item: float(item["score"]) if isinstance(item.get("score"), (int, float)) else 0.0,
        reverse=True,
    )
    limit = max_top if depth == 0 else max_replies

    collected: list[dict[str, Any]] = []
    for data in valid[:limit]:
        body_html = data.get("body_html")
        if isinstance(body_html, str) and body_html.strip():
            body_blocks = html_to_blocks(html_module.unescape(body_html))
            body_text = _blocks_plain_text(body_blocks) or clean_text(str(data.get("body") or ""))
        else:
            body_text = clean_text(str(data.get("body") or ""))
        if not body_text:
            continue
        collected.append({
            "author": str(data.get("author") or "[deleted]"),
            "score": int(data.get("score") or 0),
            "depth": depth,
            "body": body_text,
        })
        replies_obj = data.get("replies")
        if isinstance(replies_obj, dict):
            reply_children = (replies_obj.get("data") or {}).get("children") or []
            collected.extend(
                _collect_comments(
                    reply_children,
                    depth=depth + 1,
                    max_top=max_top,
                    max_replies=max_replies,
                    max_depth=max_depth,
                )
            )
    return collected


def _append_comment_blocks(blocks: list[dict[str, Any]], comments: list[dict[str, Any]]) -> None:
    if not comments:
        return
    blocks.append({"type": "heading", "level": 2, "text": f"Top Comments ({len(comments)})"})
    for comment in comments:
        indent = "↳ " * int(comment.get("depth") or 0)
        header = f"{indent}u/{comment['author']} ({comment['score']} points)"
        text = f"{header}\n{comment['body']}"
        blocks.append({"type": "quote" if comment.get("depth") else "text", "text": text})


def _item_from_json(
    payload: Any,
    canonical_url: str,
    post_id: str,
    original_url: str,
) -> ContentItem:
    if not isinstance(payload, list) or not payload:
        raise VideoSummaryError("Reddit API 返回格式无效。")
    post_children = ((payload[0].get("data") or {}).get("children") or []) if isinstance(payload[0], dict) else []
    if not post_children or not isinstance(post_children[0], dict):
        raise VideoSummaryError("未找到 Reddit 帖子内容。")
    post = post_children[0].get("data") or {}
    if not isinstance(post, dict) or not post:
        raise VideoSummaryError("未找到 Reddit 帖子内容。")

    comment_children: list[Any] = []
    if len(payload) > 1 and isinstance(payload[1], dict):
        comment_children = (payload[1].get("data") or {}).get("children") or []

    media_source = post
    crossposts = post.get("crosspost_parent_list")
    if (
        not post.get("is_video")
        and not post.get("is_gallery")
        and not post.get("secure_media")
        and isinstance(crossposts, list)
        and crossposts
        and isinstance(crossposts[0], dict)
    ):
        media_source = crossposts[0]

    title = clean_text(str(post.get("title") or "")) or f"Reddit Post {post_id}"
    author = str(post.get("author") or "") or None
    subreddit = str(post.get("subreddit_name_prefixed") or "").strip()
    score = post.get("score")
    selftext = str(post.get("selftext") or "").strip()
    selftext_html = str(post.get("selftext_html") or "").strip()
    ext_id = str(post.get("id") or post_id)
    thumb = _upgrade_https(post.get("thumbnail"))
    if thumb in ("self", "default", "nsfw", "spoiler", "image"):
        thumb = None

    # 1. Video posts
    fallback_video_url, video_duration = _reddit_video_info(media_source)
    ext_link = _upgrade_https(post.get("url_overridden_by_dest") or post.get("url"))
    is_vreddit = bool(ext_link and url_has_domain(ext_link, "v.redd.it"))
    if media_source.get("is_video") or fallback_video_url or is_vreddit:
        try:
            item = ytdlp.extract(canonical_url)
            item.platform = "reddit"
            item.info.content_type = "video"
            item.info.external_id = ext_id
            item.info.title = item.info.title or title
            item.info.author = item.info.author or author
            item.info.owner = item.info.owner or author
            item.info.description = item.info.description or (clean_text(selftext) or None)
            item.info.pic = item.info.pic or thumb
            item.info.duration = item.info.duration or video_duration
            item.info.embed_url = canonical_url
            item.source_url = canonical_url
            item.embed_url = canonical_url
            if not item.transcript:
                item.requires_asr = True
            return item
        except VideoSummaryError as ytdlp_err:
            if not fallback_video_url:
                raise VideoSummaryError(f"无法提取 Reddit 视频: {ytdlp_err}") from ytdlp_err
            check_url_safety(fallback_video_url)
            info = ContentInfo(
                title=title,
                content_type="video",
                external_id=ext_id,
                author=author,
                owner=author,
                description=clean_text(selftext) or None,
                pic=thumb,
                duration=video_duration,
                embed_url=canonical_url,
                metadata={"subreddit": subreddit, "score": score, "post_id": ext_id},
            )
            return ContentItem(
                platform="reddit",
                info=info,
                source_url=canonical_url,
                media_url=fallback_video_url,
                embed_url=canonical_url,
                requires_asr=True,
            )

    comments = _collect_comments(comment_children)

    # 2. Gallery / Image posts
    gallery_images, gallery_captions = _extract_gallery_images(media_source)
    single_image = _extract_single_image(media_source) if not gallery_images else None
    images = gallery_images or ([single_image] if single_image else [])

    if media_source.get("is_gallery") or media_source.get("post_hint") == "image" or images:
        blocks: list[dict[str, Any]] = []
        if subreddit or author or score is not None:
            meta_parts = [p for p in (subreddit, f"u/{author}" if author else "", f"{score} points" if score is not None else "") if p]
            blocks.append({"type": "text", "text": " | ".join(meta_parts)})
        if selftext_html:
            blocks.extend(html_to_blocks(html_module.unescape(selftext_html)))
        elif selftext:
            for para in selftext.splitlines():
                cleaned_p = clean_text(para)
                if cleaned_p:
                    blocks.append({"type": "text", "text": cleaned_p})

        for idx, img_url in enumerate(images):
            blocks.append({"type": "image", "src": img_url})
            if idx < len(gallery_captions) and gallery_captions[idx]:
                blocks.append({"type": "text", "text": gallery_captions[idx]})

        clean_self = clean_text(selftext)
        ocr_text = _maybe_ocr(images, referer=canonical_url) if images and len(clean_self) < _SHORT_TEXT_THRESHOLD else ""
        if ocr_text:
            blocks.append({"type": "ocr_text", "text": ocr_text})

        _append_comment_blocks(blocks, comments)
        body_text = _blocks_plain_text(blocks)
        full_text = f"{title}\n\n{body_text}".strip() if body_text else title

        info = ContentInfo(
            title=title,
            content_type="note",
            external_id=ext_id,
            author=author,
            owner=author,
            description=clean_self or None,
            pic=images[0] if images else thumb,
            embed_url=canonical_url,
            metadata={
                "subreddit": subreddit,
                "score": score,
                "post_id": ext_id,
                "sections": blocks_to_sections(blocks),
            },
        )
        return ContentItem(
            platform="reddit",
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

    # 3. Text / Link discussion post
    blocks = []
    meta_parts = [p for p in (subreddit, f"u/{author}" if author else "", f"{score} points" if score is not None else "") if p]
    if meta_parts:
        blocks.append({"type": "text", "text": " | ".join(meta_parts)})

    external_url = None
    if not post.get("is_self") and ext_link and not url_has_domain(ext_link, "reddit.com", "redd.it"):
        external_url = ext_link
        blocks.append({"type": "text", "text": f"Link: {external_url}"})

    if selftext_html:
        blocks.extend(html_to_blocks(html_module.unescape(selftext_html)))
    elif selftext:
        for para in selftext.splitlines():
            cleaned_p = clean_text(para)
            if cleaned_p:
                blocks.append({"type": "text", "text": cleaned_p})

    _append_comment_blocks(blocks, comments)
    body_text = _blocks_plain_text(blocks)
    full_text = f"{title}\n\n{body_text}".strip() if body_text else title

    desc_parts = [p for p in (f"Link: {external_url}" if external_url else "", clean_text(selftext)) if p]
    info = ContentInfo(
        title=title,
        content_type="post",
        external_id=ext_id,
        author=author,
        owner=author,
        description="\n".join(desc_parts) if desc_parts else None,
        pic=thumb,
        embed_url=canonical_url,
        metadata={
            "subreddit": subreddit,
            "score": score,
            "post_id": ext_id,
            "external_url": external_url,
            "original_url": original_url,
            "sections": blocks_to_sections(blocks),
        },
    )
    return ContentItem(
        platform="reddit",
        info=info,
        source_url=canonical_url,
        media_url=canonical_url,
        embed_url=canonical_url,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=full_text)] if full_text else None,
        transcript_source="text" if full_text else None,
        requires_asr=False,
    )


def _meta_content(page_html: str, name: str) -> str | None:
    target = name.lower()
    for tag in re.finditer(r"<meta\b([^>]*)>", page_html, re.I):
        attrs = tag.group(1)
        prop_m = re.search(r"""(?:property|name)\s*=\s*(?:["']([^"']+)["']|([^\s>]+))""", attrs, re.I)
        if not prop_m:
            continue
        prop_val = (prop_m.group(1) or prop_m.group(2) or "").strip().lower()
        if prop_val != target:
            continue
        content_m = re.search(r"""content\s*=\s*(?:["']([^"']*)["']|([^\s>]+))""", attrs, re.I)
        if content_m:
            raw = content_m.group(1) if content_m.group(1) is not None else content_m.group(2)
            cleaned = clean_text(raw or "")
            if cleaned:
                return cleaned
    return None


def _slice_balanced_div_at(text: str, start: int) -> tuple[str, int]:
    depth = 1
    end = len(text)
    for tok in re.compile(r"<(/?)div\b", re.I).finditer(text, start):
        depth += -1 if tok.group(1) else 1
        if depth == 0:
            end = tok.start()
            break
    return text[start:end], end


def _extract_from_old_reddit_html(canonical_url: str, post_id: str, headers: dict[str, str]) -> ContentItem:
    old_url = canonical_url.replace("https://www.reddit.com", "https://old.reddit.com", 1)
    html_headers = dict(headers)
    html_headers["Accept"] = "text/html,application/xhtml+xml,*/*;q=0.8"
    page_html, _ = _fetch_text_safe(old_url, html_headers)

    title_m = re.search(r'<a[^>]*class="[^"]*\btitle\b[^"]*"[^>]*>(.*?)</a>', page_html, re.I | re.S)
    title = clean_text(title_m.group(1)) if title_m else (_meta_content(page_html, "og:title") or "")
    author_m = re.search(r'<div[^>]*id="siteTable"[^>]*>.*?<a[^>]*class="[^"]*\bauthor\b[^"]*"[^>]*>(.*?)</a>', page_html, re.I | re.S)
    author = clean_text(author_m.group(1)) if author_m else None

    body_blocks: list[dict[str, Any]] = []
    expando_m = re.search(r'<div[^>]*class="[^"]*\bexpando\b[^"]*"[^>]*>.*?<div[^>]*class="[^"]*\bmd\b[^"]*"[^>]*>', page_html, re.I | re.S)
    if expando_m:
        body_inner, _ = _slice_balanced_div_at(page_html, expando_m.end())
        body_blocks = html_to_blocks(body_inner)

    og_image = _upgrade_https(_meta_content(page_html, "og:image"))
    images = [og_image] if og_image and "redditstatic.com/icon" not in og_image else []

    comment_blocks: list[dict[str, Any]] = []
    comment_area_idx = page_html.find('class="commentarea"')
    if comment_area_idx != -1:
        comment_html = page_html[comment_area_idx:]
        md_open_re = re.compile(r'<div[^>]*class="[^"]*\bmd\b[^"]*"[^>]*>', re.I)
        author_re = re.compile(r'<a[^>]*class="[^"]*\bauthor\b[^"]*"[^>]*>(.*?)</a>', re.I | re.S)
        cursor = 0
        for md_m in md_open_re.finditer(comment_html):
            if len(comment_blocks) >= 15:
                break
            if md_m.start() < cursor:
                continue
            preceding = comment_html[cursor:md_m.start()]
            authors_before = author_re.findall(preceding)
            c_author = clean_text(authors_before[-1]) if authors_before else ""
            c_inner, c_end = _slice_balanced_div_at(comment_html, md_m.end())
            cursor = c_end
            if not c_author or c_author.lower() == "automoderator":
                continue
            c_text = _blocks_plain_text(html_to_blocks(c_inner))
            if not c_text or c_text in ("[deleted]", "[removed]"):
                continue
            comment_blocks.append({"type": "text", "text": f"u/{c_author}\n{c_text}"})

    if not title and not body_blocks and not comment_blocks and not images:
        raise VideoSummaryError("未能从 Reddit 页面提取到公开内容。")

    blocks: list[dict[str, Any]] = []
    blocks.extend(body_blocks)
    for img in images:
        blocks.append({"type": "image", "src": img})
    if comment_blocks:
        blocks.append({"type": "heading", "level": 2, "text": f"Top Comments ({len(comment_blocks)})"})
        blocks.extend(comment_blocks)

    plain = _blocks_plain_text(blocks)
    full_text = f"{title}\n\n{plain}".strip() if plain else title
    content_type = "note" if images and not comment_blocks and not body_blocks else "post"
    info = ContentInfo(
        title=title or f"Reddit Post {post_id}",
        content_type=content_type,
        external_id=post_id,
        author=author,
        owner=author,
        description=_blocks_plain_text(body_blocks) or _meta_content(page_html, "og:description"),
        pic=images[0] if images else None,
        embed_url=canonical_url,
        metadata={"post_id": post_id, "source": "old.reddit.com", "sections": blocks_to_sections(blocks)},
    )
    return ContentItem(
        platform="reddit",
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
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    headers = _reddit_headers(raw_cookies)

    if host == "i.redd.it":
        return _extract_direct_image(url)

    if host == "v.redd.it":
        try:
            item = ytdlp.extract(url)
            item.platform = "reddit"
            item.info.content_type = "video"
            if not item.transcript:
                item.requires_asr = True
            return item
        except VideoSummaryError as ytdlp_err:
            resolved = _resolve_redirects(url, headers)
            if not _COMMENT_ID_RE.search(urllib.parse.urlparse(resolved).path):
                raise VideoSummaryError(f"无法解析 v.redd.it 视频链接: {ytdlp_err}") from ytdlp_err
            url = resolved
            parsed = urllib.parse.urlparse(url)
            host = (parsed.hostname or "").lower()

    if host == "redd.it" or _SHARE_PATH_RE.match(parsed.path or ""):
        resolved = _resolve_redirects(url, headers)
        if _COMMENT_ID_RE.search(urllib.parse.urlparse(resolved).path):
            target_url = resolved
        elif host == "redd.it":
            short_id = parsed.path.strip("/").split("/")[0]
            target_url = f"https://www.reddit.com/comments/{short_id}"
        else:
            target_url = resolved
    else:
        target_url = url

    post_id = _parse_post_id(target_url)
    if not post_id:
        raise VideoSummaryError("未能从 Reddit 链接中识别帖子 ID。")

    canonical_url = _canonical_post_url(target_url)
    json_url = f"{canonical_url.rstrip('/')}.json?raw_json=1"

    try:
        raw_json, _ = _fetch_text_safe(json_url, headers)
        payload = json.loads(raw_json)
        return _item_from_json(payload, canonical_url, post_id, url)
    except (VideoSummaryError, json.JSONDecodeError) as api_err:
        logger.info("Reddit JSON API failed (%s), falling back to old.reddit.com HTML", api_err)
        try:
            return _extract_from_old_reddit_html(canonical_url, post_id, headers)
        except VideoSummaryError as html_err:
            raise VideoSummaryError(
                f"无法解析 Reddit 链接: API 错误 ({api_err}); HTML 回退错误 ({html_err})"
            ) from html_err
