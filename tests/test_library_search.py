"""Tests for the FTS5-backed library search in web.library.

These import web.library DIRECTLY (not web.app) to stay isolated from
unrelated modules, and operate on a throwaway tmp_path SQLite DB.
"""

import json
import sqlite3

import pytest

from web import library


def _insert(db_path, **cols):
    """Insert a row via raw SQL, mirroring tests/test_api.py inserts."""
    keys = list(cols.keys())
    placeholders = ", ".join("?" for _ in keys)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            f"INSERT INTO analyses ({', '.join(keys)}) VALUES ({placeholders})",
            [cols[k] for k in keys],
        )


@pytest.fixture
def db(tmp_path):
    db_path = tmp_path / "lib.db"
    library.init_db(db_path)
    return db_path


def test_fts_ranks_stronger_match_first(db):
    # Strong match: query phrase appears in title.
    _insert(
        db,
        id="strong",
        title="machine learning tutorial deep dive",
        owner="Alice",
        source="bilibili",
        plain_text="an introduction",
        summary=json.dumps({}),
    )
    # Weak match: phrase only buried once in long plain_text.
    _insert(
        db,
        id="weak",
        title="random video",
        owner="Bob",
        source="bilibili",
        plain_text="lorem ipsum " * 50 + "machine learning " + "dolor sit " * 50,
        summary=json.dumps({}),
    )

    result = library.list_analyses(db, q="machine learning")
    ids = [item["id"] for item in result["items"]]
    assert set(ids) == {"strong", "weak"}
    assert ids[0] == "strong", "exact-ish title match should rank above weak body match"
    assert result["total"] == 2


def test_short_cjk_query_uses_like_fallback(db):
    # Trigram FTS cannot match a 2-char query; LIKE fallback must still find it.
    _insert(
        db,
        id="cjk",
        title="聊聊天气和生活",
        owner="作者",
        source="bilibili",
        plain_text="今天我们聊聊天气",
        summary=json.dumps({}),
    )
    _insert(
        db,
        id="other",
        title="完全无关的标题",
        owner="某人",
        source="bilibili",
        plain_text="别的内容",
        summary=json.dumps({}),
    )

    result = library.list_analyses(db, q="聊聊")
    ids = [item["id"] for item in result["items"]]
    assert ids == ["cjk"]
    assert result["total"] == 1


def test_long_query_combined_with_source_filter(db):
    _insert(
        db,
        id="bili",
        title="python programming guide",
        source_url="https://www.bilibili.com/video/BV1",
        source="bilibili",
        platform="bilibili",
        plain_text="python content",
        summary=json.dumps({}),
    )
    _insert(
        db,
        id="tw",
        title="python programming guide",
        source_url="https://x.com/a/status/1",
        source="text",
        platform="twitter",
        plain_text="python content",
        summary=json.dumps({}),
    )

    result = library.list_analyses(db, q="python programming", source="bilibili")
    ids = [item["id"] for item in result["items"]]
    assert ids == ["bili"]
    assert result["total"] == 1


@pytest.mark.parametrize("query", ["", "legacy record"])
def test_legacy_category_stays_filterable_after_init(db, query):
    _insert(
        db, id="legacy", title="legacy record", source="asr",
        source_url="https://www.bilibili.com/video/BV1",
    )
    library.init_db(db)

    result = library.list_analyses(db, q=query, category="B站视频")
    assert result["total"] == 1
    assert [(item["id"], item["category"]) for item in result["items"]] == [("legacy", "B站视频")]


def test_pagination_with_fts(db):
    for i in range(5):
        _insert(
            db,
            id=f"row{i}",
            title=f"alpha beta gamma item {i}",
            source="bilibili",
            plain_text="searchable content alpha beta",
            summary=json.dumps({}),
        )

    page1 = library.list_analyses(db, q="alpha beta", limit=2, offset=0)
    page2 = library.list_analyses(db, q="alpha beta", limit=2, offset=2)
    page3 = library.list_analyses(db, q="alpha beta", limit=2, offset=4)

    assert page1["total"] == 5
    assert page2["total"] == 5
    assert page3["total"] == 5
    assert len(page1["items"]) == 2
    assert len(page2["items"]) == 2
    assert len(page3["items"]) == 1

    seen = [it["id"] for it in (*page1["items"], *page2["items"], *page3["items"])]
    assert len(set(seen)) == 5, "pages must not overlap or drop rows"


@pytest.mark.parametrize("query", ['a "b', "c:d", "foo AND", 'x" OR "y', "*", "( )"])
def test_fts_special_chars_do_not_raise(db, query):
    _insert(
        db,
        id="rec",
        title="normal title content here",
        source="bilibili",
        plain_text="some body text",
        summary=json.dumps({}),
    )
    # Must not raise an fts5 syntax error; returns a well-formed dict.
    result = library.list_analyses(db, q=query)
    assert "total" in result and "items" in result
    assert isinstance(result["items"], list)


def test_no_query_returns_all_by_created_at(db):
    _insert(db, id="a", title="first", source="bilibili", summary=json.dumps({}))
    _insert(db, id="b", title="second", source="bilibili", summary=json.dumps({}))

    result = library.list_analyses(db)
    assert result["total"] == 2
    assert {it["id"] for it in result["items"]} == {"a", "b"}


def test_item_shape_unchanged(db):
    _insert(
        db,
        id="shape",
        title="shape test title",
        owner="Owner",
        description="Desc",
        source_url="https://x.com/a/status/1",
        source="text",
        platform="twitter",
        media_url="https://x.com/a/status/1",
        images_json=json.dumps(["https://example.com/img.jpg"]),
        content_type="article",
        plain_text="shape test body",
        summary=json.dumps({"keywords": ["kw"], "overview": "Shape test overview."}),
    )

    item = library.list_analyses(db, q="shape test")["items"][0]
    assert set(item.keys()) == {
        "id", "title", "owner", "owner_pic", "description", "pic", "duration",
        "source_url", "embed_url", "source", "platform", "media_url",
        "images", "content_type", "created_at", "keywords", "overview", "category",
        "favorite", "pinned", "tags", "folder", "snippet",
    }
    assert not item["favorite"] and not item["pinned"]
    assert item["tags"] == [] and item["folder"] == ""
    assert item["snippet"] == "shape test body"
    assert item["platform"] == "twitter"
    assert item["content_type"] == "article"
    assert item["images"] == ["https://example.com/img.jpg"]
    assert item["keywords"] == ["kw"]
    assert item["overview"] == "Shape test overview."


def test_overview_defaults_to_empty_string_when_missing(db):
    _insert(
        db,
        id="no-overview",
        title="no overview here",
        source_url="https://x.com/a/status/2",
        source="text",
        summary=json.dumps({"keywords": ["kw"]}),
    )

    item = library.list_analyses(db, q="no overview here")["items"][0]
    assert item["overview"] == ""


def test_update_keeps_fts_in_sync(db):
    _insert(db, id="u", title="original headline word", source="bilibili",
            plain_text="body", summary=json.dumps({}))
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE analyses SET title = ? WHERE id = ?",
                     ("replaced headline phrase", "u"))

    # Old term no longer matches; new term does.
    assert library.list_analyses(db, q="original")["total"] == 0
    assert library.list_analyses(db, q="replaced")["total"] == 1


def test_backfill_populates_fts_for_preexisting_rows(tmp_path):
    """Simulate an old DB: rows exist before the FTS index/triggers do."""
    db_path = tmp_path / "legacy.db"
    # Pre-existing analyses table (full schema) but WITHOUT the FTS index,
    # populated before init_db is ever run.
    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE analyses (
                id TEXT PRIMARY KEY, title TEXT, owner TEXT, description TEXT,
                pic TEXT, duration INTEGER, source_url TEXT, embed_url TEXT,
                source TEXT, platform TEXT, media_url TEXT, images_json TEXT,
                plain_text TEXT, timestamped_text TEXT, lines_json TEXT,
                summary TEXT, archive_json TEXT, blocks_json TEXT,
                content_type TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute(
            "INSERT INTO analyses (id, title, plain_text, summary) VALUES (?, ?, ?, ?)",
            ("legacy", "preexisting backfill candidate", "body", json.dumps({})),
        )

    # init_db should add the FTS index and backfill existing rows.
    library.init_db(db_path)
    assert library.list_analyses(db_path, q="preexisting backfill")["total"] == 1


def test_delete_keeps_fts_in_sync(db):
    _insert(db, id="d", title="deletable searchable record", source="bilibili",
            plain_text="body", summary=json.dumps({}))
    assert library.list_analyses(db, q="deletable")["total"] == 1
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM analyses WHERE id = ?", ("d",))
    assert library.list_analyses(db, q="deletable")["total"] == 0


def test_init_db_creates_indexes(db):
    with sqlite3.connect(db) as conn:
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
        }
    assert "idx_analyses_created_at" in indexes
    assert "idx_analyses_source_url" in indexes


def test_find_reusable_local_analysis(db):
    _insert(
        db,
        id="local_abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
        title="Local Audio Recording",
        owner="Local User",
        source="local",
        plain_text="hello world",
        summary=json.dumps({"title": "Local Summary"}),
    )

    # Exact match with 64-char hex
    exact = library.find_reusable_local_analysis(
        "local_abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789", db
    )
    assert exact is not None
    assert exact["title"] == "Local Audio Recording"

    # Prefix match with 16-char hex
    prefix = library.find_reusable_local_analysis("local_abcdef0123456789", db)
    assert prefix is not None
    assert prefix["title"] == "Local Audio Recording"

    # Nonexistent
    missing = library.find_reusable_local_analysis("local_nonexistent", db)
    assert missing is None

    # Empty string
    empty = library.find_reusable_local_analysis("", db)
    assert empty is None
