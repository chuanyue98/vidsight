"""One paginated query for literal search, FTS5 and organization filters."""
from __future__ import annotations

import sqlite3
from typing import Any

_LIST_COLUMNS = (
    'id', 'title', 'owner', 'owner_pic', 'description', 'pic', 'duration', 'source_url',
    'embed_url', 'source', 'platform', 'media_url', 'images_json', 'summary', 'content_type',
    'created_at', 'archive_json', 'category',
)


def fetch_page(conn: sqlite3.Connection, q: str, source: str, date_range: str,
               category: str, limit: int, offset: int, sort_order: str, *, fts: bool,
               favorite: bool | None = None, folder: str = '', tag: str = ''):
    from web.library import (
        _FTS_COLUMNS,
        _category_filter,
        _date_range_filter,
        _escape_like,
        _fts_match_query,
        _source_filter,
    )
    from web.search import bigram_filter

    conditions: list[str] = []
    params: list[Any] = []
    tables = ' FROM analyses a'
    if fts:
        tables += ' JOIN analyses_fts ON a.rowid = analyses_fts.rowid'
        conditions.append('analyses_fts MATCH ?')
        params.append(_fts_match_query(q))
    elif q:
        candidate = bigram_filter(conn, q) if len(q) == 2 else None
        if candidate:
            conditions.append(candidate[0])
            params.extend(candidate[1])
        clauses = ' OR '.join(f"a.{c} LIKE ? ESCAPE '\\'" for c in _FTS_COLUMNS)
        conditions.append(f'({clauses})')
        params.extend([f'%{_escape_like(q)}%'] * len(_FTS_COLUMNS))

    for clause, values in (_source_filter('a', source), _category_filter('a', category),
                           (_date_range_filter('a', date_range), [])):
        if clause:
            conditions.append(clause)
            params.extend(values)

    if favorite is not None:
        conditions.append('coalesce(o.favorite, 0) = ?')
        params.append(int(favorite))
    if folder:
        conditions.append('o.folder = ?')
        params.append(folder)
    if tag:
        conditions.append('EXISTS (SELECT 1 FROM json_each(o.tags_json) WHERE value = ?)')
        params.append(tag)

    where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
    joined = tables + ' LEFT JOIN analysis_organization o ON o.analysis_id = a.id'
    count_from = joined if favorite is not None or folder or tag else tables
    total = conn.execute('SELECT COUNT(*)' + count_from + where, params).fetchone()[0]
    if not total or offset >= total:
        return total, []

    # Rank on the FTS table only; SQLite disallows bm25 with window aggregates.
    order = 'a.created_at ASC, a.rowid ASC' if sort_order == 'oldest' else 'a.created_at DESC, a.rowid DESC'
    if fts and not sort_order:
        order = 'bm25(analyses_fts), ' + order
    if conn.execute('SELECT 1 FROM analysis_organization WHERE pinned=1 LIMIT 1').fetchone():
        order = 'coalesce(o.pinned, 0) DESC, ' + order
    columns = ', '.join(f'a.{c}' for c in _LIST_COLUMNS)
    columns += ', o.favorite, o.pinned, o.folder, o.tags_json'
    # Fetch only a short excerpt, never the entire transcript in a list response.
    if q:
        columns += ''' , CASE WHEN instr(lower(a.plain_text), lower(?)) > 0 THEN
            substr(a.plain_text, max(1, instr(lower(a.plain_text), lower(?)) - 36), 120)
            ELSE '' END AS snippet'''
        params = [q, q, *params]
    sql = f'SELECT {columns}{joined}{where} ORDER BY {order} LIMIT ? OFFSET ?'
    return total, conn.execute(sql, [*params, limit, offset]).fetchall()
