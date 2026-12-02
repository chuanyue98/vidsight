from __future__ import annotations

import contextlib
import json
import sqlite3
from pathlib import Path

import pytest

from core.archive import safe_archive_id
from web import library


def _insert(db_path, **cols):
    keys = list(cols.keys())
    placeholders = ", ".join("?" for _ in keys)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            f"INSERT INTO analyses ({', '.join(keys)}) VALUES ({placeholders})",
            [cols[k] for k in keys],
        )


@pytest.fixture
def db(tmp_path):
    db_path = tmp_path / "test.db"
    library.init_db(db_path)
    return db_path


def _sample_payload(video_id="test-id", **overrides):
    payload = {
        "video": {
            "id": video_id,
            "title": "Test Video",
            "owner": "Test Owner",
            "owner_pic": "https://example.com/pic.jpg",
            "description": "A test video description",
            "pic": "https://example.com/thumb.jpg",
            "duration": 120,
            "source_url": "https://www.bilibili.com/video/BV1xx",
            "embed_url": "https://player.bilibili.com/embed/BV1xx",
            "source": "bilibili",
            "platform": "bilibili",
            "media_url": "https://example.com/media.mp4",
            "images": ["https://example.com/img1.jpg"],
            "content_type": "video",
        },
        "transcript": {
            "plain_text": "Hello world",
            "timestamped_text": "0:00 Hello world",
            "lines": [{"start": 0, "end": 1, "text": "Hello world"}],
            "blocks": [{"type": "text", "data": "Hello world"}],
        },
        "summary": {"keywords": ["test"], "overview": "A test summary."},
    }
    if "archive" in overrides:
        payload["archive"] = overrides.pop("archive")
    payload["video"].update(overrides)
    return payload


# ---------------------------------------------------------------------------
# Helper: a connection wrapper that lets us intercept execute()
# ---------------------------------------------------------------------------

class _FakeConnection:
    """Wraps a real sqlite3.Connection and intercepts execute() calls.

    All attribute reads/writes are forwarded to the real connection except
    ``execute``, which goes through an optional *fail_condition* callback.
    """

    def __init__(self, real_conn, fail_condition=None):
        object.__setattr__(self, "_real_conn", real_conn)
        object.__setattr__(self, "_fail_condition", fail_condition)

    def execute(self, sql, *args):
        fc = object.__getattribute__(self, "_fail_condition")
        if fc and fc(sql):
            raise sqlite3.OperationalError("simulated error")
        real = object.__getattribute__(self, "_real_conn")
        return real.execute(sql, *args)

    def __setattr__(self, name, value):
        if name in ("_real_conn", "_fail_condition"):
            object.__setattr__(self, name, value)
        else:
            real = object.__getattribute__(self, "_real_conn")
            setattr(real, name, value)

    def __getattr__(self, name):
        real = object.__getattribute__(self, "_real_conn")
        return getattr(real, name)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        real = object.__getattribute__(self, "_real_conn")
        return real.__exit__(*args)


def _mock_connect_factory(fail_condition):
    """Return a ``_connect``-compatible function that intercepts execute()."""

    @contextlib.contextmanager
    def mock_connect(db_path):
        real_conn = sqlite3.connect(db_path, timeout=5.0)
        try:
            real_conn.execute("PRAGMA journal_mode=WAL")
            real_conn.execute("PRAGMA busy_timeout=5000")
            with real_conn:
                yield _FakeConnection(real_conn, fail_condition)
        finally:
            real_conn.close()

    return mock_connect


# ---------------------------------------------------------------------------
# _escape_like
# ---------------------------------------------------------------------------


class TestEscapeLike:
    def test_normal(self):
        assert library._escape_like("normal") == "normal"

    def test_percent(self):
        assert library._escape_like("100%") == r"100\%"

    def test_underscore(self):
        assert library._escape_like("_hello") == r"\_hello"

    def test_backslash(self):
        assert library._escape_like("foo\\bar") == r"foo\\bar"

    def test_all_special(self):
        assert library._escape_like(r"50%_off\\") == r"50\%\_off\\\\"


# ---------------------------------------------------------------------------
# init_db / _init_fts
# ---------------------------------------------------------------------------


class TestInitDb:
    def test_idempotent(self, db):
        library.init_db(db)
        with sqlite3.connect(db) as conn:
            assert conn.execute("SELECT COUNT(*) FROM analyses").fetchone()[0] == 0

    # --- FTS5 unavailable paths --------------------------------------------

    def test_fts5_create_fails_gracefully(self, monkeypatch, tmp_path):
        monkeypatch.setattr(
            library,
            "_connect",
            _mock_connect_factory(
                lambda sql: "CREATE VIRTUAL TABLE" in sql and "fts5" in sql
            ),
        )
        db_path = tmp_path / "test.db"
        library.init_db(db_path)
        assert db_path.exists()

    def test_fts_trigger_fails_gracefully(self, monkeypatch, tmp_path):
        call_count = [0]

        def fail_on_trigger(sql):
            if "CREATE TRIGGER" in sql:
                call_count[0] += 1
                return call_count[0] == 1
            return False

        monkeypatch.setattr(library, "_connect", _mock_connect_factory(fail_on_trigger))
        db_path = tmp_path / "test.db"
        library.init_db(db_path)
        assert db_path.exists()

    def test_fts_backfill_rebuild_fails_gracefully(self, monkeypatch, tmp_path):
        db_path = tmp_path / "test.db"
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
                "INSERT INTO analyses (id, title, summary) VALUES (?, ?, ?)",
                ("legacy", "backfill candidate", json.dumps({})),
            )

        monkeypatch.setattr(
            library,
            "_connect",
            _mock_connect_factory(
                lambda sql: "INSERT INTO analyses_fts(analyses_fts)" in sql
            ),
        )
        library.init_db(db_path)

    def test_fts_existed_skips_backfill(self, monkeypatch, tmp_path):
        """Second call to init_db finds analyses_fts already exists → skip."""
        db_path = tmp_path / "test.db"
        library.init_db(db_path)
        _insert(db_path, id="row1", title="title", summary=json.dumps({}))
        library.init_db(db_path)
        # Should still be searchable via LIKE even without backfill
        result = library.list_analyses(db_path, q="title")
        assert result["total"] == 1


# ---------------------------------------------------------------------------
# _fts_match_query
# ---------------------------------------------------------------------------


class TestFtsMatchQuery:
    def test_simple(self):
        assert library._fts_match_query("hello") == '"hello"'

    def test_embedded_quotes(self):
        assert library._fts_match_query('say "hello"') == '"say ""hello"""'

    def test_apostrophe(self):
        assert library._fts_match_query("it's fine") == '"it\'s fine"'


# ---------------------------------------------------------------------------
# prepare_archive_dir
# ---------------------------------------------------------------------------


class TestPrepareArchiveDir:
    def test_creates_new_dir(self, tmp_path):
        archive_dir = tmp_path / "archives"
        legacy = tmp_path / "legacy"
        library.prepare_archive_dir(archive_dir, legacy)
        assert archive_dir.is_dir()

    def test_legacy_not_exists(self, tmp_path):
        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        legacy = tmp_path / "legacy"
        library.prepare_archive_dir(archive_dir, legacy)
        assert archive_dir.is_dir()

    def test_legacy_same_as_archive(self, tmp_path):
        archive_dir = tmp_path / "archives"
        library.prepare_archive_dir(archive_dir, archive_dir)
        assert archive_dir.is_dir()

    def test_migrates_legacy_items(self, tmp_path):
        archive_dir = tmp_path / "archives"
        legacy = tmp_path / "legacy"
        legacy.mkdir()
        (legacy / "entry-1").write_text("data")
        (legacy / "subdir").mkdir()
        (legacy / "subdir" / "nested.txt").write_text("nested")
        library.prepare_archive_dir(archive_dir, legacy)
        assert (archive_dir / "entry-1").read_text() == "data"
        assert (archive_dir / "subdir" / "nested.txt").read_text() == "nested"
        assert not legacy.exists()

    def test_legacy_rmdir_oserror_swallowed(self, tmp_path, monkeypatch):
        archive_dir = tmp_path / "archives"
        legacy = tmp_path / "legacy"
        legacy.mkdir()
        (legacy / "file.txt").write_text("data")
        original_rmdir = Path.rmdir

        def failing_rmdir(self):
            if self == legacy:
                raise OSError("dir not empty")
            return original_rmdir(self)

        monkeypatch.setattr(Path, "rmdir", failing_rmdir)
        library.prepare_archive_dir(archive_dir, legacy)
        assert (archive_dir / "file.txt").read_text() == "data"


# ---------------------------------------------------------------------------
# merge_legacy_archive_item
# ---------------------------------------------------------------------------


class TestMergeLegacyArchiveItem:
    def test_file_moved(self, tmp_path):
        source_dir = tmp_path / "src"
        source_dir.mkdir()
        src_file = source_dir / "test.txt"
        src_file.write_text("content")
        target = tmp_path / "target_dir"
        library.merge_legacy_archive_item(src_file, target / "test.txt")
        assert (target / "test.txt").read_text() == "content"
        assert not src_file.exists()

    def test_file_skipped_when_target_exists(self, tmp_path):
        source_dir = tmp_path / "src"
        source_dir.mkdir()
        src_file = source_dir / "test.txt"
        src_file.write_text("new content")
        target = tmp_path / "target_dir"
        target.mkdir()
        existing = target / "test.txt"
        existing.write_text("existing content")
        library.merge_legacy_archive_item(src_file, existing)
        assert existing.read_text() == "existing content"

    def test_directory_merged(self, tmp_path):
        source = tmp_path / "src_dir"
        source.mkdir()
        (source / "a.txt").write_text("a")
        (source / "nested").mkdir()
        (source / "nested" / "b.txt").write_text("b")
        target = tmp_path / "target_dir"
        library.merge_legacy_archive_item(source, target)
        assert (target / "a.txt").read_text() == "a"
        assert (target / "nested" / "b.txt").read_text() == "b"
        assert not source.exists()

    def test_directory_rmdir_fails_swallowed(self, tmp_path, monkeypatch):
        source = tmp_path / "src_dir"
        source.mkdir()
        (source / "a.txt").write_text("a")
        target = tmp_path / "target_dir"
        original_rmdir = Path.rmdir

        def failing_rmdir(self):
            if "src_dir" in str(self):
                raise OSError("cannot remove")
            return original_rmdir(self)

        monkeypatch.setattr(Path, "rmdir", failing_rmdir)
        library.merge_legacy_archive_item(source, target)
        assert (target / "a.txt").read_text() == "a"


# ---------------------------------------------------------------------------
# infer_platform
# ---------------------------------------------------------------------------


class TestInferPlatform:
    def test_bilibili(self):
        assert library.infer_platform("https://www.bilibili.com/video/BV1xx") == "bilibili"
        assert library.infer_platform("https://b23.tv/abc123") == "bilibili"

    def test_douyin(self):
        assert library.infer_platform("https://www.douyin.com/video/123") == "douyin"

    def test_xiaohongshu(self):
        assert library.infer_platform("https://www.xiaohongshu.com/explore/abc") == "xiaohongshu"
        assert library.infer_platform("https://xhslink.com/abc") == "xiaohongshu"

    def test_twitter(self):
        assert library.infer_platform("https://twitter.com/user/status/123") == "twitter"
        assert library.infer_platform("https://x.com/user/status/123") == "twitter"

    def test_zhihu(self):
        assert library.infer_platform("https://www.zhihu.com/question/123") == "zhihu"

    def test_weixin(self):
        assert library.infer_platform("https://weixin.qq.com/cgi-bin/read") == "weixin"

    def test_asr_source_returns_local(self):
        assert library.infer_platform("", stored_source="asr") == "local"

    def test_fallback_to_stored_source(self):
        assert library.infer_platform("https://example.com", stored_source="youtube") == "youtube"

    def test_unknown_when_no_match(self):
        assert library.infer_platform("https://example.com") == "unknown"

    def test_none_url(self):
        assert library.infer_platform(None) == "unknown"

    def test_empty_url(self):
        assert library.infer_platform("") == "unknown"


# ---------------------------------------------------------------------------
# save_analysis
# ---------------------------------------------------------------------------


class TestSaveAnalysis:
    def test_inserts_record(self, db):
        library.save_analysis(_sample_payload(), db)
        row = library.load_analysis_record("test-id", db)
        assert row["title"] == "Test Video"
        assert row["owner"] == "Test Owner"
        assert row["duration"] == 120
        assert json.loads(row["summary"]) == {"keywords": ["test"], "overview": "A test summary."}
        assert json.loads(row["blocks_json"]) == [{"type": "text", "data": "Hello world"}]
        assert json.loads(row["images_json"]) == ["https://example.com/img1.jpg"]

    def test_with_archive(self, db):
        library.save_analysis(_sample_payload(archive={"path": "/data"}), db)
        row = library.load_analysis_record("test-id", db)
        assert json.loads(row["archive_json"]) == {"path": "/data"}

    def test_upsert_updates_on_conflict(self, db):
        library.save_analysis(_sample_payload(video_id="same-id", title="First"), db)
        library.save_analysis(_sample_payload(video_id="same-id", title="Second"), db)
        row = library.load_analysis_record("same-id", db)
        assert row["title"] == "Second"

    def test_upsert_coalesces_archive(self, db):
        library.save_analysis(_sample_payload(video_id="keep-id", archive={"keep": "me"}), db)
        payload2 = _sample_payload(video_id="keep-id", title="Updated")
        payload2.pop("archive", None)
        library.save_analysis(payload2, db)
        row = library.load_analysis_record("keep-id", db)
        assert json.loads(row["archive_json"]) == {"keep": "me"}

    def test_no_blocks(self, db):
        payload = _sample_payload()
        payload["transcript"]["blocks"] = None
        payload["video"]["images"] = None
        library.save_analysis(payload, db)
        row = library.load_analysis_record("test-id", db)
        assert row["blocks_json"] is None

    def test_with_bvid(self, db):
        payload = _sample_payload()
        payload["video"].pop("id")
        payload["video"]["bvid"] = "BV1xx"
        library.save_analysis(payload, db)
        row = library.load_analysis_record("BV1xx", db)
        assert row["title"] == "Test Video"

    def test_optional_fields_missing(self, db):
        payload = _sample_payload()
        payload["video"].pop("platform", None)
        payload["video"].pop("media_url", None)
        payload["video"].pop("owner_pic", None)
        payload["video"].pop("images", None)
        library.save_analysis(payload, db)
        row = library.load_analysis_record("test-id", db)
        assert row["platform"] is None
        assert row["media_url"] is None


# ---------------------------------------------------------------------------
# update_archive
# ---------------------------------------------------------------------------


class TestUpdateArchive:
    def test_without_image_map(self, db):
        _insert(db, id="entry-1", archive_json=json.dumps({"old": "data"}))
        library.update_archive("entry-1", {"updated": "data"}, db)
        row = library.load_analysis_record("entry-1", db)
        assert json.loads(row["archive_json"]) == {"updated": "data"}

    def test_incomplete_archive_keeps_previous_links(self, db):
        previous = {
            "files": [{"type": "video", "path": "/static/archives/legacy/video.mp4"}],
            "images": ["/static/archives/legacy/image_0.jpg"],
            "cover": "/static/archives/legacy/cover.jpg",
        }
        _insert(db, id="entry-1", archive_json=json.dumps(previous))

        library.update_archive("entry-1", {"files": [], "images": [], "platform": "bilibili"}, db)
        assert library.load_analysis_archive("entry-1", db) == {**previous, "platform": "bilibili"}

        replacement_files = [{"type": "video", "path": "/static/archives/new/video.webm"}]
        library.update_archive("entry-1", {"files": replacement_files, "platform": "bilibili"}, db)
        assert library.load_analysis_archive("entry-1", db) == {
            **previous, "files": replacement_files, "platform": "bilibili",
        }

    def test_with_image_map_updates_blocks(self, db):
        blocks = [
            {"type": "image", "src": "old://img.jpg"},
            {"type": "text", "data": "hello"},
        ]
        _insert(
            db,
            id="entry-1",
            archive_json=json.dumps({"image_map": {"old://img.jpg": "new://img.jpg"}}),
            blocks_json=json.dumps(blocks),
        )
        library.update_archive("entry-1", {"image_map": {"old://img.jpg": "new://img.jpg"}}, db)
        row = library.load_analysis_record("entry-1", db)
        updated = json.loads(row["blocks_json"])
        assert updated[0]["src"] == "new://img.jpg"
        assert updated[1]["type"] == "text"

    def test_image_map_no_blocks(self, db):
        _insert(
            db,
            id="entry-1",
            archive_json=json.dumps({"image_map": {"old://img.jpg": "new://img.jpg"}}),
            blocks_json=None,
        )
        library.update_archive("entry-1", {"image_map": {"old://img.jpg": "new://img.jpg"}}, db)

    def test_image_map_no_matching_blocks(self, db):
        blocks = [{"type": "text", "data": "hello"}]
        _insert(
            db,
            id="entry-1",
            archive_json=json.dumps({"image_map": {"old://img.jpg": "new://img.jpg"}}),
            blocks_json=json.dumps(blocks),
        )
        library.update_archive("entry-1", {"image_map": {"old://img.jpg": "new://img.jpg"}}, db)
        row = library.load_analysis_record("entry-1", db)
        assert json.loads(row["blocks_json"]) == blocks

    def test_nonexistent_entry_does_not_raise(self, db):
        library.update_archive("ghost", {"foo": "bar"}, db)


# ---------------------------------------------------------------------------
# load_analysis_record
# ---------------------------------------------------------------------------


class TestLoadAnalysisRecord:
    def test_not_found_raises(self, db):
        with pytest.raises(library.AnalysisNotFound, match="nonexistent"):
            library.load_analysis_record("nonexistent", db)


# ---------------------------------------------------------------------------
# existing_analysis_ids
# ---------------------------------------------------------------------------


class TestExistingAnalysisIds:
    def test_empty_input_returns_empty_set_without_querying(self, db):
        assert library.existing_analysis_ids([], db) == set()

    def test_returns_only_ids_present_in_db(self, db):
        _insert(db, id="zhihu:222")
        _insert(db, id="zhihu:333")
        result = library.existing_analysis_ids(["zhihu:222", "zhihu:444"], db)
        assert result == {"zhihu:222"}

    def test_chunks_queries_beyond_sqlite_variable_limit(self, db):
        # SQLite defaults to a 999-bound-parameter cap per statement; a
        # single unchunked `IN (...)` over more ids than that would raise
        # sqlite3.OperationalError. 1500 ids forces at least two chunks.
        ids = [f"zhihu:{i}" for i in range(1500)]
        for saved in (ids[0], ids[999], ids[1499]):
            _insert(db, id=saved)
        result = library.existing_analysis_ids(ids, db)
        assert result == {ids[0], ids[999], ids[1499]}

    def test_no_matches_returns_empty_set(self, db):
        _insert(db, id="zhihu:222")
        assert library.existing_analysis_ids(["zhihu:999"], db) == set()


class TestExistingAnalysisRecords:
    def test_returns_id_to_platform_map(self, db):
        _insert(db, id="zhihu:222", platform="zhihu")
        _insert(db, id="222", platform="zhihu")
        result = library.existing_analysis_records(["zhihu:222", "222", "gone"], db)
        assert result == {"zhihu:222": "zhihu", "222": "zhihu"}

    def test_empty_input(self, db):
        assert library.existing_analysis_records([], db) == {}


# ---------------------------------------------------------------------------
# update_analysis_summary
# ---------------------------------------------------------------------------


class TestUpdateAnalysisSummary:
    def test_updates_summary(self, db):
        _insert(db, id="entry-1", summary=json.dumps({"old": "data"}))
        library.update_analysis_summary("entry-1", {"keywords": ["new"]}, db)
        row = library.load_analysis_record("entry-1", db)
        assert json.loads(row["summary"]) == {"keywords": ["new"]}


# ---------------------------------------------------------------------------
# update_analysis_pic
# ---------------------------------------------------------------------------


class TestUpdateAnalysisPic:
    def test_updates_pic(self, db):
        _insert(db, id="entry-1", pic="https://old-pic.jpg")
        library.update_analysis_pic("entry-1", "https://new-pic.jpg", db)
        row = library.load_analysis_record("entry-1", db)
        assert row["pic"] == "https://new-pic.jpg"


# ---------------------------------------------------------------------------
# list_analyses
# ---------------------------------------------------------------------------


class TestListAnalyses:
    def test_date_range(self, db):
        _insert(db, id="entry-1", title="recent", source="bilibili", summary=json.dumps({}))
        result = library.list_analyses(db, date_range="today")
        assert result["total"] >= 1

    def test_date_range_invalid(self, db):
        _insert(db, id="entry-1", title="any", source="bilibili", summary=json.dumps({}))
        result = library.list_analyses(db, date_range="foobar")
        assert result["total"] >= 1

    def test_source_asr(self, db):
        _insert(db, id="entry-1", source="asr", summary=json.dumps({}))
        result = library.list_analyses(db, source="asr")
        assert result["total"] == 1

    def test_no_results(self, db):
        result = library.list_analyses(db, q="zzzzzzz_nonexistent")
        assert result["total"] == 0
        assert result["items"] == []

    def test_short_query_uses_like(self, db):
        _insert(db, id="found", title="hi there", source="bilibili",
                plain_text="hello world", summary=json.dumps({}))
        _insert(db, id="missed", title="no match", source="bilibili",
                plain_text="nothing", summary=json.dumps({}))
        result = library.list_analyses(db, q="hi")
        ids = [i["id"] for i in result["items"]]
        assert "found" in ids

    def test_fts_with_date_range(self, db):
        _insert(db, id="entry-1", title="python tutorial today", source="bilibili",
                plain_text="python content", summary=json.dumps({}))
        result = library.list_analyses(db, q="python tutorial", date_range="today")
        assert result["total"] == 1

    def test_fts_with_source_and_date_range(self, db):
        _insert(db, id="b1", title="bilibili python",
                source_url="https://www.bilibili.com/video/BV1",
                source="bilibili", platform="bilibili", plain_text="python",
                summary=json.dumps({}))
        result = library.list_analyses(db, q="python", source="bilibili", date_range="30days")
        assert result["total"] == 1

    def test_fts_fallback_on_operational_error(self, monkeypatch, db):
        _insert(db, id="entry-1", title="python tutorial", source="bilibili",
                plain_text="learn python", summary=json.dumps({}))
        monkeypatch.setattr(
            library,
            "_connect",
            _mock_connect_factory(lambda sql: "MATCH" in sql),
        )
        result = library.list_analyses(db, q="python tutorial")
        assert result["total"] == 1
        assert result["items"][0]["id"] == "entry-1"


# ---------------------------------------------------------------------------
# _source_filter
# ---------------------------------------------------------------------------


class TestSourceFilter:
    def test_empty(self):
        clause, params = library._source_filter("a", "")
        assert clause == ""
        assert params == []

    def test_platform(self):
        clause, params = library._source_filter("a", "bilibili")
        assert "a.platform = ?" in clause
        assert "%bilibili.com%" in params

    def test_asr(self):
        clause, params = library._source_filter("a", "asr")
        assert clause == "a.source = 'asr'"
        assert params == []

    def test_fallback(self):
        clause, params = library._source_filter("a", "custom")
        assert "a.platform = ?" in clause
        assert "a.source = ?" in clause
        assert params == ["custom", "custom"]


# ---------------------------------------------------------------------------
# _date_range_filter
# ---------------------------------------------------------------------------


class TestDateRangeFilter:
    def test_today(self):
        assert library._date_range_filter("a", "today") == "a.created_at >= date('now')"

    def test_3days(self):
        assert library._date_range_filter("a", "3days") == "a.created_at >= date('now', '-3 days')"

    def test_7days(self):
        assert library._date_range_filter("a", "7days") == "a.created_at >= date('now', '-7 days')"

    def test_30days(self):
        assert library._date_range_filter("a", "30days") == "a.created_at >= date('now', '-30 days')"

    def test_invalid(self):
        assert library._date_range_filter("a", "") == ""
        assert library._date_range_filter("a", "foobar") == ""


# ---------------------------------------------------------------------------
# _cover_fallback
# ---------------------------------------------------------------------------


class TestCoverFallback:
    def test_none(self):
        assert library._cover_fallback(None) is None

    def test_not_dict(self):
        assert library._cover_fallback("string") is None
        assert library._cover_fallback(42) is None
        assert library._cover_fallback([]) is None

    def test_with_cover(self):
        assert library._cover_fallback({"cover": "/cover.jpg"}) == "/cover.jpg"

    def test_with_images(self):
        assert library._cover_fallback({"images": ["/img1.jpg", "/img2.jpg"]}) == "/img1.jpg"

    def test_empty_dict(self):
        assert library._cover_fallback({}) is None

    def test_cover_and_images_prefers_cover(self):
        result = library._cover_fallback({"cover": "/cover.jpg", "images": ["/img1.jpg"]})
        assert result == "/cover.jpg"

    def test_no_cover_no_images_returns_none(self):
        assert library._cover_fallback({"foo": "bar"}) is None


# ---------------------------------------------------------------------------
# _row_to_item — fallback pic & platform
# ---------------------------------------------------------------------------


class TestRowToItem:
    def test_fallback_pic_from_archive_cover(self, db):
        _insert(db, id="entry-1", title="t", pic=None,
                archive_json=json.dumps({"cover": "/static/cover.jpg"}),
                summary=json.dumps({}))
        result = library.list_analyses(db)
        item = next(i for i in result["items"] if i["id"] == "entry-1")
        assert item["pic"] == "/static/cover.jpg"

    def test_fallback_pic_from_archive_images(self, db):
        _insert(db, id="entry-2", title="t", pic=None,
                archive_json=json.dumps({"images": ["/static/img1.jpg"]}),
                summary=json.dumps({}))
        result = library.list_analyses(db)
        item = next(i for i in result["items"] if i["id"] == "entry-2")
        assert item["pic"] == "/static/img1.jpg"

    def test_fallback_pic_no_archive(self, db):
        _insert(db, id="entry-3", title="t", pic=None, archive_json=None,
                summary=json.dumps({}))
        result = library.list_analyses(db)
        item = next(i for i in result["items"] if i["id"] == "entry-3")
        assert item["pic"] is None

    def test_missing_local_pic_falls_back_to_remote_image(self, tmp_path, db):
        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        _insert(db, id="entry-1", title="t",
                pic="/static/archives/entry-1/cover.jpg",
                images_json=json.dumps(["https://img.remote/1.jpg"]),
                summary=json.dumps({}))
        result = library.list_analyses(db, archive_dir=archive_dir)
        item = next(i for i in result["items"] if i["id"] == "entry-1")
        assert item["pic"] == "https://img.remote/1.jpg"

    def test_missing_local_pic_falls_back_to_archive_cover(self, tmp_path, db):
        archive_dir = tmp_path / "archives"
        (archive_dir / "entry-1").mkdir(parents=True)
        (archive_dir / "entry-1" / "cover.webp").write_bytes(b"img")
        _insert(db, id="entry-1", title="t",
                pic="/static/archives/entry-1/cover.jpg",
                archive_json=json.dumps({"cover": "/static/archives/entry-1/cover.webp"}),
                summary=json.dumps({}))
        result = library.list_analyses(db, archive_dir=archive_dir)
        item = next(i for i in result["items"] if i["id"] == "entry-1")
        assert item["pic"] == "/static/archives/entry-1/cover.webp"

    def test_missing_local_pic_skips_missing_fallback(self, tmp_path, db):
        """A fallback that is itself a missing local file is skipped in favor
        of the next remote candidate."""
        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        _insert(db, id="entry-1", title="t",
                pic="/static/archives/entry-1/cover.jpg",
                archive_json=json.dumps({"cover": "/static/archives/entry-1/missing.png"}),
                images_json=json.dumps(["https://img.remote/1.jpg"]),
                summary=json.dumps({}))
        result = library.list_analyses(db, archive_dir=archive_dir)
        item = next(i for i in result["items"] if i["id"] == "entry-1")
        assert item["pic"] == "https://img.remote/1.jpg"

    def test_existing_local_pic_kept(self, tmp_path, db):
        archive_dir = tmp_path / "archives"
        (archive_dir / "entry-1").mkdir(parents=True)
        (archive_dir / "entry-1" / "cover.jpg").write_bytes(b"img")
        _insert(db, id="entry-1", title="t",
                pic="/static/archives/entry-1/cover.jpg",
                summary=json.dumps({}))
        result = library.list_analyses(db, archive_dir=archive_dir)
        item = next(i for i in result["items"] if i["id"] == "entry-1")
        assert item["pic"] == "/static/archives/entry-1/cover.jpg"

    def test_missing_local_pic_no_fallback_is_none(self, tmp_path, db):
        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        _insert(db, id="entry-1", title="t",
                pic="/static/archives/entry-1/cover.jpg",
                summary=json.dumps({}))
        result = library.list_analyses(db, archive_dir=archive_dir)
        item = next(i for i in result["items"] if i["id"] == "entry-1")
        assert item["pic"] is None

    def test_remote_pic_unaffected_by_archive_dir(self, tmp_path, db):
        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        _insert(db, id="entry-1", title="t",
                pic="https://img.remote/thumb.jpg",
                summary=json.dumps({}))
        result = library.list_analyses(db, archive_dir=archive_dir)
        item = next(i for i in result["items"] if i["id"] == "entry-1")
        assert item["pic"] == "https://img.remote/thumb.jpg"

    def test_platform_inferred(self, db):
        _insert(db, id="entry-4", title="t", source_url="https://x.com/status/1",
                source="twitter", platform=None, summary=json.dumps({}))
        result = library.list_analyses(db)
        item = next(i for i in result["items"] if i["id"] == "entry-4")
        assert item["platform"] == "twitter"

    def test_content_type_defaults_to_video(self, db):
        _insert(db, id="entry-5", title="t", content_type=None, summary=json.dumps({}))
        result = library.list_analyses(db)
        item = next(i for i in result["items"] if i["id"] == "entry-5")
        assert item["content_type"] == "video"


# ---------------------------------------------------------------------------
# delete_analyses
# ---------------------------------------------------------------------------


class TestDeleteAnalyses:
    def test_empty_ids(self, tmp_path, db):
        result = library.delete_analyses([], db, tmp_path)
        assert result == {"status": "ok", "deleted": 0}

    def test_single_entry(self, tmp_path, db):
        _insert(db, id="entry-1", title="to delete", summary=json.dumps({}))
        result = library.delete_analyses(["entry-1"], db, tmp_path)
        assert result == {"status": "ok", "deleted": 1}
        with pytest.raises(library.AnalysisNotFound):
            library.load_analysis_record("entry-1", db)

    def test_chunked_more_than_500(self, tmp_path, db):
        ids = [f"id-{i}" for i in range(520)]
        for i in range(520):
            _insert(db, id=f"id-{i}", title=f"item {i}", summary=json.dumps({}))
        result = library.delete_analyses(ids, db, tmp_path / "archives")
        assert result == {"status": "ok", "deleted": 520}


# ---------------------------------------------------------------------------
# clear_all_analyses
# ---------------------------------------------------------------------------


class TestClearAllAnalyses:
    def test_clears_database_and_archive_subdirs(self, tmp_path, db):
        _insert(db, id="entry-1", title="t", summary=json.dumps({}))
        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        (archive_dir / "some-entry").mkdir()
        (archive_dir / "some-file.txt").write_text("keep me")
        result = library.clear_all_analyses(db, archive_dir)
        assert result["deleted"] > 0
        assert not (archive_dir / "some-entry").exists()
        assert (archive_dir / "some-file.txt").exists()

    def test_archive_dir_not_exists(self, tmp_path, db):
        _insert(db, id="entry-1", title="t", summary=json.dumps({}))
        archive_dir = tmp_path / "nonexistent"
        result = library.clear_all_analyses(db, archive_dir)
        assert result["deleted"] > 0

    def test_rmtree_failure_swallowed(self, monkeypatch, tmp_path, db):
        import shutil
        _insert(db, id="entry-1", title="t", summary=json.dumps({}))
        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        (archive_dir / "some-entry").mkdir()
        original_rmtree = shutil.rmtree

        def failing_rmtree(path, *args, **kwargs):
            if "some-entry" in str(path):
                raise PermissionError("access denied")
            return original_rmtree(path, *args, **kwargs)

        monkeypatch.setattr(shutil, "rmtree", failing_rmtree)
        result = library.clear_all_analyses(db, archive_dir)
        assert result["deleted"] > 0


# ---------------------------------------------------------------------------
# delete_analysis
# ---------------------------------------------------------------------------


class TestDeleteAnalysis:
    def test_not_found_raises(self, db):
        with pytest.raises(library.AnalysisNotFound):
            library.delete_analysis("nonexistent", db)

    def test_deletes_entry(self, db):
        _insert(db, id="entry-1", title="t", summary=json.dumps({}))
        library.delete_analysis("entry-1", db)
        with pytest.raises(library.AnalysisNotFound):
            library.load_analysis_record("entry-1", db)

    def test_deletes_only_record_archive_in_new_namespace(self, db, tmp_path):
        archive_dir = tmp_path / "archives"
        legacy = archive_dir / "pAb"
        legacy.mkdir(parents=True)
        legacy_file = legacy / "video.mp4"
        legacy_file.write_bytes(b"legacy")
        metadata = json.dumps({"files": [{"type": "video", "path": "/static/archives/pAb/video.mp4"}]})
        for entry_id in ("p:Ab", "pAb", "p:ab"):
            _insert(db, id=entry_id, title="t", summary="{}", archive_json=metadata)
            path = archive_dir / safe_archive_id(entry_id)
            path.mkdir()
            (path / "video.mp4").write_bytes(entry_id.encode())

        library.delete_analysis("p:Ab", db, archive_dir=archive_dir)
        assert not (archive_dir / safe_archive_id("p:Ab")).exists()
        assert library.delete_analyses(["pAb"], db, archive_dir)["deleted"] == 1
        assert not (archive_dir / safe_archive_id("pAb")).exists()
        assert legacy_file.read_bytes() == b"legacy"
        other_file = archive_dir / safe_archive_id("p:ab") / "video.mp4"
        assert other_file.read_bytes() == b"p:ab"
        assert library.load_analysis_detail("p:ab", db, archive_dir)["archive"] == json.loads(metadata)


# ---------------------------------------------------------------------------
# load_analysis_detail
# ---------------------------------------------------------------------------


class TestLoadAnalysisDetail:
    def test_full_record(self, db):
        _insert(
            db,
            id="entry-1",
            title="Test Title",
            owner="Owner",
            owner_pic="https://pic.jpg",
            description="Desc",
            pic="https://thumb.jpg",
            duration=300,
            source_url="https://x.com/status/1",
            embed_url="https://x.com/embed/1",
            source="twitter",
            platform="twitter",
            media_url="https://x.com/media/1",
            images_json=json.dumps(["https://img.jpg"]),
            plain_text="Hello world\nLine 2",
            timestamped_text="0:00 Hello world\n0:05 Line 2",
            lines_json=json.dumps([{"start": 0, "text": "Hello world"}]),
            summary=json.dumps({"keywords": ["test"]}),
            blocks_json=json.dumps([
                {"type": "image", "src": "https://img.jpg"},
                {"type": "text"},
            ]),
            archive_json=json.dumps({"path": "/data"}),
            content_type="article",
            sync_status="synced",
            sync_error=None,
            sync_platforms="feishu",
        )
        detail = library.load_analysis_detail("entry-1", db)
        assert detail["video"]["id"] == "entry-1"
        assert detail["video"]["title"] == "Test Title"
        assert detail["video"]["bvid"] == "entry-1"
        assert detail["video"]["aid"] is None
        assert detail["video"]["cid"] == 0
        assert detail["video"]["owner"] == "Owner"
        assert detail["video"]["pic"] == "https://thumb.jpg"
        assert detail["video"]["platform"] == "twitter"
        assert detail["video"]["images"] == ["https://img.jpg"]
        assert detail["video"]["sync_status"] == "synced"
        assert detail["video"]["sync_platforms"] == "feishu"
        assert detail["transcript"]["plain_text"] == "Hello world\nLine 2"
        assert detail["transcript"]["line_count"] == 1
        assert detail["transcript"]["blocks"] == [
            {"type": "image", "src": "https://img.jpg"},
            {"type": "text"},
        ]
        assert detail["summary"] == {"keywords": ["test"]}
        assert detail["archive"] == {"path": "/data"}

    def test_deduplicates_images(self, db):
        _insert(
            db,
            id="entry-1",
            images_json=json.dumps(["https://img.jpg"]),
            blocks_json=json.dumps([{"type": "image", "src": "https://img.jpg"}]),
            summary=json.dumps({}),
            plain_text="hello",
        )
        detail = library.load_analysis_detail("entry-1", db)
        assert detail["video"]["images"] == ["https://img.jpg"]

    def test_not_found_raises(self, db):
        with pytest.raises(library.AnalysisNotFound):
            library.load_analysis_detail("nonexistent", db)

    def test_platform_inferred(self, db):
        _insert(
            db,
            id="entry-1",
            source_url="https://x.com/status/1",
            source="twitter",
            platform=None,
            summary=json.dumps({}),
            plain_text="hello",
        )
        detail = library.load_analysis_detail("entry-1", db)
        assert detail["video"]["platform"] == "twitter"

    def test_missing_local_pic_falls_back_to_remote(self, tmp_path, db):
        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        _insert(db, id="entry-1",
                pic="/static/archives/entry-1/cover.jpg",
                images_json=json.dumps(["https://img.remote/1.jpg"]),
                summary=json.dumps({}), plain_text="hello")
        detail = library.load_analysis_detail("entry-1", db, archive_dir)
        assert detail["video"]["pic"] == "https://img.remote/1.jpg"

    def test_existing_local_pic_kept_in_detail(self, tmp_path, db):
        archive_dir = tmp_path / "archives"
        (archive_dir / "entry-1").mkdir(parents=True)
        (archive_dir / "entry-1" / "cover.jpg").write_bytes(b"img")
        _insert(db, id="entry-1",
                pic="/static/archives/entry-1/cover.jpg",
                summary=json.dumps({}), plain_text="hello")
        detail = library.load_analysis_detail("entry-1", db, archive_dir)
        assert detail["video"]["pic"] == "/static/archives/entry-1/cover.jpg"


# ---------------------------------------------------------------------------
# update_analysis_transcript
# ---------------------------------------------------------------------------


class TestUpdateAnalysisTranscript:
    def test_updates_transcript(self, db):
        _insert(db, id="entry-1", plain_text="old", timestamped_text="0:00 old",
                lines_json=json.dumps([]))
        library.update_analysis_transcript(
            "entry-1", "new text", "0:00 new text",
            [{"start": 0, "text": "new text"}], db,
        )
        row = library.load_analysis_record("entry-1", db)
        assert row["plain_text"] == "new text"
        assert row["timestamped_text"] == "0:00 new text"
        assert json.loads(row["lines_json"]) == [{"start": 0, "text": "new text"}]


# ---------------------------------------------------------------------------
# update_analysis_sync_status
# ---------------------------------------------------------------------------


class TestUpdateAnalysisSyncStatus:
    def test_updates_sync_status(self, db):
        _insert(db, id="entry-1", sync_status=None, sync_error=None, sync_platforms=None)
        library.update_analysis_sync_status("entry-1", "synced", None, "feishu", db)
        row = library.load_analysis_record("entry-1", db)
        assert row["sync_status"] == "synced"
        assert row["sync_error"] is None
        assert row["sync_platforms"] == "feishu"

    def test_updates_with_error(self, db):
        _insert(db, id="entry-2", sync_status=None, sync_error=None, sync_platforms=None)
        library.update_analysis_sync_status("entry-2", "error", "something broke", "notion", db)
        row = library.load_analysis_record("entry-2", db)
        assert row["sync_status"] == "error"
        assert row["sync_error"] == "something broke"


# ---------------------------------------------------------------------------
# delete_archive
# ---------------------------------------------------------------------------


class TestDeleteArchive:
    def test_empty_safe_id(self, tmp_path):
        library.delete_archive("", tmp_path)

    def test_path_not_exists(self, tmp_path):
        library.delete_archive("nonexistent", tmp_path)

    def test_removes_directory(self, tmp_path):
        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        entry = archive_dir / safe_archive_id("entry-1")
        entry.mkdir()
        (entry / "data.txt").write_text("data")
        library.delete_archive("entry-1", archive_dir)
        assert not entry.exists()

    def test_rmtree_failure_swallowed(self, tmp_path, monkeypatch):
        import shutil
        archive_dir = tmp_path / "archives"
        archive_dir.mkdir()
        entry = archive_dir / safe_archive_id("entry-1")
        entry.mkdir()
        original_rmtree = shutil.rmtree

        def failing_rmtree(path, *args, **kwargs):
            if path == entry:
                raise OSError("permission denied")
            return original_rmtree(path, *args, **kwargs)

        monkeypatch.setattr(shutil, "rmtree", failing_rmtree)
        library.delete_archive("entry-1", archive_dir)


# ---------------------------------------------------------------------------
# _loads_json
# ---------------------------------------------------------------------------


class TestLoadsJson:
    def test_none(self):
        assert library._loads_json(None, []) == []
        assert library._loads_json(None, {}) == {}

    def test_empty_string(self):
        assert library._loads_json("", []) == []
        assert library._loads_json("", {}) == {}

    def test_valid_json(self):
        assert library._loads_json('{"key": "value"}', {}) == {"key": "value"}
        assert library._loads_json("[1, 2, 3]", []) == [1, 2, 3]

    def test_invalid_json_returns_default(self):
        assert library._loads_json("not json", {}) == {}
        assert library._loads_json("{invalid}", []) == []


def test_telegram_anchored_and_gallery_label():
    assert library._platform_label_for("gallery") == "图集"
    clause, params = library._source_filter("a", "telegram")
    assert "://t.me/%" in "".join(params)
    assert "%t.me%" not in params
