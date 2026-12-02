"""Tests for Task B: downloading covers to the local archive dir at ingest.

Covers three pieces:
- core.archive.archive_cover: download-or-reuse a cover image on disk.
- web.library.update_analysis_pic: persist the local cover path to the DB.
- web.analysis.AnalysisService.cover_task: background wiring between the two.
"""

from __future__ import annotations

import sqlite3
from unittest.mock import MagicMock

import pytest

from core.archive import archive_cover, safe_archive_id
from web import library
from web.analysis import AnalysisDependencies, AnalysisService


class FakeResponse:
    def __init__(self, data: bytes = b"cover-bytes"):
        self._data = data
        self._consumed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self, size=-1):
        if self._consumed:
            return b""
        self._consumed = True
        return self._data


# ---------------------------------------------------------------------------
# archive_cover
# ---------------------------------------------------------------------------


def test_archive_cover_downloads_and_returns_static_path(tmp_path, monkeypatch):
    import core.archive as core_archive

    calls = []

    def fake_urlopen(req, timeout=10):
        calls.append(req)
        return FakeResponse()

    monkeypatch.setattr(core_archive.urllib.request, "urlopen", fake_urlopen)

    result = archive_cover(
        "https://sns-webpic-qc.xhscdn.com/abc/cover.jpg?sign=xyz",
        "abc123",
        referer="https://www.xiaohongshu.com/explore/abc123",
        archive_base_dir=tmp_path,
    )

    assert result == f"/static/archives/{safe_archive_id('abc123')}/cover.jpg"
    assert (tmp_path / safe_archive_id("abc123") / "cover.jpg").read_bytes() == b"cover-bytes"
    assert len(calls) == 1
    assert calls[0].headers.get("Referer") == "https://www.xiaohongshu.com/explore/abc123"


def test_archive_cover_rejects_non_http_scheme(tmp_path, monkeypatch):
    import core.archive as core_archive

    calls = []
    monkeypatch.setattr(core_archive.urllib.request, "urlopen", lambda *a, **k: calls.append(1))

    result = archive_cover("file:///etc/passwd", "abc123", archive_base_dir=tmp_path)

    assert result is None
    assert not calls
    assert not (tmp_path / safe_archive_id("abc123")).exists()


def test_archive_cover_returns_none_on_download_error(tmp_path, monkeypatch):
    import core.archive as core_archive

    def raise_error(*a, **k):
        raise OSError("boom")

    monkeypatch.setattr(core_archive.urllib.request, "urlopen", raise_error)

    result = archive_cover("https://example.com/cover.png", "abc123", archive_base_dir=tmp_path)

    assert result is None


def test_archive_cover_skips_download_when_file_exists(tmp_path, monkeypatch):
    import core.archive as core_archive

    target_dir = tmp_path / safe_archive_id("abc123")
    target_dir.mkdir(parents=True)
    (target_dir / "cover.jpg").write_bytes(b"already-there")

    calls = []
    monkeypatch.setattr(core_archive.urllib.request, "urlopen", lambda *a, **k: calls.append(1))

    result = archive_cover("https://example.com/cover.jpg", "abc123", archive_base_dir=tmp_path)

    assert result == f"/static/archives/{safe_archive_id('abc123')}/cover.jpg"
    assert not calls


def test_archive_cover_rejects_non_allowlisted_extension(tmp_path, monkeypatch):
    import core.archive as core_archive

    monkeypatch.setattr(core_archive.urllib.request, "urlopen", lambda *a, **k: FakeResponse())

    result = archive_cover(
        "https://example.com/cover.jpg!weird_params", "abc123", archive_base_dir=tmp_path
    )

    assert result == f"/static/archives/{safe_archive_id('abc123')}/cover.jpg"
    assert (tmp_path / safe_archive_id("abc123") / "cover.jpg").read_bytes() == b"cover-bytes"


def test_archive_cover_rejects_non_image_extension(tmp_path, monkeypatch):
    import core.archive as core_archive

    monkeypatch.setattr(core_archive.urllib.request, "urlopen", lambda *a, **k: FakeResponse())

    result = archive_cover("https://example.com/img.php", "abc123", archive_base_dir=tmp_path)

    assert result == f"/static/archives/{safe_archive_id('abc123')}/cover.jpg"
    assert (tmp_path / safe_archive_id("abc123") / "cover.jpg").read_bytes() == b"cover-bytes"


def test_archive_cover_no_referer_header_when_none(tmp_path, monkeypatch):
    import core.archive as core_archive

    calls = []

    def fake_urlopen(req, timeout=10):
        calls.append(req)
        return FakeResponse()

    monkeypatch.setattr(core_archive.urllib.request, "urlopen", fake_urlopen)

    result = archive_cover("https://example.com/cover", "abc123", archive_base_dir=tmp_path)

    assert result == f"/static/archives/{safe_archive_id('abc123')}/cover.jpg"
    assert "Referer" not in calls[0].headers


# ---------------------------------------------------------------------------
# update_analysis_pic
# ---------------------------------------------------------------------------


def _insert(db_path, **cols):
    keys = list(cols.keys())
    placeholders = ", ".join("?" for _ in keys)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            f"INSERT INTO analyses ({', '.join(keys)}) VALUES ({placeholders})",
            [cols[k] for k in keys],
        )


def test_update_analysis_pic_persists_local_path(tmp_path):
    db_path = tmp_path / "lib.db"
    library.init_db(db_path)
    _insert(db_path, id="entry-1", title="t", pic="https://old-signed-url.example/cover.jpg")

    library.update_analysis_pic("entry-1", "/static/archives/entry-1/cover.jpg", db_path)

    record = library.load_analysis_record("entry-1", db_path)
    assert record["pic"] == "/static/archives/entry-1/cover.jpg"


# ---------------------------------------------------------------------------
# AnalysisService.cover_task
# ---------------------------------------------------------------------------


@pytest.fixture
def service(tmp_path):
    deps = AnalysisDependencies(
        resolve_content=MagicMock(),
        summarize_with_llm=MagicMock(),
        summarize_locally=MagicMock(),
        save_analysis=MagicMock(),
        update_archive=MagicMock(),
        update_analysis_pic=MagicMock(),
    )
    return AnalysisService(db_path=tmp_path / "lib.db", archive_dir=tmp_path / "archives", dependencies=deps)


def test_cover_task_updates_pic_when_download_succeeds(service, monkeypatch):
    monkeypatch.setattr(
        "web.analysis.archive_cover",
        lambda cover_url, external_id, referer=None, archive_base_dir=None: "/static/archives/entry-1/cover.jpg",
    )

    service.cover_task("https://example.com/cover.jpg", "https://example.com/post/1", "entry-1", "entry-1")

    service.deps.update_analysis_pic.assert_called_once_with(
        "entry-1", "/static/archives/entry-1/cover.jpg", service.db_path
    )


def test_cover_task_skips_update_when_download_fails(service, monkeypatch):
    monkeypatch.setattr(
        "web.analysis.archive_cover",
        lambda cover_url, external_id, referer=None, archive_base_dir=None: None,
    )

    service.cover_task("https://example.com/cover.jpg", "https://example.com/post/1", "entry-1", "entry-1")

    service.deps.update_analysis_pic.assert_not_called()


def test_cover_task_swallows_exceptions(service, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("network exploded")

    monkeypatch.setattr("web.analysis.archive_cover", boom)

    # Must not raise.
    service.cover_task("https://example.com/cover.jpg", "https://example.com/post/1", "entry-1", "entry-1")

    service.deps.update_analysis_pic.assert_not_called()
