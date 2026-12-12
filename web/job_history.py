"""Merge live jobs with durable history without loading every video snapshot."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from web.library import _connect, job_from_row


def history_page(
    db_path: Path, live: dict[str, dict[str, Any]], limit: int, offset: int,
) -> tuple[list[dict[str, Any]], int]:
    # A submission may not have reached SQLite yet; a progress write may also
    # be older than the live state. Use the same snapshot for count and page.
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        conn.execute("CREATE TEMP TABLE live (id TEXT PRIMARY KEY, created_at REAL, active INTEGER)")
        conn.executemany(
            "INSERT INTO live VALUES (?, ?, ?)",
            ((key, job["created_at"], job.get("completed_at") is None) for key, job in live.items()),
        )
        total = len(live) + conn.execute(
            "SELECT COUNT(*) FROM analysis_jobs WHERE id NOT IN (SELECT id FROM live)"
        ).fetchone()[0]
        rows = conn.execute("""
            WITH page AS (
                SELECT id, created_at, active FROM live
                UNION ALL
                SELECT id, created_at, 0 FROM analysis_jobs WHERE id NOT IN (SELECT id FROM live)
                ORDER BY active DESC, created_at DESC, id DESC LIMIT ? OFFSET ?
            )
            SELECT page.id AS job_id, j.* FROM page LEFT JOIN analysis_jobs j ON page.id = j.id
            ORDER BY page.active DESC, page.created_at DESC, page.id DESC
        """, (limit, offset))
        return [live.get(row["job_id"]) or job_from_row(row) for row in rows], total
