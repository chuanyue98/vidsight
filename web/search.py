"""Candidate filter for two Han characters, to be ANDed with the original LIKE.

Every non-final pair is a prefix of an existing FTS5 trigram. fts5vocab's
instance view exposes its rowids without copying postings. A two-character
field (or the last pair in any field) has no following trigram, so keep just
one suffix per field per record in ordinary SQLite expression indexes.
"""

from __future__ import annotations

import re
import sqlite3

_HAN_PAIR = re.compile(r"[㐀-䶿一-鿿\U00020000-\U000323af]{2}")


def init_search(conn: sqlite3.Connection) -> None:
    """Call after library._init_fts. No tokenizer hooks required on later writes."""
    from web.library import _FTS_COLUMNS

    try:
        conn.execute("SAVEPOINT init_bigram")
    except sqlite3.OperationalError:
        return
    try:
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS analyses_search_vocab "
            "USING fts5vocab(analyses_fts, instance)"
        )
        # Creating the view succeeds even when the underlying FTS table is absent.
        conn.execute("SELECT doc FROM analyses_search_vocab LIMIT 1").fetchone()
        for col in _FTS_COLUMNS:
            conn.execute(
                f"CREATE INDEX IF NOT EXISTS idx_analyses_suffix_{col} "
                f"ON analyses(substr({col}, -2))"
            )
        conn.execute("RELEASE init_bigram")
    except sqlite3.OperationalError:
        if conn.in_transaction:
            conn.execute("ROLLBACK TO init_bigram")
            conn.execute("RELEASE init_bigram")


def bigram_filter(conn: sqlite3.Connection, q: str) -> tuple[str, list[str]] | None:
    """Return a candidate predicate for alias 'a', or None to use LIKE alone."""
    if not _HAN_PAIR.fullmatch(q):
        return None
    from web.library import _FTS_COLUMNS

    upper = q[0] + chr(ord(q[1]) + 1)
    candidates = ["SELECT doc FROM analyses_search_vocab WHERE term >= ? AND term < ?"]
    candidates.extend(
        f"SELECT rowid FROM analyses WHERE substr({col}, -2) = ?" for col in _FTS_COLUMNS
    )
    sql = " UNION ALL ".join(candidates)
    params = [q, upper, *([q] * len(_FTS_COLUMNS))]
    try:
        # External-content FTS COUNT(*) proxies analyses. Count docsize instead
        # to avoid excluding legacy rows when the library's rebuild failed.
        total, indexed = conn.execute(
            "SELECT (SELECT count(*) FROM analyses), (SELECT count(*) FROM analyses_fts_docsize)"
        ).fetchone()
        if total != indexed:
            return None
        # Probe the actual module (SQLite builds can change). For frequent terms
        # or many repetitions, stop early: LIKE beats collecting and sorting
        # most of the library twice for COUNT and the date-ordered page.
        cutoff = max(64, total // 3)
        if conn.execute(sql + " LIMIT 1 OFFSET ?", [*params, cutoff]).fetchone():
            return None
    except sqlite3.OperationalError:
        return None
    # IN already deduplicates both repeated occurrences and overlapping fields.
    return f"a.rowid IN ({sql})", params
