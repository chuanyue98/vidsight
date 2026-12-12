"""Transactional, per-record summary history. No transcripts or credentials copied."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, HTTPException

from web.migrations import connect
from web.summary_schema import is_valid_summary, normalize_summary


def _read_version(raw: str) -> dict:
    # History is saved library content, not a new model response. In particular,
    # a legacy outline or bullet list can stand alone without an overview.
    summary = normalize_summary(json.loads(raw))
    if not is_valid_summary(summary):
        raise ValueError('该版本不是有效摘要')
    return summary


def _field_path(*names: str) -> str:
    # Match normalize_summary's first-present alias, even for explicit JSON null.
    cases = ' '.join(
        f"WHEN json_type(OLD.summary, '$.{key}') IS NOT NULL THEN '$.{key}'" for key in names
    )
    return f'CASE {cases} END'


# Keep the trigger self-contained for SQLite writers outside the web process.
# Exclude failures and empty content before pruning the last 20 usable versions.
_HISTORY_SAVE = f"""CREATE TRIGGER summary_history_save
    AFTER UPDATE OF summary ON analyses
    WHEN NEW.summary IS NOT OLD.summary AND CASE WHEN json_valid(OLD.summary) THEN
        json_type(OLD.summary, '$.raw') IS NULL
        AND COALESCE(json_extract(OLD.summary, '$.error'), '') IN ('', 0)
        AND COALESCE(json_extract(OLD.summary, '$.mode'), '') NOT IN ('raw', 'error', 'failed')
        AND COALESCE(json_extract(OLD.summary, '$.status'), '') NOT IN ('error', 'failed')
        AND (SELECT CASE WHEN overview IS NOT NULL THEN
            json_type(OLD.summary, overview) = 'text'
            AND trim(json_extract(OLD.summary, overview), ws) <> ''
            AND ltrim(json_extract(OLD.summary, overview), ws) NOT LIKE '摘要生成失败%'
            AND ltrim(json_extract(OLD.summary, overview), ws) NOT LIKE '总结生成失败%'
        ELSE
            (json_type(OLD.summary, points) IN ('text', 'array') AND EXISTS (
                SELECT 1 FROM json_each(OLD.summary, points)
                WHERE type = 'text' AND trim(value, ws) <> ''
            )) OR (json_type(OLD.summary, chapters) = 'array' AND EXISTS (
                SELECT 1 FROM json_each(OLD.summary, chapters) WHERE CASE type
                    WHEN 'text' THEN trim(value, ws) <> ''
                    WHEN 'array' THEN json_array_length(value) = 2
                        AND json_type(value, '$[1]') = 'text' AND trim(json_extract(value, '$[1]'), ws) <> ''
                    WHEN 'object' THEN
                        (json_type(value, '$.title') = 'text' AND trim(json_extract(value, '$.title'), ws) <> '')
                        OR (json_type(value, '$.summary') = 'text' AND trim(json_extract(value, '$.summary'), ws) <> '')
                END
            ))
        END FROM (SELECT
            {_field_path('overview', 'summary', 'summary_text')} AS overview,
            {_field_path('key_points', 'key_takeaways', 'bullets')} AS points,
            {_field_path('chapter_outline', 'chapters', 'outline')} AS chapters,
            char(9, 10, 11, 12, 13, 32, 160, 12288) AS ws
        ))
    ELSE 0 END
    BEGIN
        INSERT INTO summary_history(analysis_id, summary) VALUES (OLD.id, OLD.summary);
        DELETE FROM summary_history WHERE analysis_id = OLD.id AND version_id NOT IN (
            SELECT version_id FROM summary_history WHERE analysis_id = OLD.id
            ORDER BY version_id DESC LIMIT 20
        );
    END"""


def history_trigger_current(sql: str | None) -> bool:
    return sql == _HISTORY_SAVE


def init_versions(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS summary_history (
        version_id INTEGER PRIMARY KEY AUTOINCREMENT,
        analysis_id TEXT NOT NULL,
        summary TEXT NOT NULL,
        saved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_summary_history
                    ON summary_history(analysis_id, version_id DESC)""")
    # A trigger covers CLI upserts and selective resummarize/rewrite saves, and
    # rolls back with the source write. Never keep deleted records alive.
    conn.execute('DROP TRIGGER IF EXISTS summary_history_save')
    conn.execute(_HISTORY_SAVE)
    conn.execute("""CREATE TRIGGER IF NOT EXISTS summary_history_delete
        AFTER DELETE ON analyses BEGIN
            DELETE FROM summary_history WHERE analysis_id = OLD.id;
        END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS analysis_sync_dirty
        AFTER UPDATE OF title, summary, plain_text, source_url ON analyses
        WHEN OLD.sync_status IS NOT NULL AND (
            NEW.summary IS NOT OLD.summary OR NEW.title IS NOT OLD.title OR
            NEW.plain_text IS NOT OLD.plain_text OR NEW.source_url IS NOT OLD.source_url
        ) BEGIN
            UPDATE analyses SET sync_status = 'stale', sync_error = NULL WHERE id = NEW.id;
        END""")


def create_versions_router(database: Callable[[], Path]) -> APIRouter:
    router = APIRouter(prefix='/api/analyses/{record_id:path}/versions')

    @router.get('')
    def versions(record_id: str):
        with connect(database()) as conn:
            if not conn.execute('SELECT 1 FROM analyses WHERE id=?', (record_id,)).fetchone():
                raise HTTPException(404, '未找到记录')
            rows = conn.execute('''SELECT version_id, saved_at, summary FROM summary_history
                WHERE analysis_id=? ORDER BY version_id DESC LIMIT 20''', (record_id,))
            items = []
            for version_id, saved_at, raw in rows:
                try:
                    summary = _read_version(raw)
                except (ValueError, TypeError):
                    continue
                items.append({'id': version_id, 'saved_at': saved_at, 'summary': summary})
            return {'items': items}

    @router.post('/{version_id}/restore')
    def restore(record_id: str, version_id: int):
        with connect(database(), immediate=True) as conn:
            row = conn.execute('''SELECT summary FROM summary_history
                WHERE analysis_id=? AND version_id=?''', (record_id, version_id)).fetchone()
            if not row:
                raise HTTPException(404, '该版本不存在或已被清理')
            try:
                summary = _read_version(row[0])
            except (ValueError, TypeError) as exc:
                raise HTTPException(400, '该版本不是有效摘要') from exc
            cursor = conn.execute('UPDATE analyses SET summary=? WHERE id=?',
                                  (json.dumps(summary, ensure_ascii=False), record_id))
            if not cursor.rowcount:
                raise HTTPException(404, '未找到记录')
        return {'status': 'ok'}

    return router
