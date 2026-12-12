"""Extractors for global publishing platforms: Substack, Dev.to, Hashnode, Medium, Telegraph, Telegram."""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any

from bs4 import BeautifulSoup

from core import SubtitleLine, VideoSummaryError, clean_text
from core.net import check_url_safety, url_has_domain
from core.platform_errors import PlatformError

from ..base import ContentInfo, ContentItem
from ..htmlblocks import html_to_blocks as rich_html_to_blocks
from ..htmlblocks import markdown_to_blocks
from ..media_helpers import (
    blocks_to_full_sections,
    blocks_to_full_text,
    dedupe_images,
    extract_page_metadata,
    fetch_html_page,
    fetch_json_api,
    safe_external_id,
    upgrade_https,
)
from . import extract_script_json
from .webpage import build_document_item

_SUBSTACK_SLUG_RE = re.compile(r"/(?:p|podcast|inbox/post)/([^/?#]+)")
_SUBSTACK_PUB_RE = re.compile(r"^/pub/([A-Za-z0-9-]+)/p/([^/?#]+)")
_DEVTO_RESERVED_PREFIXES = frozenset({
    "t",
    "tags",
    "listings",
    "search",
    "settings",
    "notifications",
    "readinglist",
    "enter",
    "new",
    "connect",
    "videos",
    "pod",
    "top",
    "latest",
})
_HASHNODE_RESERVED_PATHS = frozenset({
    "archive",
    "newsletter",
    "sponsor",
    "rss.xml",
    "sitemap.xml",
})
_MEDIUM_HOSTS = (
    "medium.com",
    "towardsdatascience.com",
    "betterprogramming.pub",
    "levelup.gitconnected.com",
    "javascript.plainenglish.io",
    "uxdesign.cc",
    "writingcooperative.com",
    "entrepreneurshandbook.co",
    "blog.medium.com",
)
_MEDIUM_RESERVED_PREFIXES = ("/tag/", "/search", "/m/", "/plans", "/about", "/jobs", "/me/")
_MEDIUM_BOILERPLATE_RE = re.compile(
    r"^(?:Member-only story|Sign up to discover human stories.*|Get unlimited access.*|"
    r"Become a member|Continue reading on Medium.*|Listen|Share)$",
    re.I,
)
_TELEGRAM_PATH_RE = re.compile(r"^/(?:s/)?([A-Za-z][A-Za-z0-9_]{3,})/(\d+)/?$")
_BG_URL_RE = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", re.I)


def _match_substack(url: str) -> bool:
    if not url_has_domain(url, "substack.com"):
        return False
    parsed = urllib.parse.urlparse(url)
    return bool(_SUBSTACK_SLUG_RE.search(parsed.path) or _SUBSTACK_PUB_RE.match(parsed.path))


def _match_devto(url: str) -> bool:
    if not url_has_domain(url, "dev.to"):
        return False
    parsed = urllib.parse.urlparse(url)
    path = parsed.path.strip("/")
    if not path or path.endswith((".xml", ".rss", ".json")):
        return False
    parts = [p for p in path.split("/") if p]
    return len(parts) >= 2 and parts[0].lower() not in _DEVTO_RESERVED_PREFIXES


def _match_hashnode(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    path = parsed.path.strip("/")
    if not path or path.endswith((".xml", ".rss")):
        return False
    if url_has_domain(url, "hashnode.dev"):
        return path.lower() not in _HASHNODE_RESERVED_PATHS
    if url_has_domain(url, "hashnode.com"):
        return path.startswith("post/") or path.startswith("@")
    return False


def _match_medium(url: str) -> bool:
    if not url_has_domain(url, *_MEDIUM_HOSTS):
        return False
    parsed = urllib.parse.urlparse(url)
    path = parsed.path or "/"
    if path.strip("/") == "":
        return False
    if path.lower().endswith((".xml", ".rss")):
        return False
    return not any(path.lower().startswith(prefix) for prefix in _MEDIUM_RESERVED_PREFIXES)


def _match_telegraph(url: str) -> bool:
    if not url_has_domain(url, "telegra.ph", "graph.org"):
        return False
    parsed = urllib.parse.urlparse(url)
    return bool(parsed.path.strip("/"))


def _match_telegram(url: str) -> bool:
    if not url_has_domain(url, "t.me", "telegram.me", "telegram.dog"):
        return False
    parsed = urllib.parse.urlparse(url)
    return _TELEGRAM_PATH_RE.match(parsed.path or "") is not None


def match(url: str) -> bool:
    return any((
        _match_substack(url),
        _match_devto(url),
        _match_hashnode(url),
        _match_medium(url),
        _match_telegraph(url),
        _match_telegram(url),
    ))


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    if _match_substack(url):
        return _extract_substack(url, raw_cookies=raw_cookies)
    if _match_devto(url):
        return _extract_devto(url)
    if _match_hashnode(url):
        return _extract_hashnode(url)
    if _match_medium(url):
        return _extract_medium(url, raw_cookies=raw_cookies)
    if _match_telegraph(url):
        return _extract_telegraph(url)
    if _match_telegram(url):
        return _extract_telegram(url)
    raise VideoSummaryError(f"暂不支持该链接: {url}")


# ── Substack ─────────────────────────────────────────────────────────────────

def _substack_post_from_preloads(html_text: str) -> dict[str, Any] | None:
    m = re.search(r"window\._preloads\s*=\s*JSON\.parse\(", html_text)
    if m:
        raw_str = extract_script_json(html_text, r"window\._preloads\s*=\s*JSON\.parse\(")
        if isinstance(raw_str, str):
            try:
                preloads = json.loads(raw_str)
            except json.JSONDecodeError:
                preloads = None
        elif isinstance(raw_str, dict):
            preloads = raw_str
        else:
            preloads = None
    else:
        preloads = extract_script_json(html_text, r"window\._preloads\s*=\s*")
    if isinstance(preloads, dict):
        post = preloads.get("post")
        if isinstance(post, dict) and (post.get("title") or post.get("body_html") or post.get("podcast_url")):
            return post
    return None


def _safe_canonical(candidate: Any, fallback: str, *required_domains: str) -> tuple[str, str | None]:
    """Validate an API-supplied canonical URL; keep *fallback* if cross-domain or unsafe."""
    if not isinstance(candidate, str) or not candidate.strip():
        return fallback, None
    raw = candidate.strip()
    if not raw.startswith(("http://", "https://")):
        return fallback, None
    try:
        check_url_safety(raw)
    except VideoSummaryError:
        return fallback, None
    if required_domains and not url_has_domain(raw, *required_domains):
        return fallback, raw
    return raw, raw


def _build_substack_item(post: dict[str, Any], source_url: str) -> ContentItem:
    if post.get("audience") == "only_paid" and post.get("has_access") is not True:
        raise PlatformError("preview_only", "该 Substack 文章为付费订阅专享内容，无法确认公开正文完整。")
    title = clean_text(str(post.get("title") or "")) or "Substack 文章"
    subtitle = clean_text(str(post.get("subtitle") or post.get("description") or ""))
    body_html = str(post.get("body_html") or "")
    blocks = rich_html_to_blocks(body_html, base_url=source_url) if body_html else []
    body_text = blocks_to_full_text(blocks)
    images = dedupe_images([b["src"] for b in blocks if b.get("type") == "image" and b.get("src")])

    bylines = post.get("publishedBylines")
    author = None
    owner_pic = None
    if isinstance(bylines, list) and bylines and isinstance(bylines[0], dict):
        author = clean_text(str(bylines[0].get("name") or "")) or None
        owner_pic = upgrade_https(bylines[0].get("photo_url"), safe_only=True)
    if not author:
        author = clean_text(str(post.get("author") or "")) or None

    cover = upgrade_https(post.get("cover_image"), safe_only=True) or (images[0] if images else None)
    origin_host = urllib.parse.urlparse(source_url).hostname or ""
    canonical, ext_canonical = _safe_canonical(
        post.get("canonical_url"),
        source_url,
        *(("substack.com", origin_host) if origin_host else ("substack.com",)),
    )
    ext_id = str(post.get("id") or post.get("slug") or safe_external_id(source_url, "substack"))

    podcast_url = post.get("podcast_url")
    if not podcast_url and isinstance(post.get("audio_items"), list) and post["audio_items"]:
        first_audio = post["audio_items"][0]
        if isinstance(first_audio, dict):
            podcast_url = first_audio.get("audio_url")

    post_type = str(post.get("type") or "").lower()
    is_podcast_episode = post_type == "podcast" or "/podcast/" in source_url.lower()
    if isinstance(podcast_url, str) and podcast_url.strip():
        podcast_url = podcast_url.strip()
        check_url_safety(podcast_url)

    # Substack auto-generates TTS audio_items for long written essays; only treat
    # it as an audio/ASR item when it's an actual podcast episode or lacks article text.
    if isinstance(podcast_url, str) and podcast_url.strip() and (is_podcast_episode or len(body_text) < 400):
        raw_dur = post.get("podcast_duration")
        duration = int(raw_dur) if isinstance(raw_dur, (int, float)) and not isinstance(raw_dur, bool) and raw_dur > 0 else None
        desc = subtitle or body_text[:300] or None
        info = ContentInfo(
            title=title,
            content_type="audio",
            external_id=ext_id,
            author=author,
            owner=author,
            owner_pic=owner_pic,
            description=desc,
            pic=cover,
            duration=duration,
            embed_url=canonical,
            metadata={"slug": post.get("slug"), "sections": blocks_to_full_sections(blocks), "canonical_url": ext_canonical or canonical},
        )
        return ContentItem(
            platform="substack",
            info=info,
            source_url=canonical,
            media_url=podcast_url,
            embed_url=canonical,
            images=images or None,
            blocks=blocks or ([{"type": "text", "text": desc}] if desc else None),
            requires_asr=True,
        )

    if not body_text and not blocks:
        raise VideoSummaryError("未能从 Substack 页面提取到有效正文内容。")

    metadata: dict[str, Any] = {
        "slug": post.get("slug"),
        "audience": post.get("audience"),
        "canonical_url": ext_canonical or canonical,
    }
    if isinstance(podcast_url, str) and podcast_url.strip():
        metadata["audio_url"] = podcast_url.strip()

    info = ContentInfo(
        title=title,
        content_type="article",
        external_id=ext_id,
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=subtitle or None,
        pic=cover,
        embed_url=canonical,
        metadata=metadata,
    )
    return build_document_item(
        "substack",
        info,
        canonical,
        blocks=blocks,
        images=images,
        text=body_text,
    )


def try_extract_substack_from_html(html_text: str, page_url: str) -> ContentItem | None:
    post = _substack_post_from_preloads(html_text)
    if post is not None:
        return _build_substack_item(post, page_url)

    soup = BeautifulSoup(html_text or "", "html.parser")
    body_el = soup.select_one("div.body.markup") or soup.select_one("div.available-content") or soup.find("article")
    if body_el is None:
        return None
    meta = extract_page_metadata(html_text, page_url)
    blocks = rich_html_to_blocks(str(body_el), base_url=page_url)
    text = blocks_to_full_text(blocks)
    audio_tag = soup.find("audio")
    audio_src = audio_tag.get("src") if audio_tag else None
    if isinstance(audio_src, str) and audio_src.strip():
        audio_url = urllib.parse.urljoin(page_url, audio_src.strip())
        check_url_safety(audio_url)
        info = ContentInfo(
            title=meta.get("title") or "Substack 播客",
            content_type="audio",
            external_id=safe_external_id(page_url, "substack"),
            author=meta.get("author") or None,
            owner=meta.get("author") or None,
            description=meta.get("description") or None,
            pic=meta.get("image") or None,
            embed_url=page_url,
        )
        return ContentItem(
            platform="substack",
            info=info,
            source_url=page_url,
            media_url=audio_url,
            embed_url=page_url,
            blocks=blocks or None,
            requires_asr=True,
        )
    if not text:
        return None
    info = ContentInfo(
        title=meta.get("title") or "Substack 文章",
        content_type="article",
        external_id=safe_external_id(page_url, "substack"),
        author=meta.get("author") or None,
        owner=meta.get("author") or None,
        description=meta.get("description") or None,
        pic=meta.get("image") or None,
        embed_url=page_url,
    )
    return build_document_item("substack", info, page_url, blocks=blocks, text=text)


def _extract_substack(url: str, raw_cookies: str | None = None) -> ContentItem:
    parsed = urllib.parse.urlparse(url)
    pub_match = _SUBSTACK_PUB_RE.match(parsed.path)
    if pub_match and parsed.netloc.lower() == "open.substack.com":
        origin = f"https://{pub_match.group(1)}.substack.com"
        slug = pub_match.group(2)
    else:
        origin = f"{parsed.scheme}://{parsed.netloc}"
        slug_match = _SUBSTACK_SLUG_RE.search(parsed.path)
        slug = slug_match.group(1) if slug_match else ""

    if slug:
        api_url = f"{origin}/api/v1/posts/{urllib.parse.quote(slug)}"
        try:
            payload = fetch_json_api(api_url, referer=origin, cookies=raw_cookies)
        except VideoSummaryError:
            payload = None
        if isinstance(payload, dict) and (
            payload.get("body_html") or payload.get("podcast_url") or payload.get("audio_items")
            or payload.get("audience") == "only_paid"
        ):
            return _build_substack_item(payload, url)

    html_text, final_url = fetch_html_page(url, cookies=raw_cookies)
    item = try_extract_substack_from_html(html_text, final_url)
    if item is not None:
        return item
    raise VideoSummaryError("未能从 Substack 页面提取文章或播客内容。")


# ── Dev.to ───────────────────────────────────────────────────────────────────

def _extract_devto(url: str) -> ContentItem:
    parsed = urllib.parse.urlparse(url)
    parts = [p for p in parsed.path.strip("/").split("/") if p]
    if len(parts) < 2:
        raise VideoSummaryError("未能从 Dev.to 链接中解析文章路径。")
    user, slug = parts[0], parts[1]
    api_url = f"https://dev.to/api/articles/{urllib.parse.quote(user)}/{urllib.parse.quote(slug)}"

    try:
        data = fetch_json_api(api_url, referer="https://dev.to/")
        if isinstance(data, dict) and (data.get("body_html") or data.get("body_markdown")):
            source_url, _ = _safe_canonical(data.get("url"), url, "dev.to")
            _, ext_canonical = _safe_canonical(data.get("canonical_url"), source_url, "dev.to")
            if data.get("body_html"):
                blocks = rich_html_to_blocks(str(data["body_html"]), base_url="https://dev.to/")
            else:
                blocks = markdown_to_blocks(str(data.get("body_markdown") or ""), base_url="https://dev.to/")
            text = blocks_to_full_text(blocks)
            if blocks or text:
                user_obj = data.get("user") if isinstance(data.get("user"), dict) else {}
                author = clean_text(str(user_obj.get("name") or user_obj.get("username") or user))
                pic = upgrade_https(data.get("cover_image") or data.get("social_image"), safe_only=True)
                info = ContentInfo(
                    title=clean_text(str(data.get("title") or "")) or "Dev.to 文章",
                    content_type="article",
                    external_id=str(data.get("id") or slug),
                    author=author or None,
                    owner=author or None,
                    owner_pic=upgrade_https(user_obj.get("profile_image"), safe_only=True),
                    description=clean_text(str(data.get("description") or "")) or None,
                    pic=pic,
                    embed_url=source_url,
                    metadata={"tags": data.get("tag_list") or [], "canonical_url": ext_canonical or source_url},
                )
                return build_document_item("devto", info, source_url, blocks=blocks, text=text)
    except VideoSummaryError:
        pass

    html_text, final_url = fetch_html_page(url)
    soup = BeautifulSoup(html_text, "html.parser")
    meta = extract_page_metadata(html_text, final_url)
    body_el = soup.select_one("#article-body") or soup.select_one(".crayons-article__body") or soup.find("article")
    if body_el is None:
        raise VideoSummaryError("未能从 Dev.to 页面提取文章正文。")
    blocks = rich_html_to_blocks(str(body_el), base_url=final_url)
    text = blocks_to_full_text(blocks)
    if not text:
        raise VideoSummaryError("Dev.to 文章正文为空。")
    info = ContentInfo(
        title=meta.get("title") or "Dev.to 文章",
        content_type="article",
        external_id=slug,
        author=meta.get("author") or user,
        owner=meta.get("author") or user,
        description=meta.get("description") or None,
        pic=meta.get("image") or None,
        embed_url=final_url,
    )
    return build_document_item("devto", info, final_url, blocks=blocks, text=text)


# ── Hashnode ─────────────────────────────────────────────────────────────────

def _extract_hashnode(url: str) -> ContentItem:
    html_text, final_url = fetch_html_page(url)
    soup = BeautifulSoup(html_text, "html.parser")
    meta = extract_page_metadata(html_text, final_url)

    next_script = soup.find("script", attrs={"id": "__NEXT_DATA__"})
    if next_script:
        raw_next = next_script.string or next_script.get_text() or ""
        try:
            next_data = json.loads(raw_next)
        except json.JSONDecodeError:
            next_data = None
        if isinstance(next_data, dict):
            page_props = (next_data.get("props") or {}).get("pageProps") or {}
            post = page_props.get("post")
            if isinstance(post, dict):
                content_obj = post.get("content") if isinstance(post.get("content"), dict) else {}
                raw_html = content_obj.get("html")
                raw_md = str(content_obj.get("markdown") or "")
                if raw_html or raw_md.strip():
                    blocks = (
                        rich_html_to_blocks(str(raw_html), base_url=final_url)
                        if raw_html
                        else markdown_to_blocks(raw_md, base_url=final_url)
                    )
                    text = blocks_to_full_text(blocks)
                    if blocks or text:
                        author_obj = post.get("author") if isinstance(post.get("author"), dict) else {}
                        cover_obj = post.get("coverImage") if isinstance(post.get("coverImage"), dict) else {}
                        author = clean_text(str(author_obj.get("name") or author_obj.get("username") or "")) or None
                        info = ContentInfo(
                            title=clean_text(str(post.get("title") or "")) or meta.get("title") or "Hashnode 文章",
                            content_type="article",
                            external_id=str(post.get("id") or post.get("slug") or safe_external_id(final_url, "hashnode")),
                            author=author,
                            owner=author,
                            owner_pic=upgrade_https(author_obj.get("profilePicture"), safe_only=True),
                            description=clean_text(str(post.get("subtitle") or post.get("brief") or "")) or meta.get("description") or None,
                            pic=upgrade_https(cover_obj.get("url"), safe_only=True) or meta.get("image") or None,
                            embed_url=final_url,
                            metadata={"slug": post.get("slug")},
                        )
                        return build_document_item("hashnode", info, final_url, blocks=blocks, text=text)

    body_el = soup.select_one("#post-content-parent") or soup.select_one(".prose") or soup.find("article")
    if body_el is None:
        raise VideoSummaryError("未能从 Hashnode 页面提取文章正文。")
    blocks = rich_html_to_blocks(str(body_el), base_url=final_url)
    text = blocks_to_full_text(blocks)
    if not text:
        raise VideoSummaryError("Hashnode 文章正文为空。")
    info = ContentInfo(
        title=meta.get("title") or "Hashnode 文章",
        content_type="article",
        external_id=safe_external_id(final_url, "hashnode"),
        author=meta.get("author") or None,
        owner=meta.get("author") or None,
        description=meta.get("description") or None,
        pic=meta.get("image") or None,
        embed_url=final_url,
    )
    return build_document_item("hashnode", info, final_url, blocks=blocks, text=text)


# ── Medium ───────────────────────────────────────────────────────────────────

def _extract_medium(url: str, raw_cookies: str | None = None) -> ContentItem:
    html_text, final_url = fetch_html_page(url, cookies=raw_cookies)
    soup = BeautifulSoup(html_text, "html.parser")
    meta = extract_page_metadata(html_text, final_url)

    is_member_only = False
    for ld_item in meta.get("json_ld") or []:
        accessible = ld_item.get("isAccessibleForFree")
        if accessible is False or str(accessible).strip().lower() == "false":
            is_member_only = True
    paywall = soup.select_one("#paywall-background-color") is not None
    if soup.find(string=lambda s: bool(s and s.strip() == "Member-only story")) or paywall:
        is_member_only = True

    article_el = (
        soup.find("article")
        or soup.select_one('[data-testid="storyContent"]')
        or soup.find("main")
    )
    if article_el is None:
        if is_member_only:
            raise VideoSummaryError("该 Medium 文章为会员专享或受反爬保护，无法提取公开正文。")
        raise VideoSummaryError("未能从 Medium 页面提取文章正文。")

    raw_blocks = rich_html_to_blocks(str(article_el), base_url=final_url)
    blocks = [
        b for b in raw_blocks
        if not (
            b.get("type") in ("text", "heading")
            and _MEDIUM_BOILERPLATE_RE.match(b.get("text", "").strip())
        )
    ]
    text = blocks_to_full_text(blocks)
    if not text or (is_member_only and len(text) < 40):
        raise VideoSummaryError("该 Medium 文章为会员专享或受反爬保护，无法提取公开正文。")

    info = ContentInfo(
        title=meta.get("title") or "Medium 文章",
        content_type="article",
        external_id=safe_external_id(final_url, "medium"),
        author=meta.get("author") or None,
        owner=meta.get("author") or None,
        description=meta.get("description") or None,
        pic=meta.get("image") or None,
        embed_url=final_url,
        metadata={
            "member_only": is_member_only,
            "preview_only": is_member_only,
            "canonical_url": meta.get("canonical") or final_url,
        },
    )
    return build_document_item("medium", info, final_url, blocks=blocks, text=text)


# ── Telegraph ────────────────────────────────────────────────────────────────

_INLINE_TAGS = frozenset({"a", "strong", "em", "b", "i", "u", "s", "code", "span"})


def _telegraph_inline_text(node: Any) -> str:
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    tag = str(node.get("tag") or "").lower()
    if tag == "br":
        return "\n"
    children = node.get("children") or []
    return "".join(_telegraph_inline_text(ch) for ch in children)


def _telegraph_nodes_to_blocks(
    nodes: list[Any],
    blocks: list[dict[str, Any]],
    *,
    origin: str = "https://telegra.ph/",
) -> None:
    inline_buf: list[str] = []

    def flush_inline() -> None:
        text = clean_text("".join(inline_buf))
        inline_buf.clear()
        if text:
            blocks.append({"type": "text", "text": text})

    for node in nodes:
        if isinstance(node, str):
            inline_buf.append(node)
            continue
        if not isinstance(node, dict):
            continue

        tag = str(node.get("tag") or "").lower()
        attrs = node.get("attrs") if isinstance(node.get("attrs"), dict) else {}
        children = node.get("children") if isinstance(node.get("children"), list) else []

        if tag == "br":
            inline_buf.append("\n")
            continue
        if tag in _INLINE_TAGS:
            inline_buf.append(_telegraph_inline_text(node))
            continue

        flush_inline()

        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            text = clean_text("".join(_telegraph_inline_text(ch) for ch in children))
            if text:
                blocks.append({"type": "heading", "level": int(tag[1]), "text": text})
        elif tag == "blockquote":
            text = clean_text("".join(_telegraph_inline_text(ch) for ch in children))
            if text:
                blocks.append({"type": "quote", "text": text})
        elif tag == "pre":
            code_text = "".join(_telegraph_inline_text(ch) for ch in children).strip("\r\n")
            if code_text.strip():
                blocks.append({"type": "code", "text": code_text})
        elif tag == "img":
            src = str(attrs.get("src") or "").strip()
            if src:
                abs_src = upgrade_https(urllib.parse.urljoin(origin, src), safe_only=True)
                if abs_src:
                    blocks.append({"type": "image", "src": abs_src})
        elif tag in ("p", "figcaption", "li"):
            if any(isinstance(ch, dict) and ch.get("tag") in ("img", "figure", "pre", "blockquote") for ch in children):
                _telegraph_nodes_to_blocks(children, blocks, origin=origin)
            else:
                text = clean_text("".join(_telegraph_inline_text(ch) for ch in children))
                if text:
                    blocks.append({"type": "text", "text": text})
        elif children:
            _telegraph_nodes_to_blocks(children, blocks, origin=origin)

    flush_inline()


def _extract_telegraph(url: str) -> ContentItem:
    parsed = urllib.parse.urlparse(url)
    path = parsed.path.lstrip("/")
    if not path:
        raise VideoSummaryError("Telegraph 链接缺少文章路径。")
    origin = f"{parsed.scheme or 'https'}://{parsed.netloc}/"

    api_url = f"https://api.telegra.ph/getPage/{urllib.parse.quote(path, safe='/')}?return_content=true"
    try:
        payload = fetch_json_api(api_url)
        if isinstance(payload, dict) and payload.get("ok") and isinstance(payload.get("result"), dict):
            res = payload["result"]
            content_nodes = res.get("content") or []
            blocks: list[dict[str, Any]] = []
            if isinstance(content_nodes, list):
                _telegraph_nodes_to_blocks(content_nodes, blocks, origin=origin)
            text = blocks_to_full_text(blocks)
            if blocks or text:
                page_url, _ = _safe_canonical(res.get("url"), url, "telegra.ph", "graph.org")
                raw_img = res.get("image_url")
                resolved_pic = (
                    upgrade_https(urllib.parse.urljoin(origin, str(raw_img).strip()), safe_only=True)
                    if isinstance(raw_img, str) and raw_img.strip()
                    else None
                )
                info = ContentInfo(
                    title=clean_text(str(res.get("title") or "")) or "Telegraph 文章",
                    content_type="article",
                    external_id=str(res.get("path") or path),
                    author=clean_text(str(res.get("author_name") or "")) or None,
                    owner=clean_text(str(res.get("author_name") or "")) or None,
                    description=clean_text(str(res.get("description") or "")) or None,
                    pic=resolved_pic,
                    embed_url=page_url,
                    metadata={"views": res.get("views")},
                )
                return build_document_item("telegraph", info, page_url, blocks=blocks, text=text)
    except VideoSummaryError:
        pass

    html_text, final_url = fetch_html_page(url)
    soup = BeautifulSoup(html_text, "html.parser")
    meta = extract_page_metadata(html_text, final_url)
    article_el = soup.select_one("#_tl_editor") or soup.select_one(".tl_article_content") or soup.find("article")
    if article_el is None:
        raise VideoSummaryError("未能从 Telegraph 页面提取文章内容。")
    blocks = rich_html_to_blocks(str(article_el), base_url=final_url or origin)
    text = blocks_to_full_text(blocks)
    if not text and not blocks:
        raise VideoSummaryError("Telegraph 页面正文为空。")
    info = ContentInfo(
        title=meta.get("title") or "Telegraph 文章",
        content_type="article",
        external_id=path,
        author=meta.get("author") or None,
        owner=meta.get("author") or None,
        description=meta.get("description") or None,
        pic=meta.get("image") or None,
        embed_url=final_url,
    )
    return build_document_item("telegraph", info, final_url, blocks=blocks, text=text)


# ── Telegram Public Channel ──────────────────────────────────────────────────

def _extract_telegram(url: str) -> ContentItem:
    parsed = urllib.parse.urlparse(url)
    m = _TELEGRAM_PATH_RE.match(parsed.path or "")
    if not m:
        raise VideoSummaryError("未能从 Telegram 链接中解析频道与消息 ID。")
    channel, msg_id = m.group(1), m.group(2)
    embed_page_url = f"https://t.me/{channel}/{msg_id}?embed=1&mode=tme"
    canonical = f"https://t.me/{channel}/{msg_id}"

    html_text, _ = fetch_html_page(embed_page_url, referer="https://t.me/")
    soup = BeautifulSoup(html_text, "html.parser")

    error_el = soup.select_one(".tgme_widget_message_error")
    if error_el and not soup.select_one(".tgme_widget_message_text"):
        raise VideoSummaryError(f"无法读取 Telegram 消息: {clean_text(error_el.get_text()) or canonical}")

    author_el = soup.select_one(".tgme_widget_message_author_name") or soup.select_one(".tgme_widget_message_owner_name")
    author = clean_text(author_el.get_text()) if author_el else channel
    avatar_img = soup.select_one(".tgme_widget_message_user_photo img")
    owner_pic = upgrade_https(avatar_img.get("src"), safe_only=True) if avatar_img else None

    text_el = soup.select_one(".tgme_widget_message_text")
    blocks: list[dict[str, Any]] = []
    if text_el is not None:
        blocks = rich_html_to_blocks(str(text_el), base_url="https://t.me/")
    body_text = blocks_to_full_text(blocks)

    photos: list[str] = []
    for wrap in soup.select(".tgme_widget_message_photo_wrap"):
        style = str(wrap.get("style") or "")
        bg = _BG_URL_RE.search(style)
        if bg:
            photo_url = upgrade_https(urllib.parse.urljoin("https://t.me/", bg.group(1)), safe_only=True)
            if photo_url:
                photos.append(photo_url)
    for img in soup.select(".tgme_widget_message_photo img, .tgme_widget_message_document_thumb img"):
        src = upgrade_https(img.get("src"), safe_only=True)
        if src:
            photos.append(src)
    photos = dedupe_images(photos)

    video_url: str | None = None
    video_el = soup.select_one(
        ".tgme_widget_message_video video, video.tgme_widget_message_video, "
        ".tgme_widget_message_video_wrap video, .tgme_widget_message_video_player video, "
        ".tgme_widget_message_roundvideo video, video"
    )
    if video_el:
        src = video_el.get("src") or (video_el.find("source").get("src") if video_el.find("source") else None)
        if isinstance(src, str) and src.strip():
            video_url = urllib.parse.urljoin("https://t.me/", src.strip())

    audio_url: str | None = None
    audio_el = soup.select_one(
        ".tgme_widget_message_voice audio, .tgme_widget_message_audio audio, "
        "audio.tgme_widget_message_voice, audio.tgme_widget_message_audio, audio"
    )
    if audio_el:
        src = audio_el.get("src") or (audio_el.find("source").get("src") if audio_el.find("source") else None)
        if isinstance(src, str) and src.strip():
            audio_url = urllib.parse.urljoin("https://t.me/", src.strip())

    media_target = video_url or audio_url
    media_type = "video" if video_url else ("audio" if audio_url else None)
    if media_target and media_type:
        check_url_safety(media_target)
        title_text = body_text[:80].strip() if body_text else f"{author} #{msg_id}"
        has_text = bool(body_text)
        info = ContentInfo(
            title=title_text,
            content_type=media_type,
            external_id=f"{channel}_{msg_id}",
            author=author,
            owner=author,
            owner_pic=owner_pic,
            description=body_text or None,
            pic=photos[0] if photos else None,
            embed_url=embed_page_url,
            metadata={"channel": channel, "message_id": msg_id},
        )
        return ContentItem(
            platform="telegram",
            info=info,
            source_url=canonical,
            media_url=media_target,
            embed_url=embed_page_url,
            images=photos or None,
            blocks=blocks or None,
            transcript=[SubtitleLine(start=0, end=0, text=body_text)] if has_text else None,
            transcript_source="text" if has_text else None,
            requires_asr=not has_text,
        )

    if not body_text and not photos:
        raise VideoSummaryError("未能从该 Telegram 频道消息中提取公开文字或媒体内容。")

    for p in photos:
        blocks.append({"type": "image", "src": p})
    content_type = "note" if photos else "post"
    title_text = (body_text.splitlines()[0][:80].strip() if body_text else "") or f"{author} #{msg_id}"
    info = ContentInfo(
        title=title_text,
        content_type=content_type,
        external_id=f"{channel}_{msg_id}",
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=body_text or None,
        pic=photos[0] if photos else None,
        embed_url=embed_page_url,
        metadata={"channel": channel, "message_id": msg_id},
    )
    return build_document_item(
        "telegram",
        info,
        canonical,
        blocks=blocks,
        images=photos,
        text=body_text,
        ocr_if_short=bool(photos),
    )
