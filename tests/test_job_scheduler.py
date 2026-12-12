from __future__ import annotations

import asyncio
import hashlib
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from web import agent, library
from web.schemas import AnalyzeRequest

pytestmark = pytest.mark.anyio
JOBS = "/api/agent/jobs"


@pytest.fixture
async def scheduler(monkeypatch):
    monkeypatch.setenv("VIDSIGHT_AGENT_MAX_JOBS", "1")
    monkeypatch.setenv("VIDSIGHT_AGENT_MAX_QUEUE", "2")
    manager = agent.JobManager()
    monkeypatch.setattr(agent, "job_manager", manager)
    app = FastAPI()
    app.include_router(agent.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield manager, client
    tasks = list(manager._active_tasks.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await asyncio.gather(*manager._background_tasks)


async def test_bounded_fifo_pause_resume_and_duplicate_requests(scheduler, monkeypatch):
    manager, client = scheduler
    order = []
    started, release = asyncio.Event(), asyncio.Event()

    async def analyze(config, _tasks):
        order.append(config.url)
        started.set()
        await release.wait()
        yield {"done": True, "payload": {"video": {"id": "record"}}}

    monkeypatch.setattr(agent, "build_analysis_service", lambda: SimpleNamespace(analyze_url=analyze))
    urls = [f"https://example.org/{i}" for i in range(4)]
    requests = [AnalyzeRequest(url=url, force=True) for url in urls]
    first, second, third = [manager.submit_job(r) for r in requests[:3]]
    assert manager.submit_job(requests[0]) == first
    with pytest.raises(HTTPException) as full:
        manager.submit_job(requests[3])
    assert full.value.status_code == 429
    await asyncio.wait_for(started.wait(), 2)
    assert (await client.post(f"{JOBS}/{first}/pause")).status_code == 409
    assert (await client.get(f"{JOBS}/{third}")).json()["queue_position"] == 2
    paused = (await client.post(f"{JOBS}/{second}/pause")).json()
    assert paused["status"] == "paused" and paused["can_resume"] and not paused["can_pause"]
    assert paused["queue_position"] is None
    assert (await client.get(f"{JOBS}/{third}")).json()["queue_position"] == 1
    assert (await client.post("/api/agent/analyze", json=requests[1].model_dump())).json() == {
        "job_id": second, "reused": False,
    }
    assert (await client.post("/api/agent/analyze", json=requests[3].model_dump())).status_code == 429
    resumed = (await client.post(f"{JOBS}/{second}/resume")).json()
    assert resumed["queue_position"] == 2 and resumed["can_pause"]
    release.set()
    await asyncio.wait_for(asyncio.gather(*manager._active_tasks.values()), 2)
    assert order == [urls[0], urls[2], urls[1]]
    result = (await client.get(JOBS)).json()
    assert result["total"] == 3
    assert all(job["stage"] == "done" and job["record_id"] == "record" for job in result["items"])
    assert manager.submit_job(requests[0]) != first


async def test_zero_waiting_slots_and_no_signed_retry(monkeypatch):
    monkeypatch.setenv("VIDSIGHT_AGENT_MAX_JOBS", "1")
    monkeypatch.setenv("VIDSIGHT_AGENT_MAX_QUEUE", "0")
    manager = agent.JobManager()
    config = AnalyzeRequest(url="https://example.org/path?token=private")
    job_id = manager.submit_job(config)
    task = manager._active_tasks[job_id]
    assert manager.submit_job(config) == job_id
    with pytest.raises(HTTPException) as full:
        manager.submit_job(AnalyzeRequest(url="https://example.org/another"))
    assert full.value.status_code == 429
    await manager.cancel_job(job_id)
    await asyncio.gather(task, return_exceptions=True)
    result = await manager.list_jobs(10, 0)
    assert not result["items"][0]["can_retry"]
    assert "private" not in json.dumps(result)


async def test_paused_upload_does_not_run_and_cancel_removes_files(scheduler, tmp_path):
    manager, client = scheduler
    media = tmp_path / "one.wav"
    duplicate = tmp_path / "two.wav"
    media.write_bytes(b"a")
    duplicate.write_bytes(b"a")
    config = AnalyzeRequest(url="upload.wav")
    job = manager.submit_job(config, media, hashlib.sha256(b"a"))
    assert manager.submit_job(config, duplicate, hashlib.sha256(b"a")) == job
    assert media.exists() and not duplicate.exists()
    task = manager._active_tasks[job]
    await manager.set_paused(job, True)
    await asyncio.sleep(0)
    assert manager.get_job(job)["status"] == "paused"
    cancelled = (await client.delete(f"{JOBS}/{job}")).json()
    assert cancelled["status"] == "cancelled" and "取消" in cancelled["message"]
    await asyncio.gather(task, return_exceptions=True)
    assert not media.exists()
    assert (await client.post(f"{JOBS}/{job}/retry")).status_code == 409


async def test_retry_preserves_options_and_classifies_error(scheduler, monkeypatch):
    manager, client = scheduler
    attempts = []

    async def analyze(config, _tasks):
        attempts.append(config)
        if len(attempts) == 1:
            yield {"stage": "download", "step": 1}
            yield {"error": "HTTP Error 429: https://example.org/path?key=secret"}
        else:
            yield {"saved": "record"}

    monkeypatch.setattr(agent, "build_analysis_service", lambda: SimpleNamespace(analyze_url=analyze))
    config = AnalyzeRequest(url="https://example.org/video?v=123", extract_only=True)
    original = manager.submit_job(config)
    await manager._active_tasks[original]
    failed = (await client.get(f"{JOBS}/{original}")).json()
    assert failed["can_retry"] and failed["stage"] == "error" and failed["error_code"] == "rate_limited"
    assert failed["extract_only"] and failed["label"] == "example.org"
    assert "secret" not in json.dumps(failed)
    response = await client.post(f"{JOBS}/{original}/retry")
    retry = response.json()["job_id"]
    assert response.status_code == 202 and retry != original
    await manager._active_tasks[retry]
    assert attempts == [config, config]
    assert manager.get_job(retry)["status"] == "done"
    assert (await client.post(f"{JOBS}/{retry}/retry")).status_code == 409


async def test_durable_history_pagination_interruption_and_no_credentials(scheduler, monkeypatch, tmp_path):
    manager, client = scheduler
    db = tmp_path / "library.db"
    library.init_db(db)
    manager.configure_persistence(db)
    secret = "never-save-this"
    monkeypatch.setenv("ASR_API_KEY", "server-private")

    async def analyze(config, _tasks):
        yield {"msg": config.api_key, "video": {"title": config.api_key, "metadata": {"key": secret}}}
        yield {"error": f"{config.api_key} {config.zhihu_cookies} server-private {config.url}"}

    monkeypatch.setattr(agent, "build_analysis_service", lambda: SimpleNamespace(analyze_url=analyze))
    config = AnalyzeRequest(url="https://me:password@example.org/private?token=xyz", api_key=secret,
                            zhihu_cookies="private-cookie", extract_only=True)
    job = manager.submit_job(config)
    other = manager.submit_job(config.model_copy(update={"api_key": "another-key"}))
    assert job != other
    await asyncio.gather(*manager._active_tasks.values())
    assert job not in manager._retry_configs
    assert (await client.post(f"{JOBS}/{job}/retry")).status_code == 409
    now = time.time()
    library.save_job({"id": "old", "status": "done", "message": "ok", "record_id": "existing",
                      "created_at": now - 8000, "completed_at": now - 7200}, db)
    library.save_job({"id": "paused", "status": "paused", "message": "pause", "created_at": now}, db)
    manager._jobs[job]["message"] = "live status"
    page = (await client.get(JOBS)).json()
    assert page["total"] == 4 and len(page["items"]) == 4
    assert next(row for row in page["items"] if row["id"] == job)["message"] == "live status"
    restarted = agent.JobManager()
    restarted.configure_persistence(db)
    restarted.recover_after_restart()
    monkeypatch.setattr(agent, "job_manager", restarted)
    first = (await client.get(JOBS, params={"limit": 1})).json()
    assert first["total"] == 4 and first["items"][0]["error_code"] == "interrupted"
    assert first["items"][0]["stage"] == "error" and not first["items"][0]["can_retry"]
    page = (await client.get(JOBS, params={"limit": 3, "offset": 1})).json()
    assert page["total"] == 4 and page["items"][-1]["record_id"] == "existing"
    assert page["items"][0]["extract_only"] and not page["items"][0]["can_retry"]
    assert (await client.get(JOBS, params={"offset": 99})).json() == {"items": [], "total": 4}
    for private in (secret, "private-cookie", "server-private", "another-key", "password", "token=xyz"):
        assert private not in json.dumps(page) and private not in json.dumps(library.load_job(job, db))
    await asyncio.gather(*restarted._background_tasks)


async def test_list_and_actions_require_agent_auth(scheduler, monkeypatch):
    _, client = scheduler
    monkeypatch.setenv("VIDSIGHT_AGENT_TOKEN", "test-agent-token")
    assert (await client.get(JOBS)).status_code == 401
    headers = {"Authorization": "Bearer test-agent-token"}
    for action in ("pause", "resume", "retry"):
        path = f"{JOBS}/missing/{action}"
        assert (await client.post(path)).status_code == 401
        assert (await client.post(path, headers=headers)).status_code == 404
    assert (await client.get(JOBS, headers={"Origin": "http://test"})).json() == {"items": [], "total": 0}
    assert (await client.get(JOBS, params={"limit": 0}, headers=headers)).status_code == 422
