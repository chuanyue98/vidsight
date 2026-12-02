from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)


def render_feishu_note(data: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    video = data.get("video") or {}
    summary = data.get("summary") or {}
    title = (video.get("title") or "Video Summary")[:800]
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
    return title, children[:50]


def _post(
    path: str, body: dict[str, Any], error: str, *, token: str | None = None, timeout: int = 15,
) -> dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"https://open.feishu.cn/open-apis/{path}",
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            response = json.load(res)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise RuntimeError(f"{error}: HTTP {exc.code}") from exc
    except OSError as exc:
        raise RuntimeError(f"{error}: request interrupted") from exc
    except ValueError as exc:
        raise RuntimeError(f"{error}: invalid response") from exc
    if not isinstance(response, dict):
        raise RuntimeError(f"{error}: invalid response")
    return response


def _api_code(response: dict[str, Any]) -> str:
    # Remote free-text errors can contain input values; the caller stores errors locally.
    code = response.get("code")
    return str(code) if type(code) is int else "unknown"


def sync_to_feishu(
    data: dict[str, Any], app_id: str, app_secret: str, folder_token: str | None = None,
    *, note: tuple[str, list[dict[str, Any]]] | None = None,
) -> str:
    app_id = app_id.strip()
    app_secret = app_secret.strip()
    if not app_id or not app_secret:
        raise ValueError("Feishu credentials missing")

    title, children = render_feishu_note(data) if note is None else note
    token_response = _post(
        "auth/v3/tenant_access_token/internal", {"app_id": app_id, "app_secret": app_secret},
        "Feishu authentication failed", timeout=10,
    )
    token = token_response.get("tenant_access_token")
    if token_response.get("code", 0) != 0 or not isinstance(token, str) or not token.strip():
        raise RuntimeError(f"Failed to retrieve tenant_access_token (code {_api_code(token_response)})")

    documents_path = "docx/v1/documents"
    create_body = {"title": title}
    if folder_token and folder_token.strip():
        create_body["folder_token"] = folder_token.strip()
    create_response = _post(
        documents_path, create_body, "Feishu document creation failed (document may already exist)",
        token=token,
    )
    if create_response.get("code") != 0:
        raise RuntimeError(f"Failed to create document (code {_api_code(create_response)})")
    payload = create_response.get("data")
    document = payload.get("document") if isinstance(payload, dict) else None
    doc_id = document.get("document_id") if isinstance(document, dict) else None
    if not isinstance(doc_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", doc_id):
        raise RuntimeError("document_id missing from response or invalid; a document may already exist")

    # The root block ID is the document ID. A successful create alone is not a complete sync.
    append_response = _post(
        f"{documents_path}/{doc_id}/blocks/{doc_id}/children", {"index": -1, "children": children},
        "Feishu block append failed (document may already exist)", token=token,
    )
    if append_response.get("code") != 0:
        raise RuntimeError(f"Failed to append blocks (code {_api_code(append_response)}); document may already exist")

    # Docx create returns an ID, not a browser URL. Keep the legacy link format;
    # resolving a tenant-specific URL requires a separate Drive metadata permission.
    return f"https://open.feishu.cn/docx/{doc_id}"
