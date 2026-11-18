from __future__ import annotations

import gzip
import html as html_module
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Callable

from core import USER_AGENT, SubtitleLine, VideoSummaryError, clean_text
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

MAX_REPLIES = 20
_META_TAG_RE = re.compile(r"<meta\b([^>]*)>", re.I)
_META_KEY_RE = re.compile(r"""(?:property|name)\s*=\s*(?:["']([^"']+)["']|([^\s>]+))""", re.I)
_META_CONTENT_RE = re.compile(r"""content\s*=\s*(?:["']([^"']*)["']|([^\s>]+))""", re.I)
_META_CHARSET_RE = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_-]+)""", re.I)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.I)
_IMG_ATTR_RE = re.compile(
    r"""(\b(?:src|data-src|data-original|data-actualsrc|data-lazy-src)\s*=\s*)(["'])([^"']+)\2""",
    re.I,
)
_VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        check_url_safety(target)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _MultiSelectorExtractor(HTMLParser):
    """Collect `(attrs_dict, inner_html)` for all top-level elements matching `#id`, `.class`, or `tag`."""

    def __init__(self, selector: str, limit: int = 0) -> None:
        super().__init__(convert_charrefs=False)
        self._mode = "tag"
        self._target = selector.lower()
        if selector.startswith("#"):
            self._mode = "id"
            self._target = selector[1:]
        elif selector.startswith("."):
            self._mode = "class"
            self._target = selector[1:]
        self._limit = limit
        self._depth = 0
        self._skip_depth = 0
        self._cur_attrs: dict[str, str] = {}
        self._parts: list[str] = []
        self.matches: list[tuple[dict[str, str], str]] = []

    def _is_match(self, tag: str, attr_map: dict[str, str]) -> bool:
        if self._mode == "tag":
            return tag.lower() == self._target
        if self._mode == "id":
            return attr_map.get("id") == self._target
        return self._target in attr_map.get("class", "").split()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if self._depth > 0:
            if lower in ("script", "style", "noscript"):
                self._skip_depth += 1
                return
            if self._skip_depth > 0:
                return
            self._parts.append(self.get_starttag_text() or f"<{tag}>")
            if lower not in _VOID_TAGS:
                self._depth += 1
            return

        if self._limit and len(self.matches) >= self._limit:
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if self._is_match(lower, attr_map):
            if lower in _VOID_TAGS:
                self.matches.append((attr_map, ""))
            else:
                self._depth = 1
                self._cur_attrs = attr_map
                self._parts = []

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._depth > 0 and self._skip_depth == 0:
            self._parts.append(self.get_starttag_text() or f"<{tag}/>")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if self._depth <= 0 or lower in _VOID_TAGS:
            return
        if self._skip_depth > 0:
            if lower in ("script", "style", "noscript"):
                self._skip_depth -= 1
            return
        self._depth -= 1
        if self._depth > 0:
            self._parts.append(f"</{tag}>")
        else:
            self.matches.append((self._cur_attrs, "".join(self._parts).strip()))
            self._parts = []
            self._cur_attrs = {}

    def handle_data(self, data: str) -> None:
        if self._depth > 0 and self._skip_depth == 0:
            self._parts.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._depth > 0 and self._skip_depth == 0:
            self._parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._depth > 0 and self._skip_depth == 0:
            self._parts.append(f"&#{name};")


def _extract_all(page_html: str, selector: str, limit: int = 0) -> list[tuple[dict[str, str], str]]:
    parser = _MultiSelectorExtractor(selector, limit=limit)
    parser.feed(page_html)
    parser.close()
    return parser.matches


def _extract_first(page_html: str, *selectors: str) -> str:
    for sel in selectors:
        found = _extract_all(page_html, sel, limit=1)
        if found and found[0][1]:
            return found[0][1]
    return ""


def _upgrade_https(url: object) -> str | None:
    if isinstance(url, str):
        cleaned = url.strip()
        if cleaned.startswith("//"):
            return "https:" + cleaned
        if cleaned.startswith("http://"):
            return "https://" + cleaned[len("http://") :]
        return cleaned or None
    return None


def _resolve_relative_images(content_html: str, base_url: str) -> str:
    def _repl_attr(match_obj: re.Match[str]) -> str:
        prefix, quote, raw_src = match_obj.group(1), match_obj.group(2), match_obj.group(3).strip()
        if raw_src.startswith(("http://", "https://", "data:", "javascript:")):
            return match_obj.group(0)
        if raw_src.startswith("//"):
            return f"{prefix}{quote}https:{raw_src}{quote}"
        resolved = urllib.parse.urljoin(base_url, raw_src)
        return f"{prefix}{quote}{resolved}{quote}"

    return _IMG_TAG_RE.sub(lambda m: _IMG_ATTR_RE.sub(_repl_attr, m.group(0)), content_html)


def _normalize_charset(declared: str) -> str:
    lowered = declared.strip().lower()
    if lowered in ("gb2312", "gbk", "gb18030", "cp936"):
        return "gb18030"
    return lowered or "utf-8"


def _detect_charset(raw_bytes: bytes, header_charset: str | None) -> str:
    if header_charset:
        return _normalize_charset(header_charset)
    match_obj = _META_CHARSET_RE.search(raw_bytes[:4096])
    if match_obj:
        declared = match_obj.group(1).decode("ascii", errors="ignore")
        if declared.strip():
            return _normalize_charset(declared)
    return "utf-8"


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


def _http_fetch(
    url: str,
    *,
    referer: str,
    platform: str,
    raw_cookies: str | None = None,
) -> tuple[str, str]:
    check_url_safety(url)
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/json,application/xhtml+xml,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Referer": referer,
    }
    cookies = cookie_header(platform, raw_cookies)
    if cookies:
        headers["Cookie"] = cookies

    opener = urllib.request.build_opener(_SafeRedirectHandler())
    req = urllib.request.Request(url, headers=headers)
    try:
        with opener.open(req, timeout=20) as resp:
            final_url = resp.geturl()
            check_url_safety(final_url)
            raw_bytes = read_limited_response_bytes(resp, final_url, max_bytes=MAX_TEXT_FETCH_BYTES)
            decoded = _decode_body(raw_bytes, resp.headers.get("Content-Encoding"))
            charset = _detect_charset(decoded, resp.headers.get_content_charset())
            return decode_text_bytes(decoded, charset), final_url
    except VideoSummaryError:
        raise
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"抓取 {platform} 页面失败: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抓取 {platform} 页面失败: {exc.reason}") from exc
    except (TimeoutError, OSError, zlib.error) as exc:
        raise VideoSummaryError(f"抓取 {platform} 页面失败: {exc}") from exc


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


def _page_title(page_html: str) -> str:
    og = clean_text(str(_meta_content(page_html, "og:title") or ""))
    if og:
        return og
    h1 = _extract_first(page_html, "h1")
    if h1:
        return clean_text(h1)
    title_m = _TITLE_RE.search(page_html)
    return clean_text(title_m.group(1)) if title_m else ""


def _build_item(
    *,
    platform: str,
    content_type: str,
    external_id: str,
    url: str,
    title: str,
    author: str | None,
    owner_pic: str | None = None,
    cover: str | None = None,
    description: str | None = None,
    blocks: list[dict[str, Any]],
) -> ContentItem:
    for block in blocks:
        if block.get("type") == "image" and isinstance(block.get("src"), str):
            block["src"] = _upgrade_https(block["src"]) or block["src"]
    images = images_from_blocks(blocks)
    content_text = blocks_to_text(blocks)
    if not content_text and not images:
        raise VideoSummaryError(f"未能从 {platform} 页面提取到有效正文。")

    sections = blocks_to_sections(blocks)
    info = ContentInfo(
        title=title,
        content_type=content_type,
        external_id=external_id,
        author=author,
        owner=author,
        owner_pic=_upgrade_https(owner_pic),
        description=description,
        pic=_upgrade_https(cover) or (images[0] if images else None),
        embed_url=url,
        metadata={"post_id": external_id, "sections": sections},
    )
    return ContentItem(
        platform=platform,
        info=info,
        source_url=url,
        media_url=url,
        embed_url=url,
        images=images or None,
        blocks=blocks,
        transcript=[SubtitleLine(start=0, end=0, text=content_text or title)],
        transcript_source="text",
        requires_asr=False,
    )


def _append_replies_blocks(
    blocks: list[dict[str, Any]], replies: list[tuple[str | None, str]], *, base_url: str
) -> None:
    rendered_groups: list[list[dict[str, Any]]] = []
    for reply_author, reply_html in replies[:MAX_REPLIES]:
        resolved = _resolve_relative_images(reply_html, base_url)
        reply_blocks = html_to_blocks(resolved)
        if not reply_blocks:
            cleaned = clean_text(reply_html)
            if cleaned:
                reply_blocks = [{"type": "text", "text": cleaned}]
        if not reply_blocks:
            continue
        idx = len(rendered_groups) + 1
        prefix = f"#{idx} @{reply_author}: " if reply_author else f"#{idx}: "
        if reply_blocks[0]["type"] == "text":
            reply_blocks[0]["text"] = prefix + reply_blocks[0]["text"]
        else:
            reply_blocks.insert(0, {"type": "text", "text": prefix.rstrip()})
        rendered_groups.append(reply_blocks)

    if not rendered_groups:
        return
    blocks.append({"type": "heading", "level": 2, "text": f"热门回复 ({len(rendered_groups)})"})
    for group in rendered_groups:
        blocks.extend(group)


def _extract_v2ex(topic_id: str, url: str, raw_cookies: str | None) -> ContentItem:
    canonical_url = f"https://www.v2ex.com/t/{topic_id}"
    topic_api = f"https://www.v2ex.com/api/topics/show.json?id={topic_id}"
    replies_api = f"https://www.v2ex.com/api/replies/show.json?topic_id={topic_id}"

    topic: dict[str, Any] = {}
    try:
        raw_topic, _ = _http_fetch(topic_api, referer="https://www.v2ex.com/", platform="v2ex", raw_cookies=raw_cookies)
        parsed = json.loads(raw_topic)
        if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
            topic = parsed[0]
    except (VideoSummaryError, json.JSONDecodeError):
        topic = {}

    if topic:
        title = clean_text(str(topic.get("title") or "")) or f"V2EX #{topic_id}"
        member = topic.get("member") if isinstance(topic.get("member"), dict) else {}
        author = clean_text(str(member.get("username") or "")) or None
        owner_pic = _upgrade_https(member.get("avatar_large") or member.get("avatar_normal"))
        body_html = str(topic.get("content_rendered") or "")
        if body_html.strip():
            blocks = html_to_blocks(_resolve_relative_images(body_html, canonical_url))
        else:
            raw_content = clean_text(str(topic.get("content") or ""))
            blocks = [{"type": "text", "text": raw_content}] if raw_content else []

        replies_list: list[tuple[str | None, str]] = []
        try:
            raw_replies, _ = _http_fetch(
                replies_api, referer=canonical_url, platform="v2ex", raw_cookies=raw_cookies
            )
            parsed_replies = json.loads(raw_replies)
            if isinstance(parsed_replies, list):
                for r in parsed_replies[:MAX_REPLIES]:
                    if not isinstance(r, dict):
                        continue
                    r_member = r.get("member") if isinstance(r.get("member"), dict) else {}
                    r_author = clean_text(str(r_member.get("username") or "")) or None
                    r_html = str(r.get("content_rendered") or r.get("content") or "")
                    if r_html.strip():
                        replies_list.append((r_author, r_html))
        except (VideoSummaryError, json.JSONDecodeError):
            pass

        _append_replies_blocks(blocks, replies_list, base_url=canonical_url)
        if not blocks:
            blocks = [{"type": "text", "text": title}]
        return _build_item(
            platform="v2ex",
            content_type="post",
            external_id=topic_id,
            url=canonical_url,
            title=title,
            author=author,
            owner_pic=owner_pic,
            description=clean_text(str(topic.get("content") or ""))[:200] or None,
            blocks=blocks,
        )

    # HTML fallback
    page_html, final_url = _http_fetch(
        canonical_url, referer="https://www.v2ex.com/", platform="v2ex", raw_cookies=raw_cookies
    )
    title = _page_title(page_html) or f"V2EX #{topic_id}"
    header_html = _extract_first(page_html, ".header")
    author = clean_text(_extract_first(header_html, "a")) or None if header_html else None
    body_html = _extract_first(page_html, ".topic_content", ".markdown_body")
    blocks = html_to_blocks(_resolve_relative_images(body_html, final_url)) if body_html else []
    replies_html = [
        (None, inner)
        for _, inner in _extract_all(page_html, ".reply_content", limit=MAX_REPLIES)
        if inner
    ]
    _append_replies_blocks(blocks, replies_html, base_url=final_url)
    return _build_item(
        platform="v2ex",
        content_type="post",
        external_id=topic_id,
        url=final_url,
        title=title,
        author=author,
        blocks=blocks,
    )


def _extract_douban(item_id: str, url: str, raw_cookies: str | None) -> ContentItem:
    page_html, final_url = _http_fetch(
        url, referer="https://www.douban.com/", platform="douban", raw_cookies=raw_cookies
    )
    path = urllib.parse.urlparse(final_url).path
    content_type = "post" if "/group/topic/" in path else "article"

    title = _page_title(page_html) or f"豆瓣内容 {item_id}"
    author = (
        clean_text(str(_meta_content(page_html, "author") or ""))
        or clean_text(_extract_first(page_html, ".note-author", ".from"))
        or None
    )
    cover = _upgrade_https(_meta_content(page_html, "og:image"))
    body_html = _extract_first(
        page_html, "#link-report", ".note", ".topic-content", ".review-content"
    )
    blocks = html_to_blocks(_resolve_relative_images(body_html, final_url)) if body_html else []

    comments: list[tuple[str | None, str]] = []
    for _, inner in _extract_all(page_html, ".reply-doc", limit=MAX_REPLIES):
        c_author = clean_text(_extract_first(inner, "h4")) or None
        c_body = _extract_first(inner, ".reply-content", "p") or inner
        if c_body.strip():
            comments.append((c_author, c_body))
    if not comments:
        for _, inner in _extract_all(page_html, ".comment-item", limit=MAX_REPLIES):
            c_body = _extract_first(inner, ".comment-content", "p") or inner
            if c_body.strip():
                comments.append((None, c_body))
    _append_replies_blocks(blocks, comments, base_url=final_url)

    return _build_item(
        platform="douban",
        content_type=content_type,
        external_id=item_id,
        url=final_url,
        title=title,
        author=author,
        cover=cover,
        description=clean_text(str(_meta_content(page_html, "og:description") or "")) or None,
        blocks=blocks,
    )


def _extract_tieba(post_id: str, url: str, raw_cookies: str | None) -> ContentItem:
    canonical_url = f"https://tieba.baidu.com/p/{post_id}"
    page_html, final_url = _http_fetch(
        canonical_url, referer="https://tieba.baidu.com/", platform="tieba", raw_cookies=raw_cookies
    )
    title = clean_text(_extract_first(page_html, ".core_title_txt")) or _page_title(page_html) or f"百度贴吧 {post_id}"

    floors: list[tuple[str | None, str]] = []
    op_author: str | None = None
    for attrs, inner in _extract_all(page_html, ".l_post", limit=MAX_REPLIES + 1):
        floor_author: str | None = None
        raw_field = attrs.get("data-field")
        if raw_field:
            try:
                field_data = json.loads(html_module.unescape(raw_field))
                if isinstance(field_data, dict):
                    floor_author = clean_text(
                        str(((field_data.get("author") or {}).get("user_name")) or "")
                    ) or None
            except json.JSONDecodeError:
                pass
        if not floor_author:
            floor_author = clean_text(_extract_first(inner, ".p_author_name")) or None
        body_html = _extract_first(inner, ".d_post_content")
        if body_html.strip():
            if op_author is None:
                op_author = floor_author
            floors.append((floor_author, body_html))

    if not floors:
        for _, body_html in _extract_all(page_html, ".d_post_content", limit=MAX_REPLIES + 1):
            if body_html.strip():
                floors.append((None, body_html))

    if not floors:
        raise VideoSummaryError("未能从百度贴吧页面提取到帖子正文。")

    _, op_html = floors[0]
    blocks = html_to_blocks(_resolve_relative_images(op_html, final_url))
    _append_replies_blocks(blocks, floors[1:], base_url=final_url)

    return _build_item(
        platform="tieba",
        content_type="post",
        external_id=post_id,
        url=final_url,
        title=title,
        author=op_author,
        blocks=blocks,
    )


def _extract_hupu(thread_id: str, url: str, raw_cookies: str | None) -> ContentItem:
    page_html, final_url = _http_fetch(
        url, referer="https://bbs.hupu.com/", platform="hupu", raw_cookies=raw_cookies
    )
    next_data = extract_script_json(page_html, r'<script[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>')

    title = ""
    author: str | None = None
    owner_pic: str | None = None
    body_html = ""
    replies: list[tuple[str | None, str]] = []

    if isinstance(next_data, dict):
        page_props = (next_data.get("props") or {}).get("pageProps") or {}
        detail = page_props.get("detail") if isinstance(page_props.get("detail"), dict) else {}
        thread = detail.get("thread") or page_props.get("thread") or {}
        if isinstance(thread, dict) and thread:
            title = clean_text(str(thread.get("title") or ""))
            body_html = str(thread.get("content") or "")
            author_obj = thread.get("author") if isinstance(thread.get("author"), dict) else {}
            author = clean_text(str(author_obj.get("nickname") or author_obj.get("username") or thread.get("username") or "")) or None
            owner_pic = _upgrade_https(author_obj.get("header"))

        raw_replies = (
            detail.get("lightReplies")
            or detail.get("replies")
            or page_props.get("replies")
            or []
        )
        if isinstance(raw_replies, dict):
            raw_replies = raw_replies.get("list") or []
        if isinstance(raw_replies, list):
            for rep in raw_replies[:MAX_REPLIES]:
                if not isinstance(rep, dict):
                    continue
                rep_author_obj = rep.get("author") if isinstance(rep.get("author"), dict) else {}
                rep_author = clean_text(
                    str(rep_author_obj.get("nickname") or rep_author_obj.get("username") or rep.get("username") or "")
                ) or None
                rep_content = str(rep.get("content") or "")
                if rep_content.strip():
                    replies.append((rep_author, rep_content))

    if not body_html.strip():
        body_html = _extract_first(
            page_html, ".thread-content-detail", ".main-post-content", ".quote-content", "article"
        )
    if not replies:
        for _, inner in _extract_all(page_html, ".reply-list-content", limit=MAX_REPLIES):
            if inner.strip():
                replies.append((None, inner))

    blocks = html_to_blocks(_resolve_relative_images(body_html, final_url)) if body_html.strip() else []
    _append_replies_blocks(blocks, replies, base_url=final_url)

    title = title or clean_text(_extract_first(page_html, ".post-title", "h1")) or _page_title(page_html) or f"虎扑帖子 {thread_id}"
    return _build_item(
        platform="hupu",
        content_type="post",
        external_id=thread_id,
        url=final_url,
        title=title,
        author=author,
        owner_pic=owner_pic,
        blocks=blocks,
    )


def _extract_acfun(article_id: str, url: str, raw_cookies: str | None) -> ContentItem:
    canonical_url = f"https://www.acfun.cn/a/ac{article_id}"
    page_html, final_url = _http_fetch(
        canonical_url, referer="https://www.acfun.cn/", platform="acfun", raw_cookies=raw_cookies
    )

    title = ""
    author: str | None = None
    owner_pic: str | None = None
    cover: str | None = None
    body_html = ""

    for prefix in (r"window\.pageInfo\s*=\s*", r"window\.articleInfo\s*=\s*"):
        info_json = extract_script_json(page_html, prefix)
        if not isinstance(info_json, dict):
            continue
        title = clean_text(str(info_json.get("title") or ""))
        user = info_json.get("user") if isinstance(info_json.get("user"), dict) else {}
        author = clean_text(str(user.get("name") or info_json.get("author") or "")) or None
        owner_pic = _upgrade_https(user.get("headUrl"))
        cover = _upgrade_https(info_json.get("coverUrl"))
        parts = info_json.get("parts")
        if isinstance(parts, list) and parts:
            body_html = "\n".join(str(p.get("content") or "") for p in parts if isinstance(p, dict))
        if not body_html.strip():
            body_html = str(info_json.get("content") or ((info_json.get("article") or {}).get("content")) or "")
        if body_html.strip():
            break

    if not body_html.strip():
        body_html = _extract_first(page_html, ".article-content", "#article-content", "article")
    if not title:
        title = clean_text(_extract_first(page_html, ".article-title", "h1")) or _page_title(page_html) or f"AcFun 文章 ac{article_id}"
    if not cover:
        cover = _upgrade_https(_meta_content(page_html, "og:image"))

    blocks = html_to_blocks(_resolve_relative_images(body_html, final_url)) if body_html.strip() else []
    return _build_item(
        platform="acfun",
        content_type="article",
        external_id=f"ac{article_id}",
        url=final_url,
        title=title,
        author=author,
        owner_pic=owner_pic,
        cover=cover,
        description=clean_text(str(_meta_content(page_html, "og:description") or "")) or None,
        blocks=blocks,
    )


@dataclass(frozen=True)
class _CommunitySite:
    domains: tuple[str, ...]
    url_re: re.Pattern[str]
    handler: Callable[[str, str, str | None], ContentItem]


_COMMUNITY_SITES: tuple[_CommunitySite, ...] = (
    _CommunitySite(("v2ex.com",), re.compile(r"/t/(\d+)"), _extract_v2ex),
    _CommunitySite(("douban.com",), re.compile(r"/(?:note|review|group/topic)/(\d+)"), _extract_douban),
    _CommunitySite(("tieba.baidu.com",), re.compile(r"/p/(\d+)"), _extract_tieba),
    _CommunitySite(("bbs.hupu.com",), re.compile(r"/(\d+)\.html"), _extract_hupu),
    _CommunitySite(("acfun.cn",), re.compile(r"/a/ac(\d+)"), _extract_acfun),
)


def _match_community(url: str) -> tuple[_CommunitySite, str] | None:
    try:
        path = urllib.parse.urlparse(url).path
    except ValueError:
        return None
    for site in _COMMUNITY_SITES:
        if url_has_domain(url, *site.domains):
            m = site.url_re.search(path)
            if m:
                return site, m.group(1)
    return None


def match(url: str) -> bool:
    return _match_community(url) is not None


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    check_url_safety(url)
    matched = _match_community(url)
    if not matched:
        raise VideoSummaryError("未能识别的中文社区链接。")
    site, item_id = matched
    return site.handler(item_id, url, raw_cookies)
