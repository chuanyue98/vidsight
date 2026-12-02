from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)


def normalize_notion_parent(parent_id: str) -> str:
    return parent_id.strip().replace("-", "").lower()


def render_notion_note(data: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    video = data.get("video") or {}
    summary = data.get("summary") or {}
    title = (video.get("title") or "Video Summary")[:2000]
    children = []

    overview = summary.get("overview") or "No overview provided."
    children.append({
        "object": "block",
        "type": "heading_1",
        "heading_1": {
            "rich_text": [{"type": "text", "text": {"content": "📝 Overview"}}]
        }
    })
    children.append({
        "object": "block",
        "type": "paragraph",
        "paragraph": {
            "rich_text": [{"type": "text", "text": {"content": overview[:2000]}}]
        }
    })

    key_points = summary.get("key_points") or []
    if key_points:
        children.append({
            "object": "block",
            "type": "heading_1",
            "heading_1": {
                "rich_text": [{"type": "text", "text": {"content": "💡 Key Highlights"}}]
            }
        })
        for pt in key_points[:50]:
            children.append({
                "object": "block",
                "type": "bulleted_list_item",
                "bulleted_list_item": {
                    "rich_text": [{"type": "text", "text": {"content": pt[:2000]}}]
                }
            })

    chapters = summary.get("chapter_outline") or []
    if chapters:
        children.append({
            "object": "block",
            "type": "heading_1",
            "heading_1": {
                "rich_text": [{"type": "text", "text": {"content": "📑 Chapter Outline"}}]
            }
        })
        for chap in chapters[:30]:
            ts = (chap.get("timestamp") or "").strip()
            c_title = chap.get("title") or "Untitled"
            c_sum = chap.get("summary") or ""
            heading_text = f"[{ts}] {c_title}" if ts else c_title
            children.append({
                "object": "block",
                "type": "heading_3",
                "heading_3": {
                    "rich_text": [{"type": "text", "text": {"content": heading_text}}]
                }
            })
            if c_sum:
                children.append({
                    "object": "block",
                    "type": "paragraph",
                    "paragraph": {
                        "rich_text": [{"type": "text", "text": {"content": c_sum[:2000]}}]
                    }
                })

    action_items = summary.get("action_items") or []
    if action_items:
        children.append({
            "object": "block",
            "type": "heading_1",
            "heading_1": {
                "rich_text": [{"type": "text", "text": {"content": "🚀 Action Items"}}]
            }
        })
        for item in action_items[:20]:
            children.append({
                "object": "block",
                "type": "to_do",
                "to_do": {
                    "rich_text": [{"type": "text", "text": {"content": item[:2000]}}],
                    "checked": False
                }
            })

    if len(children) > 99:
        logger.warning("Notion content truncated from %d to 99 blocks (API limit)", len(children))
    return title, children[:99]


def sync_to_notion(
    data: dict[str, Any], api_key: str, parent_id: str,
    *, note: tuple[str, list[dict[str, Any]]] | None = None,
) -> str:
    api_key = api_key.strip()
    parent_id = normalize_notion_parent(parent_id)
    if not api_key or not parent_id:
        raise ValueError("Notion credentials or parent ID missing")

    title, children = render_notion_note(data) if note is None else note
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Notion-Version": "2022-06-28",
    }

    def create_page(parent_type: str, title_property: str) -> str:
        body = {
            "parent": {parent_type: parent_id},
            "properties": {title_property: {"title": [{"text": {"content": title}}]}},
            "children": children,
        }
        req = urllib.request.Request(
            "https://api.notion.com/v1/pages",
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as res:
            try:
                response = json.load(res)
                url = response.get("url") if isinstance(response, dict) else None
                if isinstance(url, str):
                    parsed = urlsplit(url)
                    if parsed.scheme == "https" and parsed.hostname and parsed.username is None:
                        return url
            except ValueError:
                pass
        raise RuntimeError("Notion create response missing a valid page URL; a page may already exist")

    try:
        try:
            return create_page("database_id", "Name")
        except urllib.error.HTTPError as exc:
            if exc.code not in (400, 404):
                raise
            exc.close()
            logger.info("Notion database parent rejected (HTTP %s); trying page parent", exc.code)
        return create_page("page_id", "title")
    except urllib.error.HTTPError as exc:
        exc.close()
        raise RuntimeError(f"Notion sync failed: HTTP {exc.code}") from exc
    except OSError as exc:
        raise RuntimeError("Notion sync failed: request interrupted; a page may already exist") from exc
    except ValueError as exc:
        # HTTP libraries can include the raw malformed Authorization header in errors.
        raise RuntimeError("Notion sync failed: invalid request") from exc
