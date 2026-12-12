"""Offline migration and backup regressions, using only synthetic temporary libraries."""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from contextlib import closing
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from core.archive import safe_archive_id
from web import app, library


@pytest.fixture
def site():
    library.init_db(app.DB_PATH)
    with closing(TestClient(app.app)) as client:
        yield client


def _download(client):
    response = client.get("/api/backup/download?include_archives=true")
    assert response.status_code == 200, response.text[:120]
    with zipfile.ZipFile(io.BytesIO(response.content)) as package:
        manifest = json.loads(package.read("manifest.json"))
        assert int(response.headers["X-Backup-Omitted-Files"]) == manifest["omitted_files"]
    return response.content


def _merge(client, package, monkeypatch, tmp_path):
    db = tmp_path / "destination.db"
    monkeypatch.setattr(app, "DB_PATH", db)
    monkeypatch.setattr(app, "ARCHIVE_DIR", tmp_path / "destination")
    library.init_db(db)
    preview = client.post("/api/backup/preview", content=package)
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    restored = client.post(
        "/api/backup/restore?confirm=true",
        content=package,
        headers={"X-Backup-Token": plan.pop("token")},
    )
    assert restored.json() == plan
    return plan


def test_shared_directory_exports_only_explicit_media_and_rewrites_snapshot(
    site, monkeypatch, tmp_path
):
    root = app.ARCHIVE_DIR / "pAb"
    root.mkdir(parents=True)
    link = "/static/archives/pAb/"
    for name in (
        "video.mp4",
        "video.danmaku.xml",
        "cover.jpg",
        "image_1.png",
        "image_2.webp",
        "image_3.jpg",
        "image_4.jpg",
        "audio.mp3",
    ):
        (root / name).write_bytes(name.encode())
    (root / "image_9.jpg").write_bytes(b"unrelated file bytes")
    archive = {
        "files": [
            {"type": "video", "path": link + "video.mp4"},
            {"type": "danmaku", "path": link + "video.danmaku.xml"},
        ],
        "cover": link + "cover.jpg",
        "images": [link + "image_1.png"],
        "image_map": {"https://example.org/remote": link + "image_2.webp"},
    }
    original = app.DB_PATH
    with closing(sqlite3.connect(original)) as db, db:
        db.execute(
            """INSERT INTO analyses(id, pic, archive_json, images_json, blocks_json, plain_text)
                      VALUES ('p:Ab',?,?,?,?,?)""",
            (
                link + "cover.jpg",
                json.dumps(archive),
                json.dumps([link + "image_3.jpg"]),
                json.dumps([{"type": "image", "src": link + "image_4.jpg"}]),
                link + "image_9.jpg",
            ),
        )
        db.execute("INSERT INTO analyses(id, media_url) VALUES ('pAb',?)", (link + "audio.mp3",))
    package = _download(site)
    assert b"unrelated file bytes" not in package
    with closing(sqlite3.connect(original)) as db:
        assert (
            db.execute("SELECT pic FROM analyses WHERE id='p:Ab'").fetchone()[0]
            == link + "cover.jpg"
        )
    assert (root / "cover.jpg").is_file()
    plan = _merge(site, package, monkeypatch, tmp_path)
    assert plan["files"] == 8 and plan["omitted_files"] == 0
    owner = safe_archive_id("p:Ab")
    new = f"/static/archives/{owner}/"
    detail = library.load_analysis_detail("p:Ab", app.DB_PATH, app.ARCHIVE_DIR)
    assert detail["archive"] == json.loads(json.dumps(archive).replace(link, new))
    assert detail["video"]["pic"] == new + "cover.jpg"
    assert detail["video"]["images"] == [new + "image_3.jpg", new + "image_4.jpg"]
    assert detail["transcript"]["blocks"][0]["src"] == new + "image_4.jpg"
    assert detail["transcript"]["plain_text"] == link + "image_9.jpg"
    assert not (app.ARCHIVE_DIR / "pAb").exists()
    assert not (app.ARCHIVE_DIR / owner / "audio.mp3").exists()
    assert (app.ARCHIVE_DIR / owner / "video.mp4").read_bytes() == b"video.mp4"
    other = app.ARCHIVE_DIR / safe_archive_id("pAb")
    assert [path.name for path in other.iterdir()] == ["audio.mp3"]


def test_missing_conflicting_and_unsafe_references_reported_not_packaged(
    site, monkeypatch, tmp_path
):
    folder = safe_archive_id("p:a")
    for name in ("pa", "other", safe_archive_id("other"), folder):
        directory = app.ARCHIVE_DIR / name
        directory.mkdir(parents=True)
        (directory / "cover.jpg").write_bytes(b"current" if name == folder else b"unrelated bytes")
    links = [
        f"/static/archives/{suffix}"
        for suffix in (
            "pa/cover.jpg",
            "pa/image_4.png",
            "other/cover.jpg",
            f"{safe_archive_id('other')}/cover.jpg",
            "pa/../other/cover.jpg",
            "pa/%2e%2e/other/cover.jpg",
            "pa/cover.jpg:stream",
            "pa/cover.html",
        )
    ]
    with closing(sqlite3.connect(app.DB_PATH)) as db, db:
        db.execute(
            "INSERT INTO analyses(id, pic, images_json) VALUES ('p:a',?,?)",
            (links[0], json.dumps(links)),
        )
    package = _download(site)
    assert b"unrelated bytes" not in package
    with zipfile.ZipFile(io.BytesIO(package)) as data:
        assert json.loads(data.read("manifest.json"))["omitted_files"] == len(links)
        assert data.read(f"archives/{folder}/cover.jpg") == b"current"
    plan = _merge(site, package, monkeypatch, tmp_path)
    assert plan["files"] == 1 and plan["omitted_files"] == len(links)


def test_legacy_missing_root_and_old_v1_package_still_report_omissions(site):
    with closing(sqlite3.connect(app.DB_PATH)) as db, db:
        db.execute("INSERT INTO analyses(id, pic) VALUES ('a','/static/archives/a/cover.jpg')")
    package = _download(site)
    old = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(package)) as src, zipfile.ZipFile(old, "w") as dst:
        manifest = json.loads(src.read("manifest.json"))
        assert manifest.pop("omitted_files") == 1
        dst.writestr("manifest.json", json.dumps(manifest))
        dst.writestr("records.jsonl", src.read("records.jsonl"))
    assert site.post("/api/backup/preview", content=old.getvalue()).json()["omitted_files"] == 1


def test_two_legacy_sources_and_missing_current_url_do_not_alias(site):
    owner = safe_archive_id("github:org/repo")
    links = [f"/static/archives/{folder}/cover.jpg" for folder in ("githuborgrepo", "orgrepo")]
    for folder in ("githuborgrepo", "orgrepo"):
        directory = app.ARCHIVE_DIR / folder
        directory.mkdir(parents=True)
        (directory / "cover.jpg").write_bytes(b"conflicting")
    (directory / "image_1.jpg").write_bytes(b"conflicting")
    (directory / "image_2.jpg").write_bytes(b"explicit")
    links.extend(
        [
            f"/static/archives/{owner}/image_1.jpg",
            "/static/archives/orgrepo/image_1.jpg",
            "/static/archives/orgrepo/image_2.jpg",
        ]
    )
    with closing(sqlite3.connect(app.DB_PATH)) as db, db:
        db.execute(
            "INSERT INTO analyses(id, external_id, images_json) VALUES (?,?,?)",
            ("github:org/repo", "org/repo", json.dumps(links)),
        )
    package = _download(site)
    assert b"conflicting" not in package
    with zipfile.ZipFile(io.BytesIO(package)) as data:
        assert json.loads(data.read("manifest.json"))["omitted_files"] == 4
        assert data.read(f"archives/{owner}/image_2.jpg") == b"explicit"


def test_legacy_hardlink_is_rejected_only_if_referenced(site, tmp_path):
    directory = app.ARCHIVE_DIR / "ab"
    directory.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.write_bytes(b"not a media file")
    (directory / "cover.jpg").hardlink_to(outside)
    with closing(sqlite3.connect(app.DB_PATH)) as db, db:
        db.execute("INSERT INTO analyses(id) VALUES ('a:b')")
    assert b"not a media file" not in _download(site)
    with closing(sqlite3.connect(app.DB_PATH)) as db, db:
        db.execute("UPDATE analyses SET pic='/static/archives/ab/cover.jpg'")
    assert site.get("/api/backup/download?include_archives=true").status_code == 400


def test_merged_old_record_does_not_shadow_newer_reusable_record(site, monkeypatch, tmp_path):
    url = "https://example.org/article"
    with closing(sqlite3.connect(app.DB_PATH)) as db, db:
        db.execute(
            "INSERT INTO analyses(id, source_url, created_at, summary) VALUES (?,?,?,?)",
            ("old", url, "2025-01-01T11:00:00+08:00", '{"overview":"old"}'),
        )
    package = _download(site)
    dest = tmp_path / "destination.db"
    library.init_db(dest)
    with closing(sqlite3.connect(dest)) as db, db:
        db.executemany(
            "INSERT INTO analyses(id, source_url, created_at, summary) VALUES (?,?,?,?)",
            [
                ("local", url + "/", "2025-01-01 07:00:00", '{"bullets":["kept"]}'),
                ("bad", url, "2025-02-03 00:00:00", '{"summary_text":"摘要生成失败"}'),
                ("raw", url, "2025-01-02 00:00:00", '{"mode":"raw"}'),
            ],
        )
    assert _merge(site, package, monkeypatch, tmp_path)["added"] == 1
    assert library.find_reusable_analysis(url, dest)["id"] == "local"
    assert library.find_existing_record_by_url(url, dest)["id"] == "raw"


@pytest.mark.parametrize(
    "legacy, expected",
    [
        ({"summary": "旧版摘要"}, {"overview": "旧版摘要"}),
        ({"summary_text": "说明"}, {"overview": "说明"}),
        ({"key_points": ["一"]}, {"key_points": ["一"]}),
        ({"bullets": "一\n二"}, {"key_points": ["一", "二"]}),
        ({"key_takeaways": ["重点"]}, {"key_points": ["重点"]}),
        (
            {"chapters": [["01:02", "开场"]]},
            {"chapter_outline": [{"title": "开场", "timestamp": "01:02", "summary": ""}]},
        ),
        (
            {"outline": ["开场"]},
            {"chapter_outline": [{"title": "开场", "timestamp": "", "summary": ""}]},
        ),
        (
            {"chapter_outline": [{"summary": "背景"}]},
            {"chapter_outline": [{"title": "", "timestamp": "", "summary": "背景"}]},
        ),
    ],
)
def test_legacy_history_is_restorable_via_encoded_slash(site, legacy, expected):
    entry = "github:org/repo"
    endpoint = "/api/analyses/" + quote(entry, safe="") + "/versions"
    with closing(sqlite3.connect(app.DB_PATH)) as db, db:
        db.execute("INSERT INTO analyses(id, summary) VALUES (?,?)", (entry, json.dumps(legacy)))
        db.execute("UPDATE analyses SET summary=?", ('{"overview":"new"}',))
    (version,) = site.get(endpoint).json()["items"]
    for key, value in expected.items():
        assert version["summary"][key] == value
    assert site.post(f"{endpoint}/{version['id']}/restore").is_success
    assert library.load_analysis_detail(entry, app.DB_PATH)["summary"] == version["summary"]
    assert site.get(endpoint).json()["items"][0]["summary"] == {"overview": "new"}


def test_invalid_summaries_cannot_displace_history_or_be_restored(site):
    invalid = [
        {"summary": "摘要生成失败：bad"},
        {"overview": "x", "mode": "raw"},
        {"summary_text": "x", "status": "failed"},
        {"overview": "x", "error": "bad"},
        {"overview": "x", "raw": None},
        {"title": "only"},
        {"key_points": ["  ", None]},
        {"chapters": [[], {}, 123]},
        {"overview": "", "bullets": ["x"]},
    ]
    with closing(sqlite3.connect(app.DB_PATH)) as db, db:
        db.execute("INSERT INTO analyses(id,summary) VALUES ('a',?)", ('{"summary":"kept"}',))
        for value in invalid * 3:
            db.execute("UPDATE analyses SET summary=?", (json.dumps(value),))
        db.execute("UPDATE analyses SET summary=?", ('{"overview":"new"}',))
        assert db.execute("SELECT COUNT(*) FROM summary_history").fetchone() == (1,)
        bad = db.execute(
            "INSERT INTO summary_history(analysis_id,summary) VALUES ('a',?)",
            (json.dumps(invalid[0]),),
        ).lastrowid
    url = "/api/analyses/a/versions"
    (version,) = site.get(url).json()["items"]
    assert version["summary"]["overview"] == "kept"
    assert site.post(f"{url}/{bad}/restore").status_code == 400
    assert library.load_analysis_detail("a", app.DB_PATH)["summary"] == {"overview": "new"}


def test_existing_trigger_upgraded_atomically_once_and_history_retained(site):
    path = app.DB_PATH
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP TRIGGER summary_history_save")
        db.execute("""CREATE TRIGGER summary_history_save AFTER UPDATE OF summary ON analyses
                      WHEN json_type(OLD.summary,'$.overview')='text'
                      BEGIN INSERT INTO summary_history(analysis_id,summary) VALUES(OLD.id, OLD.summary); END""")
        db.execute("INSERT INTO analyses(id,summary) VALUES ('a',?)", ('{"bullets":["first"]}',))
        db.execute(
            "INSERT INTO summary_history(analysis_id,summary) VALUES ('a',?)",
            ('{"summary":"before"}',),
        )
    library.init_db(path)
    library.init_db(path)
    (snapshot,) = path.parent.glob(f"{path.name}.pre-*.sqlite3")
    with closing(sqlite3.connect(snapshot)) as db:
        assert db.execute("SELECT summary FROM summary_history").fetchone() == (
            '{"summary":"before"}',
        )
    library.update_analysis_summary("a", {"overview": "current"}, path)
    first, second = site.get("/api/analyses/a/versions").json()["items"]
    assert first["summary"]["key_points"] == ["first"]
    assert second["summary"]["overview"] == "before"
