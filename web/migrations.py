"""SQLite library version gate and atomic schema upgrades."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

SCHEMA_VERSION = 1
logger = logging.getLogger(__name__)


class UnsupportedDatabaseVersion(RuntimeError):
    """The running application cannot safely use this library."""


def checked_version(conn: sqlite3.Connection) -> int:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= SCHEMA_VERSION:
        raise UnsupportedDatabaseVersion(
            f"不支持的数据库版本 {version}（当前支持至 {SCHEMA_VERSION}），请升级程序后再打开"
        )
    return version


@contextmanager
def connect(path: Path, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
    """Check every connection, inside the write lock for explicit transactions."""
    with closing(sqlite3.connect(path, timeout=5.0)) as conn, conn:
        if immediate:
            conn.execute("BEGIN IMMEDIATE")
        checked_version(conn)
        yield conn


def _snapshot(path: Path, version: int) -> Path:
    # BEGIN IMMEDIATE on the migration connection excludes other writers. Using
    # that connection as backup source would wait on its own write transaction.
    with NamedTemporaryFile(
        dir=path.parent, prefix=f"{path.name}.pre-v{version}-to-v{SCHEMA_VERSION}-",
        suffix=".partial", delete=False,
    ) as temp:
        partial = Path(temp.name)
    target = partial.with_suffix(".sqlite3")
    try:
        with (
            closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(partial)) as dest,
        ):
            source.backup(dest)
            if dest.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                raise sqlite3.DatabaseError("升级前数据库快照校验失败")
        partial.rename(target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    logger.info("升级前数据库快照已保存至 %s", target)
    return target


@contextmanager
def upgrade(
    conn: sqlite3.Connection, path: Path, needs_changes: Callable[[sqlite3.Connection], bool],
) -> Iterator[bool]:
    """Serialize inspection, backup and DDL across processes, including first boot."""
    conn.execute("PRAGMA busy_timeout=60000")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        version = checked_version(conn)  # A competing startup may have just committed.
        existing = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
        ).fetchone()
        # Version zero includes both old databases and complete pre-version schemas.
        # A subsequent numbered upgrade always requires a snapshot.
        change = not existing or 0 < version < SCHEMA_VERSION or needs_changes(conn)
        if existing and change:
            _snapshot(path, version)
        yield change
        if not conn.in_transaction:
            raise RuntimeError("数据库升级事务意外中断")
        if version != SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    # Journal mode cannot be changed inside a transaction. Only touch it after
    # a successful upgrade so a failed backup leaves even the old header intact.
    try:
        conn.execute("PRAGMA journal_mode=WAL").fetchone()
    except sqlite3.OperationalError as exc:
        if "locked" not in str(exc):
            raise
        logger.warning("数据库正忙，保留当前日志模式，下次启动再启用 WAL")
