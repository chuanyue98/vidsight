from __future__ import annotations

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
    USER_AGENT,
    check_url_safety,
    decode_text_bytes,
    download_images_concurrent,
    read_limited_response_bytes,
    url_has_domain,
)
from core.ocr import ocr_images

from ..base import ContentInfo, ContentItem
from ..htmlblocks import blocks_to_sections, blocks_to_text, html_to_blocks
from . import ytdlp

logger = logging.getLogger(__name__)

MAX_OCR_IMAGES = 10
_SHORT_TEXT_THRESHOLD = 120

MASTODON_HOSTS = frozenset({
    "mastodon.social",
    "mstdn.social",
    "fosstodon.org",
    "hachyderm.io",
    "mas.to",
    "techhub.social",
    "infosec.exchange",
    "chaos.social",
    "fediscience.org",
    "pawoo.net",
    "bgme.me",
    "cmx.im",
    "mastodon.online",
    "mastodon.world",
    "mastodon.cloud",
    "universeodon.com",
    "social.coop",
    "c.im",
    "kolektiva.social",
    "defcon.social",
    "journa.host",
})

_NON_MASTODON_DOMAINS = (
    "youtube.com", "youtu.be", "tiktok.com", "threads.net", "threads.com",
    "instagram.com", "instagr.am", "medium.com", "substack.com", "github.com",
    "gist.github.com", "x.com", "twitter.com", "vxtwitter.com", "fixupx.com",
    "fxtwitter.com", "reddit.com", "redd.it", "bilibili.com", "douyin.com",
    "xiaohongshu.com", "zhihu.com", "weibo.com", "bsky.app", "news.ycombinator.com",
)

_BSKY_POST_RE = re.compile(r"^/profile/([^/]+)/post/([^/?#]+)(?:/|$)")
_MASTO_AT_RE = re.compile(r"^/@([^/]+)/(\d+)/?$")
_MASTO_USERS_RE = re.compile(r"^/users/([^/]+)/statuses/(\d+)/?$")
_THREADS_POST_RE = re.compile(r"^/@([^/]+)/post/([A-Za-z0-9_-]+)(?:/|$)")
_THREADS_T_RE = re.compile(r"^/t/([A-Za-z0-9_-]+)(?:/|$)")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        next_url = urllib.parse.urljoin(req.full_url, newurl)
        check_url_safety(next_url)
        return super().redirect_request(req, fp, code, msg, headers, next_url)


def _fetch_text_safe(
    url: str,
    *,
    accept: str = "text/html,application/json,*/*;q=0.8",
) -> tuple[str, str]:
    check_url_safety(url)
    opener = urllib.request.build_opener(_SafeRedirectHandler)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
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
        raise VideoSummaryError(f"抓取 Fediverse 内容失败: HTTP {exc.code} ({url})") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抓取 Fediverse 内容失败: {exc.reason} ({url})") from exc
    except Exception as exc:
        raise VideoSummaryError(f"抓取 Fediverse 内容失败: {exc}") from exc


def _fetch_json(url: str) -> Any:
    raw, _ = _fetch_text_safe(url, accept="application/json,text/plain,*/*")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError(f"接口返回了无效 JSON ({url})") from exc


def _maybe_ocr(images: list[str], *, referer: str | None = None) -> str:
    if not images:
        return ""
    targets = images[:MAX_OCR_IMAGES]
    with tempfile.TemporaryDirectory(prefix="vidsight-fedi-ocr-") as tmp_dir:
        try:
            paths = download_images_concurrent(targets, Path(tmp_dir), referer=referer)
            return ocr_images(paths) if paths else ""
        except Exception:
            logger.warning("OCR failed for fediverse images", exc_info=True)
            return ""


def _upgrade_https(url: str | None) -> str | None:
    if not isinstance(url, str) or not url.strip():
        return None
    cleaned = url.strip()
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


def _blocks_plain_text(blocks: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for blk in blocks:
        if blk.get("type") in ("heading", "text", "quote", "code", "ocr_text"):
            txt = (blk.get("text") or "").strip()
            if txt:
                parts.append(txt)
    return "\n\n".join(parts).strip()


def _parse_bluesky(url: str) -> tuple[str, str] | None:
    if not url_has_domain(url, "bsky.app"):
        return None
    m = _BSKY_POST_RE.match(urllib.parse.urlparse(url).path or "")
    return (m.group(1), m.group(2)) if m else None


def _parse_threads(url: str) -> tuple[str | None, str] | None:
    if not url_has_domain(url, "threads.net", "threads.com"):
        return None
    path = urllib.parse.urlparse(url).path or ""
    m = _THREADS_POST_RE.match(path)
    if m:
        return m.group(1), m.group(2)
    m2 = _THREADS_T_RE.match(path)
    if m2:
        return None, m2.group(1)
    return None


def _parse_mastodon(url: str) -> tuple[str, str, str, str] | None:
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        return None
    if url_has_domain(url, *_NON_MASTODON_DOMAINS):
        return None
    host = parsed.hostname.lower()
    host_port = f"{host}:{parsed.port}" if parsed.port else host
    path = parsed.path or ""

    m_users = _MASTO_USERS_RE.match(path)
    if m_users:
        return parsed.scheme, host_port, m_users.group(1), m_users.group(2)

    m_at = _MASTO_AT_RE.match(path)
    if m_at:
        digits = m_at.group(2)
        if host in MASTODON_HOSTS:
            return parsed.scheme, host_port, m_at.group(1), digits
        # Avoid false positives on blog paths like /@author/2025
        if len(digits) == 4 and 1900 <= int(digits) <= 2100:
            return None
        return parsed.scheme, host_port, m_at.group(1), digits

    return None


def match(url: str) -> bool:
    return (
        _parse_bluesky(url) is not None
        or _parse_threads(url) is not None
        or _parse_mastodon(url) is not None
    )


# ── Bluesky ──────────────────────────────────────────────────────────────────

def _collect_bsky_embed(
    embed: Any,
    blocks: list[dict[str, Any]],
    images: list[str],
) -> tuple[str | None, str | None]:
    """Inspect a Bluesky embed object.

    Returns ``(video_playlist_url, video_thumbnail)`` when the embed holds a video.
    """
    if not isinstance(embed, dict):
        return None, None
    etype = str(embed.get("$type") or "")

    if "video" in etype or embed.get("playlist"):
        playlist = _upgrade_https(embed.get("playlist"))
        thumb = _upgrade_https(embed.get("thumbnail"))
        if playlist:
            return playlist, thumb
        return "__ytdlp__", thumb

    # Images embed
    raw_images = embed.get("images")
    if isinstance(raw_images, list):
        for img in raw_images:
            if not isinstance(img, dict):
                continue
            src = _upgrade_https(img.get("fullsize") or img.get("thumb"))
            if src:
                images.append(src)
                blocks.append({"type": "image", "src": src})
                alt = clean_text(str(img.get("alt") or ""))
                if alt:
                    blocks.append({"type": "text", "text": f"[Image alt: {alt}]"})

    # External link card
    external = embed.get("external")
    if isinstance(external, dict):
        ext_uri = str(external.get("uri") or "").strip()
        ext_title = clean_text(str(external.get("title") or ""))
        ext_desc = clean_text(str(external.get("description") or ""))
        parts = [p for p in (ext_title, ext_desc, ext_uri) if p]
        if parts:
            blocks.append({"type": "quote", "text": "Link Card: " + " — ".join(parts)})
        ext_thumb = _upgrade_https(external.get("thumb"))
        if ext_thumb:
            images.append(ext_thumb)
            blocks.append({"type": "image", "src": ext_thumb})

    # recordWithMedia wraps media + record
    if isinstance(embed.get("media"), dict):
        vid, vthumb = _collect_bsky_embed(embed["media"], blocks, images)
        if vid:
            return vid, vthumb

    # Quote post
    rec = embed.get("record")
    if isinstance(rec, dict):
        # recordWithMedia puts the ViewRecord under embed["record"]["record"]
        inner = rec.get("record") if isinstance(rec.get("record"), dict) else rec
        q_author = inner.get("author") if isinstance(inner.get("author"), dict) else {}
        q_handle = q_author.get("handle") or q_author.get("displayName") or ""
        q_val = inner.get("value") if isinstance(inner.get("value"), dict) else {}
        q_text = clean_text(str(q_val.get("text") or ""))
        if q_text:
            prefix = f"Quote @{q_handle}: " if q_handle else "Quote: "
            blocks.append({"type": "quote", "text": prefix + q_text})
        q_embeds = inner.get("embeds") if isinstance(inner.get("embeds"), list) else []
        for q_emb in q_embeds:
            _collect_bsky_embed(q_emb, blocks, images)

    return None, None


def _collect_bsky_parents(node: Any, out: list[dict[str, Any]], depth: int = 0) -> None:
    if not isinstance(node, dict) or depth >= 10:
        return
    if node.get("parent"):
        _collect_bsky_parents(node["parent"], out, depth + 1)
    post = node.get("post")
    if isinstance(post, dict):
        out.append(post)


def _collect_bsky_replies(
    replies: Any,
    out: list[tuple[int, dict[str, Any]]],
    depth: int = 0,
    max_replies: int = 20,
) -> None:
    if not isinstance(replies, list) or depth > 3 or len(out) >= max_replies:
        return
    for child in replies:
        if len(out) >= max_replies:
            break
        if not isinstance(child, dict):
            continue
        post = child.get("post")
        if isinstance(post, dict):
            out.append((depth, post))
        if child.get("replies"):
            _collect_bsky_replies(child["replies"], out, depth + 1, max_replies)


def _extract_bluesky(url: str, actor: str, rkey: str) -> ContentItem:
    did = actor
    if not actor.startswith("did:"):
        resolve_url = (
            "https://public.api.bsky.app/xrpc/com.atproto.identity.resolveHandle?"
            + urllib.parse.urlencode({"handle": actor})
        )
        resolved = _fetch_json(resolve_url)
        did = str((resolved or {}).get("did") or "").strip() if isinstance(resolved, dict) else ""
        if not did:
            raise VideoSummaryError(f"无法解析 Bluesky 用户标识: {actor}")

    at_uri = f"at://{did}/app.bsky.feed.post/{rkey}"
    thread_url = (
        "https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread?"
        + urllib.parse.urlencode({"uri": at_uri, "depth": 6})
    )
    payload = _fetch_json(thread_url)
    thread = payload.get("thread") if isinstance(payload, dict) else None
    if not isinstance(thread, dict) or not isinstance(thread.get("post"), dict):
        raise VideoSummaryError("未能从 Bluesky 获取帖子详情。")

    post = thread["post"]
    author_obj = post.get("author") if isinstance(post.get("author"), dict) else {}
    handle = str(author_obj.get("handle") or actor)
    author_name = str(author_obj.get("displayName") or handle)
    owner_pic = _upgrade_https(author_obj.get("avatar"))
    record = post.get("record") if isinstance(post.get("record"), dict) else {}
    main_text = clean_text(str(record.get("text") or ""))

    blocks: list[dict[str, Any]] = []
    images: list[str] = []

    parents: list[dict[str, Any]] = []
    if thread.get("parent"):
        _collect_bsky_parents(thread["parent"], parents)
    for p_post in parents:
        p_author = (p_post.get("author") or {}).get("handle") or ""
        p_text = clean_text(str(((p_post.get("record") or {}).get("text")) or ""))
        if p_text:
            blocks.append({"type": "quote", "text": f"@{p_author}: {p_text}" if p_author else p_text})

    if main_text:
        blocks.append({"type": "text", "text": main_text})

    vid_playlist, vid_thumb = _collect_bsky_embed(post.get("embed"), blocks, images)
    if vid_playlist:
        if vid_playlist == "__ytdlp__":
            item = ytdlp.extract(url)
            item.platform = "bluesky"
            item.info.content_type = "video"
            item.info.external_id = rkey
            item.info.author = item.info.author or author_name
            item.info.owner = item.info.owner or author_name
            item.info.owner_pic = item.info.owner_pic or owner_pic
            item.info.description = item.info.description or (main_text or None)
            if not item.transcript:
                item.requires_asr = True
            return item
        check_url_safety(vid_playlist)
        title = main_text[:80] or f"Bluesky @{handle}"
        info = ContentInfo(
            title=title,
            content_type="video",
            external_id=rkey,
            author=author_name,
            owner=author_name,
            owner_pic=owner_pic,
            description=main_text or None,
            pic=vid_thumb,
            embed_url=url,
            metadata={"handle": handle, "did": did, "rkey": rkey, "uri": at_uri},
        )
        return ContentItem(
            platform="bluesky",
            info=info,
            source_url=url,
            media_url=vid_playlist,
            embed_url=url,
            requires_asr=True,
        )

    ocr_text = _maybe_ocr(images, referer=url) if images and len(main_text) < _SHORT_TEXT_THRESHOLD else ""
    if ocr_text:
        blocks.append({"type": "ocr_text", "text": ocr_text})

    replies: list[tuple[int, dict[str, Any]]] = []
    if thread.get("replies"):
        _collect_bsky_replies(thread["replies"], replies)
    if replies:
        blocks.append({"type": "heading", "level": 2, "text": f"Thread Replies ({len(replies)})"})
        for depth, r_post in replies:
            r_author = (r_post.get("author") or {}).get("handle") or ""
            r_text = clean_text(str(((r_post.get("record") or {}).get("text")) or ""))
            if r_text:
                indent = "  " * depth + ("↳ " if depth > 0 else "")
                blocks.append({"type": "text", "text": f"{indent}@{r_author}: {r_text}"})

    plain = _blocks_plain_text(blocks)
    if not plain and not images:
        raise VideoSummaryError("Bluesky 帖子没有可提取的文本或媒体。")

    title = main_text[:80] or f"Bluesky @{handle}"
    content_type = "note" if images else "post"
    info = ContentInfo(
        title=title,
        content_type=content_type,
        external_id=rkey,
        author=author_name,
        owner=author_name,
        owner_pic=owner_pic,
        description=main_text or None,
        pic=images[0] if images else None,
        embed_url=url,
        metadata={
            "handle": handle,
            "did": did,
            "rkey": rkey,
            "uri": at_uri,
            "sections": blocks_to_sections(blocks),
        },
    )
    return ContentItem(
        platform="bluesky",
        info=info,
        source_url=url,
        media_url=url,
        embed_url=url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=plain)] if plain else None,
        transcript_source="text" if plain else None,
        requires_asr=False,
    )


# ── Mastodon ─────────────────────────────────────────────────────────────────

def _extract_mastodon(url: str, scheme: str, netloc: str, status_id: str) -> ContentItem:
    status_api = f"{scheme}://{netloc}/api/v1/statuses/{status_id}"
    data = _fetch_json(status_api)
    if not isinstance(data, dict) or not (
        "id" in data and any(k in data for k in ("content", "media_attachments", "account", "reblog"))
    ):
        raise VideoSummaryError(f"目标站点未返回有效的 Mastodon 状态数据: {netloc}")

    target = data
    if isinstance(data.get("reblog"), dict) and not clean_text(str(data.get("content") or "")):
        target = data["reblog"]

    account = target.get("account") if isinstance(target.get("account"), dict) else {}
    acct = str(account.get("acct") or account.get("username") or "")
    author = str(account.get("display_name") or acct or netloc)
    owner_pic = _upgrade_https(account.get("avatar_static") or account.get("avatar"))

    blocks: list[dict[str, Any]] = []
    spoiler = clean_text(str(target.get("spoiler_text") or ""))
    if spoiler:
        blocks.append({"type": "text", "text": f"CW: {spoiler}"})

    content_html = str(target.get("content") or "")
    content_blocks = html_to_blocks(content_html) if content_html else []
    blocks.extend(content_blocks)
    main_text = blocks_to_text(content_blocks)

    card = target.get("card")
    if isinstance(card, dict) and (card.get("title") or card.get("url")):
        card_parts = [p for p in (clean_text(str(card.get("title") or "")), str(card.get("url") or "").strip()) if p]
        if card_parts:
            blocks.append({"type": "quote", "text": "Link Card: " + " — ".join(card_parts)})

    attachments = target.get("media_attachments") if isinstance(target.get("media_attachments"), list) else []
    images: list[str] = []
    video_url: str | None = None
    audio_url: str | None = None
    media_thumb: str | None = None

    for att in attachments:
        if not isinstance(att, dict):
            continue
        mtype = str(att.get("type") or "").lower()
        att_url = _upgrade_https(att.get("url") or att.get("remote_url"))
        preview = _upgrade_https(att.get("preview_url"))
        if mtype in ("video", "gifv") and att_url and not video_url:
            video_url = att_url
            media_thumb = preview
        elif mtype == "audio" and att_url and not audio_url:
            audio_url = att_url
            media_thumb = preview
        elif mtype == "image":
            img_src = att_url or preview
            if img_src:
                images.append(img_src)
                blocks.append({"type": "image", "src": img_src})
                desc_alt = clean_text(str(att.get("description") or ""))
                if desc_alt:
                    blocks.append({"type": "text", "text": f"[Image alt: {desc_alt}]"})

    source_url = str(target.get("url") or url)
    title_seed = main_text or spoiler
    title = title_seed[:80] if title_seed else f"Mastodon @{acct or status_id}"

    if video_url or audio_url:
        media_target = video_url or audio_url
        assert media_target is not None
        check_url_safety(media_target)
        ctype = "video" if video_url else "audio"
        info = ContentInfo(
            title=title,
            content_type=ctype,
            external_id=str(target.get("id") or status_id),
            author=author,
            owner=author,
            owner_pic=owner_pic,
            description=main_text or spoiler or None,
            pic=media_thumb,
            embed_url=source_url,
            metadata={"instance": netloc, "acct": acct, "status_id": status_id},
        )
        return ContentItem(
            platform="mastodon",
            info=info,
            source_url=source_url,
            media_url=media_target,
            embed_url=source_url,
            images=images or None,
            requires_asr=True,
        )

    ocr_text = _maybe_ocr(images, referer=source_url) if images and len(main_text) < _SHORT_TEXT_THRESHOLD else ""
    if ocr_text:
        blocks.append({"type": "ocr_text", "text": ocr_text})

    # Optional context thread (ancestors + descendants)
    context: dict[str, Any] = {}
    try:
        ctx_raw = _fetch_json(f"{scheme}://{netloc}/api/v1/statuses/{status_id}/context")
        if isinstance(ctx_raw, dict):
            context = ctx_raw
    except VideoSummaryError:
        pass

    ancestors = context.get("ancestors") if isinstance(context.get("ancestors"), list) else []
    descendants = context.get("descendants") if isinstance(context.get("descendants"), list) else []
    if ancestors:
        anc_blocks: list[dict[str, Any]] = []
        for anc in ancestors[-5:]:
            if not isinstance(anc, dict):
                continue
            a_acct = (anc.get("account") or {}).get("acct") or ""
            a_text = blocks_to_text(html_to_blocks(str(anc.get("content") or "")))
            if a_text:
                anc_blocks.append({"type": "quote", "text": f"@{a_acct}: {a_text}" if a_acct else a_text})
        blocks = anc_blocks + blocks

    if descendants:
        rep_items: list[str] = []
        for desc in descendants[:15]:
            if not isinstance(desc, dict):
                continue
            d_acct = (desc.get("account") or {}).get("acct") or ""
            d_text = blocks_to_text(html_to_blocks(str(desc.get("content") or "")))
            if d_text:
                rep_items.append(f"@{d_acct}: {d_text}" if d_acct else d_text)
        if rep_items:
            blocks.append({"type": "heading", "level": 2, "text": f"Replies ({len(rep_items)})"})
            for r in rep_items:
                blocks.append({"type": "text", "text": r})

    plain = _blocks_plain_text(blocks)
    if not plain and not images:
        raise VideoSummaryError("Mastodon 状态没有可提取的文本或媒体。")

    info = ContentInfo(
        title=title,
        content_type="note" if images else "post",
        external_id=str(target.get("id") or status_id),
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=main_text or spoiler or None,
        pic=images[0] if images else None,
        embed_url=source_url,
        metadata={"instance": netloc, "acct": acct, "status_id": status_id, "sections": blocks_to_sections(blocks)},
    )
    return ContentItem(
        platform="mastodon",
        info=info,
        source_url=source_url,
        media_url=source_url,
        embed_url=source_url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=plain)] if plain else None,
        transcript_source="text" if plain else None,
        requires_asr=False,
    )


# ── Threads ──────────────────────────────────────────────────────────────────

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


def _find_threads_post_in_json(obj: Any) -> dict[str, Any] | None:
    if isinstance(obj, dict):
        if "post" in obj and isinstance(obj["post"], dict):
            p = obj["post"]
            if any(k in p for k in ("caption", "video_versions", "image_versions2", "carousel_media")):
                return p
        if any(k in obj for k in ("caption", "video_versions")) and isinstance(obj.get("user"), dict):
            return obj
        for val in obj.values():
            found = _find_threads_post_in_json(val)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_threads_post_in_json(item)
            if found:
                return found
    return None


def _extract_threads_json(page_html: str) -> dict[str, Any] | None:
    for script_m in re.finditer(r'<script[^>]*type=["\']application/json["\'][^>]*>(.*?)</script>', page_html, re.I | re.S):
        raw = script_m.group(1).strip()
        if not raw or not any(k in raw for k in ("caption", "thread_items", "video_versions", "image_versions2")):
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        found = _find_threads_post_in_json(data)
        if found:
            return found
    return None


def _extract_threads(url: str, user_hint: str | None, code: str) -> ContentItem:
    page_html, final_url = _fetch_text_safe(url)

    post_json = _extract_threads_json(page_html) or {}
    user_obj = post_json.get("user") if isinstance(post_json.get("user"), dict) else {}
    og_title = _meta_content(page_html, "og:title") or ""
    og_desc = _meta_content(page_html, "og:description") or ""
    author = str(user_obj.get("username") or user_hint or "").strip() or None
    if not author and og_title:
        at_m = re.search(r"@([A-Za-z0-9_.]+)", og_title)
        if at_m:
            author = at_m.group(1)
    owner_pic = _upgrade_https(user_obj.get("profile_pic_url"))

    caption_obj = post_json.get("caption") if isinstance(post_json.get("caption"), dict) else {}
    json_text = clean_text(str(caption_obj.get("text") or ""))
    shell_titles = {"threads", "threads • log in", "log in • threads", "login • threads", "instagram"}
    usable_og_title = "" if og_title.strip().lower() in shell_titles else og_title
    text = json_text or og_desc or usable_og_title

    video_url: str | None = None
    video_versions = post_json.get("video_versions")
    if isinstance(video_versions, list) and video_versions and isinstance(video_versions[0], dict):
        video_url = _upgrade_https(video_versions[0].get("url"))
    if not video_url:
        video_url = _upgrade_https(_meta_content(page_html, "og:video:secure_url") or _meta_content(page_html, "og:video"))

    images: list[str] = []
    carousel = post_json.get("carousel_media")
    if isinstance(carousel, list):
        for slide in carousel:
            if not isinstance(slide, dict):
                continue
            iv2 = slide.get("image_versions2")
            if isinstance(iv2, dict) and isinstance(iv2.get("candidates"), list) and iv2["candidates"]:
                cand = iv2["candidates"][0]
                if isinstance(cand, dict):
                    src = _upgrade_https(cand.get("url"))
                    if src and src not in images:
                        images.append(src)
    if not images:
        iv2 = post_json.get("image_versions2")
        if isinstance(iv2, dict) and isinstance(iv2.get("candidates"), list) and iv2["candidates"]:
            cand = iv2["candidates"][0]
            if isinstance(cand, dict):
                src = _upgrade_https(cand.get("url"))
                if src:
                    images.append(src)
    if not images:
        og_img = _upgrade_https(_meta_content(page_html, "og:image"))
        if og_img:
            images.append(og_img)

    if video_url:
        check_url_safety(video_url)
        title = (text[:80] if text else "") or og_title or f"Threads @{author or code}"
        info = ContentInfo(
            title=title,
            content_type="video",
            external_id=code,
            author=author,
            owner=author,
            owner_pic=owner_pic,
            description=text or None,
            pic=images[0] if images else None,
            embed_url=final_url,
            metadata={"code": code, "username": author},
        )
        return ContentItem(
            platform="threads",
            info=info,
            source_url=final_url,
            media_url=video_url,
            embed_url=final_url,
            images=images or None,
            requires_asr=True,
        )

    if not text and not images:
        try:
            item = ytdlp.extract(url)
            item.platform = "threads"
            item.info.external_id = code
            return item
        except VideoSummaryError as exc:
            raise VideoSummaryError(f"未能从 Threads 页面提取公开内容: {exc}") from exc

    blocks: list[dict[str, Any]] = []
    if text:
        blocks.append({"type": "text", "text": text})
    for img_src in images:
        blocks.append({"type": "image", "src": img_src})

    ocr_text = _maybe_ocr(images, referer=final_url) if images and len(text) < _SHORT_TEXT_THRESHOLD else ""
    if ocr_text:
        blocks.append({"type": "ocr_text", "text": ocr_text})

    plain = _blocks_plain_text(blocks)
    title = (text[:80] if text and text != og_title else "") or og_title or f"Threads @{author or code}"
    info = ContentInfo(
        title=title,
        content_type="note" if images else "post",
        external_id=code,
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=text or None,
        pic=images[0] if images else None,
        embed_url=final_url,
        metadata={"code": code, "username": author, "sections": blocks_to_sections(blocks)},
    )
    return ContentItem(
        platform="threads",
        info=info,
        source_url=final_url,
        media_url=final_url,
        embed_url=final_url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=plain)] if plain else None,
        transcript_source="text" if plain else None,
        requires_asr=False,
    )


def extract(url: str) -> ContentItem:
    check_url_safety(url)
    bsky = _parse_bluesky(url)
    if bsky:
        return _extract_bluesky(url, bsky[0], bsky[1])

    threads = _parse_threads(url)
    if threads:
        return _extract_threads(url, threads[0], threads[1])

    masto = _parse_mastodon(url)
    if masto:
        return _extract_mastodon(url, masto[0], masto[1], masto[3])

    raise VideoSummaryError("未能识别的 Fediverse (Bluesky / Mastodon / Threads) 链接。")
