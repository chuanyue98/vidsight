from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)


def _read_http_error(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", errors="replace").strip()
    except Exception:
        body = ""
    return f"HTTP {exc.code}: {body[:400]}" if body else f"HTTP {exc.code}"


def sync_to_feishu(data: dict[str, Any], app_id: str, app_secret: str, folder_token: str | None = None) -> str:
    app_id = app_id.strip()
    app_secret = app_secret.strip()
    if not app_id or not app_secret:
        raise ValueError("Feishu credentials missing")

    video = data.get("video") or {}
    summary = data.get("summary") or {}
    title = video.get("title") or "Video Summary"

    token_url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
    token_body = {"app_id": app_id, "app_secret": app_secret}
    req_token = urllib.request.Request(
        token_url,
        data=json.dumps(token_body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        with urllib.request.urlopen(req_token, timeout=10) as res:
            res_json = json.loads(res.read().decode("utf-8"))
            token = res_json.get("tenant_access_token")
            if not token:
                raise Exception(f"Failed to retrieve tenant_access_token: {res_json.get('msg')}")
    except urllib.error.HTTPError as exc:
        raise Exception(f"Feishu authentication failed: {_read_http_error(exc)}") from exc
    except Exception as exc:
        raise Exception(f"Feishu authentication failed: {exc}") from exc

    create_url = "https://open.feishu.cn/open-apis/docx/v1/documents"
    create_body = {"title": title[:800]}
    if folder_token and folder_token.strip():
        create_body["folder_token"] = folder_token.strip()

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    req_create = urllib.request.Request(
        create_url,
        data=json.dumps(create_body).encode("utf-8"),
        headers=headers,
        method="POST"
    )

    try:
        with urllib.request.urlopen(req_create, timeout=15) as res:
            res_json = json.loads(res.read().decode("utf-8"))
            if res_json.get("code") != 0:
                raise Exception(f"Failed to create document: {res_json.get('msg')}")
            doc_info = res_json.get("data", {}).get("document", {})
            doc_id = doc_info.get("document_id")
            if not doc_id:
                raise Exception("document_id missing from response")
    except urllib.error.HTTPError as exc:
        raise Exception(f"Feishu document creation failed: {_read_http_error(exc)}") from exc
    except Exception as exc:
        raise Exception(f"Feishu document creation failed: {exc}") from exc

    children = []

    overview = summary.get("overview") or "No overview provided."
    children.append({
        "block_type": 3,
        "heading1": {
            "elements": [{"text_run": {"content": "📝 Overview", "text_element_style": {}}}]
        }
    })
    children.append({
        "block_type": 2,
        "text": {
            "elements": [{"text_run": {"content": overview, "text_element_style": {}}}]
        }
    })

    key_points = summary.get("key_points") or []
    if key_points:
        children.append({
            "block_type": 3,
            "heading1": {
                "elements": [{"text_run": {"content": "💡 Key Highlights", "text_element_style": {}}}]
            }
        })
        for pt in key_points:
            children.append({
                "block_type": 12,
                "bullet": {
                    "elements": [{"text_run": {"content": pt, "text_element_style": {}}}]
                }
            })

    chapters = summary.get("chapter_outline") or []
    if chapters:
        children.append({
            "block_type": 3,
            "heading1": {
                "elements": [{"text_run": {"content": "📑 Chapter Outline", "text_element_style": {}}}]
            }
        })
        for chap in chapters:
            ts = (chap.get("timestamp") or "").strip()
            c_title = chap.get("title") or "Untitled"
            c_sum = chap.get("summary") or ""
            heading_text = f"[{ts}] {c_title}" if ts else c_title
            children.append({
                "block_type": 5,
                "heading3": {
                    "elements": [{"text_run": {"content": heading_text, "text_element_style": {}}}]
                }
            })
            if c_sum:
                children.append({
                    "block_type": 2,
                    "text": {
                        "elements": [{"text_run": {"content": c_sum, "text_element_style": {}}}]
                    }
                })

    action_items = summary.get("action_items") or []
    if action_items:
        children.append({
            "block_type": 3,
            "heading1": {
                "elements": [{"text_run": {"content": "🚀 Action Items", "text_element_style": {}}}]
            }
        })
        for item in action_items:
            children.append({
                "block_type": 17,
                "todo": {
                    "elements": [{"text_run": {"content": item, "text_element_style": {}}}],
                    "style": {"done": False}
                }
            })

    if len(children) > 50:
        logger.warning("Feishu content truncated from %d to 50 blocks (API limit)", len(children))
    children = children[:50]

    append_url = f"https://open.feishu.cn/open-apis/docx/v1/documents/{doc_id}/blocks/root/children"
    append_body = {"index": -1, "children": children}

    req_append = urllib.request.Request(
        append_url,
        data=json.dumps(append_body).encode("utf-8"),
        headers=headers,
        method="POST"
    )

    try:
        with urllib.request.urlopen(req_append, timeout=15) as res:
            res_json = json.loads(res.read().decode("utf-8"))
            if res_json.get("code") != 0:
                raise Exception(f"Failed to append blocks: {res_json.get('msg')}")
    except urllib.error.HTTPError as exc:
        raise Exception(f"Feishu block append failed: {_read_http_error(exc)}") from exc
    except Exception as exc:
        raise Exception(f"Feishu block append failed: {exc}") from exc

    return f"https://open.feishu.cn/docx/{doc_id}"
