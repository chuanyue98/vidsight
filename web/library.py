from __future__ import annotations

import contextlib
import json
import logging
import re
import sqlite3
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any


class AnalysisNotFound(LookupError):
    pass


logger = logging.getLogger(__name__)


PLATFORM_DOMAINS = [
    ("bilibili", ["bilibili.com", "b23.tv"]),
    ("douyin", ["douyin.com"]),
    ("xiaohongshu", ["xiaohongshu.com", "xhslink.com"]),
    ("twitter", ["twitter.com", "x.com"]),
    ("zhihu", ["zhihu.com"]),
    ("weixin", ["weixin.qq.com"]),
]


@contextlib.contextmanager
def _connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    # A plain `with sqlite3.connect(...)` commits/rolls back but never closes the
    # connection, leaking file descriptors. Wrap it so the inner `with conn`
    # keeps the transaction semantics while `finally` guarantees a close.
    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        with conn:
            yield conn
    finally:
        conn.close()


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def init_db(db_path: Path) -> None:
    with _connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS analyses (
                id TEXT PRIMARY KEY,
                title TEXT,
                owner TEXT,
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
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        for column in (
            "archive_json TEXT",
            "blocks_json TEXT",
            "content_type TEXT",
            "platform TEXT",
            "media_url TEXT",
            "images_json TEXT",
        ):
            try:
                conn.execute(f"ALTER TABLE analyses ADD COLUMN {column}")
            except sqlite3.OperationalError:
                pass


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


def infer_platform(source_url: str | None, stored_source: str | None = None) -> str:
    url = (source_url or "").lower()
    for platform, domains in PLATFORM_DOMAINS:
        if any(domain in url for domain in domains):
            return platform
    if stored_source == "asr":
        return "local"
    return stored_source or "unknown"


def save_analysis(payload: dict[str, Any], db_path: Path) -> None:
    video = payload["video"]
    transcript = payload["transcript"]
    summary = payload["summary"]
    archive = payload.get("archive")

    with _connect(db_path) as conn:
        conn.execute("""
            INSERT INTO analyses (
                id, title, owner, description, pic, duration, source_url, embed_url, source,
                platform, media_url, images_json, plain_text, timestamped_text, lines_json,
                summary, archive_json, blocks_json, content_type
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title,
                owner=excluded.owner,
                description=excluded.description,
                pic=excluded.pic,
                duration=excluded.duration,
                source_url=excluded.source_url,
                embed_url=excluded.embed_url,
                source=excluded.source,
                platform=excluded.platform,
                media_url=excluded.media_url,
                images_json=excluded.images_json,
                plain_text=excluded.plain_text,
                timestamped_text=excluded.timestamped_text,
                lines_json=excluded.lines_json,
                summary=excluded.summary,
                archive_json=COALESCE(excluded.archive_json, analyses.archive_json),
                blocks_json=excluded.blocks_json,
                content_type=excluded.content_type,
                created_at=CURRENT_TIMESTAMP
        """, (
            video.get("id") or video.get("bvid"),
            video["title"],
            video["owner"],
            video["description"],
            video.get("pic"),
            video.get("duration"),
            video["source_url"],
            video["embed_url"],
            video["source"],
            video.get("platform"),
            video.get("media_url"),
            json.dumps(video.get("images") or [], ensure_ascii=False),
            transcript["plain_text"],
            transcript["timestamped_text"],
            json.dumps(transcript["lines"], ensure_ascii=False),
            json.dumps(summary, ensure_ascii=False),
            json.dumps(archive, ensure_ascii=False) if archive else None,
            json.dumps(transcript.get("blocks"), ensure_ascii=False) if transcript.get("blocks") else None,
            video.get("content_type"),
        ))


def update_archive(entry_id: str, archive_data: dict[str, Any], db_path: Path) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE analyses SET archive_json = ? WHERE id = ?",
            (json.dumps(archive_data, ensure_ascii=False), entry_id),
        )
        image_map = archive_data.get("image_map") or {}
        if not image_map:
            return

        row = conn.execute("SELECT blocks_json FROM analyses WHERE id = ?", (entry_id,)).fetchone()
        if not row or not row[0]:
            return

        blocks = json.loads(row[0])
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


def load_analysis_record(id: str, db_path: Path) -> dict[str, Any]:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM analyses WHERE id = ?", (id,)).fetchone()
        if not row:
            raise AnalysisNotFound(id)
        return dict(row)


def update_analysis_summary(id: str, summary: dict[str, Any], db_path: Path) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE analyses SET summary = ? WHERE id = ?",
            (json.dumps(summary, ensure_ascii=False), id),
        )


def list_analyses(
    db_path: Path,
    q: str = "",
    source: str = "",
    date_range: str = "",
    limit: int = 24,
    offset: int = 0,
) -> dict[str, Any]:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        query = """
            SELECT id, title, owner, description, pic, duration, source_url, embed_url,
                   source, platform, media_url, images_json, summary, content_type, created_at
            FROM analyses
        """
        conditions = []
        params: list[Any] = []

        if q:
            conditions.append(
                "(title LIKE ? ESCAPE '\\' OR owner LIKE ? ESCAPE '\\' "
                "OR description LIKE ? ESCAPE '\\' OR plain_text LIKE ? ESCAPE '\\')"
            )
            like_q = f"%{_escape_like(q)}%"
            params.extend([like_q, like_q, like_q, like_q])

        if source:
            source_lower = source.lower()
            platform_map = {platform: domains for platform, domains in PLATFORM_DOMAINS}
            if source_lower in platform_map:
                domains = platform_map[source_lower]
                like_clauses = " OR ".join("source_url LIKE ?" for _ in domains)
                conditions.append(f"(platform = ? OR {like_clauses})")
                params.append(source_lower)
                params.extend([f"%{domain}%" for domain in domains])
            elif source_lower == "asr":
                conditions.append("source = 'asr'")
            else:
                conditions.append("(platform = ? OR source = ?)")
                params.extend([source, source])

        if date_range:
            if date_range == "today":
                conditions.append("created_at >= date('now')")
            elif date_range == "3days":
                conditions.append("created_at >= date('now', '-3 days')")
            elif date_range == "7days":
                conditions.append("created_at >= date('now', '-7 days')")
            elif date_range == "30days":
                conditions.append("created_at >= date('now', '-30 days')")

        if conditions:
            query += " WHERE " + " AND ".join(conditions)

        total = conn.execute(f"SELECT COUNT(*) FROM ({query})", params).fetchone()[0]
        query += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = conn.execute(query, params).fetchall()
        results = []
        for r in rows:
            summary_data = _loads_json(r["summary"], {})
            images_data = _loads_json(r["images_json"], [])
            platform = r["platform"] or infer_platform(r["source_url"], r["source"])
            results.append({
                "id": r["id"],
                "title": r["title"],
                "owner": r["owner"],
                "description": r["description"],
                "pic": r["pic"],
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
            })

        return {"total": total, "items": results}


def delete_analyses(ids: list[str], db_path: Path, archive_dir: Path) -> dict[str, Any]:
    if not ids:
        return {"status": "ok", "deleted": 0}

    total_deleted = 0
    chunk_size = 500
    with _connect(db_path) as conn:
        for i in range(0, len(ids), chunk_size):
            chunk = ids[i : i + chunk_size]
            placeholders = ",".join(["?"] * len(chunk))
            for entry_id in chunk:
                delete_archive(entry_id, archive_dir)
            cursor = conn.execute(f"DELETE FROM analyses WHERE id IN ({placeholders})", chunk)
            total_deleted += cursor.rowcount

    return {"status": "ok", "deleted": total_deleted}


def clear_all_analyses(db_path: Path, archive_dir: Path) -> dict[str, Any]:
    if archive_dir.exists():
        for item in archive_dir.iterdir():
            if item.is_dir():
                try:
                    shutil.rmtree(item)
                except Exception as e:
                    logger.exception("Failed to clear archive %s", item)

    with _connect(db_path) as conn:
        cursor = conn.execute("DELETE FROM analyses")
        return {"status": "ok", "deleted": cursor.rowcount}


def delete_analysis(id: str, db_path: Path) -> None:
    with _connect(db_path) as conn:
        cursor = conn.execute("DELETE FROM analyses WHERE id = ?", (id,))
        if cursor.rowcount == 0:
            raise AnalysisNotFound(id)


def load_analysis_detail(id: str, db_path: Path) -> dict[str, Any]:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM analyses WHERE id = ?", (id,)).fetchone()
        if not row:
            raise AnalysisNotFound(id)

        summary_data = _loads_json(row["summary"], {})
        lines_data = _loads_json(row["lines_json"], [])
        archive_data = _loads_json(row["archive_json"], None)
        blocks_data = _loads_json(row["blocks_json"], [])
        images_data = _loads_json(row["images_json"], [])
        block_images = [b["src"] for b in blocks_data if b.get("type") == "image" and b.get("src")]
        images_data = list(dict.fromkeys([*(images_data or []), *block_images]))
        platform = row["platform"] or infer_platform(row["source_url"], row["source"])

        return {
            "video": {
                "id": row["id"],
                "title": row["title"],
                "bvid": row["id"],
                "aid": None,
                "cid": 0,
                "owner": row["owner"],
                "description": row["description"],
                "pic": row["pic"],
                "duration": row["duration"],
                "source_url": row["source_url"],
                "embed_url": row["embed_url"],
                "source": row["source"],
                "platform": platform,
                "media_url": row["media_url"],
                "content_type": row["content_type"],
                "images": images_data,
            },
            "transcript": {
                "plain_text": row["plain_text"],
                "timestamped_text": row["timestamped_text"],
                "lines": lines_data,
                "line_count": len(row["plain_text"].splitlines()) if row["plain_text"] else 0,
                "blocks": blocks_data,
            },
            "summary": summary_data,
            "archive": archive_data,
        }


def delete_archive(entry_id: str, archive_dir: Path) -> None:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(entry_id))
    if not safe_id:
        return
    path = archive_dir / safe_id
    if path.exists() and path.is_dir():
        try:
            shutil.rmtree(path)
        except Exception as e:
            logger.exception("Failed to delete archive %s", path)


def _loads_json(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except Exception:
        return default
