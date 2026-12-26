from __future__ import annotations

import asyncio
import contextlib
import copy
import hashlib
import logging
import os
import secrets
import sqlite3
import tempfile
import threading
import time
import urllib.parse
import uuid
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from core import VideoSummaryError
from core.platform_errors import PlatformError, classify_platform_error
from web.analysis import AnalysisService
from web.job_inputs import (
    can_keep_for_retry,
    job_label,
    public_text,
    public_video,
    request_fingerprint,
)
from web.media_workers import ManagedBackgroundTasks, cleanup_upload, media_workers
from web.schemas import (
    DEFAULT_API_BASE,
    DEFAULT_ASR_API_BASE,
    DEFAULT_ASR_BACKEND,
    DEFAULT_ASR_LANGUAGE,
    DEFAULT_ASR_MODEL,
    DEFAULT_CHUNK_CHARS,
    DEFAULT_MAX_INPUT_CHARS,
    DEFAULT_MODEL,
    AnalyzeRequest,
    ExtractRequest,
    analyze_request_from_form,
)
from web.summary_runtime import summary_cancel_event

logger = logging.getLogger(__name__)

_UPLOAD_CHUNK_BYTES = 1024 * 1024


def max_upload_bytes() -> int:
    try:
        value = int(os.environ.get("VIDSIGHT_MAX_UPLOAD_BYTES", str(2 * 1024**3)))
        return value if value > 0 else 2 * 1024**3
    except ValueError:
        return 2 * 1024**3


class UploadTooLargeError(Exception):
    def __init__(self, limit: int):
        self.limit = limit
        super().__init__(f"上传文件不能超过 {limit // 1024 // 1024} MB")


async def stream_upload_to_tempfile(
    file: UploadFile, limit: int, suffix: str = ""
) -> tuple[Path, "hashlib._Hash"]:
    """Stream an upload to a temp file in chunks, hashing it as it goes.

    The temp path is assigned before the read loop starts, so a caller's
    `finally` cleanup can always find and remove it. Raises
    UploadTooLargeError (unlinking the partial file first) once the running
    total exceeds `limit`.
    """
    digest = hashlib.sha256()
    written = 0
    temp_file_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            delete=False, prefix="vidsight-upload-", suffix=suffix
        ) as tmp:
            temp_file_path = Path(tmp.name)
            while chunk := await file.read(_UPLOAD_CHUNK_BYTES):
                written += len(chunk)
                if written > limit:
                    raise UploadTooLargeError(limit)
                digest.update(chunk)
                tmp.write(chunk)
    except BaseException:
        if temp_file_path is not None:
            with contextlib.suppress(OSError):
                temp_file_path.unlink(missing_ok=True)
        raise
    return temp_file_path, digest

router = APIRouter(prefix="/api/agent", tags=["Agent API"])


_service_factory: Callable[[], AnalysisService] | None = None
_db_provider: Callable[[], Path] | None = None


def configure_agent(service_factory: Callable[[], AnalysisService], db_provider: Callable[[], Path]) -> None:
    """Wire the router at application construction, not when importing the CLI."""
    global _service_factory, _db_provider
    _service_factory, _db_provider = service_factory, db_provider


def build_analysis_service() -> AnalysisService:
    if _service_factory is None:
        raise RuntimeError("Agent analysis service is not configured")
    return _service_factory()


def _lookup_db() -> Path:
    if job_manager._db_path is not None:
        return job_manager._db_path
    if _db_provider is None:
        raise RuntimeError("Agent database is not configured")
    return _db_provider()


def _hash_file(path: Path) -> "hashlib._Hash":
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest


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


_ACTIVE = ("queued", "running", "paused")
_HISTORY_SECONDS = 7 * 86400
_STEP_STAGES = {0: "extract", 1: "prepare", 2: "compose", 3: "summarize", 4: "save"}


def _limit(name: str, default: int, minimum: int = 1) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        return default
    return value if value >= minimum else default


class JobManager:
    def __init__(self) -> None:
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._active_tasks: Dict[str, asyncio.Task[None]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._db_path: Path | None = None
        self._max_jobs = _limit("VIDSIGHT_AGENT_MAX_JOBS", 2)
        self._max_queue = _limit("VIDSIGHT_AGENT_MAX_QUEUE", 20, minimum=0)
        self._semaphore = asyncio.Semaphore(self._max_jobs)
        self._queue: dict[str, asyncio.Event] = {}
        self._paused: dict[str, asyncio.Event] = {}
        self._inflight: dict[str, str] = {}
        self._uploads: dict[str, Path] = {}
        self._retry_configs: dict[str, AnalyzeRequest] = {}
        self._persist_locks: dict[str, asyncio.Lock] = {}
        self._last_progress_persist: Dict[str, float] = {}
        self._progress_persist_interval = 2.0
        self._last_clean_at = 0.0
        self._clean_interval = 30.0
        self._stopping = False

    async def shutdown(self, timeout: float = 5.0) -> None:
        """Persist terminal states, then drain post-save work within a grace period."""
        self._stopping = True
        try:
            active = dict(self._active_tasks)
            for cancel in self._cancel_events.values():
                cancel.set()
            results = await asyncio.gather(
                *(self.cancel_job(job_id) for job_id in active), return_exceptions=True
            )
            if any(isinstance(result, BaseException) for result in results):
                logger.error("Failed to persist one or more jobs during shutdown")
            await asyncio.gather(*active.values(), return_exceptions=True)
            if self._background_tasks:
                _, pending = await asyncio.wait(self._background_tasks.copy(), timeout=timeout)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            if self is job_manager:
                await media_workers.shutdown(timeout)
            self._semaphore = asyncio.Semaphore(self._max_jobs)
        finally:
            self._stopping = False

    def _check_admission(self) -> None:
        if self._stopping:
            raise HTTPException(status_code=503, detail="服务正在关停，请稍后重试")

    def configure_persistence(self, db_path: Path) -> None:
        self._db_path = db_path

    def recover_after_restart(self) -> None:
        if self._db_path is None:
            return
        from web.library import mark_incomplete_jobs_interrupted
        mark_incomplete_jobs_interrupted(self._db_path, time.time())

    def _spawn_background(self, coro) -> asyncio.Task[Any]:
        t = asyncio.create_task(coro)
        self._background_tasks.add(t)
        t.add_done_callback(lambda t: _handle_background_task_done(t, self._background_tasks))
        return t

    async def _run_post_save(self, tasks: ManagedBackgroundTasks) -> None:
        results = await asyncio.gather(*(task() for task in tasks.tasks), return_exceptions=True)
        for result in results:
            if isinstance(result, Exception):
                logger.warning("Post-save task failed (%s)", type(result).__name__)

    def _persist(self, job_id: str) -> None:
        if self._db_path is None or job_id not in self._jobs:
            return
        self._spawn_background(self._persist_now(job_id))

    async def _persist_now(self, job_id: str) -> None:
        """Await the write instead of firing-and-forgetting it. Terminal status
        transitions (done/error/cancelled) must use this, not `_persist()`: if the
        process crashes in the gap before a fire-and-forget write actually runs,
        `recover_after_restart()` marks the job "interrupted" even though it had
        already finished, misreporting a completed job as failed."""
        if self._db_path is None or job_id not in self._jobs:
            return
        from web.library import save_job
        lock = self._persist_locks.setdefault(job_id, asyncio.Lock())
        async with lock:
            if job_id not in self._jobs:
                return
            # Snapshot inside the per-job lock: an older queued/running write
            # must never overwrite a completed/cancelled state.
            job_snapshot = copy.deepcopy(self._jobs[job_id])
            await run_in_threadpool(save_job, job_snapshot, self._db_path)

    def _persist_throttled(self, job_id: str) -> None:
        # Intermediate progress ticks only need to be durable for
        # resume-after-restart; the in-memory dict already serves live status
        # polls. Throttling avoids a synchronous sqlite3 write on the event
        # loop for every single ASR/LLM progress event.
        now = time.time()
        last = self._last_progress_persist.get(job_id, 0.0)
        if now - last < self._progress_persist_interval:
            return
        self._last_progress_persist[job_id] = now
        self._persist(job_id)

    def _delete_expired_persisted_jobs(self, cutoff: float) -> None:
        if self._db_path is None:
            return
        from web.library import delete_expired_jobs
        self._spawn_background(run_in_threadpool(delete_expired_jobs, cutoff, self._db_path))

    def clean_old_jobs(self) -> None:
        now = time.time()
        to_delete = []
        for job_id, job in self._jobs.items():
            if job["status"] in ("done", "error", "cancelled"):
                completed_at = job.get("completed_at")
                if completed_at and now - completed_at > 3600:
                    to_delete.append(job_id)
        for job_id in to_delete:
            del self._jobs[job_id]
            self._last_progress_persist.pop(job_id, None)
            self._persist_locks.pop(job_id, None)
            self._retry_configs.pop(job_id, None)
        # get_job() calls this on every status poll (~every 1.5s per active
        # job); throttle the sqlite DELETE so frequent polling doesn't put a
        # synchronous write on the event loop on every request.
        if now - self._last_clean_at >= self._clean_interval:
            self._last_clean_at = now
            self._delete_expired_persisted_jobs(now - _HISTORY_SECONDS)

    def _refresh_queue(self) -> None:
        # Wake only the head. Resuming appends to the tail, even when the
        # paused task was already waiting to acquire a semaphore permit.
        for position, (job_id, ready) in enumerate(self._queue.items(), 1):
            job = self._jobs.get(job_id)
            if job is not None:
                job.update(queue_position=position, message=f"排队中，当前第 {position} 位")
            if position == 1:
                ready.set()

    def _remove_waiter(self, job_id: str) -> None:
        self._paused.pop(job_id, None)
        if self._queue.pop(job_id, None) is not None:
            self._refresh_queue()

    def _active_id(self, key: str) -> str | None:
        existing = self._inflight.get(key)
        if existing and self._jobs.get(existing, {}).get("status") in _ACTIVE:
            return existing
        return None

    def submit_job(
        self,
        config: AnalyzeRequest,
        local_file_path: Path | None = None,
        digest: "hashlib._Hash | None" = None,
    ) -> str:
        self._check_admission()
        self.clean_old_jobs()
        upload_id = None
        if local_file_path is not None:
            upload_id = digest.hexdigest() if digest else str(local_file_path)
        key = request_fingerprint(config, upload_id)
        existing = self._active_id(key)
        if existing is not None:
            if local_file_path is not None and local_file_path not in self._uploads.values():
                cleanup_upload(local_file_path)
            return existing
        if local_file_path is not None and local_file_path in self._uploads.values():
            raise HTTPException(status_code=409, detail="上传文件正在由另一个任务使用")

        # Admission is synchronous: back-to-back submissions count even before
        # their tasks have run. Paused uploads still occupy a waiting slot.
        active = sum(self._active_id(k) is not None for k in self._inflight)
        if active >= self._max_jobs + self._max_queue:
            raise HTTPException(status_code=429, detail="分析队列已满，请稍后重试")
        job_id = str(uuid.uuid4())
        self._jobs[job_id] = {
            "id": job_id,
            "status": "queued",
            "message": "已入队，等待调度...",
            "label": job_label(config, local_file_path is not None),
            "extract_only": config.extract_only,
            "step": None,
            "stage": "queued",
            "asr_progress": None,
            "download_progress": None,
            "video": None,
            "record_id": None,
            "error": None,
            "created_at": time.time(),
            "completed_at": None,
        }
        ready = self._queue[job_id] = asyncio.Event()
        self._inflight[key] = job_id
        if local_file_path is not None:
            self._uploads[job_id] = local_file_path
        elif can_keep_for_retry(config):
            self._retry_configs[job_id] = config.model_copy()
        self._refresh_queue()
        self._persist(job_id)
        task = asyncio.create_task(
            self._run_job(job_id, ready, config, local_file_path, digest)
        )
        self._active_tasks[job_id] = task

        def on_done(task):
            self._remove_waiter(job_id)
            self._uploads.pop(job_id, None)
            if self._inflight.get(key) == job_id:
                del self._inflight[key]
            if self._jobs.get(job_id, {}).get("status") not in ("error", "cancelled"):
                self._retry_configs.pop(job_id, None)
            self._cancel_events.pop(job_id, None)
            _handle_active_task_done(task, self._active_tasks, job_id)
            if local_file_path is not None:
                cleanup_upload(local_file_path)

        task.add_done_callback(on_done)
        return job_id

    async def submit_reused(
        self, record_id: str, video: Dict[str, Any], config: AnalyzeRequest | None = None,
    ) -> str:
        """Create an already-finished job that points at an existing record.
        No analysis runs: the job is born ``done`` so polling returns the
        record_id straight away."""
        self._check_admission()
        self.clean_old_jobs()
        job_id = str(uuid.uuid4())
        now = time.time()
        self._jobs[job_id] = {
            "id": job_id,
            "status": "done",
            "message": "已有同链接的解析记录，已直接复用，未重新解析",
            "step": 4,
            "stage": "done",
            "extract_only": bool(config and config.extract_only),
            "label": public_text(video.get("title") or "已复用记录", config),
            "asr_progress": None,
            "download_progress": None,
            "video": public_video(video, config),
            "record_id": record_id,
            "error": None,
            "reused": True,
            "created_at": now,
            "completed_at": now,
        }
        await self._persist_now(job_id)
        return job_id

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        self.clean_old_jobs()
        job = self._jobs.get(job_id)
        if job is not None:
            return job
        if self._db_path is None:
            return None
        from web.library import load_job
        return load_job(job_id, self._db_path)

    async def aget_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        if "get_job" in self.__dict__:
            return self.get_job(job_id)
        self.clean_old_jobs()
        job = self._jobs.get(job_id)
        if job is not None:
            return job
        if self._db_path is None:
            return None
        from web.library import load_job
        return await run_in_threadpool(load_job, job_id, self._db_path)

    def describe_job(self, job_id: str, job: dict[str, Any]) -> dict[str, Any]:
        state = job["status"]
        created_at = job["created_at"]
        completed_at = job.get("completed_at")
        video = public_video(job["video"]) if job.get("video") else None
        return {
            "id": job_id,
            "status": state,
            "message": public_text(job["message"]),
            "label": (video or {}).get("title") or public_text(job.get("label") or "分析任务"),
            "step": job.get("step"),
            "video": video,
            "stage": job.get("stage") or state,
            "asr_progress": job.get("asr_progress"),
            "download_progress": job.get("download_progress"),
            "created_at": created_at,
            "completed_at": completed_at,
            "elapsed_seconds": round((completed_at or time.time()) - created_at, 1),
            "reused": bool(job.get("reused")),
            "extract_only": bool(job.get("extract_only")),
            "record_id": job.get("record_id"),
            "error": public_text(job["error"]) if job.get("error") else None,
            "error_code": job.get("error_code"),
            "queue_position": job.get("queue_position") if state == "queued" else None,
            "can_pause": job_id in self._queue and len(self._paused) < self._max_queue,
            "can_resume": job_id in self._paused,
            "can_cancel": state in _ACTIVE and job_id in self._jobs,
            "can_retry": state in ("error", "cancelled") and job_id in self._retry_configs,
        }

    async def list_jobs(self, limit: int, offset: int) -> dict[str, Any]:
        self.clean_old_jobs()
        live = {key: job.copy() for key, job in self._jobs.items()}
        if self._db_path is not None:
            from web.job_history import history_page
            jobs, total = await run_in_threadpool(history_page, self._db_path, live, limit, offset)
        else:
            total = len(live)
            jobs = sorted(
                live.values(),
                key=lambda j: (j.get("completed_at") is None, j["created_at"], j["id"]),
                reverse=True,
            )[offset:offset + limit]
        return {
            "items": [self.describe_job(job["id"], self._jobs.get(job["id"], job)) for job in jobs],
            "total": total,
        }

    async def _require_job(self, job_id: str) -> dict[str, Any]:
        job = await self.aget_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="未找到该任务")
        return job

    async def set_paused(self, job_id: str, paused: bool) -> dict[str, Any]:
        job = await self._require_job(job_id)
        if paused:
            if job_id not in self._queue or len(self._paused) >= self._max_queue:
                raise HTTPException(status_code=409, detail="仅可暂停排队中且有等待名额的任务")
            ready = self._paused[job_id] = self._queue.pop(job_id)
            ready.clear()
            job.update(status="paused", stage="paused", queue_position=None, message="排队已暂停")
        else:
            if job_id not in self._paused:
                raise HTTPException(status_code=409, detail="仅可继续已暂停的任务")
            self._queue[job_id] = self._paused.pop(job_id)
            job.update(status="queued", stage="queued")
        self._refresh_queue()
        await self._persist_now(job_id)
        return self.describe_job(job_id, job)

    async def retry_job(self, job_id: str) -> str:
        job = await self._require_job(job_id)
        config = self._retry_configs.get(job_id)
        if job["status"] not in ("error", "cancelled") or config is None:
            raise HTTPException(status_code=409, detail="无法直接重试，请重新提交链接或上传文件")
        return self.submit_job(config.model_copy())

    async def cancel_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        job = self._jobs.get(job_id)
        if job is None:
            return await self.aget_job(job_id)
        if job["status"] not in _ACTIVE:
            return job
        self._remove_waiter(job_id)
        cancel = self._cancel_events.get(job_id)
        if cancel is not None:
            # Signal threads synchronously, before cancelling their asyncio waiter.
            cancel.set()
        if job.get("record_id"):
            # The analysis record is already saved: the parse effectively
            # succeeded, only post-save work (archive/sync) was cut short.
            # Reporting "cancelled" would invite re-parsing (and re-spending
            # LLM tokens on) a record that exists.
            job["status"] = "done"
            job["message"] = "记录已保存；取消请求只中止了收尾任务"
        else:
            job["status"] = "cancelled"
            job["message"] = (
                "任务已取消；正在执行的后台操作可能需要一些时间才能停止"
                if cancel is not None else "已取消排队"
            )
        job.update(stage=job["status"], queue_position=None, error=None, completed_at=time.time())
        task = self._active_tasks.get(job_id)
        if task is not None and not task.done():
            task.cancel()
        await self._persist_now(job_id)
        return job

    async def _finish(
        self, job_id: str, config: AnalyzeRequest, error: Exception | str | None = None,
        error_code: str | None = None,
    ) -> None:
        job = self._jobs.get(job_id)
        if not job or job["status"] != "running":
            return
        if job.get("record_id"):
            message = "记录已保存，收尾任务失败" if error else "分析完成"
            job.update(status="done", stage="done", message=message)
        else:
            if error is None:
                error, error_code = "分析任务结束，但未生成分析记录", "missing_record"
            # A model's HTTP 401/429 or timeout is not a source-platform error.
            # Respect the service's explicit stage and already-public diagnostic.
            if isinstance(error, PlatformError):
                detail, error_code = error.hint, error.code
            elif error_code or job.get("stage") == "summarize":
                error_code = error_code or "summary_failed"
                detail = public_text(str(error), config) or "任务执行失败"
            else:
                failure = classify_platform_error(error)
                detail, error_code = failure.hint, failure.code
                if error_code == "extraction_failed":
                    detail = public_text(str(error), config) or failure.hint
            job.update(
                status="error", stage="error", message=f"分析失败：{detail}",
                error=detail, error_code=error_code,
            )
        job["completed_at"] = time.time()
        try:
            await self._persist_now(job_id)
        except Exception as exc:
            # The record and the job history are separate writes. A history
            # failure must not abort the event stream or discard archive/sync.
            logger.error("Failed to persist terminal state of job %s (%s)", job_id, type(exc).__name__)

    async def _handle_job_event(self, job_id: str, event: dict, config: AnalyzeRequest) -> bool:
        job = self._jobs.get(job_id)
        if not job or job["status"] != "running":
            return False
        if "msg" in event:
            job["message"] = public_text(event["msg"], config)
        if "step" in event:
            step = job["step"] = event["step"]
            job["stage"] = _STEP_STAGES.get(step, "running")
            if isinstance(step, (int, float)) and step > 1:
                job.update(asr_progress=None, download_progress=None)
        for key in ("stage", "asr_progress", "download_progress"):
            if key in event:
                job[key] = event[key]
        if event.get("video"):
            job["video"] = public_video(event["video"], config)
        if "saved" in event:
            # A later cancellation must preserve a durably saved record.
            job["record_id"] = event["saved"]
            if event.get("reused"):
                job["reused"] = True
        if event.get("done") and "payload" in event:
            job["record_id"] = event["payload"]["video"]["id"]
            await self._finish(job_id, config)
        elif "error" in event:
            await self._finish(job_id, config, event["error"], event.get("error_code"))
        elif "saved" in event:
            self._persist(job_id)
        else:
            self._persist_throttled(job_id)
        return True

    @contextlib.asynccontextmanager
    async def _admit(self, ready: asyncio.Event):
        while True:
            await ready.wait()
            async with self._semaphore:
                # A pause may have arrived while blocked on the semaphore.
                if ready.is_set():
                    yield
                    return

    async def _run_job(
        self,
        job_id: str,
        ready: asyncio.Event,
        config: AnalyzeRequest,
        local_file_path: Path | None = None,
        digest: "hashlib._Hash | None" = None,
    ) -> None:
        async with self._admit(ready):
            if job_id not in self._jobs or job_id not in self._queue:
                return
            self._remove_waiter(job_id)
            cancel = self._cancel_events[job_id] = threading.Event()
            self._jobs[job_id].update(
                status="running", stage="running", queue_position=None, message="分析任务已启动...",
            )
            self._persist(job_id)

            bg_tasks = ManagedBackgroundTasks()
            dispatch = False
            token = summary_cancel_event.set(cancel)
            try:
                service = build_analysis_service()
                if local_file_path is not None:
                    if digest is None:
                        digest = await asyncio.wrap_future(media_workers.submit(
                            "media", partial(_hash_file, local_file_path), upload=local_file_path
                        ))
                    events = service.analyze_local_file(
                        file_path=local_file_path, filename=config.url, config=config,
                        digest=digest, background_tasks=bg_tasks,
                    )
                else:
                    events = service.analyze_url(config, bg_tasks)

                async def consume() -> None:
                    async with contextlib.aclosing(events):
                        async for event in events:
                            if not await self._handle_job_event(job_id, event, config):
                                return

                await asyncio.wait_for(consume(), timeout=1800.0)
                await self._finish(job_id, config)
                dispatch = self._jobs.get(job_id, {}).get("status") == "done"
            except asyncio.TimeoutError:
                cancel.set()
                logger.error("Job %s timed out after 30 minutes", job_id)
                await self._finish(job_id, config, "任务执行超时 (最大限制 30 分钟)", "timeout")
            except Exception as e:
                logger.error("Error executing background job %s (%s)", job_id, type(e).__name__)
                await self._finish(job_id, config, e)
            finally:
                # Also covers direct task cancellation and abandoned workers.
                cancel.set()
                summary_cancel_event.reset(token)
                if dispatch and bg_tasks.tasks and not self._stopping:
                    post_save = self._spawn_background(self._run_post_save(bg_tasks))
                    # Covers cancellation even before the new coroutine starts.
                    post_save.add_done_callback(lambda _: bg_tasks.resources.close())
                else:
                    bg_tasks.resources.close()

job_manager = JobManager()

def _is_same_origin_browser_request(request: Request) -> bool:
    """True when Origin/Referer is present and matches non-empty Host."""
    candidate = request.headers.get("origin") or request.headers.get("referer")
    if not candidate:
        return False
    candidate_host = urllib.parse.urlparse(candidate).netloc
    forwarded_host = request.headers.get("x-forwarded-host", "")
    actual_host = (
        forwarded_host.split(",")[0].strip()
        if forwarded_host
        else request.headers.get("host", "")
    )
    return bool(candidate_host and actual_host and candidate_host == actual_host)


async def verify_agent_token(
    request: Request, authorization: Optional[str] = Header(None)
) -> None:
    token = os.environ.get("VIDSIGHT_AGENT_TOKEN")
    if not token or not token.strip():
        return
    if _is_same_origin_browser_request(request):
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


def extraction_error_response(exc: VideoSummaryError) -> JSONResponse:
    failure = classify_platform_error(exc)
    # Typed resolver exceptions can contain raw URLs and provider diagnostics.
    detail = failure.hint if isinstance(exc, PlatformError) else str(exc)
    return JSONResponse({"detail": detail, "error_code": failure.code}, status_code=400)


@router.post(
    "/extract",
    summary="提取链接原始内容",
    description="仅提取目标链接的平台元信息、原生字幕/正文、图片与媒体直链，不触发 ASR 或 LLM 总结；可选保存为 mode='raw' 记录。",
)
async def extract_url_endpoint(
    request: ExtractRequest,
    background_tasks: BackgroundTasks,
    _ = Depends(verify_agent_token),
):
    service = build_analysis_service()
    try:
        return await service.extract_only_url(request, background_tasks)
    except VideoSummaryError as exc:
        return extraction_error_response(exc)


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
    if not request.force and not request.force_asr:
        from web.library import find_existing_record_by_url, find_reusable_analysis

        key = request_fingerprint(request, None)
        active = job_manager._active_id(key)
        if active:
            return {"job_id": active, "reused": False}
        target_db = _lookup_db()
        lookup_fn = find_existing_record_by_url if request.extract_only else find_reusable_analysis
        try:
            existing = await run_in_threadpool(lookup_fn, request.url, target_db)
        except sqlite3.Error:
            # Reuse is only a cost optimization; if the lookup itself fails,
            # fall through to a normal analysis instead of failing the submit.
            logger.warning("Reuse lookup failed; analyzing anyway", exc_info=True)
            existing = None
        if existing is not None:
            active = job_manager._active_id(key)
            if active:
                return {"job_id": active, "reused": False}
            video = {k: existing[k] for k in ("id", "title", "owner", "platform", "source", "duration")}
            job_id = await job_manager.submit_reused(existing["id"], video, request)
            return {"job_id": job_id, "reused": True, "record_id": existing["id"]}
    job_id = job_manager.submit_job(request)
    return {"job_id": job_id, "reused": False}


@router.post(
    "/analyze/local",
    status_code=202,
    summary="提交本地文件分析任务",
    description="上传一个本地音视频文件进行后台转写与总结分析。任务完成后，可使用返回的 record_id 获取最终结果。"
)
async def analyze_local_file_endpoint(
    file: UploadFile = File(...),
    force: bool = Form(False),
    use_llm: bool = Form(True),
    api_base: str = Form(DEFAULT_API_BASE),
    api_key: str = Form(""),
    model: str = Form(DEFAULT_MODEL),
    model_modality: str = Form("auto"),
    temperature: float = Form(0.2),
    max_tokens: int = Form(4096),
    max_input_chars: int = Form(DEFAULT_MAX_INPUT_CHARS),
    chunk_chars: int = Form(DEFAULT_CHUNK_CHARS),
    request_timeout: float = Form(60.0),
    custom_prompt: str = Form(""),
    key_point_count: int = Form(0),
    show_emoji: bool = Form(False),
    allow_asr: bool = Form(True),
    asr_model: str = Form(DEFAULT_ASR_MODEL),
    asr_language: str = Form(DEFAULT_ASR_LANGUAGE),
    asr_backend: str = Form(DEFAULT_ASR_BACKEND),
    asr_api_base: str = Form(DEFAULT_ASR_API_BASE),
    asr_api_key: str = Form(""),
    notion_api_key: str = Form(""),
    notion_parent_id: str = Form(""),
    obsidian_vault_path: str = Form(""),
    feishu_app_id: str = Form(""),
    feishu_app_secret: str = Form(""),
    feishu_folder_token: str = Form(""),
    sync_on_complete: bool = Form(False),
    _ = Depends(verify_agent_token),
):
    filename = file.filename or "local_file"
    limit = max_upload_bytes()
    declared_size = file.size
    if declared_size is not None and declared_size == 0:
        await file.close()
        raise HTTPException(status_code=400, detail="上传文件不能为空")
    if declared_size is not None and declared_size > limit:
        await file.close()
        raise HTTPException(status_code=413, detail=f"上传文件不能超过 {limit // 1024 // 1024} MB")

    config = analyze_request_from_form(
        url=filename,
        force=force,
        use_llm=use_llm,
        api_base=api_base,
        api_key=api_key,
        model=model,
        model_modality=model_modality,
        temperature=temperature,
        max_tokens=max_tokens,
        max_input_chars=max_input_chars,
        chunk_chars=chunk_chars,
        request_timeout=request_timeout,
        custom_prompt=custom_prompt,
        key_point_count=key_point_count,
        show_emoji=show_emoji,
        allow_asr=allow_asr,
        asr_model=asr_model,
        asr_language=asr_language,
        asr_backend=asr_backend,
        asr_api_base=asr_api_base,
        asr_api_key=asr_api_key,
        notion_api_key=notion_api_key,
        notion_parent_id=notion_parent_id,
        obsidian_vault_path=obsidian_vault_path,
        feishu_app_id=feishu_app_id,
        feishu_app_secret=feishu_app_secret,
        feishu_folder_token=feishu_folder_token,
        sync_on_complete=sync_on_complete,
    )

    temp_file_path = None
    try:
        try:
            temp_file_path, digest = await stream_upload_to_tempfile(
                file, limit, suffix=Path(filename).suffix
            )
        except UploadTooLargeError as e:
            raise HTTPException(status_code=413, detail=str(e)) from e
        finally:
            await file.close()
        if temp_file_path.stat().st_size == 0:
            raise HTTPException(status_code=400, detail="上传文件不能为空")

        if not force:
            from web.library import find_reusable_local_analysis

            key = request_fingerprint(config, digest.hexdigest())
            active = job_manager._active_id(key)
            if active:
                return {"job_id": active, "reused": False}
            try:
                existing = await run_in_threadpool(
                    find_reusable_local_analysis, f"local_{digest.hexdigest()}", _lookup_db()
                )
            except sqlite3.Error:
                logger.warning("Local reuse lookup failed; analyzing anyway", exc_info=True)
                existing = None
            if existing is not None:
                active = job_manager._active_id(key)
                if active:
                    return {"job_id": active, "reused": False}
                video = {k: existing[k] for k in ("id", "title", "owner", "platform", "source", "duration")}
                job_id = await job_manager.submit_reused(existing["id"], video, config)
                return {"job_id": job_id, "reused": True, "record_id": existing["id"]}

        job_id = job_manager.submit_job(config, local_file_path=temp_file_path, digest=digest)
        temp_file_path = None  # the manager now owns this file
        return {"job_id": job_id, "reused": False}
    finally:
        if temp_file_path is not None:
            cleanup_upload(temp_file_path)


@router.get("/jobs", summary="查看在途任务及历史，优先返回未完成任务")
async def list_jobs_endpoint(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=2**63 - 1),
    _=Depends(verify_agent_token),
):
    result = await job_manager.list_jobs(limit, offset)
    await _add_media_status(result['items'])
    return result


async def _add_media_status(jobs):
    from core.runtime import archive_path
    from web.media_archive import annotate_jobs

    if any(job.get('record_id') for job in jobs):
        await run_in_threadpool(annotate_jobs, _lookup_db(), archive_path(), jobs)


@router.post("/jobs/{job_id}/pause", summary="暂停排队")
async def pause_job_endpoint(job_id: str, _=Depends(verify_agent_token)):
    return await job_manager.set_paused(job_id, True)


@router.post("/jobs/{job_id}/resume", summary="从队尾继续排队")
async def resume_job_endpoint(job_id: str, _=Depends(verify_agent_token)):
    return await job_manager.set_paused(job_id, False)


@router.post("/jobs/{job_id}/retry", status_code=202, summary="重试近期失败或取消的链接任务")
async def retry_job_endpoint(job_id: str, _=Depends(verify_agent_token)):
    return {"job_id": await job_manager.retry_job(job_id), "reused": False}


@router.get(
    "/jobs/{job_id}",
    summary="获取分析任务状态与耗时",
    description="轮询获取提交后台任务的当前执行状态、进度日志、最终记录 ID 或失败错误信息，同时包含创建时间与执行耗时。"
)
async def get_job_status_endpoint(
    job_id: str,
    _ = Depends(verify_agent_token)
):
    job = await job_manager.aget_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="未找到该任务")
    result = job_manager.describe_job(job_id, job)
    await _add_media_status([result])
    return result


@router.delete(
    "/jobs/{job_id}",
    status_code=202,
    summary="取消分析任务",
)
async def cancel_job_endpoint(job_id: str, _ = Depends(verify_agent_token)):
    job = await job_manager.cancel_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="未找到该任务")
    return {"status": job["status"], "message": public_text(job["message"]), "record_id": job.get("record_id")}
