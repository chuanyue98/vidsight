from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)


def sync_to_notion(data: dict[str, Any], api_key: str, parent_id: str) -> str:
    api_key = api_key.strip()
    parent_id = parent_id.strip().replace("-", "")
    if not api_key or not parent_id:
        raise ValueError("Notion credentials or parent ID missing")

    video = data.get("video") or {}
    summary = data.get("summary") or {}

    title = video.get("title") or "Video Summary"
    source_url = video.get("source_url") or ""
    author = video.get("owner") or "Unknown"
    platform = video.get("platform") or "Local"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Notion-Version": "2022-06-28",
    }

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
            ts = chap.get("timestamp") or "00:00"
            c_title = chap.get("title") or "Untitled"
            c_sum = chap.get("summary") or ""
            children.append({
                "object": "block",
                "type": "heading_3",
                "heading_3": {
                    "rich_text": [{"type": "text", "text": {"content": f"[{ts}] {c_title}"}}]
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

    children = children[:99]

    body_db = {
        "parent": {"database_id": parent_id},
        "properties": {
            "Name": {
                "title": [{"text": {"content": title[:2000]}}]
            }
        },
        "children": children
    }

    req_db = urllib.request.Request(
        "https://api.notion.com/v1/pages",
        data=json.dumps(body_db).encode("utf-8"),
        headers=headers,
        method="POST"
    )

    try:
        with urllib.request.urlopen(req_db, timeout=15) as res:
            res_data = json.loads(res.read().decode("utf-8"))
            return res_data.get("url") or "Success"
    except urllib.error.HTTPError as exc:
        logger.info(f"Notion DB parent sync failed (code={exc.code}), trying Page parent fallback...")
        body_page = {
            "parent": {"page_id": parent_id},
            "properties": {
                "title": {
                    "title": [{"text": {"content": title[:2000]}}]
                }
            },
            "children": children
        }
        req_page = urllib.request.Request(
            "https://api.notion.com/v1/pages",
            data=json.dumps(body_page).encode("utf-8"),
            headers=headers,
            method="POST"
        )
        try:
            with urllib.request.urlopen(req_page, timeout=15) as res:
                res_data = json.loads(res.read().decode("utf-8"))
                return res_data.get("url") or "Success"
        except urllib.error.URLError as exc2:
            raise Exception(f"Notion sync failed: {exc2}") from exc2
