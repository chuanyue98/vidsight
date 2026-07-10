import io
import json
import sqlite3
import zipfile
from unittest.mock import patch

import pytest
import httpx

import web.app
from web.app import app, init_db
from web.library import AnalysisNotFound


@pytest.fixture
def test_db(tmp_path):
    db_file = tmp_path / "test_library.db"
    with patch("web.app.DB_PATH", str(db_file)):
        init_db()
        yield str(db_file)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(test_db):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


def _insert_analysis(conn, id, **overrides):
    defaults = dict(
        id=id, title="Test", owner="Tester", source="bilibili",
        plain_text="hello",
        lines_json=json.dumps([{"start": 0, "end": 1, "text": "hello"}]),
        summary=json.dumps({"title": "Summary", "overview": "Test", "key_points": [],
                            "chapter_outline": [], "keywords": [], "action_items": []}),
    )
    defaults.update(overrides)
    cols = ", ".join(defaults.keys())
    vals = ", ".join(["?"] * len(defaults))
    conn.execute(f"INSERT INTO analyses ({cols}) VALUES ({vals})", tuple(defaults.values()))


def _make_detail(title, record_id="BV1", fmt="markdown"):
    lines = [{"start": 0, "end": 1, "text": "hello"}]
    if fmt == "srt":
        content = "1\n00:00:00,000 --> 00:00:01,000\nhello\n"
    elif fmt == "vtt":
        content = "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nhello\n"
    elif fmt == "text":
        content = f"{title}\n\nhello\n"
    else:
        content = f"# {title}\n\n**Author:** Tester\n\n---\n\n## Overview\nTest\n"

    return {
        "video": {"title": title, "owner": "Tester", "source": "bilibili", "source_url": None},
        "transcript": {"plain_text": "hello", "lines": lines, "blocks": []},
        "summary": {"title": "Summary", "overview": "Test", "key_points": [],
                    "chapter_outline": [], "keywords": [], "action_items": []},
        "archive": None,
    }


@pytest.mark.anyio
async def test_batch_export_empty_ids_returns_400(client):
    resp = await client.post("/api/analyses/export/batch", json={"ids": [], "format": "markdown"})
    assert resp.status_code == 400
    assert "请选择要导出的记录" in resp.json()["detail"]


@pytest.mark.anyio
async def test_batch_export_invalid_format_returns_400(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        _insert_analysis(conn, "BVfmt", title="Format Test")

    resp = await client.post("/api/analyses/export/batch", json={"ids": ["BVfmt"], "format": "pdf"})
    assert resp.status_code == 400
    assert "不支持的格式" in resp.json()["detail"]


@pytest.mark.anyio
async def test_batch_export_valid_ids_returns_zip(client):
    detail1 = _make_detail("Video One", "BV1")
    detail2 = _make_detail("Video Two", "BV2")
    with patch("web.app.load_analysis_detail", side_effect=lambda rid: [detail1, detail2][["BV1", "BV2"].index(rid)]):
        resp = await client.post("/api/analyses/export/batch", json={"ids": ["BV1", "BV2"], "format": "markdown"})

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    assert "vidsight_batch_export.zip" in resp.headers["content-disposition"]

    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    names = zf.namelist()
    assert "Video_One.md" in names
    assert "Video_Two.md" in names
    body1 = zf.read("Video_One.md").decode("utf-8")
    assert "Video One" in body1


@pytest.mark.anyio
async def test_batch_export_skips_missing_records(client):
    detail = _make_detail("Exists", "BVexists")
    with patch("web.app.load_analysis_detail", side_effect=lambda rid: detail if rid == "BVexists" else (_ for _ in ()).throw(AnalysisNotFound(rid))):
        resp = await client.post("/api/analyses/export/batch", json={"ids": ["BVexists", "BVmissing"], "format": "text"})
    assert resp.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    assert "Exists.txt" in zf.namelist()


@pytest.mark.anyio
async def test_batch_export_all_missing_returns_empty_zip(client):
    with patch("web.app.load_analysis_detail", side_effect=AnalysisNotFound("BVmissing")):
        resp = await client.post("/api/analyses/export/batch", json={"ids": ["BVmissing"], "format": "markdown"})
    assert resp.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    assert zf.namelist() == []


@pytest.mark.anyio
async def test_batch_export_srt_format(client):
    detail = _make_detail("SRT Video", "BVsrt", "srt")
    with patch("web.app.load_analysis_detail", return_value=detail):
        resp = await client.post("/api/analyses/export/batch", json={"ids": ["BVsrt"], "format": "srt"})
    assert resp.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    assert "SRT_Video.srt" in zf.namelist()
    assert "1" in zf.read("SRT_Video.srt").decode("utf-8")


@pytest.mark.anyio
async def test_batch_export_vtt_format(client):
    detail = _make_detail("VTT Video", "BVvtt", "vtt")
    with patch("web.app.load_analysis_detail", return_value=detail):
        resp = await client.post("/api/analyses/export/batch", json={"ids": ["BVvtt"], "format": "vtt"})
    assert resp.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    assert "VTT_Video.vtt" in zf.namelist()
    assert "WEBVTT" in zf.read("VTT_Video.vtt").decode("utf-8")
