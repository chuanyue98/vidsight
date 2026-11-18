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
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from starlette.concurrency import run_in_threadpool

from core import VideoSummaryError
from web.analysis import AnalysisService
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

def build_analysis_service() -> AnalysisService:
    from web.app import build_analysis_service as app_build_service
    return app_build_service()

async def _delayed_unlink(path: Path, delay: float = 5.0) -> None:
    await asyncio.sleep(delay)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Failed to clean up temp file after cancellation: %s", path)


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


class JobManager:
    def __init__(self) -> None:
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._active_tasks: Dict[str, asyncio.Task[None]] = {}
        self._started_jobs: set[str] = set()
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._db_path: Path | None = None
        try:
            max_jobs = int(os.environ.get("VIDSIGHT_AGENT_MAX_JOBS", "2"))
            if max_jobs <= 0:
                max_jobs = 2
        except ValueError:
            max_jobs = 2
        self._semaphore = asyncio.Semaphore(max_jobs)
        self._persist_locks: dict[str, asyncio.Lock] = {}
        self._last_progress_persist: Dict[str, float] = {}
        self._progress_persist_interval = 2.0
        self._last_clean_at = 0.0
        self._clean_interval = 30.0

    def configure_persistence(self, db_path: Path) -> None:
        self._db_path = db_path

    def recover_after_restart(self) -> None:
        if self._db_path is None:
            return
        from web.library import mark_incomplete_jobs_interrupted
        mark_incomplete_jobs_interrupted(self._db_path, time.time())

    def _spawn_background(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._background_tasks.add(t)
        t.add_done_callback(lambda t: _handle_background_task_done(t, self._background_tasks))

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
        # get_job() calls this on every status poll (~every 1.5s per active
        # job); throttle the sqlite DELETE so frequent polling doesn't put a
        # synchronous write on the event loop on every request.
        if now - self._last_clean_at >= self._clean_interval:
            self._last_clean_at = now
            self._delete_expired_persisted_jobs(now - 3600)

    def submit_job(
        self,
        config: AnalyzeRequest,
        local_file_path: Path | None = None,
        digest: "hashlib._Hash | None" = None,
    ) -> str:
        self.clean_old_jobs()
        job_id = str(uuid.uuid4())
        self._jobs[job_id] = {
            "id": job_id,
            "status": "queued",
            "message": "已入队，等待调度...",
            "step": None,
            "stage": None,
            "asr_progress": None,
            "download_progress": None,
            "video": None,
            "record_id": None,
            "error": None,
            "created_at": time.time(),
            "completed_at": None,
        }
        self._persist(job_id)
        task = asyncio.create_task(
            self._run_job(job_id, config, local_file_path, digest)
        )
        self._active_tasks[job_id] = task
        def on_done(task):
            started = job_id in self._started_jobs
            self._started_jobs.discard(job_id)
            _handle_active_task_done(task, self._active_tasks, job_id)
            if not started and local_file_path is not None:
                with contextlib.suppress(OSError):
                    local_file_path.unlink(missing_ok=True)

        task.add_done_callback(on_done)
        return job_id

    async def submit_reused(self, record_id: str, video: Dict[str, Any]) -> str:
        """Create an already-finished job that points at an existing record.
        No analysis runs: the job is born ``done`` so polling returns the
        record_id straight away."""
        self.clean_old_jobs()
        job_id = str(uuid.uuid4())
        now = time.time()
        self._jobs[job_id] = {
            "id": job_id,
            "status": "done",
            "message": "已有同链接的解析记录，已直接复用，未重新解析",
            "step": 4,
            "stage": None,
            "asr_progress": None,
            "download_progress": None,
            "video": video,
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

    async def cancel_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        job = self._jobs.get(job_id)
        if job is None:
            return await self.aget_job(job_id)
        if job["status"] not in ("queued", "running"):
            return job
        if job.get("record_id"):
            # The analysis record is already saved: the parse effectively
            # succeeded, only post-save work (archive/sync) was cut short.
            # Reporting "cancelled" would invite re-parsing (and re-spending
            # LLM tokens on) a record that exists.
            job["status"] = "done"
            job["message"] = "记录已保存；取消请求只中止了收尾任务"
        else:
            job["status"] = "cancelled"
            job["message"] = "任务已取消"
        job["error"] = None
        job["completed_at"] = time.time()
        task = self._active_tasks.get(job_id)
        if task is not None and not task.done():
            task.cancel()
        await self._persist_now(job_id)
        return job

    async def _persist_elapsed(self, job_id: str, record_id: str, payload: Dict[str, Any]) -> None:
        raw_summary = payload.get("summary") or {}
        if raw_summary.get("elapsed_seconds") is not None:
            return
        if self._db_path is None:
            return
        from web.library import update_analysis_summary

        elapsed_seconds = round(time.time() - self._jobs[job_id]["created_at"], 1)
        summary = {**raw_summary, "elapsed_seconds": elapsed_seconds}
        try:
            await run_in_threadpool(update_analysis_summary, record_id, summary, self._db_path)
        except sqlite3.OperationalError:
            logger.debug("Skipped _persist_elapsed write (analyses table unavailable)", exc_info=True)

    async def _handle_job_event(self, job_id: str, event: dict) -> bool:
        """Apply one analysis event to job state.

        Returns False when the job has been removed (caller should stop
        iterating); True otherwise (terminal or progress event processed).
        """
        if job_id not in self._jobs:
            return False
        if "msg" in event:
            self._jobs[job_id]["message"] = event["msg"]
        if "step" in event:
            step_val = event["step"]
            self._jobs[job_id]["step"] = step_val
            if isinstance(step_val, (int, float)) and step_val > 1:
                self._jobs[job_id]["stage"] = None
                self._jobs[job_id]["asr_progress"] = None
                self._jobs[job_id]["download_progress"] = None
        if "stage" in event:
            self._jobs[job_id]["stage"] = event["stage"]
        if "asr_progress" in event:
            self._jobs[job_id]["asr_progress"] = event["asr_progress"]
        if "download_progress" in event:
            self._jobs[job_id]["download_progress"] = event["download_progress"]
        if "video" in event:
            self._jobs[job_id]["video"] = event["video"]
        if "saved" in event:
            # The analysis record is durably in the library now. A cancel
            # arriving after this point must not mark the job cancelled —
            # the work the user cares about already succeeded.
            self._jobs[job_id]["record_id"] = event["saved"]
        terminal = False
        if event.get("done") and "payload" in event:
            payload = event["payload"]
            record_id = payload["video"]["id"]
            self._jobs[job_id]["status"] = "done"
            self._jobs[job_id]["record_id"] = record_id
            self._jobs[job_id]["completed_at"] = time.time()
            await self._persist_elapsed(job_id, record_id, payload)
            terminal = True
        elif "error" in event:
            self._jobs[job_id]["status"] = "error"
            self._jobs[job_id]["error"] = event["error"]
            self._jobs[job_id]["completed_at"] = time.time()
            terminal = True
        if terminal:
            await self._persist_now(job_id)
        else:
            self._persist_throttled(job_id)
        return True

    async def _run_job(
        self,
        job_id: str,
        config: AnalyzeRequest,
        local_file_path: Path | None = None,
        digest: "hashlib._Hash | None" = None,
    ) -> None:
        async with self._semaphore:
            if job_id not in self._jobs:
                return
            self._started_jobs.add(job_id)
            self._jobs[job_id]["status"] = "running"
            self._jobs[job_id]["message"] = "分析任务已启动..."
            self._persist(job_id)

            from starlette.background import BackgroundTasks
            bg_tasks = BackgroundTasks()
            service = build_analysis_service()
            temp_file_path: Path | None = None
            need_delayed_unlink = False

            try:
                if local_file_path is not None:
                    temp_file_path = local_file_path
                    if digest is None:
                        digest = await run_in_threadpool(_hash_file, temp_file_path)

                    async def run_local_analysis() -> None:
                        async for event in service.analyze_local_file(
                            file_path=temp_file_path,
                            filename=config.url,
                            config=config,
                            digest=digest,
                            background_tasks=bg_tasks,
                        ):
                            if not await self._handle_job_event(job_id, event):
                                return

                    await asyncio.wait_for(run_local_analysis(), timeout=1800.0)
                else:
                    async def run_analysis() -> None:
                        async for event in service.analyze_url(config, bg_tasks):
                            if not await self._handle_job_event(job_id, event):
                                return

                    await asyncio.wait_for(run_analysis(), timeout=1800.0)

                if job_id in self._jobs and self._jobs[job_id]["status"] == "running":
                    self._jobs[job_id]["status"] = "done"
                    self._jobs[job_id]["completed_at"] = time.time()
                    await self._persist_now(job_id)

            except asyncio.TimeoutError:
                need_delayed_unlink = True
                logger.error("Job %s timed out after 30 minutes", job_id)
                if job_id in self._jobs:
                    self._jobs[job_id]["status"] = "error"
                    self._jobs[job_id]["error"] = "任务执行超时 (最大限制 30 分钟)"
                    self._jobs[job_id]["completed_at"] = time.time()
                    await self._persist_now(job_id)
            except asyncio.CancelledError:
                # cancel_job has already persisted the terminal state. Let the
                # task finish quietly; ASR worker threads cannot be forcibly
                # interrupted, but no later LLM/save/archive work is started.
                need_delayed_unlink = True
                raise
            except Exception as e:
                logger.exception("Error executing background job %s", job_id)
                if job_id in self._jobs:
                    self._jobs[job_id]["status"] = "error"
                    self._jobs[job_id]["error"] = f"系统错误: {e}"
                    self._jobs[job_id]["completed_at"] = time.time()
                    await self._persist_now(job_id)
            finally:
                if not need_delayed_unlink:
                    for task in bg_tasks.tasks:
                        t = asyncio.create_task(task())
                        self._background_tasks.add(t)
                        t.add_done_callback(lambda t: _handle_background_task_done(t, self._background_tasks))
                else:
                    from web.analysis import schedule_asr_temp_cleanup, unregister_asr_temp_dir

                    for task in bg_tasks.tasks:
                        if getattr(task.func, "__name__", "") == "archive_task":
                            if task.kwargs.get("cleanup_temp"):
                                video_arg = task.args[5] if len(task.args) > 5 else None
                                service.cleanup_asr_temp_parent(video_arg)
                            temp_key = task.kwargs.get("temp_key")
                            if temp_key is not None:
                                if task.args[5] if len(task.args) > 5 else None:
                                    unregister_asr_temp_dir(temp_key)
                                else:
                                    schedule_asr_temp_cleanup(temp_key)
                if temp_file_path is not None and temp_file_path.exists():
                    if need_delayed_unlink:
                        # The ASR worker thread behind analyze_local_file
                        # can't be forcibly interrupted and may still be
                        # reading temp_file_path right after cancellation/timeout;
                        # give it a grace period instead of deleting the
                        # file out from under it.
                        t = asyncio.create_task(_delayed_unlink(temp_file_path))
                        self._background_tasks.add(t)
                        t.add_done_callback(lambda t: _handle_background_task_done(t, self._background_tasks))
                    else:
                        with contextlib.suppress(OSError):
                            temp_file_path.unlink(missing_ok=True)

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
        raise HTTPException(status_code=400, detail=str(exc))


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
        from web.app import DB_PATH
        from web.library import find_existing_record_by_url, find_reusable_analysis

        target_db = job_manager._db_path or DB_PATH
        lookup_fn = find_existing_record_by_url if request.extract_only else find_reusable_analysis
        try:
            existing = await run_in_threadpool(lookup_fn, request.url, target_db)
        except sqlite3.Error:
            # Reuse is only a cost optimization; if the lookup itself fails,
            # fall through to a normal analysis instead of failing the submit.
            logger.warning("Reuse lookup failed; analyzing anyway", exc_info=True)
            existing = None
        if existing is not None:
            video = {k: existing[k] for k in ("id", "title", "owner", "platform", "source", "duration")}
            job_id = await job_manager.submit_reused(existing["id"], video)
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


    try:
        temp_file_path, digest = await stream_upload_to_tempfile(
            file, limit, suffix=Path(filename).suffix
        )
    except UploadTooLargeError as e:
        raise HTTPException(status_code=413, detail=str(e)) from e
    finally:
        await file.close()

    if temp_file_path.stat().st_size == 0:
        with contextlib.suppress(OSError):
            temp_file_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="上传文件不能为空")

    entry_id = f"local_{digest.hexdigest()}"
    if not force:
        from web.app import DB_PATH
        from web.library import find_reusable_local_analysis

        target_db = job_manager._db_path or DB_PATH
        try:
            existing = await run_in_threadpool(find_reusable_local_analysis, entry_id, target_db)
        except sqlite3.Error:
            logger.warning("Local reuse lookup failed; analyzing anyway", exc_info=True)
            existing = None
        if existing is not None:
            with contextlib.suppress(OSError):
                temp_file_path.unlink(missing_ok=True)
            video = {k: existing[k] for k in ("id", "title", "owner", "platform", "source", "duration")}
            job_id = await job_manager.submit_reused(existing["id"], video)
            return {"job_id": job_id, "reused": True, "record_id": existing["id"]}


    try:
        job_id = job_manager.submit_job(config, local_file_path=temp_file_path, digest=digest)
    except Exception:
        with contextlib.suppress(OSError):
            temp_file_path.unlink(missing_ok=True)
        raise
    return {"job_id": job_id, "reused": False}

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
        "stage": job.get("stage"),
        "asr_progress": job.get("asr_progress"),
        "download_progress": job.get("download_progress"),
        "created_at": created_at,
        "elapsed_seconds": round(elapsed, 1),
    }
    res["reused"] = bool(job.get("reused", False))
    if job["status"] == "done":
        res["record_id"] = job["record_id"]
    elif job["status"] == "error":
        res["error"] = job["error"]
    return res


@router.delete(
    "/jobs/{job_id}",
    status_code=202,
    summary="取消分析任务",
)
async def cancel_job_endpoint(job_id: str, _ = Depends(verify_agent_token)):
    job = await job_manager.cancel_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="未找到该任务")
    return {"status": job["status"], "message": job["message"]}
