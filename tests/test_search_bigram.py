"""SQLite parity + maintenance tests. No access to the application database."""

from __future__ import annotations

import pytest

from web import library, search


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "search.db"
    library.init_db(path)
    return path


def test_candidate_is_indexed_and_matches_like_under_filters(db, monkeypatch):
    with library._connect(db) as conn:
        for i, field in enumerate(library._FTS_COLUMNS):
            for j, value in enumerate(
                ["机器", "学机器", "机器学习", "机器机器学习", "机器\x00", "机 器"]
            ):
                conn.execute(
                    f"INSERT INTO analyses(id, {field}, category, platform) VALUES (?,?,?,?)",
                    (
                        f"{i}-{j}",
                        value,
                        "文章" if i == 0 else "视频",
                        "bilibili" if j == 1 else "local",
                    ),
                )
        conn.execute("UPDATE analyses SET created_at = '2000-01-01' WHERE id = '0-0'")
        candidate = search.bigram_filter(conn, "机器")
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='analyses_fts'").fetchone():
            pytest.skip("SQLite lacks the trigram tokenizer")
        assert candidate is not None
        sql, params = candidate
        plan = conn.execute(f"EXPLAIN QUERY PLAN SELECT a.id FROM analyses a WHERE {sql}", params)
        detail = "\n".join(row[-1] for row in plan)
        assert "analyses_search_vocab" in detail
        assert all(f"idx_analyses_suffix_{field}" in detail for field in library._FTS_COLUMNS)
    assert library.list_analyses(db, q="机器")["total"] == 25
    for opts in (
        {},
        {"limit": 3, "offset": 6, "sort_order": "oldest"},
        {"category": "文章", "date_range": "7days", "sort_order": "newest"},
        {"source": "bilibili", "category": "视频"},
        {"offset": 100},
    ):
        indexed = library.list_analyses(db, q="  机器 ", **opts)
        with monkeypatch.context() as patch:
            patch.setattr(search, "bigram_filter", lambda *_: None)
            assert indexed == library.list_analyses(db, q="  机器 ", **opts)


def test_legacy_backfill_direct_updates_and_deletion(db):
    with library._connect(db) as conn:
        for field in library._FTS_COLUMNS:
            conn.execute(f"DROP INDEX IF EXISTS idx_analyses_suffix_{field}")
        conn.execute("DROP TABLE IF EXISTS analyses_search_vocab")
        conn.execute("INSERT INTO analyses(id, plain_text) VALUES ('old', '末尾知识')")
        conn.execute("INSERT INTO analyses(id, title) VALUES ('new', '知识库')")
        assert search.bigram_filter(conn, "知识") is None
    library.init_db(db)
    library.init_db(db)
    assert library.list_analyses(db, q="知识")["total"] == 2
    with library._connect(db) as conn:
        conn.execute("UPDATE analyses SET plain_text = '另一个内容' WHERE id='old'")
        conn.execute("DELETE FROM analyses WHERE id='new'")
    assert library.list_analyses(db, q="知识")["total"] == 0
    assert library.list_analyses(db, q="内容")["total"] == 1
    assert library.list_analyses(db, q="一个")["total"] == 1


def test_frequent_or_repeated_pair_avoids_materializing_hot_postings(db):
    with library._connect(db) as conn:
        conn.execute("INSERT INTO analyses(id, plain_text) VALUES ('many', ?)", ("测试" * 1000,))
        assert search.bigram_filter(conn, "测试") is None
    assert library.list_analyses(db, q="测试")["total"] == 1


def test_unavailable_fts_or_failed_rebuild_never_narrows_results(db):
    with library._connect(db) as conn:
        for q in ("a中", "中%", "_\\", "中", "", "三个字", "AA"):
            assert search.bigram_filter(conn, q) is None
        conn.execute("DROP TRIGGER IF EXISTS analyses_fts_ai")
        conn.execute("INSERT INTO analyses(id, title) VALUES ('lost', '遗留数据')")
        assert search.bigram_filter(conn, "遗留") is None
        conn.execute("DROP TABLE IF EXISTS analyses_fts")
        search.init_search(conn)
        assert conn.in_transaction
        assert search.bigram_filter(conn, "遗留") is None
    assert library.list_analyses(db, q="遗留")["total"] == 1
