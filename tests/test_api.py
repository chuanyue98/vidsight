import json
import sqlite3
from unittest.mock import MagicMock, patch

import httpx
import pytest

# Import the app module
import web.app
from core import SubtitleLine
from platforms.base import ContentInfo, ContentItem
from web.app import app, init_db
from web.library import delete_archive


@pytest.fixture
def test_db(tmp_path):
    db_file = tmp_path / "test_library.db"
    
    # Patch the DB_PATH in web.app
    with patch("web.app.DB_PATH", db_file):
        # Re-initialize the DB
        init_db()
        yield str(db_file)


def test_merge_legacy_archive_item_merges_existing_directory(tmp_path):
    source = tmp_path / "legacy" / "item"
    target = tmp_path / "data" / "item"
    source.mkdir(parents=True)
    target.mkdir(parents=True)
    (source / "video.mp4").write_bytes(b"legacy-video")
    (source / "image_0.jpg").write_bytes(b"legacy-image")
    (target / "image_0.jpg").write_bytes(b"existing-image")

    web.app.merge_legacy_archive_item(source, target)

    assert (target / "video.mp4").read_bytes() == b"legacy-video"
    assert (target / "image_0.jpg").read_bytes() == b"existing-image"
    assert not (source / "video.mp4").exists()


def test_delete_archive_ignores_empty_safe_id(tmp_path):
    archive_root = tmp_path / "archives"
    archive_root.mkdir()
    (archive_root / "keep.txt").write_text("keep", encoding="utf-8")

    delete_archive("!!!", archive_root)

    assert archive_root.exists()
    assert (archive_root / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_cleanup_asr_temp_parent_only_removes_managed_temp_dir(tmp_path):
    user_dir = tmp_path / "work"
    user_dir.mkdir()
    user_video = user_dir / "video.mp4"
    user_video.write_bytes(b"user")

    temp_dir = tmp_path / "vidsight-asr-test"
    temp_dir.mkdir()
    temp_video = temp_dir / "video.mp4"
    temp_video.write_bytes(b"temp")

    web.app.cleanup_asr_temp_parent(str(user_video))
    web.app.cleanup_asr_temp_parent(str(temp_video))

    assert user_dir.exists()
    assert not temp_dir.exists()


@pytest.fixture
async def client(test_db):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client

@pytest.mark.anyio
async def test_get_analyses_empty(client):
    response = await client.get("/api/analyses")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 0
    assert data["items"] == []

@pytest.mark.anyio
async def test_analyze_mock(client):
    # Mocking core components used in the stream
    mock_info = ContentInfo(
        title="Test Video",
        owner="Tester",
        description="Desc",
        pic="http://example.com/pic.jpg",
        duration=120,
        external_id="BV123"
    )
    mock_content = ContentItem(
        platform="bilibili",
        info=mock_info,
        source_url="https://www.bilibili.com/video/BV123",
        embed_url="https://player.bilibili.com/player.html?bvid=BV123",
        transcript=[SubtitleLine(start=0, end=1, text="Hello World")],
        transcript_source="subtitle"
    )
    
    mock_summary = {
        "title": "Summary", 
        "overview": "Overview",
        "key_points": ["Point 1"],
        "chapter_outline": [],
        "keywords": ["test"]
    }

    with patch("web.app.resolve_content", return_value=mock_content), \
         patch("web.app.summarize_with_llm", return_value=mock_summary), \
         patch("web.app.save_analysis") as mock_save:
        
        response = await client.post("/api/analyze", json={"url": "https://www.bilibili.com/video/BV123", "api_key": "test"})
        assert response.status_code == 200
        
        # Parse SSE stream
        events = []
        for line in response.iter_lines():
            if line.startswith("data: "):
                event_data = json.loads(line[6:])
                events.append(event_data)
        
        assert any(e.get("done") is True for e in events), f"Done event not found. Events: {events}"
        payload = next(e["payload"] for e in events if e.get("done"))
        # entry_id is namespaced by platform (see web.analysis.build_entry_id) so
        # cross-platform id collisions and bilibili multi-part pages can't overwrite
        # each other's record.
        assert payload["video"]["id"] == "bilibili:BV123"
        assert mock_save.called

@pytest.mark.anyio
async def test_get_analysis_detail(client):
    # Manually insert a record for testing detail view
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, owner, source, plain_text, summary)
            VALUES (?, ?, ?, ?, ?, ?)
        """, ("BV456", "Detail Test", "Tester", "bilibili", "Content", json.dumps({"title": "Summary"})))
    
    response = await client.get("/api/analyses/BV456")
    assert response.status_code == 200
    assert response.json()["video"]["title"] == "Detail Test"


@pytest.mark.anyio
async def test_library_items_include_display_metadata(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (
                id, title, owner, source_url, source, platform, media_url,
                images_json, content_type, plain_text, summary
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            "tw-article",
            "Article Test",
            "Author",
            "https://x.com/a/status/1",
            "text",
            "twitter",
            "https://x.com/a/status/1",
            json.dumps(["https://example.com/image.jpg"]),
            "article",
            "Content",
            json.dumps({"keywords": ["x"]}),
        ))

    response = await client.get("/api/analyses")
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["platform"] == "twitter"
    assert item["content_type"] == "article"
    assert item["images"] == ["https://example.com/image.jpg"]
    assert item["keywords"] == ["x"]


@pytest.mark.anyio
async def test_library_item_falls_back_to_archive_images_when_pic_missing(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (
                id, title, owner, source, plain_text, summary, archive_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            "legacy-archive-images",
            "Legacy Archive Test",
            "Tester",
            "bilibili",
            "Content",
            json.dumps({"keywords": []}),
            json.dumps({"images": ["/static/archives/x/image_0.jpg"]}),
        ))

    response = await client.get("/api/analyses")
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["pic"] == "/static/archives/x/image_0.jpg"


@pytest.mark.anyio
async def test_library_item_falls_back_to_archive_cover_before_images(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (
                id, title, owner, source, plain_text, summary, archive_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            "legacy-archive-cover",
            "Legacy Cover Test",
            "Tester",
            "bilibili",
            "Content",
            json.dumps({"keywords": []}),
            json.dumps({
                "cover": "/static/archives/y/cover.jpg",
                "images": ["/static/archives/y/image_0.jpg"],
            }),
        ))

    response = await client.get("/api/analyses")
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["pic"] == "/static/archives/y/cover.jpg"


@pytest.mark.anyio
async def test_library_item_survives_non_dict_archive_json(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (
                id, title, owner, source, plain_text, summary, archive_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            "non-dict-archive-list",
            "Non-dict Archive List Test",
            "Tester",
            "bilibili",
            "Content",
            json.dumps({"keywords": []}),
            json.dumps([]),
        ))
        conn.execute("""
            INSERT INTO analyses (
                id, title, owner, source, plain_text, summary, archive_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            "non-dict-archive-string",
            "Non-dict Archive String Test",
            "Tester",
            "bilibili",
            "Content",
            json.dumps({"keywords": []}),
            json.dumps("x"),
        ))

    response = await client.get("/api/analyses")
    assert response.status_code == 200
    items_by_id = {item["id"]: item for item in response.json()["items"]}
    assert items_by_id["non-dict-archive-list"]["pic"] is None
    assert items_by_id["non-dict-archive-string"]["pic"] is None


@pytest.mark.anyio
async def test_library_item_keeps_existing_pic_over_archive_fallback(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (
                id, title, owner, source, plain_text, summary, pic, archive_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            "has-pic-already",
            "Has Pic Test",
            "Tester",
            "bilibili",
            "Content",
            json.dumps({"keywords": []}),
            "http://example.com/existing-pic.jpg",
            json.dumps({"images": ["/static/archives/z/image_0.jpg"]}),
        ))

    response = await client.get("/api/analyses")
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["pic"] == "http://example.com/existing-pic.jpg"


@pytest.mark.anyio
async def test_ask_question(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, owner, source, plain_text, lines_json, summary)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            "BVask",
            "Ask Test",
            "Tester",
            "bilibili",
            "the sky is blue because of rayleigh scattering",
            json.dumps([]),
            json.dumps({"title": "Summary"}),
        ))

    with patch("web.app.answer_question", return_value=("因为瑞利散射。", False)) as mock_ask:
        resp = await client.post(
            "/api/analyses/BVask/ask",
            json={"question": "天空为什么是蓝色的？", "api_key": "test-key"},
        )
    assert resp.status_code == 200
    assert resp.json()["answer"] == "因为瑞利散射。"
    assert resp.json()["truncated"] is False
    assert mock_ask.called

    # Empty question is rejected.
    bad = await client.post("/api/analyses/BVask/ask", json={"question": "  ", "api_key": "test-key"})
    assert bad.status_code == 400

    # Missing API key is rejected before any model call (force env keys empty
    # so the server-side fallback doesn't satisfy effective_api_key()).
    with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "", "DeepSeek-API_KEY": ""}):
        no_key = await client.post("/api/analyses/BVask/ask", json={"question": "hi"})
    assert no_key.status_code == 400

    # Unknown record returns 404.
    missing = await client.post("/api/analyses/nope/ask", json={"question": "hi", "api_key": "k"})
    assert missing.status_code == 404


@pytest.mark.anyio
async def test_export_text_and_vtt(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, owner, source_url, source, plain_text, lines_json, summary)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            "BVexport",
            "Export Test",
            "Tester",
            "https://www.bilibili.com/video/BVexport",
            "bilibili",
            "first line\nsecond line",
            json.dumps([{"start": 1.5, "end": 4.2, "text": "first line"}]),
            json.dumps({"title": "Summary"}),
        ))

    text_resp = await client.get("/api/analyses/BVexport/export/text")
    assert text_resp.status_code == 200
    assert text_resp.headers["content-type"].startswith("text/plain")
    body = text_resp.content.decode("utf-8")
    assert body.startswith("Export Test")
    assert "first line\nsecond line" in body

    vtt_resp = await client.get("/api/analyses/BVexport/export/vtt")
    assert vtt_resp.status_code == 200
    assert vtt_resp.headers["content-type"].startswith("text/vtt")
    assert vtt_resp.content.decode("utf-8").startswith("WEBVTT")


@pytest.mark.anyio
async def test_detail_infers_platform_for_legacy_record(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, source_url, source, plain_text, summary)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            "legacy-x",
            "Legacy X",
            "https://x.com/a/status/1",
            "text",
            "Content",
            json.dumps({"title": "Summary"}),
        ))

    response = await client.get("/api/analyses/legacy-x")
    assert response.status_code == 200
    assert response.json()["video"]["platform"] == "twitter"

@pytest.mark.anyio
async def test_delete_analysis(client):
    # Manually insert a record
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title) VALUES (?, ?)
        """, ("BV789", "To Delete"))
    
    assert (await client.get("/api/analyses/BV789")).status_code == 200
    response = await client.delete("/api/analyses/BV789")
    assert response.status_code == 200
    assert (await client.get("/api/analyses/BV789")).status_code == 404


@pytest.mark.anyio
async def test_sync_record_api(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, summary)
            VALUES (?, ?, ?)
        """, ("BVsync", "Sync Test", json.dumps({"title": "Summary"})))

    with patch("web.sync.sync_analysis", return_value={"notion": "https://notion.so/page1"}) as mock_sync:
        resp = await client.post(
            "/api/analyses/BVsync/sync",
            json={"notion_api_key": "notionkey", "notion_parent_id": "notionpage"},
        )
    assert resp.status_code == 200
    assert resp.json() == {"notion": "https://notion.so/page1"}
    assert mock_sync.called


@pytest.mark.anyio
async def test_open_and_restore_repository_named_versions(client):
    rid = "github:org/versions"
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("INSERT INTO analyses (id,title,summary) VALUES (?,?,?)",
                     (rid, "Repository", json.dumps({"overview": "Original"})))
    path = "/api/analyses/github%3Aorg%2Fversions"
    assert (await client.get(path + "/detail")).json()["video"]["id"] == rid
    saved = await client.post(path + "/rewrite/commit", json={"summary": {"overview": "New"}})
    assert saved.status_code == 200
    versions = (await client.get(path + "/versions")).json()["items"]
    restored = await client.post(path + f"/versions/{versions[0]['id']}/restore")
    assert restored.status_code == 200
    assert (await client.get(path + "/detail")).json()["summary"]["overview"] == "Original"
    assert (await client.get(path + "/export/markdown")).status_code == 200


@pytest.mark.anyio
async def test_rewrite_summary_api(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, summary)
            VALUES (?, ?, ?)
        """, ("BVrewrite", "Rewrite Test", json.dumps({"overview": "old summary"})))

    new_mock_summary = {"overview": "new summary", "key_points": ["pt"]}
    with patch("web.app.rewrite_summary", return_value=new_mock_summary) as mock_rewrite:
        resp = await client.post(
            "/api/analyses/BVrewrite/rewrite",
            json={"style": "concise", "api_key": "test-key"},
        )
    assert resp.status_code == 200
    preview = resp.json()["summary"]
    assert preview == {**new_mock_summary, "mode": "llm", "llm_model": web.app.RewriteRequest().model}
    assert resp.json()["preview"] is True
    assert mock_rewrite.called

    # A preview must never alter the saved record before confirmation.
    get_resp = await client.get("/api/analyses/BVrewrite")
    assert get_resp.status_code == 200
    assert get_resp.json()["summary"]["overview"] == "old summary"

    commit_resp = await client.post(
        "/api/analyses/BVrewrite/rewrite/commit",
        json={"summary": preview},
    )
    assert commit_resp.status_code == 200
    get_resp = await client.get("/api/analyses/BVrewrite")
    assert get_resp.json()["summary"]["overview"] == "new summary"


@pytest.mark.anyio
async def test_rewrite_commit_rejects_summary_missing_overview(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, summary)
            VALUES (?, ?, ?)
        """, ("BVrewrite2", "Rewrite Test 2", json.dumps({"overview": "old summary"})))

    for bad_summary in ({}, {"key_points": ["pt"]}, {"overview": "  "}, {"overview": 123}):
        commit_resp = await client.post(
            "/api/analyses/BVrewrite2/rewrite/commit",
            json={"summary": bad_summary},
        )
        assert commit_resp.status_code == 400

    # The malformed attempts must not have touched the saved record.
    get_resp = await client.get("/api/analyses/BVrewrite2")
    assert get_resp.json()["summary"]["overview"] == "old summary"


@pytest.mark.anyio
async def test_proofread_subtitles_api(client):
    original_lines = [{"start": 0.0, "end": 2.0, "text": "hello raw ASR text"}]
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, lines_json, plain_text, timestamped_text)
            VALUES (?, ?, ?, ?, ?)
        """, ("BVproofread", "Proofread Test", json.dumps(original_lines), "hello raw ASR text", "[00:00-00:02] hello raw ASR text"))

    corrected_lines = [{"start": 0.0, "end": 2.0, "text": "Hello, clean text."}]
    with patch("web.app.proofread_subtitles", return_value=corrected_lines) as mock_proof:
        resp = await client.post(
            "/api/analyses/BVproofread/proofread",
            json={"api_key": "test-key"},
        )
    assert resp.status_code == 200
    assert resp.json()["transcript"]["lines"] == corrected_lines
    assert "Hello, clean" in resp.json()["transcript"]["plain_text"]
    assert mock_proof.called

    # Check database was updated
    get_resp = await client.get("/api/analyses/BVproofread")
    assert get_resp.status_code == 200
    assert get_resp.json()["transcript"]["plain_text"] == "Hello, clean text."


@pytest.mark.anyio
async def test_analyze_local_passes_summary_params(client):
    captured = {}

    def fake_build_service():
        service = MagicMock()

        async def fake_analyze_local_file(**kwargs):
            captured.update(kwargs)
            yield {"done": True, "payload": {"video": {"id": "local-1"}}}

        service.analyze_local_file = fake_analyze_local_file
        return service

    with patch("web.app.build_analysis_service", side_effect=fake_build_service):
        response = await client.post(
            "/api/analyze/local",
            files={"file": ("a.mp3", b"fake-audio", "audio/mpeg")},
            data={
                "custom_prompt": "突出结论",
                "key_point_count": "6",
                "show_emoji": "true",
            },
        )
        assert response.status_code == 200
        await response.aread()

    config = captured["config"]
    assert config.custom_prompt == "突出结论"
    assert config.key_point_count == 6
    assert config.show_emoji is True


@pytest.mark.anyio
async def test_list_models_api_success(client):
    with patch("web.app.list_openai_models", return_value=["deepseek-chat", "deepseek-reasoner"]) as mock_list:
        resp = await client.post(
            "/api/models/list",
            json={"api_base": "https://api.deepseek.com/v1", "api_key": "test-key"},
        )
    assert resp.status_code == 200
    assert resp.json() == {"models": ["deepseek-chat", "deepseek-reasoner"]}
    mock_list.assert_called_once_with("https://api.deepseek.com/v1", "test-key")


@pytest.mark.anyio
async def test_list_models_api_missing_key(client):
    # Force env keys empty so a server-side DEEPSEEK_API_KEY (e.g. from a local
    # .env) doesn't satisfy effective_api_key() and mask the missing-key check.
    with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "", "DeepSeek-API_KEY": ""}):
        resp = await client.post(
            "/api/models/list",
            json={"api_base": "https://api.deepseek.com/v1", "api_key": ""},
        )
    assert resp.status_code == 400
    assert "API Key" in resp.json()["detail"]


@pytest.mark.anyio
async def test_cross_origin_write_is_rejected(client):
    # Simulates a <form> auto-submitted from an attacker-controlled page: the
    # browser attaches an Origin that doesn't match this server's Host.
    resp = await client.post(
        "/api/models/list",
        json={"api_base": "https://api.deepseek.com/v1", "api_key": "k"},
        headers={"origin": "https://evil.example"},
    )
    assert resp.status_code == 403


@pytest.mark.anyio
async def test_null_origin_write_is_rejected(client):
    # Sandboxed iframes / data: URIs send the literal header "Origin: null" --
    # urlparse("null").netloc is "", so this must not be treated as "no header".
    resp = await client.post(
        "/api/models/list",
        json={"api_base": "https://api.deepseek.com/v1", "api_key": "k"},
        headers={"origin": "null"},
    )
    assert resp.status_code == 403


@pytest.mark.anyio
async def test_same_origin_write_is_not_rejected(client):
    # Origin matching this server's own Host must pass through untouched.
    with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "", "DeepSeek-API_KEY": ""}):
        resp = await client.post(
            "/api/models/list",
            json={"api_base": "https://api.deepseek.com/v1", "api_key": ""},
            headers={"origin": "http://testserver"},
        )
    assert resp.status_code != 403


@pytest.mark.anyio
async def test_write_without_origin_or_referer_is_not_rejected(client):
    # Non-browser clients (curl, the agent API) typically send neither header.
    with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "", "DeepSeek-API_KEY": ""}):
        resp = await client.post(
            "/api/models/list",
            json={"api_base": "https://api.deepseek.com/v1", "api_key": ""},
        )
    assert resp.status_code != 403


@pytest.mark.anyio
async def test_list_models_api_upstream_error(client):
    from core import VideoSummaryError
    with patch("web.app.list_openai_models", side_effect=VideoSummaryError("获取模型列表失败: HTTP 401")):
        resp = await client.post(
            "/api/models/list",
            json={"api_base": "https://api.deepseek.com/v1", "api_key": "bad-key"},
        )
    assert resp.status_code == 400
    assert "HTTP 401" in resp.json()["detail"]
