import time
import pytest
import asyncio
from unittest.mock import patch, MagicMock
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from web.agent import JobManager, verify_agent_token, router, job_manager, project_path_from_env, build_analysis_service
from web.schemas import AnalyzeRequest


@pytest.fixture
def clean_env(monkeypatch):
    monkeypatch.delenv("VIDSIGHT_AGENT_TOKEN", raising=False)

@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(router)
    return app

@pytest.fixture
def client(app):
    return TestClient(app)

def test_imports():
    assert JobManager is not None, "JobManager class is not implemented"
    assert verify_agent_token is not None, "verify_agent_token is not implemented"
    assert router is not None, "router is not implemented"

@pytest.mark.anyio
async def test_verify_agent_token_no_env(clean_env):
    # Should not raise exception
    await verify_agent_token(None)
    await verify_agent_token("Bearer some-token")

@pytest.mark.anyio
async def test_verify_agent_token_with_env(clean_env, monkeypatch):
    monkeypatch.setenv("VIDSIGHT_AGENT_TOKEN", "secret-token")
    
    # Valid token
    await verify_agent_token("Bearer secret-token")
    await verify_agent_token("bearer secret-token")
    await verify_agent_token("Bearer  secret-token ")
    
    # Missing header
    with pytest.raises(HTTPException) as exc_info:
        await verify_agent_token(None)
    assert exc_info.value.status_code == 401
    
    # Invalid format
    with pytest.raises(HTTPException) as exc_info:
        await verify_agent_token("Basic secret-token")
    assert exc_info.value.status_code == 401
    
    # Incorrect token
    with pytest.raises(HTTPException) as exc_info:
        await verify_agent_token("Bearer wrong-token")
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
async def test_job_manager_submit_and_run(clean_env):
    req = AnalyzeRequest(url="https://example.com/video")
    
    # Mock AnalysisService.analyze_url
    async def mock_analyze_url(config, bg_tasks):
        yield {"step": 0, "msg": "loading"}
        yield {"step": 1, "msg": "processing"}
        yield {"done": True, "payload": {"video": {"id": "test_vid_id"}}}

    mock_service = MagicMock()
    mock_service.analyze_url = mock_analyze_url

    with patch("web.agent.build_analysis_service", return_value=mock_service):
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

def test_api_endpoints_no_auth(clean_env, client):
    # Mock submit_job and get_job
    with patch("web.agent.job_manager.submit_job", return_value="test-job-id") as mock_submit, \
         patch("web.agent.job_manager.get_job") as mock_get:
        
        # POST analyze
        response = client.post("/api/agent/analyze", json={"url": "https://example.com/video"})
        assert response.status_code == 202
        assert response.json() == {"job_id": "test-job-id"}
        mock_submit.assert_called_once()
        
        # GET job status
        mock_get.return_value = {
            "status": "running",
            "message": "processing",
        }
        response = client.get("/api/agent/jobs/test-job-id")
        assert response.status_code == 200
        assert response.json() == {"status": "running", "message": "processing"}
        
        # GET job done
        mock_get.return_value = {
            "status": "done",
            "message": "finished",
            "record_id": "vid-123",
            "completed_at": time.time(),
        }
        response = client.get("/api/agent/jobs/test-job-id")
        assert response.status_code == 200
        assert response.json() == {"status": "done", "message": "finished", "record_id": "vid-123"}

        # GET job error
        mock_get.return_value = {
            "status": "error",
            "message": "failed",
            "error": "some error",
            "completed_at": time.time(),
        }
        response = client.get("/api/agent/jobs/test-job-id")
        assert response.status_code == 200
        assert response.json() == {"status": "error", "message": "failed", "error": "some error"}

        # GET job 404
        mock_get.return_value = None
        response = client.get("/api/agent/jobs/invalid-id")
        assert response.status_code == 404
        assert response.json() == {"detail": "未找到该任务"}

def test_api_endpoints_with_auth(clean_env, client, monkeypatch):
    monkeypatch.setenv("VIDSIGHT_AGENT_TOKEN", "my-secret-token")
    
    with patch("web.agent.job_manager.submit_job", return_value="test-job-id") as mock_submit:
        # 1. Test unauthorized request (missing token)
        response = client.post("/api/agent/analyze", json={"url": "https://example.com/video"})
        assert response.status_code == 401
        
        # 2. Test unauthorized request (wrong token)
        response = client.post(
            "/api/agent/analyze",
            json={"url": "https://example.com/video"},
            headers={"Authorization": "Bearer wrong-token"}
        )
        assert response.status_code == 401
        
        # 3. Test authorized request (valid token, case insensitive bearer)
        response = client.post(
            "/api/agent/analyze",
            json={"url": "https://example.com/video"},
            headers={"Authorization": "bearer my-secret-token"}
        )
        assert response.status_code == 202
        assert response.json() == {"job_id": "test-job-id"}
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
            
        # Give asyncio loop a tick to execute background tasks
        await asyncio.sleep(0.01)
        assert task_executed is True


def test_app_includes_agent_router(clean_env, tmp_path):
    test_db = tmp_path / "test_library.db"
    test_archive = tmp_path / "archives"
    test_archive.mkdir(parents=True, exist_ok=True)
    
    with patch("web.app.DB_PATH", test_db), \
         patch("web.app.ARCHIVE_DIR", test_archive), \
         patch("web.agent.DB_PATH", test_db), \
         patch("web.agent.ARCHIVE_DIR", test_archive):
         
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
    from web.agent import PROJECT_ROOT
    assert project_path_from_env(rel_path, tmp_path) == PROJECT_ROOT / rel_path
    
    # None
    assert project_path_from_env(None, tmp_path) == tmp_path


def test_build_analysis_service(tmp_path):
    test_db = tmp_path / "test_library.db"
    test_archive = tmp_path / "archives"
    
    with patch("web.library.save_analysis") as mock_save_analysis, \
         patch("web.library.update_archive") as mock_update_archive:
         
        with patch("web.agent.DB_PATH", test_db), \
             patch("web.agent.ARCHIVE_DIR", test_archive):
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



