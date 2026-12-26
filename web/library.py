from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

from core.archive import safe_archive_id
from platforms.metadata import PLATFORM_DOMAINS, infer_platform
from platforms.metadata import platform_label_for as _platform_label_for
from web import citation_location, media_archive, migrations
from web.library_query import fetch_page
from web.organization import init_organization
from web.search import init_search
from web.summary_schema import is_valid_summary, normalize_summary
from web.versions import history_trigger_current, init_versions


class AnalysisNotFound(LookupError):
    pass


logger = logging.getLogger(__name__)


_connect = migrations.connect


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


_ANALYSES_MIGRATIONS = (
    ("archive_json", "TEXT"),
    ("archive_generation", "TEXT"),
    ("blocks_json", "TEXT"),
    ("content_type", "TEXT"),
    ("platform", "TEXT"),
    ("media_url", "TEXT"),
    ("images_json", "TEXT"),
    ("owner_pic", "TEXT"),
    ("sync_status", "TEXT"),
    ("sync_error", "TEXT"),
    ("sync_platforms", "TEXT"),
    ("external_id", "TEXT"),
    ("category", "TEXT"),
)


_JOB_MIGRATIONS = (
    ("reused", "INTEGER DEFAULT 0"), ("extract_only", "INTEGER DEFAULT 0"),
    ("label", "TEXT"), ("error_code", "TEXT"),
)


def _needs_schema_changes(conn: sqlite3.Connection) -> bool:
    # Inspect only metadata. A versionless library may already have all v1 objects.
    objects = dict(conn.execute("SELECT name, sql FROM sqlite_master"))
    required = {
        "analyses", "idx_analyses_created_at", "idx_analyses_source_url",
        "idx_analyses_platform", "idx_analyses_category",
        "analysis_jobs", "idx_analysis_jobs_completed_at",
        "analysis_sync_links", "analysis_sync_links_ad",
        "analysis_sync_progress", "analysis_sync_progress_ad", "analysis_sync_progress_done",
        "analysis_organization", "idx_organization_folder", "idx_organization_pinned",
        "analysis_organization_ad", "summary_history", "idx_summary_history",
        "summary_history_save", "summary_history_delete", "analysis_sync_dirty",
    }
    if not required.issubset(objects) or not history_trigger_current(objects.get('summary_history_save')):
        return True
    for table, additions in (("analyses", _ANALYSES_MIGRATIONS), ("analysis_jobs", _JOB_MIGRATIONS)):
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if any(name not in columns for name, _ in additions):
            return True

    # Optional search extensions depend on the SQLite build. Do not back up a
    # LIKE-only library on every startup when trigram is unavailable.
    if "analyses_fts" not in objects:
        try:
            conn.execute("CREATE VIRTUAL TABLE temp.trigram_probe USING fts5(x, tokenize='trigram')")
        except sqlite3.OperationalError as exc:
            if "no such module" in str(exc) or "no such tokenizer" in str(exc):
                return False
            raise
        conn.execute("DROP TABLE temp.trigram_probe")
        return True
    if not {"analyses_fts_ai", "analyses_fts_ad"}.issubset(objects) or (
        "UPDATE OF" not in (objects.get("analyses_fts_au") or "").upper()
    ):
        return True
    if "analyses_search_vocab" not in objects:
        return bool(conn.execute("SELECT 1 FROM pragma_module_list WHERE name='fts5vocab'").fetchone())
    return any(f"idx_analyses_suffix_{col}" not in objects for col in _FTS_COLUMNS)


def init_db(db_path: Path) -> None:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with _connect(db_path) as conn, migrations.upgrade(conn, db_path, _needs_schema_changes) as change:
        if not change:
            # Legacy CLI inserts may still omit category after a successful migration.
            _backfill_categories(conn)
            return
        conn.execute("""
            CREATE TABLE IF NOT EXISTS analyses (
                id TEXT PRIMARY KEY,
                title TEXT,
                owner TEXT,
                owner_pic TEXT,
                description TEXT,
                pic TEXT,
                duration INTEGER,
                source_url TEXT,
                embed_url TEXT,
                source TEXT,
                platform TEXT,
                media_url TEXT,
                images_json TEXT,
                plain_text TEXT,
                timestamped_text TEXT,
                lines_json TEXT,
                summary TEXT,
                archive_json TEXT,
                blocks_json TEXT,
                content_type TEXT,
                sync_status TEXT,
                sync_error TEXT,
                sync_platforms TEXT,
                external_id TEXT,
                category TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        existing_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(analyses)").fetchall()
        }
        for col_name, col_type in _ANALYSES_MIGRATIONS:
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE analyses ADD COLUMN {col_name} {col_type}")

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_analyses_created_at"
            " ON analyses (created_at DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_analyses_source_url"
            " ON analyses (source_url)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_analyses_platform"
            " ON analyses (platform)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_analyses_category"
            " ON analyses (category)"
        )

        _init_fts(conn)
        _backfill_categories(conn)
        init_search(conn)
        init_organization(conn)
        init_versions(conn)
        _init_jobs(conn)
        _init_sync_links(conn)


def _init_sync_links(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS analysis_sync_links (
            analysis_id TEXT NOT NULL,
            platform TEXT NOT NULL,
            destination_hash TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            remote_url TEXT NOT NULL,
            PRIMARY KEY (analysis_id, platform, destination_hash, content_hash)
        )
    """)
    # Removing an analysis forgets its local links, not the remote notes.
    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS analysis_sync_links_ad AFTER DELETE ON analyses BEGIN
            DELETE FROM analysis_sync_links WHERE analysis_id = old.id;
        END
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS analysis_sync_progress (
            analysis_id TEXT NOT NULL, platform TEXT NOT NULL,
            destination_hash TEXT NOT NULL, content_hash TEXT NOT NULL,
            remote_id TEXT NOT NULL, remote_url TEXT NOT NULL,
            written INTEGER NOT NULL, pending_end INTEGER,
            PRIMARY KEY (analysis_id, platform, destination_hash, content_hash)
        )
    """)
    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS analysis_sync_progress_ad AFTER DELETE ON analyses BEGIN
            DELETE FROM analysis_sync_progress WHERE analysis_id = old.id;
        END
    """)
    # Commit the final link and forget the checkpoint in the same transaction.
    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS analysis_sync_progress_done
        AFTER INSERT ON analysis_sync_links BEGIN
            DELETE FROM analysis_sync_progress
            WHERE analysis_id = new.analysis_id AND platform = new.platform
                AND destination_hash = new.destination_hash AND content_hash = new.content_hash;
        END
    """)


def load_analysis_sync_link(
    analysis_id: str, platform: str, destination_hash: str, content_hash: str, db_path: Path,
) -> str | None:
    with _connect(db_path) as conn:
        row = conn.execute("""
            SELECT remote_url FROM analysis_sync_links
            WHERE analysis_id = ? AND platform = ? AND destination_hash = ? AND content_hash = ?
        """, (analysis_id, platform, destination_hash, content_hash)).fetchone()
    return row[0] if row else None


def save_analysis_sync_link(
    analysis_id: str, platform: str, destination_hash: str, content_hash: str, remote_url: str, db_path: Path,
) -> None:
    with _connect(db_path) as conn:
        cursor = conn.execute("""
            INSERT INTO analysis_sync_links (analysis_id, platform, destination_hash, content_hash, remote_url)
            SELECT id, ?, ?, ?, ? FROM analyses WHERE id = ?
        """, (platform, destination_hash, content_hash, remote_url, analysis_id))
        if not cursor.rowcount:
            raise AnalysisNotFound(analysis_id)


def _init_jobs(conn: sqlite3.Connection) -> None:
    """Create the durable, credential-free state store for analysis jobs."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS analysis_jobs (
            id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            message TEXT NOT NULL,
            step INTEGER,
            video_json TEXT,
            record_id TEXT,
            error TEXT,
            reused INTEGER DEFAULT 0,
            created_at REAL NOT NULL,
            completed_at REAL
        )
    """)
    job_cols = {
        row[1] for row in conn.execute("PRAGMA table_info(analysis_jobs)").fetchall()
    }
    for name, kind in _JOB_MIGRATIONS:
        if name not in job_cols:
            conn.execute(f"ALTER TABLE analysis_jobs ADD COLUMN {name} {kind}")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_analysis_jobs_completed_at"
        " ON analysis_jobs (completed_at)"
    )


def save_job(job: dict[str, Any], db_path: Path) -> None:
    with _connect(db_path) as conn:
        conn.execute("""
            INSERT INTO analysis_jobs (
                id, status, message, step, video_json, record_id, error,
                reused, created_at, completed_at, extract_only, label, error_code
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                extract_only=excluded.extract_only,
                label=excluded.label,
                error_code=excluded.error_code,
                status=excluded.status,
                message=excluded.message,
                step=excluded.step,
                video_json=excluded.video_json,
                record_id=excluded.record_id,
                error=excluded.error,
                reused=excluded.reused,
                completed_at=excluded.completed_at
        """, (
            job["id"],
            job["status"],
            job["message"],
            job.get("step"),
            json.dumps(job.get("video"), ensure_ascii=False) if job.get("video") else None,
            job.get("record_id"),
            job.get("error"),
            1 if job.get("reused") else 0,
            job["created_at"],
            job.get("completed_at"),
            int(bool(job.get("extract_only"))),
            job.get("label"),
            job.get("error_code"),
        ))


def load_job(job_id: str, db_path: Path) -> dict[str, Any] | None:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM analysis_jobs WHERE id = ?", (job_id,)).fetchone()
    return job_from_row(row) if row is not None else None


def job_from_row(row: sqlite3.Row) -> dict[str, Any]:
    keys = set(row.keys())
    return {
        "id": row["id"],
        "status": row["status"],
        "extract_only": bool(row["extract_only"]) if "extract_only" in keys else False,
        "label": row["label"] if "label" in keys else None,
        "error_code": row["error_code"] if "error_code" in keys else None,
        "message": row["message"],
        "step": row["step"],
        "video": _loads_json(row["video_json"], None),
        "record_id": row["record_id"],
        "error": row["error"],
        "reused": bool(row["reused"]) if "reused" in keys else False,
        "created_at": row["created_at"],
        "completed_at": row["completed_at"],
    }


def delete_expired_jobs(cutoff: float, db_path: Path) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            "DELETE FROM analysis_jobs WHERE completed_at IS NOT NULL AND completed_at < ?",
            (cutoff,),
        )


def mark_incomplete_jobs_interrupted(db_path: Path, now: float) -> None:
    """Tasks cannot safely resume without retaining client credentials.

    Keep the durable status and make the interrupted task explicitly retryable
    instead of presenting a stale in-progress job after a server restart.
    """
    try:
        with _connect(db_path) as conn:
            conn.execute("""
                UPDATE analysis_jobs
                SET status = 'done', message = '记录已保存，服务重启中断了收尾任务',
                    error = NULL, error_code = NULL, completed_at = ?
                WHERE status = 'running' AND record_id IN (SELECT id FROM analyses)
            """, (now,))
            conn.execute("""
                UPDATE analysis_jobs
                SET status = 'error', message = ?, error = ?, completed_at = ?,
                    error_code = 'interrupted'
                WHERE status IN ('queued', 'running', 'paused')
            """, ("服务已重启，任务已停止，请重试", "服务重启导致任务中断", now))
    except sqlite3.OperationalError:
        # The table is created by init_db. Gracefully skip recovery for an old
        # database (or an integration test that replaces init_db).
        return


# Columns mirrored into the FTS index (in column order). `summary` is included
# (raw JSON text) so summary keywords/overview are also searchable.
_FTS_COLUMNS = ("title", "owner", "description", "plain_text", "summary")


def _init_fts(conn: sqlite3.Connection) -> None:
    """Create the FTS5 search index, triggers, and backfill existing rows.

    Uses an external-content FTS5 table keyed by the implicit rowid of
    `analyses` (the `id` primary key is TEXT, so we rely on the integer
    rowid for the content linkage). All statements are guarded so that an
    environment lacking the FTS5 module degrades gracefully to LIKE search.
    """
    cols = ", ".join(_FTS_COLUMNS)
    existing = dict(conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE name GLOB 'analyses_fts*'"
    ))
    # A missing trigger means writes may have bypassed the index. COUNT(*) on
    # external-content FTS proxies the source table and cannot detect this.
    rebuild = not {"analyses_fts", "analyses_fts_ai", "analyses_fts_ad", "analyses_fts_au"}.issubset(existing)
    conn.execute("SAVEPOINT library_fts")
    try:
        conn.execute(
            f"""
            CREATE VIRTUAL TABLE IF NOT EXISTS analyses_fts USING fts5(
                {cols},
                content='analyses',
                content_rowid='rowid',
                tokenize='trigram'
            )
            """
        )
        new_cols = ", ".join(f"new.{c}" for c in _FTS_COLUMNS)
        old_cols = ", ".join(f"old.{c}" for c in _FTS_COLUMNS)
        if "analyses_fts_au" in existing and "UPDATE OF" not in existing["analyses_fts_au"].upper():
            conn.execute("DROP TRIGGER IF EXISTS analyses_fts_au")
        conn.execute(
            f"""
            CREATE TRIGGER IF NOT EXISTS analyses_fts_ai AFTER INSERT ON analyses BEGIN
                INSERT INTO analyses_fts(rowid, {cols}) VALUES (new.rowid, {new_cols});
            END
            """
        )
        conn.execute(
            f"""
            CREATE TRIGGER IF NOT EXISTS analyses_fts_ad AFTER DELETE ON analyses BEGIN
                INSERT INTO analyses_fts(analyses_fts, rowid, {cols})
                VALUES ('delete', old.rowid, {old_cols});
            END
            """
        )
        conn.execute(
            f"""
            CREATE TRIGGER IF NOT EXISTS analyses_fts_au AFTER UPDATE OF {cols} ON analyses BEGIN
                INSERT INTO analyses_fts(analyses_fts, rowid, {cols})
                VALUES ('delete', old.rowid, {old_cols});
                INSERT INTO analyses_fts(rowid, {cols}) VALUES (new.rowid, {new_cols});
            END
            """
        )
        if rebuild and conn.execute("SELECT 1 FROM analyses LIMIT 1").fetchone():
            conn.execute("INSERT INTO analyses_fts(analyses_fts) VALUES ('rebuild')")
    except sqlite3.OperationalError as exc:
        # Never discard a working index, or keep a new but empty one that would
        # hide old records. Propagate storage/locking errors to the outer transaction.
        if ("analyses_fts" in existing or not conn.in_transaction
                or getattr(exc, "sqlite_errorcode", 1) != 1):
            raise
        conn.execute("ROLLBACK TO library_fts")
        logger.warning("无法初始化全文索引，将使用 LIKE 搜索: %s", exc)
    conn.execute("RELEASE library_fts")


def _fts_match_query(q: str) -> str:
    """Turn arbitrary user input into a safe FTS5 MATCH string.

    The whole input is wrapped as a single quoted phrase so that spaces,
    punctuation, and FTS operators (e.g. `:`, `"`, `*`, `AND`) are treated
    literally and can never raise an fts5 syntax error. Embedded double
    quotes are escaped by doubling per the FTS5 string-literal rules.
    """
    return '"' + q.replace('"', '""') + '"'


def prepare_archive_dir(archive_dir: Path, legacy_archive_dir: Path) -> None:
    archive_dir.mkdir(parents=True, exist_ok=True)
    if not legacy_archive_dir.exists() or legacy_archive_dir.resolve() == archive_dir.resolve():
        return
    for item in legacy_archive_dir.iterdir():
        merge_legacy_archive_item(item, archive_dir / item.name)
    try:
        legacy_archive_dir.rmdir()
    except OSError:
        pass


def merge_legacy_archive_item(source: Path, target: Path) -> None:
    if source.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        for child in source.iterdir():
            merge_legacy_archive_item(child, target / child.name)
        try:
            source.rmdir()
        except OSError:
            pass
        return

    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))


def _compute_category(platform: str | None, content_type: str | None, source: str | None) -> str:
    key = platform or source or "unknown"
    platform_label = _platform_label_for(key)
    ct = (content_type or "video").lower()
    if ct == 'bookmark':
        return '待读链接'
    if (platform or "").lower() == "netease" and ct in ("video", "audio"):
        return "网易云音乐"
    if ct == "video":
        return f"{platform_label}视频"
    if ct == "audio":
        return f"{platform_label}音频"
    if ct == "note":
        return f"{platform_label}图文"
    if ct == "article":
        return f"{platform_label}文章"
    if ct == "answer":
        return f"{platform_label}回答"
    if ct == "post":
        return f"{platform_label}动态"
    if ct == "profile":
        return f"{platform_label}主页" if (platform_label and platform_label != "未知") else "个人主页"
    return f"{platform_label}内容"


def _backfill_categories(conn: sqlite3.Connection) -> None:
    # Compute in SQLite's update loop instead of collecting every legacy row in Python.
    conn.create_function(
        "library_category", 4,
        lambda platform, url, source, kind: _compute_category(
            platform or infer_platform(url, source), kind, source,
        ),
    )
    conn.execute("""
        UPDATE analyses SET category = library_category(platform, source_url, source, content_type)
        WHERE category IS NULL OR category = ''
    """)


def _bookmark_id(url: str) -> str:
    return 'bookmark:' + hashlib.sha256(url.encode()).hexdigest()


def save_bookmark(url: str, db_path: Path) -> dict[str, Any]:
    """Store only a link. No resolver, DNS lookup, cover, model or task."""
    parsed = urllib.parse.urlsplit(url)
    rid = _bookmark_id(url)
    with _connect(db_path, immediate=True) as conn:
        existing = conn.execute('SELECT id FROM analyses WHERE source_url=? ORDER BY created_at DESC LIMIT 1',
                                (url,)).fetchone()
        if existing:
            rid = existing[0]
        else:
            title = (parsed.hostname + parsed.path)[:180]
            conn.execute('''INSERT INTO analyses
                (id, title, owner, description, source_url, source, platform, content_type, category,
                 plain_text, timestamped_text, lines_json, summary)
                VALUES (?, ?, '', '', ?, 'bookmark', ?, 'bookmark', '待读链接', '', '', '[]', ?)''',
                         (rid, title, url, infer_platform(url) or parsed.hostname, json.dumps({'mode': 'bookmark'})))
        conn.execute('''INSERT INTO analysis_organization (analysis_id, favorite) VALUES (?, 1)
                        ON CONFLICT(analysis_id) DO UPDATE SET favorite=1''', (rid,))
        return {'record_id': rid, 'reused': bool(existing)}


def _promote_bookmark(conn, rid, url):
    if not url or not url.startswith(('http://', 'https://')):
        return
    marker = _bookmark_id(url)
    if marker == rid or not conn.execute(
        "SELECT 1 FROM analyses WHERE id=? AND source_url=? AND content_type='bookmark'", (marker, url)
    ).fetchone():
        return
    # If the destination already has its own organization, keep both instead
    # of silently losing either set of user tags or a folder assignment.
    if conn.execute('SELECT 1 FROM analysis_organization WHERE analysis_id=?', (rid,)).fetchone():
        return
    conn.execute('UPDATE analysis_organization SET analysis_id=? WHERE analysis_id=?', (rid, marker))
    conn.execute('DELETE FROM analyses WHERE id=?', (marker,))


def save_analysis(payload: dict[str, Any], db_path: Path, *, replace_raw_only: bool = False,
                  insert_only: bool = False, original_url: str | None = None) -> bool:
    """Save a record and report whether the insert or update was applied."""
    from web.summary_runtime import check_summary_cancelled

    check_summary_cancelled()
    video = payload["video"]
    transcript = payload["transcript"]
    summary = payload["summary"]
    archive = payload.get("archive")
    category_platform = video.get("platform") or infer_platform(video.get("source_url"), video.get("source"))

    with _connect(db_path) as conn:
        cursor = conn.execute("""
            INSERT INTO analyses (
                id, title, owner, owner_pic, description, pic, duration, source_url, embed_url, source,
                platform, external_id, media_url, images_json, plain_text, timestamped_text, lines_json,
                summary, archive_json, blocks_json, content_type, category, archive_generation
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title,
                owner=excluded.owner,
                owner_pic=excluded.owner_pic,
                description=excluded.description,
                pic=excluded.pic,
                duration=excluded.duration,
                source_url=excluded.source_url,
                embed_url=excluded.embed_url,
                source=excluded.source,
                platform=excluded.platform,
                external_id=excluded.external_id,
                media_url=excluded.media_url,
                images_json=excluded.images_json,
                plain_text=excluded.plain_text,
                timestamped_text=excluded.timestamped_text,
                lines_json=excluded.lines_json,
                summary=excluded.summary,
                archive_json=COALESCE(excluded.archive_json, analyses.archive_json),
                archive_generation=excluded.archive_generation,
                blocks_json=excluded.blocks_json,
                content_type=excluded.content_type,
                category=excluded.category,
                created_at=CURRENT_TIMESTAMP
            WHERE NOT ? AND (NOT ? OR CASE WHEN json_valid(analyses.summary)
                THEN json_extract(analyses.summary, '$.mode') = 'raw' ELSE 0 END)
        """, (
            video.get("id") or video.get("bvid"),
            video["title"],
            video["owner"],
            video.get("owner_pic"),
            video["description"],
            video.get("pic"),
            video.get("duration"),
            video["source_url"],
            video["embed_url"],
            video["source"],
            video.get("platform"),
            video.get("external_id"),
            video.get("media_url"),
            json.dumps(video.get("images") or [], ensure_ascii=False),
            transcript["plain_text"],
            transcript["timestamped_text"],
            json.dumps(transcript["lines"], ensure_ascii=False),
            json.dumps(summary, ensure_ascii=False),
            json.dumps(archive, ensure_ascii=False) if archive else None,
            json.dumps(transcript.get("blocks"), ensure_ascii=False) if transcript.get("blocks") else None,
            video.get("content_type"),
            _compute_category(category_platform, video.get("content_type"), video.get("source")),
            payload.get("_archive_generation"),
            insert_only, replace_raw_only,
        ))
        if cursor.rowcount and video.get('content_type') != 'bookmark':
            rid = video.get('id') or video.get('bvid')
            _promote_bookmark(conn, rid, video['source_url'])
            if original_url and original_url != video['source_url']:
                _promote_bookmark(conn, rid, original_url)
        # The thread can outlive its cancelled waiter while waiting for a write
        # lock. Roll back this transaction (including history) before commit.
        check_summary_cancelled()
        return cursor.rowcount > 0


def archive_is_current(entry_id: str, generation: str, db_path: Path) -> bool:
    with _connect(db_path) as conn:
        return conn.execute(
            "SELECT 1 FROM analyses WHERE id=? AND archive_generation=?", (entry_id, generation)
        ).fetchone() is not None


def update_archive(
    entry_id: str, archive_data: dict[str, Any], db_path: Path, *,
    generation: str | None = None, publish: Callable[[], None] | None = None,
) -> None:
    # The worker prepares files without a DB lock. Only publish under the same
    # write reservation as the metadata update, never after delete/re-import.
    with _connect(db_path, immediate=True) as conn:
        row = conn.execute(
            "SELECT blocks_json, images_json, archive_json, archive_generation FROM analyses WHERE id = ?",
            (entry_id,),
        ).fetchone()
        if not row or (generation is not None and row[3] != generation):
            return
        if publish is not None:
            publish()

        previous = _loads_json(row[2], None)
        if isinstance(previous, dict):
            # A media-only refresh must not drop images, covers or sidecars.
            files = archive_data.get('files')
            if files and generation and generation.startswith(media_archive.PENDING):
                kinds = {f['type'] for f in files}
                archive_data['files'] = files + [f for f in previous.get('files') or []
                                                 if isinstance(f, dict) and f.get('type') not in kinds]
            archive_data = {**archive_data, **{
                key: previous[key] for key in ("files", "images", "cover", "image_map")
                if previous.get(key) and not archive_data.get(key)
            }}
        conn.execute(
            "UPDATE analyses SET archive_json = ?, "
            "archive_generation = CASE WHEN archive_generation = ? THEN NULL ELSE archive_generation END WHERE id = ?",
            (json.dumps(archive_data, ensure_ascii=False), generation, entry_id),
        )
        image_map = archive_data.get("image_map") or {}
        if not image_map:
            return

        # Rewrite blocks_json image srcs to local paths
        blocks_json = row[0]
        if blocks_json:
            blocks = json.loads(blocks_json)
            changed = False
            for block in blocks:
                if block.get("type") == "image" and block.get("src") in image_map:
                    block["src"] = image_map[block["src"]]
                    changed = True
            if changed:
                conn.execute(
                    "UPDATE analyses SET blocks_json = ? WHERE id = ?",
                    (json.dumps(blocks, ensure_ascii=False), entry_id),
                )

        # Rewrite images_json URLs to local paths
        images_json = row[1]
        if images_json:
            images = json.loads(images_json)
            replaced = [image_map.get(u, u) for u in images]
            if replaced != images:
                conn.execute(
                    "UPDATE analyses SET images_json = ? WHERE id = ?",
                    (json.dumps(replaced, ensure_ascii=False), entry_id),
                )


def existing_analysis_ids(ids: list[str], db_path: Path) -> set[str]:
    """Which of these candidate primary keys already have a saved record.
    Used to flag playlist/collection entries that were already imported, so
    the picker UI can default them to unchecked instead of re-summarizing
    (and re-spending LLM tokens on) content that's already in the library."""
    return set(existing_analysis_records(ids, db_path))


def existing_analysis_records(ids: list[str], db_path: Path) -> dict[str, str]:
    """Like existing_analysis_ids, but maps each found id to its record's
    platform. Callers probing legacy bare-external_id rows need the platform
    to avoid cross-platform false positives (the very collision the
    namespaced entry_id scheme was introduced to fix)."""
    if not ids:
        return {}
    # SQLite caps bound parameters per statement at 999 by default; a large
    # collection/playlist import can exceed that in one IN (...) clause.
    chunk_size = 999
    existing: dict[str, str] = {}
    with _connect(db_path) as conn:
        for start in range(0, len(ids), chunk_size):
            chunk = ids[start : start + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT id, platform FROM analyses WHERE id IN ({placeholders})", chunk
            ).fetchall()
            for row in rows:
                existing[row[0]] = row[1] or ""
    return existing


_REUSABLE_FIELDS = ("id", "title", "owner", "platform", "source", "duration")


def _is_reusable_summary(raw_summary: str | None, *, allow_raw: bool = False) -> bool:
    if raw_summary is None or not raw_summary.strip():
        return True
    parsed = _loads_json(raw_summary, None)
    if not isinstance(parsed, dict):
        return False
    if "raw" in parsed:
        return False
    if parsed.get("mode") == "raw":
        return allow_raw
    # Older CLI imports may have only a title or no summary fields at all.
    normalized = normalize_summary(parsed)
    if not any(k in normalized for k in ("overview", "error", "status", "mode", "key_points", "chapter_outline")):
        return True
    return is_valid_summary(normalized)


def find_reusable_analysis(
    url: str, db_path: Path, *, allow_raw: bool = False
) -> dict[str, Any] | None:
    """Return the saved record matching ``url`` (exact or trailing-slash variant),
    skipping failed fallback summaries (and raw extractions unless ``allow_raw=True``)."""
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        return None
    candidates = [url]
    parsed = urllib.parse.urlparse(url)
    if not parsed.query and not parsed.fragment:
        base = url.rstrip("/")
        for variant in (base, f"{base}/"):
            if variant and variant not in candidates:
                candidates.append(variant)
    placeholders = ",".join("?" for _ in candidates)
    # A merge inserts historical rows last. Compare their actual timestamps
    # (including ISO offsets) before using rowid to break equal-time ties.
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"SELECT id, title, owner, platform, source, duration, summary FROM analyses"
            f" WHERE source_url IN ({placeholders}) ORDER BY julianday(created_at) DESC, rowid DESC",
            candidates,
        ).fetchall()
    for row in rows:
        if _is_reusable_summary(row["summary"], allow_raw=allow_raw):
            return {k: row[k] for k in _REUSABLE_FIELDS}
    return None


def find_existing_record_by_url(url: str, db_path: Path) -> dict[str, Any] | None:
    """Return any valid saved record matching ``url`` (including ``mode == "raw"``)."""
    return find_reusable_analysis(url, db_path, allow_raw=True)


def find_reusable_local_analysis(entry_id: str, db_path: Path) -> dict[str, Any] | None:
    """Return the saved analysis record for a local file by its entry ID or hash, or None."""
    entry_id = str(entry_id).strip()
    if not entry_id:
        return None
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, title, owner, platform, source, duration, summary FROM analyses WHERE id = ? ORDER BY rowid DESC",
            (entry_id,),
        ).fetchall()
        if not rows and entry_id.startswith("local_"):
            hex_part = entry_id[6:]
            if len(hex_part) == 64:
                prefix_id = f"local_{hex_part[:16]}"
                rows = conn.execute(
                    "SELECT id, title, owner, platform, source, duration, summary FROM analyses WHERE id = ? ORDER BY rowid DESC",
                    (prefix_id,),
                ).fetchall()
            elif len(hex_part) == 16:
                rows = conn.execute(
                    "SELECT id, title, owner, platform, source, duration, summary FROM analyses WHERE id LIKE ? ESCAPE '\\' ORDER BY rowid DESC",
                    (f"local\\_{_escape_like(hex_part)}%",),
                ).fetchall()
    for row in rows:
        if _is_reusable_summary(row["summary"]):
            return {k: row[k] for k in _REUSABLE_FIELDS}
    return None


def load_analysis_record(id: str, db_path: Path) -> dict[str, Any]:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM analyses WHERE id = ?", (id,)).fetchone()
        if not row:
            raise AnalysisNotFound(id)
        return dict(row)


def load_analysis_archive(entry_id: str, db_path: Path) -> dict[str, Any]:
    if not db_path.is_file():
        return {}
    with _connect(db_path) as conn:
        try:
            row = conn.execute("SELECT archive_json FROM analyses WHERE id = ?", (entry_id,)).fetchone()
        except sqlite3.OperationalError as exc:
            if str(exc) in {"no such table: analyses", "no such column: archive_json"}:
                return {}
            raise
    archive = _loads_json(row[0], None) if row else None
    return archive if isinstance(archive, dict) else {}


def load_analysis_summary(entry_id: str, db_path: Path) -> dict[str, Any]:
    with _connect(db_path) as conn:
        row = conn.execute("SELECT summary FROM analyses WHERE id = ?", (entry_id,)).fetchone()
        if not row:
            raise AnalysisNotFound(entry_id)
        return normalize_summary(_loads_json(row[0], {}))


def update_analysis_summary(id: str, summary: dict[str, Any], db_path: Path) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE analyses SET summary = ? WHERE id = ?",
            (json.dumps(summary, ensure_ascii=False), id),
        )


def update_analysis_pic(id: str, pic: str, db_path: Path) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE analyses SET pic = ? WHERE id = ?",
            (pic, id),
        )


def list_analyses(
    db_path: Path,
    q: str = "",
    source: str = "",
    date_range: str = "",
    category: str = "",
    limit: int = 24,
    offset: int = 0,
    archive_dir: Path | None = None,
    sort_order: str = "",
    favorite: bool | None = None,
    folder: str = "",
    tag: str = "",
) -> dict[str, Any]:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")  # COUNT and page must see the same library snapshot.
        q = (q or "").strip()
        if len(q) >= 3:
            result = _list_analyses_fts(
                conn, q, source, date_range, category, limit, offset,
                archive_dir, sort_order, favorite, folder, tag,
            )
            if result is not None:
                return result
        total, rows = fetch_page(
            conn, q, source, date_range, category, limit, offset, sort_order,
            fts=False, favorite=favorite, folder=folder, tag=tag,
        )
        return {"total": total, "items": [_row_to_item(r, archive_dir) for r in rows]}


def _source_filter(alias: str, source: str) -> tuple[str, list[Any]]:
    """Build the `source`/`platform` filter clause and its params.

    `alias` is the SQL table/alias the columns are qualified against so the
    same logic works whether selecting from `analyses` directly or joined
    against the FTS table.
    """
    if not source:
        return "", []
    source_lower = source.lower()
    platform_map = {platform: domains for platform, domains in PLATFORM_DOMAINS}
    if source_lower in platform_map:
        domains = platform_map[source_lower]
        domain_clauses: list[str] = []
        params: list[Any] = [source_lower]
        for domain in domains:
            escaped = _escape_like(domain)
            if source_lower in ("twitter", "telegram"):
                domain_clauses.append(
                    f"{alias}.source_url LIKE ? ESCAPE '\\'"
                    f" OR {alias}.source_url LIKE ? ESCAPE '\\'"
                    f" OR {alias}.source_url LIKE ? ESCAPE '\\'"
                )
                params.extend([f"%://{escaped}/%", f"%://%.{escaped}/%", f"%://{escaped}"])
            else:
                domain_clauses.append(f"{alias}.source_url LIKE ? ESCAPE '\\'")
                params.append(f"%{escaped}%")
        like_clauses = " OR ".join(domain_clauses)
        return f"({alias}.platform = ? OR {like_clauses})", params
    if source_lower == "asr":
        return f"{alias}.source = 'asr'", []
    return f"({alias}.platform = ? OR {alias}.source = ?)", [source, source]


def _category_filter(alias: str, category: str) -> tuple[str, list[Any]]:
    if not category:
        return "", []
    return f"{alias}.category = ?", [category]


def _date_range_filter(alias: str, date_range: str) -> str:
    mapping = {
        "today": "date('now')",
        "3days": "date('now', '-3 days')",
        "7days": "date('now', '-7 days')",
        "30days": "date('now', '-30 days')",
    }
    expr = mapping.get(date_range)
    if not expr:
        return ""
    return f"{alias}.created_at >= {expr}"


def _cover_fallback(archive: dict[str, Any] | None) -> str | None:
    """Pick a fallback cover image from archive_json when `pic` is empty.

    Old records can have `pic`/`images_json` blank while the local archive
    still holds images. Prefer an explicit `cover` field (written by newer
    archivers), then fall back to the first entry of `images`.
    """
    if not archive:
        return None
    if not isinstance(archive, dict):
        return None
    cover = archive.get("cover")
    if cover:
        return cover
    images = archive.get("images")
    if images:
        return images[0]
    return None


_ARCHIVE_URL_PREFIX = "/static/archives/"


def _pic_file_missing(pic: str | None, archive_dir: Path | None) -> bool:
    """True when `pic` is a local archive URL whose file no longer exists.

    Records can reference an archived cover that isn't on disk (the archive
    dir moved, files were cleaned up, or the DB was imported from another
    machine). Serving it makes the browser 404, so callers fall back to a
    remote image or leave the field empty for the UI placeholder.
    """
    if not pic or not archive_dir or not pic.startswith(_ARCHIVE_URL_PREFIX):
        return False
    relative = pic[len(_ARCHIVE_URL_PREFIX):]
    if not relative or relative.startswith("/") or ".." in relative:
        return False
    return not (archive_dir / relative).exists()


def _first_usable_image(
    candidates: list[str | None] | None, archive_dir: Path | None
) -> str | None:
    """First candidate that is remote or whose local file actually exists."""
    for url in candidates or []:
        if not url:
            continue
        if not _pic_file_missing(url, archive_dir):
            return url
    return None


def _row_to_item(r: sqlite3.Row, archive_dir: Path | None = None) -> dict[str, Any]:
    summary_data = normalize_summary(_loads_json(r["summary"], {}))
    images_data = _loads_json(r["images_json"], [])
    if not isinstance(images_data, list):
        images_data = []
    platform = r["platform"] or infer_platform(r["source_url"], r["source"])
    pic = r["pic"]
    if _pic_file_missing(pic, archive_dir):
        # 本地封面文件缺失：回退到远程图 / 归档封面，避免浏览器 404。
        archive_data = _loads_json(r["archive_json"], None)
        pic = _first_usable_image(
            [*images_data, _cover_fallback(archive_data)], archive_dir
        )
    elif not pic:
        archive_data = _loads_json(r["archive_json"], None)
        pic = _cover_fallback(archive_data)
    return {
        "id": r["id"],
        "favorite": bool(r["favorite"]),
        "pinned": bool(r["pinned"]),
        "folder": r["folder"] or "",
        "tags": _loads_json(r["tags_json"], []),
        "snippet": r["snippet"] if "snippet" in r.keys() else "",
        "title": r["title"],
        "owner": r["owner"],
        "owner_pic": r["owner_pic"],
        "description": r["description"],
        "pic": pic,
        "duration": r["duration"],
        "source_url": r["source_url"],
        "embed_url": r["embed_url"],
        "source": r["source"],
        "platform": platform,
        "media_url": r["media_url"],
        "images": images_data,
        "content_type": r["content_type"] or "video",
        "created_at": r["created_at"],
        "keywords": summary_data.get("keywords") or [],
        "overview": (summary_data.get("overview") or "").strip(),
        "category": (r["category"] if "category" in r.keys() else None) or _compute_category(platform, r["content_type"], r["source"]),
    }


def _list_analyses_fts(
    conn: sqlite3.Connection,
    q: str,
    source: str,
    date_range: str,
    category: str,
    limit: int,
    offset: int,
    archive_dir: Path | None = None,
    sort_order: str = "",
    favorite: bool | None = None,
    folder: str = "",
    tag: str = "",
) -> dict[str, Any] | None:
    """Relevance-ranked search via FTS5 + bm25().

    Returns the same `{"total", "items"}` shape as the LIKE path, ordered by
    bm25 relevance (best first). Returns ``None`` to signal the caller should
    fall back to the LIKE path (e.g. the FTS table/module is unavailable or the
    MATCH query raised an fts5 error despite quoting).
    """
    try:
        total, rows = fetch_page(
            conn, q, source, date_range, category, limit, offset, sort_order,
            fts=True, favorite=favorite, folder=folder, tag=tag,
        )
    except sqlite3.OperationalError:
        return None

    return {"total": total, "items": [_row_to_item(r, archive_dir) for r in rows]}


def delete_analyses(ids: list[str], db_path: Path, archive_dir: Path) -> dict[str, Any]:
    if not ids:
        return {"status": "ok", "deleted": 0}

    total_deleted = 0
    chunk_size = 500
    deleted_ids: list[str] = []
    with _connect(db_path) as conn:
        for i in range(0, len(ids), chunk_size):
            chunk = ids[i : i + chunk_size]
            placeholders = ",".join(["?"] * len(chunk))
            cursor = conn.execute(
                f"DELETE FROM analyses WHERE id IN ({placeholders}) RETURNING id",
                chunk,
            )
            removed = [row[0] for row in cursor.fetchall()]
            total_deleted += len(removed)
            deleted_ids.extend(removed)

    # Delete archive files only after the DB transaction has committed.
    for entry_id in deleted_ids:
        delete_archive(entry_id, archive_dir)

    return {"status": "ok", "deleted": total_deleted}


def clear_all_analyses(db_path: Path, archive_dir: Path) -> dict[str, Any]:
    with _connect(db_path) as conn:
        cursor = conn.execute("DELETE FROM analyses")
        deleted = cursor.rowcount

    # Delete archive files only after the DB transaction has committed.
    if archive_dir.exists():
        for item in archive_dir.iterdir():
            if item.is_dir():
                try:
                    shutil.rmtree(item)
                except Exception:
                    logger.exception("Failed to clear archive %s", item)

    return {"status": "ok", "deleted": deleted}


def delete_analysis(id: str, db_path: Path, archive_dir: Path | None = None) -> None:
    with _connect(db_path) as conn:
        cursor = conn.execute("DELETE FROM analyses WHERE id = ?", (id,))
        if cursor.rowcount == 0:
            raise AnalysisNotFound(id)

    # Stay consistent with delete_analyses (batch): drop the archived
    # media after the DB transaction has committed, or every one-off
    # delete leaks the archive dir on disk.
    if archive_dir is not None:
        delete_archive(id, archive_dir)


def load_analysis_detail(id: str, db_path: Path, archive_dir: Path | None = None) -> dict[str, Any]:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM analyses WHERE id = ?", (id,)).fetchone()
        if not row:
            raise AnalysisNotFound(id)

        summary_data = normalize_summary(_loads_json(row["summary"], {}))
        lines_data = _loads_json(row["lines_json"], [])
        if not isinstance(lines_data, list):
            lines_data = []
        archive_data = _loads_json(row["archive_json"], None)
        blocks_data = _loads_json(row["blocks_json"], [])
        if not isinstance(blocks_data, list):
            blocks_data = []
        images_data = _loads_json(row["images_json"], [])
        if not isinstance(images_data, list):
            images_data = []
        block_images = [
            b["src"]
            for b in blocks_data
            if isinstance(b, dict) and b.get("type") == "image" and b.get("src")
        ]
        images_data = list(dict.fromkeys([*images_data, *block_images]))
        platform = row["platform"] or infer_platform(row["source_url"], row["source"])
        pic = row["pic"]
        if _pic_file_missing(pic, archive_dir):
            pic = _first_usable_image(
                [*images_data, _cover_fallback(archive_data)], archive_dir
            )
        elif not pic:
            pic = _cover_fallback(archive_data)

        return {
            "video": {
                "id": row["id"],
                "title": row["title"],
                "bvid": row["id"],
                "aid": None,
                "cid": 0,
                "owner": row["owner"],
                "owner_pic": row["owner_pic"],
                "description": row["description"],
                "pic": pic,
                "duration": row["duration"],
                "source_url": row["source_url"],
                "embed_url": row["embed_url"],
                "source": row["source"],
                "platform": platform,
                "external_id": row["external_id"],
                "media_url": row["media_url"],
                "content_type": row["content_type"],
                "category": row["category"] or _compute_category(platform, row["content_type"], row["source"]),
                "created_at": row["created_at"],
                "images": images_data,
                "sync_status": row["sync_status"],
                "sync_error": row["sync_error"],
                "sync_platforms": row["sync_platforms"],
            },
            "transcript": {
                "plain_text": row["plain_text"],
                "timestamped_text": row["timestamped_text"],
                "revision": citation_location.revision(row['plain_text'], row['lines_json']),
                "lines": lines_data,
                "line_count": len(lines_data) if lines_data else len((row["plain_text"] or "").splitlines()),
                "blocks": blocks_data,
            },
            "summary": summary_data,
            "archive": archive_data,
            "media_archive": media_archive.status(row, archive_dir) if archive_dir else None,
        }


def update_analysis_transcript(
    analysis_id: str,
    plain_text: str,
    timestamped_text: str,
    lines: list[dict],
    db_path: Path
) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            """
            UPDATE analyses
            SET plain_text = ?, timestamped_text = ?, lines_json = ?
            WHERE id = ?
            """,
            (plain_text, timestamped_text, json.dumps(lines, ensure_ascii=False), analysis_id),
        )


def update_analysis_blocks_and_transcript(
    analysis_id: str,
    plain_text: str,
    timestamped_text: str,
    lines: list[dict],
    blocks: list[dict] | None,
    db_path: Path,
) -> None:
    """Atomically update transcript text/lines and content blocks for a record."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            UPDATE analyses
            SET plain_text = ?, timestamped_text = ?, lines_json = ?, blocks_json = ?
            WHERE id = ?
            """,
            (
                plain_text,
                timestamped_text,
                json.dumps(lines, ensure_ascii=False),
                json.dumps(blocks, ensure_ascii=False) if blocks is not None else None,
                analysis_id,
            ),
        )





def update_analysis_sync_status(
    analysis_id: str,
    status: str,
    error: str | None,
    platforms: str | None,
    db_path: Path
) -> bool:
    # Never let a remote response mark a locally edited version as synced.
    with _connect(db_path) as conn:
        cursor = conn.execute(
            """
            UPDATE analyses
            SET sync_status = ?, sync_error = ?, sync_platforms = ?
            WHERE id = ? AND (? NOT IN ('success', 'failed') OR sync_status = 'syncing')
            """,
            (status, error, platforms, analysis_id, status),
        )
        return bool(cursor.rowcount)


def delete_archive(entry_id: str, archive_dir: Path) -> None:
    # The legacy name is ambiguous even when the deleted row references it.
    path = archive_dir / safe_archive_id(entry_id)
    if path.is_dir():
        try:
            shutil.rmtree(path)
        except Exception:
            logger.exception("Failed to delete archive %s", path)


def _loads_json(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return default
