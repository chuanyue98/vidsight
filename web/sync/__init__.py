from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from web.schemas import SyncRequest

from web.sync.notion import sync_to_notion
from web.sync.obsidian import sync_to_obsidian
from web.sync.feishu import sync_to_feishu

logger = logging.getLogger(__name__)


def sync_analysis(analysis_id: str, sync_req: SyncRequest, db_path: Path) -> dict[str, str]:
    from web.library import load_analysis_detail, update_analysis_sync_status
    try:
        update_analysis_sync_status(analysis_id, "syncing", None, None, db_path)
        data = load_analysis_detail(analysis_id, db_path)
    except Exception as exc:
        update_analysis_sync_status(analysis_id, "failed", str(exc), None, db_path)
        raise Exception(f"Failed to load analysis record: {exc}") from exc

    results = {}
    errors = []

    if sync_req.notion_api_key.strip() and sync_req.notion_parent_id.strip():
        try:
            url = sync_to_notion(data, sync_req.notion_api_key, sync_req.notion_parent_id)
            results["notion"] = url
        except Exception as exc:
            errors.append(f"Notion: {exc}")

    if sync_req.obsidian_vault_path.strip():
        try:
            path = sync_to_obsidian(data, sync_req.obsidian_vault_path)
            results["obsidian"] = path
        except Exception as exc:
            errors.append(f"Obsidian: {exc}")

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

    platforms_str = ",".join(results.keys()) if results else None
    if errors:
        error_str = "; ".join(errors)
        results["errors"] = error_str
        logger.error(f"Note sync failed for analysis {analysis_id}: {error_str}")
        update_analysis_sync_status(analysis_id, "failed", error_str, platforms_str, db_path)
    else:
        update_analysis_sync_status(analysis_id, "success", None, platforms_str, db_path)

    return results


__all__ = [
    "sync_analysis",
    "sync_to_notion",
    "sync_to_obsidian",
    "sync_to_feishu",
]
