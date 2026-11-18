import asyncio
import hashlib
import os
import sqlite3
import time
import uuid
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import web.agent as agent_module
from web.agent import JobManager, build_analysis_service, job_manager, router, verify_agent_token
from web.app import app as real_app
from web.app import project_path_from_env
from web.schemas import AnalyzeRequest


@pytest.fixture
def clean_env(monkeypatch):
    monkeypatch.delenv("VIDSIGHT_AGENT_TOKEN", raising=False)


def _fake_request(origin=None, host="127.0.0.1:8527"):
    """Minimal stand-in for a Starlette Request, just enough for the
    same-origin header check in verify_agent_token. No Origin/Referer means
    "not a browser call" (an external agent/curl client), matching how a
    real request with neither header behaves."""
    headers = {"host": host}
    if origin is not None:
        headers["origin"] = origin
    return MagicMock(headers=headers)

@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(router)
    return app

@pytest.fixture
def sync_client(app):
    with TestClient(app) as client:
        yield client

def test_imports():
    assert JobManager is not None, "JobManager class is not implemented"
    assert verify_agent_token is not None, "verify_agent_token is not implemented"
    assert router is not None, "router is not implemented"

@pytest.mark.anyio
async def test_verify_agent_token_no_env(clean_env):
    # Should not raise exception
    await verify_agent_token(_fake_request(), None)
    await verify_agent_token(_fake_request(), "Bearer some-token")

@pytest.mark.anyio
async def test_verify_agent_token_with_env(clean_env, monkeypatch):
    monkeypatch.setenv("VIDSIGHT_AGENT_TOKEN", "secret-token")

    # Valid token
    await verify_agent_token(_fake_request(), "Bearer secret-token")
    await verify_agent_token(_fake_request(), "bearer secret-token")
    await verify_agent_token(_fake_request(), "Bearer  secret-token ")

    # Missing header
    with pytest.raises(HTTPException) as exc_info:
        await verify_agent_token(_fake_request(), None)
    assert exc_info.value.status_code == 401

    # Invalid format
    with pytest.raises(HTTPException) as exc_info:
        await verify_agent_token(_fake_request(), "Basic secret-token")
    assert exc_info.value.status_code == 401

    # Incorrect token
    with pytest.raises(HTTPException) as exc_info:
        await verify_agent_token(_fake_request(), "Bearer wrong-token")
    assert exc_info.value.status_code == 401

@pytest.mark.anyio
async def test_verify_agent_token_exempts_same_origin_browser_calls(clean_env, monkeypatch):
    # A token is configured to gate external/programmatic agent access, but
    # the operator's own browser (same Origin as Host) must still be able to
    # use the web UI without knowing this server-side secret — it already has
    # unauthenticated access to every other endpoint (analyze, library, ...).
    monkeypatch.setenv("VIDSIGHT_AGENT_TOKEN", "secret-token")
    await verify_agent_token(_fake_request(origin="http://127.0.0.1:8527"), None)

    # A mismatched Origin (a browser on a *different* site) is not exempt.
    with pytest.raises(HTTPException) as exc_info:
        await verify_agent_token(_fake_request(origin="http://evil.example"), None)
    assert exc_info.value.status_code == 401

def test_job_manager_cleanup():
    jm = JobManager()
    jm._jobs = {
        "job_old_done": {
            "status": "done",
            "message": "done",
            "completed_at": time.time() - 3601,
        },
        "job_new_done": {
            "status": "done",
            "message": "done",
            "completed_at": time.time() - 100,
        },
        "job_running": {
            "status": "running",
            "message": "running",
            "completed_at": None,
        },
        "job_old_error": {
            "status": "error",
            "message": "error",
            "completed_at": time.time() - 5000,
        }
    }
    jm.clean_old_jobs()
    assert "job_old_done" not in jm._jobs
    assert "job_old_error" not in jm._jobs
    assert "job_new_done" in jm._jobs
    assert "job_running" in jm._jobs

@pytest.mark.anyio
async def test_job_manager_submit_and_run(clean_env, tmp_path):
    req = AnalyzeRequest(url="https://example.com/video")

    # Mock AnalysisService.analyze_url
    async def mock_analyze_url(config, bg_tasks):
        yield {"step": 0, "msg": "loading"}
        yield {"step": 1, "msg": "processing"}
        yield {"done": True, "payload": {"video": {"id": "test_vid_id"}}}

    mock_service = MagicMock()
    mock_service.analyze_url = mock_analyze_url

    # _run_job's completion path persists elapsed time via web.app.DB_PATH
    # (a separate concern from JobManager's own job-persistence db), so that
    # table needs to exist even though this test never touches the app.
    test_db = tmp_path / "test_library.db"
    with patch("web.agent.build_analysis_service", return_value=mock_service), \
         patch("web.app.DB_PATH", test_db):
        from web.app import init_db
        init_db()
        jm = JobManager()
        job_id = jm.submit_job(req)
        assert job_id is not None
        
        # Await the actual task directly
        task = jm._active_tasks.get(job_id)
        if task:
            await task
            
        job = jm.get_job(job_id)
        assert job is not None
        assert job["status"] == "done"
        assert job["record_id"] == "test_vid_id"
        assert job["completed_at"] is not None


def test_analyze_local_file_endpoint_cleans_up_temp_file_when_submit_job_fails(clean_env, sync_client, tmp_path):
    fake_temp = tmp_path / "upload.mp3"
    fake_temp.write_bytes(b"fake-audio")
    fake_digest = hashlib.sha256(b"fake-audio")

    async def fake_stream_upload_to_tempfile(file, limit, suffix=""):
        return fake_temp, fake_digest

    with patch.object(agent_module, "stream_upload_to_tempfile", side_effect=fake_stream_upload_to_tempfile), \
         patch.object(agent_module.job_manager, "submit_job", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError, match="boom"):
            sync_client.post(
                "/api/agent/analyze/local",
                files={"file": ("a.mp3", b"fake-audio", "audio/mpeg")},
            )

    assert not fake_temp.exists()


def test_analyze_local_file_endpoint_reuses_existing_analysis(clean_env, sync_client, tmp_path):
    from web.library import init_db

    test_db = tmp_path / "test_agent_reuse.db"
    init_db(test_db)
    audio_content = f"test-reuse-audio-{uuid.uuid4()}".encode()
    digest = hashlib.sha256(audio_content).hexdigest()
    record_id = f"local_{digest}"

    with sqlite3.connect(test_db) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO analyses (id, title, owner, platform, source, duration, summary)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (record_id, "Reused Meeting Title", "Test Author", "local", "local", 60, "{}"),
        )

    with patch("web.app.DB_PATH", test_db):
        # 1. Without force (default): should reuse
        resp = sync_client.post(
            "/api/agent/analyze/local",
            files={"file": ("meeting.mp3", audio_content, "audio/mpeg")},
            data={"force": "false"},
        )
        assert resp.status_code == 202
        data = resp.json()
        assert data.get("reused") is True
        assert data.get("record_id") == record_id
        job_id = data.get("job_id")
        job = agent_module.job_manager.get_job(job_id)
        assert job is not None
        assert job["status"] == "done"
        assert job["reused"] is True

        # 2. With force=true: should bypass reuse
        with patch.object(agent_module.job_manager, "submit_job", return_value="job-fresh"):
            resp_force = sync_client.post(
                "/api/agent/analyze/local",
                files={"file": ("meeting.mp3", audio_content, "audio/mpeg")},
                data={"force": "true"},
            )
            assert resp_force.status_code == 202
            data_force = resp_force.json()
            assert data_force.get("reused") is False
            assert data_force.get("job_id") == "job-fresh"



@pytest.mark.anyio
async def test_job_manager_persist_offloads_to_threadpool_without_losing_writes(clean_env, tmp_path):
    from web.library import load_job

    req = AnalyzeRequest(url="https://example.com/video")

    async def mock_analyze_url(config, bg_tasks):
        yield {"done": True, "payload": {"video": {"id": "test_vid_id"}}}

    mock_service = MagicMock()
    mock_service.analyze_url = mock_analyze_url

    # analysis_jobs and analyses share the same db file/schema (see
    # web.library._init_jobs, called from init_db()), matching how the real
    # app wires job_manager.configure_persistence(DB_PATH) at startup.
    test_db = tmp_path / "library.db"
    with patch("web.agent.build_analysis_service", return_value=mock_service), \
         patch("web.app.DB_PATH", test_db):
        from web.app import init_db
        init_db()

        jm = JobManager()
        jm.configure_persistence(test_db)
        job_id = jm.submit_job(req)

        task = jm._active_tasks.get(job_id)
        if task:
            await task
        # The terminal status write (_persist_now) is awaited before _run_job
        # returns, so the on-disk row must already reflect "done" the instant
        # the task completes -- no polling/grace period needed. This is the
        # regression test for the "job persists as interrupted after a crash
        # right after completion" race: if a terminal write were ever changed
        # back to fire-and-forget, this assertion would go flaky/fail again.
        persisted = load_job(job_id, test_db)

    assert persisted is not None
    assert persisted["status"] == "done"
    assert persisted["record_id"] == "test_vid_id"


@pytest.mark.anyio
async def test_job_manager_cancel_marks_running_job_cancelled(clean_env):
    req = AnalyzeRequest(url="https://example.com/video")

    async def slow_analyze_url(config, bg_tasks):
        yield {"step": 0, "msg": "loading"}
        await asyncio.sleep(60)

    mock_service = MagicMock()
    mock_service.analyze_url = slow_analyze_url
    with patch("web.agent.build_analysis_service", return_value=mock_service):
        jm = JobManager()
        job_id = jm.submit_job(req)
        await asyncio.sleep(0)
        job = await jm.cancel_job(job_id)
        assert job is not None
        assert job["status"] == "cancelled"
        with pytest.raises(asyncio.CancelledError):
            await jm._active_tasks[job_id]


@pytest.mark.anyio
async def test_cancel_after_record_saved_final_state_is_done(clean_env, tmp_path):
    """Cancel landing after the analysis record was already saved (but
    before the done event was yielded — e.g. during post-save archive or
    sync work) must leave the terminal state "done", not "cancelled".
    Otherwise the user sees "已取消", assumes nothing was imported, and
    re-parses (re-spends LLM tokens) a record that already exists."""
    req = AnalyzeRequest(url="https://example.com/video")

    async def saved_then_trailing_work(config, bg_tasks):
        yield {"saved": "test_vid_id"}
        await asyncio.sleep(60)  # post-save work gets cancelled here

    mock_service = MagicMock()
    mock_service.analyze_url = saved_then_trailing_work

    test_db = tmp_path / "library.db"
    with patch("web.agent.build_analysis_service", return_value=mock_service), \
         patch("web.app.DB_PATH", test_db):
        from web.app import init_db
        init_db()

        jm = JobManager()
        jm.configure_persistence(test_db)
        job_id = jm.submit_job(req)
        task = jm._active_tasks[job_id]
        await asyncio.sleep(0.1)  # let the "saved" event land
        job = await jm.cancel_job(job_id)
        with pytest.raises(asyncio.CancelledError):
            await task

        from web.library import load_job
        persisted = load_job(job_id, test_db)

    assert job["status"] == "done"
    assert persisted is not None
    assert persisted["status"] == "done"
    assert persisted["record_id"] == "test_vid_id"

def test_api_endpoints_no_auth(clean_env, sync_client):
    # Mock submit_job and get_job
    with patch("web.agent.job_manager.submit_job", return_value="test-job-id") as mock_submit, \
         patch("web.agent.job_manager.get_job") as mock_get:
        
        # POST analyze
        response = sync_client.post("/api/agent/analyze", json={"url": "https://example.com/video"})
        assert response.status_code == 202
        assert response.json() == {"job_id": "test-job-id", "reused": False}
        mock_submit.assert_called_once()
        
        # GET job status
        now = time.time()
        mock_get.return_value = {
            "status": "running",
            "message": "processing",
            "step": 1,
            "video": None,
            "created_at": now,
            "completed_at": None,
        }
        response = sync_client.get("/api/agent/jobs/test-job-id")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "running"
        assert data["message"] == "processing"
        assert data["step"] == 1
        assert data["video"] is None
        assert data["created_at"] == now
        assert "elapsed_seconds" in data

        # GET job done
        mock_get.return_value = {
            "status": "done",
            "message": "finished",
            "step": 2,
            "video": {"title": "t"},
            "record_id": "vid-123",
            "created_at": now - 10,
            "completed_at": now,
        }
        response = sync_client.get("/api/agent/jobs/test-job-id")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "done"
        assert data["message"] == "finished"
        assert data["step"] == 2
        assert data["video"] == {"title": "t"}
        assert data["record_id"] == "vid-123"
        assert data["elapsed_seconds"] == 10.0

        # GET job error
        mock_get.return_value = {
            "status": "error",
            "message": "failed",
            "step": None,
            "video": None,
            "error": "some error",
            "created_at": now - 5,
            "completed_at": now,
        }
        response = sync_client.get("/api/agent/jobs/test-job-id")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "error"
        assert data["message"] == "failed"
        assert data["step"] is None
        assert data["video"] is None
        assert data["error"] == "some error"
        assert data["elapsed_seconds"] == 5.0

        # GET job 404
        mock_get.return_value = None
        response = sync_client.get("/api/agent/jobs/invalid-id")
        assert response.status_code == 404
        assert response.json() == {"detail": "未找到该任务"}

def test_api_endpoints_with_auth(clean_env, sync_client, monkeypatch):
    monkeypatch.setenv("VIDSIGHT_AGENT_TOKEN", "my-secret-token")
    
    with patch("web.agent.job_manager.submit_job", return_value="test-job-id") as mock_submit:
        # 1. Test unauthorized request (missing token)
        response = sync_client.post("/api/agent/analyze", json={"url": "https://example.com/video"})
        assert response.status_code == 401
        
        # 2. Test unauthorized request (wrong token)
        response = sync_client.post(
            "/api/agent/analyze",
            json={"url": "https://example.com/video"},
            headers={"Authorization": "Bearer wrong-token"}
        )
        assert response.status_code == 401
        
        # 3. Test authorized request (valid token, case insensitive bearer)
        response = sync_client.post(
            "/api/agent/analyze",
            json={"url": "https://example.com/video"},
            headers={"Authorization": "bearer my-secret-token"}
        )
        assert response.status_code == 202
        assert response.json() == {"job_id": "test-job-id", "reused": False}
        mock_submit.assert_called_once()

@pytest.mark.anyio
async def test_job_manager_background_tasks_execution(clean_env):
    req = AnalyzeRequest(url="https://example.com/video")
    
    task_executed = False
    def dummy_background_task():
        nonlocal task_executed
        task_executed = True

    async def mock_analyze_url(config, bg_tasks):
        bg_tasks.add_task(dummy_background_task)
        yield {"step": 0, "msg": "loading"}
        yield {"done": True, "payload": {"video": {"id": "test_vid_id"}}}

    mock_service = MagicMock()
    mock_service.analyze_url = mock_analyze_url

    with patch("web.agent.build_analysis_service", return_value=mock_service):
        jm = JobManager()
        job_id = jm.submit_job(req)
        
        task = jm._active_tasks.get(job_id)
        if task:
            await task
            
        # Await spawned background tasks
        if jm._background_tasks:
            await asyncio.gather(*list(jm._background_tasks))
        assert task_executed is True


def test_app_includes_agent_router(clean_env, tmp_path):
    test_db = tmp_path / "test_library.db"
    test_archive = tmp_path / "archives"
    test_archive.mkdir(parents=True, exist_ok=True)
    
    with patch("web.app.DB_PATH", test_db), \
         patch("web.app.ARCHIVE_DIR", test_archive):
         
        from web.app import app
        with TestClient(app) as client:
            with patch("web.agent.job_manager.get_job", return_value=None):
                response = client.get("/api/agent/jobs/invalid-id")
                assert response.status_code == 404
                assert response.json() == {"detail": "未找到该任务"}


def test_project_path_from_env(tmp_path):
    # Absolute path
    abs_path = tmp_path / "abs"
    assert project_path_from_env(str(abs_path), tmp_path) == abs_path
    
    # Relative path
    rel_path = "relative/sub"
    from web.app import PROJECT_ROOT
    assert project_path_from_env(rel_path, tmp_path) == PROJECT_ROOT / rel_path
    
    # None
    assert project_path_from_env(None, tmp_path) == tmp_path


def test_build_analysis_service(tmp_path):
    test_db = tmp_path / "test_library.db"
    test_archive = tmp_path / "archives"
    
    with patch("web.app.repo_save_analysis") as mock_save_analysis, \
         patch("web.app.repo_update_archive") as mock_update_archive:
         
        with patch("web.app.DB_PATH", test_db), \
             patch("web.app.ARCHIVE_DIR", test_archive):
            service = build_analysis_service()
            assert service.db_path == test_db
            assert service.archive_dir == test_archive
            
            payload = {"test": "payload"}
            service.deps.save_analysis(payload)
            mock_save_analysis.assert_called_once_with(payload, test_db)
            
            archive_data = {"archived": True}
            service.deps.update_archive("entry-123", archive_data, test_db)
            mock_update_archive.assert_called_once_with("entry-123", archive_data, test_db)


def test_job_manager_max_jobs_env(monkeypatch):
    # Case A: Valid positive integer
    monkeypatch.setenv("VIDSIGHT_AGENT_MAX_JOBS", "5")
    jm = JobManager()
    assert jm._semaphore._value == 5
    
    # Case B: Non-positive integer
    monkeypatch.setenv("VIDSIGHT_AGENT_MAX_JOBS", "0")
    jm = JobManager()
    assert jm._semaphore._value == 2
    
    # Case C: Negative integer
    monkeypatch.setenv("VIDSIGHT_AGENT_MAX_JOBS", "-3")
    jm = JobManager()
    assert jm._semaphore._value == 2
    
    # Case D: Invalid value (ValueError)
    monkeypatch.setenv("VIDSIGHT_AGENT_MAX_JOBS", "invalid")
    jm = JobManager()
    assert jm._semaphore._value == 2


@pytest.mark.anyio
async def test_job_manager_job_removed_before_start():
    req = AnalyzeRequest(url="https://example.com/video")
    jm = JobManager()
    
    mock_service = MagicMock()
    
    with patch("web.agent.build_analysis_service", return_value=mock_service):
        job_id = jm.submit_job(req)
        if job_id in jm._jobs:
            del jm._jobs[job_id]
            
        task = jm._active_tasks.get(job_id)
        if task:
            await task
            
        assert jm.get_job(job_id) is None


@pytest.mark.anyio
async def test_job_manager_run_job_with_error_event():
    req = AnalyzeRequest(url="https://example.com/video")
    
    async def mock_analyze_url(config, bg_tasks):
        yield {"step": 0, "msg": "loading"}
        yield {"error": "failed to download"}

    mock_service = MagicMock()
    mock_service.analyze_url = mock_analyze_url

    with patch("web.agent.build_analysis_service", return_value=mock_service):
        jm = JobManager()
        job_id = jm.submit_job(req)
        
        task = jm._active_tasks.get(job_id)
        if task:
            await task
            
        job = jm.get_job(job_id)
        assert job is not None
        assert job["status"] == "error"
        assert job["error"] == "failed to download"
        assert job["completed_at"] is not None


@pytest.mark.anyio
async def test_job_manager_run_job_fallback_done():
    req = AnalyzeRequest(url="https://example.com/video")
    
    async def mock_analyze_url(config, bg_tasks):
        yield {"step": 0, "msg": "loading"}

    mock_service = MagicMock()
    mock_service.analyze_url = mock_analyze_url

    with patch("web.agent.build_analysis_service", return_value=mock_service):
        jm = JobManager()
        job_id = jm.submit_job(req)
        
        task = jm._active_tasks.get(job_id)
        if task:
            await task
            
        job = jm.get_job(job_id)
        assert job is not None
        assert job["status"] == "done"
        assert job["completed_at"] is not None


@pytest.mark.anyio
async def test_job_manager_run_job_exception():
    req = AnalyzeRequest(url="https://example.com/video")
    
    async def mock_analyze_url(config, bg_tasks):
        raise ValueError("unexpected crash")
        yield {}

    mock_service = MagicMock()
    mock_service.analyze_url = mock_analyze_url

    with patch("web.agent.build_analysis_service", return_value=mock_service):
        jm = JobManager()
        job_id = jm.submit_job(req)
        
        task = jm._active_tasks.get(job_id)
        if task:
            await task
            
        job = jm.get_job(job_id)
        assert job is not None
        assert job["status"] == "error"
        assert "unexpected crash" in job["error"]
        assert job["completed_at"] is not None


@pytest.mark.anyio
async def test_job_manager_job_removed_during_execution():
    req = AnalyzeRequest(url="https://example.com/video")
    jm = JobManager()
    
    async def mock_analyze_url(config, bg_tasks):
        yield {"step": 0, "msg": "loading"}
        if job_id in jm._jobs:
            del jm._jobs[job_id]
        yield {"step": 1, "msg": "processing"}

    mock_service = MagicMock()
    mock_service.analyze_url = mock_analyze_url

    with patch("web.agent.build_analysis_service", return_value=mock_service):
        job_id = jm.submit_job(req)
        
        task = jm._active_tasks.get(job_id)
        if task:
            await task
            
        assert jm.get_job(job_id) is None


# ==========================================================
# Integration Tests with httpx.ASGITransport and AsyncClient
# ==========================================================

@pytest.fixture(autouse=True)
def clear_job_manager():
    yield
    job_manager._jobs.clear()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        for task in list(job_manager._active_tasks.values()):
            if not task.done():
                task.cancel()
        job_manager._active_tasks.clear()
        
        for task in list(job_manager._background_tasks):
            if not task.done():
                task.cancel()
        job_manager._background_tasks.clear()

@pytest.fixture
def test_db(tmp_path):
    db_file = tmp_path / "test_library.db"
    from web.app import init_db
    with patch("web.app.DB_PATH", db_file):
        init_db()
        yield str(db_file)

@pytest.fixture
async def client(test_db):
    transport = httpx.ASGITransport(app=real_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client

@pytest.mark.anyio
async def test_agent_analyze_success(client):
    mock_payload = {
        "video": {
            "id": "BV123_mock",
            "title": "Mock Video",
            "owner": "Tester",
            "duration": 100,
        }
    }

    async def mock_analyze_url(*args, **kwargs):
        yield {"step": 0, "msg": "正在拉取视频信息..."}
        yield {"step": 4, "msg": "摘要生成完成"}
        yield {"done": True, "payload": mock_payload}

    with patch("web.agent.AnalysisService.analyze_url", side_effect=mock_analyze_url):
        resp = await client.post("/api/agent/analyze", json={"url": "https://www.bilibili.com/video/BV123_mock"})
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]
        assert job_id

        # Poll status
        for _ in range(10):
            status_resp = await client.get(f"/api/agent/jobs/{job_id}")
            assert status_resp.status_code == 200
            data = status_resp.json()
            if data["status"] == "done":
                assert data["record_id"] == "BV123_mock"
                assert "完成" in data["message"]
                break
            await asyncio.sleep(0.05)
        else:
            pytest.fail("Job did not finish in time")

@pytest.mark.anyio
async def test_agent_analyze_error(client):
    async def mock_analyze_url_fail(*args, **kwargs):
        yield {"step": 0, "msg": "正在拉取视频信息..."}
        yield {"error": "解析失败测试"}

    with patch("web.agent.AnalysisService.analyze_url", side_effect=mock_analyze_url_fail):
        resp = await client.post("/api/agent/analyze", json={"url": "https://www.bilibili.com/video/BVfail"})
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]

        # Poll status
        for _ in range(10):
            status_resp = await client.get(f"/api/agent/jobs/{job_id}")
            assert status_resp.status_code == 200
            data = status_resp.json()
            if data["status"] == "error":
                assert data["error"] == "解析失败测试"
                break
            await asyncio.sleep(0.05)
        else:
            pytest.fail("Job did not error out in time")

def _insert_record(db_file, record_id, source_url):
    import sqlite3
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            "INSERT INTO analyses (id, title, owner, platform, source, source_url)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (record_id, "Existing", "Owner", "bilibili", "bilibili", source_url),
        )


async def _poll_done(client, job_id):
    for _ in range(100):
        data = (await client.get(f"/api/agent/jobs/{job_id}")).json()
        if data["status"] in ("done", "error"):
            return data
        await asyncio.sleep(0.02)
    pytest.fail("Job did not finish in time")


@pytest.mark.anyio
async def test_agent_analyze_reuses_existing_record(client, test_db):
    url = "https://www.bilibili.com/video/BVreuse"
    _insert_record(test_db, "bilibili:BVreuse", url)
    analyze = MagicMock()

    async def should_not_run(*args, **kwargs):
        analyze()
        yield {"done": True, "payload": {"video": {"id": "x"}}}

    with patch("web.agent.AnalysisService.analyze_url", side_effect=should_not_run):
        resp = await client.post("/api/agent/analyze", json={"url": url})
        assert resp.status_code == 202
        body = resp.json()
        assert body["reused"] is True
        assert body["record_id"] == "bilibili:BVreuse"

        data = await _poll_done(client, body["job_id"])

    assert data["status"] == "done"
    assert data["record_id"] == "bilibili:BVreuse"
    assert data["reused"] is True
    assert data["video"]["title"] == "Existing"
    analyze.assert_not_called()


@pytest.mark.anyio
async def test_agent_analyze_force_runs_even_if_record_exists(client, test_db):
    url = "https://www.bilibili.com/video/BVforce"
    _insert_record(test_db, "bilibili:BVforce", url)

    async def mock_analyze(*args, **kwargs):
        yield {"step": 0, "msg": "正在拉取视频信息..."}
        yield {"done": True, "payload": {"video": {"id": "bilibili:BVforce"}}}

    with patch("web.agent.AnalysisService.analyze_url", side_effect=mock_analyze) as mock_run:
        resp = await client.post("/api/agent/analyze", json={"url": url, "force": True})
        assert resp.status_code == 202
        assert resp.json()["reused"] is False
        data = await _poll_done(client, resp.json()["job_id"])

    assert data["status"] == "done"
    assert data["reused"] is False
    mock_run.assert_called_once()


@pytest.mark.anyio
async def test_agent_analyze_runs_when_no_existing_record(client, test_db):
    async def mock_analyze(*args, **kwargs):
        yield {"step": 0, "msg": "正在拉取视频信息..."}
        yield {"done": True, "payload": {"video": {"id": "bilibili:BVnew"}}}

    with patch("web.agent.AnalysisService.analyze_url", side_effect=mock_analyze) as mock_run:
        resp = await client.post("/api/agent/analyze", json={"url": "https://www.bilibili.com/video/BVnew"})
        assert resp.status_code == 202
        assert resp.json()["reused"] is False
        data = await _poll_done(client, resp.json()["job_id"])

    assert data["record_id"] == "bilibili:BVnew"
    assert data["reused"] is False
    mock_run.assert_called_once()


def test_find_reusable_analysis_matches_only_exact_http_url(tmp_path):
    from web.app import init_db
    from web.library import find_reusable_analysis

    db_file = tmp_path / "lib.db"
    with patch("web.app.DB_PATH", db_file):
        init_db()
    _insert_record(db_file, "bilibili:BV1", "https://www.bilibili.com/video/BV1")
    _insert_record(db_file, "local-file", "clip.mp4")

    assert find_reusable_analysis("https://www.bilibili.com/video/BV1", db_file)["id"] == "bilibili:BV1"
    assert find_reusable_analysis("https://www.bilibili.com/video/BV1?p=2", db_file) is None
    assert find_reusable_analysis("https://www.bilibili.com/video/BV2", db_file) is None
    assert find_reusable_analysis("clip.mp4", db_file) is None


@pytest.mark.anyio
async def test_agent_auth(client):
    with patch.dict(os.environ, {"VIDSIGHT_AGENT_TOKEN": "my-secret-token"}):
        # No token -> 401
        resp = await client.post("/api/agent/analyze", json={"url": "https://www.bilibili.com/video/BV123"})
        assert resp.status_code == 401

        # Wrong token -> 401
        resp = await client.post(
            "/api/agent/analyze",
            json={"url": "https://www.bilibili.com/video/BV123"},
            headers={"Authorization": "Bearer wrong-token"}
        )
        assert resp.status_code == 401

        # Correct token -> 202
        with patch("web.agent.job_manager.submit_job", return_value="test-job-id") as mock_submit:
            resp = await client.post(
                "/api/agent/analyze",
                json={"url": "https://www.bilibili.com/video/BV123"},
                headers={"Authorization": "Bearer my-secret-token"}
            )
            assert resp.status_code == 202
            assert resp.json() == {"job_id": "test-job-id", "reused": False}
            mock_submit.assert_called_once()

@pytest.mark.anyio
async def test_agent_concurrency(client):
    # Block the analyze call using an event
    event = asyncio.Event()

    async def mock_analyze_blocked(*args, **kwargs):
        yield {"step": 0, "msg": "阻塞中..."}
        await event.wait()
        yield {"done": True, "payload": {"video": {"id": "BVblock"}}}

    # Temporarily set max jobs semaphore to 1
    with patch.object(job_manager, "_semaphore", asyncio.Semaphore(1)), \
         patch("web.agent.AnalysisService.analyze_url", side_effect=mock_analyze_blocked):
        
        resp1 = await client.post("/api/agent/analyze", json={"url": "https://www.bilibili.com/video/BV1"})
        resp2 = await client.post("/api/agent/analyze", json={"url": "https://www.bilibili.com/video/BV2"})
        assert resp1.status_code == 202
        assert resp2.status_code == 202

        job_id1 = resp1.json()["job_id"]
        job_id2 = resp2.json()["job_id"]

        # Allow status updates to propagate
        await asyncio.sleep(0.05)

        status1 = (await client.get(f"/api/agent/jobs/{job_id1}")).json()
        status2 = (await client.get(f"/api/agent/jobs/{job_id2}")).json()

        assert status1["status"] in ("queued", "running")
        assert status2["status"] == "queued"

        # Unblock the jobs
        event.set()
        
        # Poll until job 2 completes
        for _ in range(10):
            status2 = (await client.get(f"/api/agent/jobs/{job_id2}")).json()
            if status2["status"] == "done":
                break
            await asyncio.sleep(0.05)
        else:
            pytest.fail("Second job did not finish in time")

@pytest.mark.anyio
async def test_agent_404(client):
    resp = await client.get("/api/agent/jobs/nonexistent-uuid")
    assert resp.status_code == 404

@pytest.mark.anyio
async def test_agent_lazy_cleanup(client):
    # Create an expired job directly in the dictionary
    job_id = "expired-job"
    job_manager._jobs[job_id] = {
        "status": "done",
        "message": "已完成",
        "record_id": "BVexpired",
        "error": None,
        "created_at": time.time() - 4000,
        "completed_at": time.time() - 3651,  # > 3600 seconds ago
    }

    # Status check triggers lazy cleanup
    resp = await client.get(f"/api/agent/jobs/{job_id}")
    assert resp.status_code == 404
    assert job_id not in job_manager._jobs


@pytest.mark.anyio
async def test_job_manager_run_job_timeout():
    req = AnalyzeRequest(url="https://example.com/video")
    
    async def mock_analyze_url(config, bg_tasks):
        yield {"step": 0, "msg": "loading"}
        await asyncio.sleep(1)
        
    mock_service = MagicMock()
    mock_service.analyze_url = mock_analyze_url

    async def mock_wait_for(fut, timeout=None):
        fut.close()
        raise asyncio.TimeoutError()

    with patch("web.agent.build_analysis_service", return_value=mock_service), \
         patch("asyncio.wait_for", side_effect=mock_wait_for):
        jm = JobManager()
        job_id = jm.submit_job(req)
        
        task = jm._active_tasks.get(job_id)
        if task:
            await task
            
        job = jm.get_job(job_id)
        assert job is not None
        assert job["status"] == "error"
        assert "超时" in job["error"]


@pytest.mark.anyio
async def test_handle_task_result_exception():
    from web.agent import _handle_task_result
    
    async def raise_error():
        raise ValueError("test task exception")
        
    task = asyncio.create_task(raise_error())
    try:
        await task
    except ValueError:
        pass
    
    with patch("web.agent.logger.exception") as mock_log:
        _handle_task_result(task)
        mock_log.assert_called_once()
        args, kwargs = mock_log.call_args
        assert "Background task failed" in args[0]
        assert isinstance(args[1], ValueError)


@pytest.mark.anyio
async def test_job_status_reports_step_and_video_snapshot(clean_env, monkeypatch, tmp_path):
    from web.agent import JobManager
    from web.schemas import AnalyzeRequest

    async def fake_analyze_url(config, background_tasks):
        yield {"step": 0, "msg": "正在拉取视频信息..."}
        yield {"step": 1, "msg": "解析成功: t", "video": {"title": "t", "platform": "bilibili", "owner": "o", "duration": 12}}
        yield {"done": True, "payload": {"video": {"id": "rec-1"}}}

    class FakeService:
        def analyze_url(self, config, background_tasks):
            return fake_analyze_url(config, background_tasks)

    monkeypatch.setattr("web.agent.build_analysis_service", lambda: FakeService())

    # _run_job's completion path persists elapsed time via web.app.DB_PATH
    # (a separate concern from JobManager's own job-persistence db), so that
    # table needs to exist even though this test never touches the app.
    test_db = tmp_path / "test_library.db"
    monkeypatch.setattr("web.app.DB_PATH", test_db)
    from web.app import init_db
    init_db()

    manager = JobManager()
    job_id = manager.submit_job(AnalyzeRequest(url="https://example.com/x"))

    for _ in range(50):
        job = manager.get_job(job_id)
        if job["status"] == "done":
            break
        await asyncio.sleep(0.02)

    job = manager.get_job(job_id)
    assert job["status"] == "done"
    assert job["step"] == 1
    assert job["video"] == {"title": "t", "platform": "bilibili", "owner": "o", "duration": 12}
