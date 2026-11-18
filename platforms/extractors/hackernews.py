from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from core import SubtitleLine, VideoSummaryError, clean_text
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    check_url_safety,
    decode_text_bytes,
    read_limited_response_bytes,
    url_has_domain,
)

from ..base import ContentInfo, ContentItem
from ..htmlblocks import blocks_to_sections, blocks_to_text, html_to_blocks

logger = logging.getLogger(__name__)

_HN_UA = "Vidsight/1.0 (https://github.com/chuanyue98/vidsight)"
_MAX_COMMENTS = 40
_MAX_DEPTH = 4
_FIREBASE_MAX_TOP_KIDS = 12
_FIREBASE_MAX_REPLIES = 3
_FIREBASE_MAX_REQUESTS = 35


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        next_url = urllib.parse.urljoin(req.full_url, newurl)
        check_url_safety(next_url)
        return super().redirect_request(req, fp, code, msg, headers, next_url)


def parse_item_id(url: str) -> str | None:
    if not url_has_domain(url, "news.ycombinator.com", "ycombinator.com"):
        return None
    parsed = urllib.parse.urlparse(url)
    if parsed.path.rstrip("/") != "/item":
        return None
    params = urllib.parse.parse_qs(parsed.query)
    item_id = (params.get("id") or [""])[0].strip()
    return item_id if item_id.isdigit() else None


def match(url: str) -> bool:
    return parse_item_id(url) is not None


def _fetch_json(url: str) -> Any:
    check_url_safety(url)
    opener = urllib.request.build_opener(_SafeRedirectHandler)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _HN_UA,
            "Accept": "application/json,text/plain,*/*",
        },
    )
    try:
        with opener.open(req, timeout=20) as response:
            final_url = response.geturl()
            check_url_safety(final_url)
            raw = read_limited_response_bytes(response, final_url, max_bytes=MAX_TEXT_FETCH_BYTES)
            charset = response.headers.get_content_charset() or "utf-8"
            return json.loads(decode_text_bytes(raw, charset))
    except VideoSummaryError:
        raise
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"抓取 Hacker News 失败: HTTP {exc.code} ({url})") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抓取 Hacker News 失败: {exc.reason} ({url})") from exc
    except json.JSONDecodeError as exc:
        raise VideoSummaryError(f"Hacker News 接口返回了无效 JSON ({url})") from exc


def _fetch_firebase_tree(item_id: str) -> dict[str, Any]:
    root = _fetch_json(f"https://hacker-news.firebaseio.com/v0/item/{item_id}.json")
    if not isinstance(root, dict) or root.get("deleted") or root.get("dead"):
        raise VideoSummaryError(f"未找到 Hacker News 条目 {item_id}。")

    budget = [_FIREBASE_MAX_REQUESTS]

    def _load_children(kid_ids: list[Any], depth: int) -> list[dict[str, Any]]:
        if depth > _MAX_DEPTH or not kid_ids or budget[0] <= 0:
            return []
        limit = _FIREBASE_MAX_TOP_KIDS if depth == 1 else _FIREBASE_MAX_REPLIES
        children: list[dict[str, Any]] = []
        for kid in kid_ids[:limit]:
            if budget[0] <= 0:
                break
            if not isinstance(kid, (int, str)) or not str(kid).isdigit():
                continue
            budget[0] -= 1
            try:
                child = _fetch_json(f"https://hacker-news.firebaseio.com/v0/item/{kid}.json")
            except VideoSummaryError:
                continue
            if not isinstance(child, dict) or child.get("deleted") or child.get("dead"):
                continue
            children.append({
                "id": child.get("id"),
                "author": child.get("by"),
                "points": child.get("score"),
                "text": child.get("text") or "",
                "children": _load_children(child.get("kids") or [], depth + 1),
            })
        return children

    return {
        "id": root.get("id") or item_id,
        "title": root.get("title") or "",
        "url": root.get("url") or "",
        "author": root.get("by"),
        "points": root.get("score"),
        "text": root.get("text") or "",
        "children": _load_children(root.get("kids") or [], 1),
    }


def _clean_html_text(raw_html: str) -> str:
    if not raw_html or not raw_html.strip():
        return ""
    blocks = html_to_blocks(raw_html)
    text = blocks_to_text(blocks)
    if text:
        return text
    return clean_text(raw_html)


def _flatten_comments(
    children: list[Any],
    *,
    depth: int = 0,
    collected: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    if collected is None:
        collected = []
    if not isinstance(children, list) or depth > _MAX_DEPTH or len(collected) >= _MAX_COMMENTS:
        return collected

    for node in children:
        if len(collected) >= _MAX_COMMENTS:
            break
        if not isinstance(node, dict):
            continue
        if node.get("deleted") or node.get("dead"):
            continue
        body_text = _clean_html_text(str(node.get("text") or ""))
        author = str(node.get("author") or node.get("by") or "").strip()
        if body_text and author:
            collected.append({
                "author": author,
                "points": node.get("points"),
                "depth": depth,
                "body": body_text,
            })
        sub_children = node.get("children")
        if isinstance(sub_children, list) and sub_children:
            _flatten_comments(sub_children, depth=depth + 1, collected=collected)
    return collected


def _build_item_from_tree(tree: dict[str, Any], item_id: str) -> ContentItem:
    source_url = f"https://news.ycombinator.com/item?id={item_id}"
    story_url = str(tree.get("url") or "").strip() or None
    author = str(tree.get("author") or "").strip() or None
    points = tree.get("points")
    raw_title = clean_text(str(tree.get("title") or ""))
    story_text_html = str(tree.get("text") or "").strip()
    story_blocks = html_to_blocks(story_text_html) if story_text_html else []
    story_text = blocks_to_text(story_blocks) if story_blocks else ""

    title = raw_title or (story_text[:80] if story_text else f"Hacker News #{item_id}")

    blocks: list[dict[str, Any]] = []
    meta_parts = []
    if points is not None:
        meta_parts.append(f"Score: {points}")
    if author:
        meta_parts.append(f"Author: {author}")
    if story_url:
        meta_parts.append(f"Link: {story_url}")
    if meta_parts:
        blocks.append({"type": "text", "text": " | ".join(meta_parts)})

    if story_blocks:
        blocks.extend(story_blocks)

    comments = _flatten_comments(tree.get("children") or [])
    if comments:
        blocks.append({"type": "heading", "level": 2, "text": f"Comments ({len(comments)})"})
        for comment in comments:
            depth = int(comment.get("depth") or 0)
            pts = f" ({comment['points']} pts)" if comment.get("points") is not None else ""
            indent = "  " * depth + ("↳ " if depth > 0 else "")
            line = f"{indent}[{comment['author']}{pts}]: {comment['body']}"
            blocks.append({"type": "quote" if depth > 0 else "text", "text": line})

    if not story_url and not story_blocks and not comments and not raw_title:
        raise VideoSummaryError(f"Hacker News 条目 {item_id} 没有可提取的内容。")

    body_parts: list[str] = []
    for blk in blocks:
        if blk.get("type") in ("heading", "text", "quote", "code"):
            txt = (blk.get("text") or "").strip()
            if txt:
                body_parts.append(txt)
    body_plain = "\n\n".join(body_parts)
    transcript_text = f"{title}\n\n{body_plain}".strip() if body_plain else title

    desc_parts = [p for p in (f"Link: {story_url}" if story_url else "", story_text) if p]
    info = ContentInfo(
        title=title,
        content_type="post",
        external_id=item_id,
        author=author,
        owner=author,
        description="\n\n".join(desc_parts) if desc_parts else None,
        embed_url=source_url,
        metadata={
            "item_id": item_id,
            "points": points,
            "story_url": story_url,
            "comment_count": len(comments),
            "sections": blocks_to_sections(blocks),
        },
    )
    return ContentItem(
        platform="hackernews",
        info=info,
        source_url=source_url,
        media_url=source_url,
        embed_url=source_url,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=transcript_text)] if transcript_text else None,
        transcript_source="text" if transcript_text else None,
        requires_asr=False,
    )


def extract(url: str) -> ContentItem:
    check_url_safety(url)
    item_id = parse_item_id(url)
    if not item_id:
        raise VideoSummaryError("未能从 Hacker News 链接中识别 item ID。")

    algolia_url = f"https://hn.algolia.com/api/v1/items/{item_id}"
    try:
        tree = _fetch_json(algolia_url)
        if isinstance(tree, dict) and (tree.get("title") or tree.get("text") or tree.get("children")):
            return _build_item_from_tree(tree, item_id)
    except VideoSummaryError as exc:
        logger.info("HN Algolia API fallback to Firebase (%s)", exc)

    tree = _fetch_firebase_tree(item_id)
    return _build_item_from_tree(tree, item_id)
