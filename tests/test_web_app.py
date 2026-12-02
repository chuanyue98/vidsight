import gzip
import json
import sqlite3
from unittest.mock import MagicMock, patch

import httpx
import pytest

import web.app
from core import VideoSummaryError
from web.app import app, init_db
from web.library import AnalysisNotFound


@pytest.fixture
def test_db(tmp_path):
    db_file = tmp_path / "test_library.db"
    with patch("web.app.DB_PATH", db_file):
        init_db()
        # Keep the patch active for the whole test so save_analysis /
        # lifespan re-inits hit the same file.
        yield str(db_file)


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


# ---- infer_platform (line 153) ----

# ---- lifespan (lines 88-90) ----

@pytest.mark.anyio
async def test_lifespan():
    with patch("web.app.init_db") as mock_init, \
         patch("web.app.prepare_archive_dir") as mock_prep:
        async with web.app.lifespan(web.app.app):
            pass
    mock_init.assert_called_once()
    mock_prep.assert_called_once()


# ---- prepare_archive_dir (line 145) ----

def test_prepare_archive_dir():
    with patch("web.app.repo_prepare_archive_dir") as mock_fn:
        web.app.prepare_archive_dir()
        mock_fn.assert_called_once_with(web.app.ARCHIVE_DIR, web.app.LEGACY_ARCHIVE_DIR)


# ---- save_analysis (line 157) ----

def test_save_analysis():
    with patch("web.app.repo_save_analysis") as mock_fn:
        payload = {"video": {"id": "test"}, "transcript": {}, "summary": {}}
        web.app.save_analysis(payload)
        mock_fn.assert_called_once_with(payload, web.app.DB_PATH)


def test_infer_platform():
    assert web.app.infer_platform("https://www.bilibili.com/video/BV123") == "bilibili"
    assert web.app.infer_platform("https://x.com/user/status/1") == "twitter"
    assert web.app.infer_platform(None, "asr") == "local"
    assert web.app.infer_platform(None, None) == "unknown"


# ---- GET / (line 162) ----

@pytest.mark.anyio
async def test_index_returns_html(client):
    # web/static/ is a frontend build artifact and isn't committed to git; on a
    # dev machine without a build (or without node deps) the file is simply
    # absent. Skip instead of failing — CI builds the frontend (npm run build)
    # before pytest, so this case still really runs there.
    if not (web.app.STATIC_DIR / "index.html").exists():
        pytest.skip("前端尚未构建（web/static/index.html 不存在），先运行 npm run build")
    resp = await client.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")


# ---- GET /api/config (lines 170-171) ----

@pytest.mark.anyio
async def test_get_config_with_key(client):
    with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "sk-xxx", "ASR_API_KEY": ""}):
        resp = await client.get("/api/config")
    assert resp.status_code == 200
    data = resp.json()
    assert data["has_env_api_key"] is True
    assert data["has_env_asr_api_key"] is False
    assert "asr_hardware" in data


@pytest.mark.anyio
async def test_get_config_without_key(client):
    with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "", "DeepSeek-API_KEY": "", "ASR_API_KEY": ""}):
        resp = await client.get("/api/config")
    assert resp.status_code == 200
    data = resp.json()
    assert data["has_env_api_key"] is False
    assert data["has_env_asr_api_key"] is False
    assert "asr_hardware" in data


@pytest.mark.anyio
async def test_get_config_with_asr_key(client):
    with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "", "DeepSeek-API_KEY": "", "ASR_API_KEY": "sk-asr"}):
        resp = await client.get("/api/config")
    assert resp.status_code == 200
    data = resp.json()
    assert data["has_env_api_key"] is False
    assert data["has_env_asr_api_key"] is True
    assert "asr_hardware" in data


# ---- POST /api/analyses/{id}/resummarize (lines 181-213) ----

@pytest.mark.anyio
async def test_resummarize_llm(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        _insert_analysis(conn, "BVresummarize-llm",
                         source_url="https://bilibili.com/video/BV123",
                         duration=120, pic="http://example.com/pic.jpg",
                         description="desc")

    mock_summary = {"title": "New Summary", "overview": "Overview", "key_points": []}
    with patch("web.app.summarize_with_llm", return_value=mock_summary) as mock_llm:
        resp = await client.post(
            "/api/analyses/BVresummarize-llm/resummarize?api_key=test-key&model=deepseek-chat",
        )
    assert resp.status_code == 200
    assert resp.json()["summary"] == mock_summary
    assert mock_llm.called


@pytest.mark.anyio
async def test_resummarize_local(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        _insert_analysis(conn, "BVresummarize-local",
                         source_url="https://bilibili.com/video/BV123",
                         duration=120, pic="http://example.com/pic.jpg",
                         description="desc")

    mock_summary = {"title": "Local Summary", "overview": "Local", "key_points": []}
    with patch("web.app.summarize_locally", return_value=mock_summary) as mock_local, \
         patch.dict("os.environ", {"DEEPSEEK_API_KEY": "", "DeepSeek-API_KEY": ""}):
        resp = await client.post(
            "/api/analyses/BVresummarize-local/resummarize",
            json={},
        )
    assert resp.status_code == 200
    assert resp.json()["summary"] == mock_summary
    assert mock_local.called


@pytest.mark.anyio
async def test_resummarize_not_found(client):
    resp = await client.post("/api/analyses/nonexistent/resummarize", json={})
    assert resp.status_code == 404
    assert "未找到" in resp.json()["detail"]


@pytest.mark.anyio
async def test_resummarize_legacy_plain_text_preserves_asr_metadata(client):
    provenance = {"asr_model": "small", "asr_backend": "faster-whisper", "elapsed_seconds": 12.5}
    with sqlite3.connect(web.app.DB_PATH) as conn:
        _insert_analysis(conn, "BVnull-lines",
                         source_url="https://bilibili.com/video/BV123",
                         lines_json=None, plain_text="legacy transcript",
                         summary=json.dumps({"overview": "Old summary", **provenance}))
    with patch("web.app.summarize_locally", return_value={"overview": "Summary"}) as mock_local:
        resp = await client.post("/api/analyses/BVnull-lines/resummarize", json={"use_llm": False})
    assert resp.status_code == 200
    assert mock_local.call_args.args[1][0].text == "legacy transcript"
    saved = (await client.get("/api/analyses/BVnull-lines")).json()["summary"]
    assert {key: saved[key] for key in provenance} == provenance


@pytest.mark.anyio
async def test_resummarize_without_lines_or_plain_text_returns_400(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        _insert_analysis(conn, "BVempty-transcript", lines_json=None, plain_text="")
    resp = await client.post("/api/analyses/BVempty-transcript/resummarize", json={})
    assert resp.status_code == 400
    assert "没有可重新总结" in resp.json()["detail"]


# ---- POST /api/analyses/{id}/reanalyze, /retranscribe ----

@pytest.mark.anyio
async def test_reanalyze_not_found(client):
    resp = await client.post("/api/analyses/nonexistent/reanalyze", json={})
    assert resp.status_code == 404


@pytest.mark.anyio
async def test_reanalyze_submits_job_for_remote_platform(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        _insert_analysis(conn, "reanalyze-remote",
                         source_url="https://bilibili.com/video/BV123", platform="bilibili")
    with patch("web.app.job_manager.submit_job", return_value="job-123") as mock_submit:
        resp = await client.post("/api/analyses/reanalyze-remote/reanalyze", json={})
    assert resp.status_code == 200
    assert resp.json()["job_id"] == "job-123"
    assert mock_submit.called


@pytest.mark.anyio
async def test_reanalyze_rejects_local_upload(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        _insert_analysis(conn, "reanalyze-local",
                         source_url="my_video.mp4", platform="local")
    with patch("web.app.job_manager.submit_job") as mock_submit:
        resp = await client.post("/api/analyses/reanalyze-local/reanalyze", json={})
    assert resp.status_code == 400
    assert "本地上传" in resp.json()["detail"]
    assert not mock_submit.called


@pytest.mark.anyio
async def test_retranscribe_not_found(client):
    resp = await client.post("/api/analyses/nonexistent/retranscribe", json={})
    assert resp.status_code == 404


@pytest.mark.anyio
async def test_retranscribe_submits_job_for_remote_platform(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        _insert_analysis(conn, "retranscribe-remote",
                         source_url="https://bilibili.com/video/BV123", platform="bilibili")
    with patch("web.app.job_manager.submit_job", return_value="job-456") as mock_submit:
        resp = await client.post("/api/analyses/retranscribe-remote/retranscribe", json={})
    assert resp.status_code == 200
    assert resp.json()["job_id"] == "job-456"
    assert mock_submit.called


@pytest.mark.anyio
async def test_retranscribe_rejects_local_upload(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        _insert_analysis(conn, "retranscribe-local",
                         source_url="my_video.mp4", platform="local")
    with patch("web.app.job_manager.submit_job") as mock_submit:
        resp = await client.post("/api/analyses/retranscribe-local/retranscribe", json={})
    assert resp.status_code == 400
    assert "本地上传" in resp.json()["detail"]
    assert not mock_submit.called


# ---- POST /api/analyses/{id}/ask - edge cases (lines 226, 230, 237-238) ----

@pytest.mark.anyio
async def test_ask_question_no_context(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, owner, source, plain_text, lines_json, summary)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, ("BVask-nocontext", "Ask No Context", "Tester", "bilibili",
              "", json.dumps([]), json.dumps({"title": "S"})))

    resp = await client.post(
        "/api/analyses/BVask-nocontext/ask",
        json={"question": "hi", "api_key": "test-key"},
    )
    assert resp.status_code == 400
    assert "没有可用于问答的文本内容" in resp.json()["detail"]


@pytest.mark.anyio
async def test_ask_question_video_summary_error(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, owner, source, plain_text, lines_json, summary)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, ("BVask-error", "Ask Error", "Tester", "bilibili",
              "some content", json.dumps([]), json.dumps({"title": "S"})))

    with patch("web.app.answer_question", side_effect=VideoSummaryError("API call failed")):
        resp = await client.post(
            "/api/analyses/BVask-error/ask",
            json={"question": "why?", "api_key": "test-key"},
        )
    assert resp.status_code == 502
    assert "API call failed" in resp.json()["detail"]


@pytest.mark.anyio
async def test_ask_question_analysis_not_found_dead_code(client):
    with patch("web.app.load_analysis_detail", side_effect=AnalysisNotFound("test")):
        resp = await client.post(
            "/api/analyses/any-id/ask",
            json={"question": "hi", "api_key": "test-key"},
        )
    assert resp.status_code == 404


# ---- POST /api/analyses/{id}/sync - error path (lines 248-250) ----

@pytest.mark.anyio
async def test_sync_record_error(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, summary)
            VALUES (?, ?, ?)
        """, ("BVsync-err", "Sync Error", json.dumps({"title": "S"})))

    with patch("web.sync.sync_analysis", side_effect=Exception("Something went wrong")):
        resp = await client.post(
            "/api/analyses/BVsync-err/sync",
            json={"notion_api_key": "bad"},
        )
    assert resp.status_code == 500
    assert "笔记同步失败" in resp.json()["detail"]


# ---- POST /api/analyses/{id}/rewrite - edge cases (lines 256, 259-260, 281-282) ----

@pytest.mark.anyio
async def test_rewrite_no_api_key(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, summary)
            VALUES (?, ?, ?)
        """, ("BVrewrite-nokey", "No Key", json.dumps({"overview": "old"})))

    with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "", "DeepSeek-API_KEY": ""}):
        resp = await client.post(
            "/api/analyses/BVrewrite-nokey/rewrite",
            json={"style": "concise", "api_key": ""},
        )
    assert resp.status_code == 400
    assert "API Key" in resp.json()["detail"]


@pytest.mark.anyio
async def test_rewrite_not_found_dead_code(client):
    with patch("web.app.load_analysis_detail", side_effect=AnalysisNotFound("test")):
        resp = await client.post(
            "/api/analyses/nonexistent/rewrite",
            json={"style": "concise", "api_key": "test-key"},
        )
    assert resp.status_code == 404


@pytest.mark.anyio
async def test_rewrite_exception(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, summary)
            VALUES (?, ?, ?)
        """, ("BVrewrite-exc", "Rewrite Exc", json.dumps({"overview": "old"})))

    with patch("web.app.rewrite_summary", side_effect=Exception("Rewrite failed")):
        resp = await client.post(
            "/api/analyses/BVrewrite-exc/rewrite",
            json={"style": "concise", "api_key": "test-key"},
        )
    assert resp.status_code == 502
    assert "Rewrite failed" in resp.json()["detail"]


# ---- POST /api/analyses/{id}/proofread - edge cases (lines 288, 291-292, 296, 334-335) ----

@pytest.mark.anyio
async def test_proofread_no_api_key(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, lines_json, plain_text, timestamped_text)
            VALUES (?, ?, ?, ?, ?)
        """, ("BVproof-nokey", "No Key",
              json.dumps([{"start": 0, "end": 1, "text": "hello"}]),
              "hello", "[0-1] hello"))

    with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "", "DeepSeek-API_KEY": ""}):
        resp = await client.post(
            "/api/analyses/BVproof-nokey/proofread",
            json={"api_key": ""},
        )
    assert resp.status_code == 400
    assert "API Key" in resp.json()["detail"]


@pytest.mark.anyio
async def test_proofread_not_found_dead_code(client):
    with patch("web.app.load_analysis_detail", side_effect=AnalysisNotFound("test")):
        resp = await client.post(
            "/api/analyses/nonexistent/proofread",
            json={"api_key": "test-key"},
        )
    assert resp.status_code == 404


@pytest.mark.anyio
async def test_proofread_no_lines(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, lines_json, plain_text, timestamped_text)
            VALUES (?, ?, ?, ?, ?)
        """, ("BVproof-nolines", "No Lines",
              json.dumps([]), "", ""))

    resp = await client.post(
        "/api/analyses/BVproof-nolines/proofread",
        json={"api_key": "test-key"},
    )
    assert resp.status_code == 400
    assert "没有可校对的字幕" in resp.json()["detail"]


@pytest.mark.anyio
async def test_proofread_exception(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, lines_json, plain_text, timestamped_text)
            VALUES (?, ?, ?, ?, ?)
        """, ("BVproof-exc", "Proof Exc",
              json.dumps([{"start": 0, "end": 1, "text": "hello"}]),
              "hello", "[0-1] hello"))

    with patch("web.app.proofread_subtitles", side_effect=Exception("Proof failed")):
        resp = await client.post(
            "/api/analyses/BVproof-exc/proofread",
            json={"api_key": "test-key"},
        )
    assert resp.status_code == 502
    assert "Proof failed" in resp.json()["detail"]


# ---- POST /api/analyze/local - error paths (lines 424-425, 431-432) ----

@pytest.mark.anyio
async def test_analyze_local_exception(client):
    service_mock = MagicMock()
    service_mock.analyze_local_file = MagicMock(side_effect=Exception("something broke"))

    with patch("web.app.build_analysis_service", return_value=service_mock):
        response = await client.post(
            "/api/analyze/local",
            files={"file": ("test.mp3", b"fake", "audio/mpeg")},
        )
    assert response.status_code == 200
    body = await response.aread()
    assert "本地解析错误" in body.decode("utf-8")


@pytest.mark.anyio
async def test_analyze_local_cleanup_oserror(client):
    from pathlib import Path

    service_mock = MagicMock()

    async def fake_analyze_local_file(**kwargs):
        yield {"done": True, "payload": {"video": {"id": "local-1"}}}

    service_mock.analyze_local_file = fake_analyze_local_file

    with patch("web.app.build_analysis_service", return_value=service_mock):
        with patch.object(Path, "unlink", side_effect=OSError("permission denied")):
            response = await client.post(
                "/api/analyze/local",
                files={"file": ("test.mp3", b"fake", "audio/mpeg")},
            )
            assert response.status_code == 200
            body = await response.aread()
            assert b"done" in body


# ---- DELETE /api/analyses (line 452) ----

@pytest.mark.anyio
async def test_delete_analyses_batch(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        for i in range(3):
            conn.execute("INSERT INTO analyses (id, title) VALUES (?, ?)",
                         (f"BVbatch-{i}", f"Batch {i}"))

    resp = await client.request("DELETE", "/api/analyses", json={"ids": ["BVbatch-0", "BVbatch-1"]})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["deleted"] == 2

    resp2 = await client.get("/api/analyses")
    remaining = [item["id"] for item in resp2.json()["items"]]
    assert "BVbatch-2" in remaining
    assert "BVbatch-0" not in remaining


# ---- DELETE /api/analyses/all/clear (line 457) ----

@pytest.mark.anyio
async def test_clear_all_analyses(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("INSERT INTO analyses (id, title) VALUES (?, ?)", ("BVclear-1", "Clear 1"))
        conn.execute("INSERT INTO analyses (id, title) VALUES (?, ?)", ("BVclear-2", "Clear 2"))

    resp = await client.delete("/api/analyses/all/clear")
    assert resp.status_code == 200
    assert resp.json()["deleted"] == 2

    resp2 = await client.get("/api/analyses")
    assert resp2.json()["total"] == 0


# ---- DELETE /api/analyses/{id} - 404 (lines 476-477) ----

@pytest.mark.anyio
async def test_delete_analysis_not_found(client):
    resp = await client.delete("/api/analyses/nonexistent")
    assert resp.status_code == 404
    assert "未找到" in resp.json()["detail"]


# ---- GET /api/analyses/{id}/export/markdown (lines 494-498) ----

@pytest.mark.anyio
async def test_export_markdown_success(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, owner, source, plain_text, lines_json, summary)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, ("BVmd", "Markdown Test", "Tester", "bilibili", "content",
              json.dumps([{"start": 0, "end": 1, "text": "hello"}]),
              json.dumps({"title": "Summary", "overview": "Test", "key_points": ["p1"],
                          "chapter_outline": [], "keywords": ["k1"], "action_items": []})))

    resp = await client.get("/api/analyses/BVmd/export/markdown")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/markdown")
    body = resp.content.decode("utf-8")
    assert "Markdown Test" in body


@pytest.mark.anyio
async def test_export_markdown_not_found(client):
    with patch("web.app.load_analysis_detail", return_value=None):
        resp = await client.get("/api/analyses/nonexistent/export/markdown")
    assert resp.status_code == 404


# ---- GET /api/analyses/{id}/export/srt (lines 503-507) ----

@pytest.mark.anyio
async def test_export_srt_success(client):
    with sqlite3.connect(web.app.DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (id, title, owner, source, plain_text, lines_json, summary)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, ("BVsrt", "SRT Test", "Tester", "bilibili", "hello world",
              json.dumps([{"start": 1.5, "end": 4.2, "text": "hello world"}]),
              json.dumps({"title": "Summary"})))

    resp = await client.get("/api/analyses/BVsrt/export/srt")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    body = resp.content.decode("utf-8")
    assert "1" in body


@pytest.mark.anyio
async def test_export_srt_no_transcript(client):
    with patch("web.app.load_analysis_detail", return_value={"video": {"title": "test"}}):
        resp = await client.get("/api/analyses/nonexistent/export/srt")
    assert resp.status_code == 404
    assert "未找到字幕记录" in resp.json()["detail"]


# ---- GET /api/analyses/{id}/export/vtt - 404 (line 514) ----

@pytest.mark.anyio
async def test_export_vtt_no_transcript(client):
    with patch("web.app.load_analysis_detail", return_value={"video": {"title": "test"}}):
        resp = await client.get("/api/analyses/nonexistent/export/vtt")
    assert resp.status_code == 404
    assert "未找到" in resp.json()["detail"]


# ---- GET /api/analyses/{id}/export/text - 404 (line 523) ----

@pytest.mark.anyio
async def test_export_text_no_transcript(client):
    with patch("web.app.load_analysis_detail", return_value={"video": {"title": "test"}}):
        resp = await client.get("/api/analyses/nonexistent/export/text")
    assert resp.status_code == 404
    assert "未找到" in resp.json()["detail"]


# ---- GET /api/media-proxy (Douyin same-origin streaming proxy) ----

_LAST_REQUEST_HEADERS: dict = {}


class _FakeUpstream:
    def __init__(self, data: bytes, headers: dict, status: int = 200):
        self._data = data
        self.headers = headers
        self.status_code = status

    async def aiter_raw(self, chunk_size: int = 65536):
        for i in range(0, len(self._data), chunk_size):
            yield self._data[i : i + chunk_size]

    async def aclose(self):
        pass


class _FakeAsyncClient:
    def __init__(self, *args, **kwargs):
        pass

    def build_request(self, method, url, headers=None):
        _LAST_REQUEST_HEADERS.clear()
        _LAST_REQUEST_HEADERS.update(headers or {})
        return object()

    async def send(self, request, stream=True):
        return _FakeUpstream(
            b"fake-video-bytes",
            {"content-type": "video/mp4", "content-length": "16"},
            status=200,
        )

    async def aclose(self):
        pass


@pytest.mark.anyio
async def test_media_proxy_rejects_unsupported_platform(client):
    resp = await client.get("/api/media-proxy?platform=youtube&id=1")
    assert resp.status_code == 400


@pytest.mark.anyio
async def test_media_proxy_rejects_non_numeric_id(client):
    resp = await client.get("/api/media-proxy?platform=douyin&id=abc")
    assert resp.status_code == 400


@pytest.mark.anyio
async def test_media_proxy_rejects_non_ascii_digit_id(client):
    # 全角数字 "１２３"（U+FF11..FF13）在 Python 的 \d 中会匹配，但 [0-9] 不会。
    resp = await client.get(
        "/api/media-proxy?platform=douyin&id=%EF%BC%91%EF%BC%92%EF%BC%93"
    )
    assert resp.status_code == 400


@pytest.mark.anyio
async def test_media_proxy_detail_failure_returns_502(client):
    with patch("web.app.fresh_play_url", side_effect=VideoSummaryError("nope")), patch(
        "web.app.httpx.AsyncClient", _FakeAsyncClient
    ):
        resp = await client.get("/api/media-proxy?platform=douyin&id=1")
    assert resp.status_code == 502


@pytest.mark.anyio
async def test_media_proxy_streams_and_passes_headers(client):
    _LAST_REQUEST_HEADERS.clear()
    with patch("web.app.fresh_play_url", return_value="https://cdn.douyin.com/x.mp4"), patch(
        "web.app.httpx.AsyncClient", _FakeAsyncClient
    ):
        resp = await client.get(
            "/api/media-proxy?platform=douyin&id=123",
            headers={"Range": "bytes=0-3"},
        )
    assert resp.status_code == 200
    assert resp.content == b"fake-video-bytes"
    assert resp.headers["content-type"] == "video/mp4"
    assert resp.headers["accept-ranges"] == "bytes"
    # Upstream request must carry Douyin context + forwarded Range.
    assert _LAST_REQUEST_HEADERS.get("Referer") == "https://www.douyin.com/"
    assert _LAST_REQUEST_HEADERS.get("Range") == "bytes=0-3"


@pytest.mark.anyio
async def test_media_proxy_preserves_encoded_body_and_length(client, monkeypatch):
    body = b"video bytes " * 16
    compressed = gzip.compress(body)

    async def send(*args, **kwargs):
        stream = httpx.ByteStream(compressed)
        return httpx.Response(
            200,
            headers={
                "Content-Type": "video/mp4",
                "Content-Encoding": "gzip",
                "Content-Length": str(len(compressed)),
            },
            stream=stream,
        )

    monkeypatch.setattr(_FakeAsyncClient, "send", send)
    with patch("web.app.fresh_play_url", return_value="https://cdn.douyin.com/x.mp4"), patch(
        "web.app.httpx.AsyncClient", _FakeAsyncClient
    ):
        response = await client.get("/api/media-proxy?platform=douyin&id=123")
    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"
    assert int(response.headers["content-length"]) == len(compressed)
    assert response.content == body


# ---- external_id persistence (so the media proxy works for reopened records) ----

@pytest.mark.anyio
async def test_sync_bad_input_statuses(client):
    missing = await client.post("/api/analyses/missing/sync", json={})
    assert missing.status_code == 404

    web.app.save_analysis({
        "video": {
            "id": "sync-existing", "title": "Title", "owner": "Owner", "description": "",
            "source_url": "", "embed_url": "", "source": "local",
        },
        "transcript": {"plain_text": "", "timestamped_text": "", "lines": []},
        "summary": {},
    })
    no_target = await client.post("/api/analyses/sync-existing/sync", json={})
    assert no_target.status_code == 400
    assert "没有配置任何同步的目标" in no_target.json()["detail"]


@pytest.mark.anyio
async def test_external_id_persisted_and_loaded(client):
    from web.library import load_analysis_detail

    web.app.save_analysis({
        "video": {
            "id": "rec1",
            "title": "T",
            "owner": "O",
            "description": "d",
            "source_url": "https://v.douyin.com/abc",
            "embed_url": "",
            "source": "douyin",
            "platform": "douyin",
            "external_id": "7312345678",
            "media_url": "https://x/1.mp4",
        },
        "transcript": {"plain_text": "hi", "timestamped_text": "hi", "lines": [], "line_count": 1},
        "summary": {"overview": "o", "key_points": [], "chapter_outline": [], "keywords": [], "action_items": []},
    })
    detail = load_analysis_detail("rec1", web.app.DB_PATH)
    assert detail["video"]["external_id"] == "7312345678"
