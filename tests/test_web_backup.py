from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import stat
import zipfile
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.archive import safe_archive_id
from web import backup
from web.library import init_db


def _site(root: Path):
    db = root / "library.db"
    archives = root / "archives"
    init_db(db)
    app = FastAPI()
    app.include_router(backup.create_backup_router(lambda: db, lambda: archives))
    return TestClient(app), db, archives


def _seed(conn, entry="first", title="原始记录"):
    conn.execute(
        """INSERT INTO analyses (id,title,summary,plain_text,category,sync_status,sync_error,sync_platforms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            entry,
            title,
            '{"overview":"内容"}',
            "正文",
            "本地",
            "ok",
            "private-error",
            "private-platform",
        ),
    )
    conn.execute(
        "INSERT INTO analysis_organization VALUES (?,1,1,?,?)", (entry, "读书", '["标签"]')
    )
    conn.execute(
        "INSERT INTO summary_history (analysis_id,summary) VALUES (?,?)",
        (entry, '{"overview":"历史摘要"}'),
    )
    conn.execute(
        "INSERT INTO analysis_sync_links VALUES (?,?,?,?,?)",
        (entry, "note", "secret-dest", "secret-hash", "secret-url"),
    )
    conn.commit()


def _download(client, include=True):
    response = client.get("/api/backup/download", params={"include_archives": include})
    assert response.status_code == 200, response.text[:200]
    assert response.headers["content-type"] == "application/zip"
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["cache-control"] == "no-store"
    return response.content


def _preview(client, package):
    response = client.post("/api/backup/preview", content=package)
    assert response.status_code == 200, response.text
    return response.json()


def _restore(client, package, token, confirm=True):
    return client.post(
        "/api/backup/restore",
        params={"confirm": confirm},
        content=package,
        headers={"X-Backup-Token": token},
    )


@pytest.fixture
def source(tmp_path):
    client, db, archives = _site(tmp_path / "source")
    with closing(sqlite3.connect(db)) as conn:
        _seed(conn)
    directory = archives / safe_archive_id("first")
    directory.mkdir(parents=True)
    (directory / "video.mp4").write_bytes(b"video")
    (directory / "cover.jpg").write_bytes(b"cover")
    (directory / "video.mp4.part").write_bytes(b"unfinished")
    (archives / "unrelated.txt").write_bytes(b"secret")
    return client, db, archives


def test_future_version_after_preview_blocks_restore_and_media(source, tmp_path):
    package = _download(source[0])
    dst, db, archives = _site(tmp_path / "dest")
    token = _preview(dst, package)["token"]
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA user_version=900")
    assert _restore(dst, package, token).status_code == 409
    assert dst.post("/api/backup/preview", content=package).status_code == 409
    assert dst.get("/api/backup/download").status_code == 409
    assert not (archives / safe_archive_id("first")).exists()
    with closing(sqlite3.connect(db)) as conn:
        assert not conn.execute("SELECT id FROM analyses").fetchall()


def test_wal_snapshot_merge_preserves_content_and_skips_sync(source, tmp_path):
    client, db, archives = source
    other = archives / safe_archive_id("second")
    other.mkdir()
    (other / "video.mp4").write_bytes(b"old")
    with closing(sqlite3.connect(db)) as writer:
        _seed(writer, "second")
        writer.execute("UPDATE analyses SET title='pending' WHERE id='first'")
        package = _download(client)
    assert b"pending" not in package and b"private-" not in package and b"secret" not in package
    assert b"unfinished" not in package
    dst, db, archives = _site(tmp_path / "dest")
    with closing(sqlite3.connect(db)) as conn:
        _seed(conn, "second", "保留已有")
    first = archives / safe_archive_id("first")
    first.mkdir(parents=True)
    (first / "cover.jpg").write_bytes(b"local")
    plan = _preview(dst, package)
    assert (plan["records"], plan["added"], plan["skipped"]) == (2, 1, 1)
    assert (plan["files"], plan["skipped_files"]) == (1, 2)
    assert not (first / "video.mp4").exists()
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT id FROM analyses").fetchall() == [("second",)]
    response = _restore(dst, package, plan.pop("token"))
    assert response.status_code == 200 and response.json() == plan
    assert (first / "cover.jpg").read_bytes() == b"local"
    assert (first / "video.mp4").read_bytes() == b"video"
    assert not (archives / safe_archive_id("second")).exists()
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute(
            "SELECT title, sync_status, sync_error, sync_platforms FROM analyses ORDER BY id"
        ).fetchall() == [
            ("原始记录", None, None, None),
            ("保留已有", "ok", "private-error", "private-platform"),
        ]
        assert conn.execute("SELECT analysis_id FROM analysis_sync_links").fetchall() == [
            ("second",)
        ]
        assert conn.execute(
            "SELECT * FROM analysis_organization WHERE analysis_id='first'"
        ).fetchone() == ("first", 1, 1, "读书", '["标签"]')
        assert conn.execute(
            "SELECT analysis_id,summary FROM summary_history ORDER BY version_id"
        ).fetchall() == [
            ("second", '{"overview":"历史摘要"}'),
            ("first", '{"overview":"历史摘要"}'),
        ]
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='analyses_fts'").fetchone():
            assert conn.execute(
                "SELECT title FROM analyses_fts WHERE analyses_fts MATCH '原始记录'"
            ).fetchone() == ("原始记录",)
    assert _preview(dst, package)["added"] == 0


def test_no_archives_raw_zip_confirmation_and_stale_plan(source, tmp_path, monkeypatch):
    client, _, _ = source
    package = _download(client, False)
    with zipfile.ZipFile(io.BytesIO(package)) as data:
        assert set(data.namelist()) == {"manifest.json", "records.jsonl"}
    dst, db, archives = _site(tmp_path / "dest")
    token = _preview(dst, package)["token"]
    assert _restore(dst, package, token, False).status_code == 400
    assert _restore(dst, package, "").status_code == 400
    assert _restore(dst, _download(client), token).status_code == 409
    with monkeypatch.context() as patch:
        patch.setattr(backup, "_TOKEN_LIFE", -1)
        assert _restore(dst, package, token).status_code == 409
    with closing(sqlite3.connect(db)) as conn:
        _seed(conn)
    assert _restore(dst, package, token).status_code == 409
    assert not archives.exists()
    other, _, other_archives = _site(tmp_path / "other")
    assert _restore(other, package, _preview(other, package)["token"]).status_code == 200
    assert not other_archives.exists()


def _rewrite(
    package,
    *,
    new_name=None,
    symlink=False,
    mutate_row=None,
    checksum=True,
    compression=zipfile.ZIP_STORED,
):
    result = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(package)) as src,
        zipfile.ZipFile(result, "w", compression=compression) as dest,
    ):
        manifest = json.loads(src.read("manifest.json"))
        for key in src.namelist():
            if key == "manifest.json":
                continue
            data = src.read(key)
            if mutate_row and key == "records.jsonl":
                row = json.loads(data)
                mutate_row(row)
                data = json.dumps(row).encode()
                if checksum:
                    manifest["sha256"][key] = hashlib.sha256(data).hexdigest()
            if key.endswith("video.mp4") and new_name:
                manifest["sha256"][new_name] = manifest["sha256"].pop(key)
                key = new_name
            if symlink and key.endswith("video.mp4"):
                key = zipfile.ZipInfo(key)
                key.external_attr = (stat.S_IFLNK | 0o777) << 16
            dest.writestr(key, data)
        dest.writestr("manifest.json", json.dumps(manifest))
    return result.getvalue()


@pytest.mark.parametrize(
    "name",
    [
        "../outside",
        "/absolute",
        "C:/outside",
        r"archives\..\out",
        "library.sqlite",
        f"archives/{safe_archive_id('other')}/video.mp4",
        f"archives/{safe_archive_id('first')}/../outside",
        f"archives/{safe_archive_id('first')}/CON.danmaku.xml",
        f"archives/{safe_archive_id('first')}/image_0.jpg:stream",
        f"archives/{safe_archive_id('first')}/cover.html",
        f"archives/{safe_archive_id('first')}/cover.JPG",
    ],
)
def test_unsafe_paths_rejected_even_with_updated_digest(source, name):
    client, _, _ = source
    bad = _rewrite(_download(client), new_name=name)
    assert client.post("/api/backup/preview", content=bad).status_code == 400


def test_invalid_packages_are_rejected(source, tmp_path):
    package = _download(source[0])
    dst, db, archives = _site(tmp_path / "dest")
    invalid = [
        b"not a zip",
        package[:-1],
        _rewrite(package, symlink=True),
        _rewrite(package, compression=zipfile.ZIP_DEFLATED),
        _rewrite(package, mutate_row=lambda r: r.update(sync_status="ok")),
        _rewrite(package, mutate_row=lambda r: r.update(title="changed"), checksum=False),
        _rewrite(package, mutate_row=lambda r: r.update(summary="invalid")),
        _rewrite(package, mutate_row=lambda r: r.update(summary='{"overview":NaN}')),
        _rewrite(package, mutate_row=lambda r: r.update(lines_json="[false]")),
        _rewrite(package, mutate_row=lambda r: r.update(archive_json='{"images":[{}]}')),
        _rewrite(package, mutate_row=lambda r: r["organization"].update(tags_json="[false]")),
    ]
    for bad in invalid:
        assert dst.post("/api/backup/preview", content=bad).status_code == 400
    with closing(sqlite3.connect(db)) as conn:
        assert not conn.execute("SELECT * FROM analyses").fetchall()
    assert not archives.exists()


def test_stream_and_entry_limits(source, monkeypatch):
    client = source[0]
    package = _download(client)
    for key in ("_MAX_DATA", "_MAX_LINE", "_MAX_MEDIA", "_MAX_MANIFEST", "_MAX_RECORDS"):
        with monkeypatch.context() as patch:
            patch.setattr(backup, key, 0)
            assert client.post("/api/backup/preview", content=package).status_code == 413
            assert client.get("/api/backup/download?include_archives=true").status_code == 413
    monkeypatch.setattr(backup, "_MAX_PACKAGE", len(package) - 1)
    assert client.post("/api/backup/preview", content=package).status_code == 413
    assert (
        client.post("/api/backup/preview", content=iter([package[:10], package[10:]])).status_code
        == 413
    )


def test_write_failure_rolls_back_without_deleting_existing_files(source, tmp_path, monkeypatch):
    package = _download(source[0])
    dst, db, archives = _site(tmp_path / "dest")
    first = archives / safe_archive_id("first")
    first.mkdir(parents=True)
    original = first / "image_0.jpg"
    original.write_bytes(b"original")
    token = _preview(dst, package)["token"]
    copy = backup.shutil.copyfileobj
    calls = []

    def fail_second(src, dest, length):
        calls.append(dest.name)
        copy(src, dest, length)
        if len(calls) == 2:
            raise OSError("full")

    monkeypatch.setattr(backup.shutil, "copyfileobj", fail_second)
    assert _restore(dst, package, token).status_code == 409
    assert (
        len(calls) == 2
        and list(first.iterdir()) == [original]
        and original.read_bytes() == b"original"
    )
    with closing(sqlite3.connect(db)) as conn:
        for table in ("analyses", "summary_history", "analysis_organization"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_reject_linked_media_on_export_and_linked_folder_on_import(source, tmp_path):
    client, _, archives = source
    package = _download(client)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = archives / safe_archive_id("first") / "image_0.jpg"
    try:
        link.symlink_to(archives / "unrelated.txt")
    except OSError:
        pytest.skip("symlinks unavailable")
    assert client.get("/api/backup/download?include_archives=true").status_code == 400
    dst, _, target = _site(tmp_path / "dest")
    target.mkdir()
    (target / safe_archive_id("first")).symlink_to(outside, target_is_directory=True)
    assert dst.post("/api/backup/preview", content=package).status_code == 400
    assert not list(outside.iterdir())
