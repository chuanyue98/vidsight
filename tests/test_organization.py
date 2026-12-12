import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from web.library import clear_all_analyses, delete_analysis, init_db, list_analyses
from web.organization import create_router


@pytest.fixture
def library(tmp_path):
    db = tmp_path / "library.db"
    init_db(db)
    with sqlite3.connect(db) as conn:
        conn.executemany(
            "INSERT INTO analyses (id, title, plain_text) VALUES (?, '测试', '正文 needle')",
            [("one",), ("two",), ("three",)],
        )
    conn.close()
    app = FastAPI()
    app.include_router(create_router(lambda: db))
    with TestClient(app) as client:
        yield db, client


def test_organization_combines_with_search_and_pagination(library):
    db, client = library
    assert client.get("/api/organization").json() == {"folders": [], "tags": []}
    patch = {
        "ids": ["one", "one"], "favorite": True, "pinned": True,
        "folder": " 新课程 ", "tags": [" C++ ", "C++", "100%"],
    }
    assert client.patch("/api/organization", json=patch).json() == {"updated": 1}
    init_db(db)
    for q in ("", "测试", "needle"):
        page = list_analyses(db, q=q, limit=1, sort_order="newest")
        assert page["total"] == 3
        assert page["items"][0]["id"] == "one"
        result = list_analyses(db, q=q, favorite=True, folder="新课程", tag="C++")
        assert result["total"] == 1
        item = result["items"][0]
        assert item["favorite"] is True and item["pinned"] is True
        assert item["folder"] == "新课程" and item["tags"] == ["C++", "100%"]
        if q == "needle":
            assert "needle" in item["snippet"]
        assert list_analyses(db, q=q, tag="C+")["total"] == 0
        assert list_analyses(db, q=q, favorite=False)["total"] == 2


def test_batch_preserves_unmodified_fields_and_cleans_up_on_delete(library, tmp_path):
    db, client = library
    url = "/api/organization"
    client.patch(url, json={"ids": ["one"], "tags": ["保留", "旧"], "favorite": True})
    client.patch(url, json={"ids": ["two"], "tags": ["其他"]})
    result = client.patch(url, json={
        "ids": ["one", "two"], "folder": "课程", "add_tags": ["新"], "remove_tags": ["旧"],
    })
    assert result.json() == {"updated": 2}
    assert client.get(url).json() == {"folders": ["课程"], "tags": ["保留", "其他", "新"]}
    assert list_analyses(db, favorite=True)["items"][0]["tags"] == ["保留", "新"]
    client.patch(url, json={"ids": ["one"], "folder": "", "tags": [], "favorite": False})
    assert list_analyses(db, favorite=True)["total"] == 0
    assert list_analyses(db, folder="课程")["total"] == 1
    delete_analysis("two", db)
    assert client.get(url).json() == {"folders": [], "tags": []}
    clear_all_analyses(db, tmp_path / "archives")
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM analysis_organization").fetchone()[0] == 0
    conn.close()


def test_batch_is_atomic_on_missing_ids_and_excess_tags(library):
    db, client = library
    url = "/api/organization"
    assert client.patch(url, json={"ids": ["one", "gone"], "pinned": True}).status_code == 404
    assert not any(it["pinned"] for it in list_analyses(db)["items"])
    full = [str(i) for i in range(32)]
    assert client.patch(url, json={"ids": ["two"], "tags": full}).status_code == 200
    failed = client.patch(url, json={"ids": ["one", "two"], "add_tags": ["extra"]})
    assert failed.status_code == 422
    assert list_analyses(db, tag="extra")["total"] == 0


@pytest.mark.parametrize("changes", [
    {}, {"ids": [], "favorite": True}, {"favorite": "no"}, {"pinned": None},
    {"folder": "a" * 81}, {"folder": "a\x00b"}, {"tags": ["  "]}, {"tags": ["a" * 41]},
    {"tags": [], "add_tags": ["new"]}, {"add_tags": ["a"], "remove_tags": ["a"]},
])
def test_invalid_changes_do_not_write(library, changes):
    _, client = library
    result = client.patch("/api/organization", json={"ids": ["one"], **changes})
    assert result.status_code == 422
