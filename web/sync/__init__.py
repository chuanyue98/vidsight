from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from collections.abc import Callable
from pathlib import Path
from threading import Lock
from weakref import WeakValueDictionary

from web.schemas import SyncRequest
from web.sync.feishu import render_feishu_note, sync_to_feishu
from web.sync.notes import Note
from web.sync.notion import normalize_notion_parent, render_notion_note, sync_to_notion
from web.sync.obsidian import sync_to_obsidian
from web.sync.progress import Progress, load_progress

logger = logging.getLogger(__name__)
_sync_locks = WeakValueDictionary()
_sync_locks_guard = Lock()
# Bump a provider's version when changing its export contract (e.g. adding pagination).
_REMOTE_NOTE_VERSION = {"notion": 2, "feishu": 2}


class SyncConfigurationError(ValueError):
    """No complete sync destination is configured."""


def _digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def _reuse_or_create_link(
    analysis_id: str, platform: str, destination: tuple[str, ...], note: Note,
    db_path: Path, create: Callable[[Progress], str],
) -> str:
    from web.library import AnalysisNotFound, load_analysis_sync_link, save_analysis_sync_link

    destination_hash = _digest(destination)
    content_hash = _digest((_REMOTE_NOTE_VERSION[platform], note))
    cached = load_analysis_sync_link(analysis_id, platform, destination_hash, content_hash, db_path)
    if cached is not None:
        return cached

    progress = load_progress(analysis_id, platform, destination_hash, content_hash, db_path)
    total = len(note[1])
    if not 0 <= progress.written <= total or (
        progress.pending_end is not None and not progress.written < progress.pending_end <= total
    ):
        raise RuntimeError("Invalid note checkpoint; check the remote note before retrying")
    try:
        url = create(progress)
    except RuntimeError as exc:
        if not progress.url:
            raise
        raise RuntimeError(f"{exc}（已确认 {progress.written}/{total} 块）") from exc
    if not isinstance(url, str) or not url.startswith("https://"):
        raise RuntimeError("No remote URL returned; a note may already exist")
    try:
        save_analysis_sync_link(analysis_id, platform, destination_hash, content_hash, url, db_path)
    except (sqlite3.Error, AnalysisNotFound) as exc:
        raise RuntimeError("Remote note created, but its link could not be saved locally; check before retrying") from exc
    return url


def sync_analysis(analysis_id: str, sync_req: SyncRequest, db_path: Path) -> dict[str, str]:
    # Manual and automatic sync use this same entry point. Serialize requests
    # for one record through lookup, remote creation and commit, without an
    # open SQLite write transaction during the network calls.
    key = (db_path.resolve(), analysis_id)
    with _sync_locks_guard:
        lock = _sync_locks.get(key)
        if lock is None:
            lock = Lock()
            _sync_locks[key] = lock
    with lock:
        return _sync_analysis(analysis_id, sync_req, db_path)


def _sync_analysis(analysis_id: str, sync_req: SyncRequest, db_path: Path) -> dict[str, str]:
    from web.library import AnalysisNotFound, load_analysis_detail, update_analysis_sync_status

    try:
        update_analysis_sync_status(analysis_id, "syncing", None, None, db_path)
        data = load_analysis_detail(analysis_id, db_path)
    except AnalysisNotFound:
        raise
    except Exception as exc:
        update_analysis_sync_status(analysis_id, "failed", str(exc), None, db_path)
        raise Exception(f"Failed to load analysis record: {exc}") from exc

    results = {}
    errors = []

    if sync_req.notion_api_key.strip() and sync_req.notion_parent_id.strip():
        try:
            parent_id = normalize_notion_parent(sync_req.notion_parent_id)
            if not parent_id:
                raise ValueError("Notion parent ID missing")
            note = render_notion_note(data)
            # A Notion parent UUID identifies the destination, not the API key.
            results["notion"] = _reuse_or_create_link(
                analysis_id, "notion", (parent_id,), note, db_path,
                lambda progress: sync_to_notion(
                    data, sync_req.notion_api_key, parent_id, note=note, progress=progress,
                ),
            )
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
            app_id = sync_req.feishu_app_id.strip()
            folder_token = sync_req.feishu_folder_token.strip()
            note = render_feishu_note(data)
            # The internal app identifies the tenant context, including its
            # default location when no folder is configured. Never key on its secret.
            results["feishu"] = _reuse_or_create_link(
                analysis_id, "feishu", (app_id, folder_token), note, db_path,
                lambda progress: sync_to_feishu(
                    data, app_id, sync_req.feishu_app_secret, folder_token, note=note, progress=progress,
                ),
            )
        except Exception as exc:
            errors.append(f"Feishu: {exc}")

    if not results and not errors:
        err_msg = "没有配置任何同步的目标。请在“设置”中填写 Notion、Obsidian 或飞书配置。"
        update_analysis_sync_status(analysis_id, "failed", err_msg, None, db_path)
        raise SyncConfigurationError(err_msg)

    platforms_str = ",".join(results.keys()) if results else None
    error_str = "; ".join(errors) if errors else None
    if error_str:
        results["errors"] = error_str
        logger.error(f"Note sync failed for analysis {analysis_id}: {error_str}")
    status = "failed" if errors else "success"
    if update_analysis_sync_status(analysis_id, status, error_str, platforms_str, db_path) is False:
        # The remote links belong to the old content version, not the current editor state.
        return {"errors": "同步期间内容已修改，请重新同步。"}
    return results


__all__ = [
    "sync_analysis",
    "sync_to_notion",
    "sync_to_obsidian",
    "sync_to_feishu",
]
