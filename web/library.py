from __future__ import annotations

import contextlib
import json
import logging
import shutil
import sqlite3
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from core.archive import safe_archive_id
from core.net import url_has_domain


class AnalysisNotFound(LookupError):
    pass


logger = logging.getLogger(__name__)


PLATFORM_DOMAINS = [
    ("bilibili", ["bilibili.com", "b23.tv"]),
    ("youtube", ["youtube.com", "youtu.be"]),
    ("douyin", ["douyin.com", "iesdouyin.com"]),
    ("xiaohongshu", ["xiaohongshu.com", "xhslink.com", "xhslink.cn"]),
    ("twitter", ["twitter.com", "x.com", "vxtwitter.com", "fixupx.com", "fxtwitter.com"]),
    ("zhihu", ["zhihu.com"]),
    ("weixin", ["weixin.qq.com"]),
    ("netease", ["music.163.com", "163cn.tv"]),
    ("weibo", ["weibo.com", "weibo.cn"]),
    ("xiaoyuzhou", ["xiaoyuzhoufm.com"]),
    ("kuaishou", ["kuaishou.com"]),
    ("sspai", ["sspai.com"]),
    ("juejin", ["juejin.cn"]),
    ("csdn", ["csdn.net"]),
    ("cnblogs", ["cnblogs.com"]),
    ("oschina", ["oschina.net"]),
    ("segmentfault", ["segmentfault.com"]),
    ("infoq", ["infoq.cn"]),
    ("36kr", ["36kr.com"]),
    ("huxiu", ["huxiu.com"]),
    ("thepaper", ["thepaper.cn"]),
    ("toutiao", ["toutiao.com"]),
    ("v2ex", ["v2ex.com"]),
    ("douban", ["douban.com"]),
    ("tieba", ["tieba.baidu.com"]),
    ("hupu", ["hupu.com"]),
    ("acfun", ["acfun.cn"]),
    ("ximalaya", ["ximalaya.com"]),
    ("ixigua", ["ixigua.com"]),
    ("reddit", ["reddit.com", "redd.it", "v.redd.it", "i.redd.it"]),
    ("github", ["github.com", "gist.github.com"]),
    ("hackernews", ["news.ycombinator.com"]),
    ("bluesky", ["bsky.app"]),
    ("mastodon", [
        "mastodon.social",
        "mstdn.social",
        "fosstodon.org",
        "hachyderm.io",
        "mas.to",
        "techhub.social",
        "infosec.exchange",
        "chaos.social",
        "fediscience.org",
        "pawoo.net",
        "bgme.me",
        "cmx.im",
        "mastodon.online",
        "mastodon.world",
        "mastodon.cloud",
        "universeodon.com",
        "social.coop",
        "c.im",
        "kolektiva.social",
        "defcon.social",
        "journa.host",
    ]),
    ("threads", ["threads.net", "threads.com"]),
    ("instagram", ["instagram.com", "instagr.am"]),
    ("tiktok", ["tiktok.com"]),
    ("vimeo", ["vimeo.com"]),
    ("twitch", ["twitch.tv"]),
    ("dailymotion", ["dailymotion.com", "dai.ly"]),
    ("ted", ["ted.com"]),
    ("soundcloud", ["soundcloud.com"]),
    ("bandcamp", ["bandcamp.com"]),
    ("apple_podcasts", ["podcasts.apple.com"]),
    ("substack", ["substack.com"]),
    ("medium", [
        "medium.com",
        "towardsdatascience.com",
        "betterprogramming.pub",
        "levelup.gitconnected.com",
        "javascript.plainenglish.io",
        "uxdesign.cc",
        "writingcooperative.com",
        "entrepreneurshandbook.co",
    ]),
    ("devto", ["dev.to"]),
    ("hashnode", ["hashnode.dev", "hashnode.com"]),
    ("telegraph", ["telegra.ph", "graph.org"]),
    ("telegram", ["t.me", "telegram.me", "telegram.dog"]),
    ("wikipedia", ["wikipedia.org"]),
    ("stackoverflow", [
        "stackoverflow.com",
        "stackexchange.com",
        "serverfault.com",
        "superuser.com",
        "askubuntu.com",
        "mathoverflow.net",
        "stackapps.com",
    ]),
    ("arxiv", ["arxiv.org"]),
    ("discourse", [
        "linux.do",
        "discuss.huggingface.co",
        "community.openai.com",
        "meta.discourse.org",
        "discuss.python.org",
        "forums.swift.org",
        "discourse.julialang.org",
        "discuss.pytorch.org",
        "forum.obsidian.md",
        "community.cloudflare.com",
    ]),
    ("huggingface", ["huggingface.co"]),
    ("pixiv", ["pixiv.net"]),
    ("artstation", ["artstation.com"]),
    ("flickr", ["flickr.com", "flic.kr"]),
    ("pinterest", ["pinterest.com", "pin.it"]),
    ("tumblr", ["tumblr.com"]),
    ("imgur", ["imgur.com"]),
    ("lofter", ["lofter.com"]),
    ("deviantart", ["deviantart.com"]),
    ("rss", ["feeds.feedburner.com", "feeds2.feedburner.com"]),
]


@contextlib.contextmanager
def _connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    # A plain `with sqlite3.connect(...)` commits/rolls back but never closes the
    # connection, leaking file descriptors. Wrap it so the inner `with conn`
    # keeps the transaction semantics while `finally` guarantees a close.
    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        with conn:
            yield conn
    finally:
        conn.close()


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


_ANALYSES_MIGRATIONS = (
    ("archive_json", "TEXT"),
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


def init_db(db_path: Path) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with _connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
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

        _backfill_categories(conn)
        _init_fts(conn)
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
    if "reused" not in job_cols:
        conn.execute("ALTER TABLE analysis_jobs ADD COLUMN reused INTEGER DEFAULT 0")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_analysis_jobs_completed_at"
        " ON analysis_jobs (completed_at)"
    )


def save_job(job: dict[str, Any], db_path: Path) -> None:
    with _connect(db_path) as conn:
        conn.execute("""
            INSERT INTO analysis_jobs (
                id, status, message, step, video_json, record_id, error,
                reused, created_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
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
        ))


def load_job(job_id: str, db_path: Path) -> dict[str, Any] | None:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM analysis_jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        return None
    keys = set(row.keys())
    return {
        "id": row["id"],
        "status": row["status"],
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
                SET status = 'error', message = ?, error = ?, completed_at = ?
                WHERE status IN ('queued', 'running')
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
    fts_existed = bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='analyses_fts'"
        ).fetchone()
    )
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
    except sqlite3.OperationalError:
        # FTS5 / trigram unavailable: skip index entirely; search falls back
        # to LIKE for all queries.
        return

    new_cols = ", ".join(f"new.{c}" for c in _FTS_COLUMNS)
    old_cols = ", ".join(f"old.{c}" for c in _FTS_COLUMNS)
    try:
        au_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='analyses_fts_au'"
        ).fetchone()
        if au_row and "UPDATE OF" not in (au_row[0] or "").upper():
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
    except sqlite3.OperationalError:
        for trg in ("analyses_fts_ai", "analyses_fts_ad", "analyses_fts_au"):
            conn.execute(f"DROP TRIGGER IF EXISTS {trg}")
        conn.execute("DROP TABLE IF EXISTS analyses_fts")
        return

    # Backfill: the FTS index was just created this run (so it holds no entries
    # yet) but `analyses` already has rows -> rebuild so existing databases
    # upgrade in place. (count(*) on an external-content FTS proxies the content
    # table, so we key off whether the virtual table pre-existed instead.)
    if fts_existed:
        return
    try:
        src_count = conn.execute("SELECT count(*) FROM analyses").fetchone()[0]
        if src_count > 0:
            conn.execute(
                "INSERT INTO analyses_fts(analyses_fts) VALUES ('rebuild')"
            )
    except sqlite3.OperationalError:
        pass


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


def infer_platform(source_url: str | None, stored_source: str | None = None) -> str:
    url = source_url or ""
    for platform, domains in PLATFORM_DOMAINS:
        if url_has_domain(url, *domains):
            return platform
    if stored_source == "asr":
        return "local"
    return stored_source or "unknown"


_PLATFORM_LABELS = {
    "bilibili": "B站",
    "youtube": "YouTube",
    "Youtube": "YouTube",
    "yt-dlp": "网页视频",
    "ytdlp": "网页视频",
    "douyin": "抖音",
    "xiaohongshu": "小红书",
    "twitter": "X",
    "zhihu": "知乎",
    "weixin": "微信",
    "netease": "网易云",
    "weibo": "微博",
    "xiaoyuzhou": "小宇宙",
    "kuaishou": "快手",
    "sspai": "少数派",
    "juejin": "掘金",
    "csdn": "CSDN",
    "cnblogs": "博客园",
    "oschina": "开源中国",
    "segmentfault": "思否",
    "infoq": "InfoQ",
    "36kr": "36氪",
    "huxiu": "虎嗅",
    "thepaper": "澎湃",
    "toutiao": "头条",
    "v2ex": "V2EX",
    "douban": "豆瓣",
    "tieba": "贴吧",
    "hupu": "虎扑",
    "acfun": "AcFun",
    "ximalaya": "喜马拉雅",
    "ixigua": "西瓜视频",
    "reddit": "Reddit",
    "github": "GitHub",
    "hackernews": "Hacker News",
    "bluesky": "Bluesky",
    "mastodon": "Mastodon",
    "threads": "Threads",
    "instagram": "Instagram",
    "tiktok": "TikTok",
    "vimeo": "Vimeo",
    "twitch": "Twitch",
    "twitchvod": "Twitch",
    "twitchclips": "Twitch",
    "dailymotion": "Dailymotion",
    "ted": "TED",
    "tedtalk": "TED",
    "soundcloud": "SoundCloud",
    "bandcamp": "Bandcamp",
    "apple_podcasts": "Apple 播客",
    "applepodcasts": "Apple 播客",
    "bilibiliaudio": "B站",
    "substack": "Substack",
    "medium": "Medium",
    "devto": "DEV",
    "hashnode": "Hashnode",
    "telegraph": "Telegraph",
    "telegram": "Telegram",
    "wikipedia": "维基百科",
    "stackoverflow": "Stack Overflow",
    "arxiv": "arXiv",
    "huggingface": "Hugging Face",
    "discourse": "Discourse",
    "pixiv": "Pixiv",
    "artstation": "ArtStation",
    "flickr": "Flickr",
    "pinterest": "Pinterest",
    "tumblr": "Tumblr",
    "imgur": "Imgur",
    "lofter": "LOFTER",
    "deviantart": "DeviantArt",
    "gallery": "图集",
    "rss": "RSS",
    "webpage": "网页",
    "local": "本地",
    "asr": "本地",
    "unknown": "未知",
}


def _platform_label_for(key: str) -> str:
    if not key:
        return "未知"
    lowered = key.lower()
    base = lowered.split(":", 1)[0]
    return _PLATFORM_LABELS.get(key) or _PLATFORM_LABELS.get(lowered) or _PLATFORM_LABELS.get(base) or key or "未知"


def _compute_category(platform: str | None, content_type: str | None, source: str | None) -> str:
    key = platform or source or "unknown"
    platform_label = _platform_label_for(key)
    ct = (content_type or "video").lower()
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
    rows = conn.execute("""
        SELECT id, platform, source_url, source, content_type FROM analyses
        WHERE category IS NULL OR category = ''
    """).fetchall()
    if rows:
        conn.executemany(
            "UPDATE analyses SET category = ? WHERE id = ? AND (category IS NULL OR category = '')",
            (
                (_compute_category(platform or infer_platform(url, source), content_type, source), record_id)
                for record_id, platform, url, source, content_type in rows
            ),
        )


def save_analysis(payload: dict[str, Any], db_path: Path, *, replace_raw_only: bool = False) -> bool:
    """Save a record and report whether the insert or update was applied."""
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
                summary, archive_json, blocks_json, content_type, category
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                blocks_json=excluded.blocks_json,
                content_type=excluded.content_type,
                category=excluded.category,
                created_at=CURRENT_TIMESTAMP
            WHERE NOT ? OR CASE WHEN json_valid(analyses.summary)
                THEN json_extract(analyses.summary, '$.mode') = 'raw' ELSE 0 END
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
            replace_raw_only,
        ))
        return cursor.rowcount > 0


def update_archive(entry_id: str, archive_data: dict[str, Any], db_path: Path) -> None:
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT blocks_json, images_json, archive_json FROM analyses WHERE id = ?", (entry_id,)
        ).fetchone()
        if not row:
            return

        previous = _loads_json(row[2], None)
        if isinstance(previous, dict):
            # Incomplete archive runs still need the record's existing media and cover links.
            archive_data = {**archive_data, **{
                key: previous[key] for key in ("files", "images", "cover")
                if previous.get(key) and not archive_data.get(key)
            }}
        conn.execute(
            "UPDATE analyses SET archive_json = ? WHERE id = ?",
            (json.dumps(archive_data, ensure_ascii=False), entry_id),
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
    if "overview" in parsed and not str(parsed.get("overview") or "").strip():
        return False
    return True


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
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"SELECT id, title, owner, platform, source, duration, summary FROM analyses"
            f" WHERE source_url IN ({placeholders}) ORDER BY rowid DESC",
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
        parsed = _loads_json(row[0], {})
        return parsed if isinstance(parsed, dict) else {}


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
) -> dict[str, Any]:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row

        q_stripped = q.strip() if q else ""
        # Use FTS5 relevance ranking only for queries the trigram tokenizer can
        # actually match (>= 3 chars). Shorter queries (e.g. 2-char CJK) fall
        # through to the LIKE path so they keep matching.
        use_fts = len(q_stripped) >= 3
        if use_fts:
            result = _list_analyses_fts(
                conn, q_stripped, source, date_range, category, limit, offset,
                archive_dir, sort_order,
            )
            if result is not None:
                return result
            # FTS unavailable or errored: fall back to LIKE below.

        query = f"SELECT {', '.join(_LIST_SELECT_COLS)} FROM analyses"
        conditions = []
        params: list[Any] = []

        if q_stripped:
            conditions.append(
                "(title LIKE ? ESCAPE '\\' OR owner LIKE ? ESCAPE '\\' "
                "OR description LIKE ? ESCAPE '\\' OR plain_text LIKE ? ESCAPE '\\' "
                "OR summary LIKE ? ESCAPE '\\')"
            )
            like_q = f"%{_escape_like(q_stripped)}%"
            params.extend([like_q] * 5)

        sf_clause, sf_params = _source_filter("analyses", source)
        if sf_clause:
            conditions.append(sf_clause)
            params.extend(sf_params)

        dr_clause = _date_range_filter("analyses", date_range)
        if dr_clause:
            conditions.append(dr_clause)

        cat_clause, cat_params = _category_filter("analyses", category)
        if cat_clause:
            conditions.append(cat_clause)
            params.extend(cat_params)

        where_sql = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        query += where_sql

        total = conn.execute(f"SELECT COUNT(*) FROM analyses{where_sql}", params).fetchone()[0]
        order = "created_at ASC, rowid ASC" if sort_order == "oldest" else "created_at DESC, rowid DESC"
        query += f" ORDER BY {order} LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = conn.execute(query, params).fetchall()
        results = [_row_to_item(r, archive_dir) for r in rows]

        return {"total": total, "items": results}


# Columns selected for the library item shape; shared by the LIKE and FTS paths.
_LIST_SELECT_COLS = (
    "id", "title", "owner", "owner_pic", "description", "pic", "duration", "source_url",
    "embed_url", "source", "platform", "media_url", "images_json", "summary",
    "content_type", "created_at", "archive_json", "category",
)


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
    summary_data = _loads_json(r["summary"], {})
    if not isinstance(summary_data, dict):
        summary_data = {}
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
) -> dict[str, Any] | None:
    """Relevance-ranked search via FTS5 + bm25().

    Returns the same `{"total", "items"}` shape as the LIKE path, ordered by
    bm25 relevance (best first). Returns ``None`` to signal the caller should
    fall back to the LIKE path (e.g. the FTS table/module is unavailable or the
    MATCH query raised an fts5 error despite quoting).
    """
    conditions = ["analyses_fts MATCH ?"]
    params: list[Any] = [_fts_match_query(q)]

    sf_clause, sf_params = _source_filter("a", source)
    if sf_clause:
        conditions.append(sf_clause)
        params.extend(sf_params)

    dr_clause = _date_range_filter("a", date_range)
    if dr_clause:
        conditions.append(dr_clause)

    cat_clause, cat_params = _category_filter("a", category)
    if cat_clause:
        conditions.append(cat_clause)
        params.extend(cat_params)

    where = " WHERE " + " AND ".join(conditions)
    base = "FROM analyses_fts JOIN analyses a ON a.rowid = analyses_fts.rowid" + where

    # SQLite cannot evaluate bm25() alongside a window aggregate. Use
    # independent count/page queries so relevance ranking stays on the FTS
    # path, including when offset points past the last result.
    select_cols = ", ".join(f"a.{c}" for c in _LIST_SELECT_COLS)
    order = {
        "oldest": "a.created_at ASC, a.rowid ASC",
        "newest": "a.created_at DESC, a.rowid DESC",
    }.get(sort_order, "bm25(analyses_fts), a.created_at DESC, a.rowid DESC")
    try:
        total = conn.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT {select_cols} {base} ORDER BY {order} LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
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

        summary_data = _loads_json(row["summary"], {})
        if not isinstance(summary_data, dict):
            summary_data = {}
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
                "lines": lines_data,
                "line_count": len(lines_data) if lines_data else len((row["plain_text"] or "").splitlines()),
                "blocks": blocks_data,
            },
            "summary": summary_data,
            "archive": archive_data,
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
) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            """
            UPDATE analyses
            SET sync_status = ?, sync_error = ?, sync_platforms = ?
            WHERE id = ?
            """,
            (status, error, platforms, analysis_id),
        )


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
