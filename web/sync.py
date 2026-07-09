from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from web.schemas import SyncRequest

logger = logging.getLogger(__name__)


def sanitize_filename(name: str) -> str:
    # Replace characters that are invalid in Windows/macOS/Linux filenames
    return re.sub(r'[\\/*?:"<>|]', "_", name).strip()


def sync_to_notion(data: dict[str, Any], api_key: str, parent_id: str) -> str:
    """Sync an analysis record to Notion.
    Returns the URL of the created Notion page.
    """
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

    # Construct block children
    children = []

    # Overview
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

    # Highlights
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

    # Outline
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

    # Action Items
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

    # Truncate to 99 blocks to respect Notion's limit of 100 block children during page creation
    children = children[:99]

    # Try database parent first.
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
        # Fallback to page parent if it fails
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


def sync_to_obsidian(data: dict[str, Any], vault_path: str) -> str:
    """Sync to Obsidian by writing a markdown file to the local Vault folder.
    """
    vault_path = vault_path.strip()
    if not vault_path:
        raise ValueError("Obsidian vault path missing")

    # Auto-convert Windows paths (e.g. E:\me\inbox or E:/me/inbox) to WSL mounts (e.g. /mnt/e/me/inbox) on Linux
    import sys
    if sys.platform.startswith("linux") and re.match(r'^[a-zA-Z]:[\\/]', vault_path):
        drive = vault_path[0].lower()
        rest = vault_path[3:].replace("\\", "/")
        vault_path = f"/mnt/{drive}/{rest}"

    path = Path(vault_path).expanduser().resolve()
    
    # Check if the path is relative to the user's home directory OR is under a WSL mount (/mnt/)
    home = Path.home().resolve()
    is_safe = False
    
    if path.is_relative_to(home):
        is_safe = True
    elif path.is_relative_to(Path("/mnt")):
        # Block direct writes to /mnt or drive roots (e.g. /mnt/e)
        if path == Path("/mnt") or (len(path.parts) == 3 and path.parts[1] == "mnt"):
            raise ValueError("不允许直接写入挂载根目录或驱动器根目录")
        is_safe = True
        
    if not is_safe:
        raise ValueError("Obsidian 仓库路径必须位于用户主目录下或 WSL 挂载目录 (/mnt/) 下，且不能是敏感系统/配置目录")

    # Apply sensitive directory checks globally (anywhere in the path)
    sensitive_dirs = {".ssh", ".gnupg", ".config", ".gemini"}
    if any(part in sensitive_dirs for part in path.parts):
        raise ValueError("Obsidian 仓库路径包含敏感配置目录")

    if not path.exists():
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise Exception(f"Unable to create Obsidian vault path: {exc}") from exc

    video = data.get("video") or {}
    title = video.get("title") or "Video Summary"
    filename = sanitize_filename(title)
    if not filename:
        filename = "summary"

    from core.export import to_markdown
    md_content = to_markdown(data)

    file_path = path / f"{filename}.md"
    if file_path.exists():
        from datetime import datetime
        ts = datetime.now().strftime("%Y%m%d%H%M%S")
        file_path = path / f"{filename}_{ts}.md"

    with open(file_path, "w", encoding="utf-8") as f:
        f.write(md_content)

    return str(file_path)


def sync_to_feishu(data: dict[str, Any], app_id: str, app_secret: str, folder_token: str | None = None) -> str:
    """Sync an analysis record to Feishu Docx.
    """
    app_id = app_id.strip()
    app_secret = app_secret.strip()
    if not app_id or not app_secret:
        raise ValueError("Feishu credentials missing")

    video = data.get("video") or {}
    summary = data.get("summary") or {}
    title = video.get("title") or "Video Summary"

    # 1. Get tenant_access_token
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
    except Exception as exc:
        raise Exception(f"Feishu authentication failed: {exc}") from exc

    # 2. Create a blank document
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
    except Exception as exc:
        raise Exception(f"Feishu document creation failed: {exc}") from exc

    # 3. Construct and append blocks
    children = []

    # Overview
    overview = summary.get("overview") or "No overview provided."
    children.append({
        "block_type": 3,  # heading 1
        "heading1": {
            "elements": [{"text_run": {"content": "📝 Overview", "text_element_style": {}}}]
        }
    })
    children.append({
        "block_type": 2,  # text block
        "text": {
            "elements": [{"text_run": {"content": overview, "text_element_style": {}}}]
        }
    })

    # Highlights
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
                "block_type": 12,  # bullet list
                "bullet": {
                    "elements": [{"text_run": {"content": pt, "text_element_style": {}}}]
                }
            })

    # Outline
    chapters = summary.get("chapter_outline") or []
    if chapters:
        children.append({
            "block_type": 3,
            "heading1": {
                "elements": [{"text_run": {"content": "📑 Chapter Outline", "text_element_style": {}}}]
            }
        })
        for chap in chapters:
            ts = chap.get("timestamp") or "00:00"
            c_title = chap.get("title") or "Untitled"
            c_sum = chap.get("summary") or ""
            children.append({
                "block_type": 5,  # heading 3
                "heading3": {
                    "elements": [{"text_run": {"content": f"[{ts}] {c_title}", "text_element_style": {}}}]
                }
            })
            if c_sum:
                children.append({
                    "block_type": 2,
                    "text": {
                        "elements": [{"text_run": {"content": c_sum, "text_element_style": {}}}]
                    }
                })

    # Action Items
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
                "block_type": 17,  # todo list
                "todo": {
                    "elements": [{"text_run": {"content": item, "text_element_style": {}}}],
                    "style": {"done": False}
                }
            })

    # Truncate children to avoid Feishu API limits
    children = children[:50]

    # Post children to doc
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
    except Exception as exc:
        raise Exception(f"Feishu block append failed: {exc}") from exc

    return f"https://open.feishu.cn/docx/{doc_id}"


def sync_analysis(analysis_id: str, sync_req: SyncRequest, db_path: Path) -> dict[str, str]:
    """Sync the analysis record to all configured and enabled destinations.
    """
    from web.library import load_analysis_detail, update_analysis_sync_status
    try:
        # Mark syncing in progress
        update_analysis_sync_status(analysis_id, "syncing", None, None, db_path)
        data = load_analysis_detail(analysis_id, db_path)
    except Exception as exc:
        update_analysis_sync_status(analysis_id, "failed", str(exc), None, db_path)
        raise Exception(f"Failed to load analysis record: {exc}") from exc

    results = {}
    errors = []

    # Notion
    if sync_req.notion_api_key.strip() and sync_req.notion_parent_id.strip():
        try:
            url = sync_to_notion(data, sync_req.notion_api_key, sync_req.notion_parent_id)
            results["notion"] = url
        except Exception as exc:
            errors.append(f"Notion: {exc}")

    # Obsidian
    if sync_req.obsidian_vault_path.strip():
        try:
            path = sync_to_obsidian(data, sync_req.obsidian_vault_path)
            results["obsidian"] = path
        except Exception as exc:
            errors.append(f"Obsidian: {exc}")

    # Feishu
    if sync_req.feishu_app_id.strip() and sync_req.feishu_app_secret.strip():
        try:
            url = sync_to_feishu(
                data,
                sync_req.feishu_app_id,
                sync_req.feishu_app_secret,
                sync_req.feishu_folder_token
            )
            results["feishu"] = url
        except Exception as exc:
            errors.append(f"Feishu: {exc}")

    if not results and not errors:
        err_msg = "没有配置任何同步的目标。请在“设置”中填写 Notion、Obsidian 或飞书配置。"
        update_analysis_sync_status(analysis_id, "failed", err_msg, None, db_path)
        raise Exception(err_msg)

    # Persist results in DB
    platforms_str = ",".join(results.keys()) if results else None
    if errors:
        error_str = "; ".join(errors)
        results["errors"] = error_str
        logger.error(f"Note sync failed for analysis {analysis_id}: {error_str}")
        update_analysis_sync_status(analysis_id, "failed", error_str, platforms_str, db_path)
    else:
        update_analysis_sync_status(analysis_id, "success", None, platforms_str, db_path)

    return results
