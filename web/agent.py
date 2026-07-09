from __future__ import annotations

import asyncio
import logging
import os
import secrets
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status


from platforms import resolve_content
from web.analysis import AnalysisDependencies, AnalysisService
from web.schemas import AnalyzeRequest
from web.summarization import summarize_locally, summarize_with_llm

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/agent", tags=["Agent API"])

def build_analysis_service() -> AnalysisService:
    from web.app import build_analysis_service as app_build_service
    return app_build_service()

def _handle_task_result(task: asyncio.Task[Any]) -> None:
    try:
        task.result()
    except asyncio.CancelledError:
        pass
    except Exception as e:
        logger.exception("Background task failed: %s", e)

def _handle_active_task_done(task: asyncio.Task[Any], active_tasks_dict: dict[str, Any], job_id: str) -> None:
    active_tasks_dict.pop(job_id, None)
    try:
        task.result()
    except asyncio.CancelledError:
        pass
    except Exception as e:
        logger.exception("Active task %s failed with exception: %s", job_id, e)

def _handle_background_task_done(task: asyncio.Task[Any], background_tasks_set: set[asyncio.Task[Any]]) -> None:
    background_tasks_set.discard(task)
    _handle_task_result(task)


class JobManager:
    def __init__(self) -> None:
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._active_tasks: Dict[str, asyncio.Task[None]] = {}
        self._background_tasks: set[asyncio.Task[Any]] = set()
        try:
            max_jobs = int(os.environ.get("VIDSIGHT_AGENT_MAX_JOBS", "2"))
            if max_jobs <= 0:
                max_jobs = 2
        except ValueError:
            max_jobs = 2
        self._semaphore = asyncio.Semaphore(max_jobs)

    def clean_old_jobs(self) -> None:
        now = time.time()
        to_delete = []
        for job_id, job in self._jobs.items():
            if job["status"] in ("done", "error"):
                completed_at = job.get("completed_at")
                if completed_at and now - completed_at > 3600:
                    to_delete.append(job_id)
        for job_id in to_delete:
            del self._jobs[job_id]

    def submit_job(self, config: AnalyzeRequest) -> str:
        self.clean_old_jobs()
        job_id = str(uuid.uuid4())
        self._jobs[job_id] = {
            "status": "queued",
            "message": "已入队，等待调度...",
            "step": None,
            "video": None,
            "record_id": None,
            "error": None,
            "created_at": time.time(),
            "completed_at": None,
        }
        task = asyncio.create_task(self._run_job(job_id, config))
        self._active_tasks[job_id] = task
        task.add_done_callback(lambda t: _handle_active_task_done(t, self._active_tasks, job_id))
        return job_id

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        self.clean_old_jobs()
        return self._jobs.get(job_id)

    async def _run_job(self, job_id: str, config: AnalyzeRequest) -> None:
        async with self._semaphore:
            if job_id not in self._jobs:
                return
            self._jobs[job_id]["status"] = "running"
            self._jobs[job_id]["message"] = "分析任务已启动..."

            from starlette.background import BackgroundTasks
            bg_tasks = BackgroundTasks()

            try:
                async def run_analysis() -> None:
                    service = build_analysis_service()
                    async for event in service.analyze_url(config, bg_tasks):
                        if job_id not in self._jobs:
                            return
                        if "msg" in event:
                            self._jobs[job_id]["message"] = event["msg"]
                        if "step" in event:
                            self._jobs[job_id]["step"] = event["step"]
                        if "video" in event:
                            self._jobs[job_id]["video"] = event["video"]

                        if event.get("done") and "payload" in event:
                            payload = event["payload"]
                            record_id = payload["video"]["id"]
                            self._jobs[job_id]["status"] = "done"
                            self._jobs[job_id]["record_id"] = record_id
                            self._jobs[job_id]["completed_at"] = time.time()
                        elif "error" in event:
                            self._jobs[job_id]["status"] = "error"
                            self._jobs[job_id]["error"] = event["error"]
                            self._jobs[job_id]["completed_at"] = time.time()

                # Timeout after 30 minutes (1800 seconds)
                await asyncio.wait_for(run_analysis(), timeout=1800.0)

                if job_id in self._jobs and self._jobs[job_id]["status"] == "running":
                    # Fallback if generator finished but done/error wasn't caught
                    self._jobs[job_id]["status"] = "done"
                    self._jobs[job_id]["completed_at"] = time.time()

            except asyncio.TimeoutError:
                logger.error("Job %s timed out after 30 minutes", job_id)
                if job_id in self._jobs:
                    self._jobs[job_id]["status"] = "error"
                    self._jobs[job_id]["error"] = "任务执行超时 (最大限制 30 分钟)"
                    self._jobs[job_id]["completed_at"] = time.time()
            except Exception as e:
                logger.exception("Error executing background job %s", job_id)
                if job_id in self._jobs:
                    self._jobs[job_id]["status"] = "error"
                    self._jobs[job_id]["error"] = f"系统错误: {e}"
                    self._jobs[job_id]["completed_at"] = time.time()
            finally:
                # Run scheduled background tasks
                for task in bg_tasks.tasks:
                    t = asyncio.create_task(task())
                    self._background_tasks.add(t)
                    t.add_done_callback(lambda t: _handle_background_task_done(t, self._background_tasks))

job_manager = JobManager()

async def verify_agent_token(authorization: Optional[str] = Header(None)) -> None:
    token = os.environ.get("VIDSIGHT_AGENT_TOKEN")
    if not token or not token.strip():
        return
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未提供有效的 Authorization Bearer token"
        )
    provided_token = authorization[7:].strip()
    if not secrets.compare_digest(provided_token, token.strip()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token 校验失败，鉴权无效"
        )

@router.post(
    "/analyze",
    status_code=202,
    summary="提交 URL 分析任务",
    description="提交一个音视频或网页链接进行后台转写与总结分析。任务完成后，可使用返回的 record_id 获取最终结果。"
)
async def analyze_url_endpoint(
    request: AnalyzeRequest,
    _ = Depends(verify_agent_token)
):
    job_id = job_manager.submit_job(request)
    return {"job_id": job_id}

@router.get(
    "/jobs/{job_id}",
    summary="获取分析任务状态与耗时",
    description="轮询获取提交后台任务的当前执行状态、进度日志、最终记录 ID 或失败错误信息，同时包含创建时间与执行耗时。"
)
async def get_job_status_endpoint(
    job_id: str,
    _ = Depends(verify_agent_token)
):
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="未找到该任务")
    
    completed_at = job.get("completed_at")
    created_at = job.get("created_at")
    if completed_at:
        elapsed = completed_at - created_at
    else:
        elapsed = time.time() - created_at

    res = {
        "status": job["status"],
        "message": job["message"],
        "step": job["step"],
        "video": job["video"],
        "created_at": created_at,
        "elapsed_seconds": round(elapsed, 1),
    }
    if job["status"] == "done":
        res["record_id"] = job["record_id"]
    elif job["status"] == "error":
        res["error"] = job["error"]
    return res
