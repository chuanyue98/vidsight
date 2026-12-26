from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
import weakref
from concurrent.futures import Future
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from starlette.background import BackgroundTasks
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

import core.asr
import core.net
from core import (
    SubtitleLine,
    VideoSummaryError,
    archive_content,
    archive_cover,
    transcript_lines_to_prompt_text,
    transcript_lines_to_text,
    transcript_lines_to_timestamped_text,
)
from core.archive import _AUDIO_ARCHIVE_SUFFIXES, find_archive_video, safe_archive_id
from core.export import to_srt
from core.llm_capabilities import ModelCapabilities, resolve_model_capabilities
from core.perception import (
    _resolve_archive_file,
    apply_ocr_to_blocks_and_lines,
    build_raw_payload,
    encode_media_file_for_native_video,
    enrich_with_ocr,
    prepare_vision_image_inputs,
    sample_video_keyframes,
    serialize_raw_content,
)
from core.platform_errors import PlatformError
from platforms.base import ContentInfo, ContentItem
from platforms.options import ocr_scope
from web import media_archive
from web.job_inputs import public_text
from web.media_workers import ManagedBackgroundTasks, media_workers
from web.schemas import AnalyzeRequest, ExtractRequest, OcrRecordRequest, SyncRequest
from web.summary_schema import normalize_summary

_AUDIO_ONLY_SUFFIXES = frozenset({".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac"})


def transcribe_audio(*args, **kwargs):
    return core.asr.transcribe_local_file(*args, **kwargs)


def transcribe_local_file(*args, **kwargs):
    return core.asr.transcribe_local_file(*args, **kwargs)


def download_audio(
    url: str,
    work_dir: Path,
    progress_callback: Callable[[float, float], None] | None = None,
) -> Path:
    return core.net.download_audio(url, work_dir, progress_callback=progress_callback)


def download_video_and_audio(
    url: str,
    work_dir: Path,
    progress_callback: Callable[[float, float], None] | None = None,
) -> tuple[Path, Path]:
    return core.net.download_video_and_audio(url, work_dir, progress_callback=progress_callback)


logger = logging.getLogger(__name__)


class ClientDisconnected(VideoSummaryError):
    """Raised when the SSE client disconnects mid-analysis so we stop spending
    CPU/LLM on a result nobody will read."""


class ResummarizeInputError(VideoSummaryError):
    """Raised when a stored record lacks usable text or media inputs to summarize."""


async def _ensure_connected(request: Request | None) -> None:
    if request is not None and await request.is_disconnected():
        raise ClientDisconnected("客户端已断开连接，已中止分析")


def _analysis_error(exc: Exception, config: AnalyzeRequest, code: str, *, local: bool = False) -> dict[str, str]:
    if isinstance(exc, PlatformError):
        return {"error": exc.hint, "error_code": exc.code}
    if isinstance(exc, sqlite3.Error):
        return {"error": "内容库读写失败，请检查磁盘空间与权限。", "error_code": "storage_error"}
    if isinstance(exc, ClientDisconnected):
        return {"error": str(exc), "error_code": "client_disconnected"}
    if isinstance(exc, VideoSummaryError):
        message = public_text(str(exc), config)
    else:
        logger.warning("Analysis failed at %s (%s)", code, type(exc).__name__)
        message = "本地解析错误" if local else "系统错误"
        if code == "asr_failed":
            message += "：语音转写失败，请检查媒体文件和转写配置"
        elif code == "summary_failed":
            message += "：摘要生成失败，请检查模型配置或稍后重试"
        elif isinstance(exc, OSError):
            message = "网络或 IO 错误，请稍后重试"
    return {"error": message, "error_code": code}


# Every analysis owns a unique key. Only directories created by mkdtemp are
# registered; a supplied work_dir must never be inferred from a media filename.

_ASR_TEMP_DIRS: dict[str, Path] = {}
_ASR_TEMP_DIRS_LOCK = threading.Lock()
# Generous ceiling: agent jobs time out at 30 minutes; SSE paths have no
# timeout, so give the abandoned worker plenty of time to finish before its
# files disappear underneath it.
_DELAYED_TEMP_CLEANUP_SECONDS = 45 * 60
_STALE_TEMP_MAX_AGE_HOURS = 24


def register_asr_temp_dir(entry_id: str, path: Path) -> None:
    with _ASR_TEMP_DIRS_LOCK:
        # Keep the first registration: the same content parsed concurrently
        # twice creates two dirs; if the second overwrote, a disconnect of
        # the first request would later delete the second run's dir.
        _ASR_TEMP_DIRS.setdefault(entry_id, path)


def unregister_asr_temp_dir(entry_id: str) -> None:
    with _ASR_TEMP_DIRS_LOCK:
        _ASR_TEMP_DIRS.pop(entry_id, None)


def schedule_asr_temp_cleanup(entry_id: str, delay: float = _DELAYED_TEMP_CLEANUP_SECONDS) -> bool:
    """Pop the entry's registered temp dir and rmtree it after ``delay``.

    Returns True when a dir was registered (a cleanup got scheduled), False
    when the entry had none (e.g. the worker never got as far as creating
    one, or it used a user-specified work_dir which we must never touch).
    """
    with _ASR_TEMP_DIRS_LOCK:
        path = _ASR_TEMP_DIRS.pop(entry_id, None)
    if path is None:
        return False
    if delay <= 0:
        shutil.rmtree(path, ignore_errors=True)
        return True
    timer = threading.Timer(delay, shutil.rmtree, [path], {"ignore_errors": True})
    timer.daemon = True
    timer.start()
    return True


def sweep_stale_asr_temp_dirs(max_age_hours: float = _STALE_TEMP_MAX_AGE_HOURS) -> None:
    """Remove stale vidsight-asr-* dirs and vidsight-upload-* temp files older than max_age_hours."""
    cutoff = time.time() - max_age_hours * 3600
    temp_root = Path(tempfile.gettempdir())
    for pattern in ("vidsight-asr-*", "vidsight-upload-*"):
        try:
            candidates = list(temp_root.glob(pattern))
        except OSError:
            continue
        for path in candidates:
            try:
                if path.stat().st_mtime >= cutoff:
                    continue
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                elif path.is_file():
                    path.unlink(missing_ok=True)
            except OSError:
                continue


def _asr_pool(config: AnalyzeRequest) -> str:
    backend = core.asr.normalize_backend(config.asr_backend or os.getenv("VIDSIGHT_ASR", ""))
    return "media" if backend == "cloud" else "asr"


class _MediaRun:
    """Transfer temporary media from a single analysis run to its archive worker."""

    def __init__(self) -> None:
        self.key = uuid.uuid4().hex
        self.worker: Future | None = None
        self.closed = False
        self.stage = "asr"
        self.current = 0.0
        self.total = 0.0
        self.lock = threading.Lock()

    def generation(self, content: ContentItem) -> str:
        if content.info.content_type == 'audio' or (content.info.content_type == 'video' and content.platform != 'netease'):
            return media_archive.PENDING + self.key
        return self.key

    def set(self, stage: str, current: float, total: float) -> None:
        with self.lock:
            self.stage = stage
            self.current = current
            self.total = total

    def start_asr(self, config: AnalyzeRequest, work: Callable, *, upload: Path | None = None) -> None:
        self.worker = media_workers.submit(_asr_pool(config), work, upload=upload)

    async def progress(self, request: Request | None, *, transcript: bool = False) -> AsyncIterator[dict]:
        assert self.worker is not None
        last: tuple[str, int] | None = None
        while not self.worker.done():
            await _ensure_connected(request)
            await asyncio.sleep(0.3)
            with self.lock:
                stage, current, total = self.stage, self.current, self.total
            if total <= 0:
                continue
            pct = min(current / total, 0.99 if transcript or stage == "download" else 0.95)
            percent = int(pct * 100)
            if last and last[0] == stage and last[1] >= percent:
                continue
            last = stage, percent
            if stage == "download":
                message = f"正在下载媒体... {percent}% ({current / 2**20:.1f}/{total / 2**20:.1f} MB)"
            else:
                message = f"{'语音' if transcript else 'ASR '}转写中... {percent}%"
            yield {
                "step": 2 if transcript and stage == "asr" else 1,
                "stage": stage, "msg": message, f"{stage}_progress": pct,
            }

    def result(self) -> Any:
        assert self.worker is not None and self.worker.done()
        return self.worker.result()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self.worker is None:
            schedule_asr_temp_cleanup(self.key, delay=0)
            return
        # cancel() only prevents queued work. Delay cleanup until the actual
        # thread exits, even when cancellation precedes directory registration.
        self.worker.cancel()
        key = self.key
        self.worker.add_done_callback(lambda _: schedule_asr_temp_cleanup(key, delay=0))


@dataclass
class AnalysisDependencies:
    resolve_content: Callable[[str, str | None], ContentItem]
    summarize_with_llm: Callable[[ContentInfo, str, AnalyzeRequest], dict[str, Any]]
    summarize_locally: Callable[[ContentInfo, list[Any]], dict[str, Any]]
    save_analysis: Callable[[dict[str, Any]], None]
    update_archive: Callable[..., None]
    update_analysis_pic: Callable[[str, str, Path], None]


def build_entry_id(platform: str, info: ContentInfo, source_url: str = "") -> str:
    """Namespace the DB primary key for a new record by platform and page.

    Without this, two platforms that happen to emit the same raw external_id
    collide, and bilibili's different pages of the same BV share one bare
    bvid id and overwrite each other. This only changes how new ids are
    minted -- existing rows already in the DB keep their old bare-external_id
    primary key, so no migration/backfill is needed.
    """
    external_id = info.external_id
    if not external_id:
        # Use the same URL fingerprint as CLI extraction when the provider
        # has no stable ID, instead of colliding on one row for the platform.
        external_id = hashlib.sha256(source_url.encode()).hexdigest()[:16] if source_url else "local"
    page_no = (info.metadata or {}).get("page_no")
    if page_no and str(page_no) != "1":
        return f"{platform}:{external_id}:p{page_no}"
    return f"{platform}:{external_id}"


def _sync_request_from_config(config: AnalyzeRequest) -> "SyncRequest":
    """Extract sync-related fields from an AnalyzeRequest into a SyncRequest."""
    return SyncRequest(
        notion_api_key=config.notion_api_key,
        notion_parent_id=config.notion_parent_id,
        obsidian_vault_path=config.obsidian_vault_path,
        feishu_app_id=config.feishu_app_id,
        feishu_app_secret=config.feishu_app_secret,
        feishu_folder_token=config.feishu_folder_token,
    )


def _generated_summary(value: Any, mode: str, title: str) -> dict[str, Any]:
    # Older AnalysisDependencies implementations used one text field instead of
    # overview. Do not let an alias mask a present-but-invalid overview.
    if isinstance(value, dict) and "overview" not in value:
        for field in ("summary", f"{mode}_result"):
            if field in value:
                value = {**value, "overview": value[field]}
                break
    return normalize_summary(value, fallback_title=title, strict=True)


class AnalysisService:
    def __init__(
        self,
        *,
        db_path: Path,
        archive_dir: Path,
        dependencies: AnalysisDependencies,
    ) -> None:
        self.db_path = db_path
        self.archive_dir = archive_dir
        self.deps = dependencies

    def _call_resolve_content(
        self,
        url: str,
        cookies: str | None,
        *,
        include_ocr: bool = True,
    ) -> ContentItem:
        fn = self.deps.resolve_content
        extra_kwargs: dict[str, Any] = {}
        try:
            params = inspect.signature(fn).parameters
            accepts_include_ocr = "include_ocr" in params or (
                not include_ocr
                and any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            )
            if accepts_include_ocr:
                extra_kwargs["include_ocr"] = include_ocr
        except (TypeError, ValueError):
            pass

        with ocr_scope(include_ocr):
            try:
                return fn(url, cookies, **extra_kwargs)
            except TypeError as exc:
                if "positional argument" in str(exc):
                    return fn(url, **extra_kwargs)
                raise

    def _call_summarize_with_llm(
        self,
        info: ContentInfo,
        llm_input: str,
        config: AnalyzeRequest,
        media_inputs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        fn = self.deps.summarize_with_llm
        if not media_inputs:
            return fn(info, llm_input, config)
        try:
            params = inspect.signature(fn).parameters
            accepts_media = "media_inputs" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            )
        except (TypeError, ValueError):
            accepts_media = False
        if accepts_media:
            return fn(info, llm_input, config, media_inputs=media_inputs)
        if (llm_input or "").strip():
            return fn(info, llm_input, config)
        raise VideoSummaryError("当前摘要依赖不支持无文本的多模态媒体输入")

    async def _summarize_in_worker(
        self, info: ContentInfo, text: str, config: AnalyzeRequest,
        media_inputs: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        from anyio.to_thread import run_sync

        from web.summary_runtime import summary_cancel_event

        # JobManager supplies its own event. SSE and the CLI also need to signal
        # the running thread when their awaiting coroutine is cancelled.
        event = summary_cancel_event.get() or threading.Event()
        token = summary_cancel_event.set(event)
        try:
            return await run_sync(
                self._call_summarize_with_llm, info, text, config, media_inputs,
                abandon_on_cancel=True,
            )
        except asyncio.CancelledError:
            event.set()
            raise
        finally:
            summary_cancel_event.reset(token)

    async def _save_payload(self, payload: dict[str, Any]) -> None:
        try:
            await run_in_threadpool(self.deps.save_analysis, payload)
        except TypeError as exc:
            if "positional argument" in str(exc):
                await run_in_threadpool(self.deps.save_analysis, payload, self.db_path)
            else:
                raise

    async def _save_raw_payload(
        self, payload: dict[str, Any], entry_id: str, generation: str | None = None,
    ) -> dict[str, Any] | None:
        """Save a raw record, or return the existing record protected from overwrite."""
        from web.library import load_analysis_detail, save_analysis

        if generation:
            payload = {**payload, "_archive_generation": generation}
        if await run_in_threadpool(save_analysis, payload, self.db_path, replace_raw_only=True):
            return None
        return await run_in_threadpool(load_analysis_detail, entry_id, self.db_path, self.archive_dir)

    def _find_archived_media(self, entry_id: str) -> Path | None:
        from web.library import load_analysis_archive

        # Legacy directories can belong to several IDs. Only reuse a legacy
        # file when the exact record points to it.
        files = load_analysis_archive(entry_id, self.db_path).get("files")
        if isinstance(files, list):
            for media_type in ("video", "audio"):
                for file in files:
                    if not isinstance(file, dict) or file.get("type") != media_type:
                        continue
                    url = file.get("path")
                    if isinstance(url, str):
                        path = _resolve_archive_file(url, self.archive_dir)
                        if path is not None:
                            return path

        archive_subdir = self.archive_dir / safe_archive_id(entry_id)
        video = find_archive_video(archive_subdir)
        if video is not None:
            return video
        return next((
            path for path in sorted(archive_subdir.glob("audio.*"))
            if path.is_file() and path.suffix.lower() in _AUDIO_ARCHIVE_SUFFIXES
        ), None)

    @staticmethod
    def _payload_to_content_item(payload: dict[str, Any], fallback_url: str = "") -> ContentItem:
        video = payload.get("video") or {}
        transcript = payload.get("transcript") or {}
        lines_raw = transcript.get("lines") or []
        lines = [
            SubtitleLine(
                start=float(line.get("start") or 0.0),
                end=float(line.get("end") or 0.0),
                text=str(line.get("text") or ""),
            )
            for line in lines_raw
            if isinstance(line, dict)
        ]
        if not lines and (transcript.get("plain_text") or "").strip():
            lines = [SubtitleLine(start=0.0, end=0.0, text=str(transcript["plain_text"]).strip())]
        blocks = transcript.get("blocks") or []
        content_type = video.get("content_type") or "video"
        info = ContentInfo(
            title=video.get("title") or "",
            content_type=content_type,
            external_id=video.get("external_id") or video.get("id"),
            owner=video.get("owner"),
            author=video.get("owner"),
            description=video.get("description"),
            pic=video.get("pic"),
            owner_pic=video.get("owner_pic"),
            duration=video.get("duration"),
            embed_url=video.get("embed_url"),
        )
        return ContentItem(
            platform=video.get("platform") or "unknown",
            info=info,
            source_url=video.get("source_url") or fallback_url,
            media_url=video.get("media_url"),
            embed_url=video.get("embed_url"),
            images=list(video.get("images") or []) or None,
            blocks=list(blocks) or None,
            transcript=lines or None,
            transcript_source=video.get("source"),
            requires_asr=not bool(lines) and not bool(blocks) and content_type in ("video", "audio"),
        )

    def _load_existing_if_valid(self, entry_id: str) -> dict[str, Any] | None:
        from web.library import AnalysisNotFound, load_analysis_detail

        try:
            payload = load_analysis_detail(entry_id, self.db_path, self.archive_dir)
        except (AnalysisNotFound, Exception):
            return None
        summary = payload.get("summary")
        if isinstance(summary, dict) and "raw" in summary:
            return None
        return payload

    def _run_with_work_dir(
        self,
        entry_id: str,
        config: AnalyzeRequest,
        fn: Callable[[Path], Any],
        *,
        temp_key: str | None = None,
    ) -> Any:
        actual_work_dir = (
            Path(config.work_dir).expanduser() if config.work_dir.strip() else None
        )
        if actual_work_dir is not None:
            actual_work_dir.mkdir(parents=True, exist_ok=True)
            return fn(actual_work_dir)

        reg_key = temp_key or entry_id
        temp_dir_str = tempfile.mkdtemp(prefix="vidsight-asr-")
        work_path = Path(temp_dir_str)
        register_asr_temp_dir(reg_key, work_path)
        try:
            return fn(work_path)
        except Exception:
            shutil.rmtree(work_path, ignore_errors=True)
            unregister_asr_temp_dir(reg_key)
            raise

    def _queue_archive(
        self, tasks: BackgroundTasks, content: ContentItem, entry_id: str,
        run: _MediaRun | None = None, cached_video_path: str | None = None,
    ) -> None:
        run = run or _MediaRun()
        generation = run.generation(content)
        db = self.db_path

        def release():
            if not run.closed:
                run.close()
                media_archive.fail(db, entry_id, generation)

        if isinstance(tasks, ManagedBackgroundTasks):
            tasks.resources.callback(release)
        else:
            # Starlette may abandon a response without invoking its background
            # callbacks. Do not keep the response (or its other tasks) alive.
            weakref.finalize(tasks, release)
        tasks.add_task(
            self._archive_in_worker, run=run, url=content.source_url, platform=content.platform,
            external_id=entry_id, images=content.images, entry_id=entry_id,
            existing_video_path=cached_video_path, cleanup_temp=False, generation=generation,
            content_type=content.info.content_type, media_url=content.media_url,
        )

    async def _archive_in_worker(self, run: _MediaRun, **kwargs: Any) -> None:
        if run.closed:
            return
        try:
            run.worker = media_workers.submit("archive", partial(self.archive_task, **kwargs))
            await asyncio.wrap_future(run.worker)
        except BaseException:
            media_archive.fail(self.db_path, kwargs['entry_id'], kwargs['generation'])
            raise
        finally:
            run.close()

    @staticmethod
    def _queue_sync(tasks: BackgroundTasks | None, config: AnalyzeRequest, entry_id: str, db: Path) -> None:
        if config.sync_on_complete and tasks is not None:
            from web.sync import sync_analysis
            tasks.add_task(sync_analysis, entry_id, _sync_request_from_config(config), db)

    async def extract_only_url(
        self,
        req: ExtractRequest,
        background_tasks: BackgroundTasks | None = None,
    ) -> dict[str, Any]:
        """Stage 1: extract raw platform content without running ASR or LLM."""
        if req.save_to_library and not req.force:
            from web.library import find_existing_record_by_url, load_analysis_detail

            existing = await run_in_threadpool(find_existing_record_by_url, req.url, self.db_path)
            if existing is not None:
                payload = await run_in_threadpool(
                    load_analysis_detail, existing["id"], self.db_path, self.archive_dir
                )
                item = self._payload_to_content_item(payload, fallback_url=req.url)
                return {
                    "extracted": serialize_raw_content(item, entry_id=existing["id"]),
                    "saved_id": existing["id"],
                    "reused": True,
                    "record": payload,
                }

        content = await run_in_threadpool(
            self._call_resolve_content,
            req.url,
            req.zhihu_cookies,
            include_ocr=req.include_ocr,
        )
        info = content.info
        entry_id = build_entry_id(content.platform, info, content.source_url or req.url)

        if req.save_to_library and not req.force:
            existing_by_id = await run_in_threadpool(self._load_existing_if_valid, entry_id)
            if existing_by_id is not None:
                return {
                    "extracted": serialize_raw_content(content, entry_id=entry_id),
                    "saved_id": entry_id,
                    "reused": True,
                    "record": existing_by_id,
                }

        if req.save_to_library and info.pic and info.pic.startswith(("http://", "https://")):
            local = await run_in_threadpool(
                archive_cover, info.pic, entry_id, content.source_url, self.archive_dir
            )
            if local:
                info.pic = local

        raw_data = serialize_raw_content(content, entry_id=entry_id)
        if not req.save_to_library:
            return {"extracted": raw_data, "saved_id": None, "reused": False}

        payload = build_raw_payload(content, entry_id)
        run = _MediaRun() if req.allow_archive and background_tasks is not None else None
        protected_record = await self._save_raw_payload(payload, entry_id, run.generation(content) if run else None)
        if protected_record is not None:
            return {
                "extracted": raw_data,
                "saved_id": entry_id,
                "reused": True,
                "record": protected_record,
            }

        if run is not None and background_tasks is not None:
            self._queue_archive(background_tasks, content, entry_id, run)

        return {
            "extracted": raw_data,
            "saved_id": entry_id,
            "reused": False,
            "record": payload,
        }

    async def ocr_record(
        self,
        record_id: str,
        req: OcrRecordRequest,
    ) -> dict[str, Any]:
        """Stage 2: run OCR over stored images and update transcript/blocks idempotently."""
        from web.library import load_analysis_detail, update_analysis_blocks_and_transcript

        record = await run_in_threadpool(
            load_analysis_detail, record_id, self.db_path, self.archive_dir
        )
        video = record.get("video") or {}
        transcript = record.get("transcript") or {}
        archive = record.get("archive") or {}

        images = list(video.get("images") or [])
        if not images and isinstance(archive, dict) and archive.get("images"):
            images = list(archive["images"])
        if not images:
            raise VideoSummaryError("该记录没有可供 OCR 的图片")

        source_url = video.get("source_url") or None
        title = video.get("title") or ""
        ocr_text = await run_in_threadpool(
            enrich_with_ocr,
            images,
            referer=source_url,
            archive_dir=self.archive_dir,
            max_images=req.max_images,
        )

        existing_blocks = list(transcript.get("blocks") or [])
        existing_lines_raw = list(transcript.get("lines") or [])
        existing_lines = [
            SubtitleLine(
                start=float(line.get("start") or 0.0),
                end=float(line.get("end") or 0.0),
                text=str(line.get("text") or ""),
            )
            for line in existing_lines_raw
            if isinstance(line, dict)
        ]

        if not (ocr_text or "").strip():
            return {
                "status": "ok",
                "ocr_text": "",
                "blocks": existing_blocks,
                "transcript": {
                    "plain_text": transcript.get("plain_text") or "",
                    "timestamped_text": transcript.get("timestamped_text") or "",
                    "lines": existing_lines_raw,
                },
            }

        if not existing_lines and (plain_text := (transcript.get("plain_text") or "").strip()):
            existing_lines = [SubtitleLine(start=0.0, end=0.0, text=plain_text)]

        new_blocks, new_lines = apply_ocr_to_blocks_and_lines(
            existing_blocks,
            existing_lines,
            ocr_text,
            fallback_title=title,
        )
        plain_text = transcript_lines_to_text(new_lines)
        timestamped_text = transcript_lines_to_timestamped_text(new_lines)
        lines_dicts = [asdict(line) for line in new_lines]

        await run_in_threadpool(
            update_analysis_blocks_and_transcript,
            record_id,
            plain_text,
            timestamped_text,
            lines_dicts,
            new_blocks,
            self.db_path,
        )
        return {
            "status": "ok",
            "ocr_text": ocr_text,
            "blocks": new_blocks,
            "transcript": {
                "plain_text": plain_text,
                "timestamped_text": timestamped_text,
                "lines": lines_dicts,
            },
        }

    @staticmethod
    def _supports_multimodal_media(caps: ModelCapabilities, is_audio_only: bool) -> bool:
        if is_audio_only:
            return caps.supports_audio
        return caps.supports_video or caps.supports_images

    @staticmethod
    def _encode_media_inputs(media_path: Path, caps: ModelCapabilities) -> list[dict[str, Any]]:
        if caps.supports_video:
            return encode_media_file_for_native_video(media_path)
        if caps.supports_images:
            return sample_video_keyframes(media_path)
        return []

    def build_record_media_inputs(
        self,
        record_id: str,
        record: dict[str, Any],
        model: str,
        model_modality: str = "auto",
        *,
        has_text: bool = True,
        include_video_when_has_text: bool = True,
    ) -> list[dict[str, Any]]:
        """Collect vision/video/audio media inputs for a stored record."""
        caps = resolve_model_capabilities(model, model_modality)
        if not caps.is_multimodal:
            return []

        video = record.get("video") or {}
        source_url = video.get("source_url") or None
        images = list(video.get("images") or [])
        media_inputs: list[dict[str, Any]] = []

        if images and caps.supports_images:
            media_inputs.extend(
                prepare_vision_image_inputs(
                    images,
                    referer=source_url,
                    archive_dir=self.archive_dir,
                )
            )

        archived_media = self._find_archived_media(record_id)
        if archived_media is not None and (
            not has_text or (include_video_when_has_text and caps.supports_video)
        ):
            is_audio_only = archived_media.suffix.lower() in _AUDIO_ONLY_SUFFIXES
            if self._supports_multimodal_media(caps, is_audio_only):
                media_inputs.extend(self._encode_media_inputs(archived_media, caps))

        return media_inputs

    async def resummarize_record(
        self,
        record_id: str,
        config: AnalyzeRequest,
        *,
        persist: bool = True,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Stage 3: summarize a stored record using transcript and/or multimodal media."""
        from platforms.media_helpers import blocks_to_full_sections
        from web.library import load_analysis_detail, update_analysis_summary

        record = await run_in_threadpool(
            load_analysis_detail, record_id, self.db_path, self.archive_dir
        )
        video = record.get("video") or {}
        transcript = record.get("transcript") or {}
        raw_lines = transcript.get("lines") or []
        lines = [
            SubtitleLine(
                start=float(line.get("start") or 0.0),
                end=float(line.get("end") or 0.0),
                text=str(line.get("text") or ""),
            )
            for line in raw_lines
            if isinstance(line, dict) and (line.get("text") or "").strip()
        ]
        if not lines and (plain_text := (transcript.get("plain_text") or "").strip()):
            lines = [SubtitleLine(start=0.0, end=0.0, text=plain_text)]

        blocks = transcript.get("blocks") or []
        metadata: dict[str, Any] = {}
        if blocks:
            sections = blocks_to_full_sections(blocks)
            if sections:
                metadata["sections"] = sections

        owner_val = video.get("owner") or ""
        info = ContentInfo(
            title=video.get("title") or "",
            content_type=video.get("content_type") or "video",
            external_id=video.get("external_id") or video.get("id") or record_id,
            author=owner_val or None,
            owner=owner_val,
            description=video.get("description") or "",
            pic=video.get("pic"),
            owner_pic=video.get("owner_pic"),
            duration=video.get("duration"),
            embed_url=video.get("embed_url"),
            metadata=metadata,
        )

        caps = resolve_model_capabilities(config.model, config.model_modality)
        use_llm_active = bool(config.use_llm and config.effective_api_key())
        media_inputs: list[dict[str, Any]] = []
        if use_llm_active:
            media_inputs = await run_in_threadpool(
                self.build_record_media_inputs,
                record_id,
                record,
                config.model,
                config.model_modality,
                has_text=bool(lines),
                include_video_when_has_text=True,
            )

        if not lines and not media_inputs:
            has_images = bool(video.get("images"))
            has_archived_media = await run_in_threadpool(self._find_archived_media, record_id) is not None
            if (has_images or has_archived_media) and not use_llm_active:
                raise ResummarizeInputError(
                    "该记录没有可重新总结的字幕内容，无法使用本地抽取式摘要；请先执行 OCR/转写或配置多模态模型 API Key"
                )
            if (has_images or has_archived_media) and not caps.is_multimodal:
                raise ResummarizeInputError(
                    "该记录没有可重新总结的字幕内容，当前文本模型不支持直接理解图片/视频，请切换到多模态模型或先执行 OCR/转写"
                )
            raise ResummarizeInputError("该记录没有可重新总结的字幕或媒体内容")

        if use_llm_active:
            llm_input = transcript_lines_to_prompt_text(lines)
            if any(line.start or line.end for line in lines):
                ocr_text = "\n\n".join(
                    block.get("text") or ""
                    for block in blocks
                    if isinstance(block, dict) and block.get("type") == "ocr_text"
                ).strip()
                if ocr_text:
                    llm_input = f"{llm_input}\n\n图片 OCR：\n{ocr_text}"
            summary = await self._summarize_in_worker(info, llm_input, config, media_inputs)
            mode = "llm"
        else:
            summary = await run_in_threadpool(self.deps.summarize_locally, info, lines)
            mode = "local"

        summary = _generated_summary(summary, mode, info.title)
        previous_summary = normalize_summary(record.get("summary"))
        persisted_summary = {
            **summary,
            "mode": mode,
            "llm_model": config.model if mode == "llm" else None,
        }
        for field in ("asr_model", "asr_backend", "elapsed_seconds"):
            if previous_summary.get(field) is not None:
                persisted_summary[field] = previous_summary[field]
        if persist:
            await run_in_threadpool(
                update_analysis_summary, record_id, persisted_summary, self.db_path
            )
        return summary, persisted_summary

    def _prepare_url_media_inputs(
        self,
        content: ContentItem,
        entry_id: str,
        config: AnalyzeRequest,
        caps: ModelCapabilities,
        *,
        temp_key: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Acquire media inputs directly for multimodal analysis when ASR is disabled."""
        archived_media = self._find_archived_media(entry_id)
        if archived_media is not None:
            media_inputs = self._encode_media_inputs(archived_media, caps)
            if not media_inputs:
                raise VideoSummaryError("未能从媒体文件提取可用于多模态分析的画面或音频输入")
            return media_inputs, None

        transcribe_url = content.media_url or content.source_url
        is_audio_only = (content.info.content_type or "").lower() == "audio"

        def _download_and_encode(work_path: Path) -> tuple[list[dict[str, Any]], str]:
            if is_audio_only:
                media_path = download_audio(transcribe_url, work_path)
            else:
                media_path, _ = download_video_and_audio(transcribe_url, work_path)
            media_inputs = self._encode_media_inputs(media_path, caps)
            if not media_inputs:
                raise VideoSummaryError("未能从媒体文件提取可用于多模态分析的画面或音频输入")
            return media_inputs, str(media_path)

        return self._run_with_work_dir(
            entry_id, config, _download_and_encode, temp_key=temp_key
        )

    async def analyze_url(
        self,
        config: AnalyzeRequest,
        background_tasks: BackgroundTasks | None = None,
        request: Request | None = None,
        *,
        reuse_check: Callable[[dict[str, Any]], bool] | None = None,
        preview: bool = False,
    ) -> AsyncIterator[dict[str, Any]]:
        if preview:
            # Preview never goes through the raw-save branch, job manager or post-save hooks.
            config = config.model_copy(update={
                'force': True, 'extract_only': False, 'allow_archive': False, 'sync_on_complete': False,
                'work_dir': '', 'keep_files': False,
            })
            background_tasks = None
        started_at = time.monotonic()
        cached_video_path: str | None = None
        archive_scheduled = False
        stream_completed = False
        entry_id: str | None = None
        run = _MediaRun()
        error_code = "extraction_failed"
        try:
            if not config.force and not config.force_asr:
                from web.library import (
                    find_existing_record_by_url,
                    find_reusable_analysis,
                    load_analysis_detail,
                )

                lookup_fn = find_existing_record_by_url if config.extract_only else find_reusable_analysis
                try:
                    existing = await run_in_threadpool(lookup_fn, config.url, self.db_path)
                    cached = await run_in_threadpool(
                        load_analysis_detail, existing["id"], self.db_path, self.archive_dir
                    ) if existing else None
                except Exception:
                    if reuse_check is not None:
                        raise
                    cached = None
                if cached and (reuse_check is None or reuse_check(cached)):
                    yield {"step": 0, "msg": "命中已有分析记录，复用已有结果..."}
                    yield {"saved": existing["id"], "step": 4, "msg": "摘要已复用", "reused": True}
                    yield {"done": True, "payload": cached}
                    return

            yield {"step": 0, "msg": "正在拉取视频信息..."}
            ocr_enabled = bool(config.enable_ocr and not config.extract_only)
            content = await run_in_threadpool(
                self._call_resolve_content,
                config.url,
                config.zhihu_cookies,
                include_ocr=ocr_enabled,
            )
            info = content.info
            entry_id = build_entry_id(content.platform, info, content.source_url or config.url)
            error_code = "empty_content"
            yield {"step": 1, "msg": f"解析成功: {info.title}", "video": asdict(info)}
            await _ensure_connected(request)

            # Share links can resolve to a different URL. Check the stable, page-aware
            # ID before side effects (including cover download) and expensive ASR.
            if reuse_check is not None and not config.force and not config.force_asr:
                from web.library import AnalysisNotFound

                try:
                    cached = await run_in_threadpool(
                        load_analysis_detail, entry_id, self.db_path, self.archive_dir
                    )
                except AnalysisNotFound:
                    cached = None
                    if content.source_url and content.source_url != config.url:
                        legacy = await run_in_threadpool(lookup_fn, content.source_url, self.db_path)
                        if legacy:
                            cached = await run_in_threadpool(
                                load_analysis_detail, legacy["id"], self.db_path, self.archive_dir
                            )
                if cached and reuse_check(cached):
                    yield {"saved": cached["video"]["id"], "step": 4, "msg": "摘要已复用", "reused": True}
                    yield {"done": True, "payload": cached}
                    return

            if not preview and info.pic and info.pic.startswith(("http://", "https://")):
                local = await run_in_threadpool(
                    archive_cover, info.pic, entry_id, content.source_url, self.archive_dir
                )
                if local:
                    info.pic = local

            if config.extract_only:
                if not config.force and not config.force_asr:
                    existing_by_id = await run_in_threadpool(self._load_existing_if_valid, entry_id)
                    if existing_by_id is not None:
                        yield {"step": 0, "msg": "命中已有分析记录，复用已有结果..."}
                        yield {"saved": entry_id, "step": 4, "msg": "摘要已复用", "reused": True}
                        yield {"done": True, "payload": existing_by_id}
                        return
                payload = build_raw_payload(content, entry_id)
                payload["summary"]["elapsed_seconds"] = round(time.monotonic() - started_at, 2)
                raw_lines = content.transcript or []
                yield {"step": 2, "msg": f"提取完成（共 {len(raw_lines)} 条原生文本）"}
                await _ensure_connected(request)
                protected_record = await self._save_raw_payload(
                    payload, entry_id, run.generation(content) if config.allow_archive and background_tasks is not None else None
                )
                if protected_record is not None:
                    yield {"saved": entry_id, "step": 4, "msg": "原文提取完成，已保留现有摘要", "reused": True}
                    yield {"done": True, "payload": protected_record}
                    return
                yield {"saved": entry_id, "step": 4, "msg": "原文提取完成"}
                if config.allow_archive and background_tasks is not None:
                    self._queue_archive(background_tasks, content, entry_id, run)
                    archive_scheduled = True
                stream_completed = True
                yield {"done": True, "payload": payload}
                return

            if config.force_asr:
                content.requires_asr = True
                content.transcript = None
            lines = content.transcript
            source = content.transcript_source
            media_inputs: list[dict[str, Any]] = []

            caps = resolve_model_capabilities(config.model, config.model_modality)
            use_llm_active = bool(config.use_llm and config.effective_api_key())

            if content.requires_asr:
                if not config.allow_asr:
                    is_audio_only = (content.info.content_type or "").lower() == "audio"
                    can_multimodal = use_llm_active and self._supports_multimodal_media(
                        caps, is_audio_only
                    )
                    if not can_multimodal:
                        error_code = "asr_disabled"
                        raise VideoSummaryError("该内容没有可直接读取的字幕，且本地 ASR 已关闭。")
                    yield {"step": 1, "msg": "未找到字幕，使用多模态模型直接解析媒体..."}
                    await _ensure_connected(request)
                    error_code = "media_failed"
                    run.worker = media_workers.submit("media", partial(
                        self._prepare_url_media_inputs, content, entry_id, config, caps, temp_key=run.key,
                    ))
                    media_inputs, cached_video_path = await asyncio.wrap_future(run.worker)
                    lines = []
                    source = "multimodal"
                else:
                    yield {"step": 1, "msg": "未找到字幕，启动本地 ASR 转写..."}

                    error_code = "asr_failed"
                    self._start_remote_asr(run, content, entry_id, config)
                    async for event in run.progress(request):
                        yield event
                    lines, cached_video_path = run.result()
                    source = "asr"

            if content.images and use_llm_active and caps.supports_images:
                img_inputs = await run_in_threadpool(
                    prepare_vision_image_inputs,
                    content.images,
                    referer=content.source_url,
                    archive_dir=self.archive_dir,
                )
                if img_inputs:
                    media_inputs.extend(img_inputs)

            if not lines and not media_inputs:
                raise VideoSummaryError("转写结果为空或不可用")
            if not lines and media_inputs and not source:
                source = "multimodal"

            if lines:
                yield {"step": 2, "msg": f"获取到 {len(lines)} 条文本内容"}
            else:
                yield {"step": 2, "msg": f"已提取 {len(media_inputs)} 份多模态媒体输入"}
            yield {"step": 3, "msg": "正在生成结构化总结..."}
            await _ensure_connected(request)
            error_code = "summary_failed"
            payload = await self.summarize_and_save(
                info=info,
                lines=lines,
                source=source,
                config=config,
                video_extra={
                    "id": entry_id,
                    "author": info.author or info.owner,
                    "platform": content.platform,
                    "source_url": content.source_url,
                    "embed_url": content.embed_url,
                    "media_url": content.media_url,
                    "images": content.images or [],
                },
                transcript_extra={"blocks": content.blocks or []},
                started_at=started_at,
                media_inputs=media_inputs or None,
                archive_generation=run.generation(content) if config.allow_archive and background_tasks is not None else None,
                persist=not preview,
            )
            if preview:
                yield {'done': True, 'payload': payload}
                return
            # Signal the record id the moment it is persisted: the job layer
            # uses it to keep a cancel that lands during post-save work
            # (archive/sync) from marking an already-saved record cancelled.
            yield {"saved": payload["video"]["id"], "step": 4, "msg": "摘要生成完成"}

            if config.allow_archive and background_tasks is not None:
                self._queue_archive(background_tasks, content, entry_id, run, cached_video_path)
                archive_scheduled = True
            self._queue_sync(background_tasks, config, entry_id, self.db_path)

            stream_completed = True
            yield {"done": True, "payload": payload}
        except Exception as exc:
            yield _analysis_error(exc, config, error_code)
        finally:
            if not (archive_scheduled and stream_completed):
                run.close()
                # A cancelled consumer can stop at the 'saved' event before
                # the archive worker gets attached to the background queue.
                if entry_id and config.allow_archive and background_tasks is not None:
                    media_archive.fail(self.db_path, entry_id, media_archive.PENDING + run.key)

    def _run_local_asr(
        self,
        file_path: Path,
        config: AnalyzeRequest,
        progress_callback: Callable[[float, float], None] | None = None,
    ) -> list[SubtitleLine]:
        with tempfile.TemporaryDirectory(prefix="vidsight-asr-local-") as temp_dir:
            return transcribe_local_file(
                file_path,
                work_dir=Path(temp_dir),
                model=config.asr_model,
                language=config.asr_language,
                progress_callback=progress_callback,
                backend=config.asr_backend,
                api_base=config.asr_api_base,
                api_key=config.effective_asr_api_key(),
            )

    async def analyze_local_file(
        self,
        *,
        file_path: Path,
        filename: str,
        config: AnalyzeRequest,
        digest: Any,
        background_tasks: BackgroundTasks | None,
        request: Request | None = None,
        preview: bool = False,
    ) -> AsyncIterator[dict[str, Any]]:
        if preview:
            config = config.model_copy(update={'force': True, 'work_dir': '', 'keep_files': False})
        run = _MediaRun()
        error_code = "extraction_failed"
        started_at = time.monotonic()
        try:
            entry_id = f"local_{digest.hexdigest()}"
            if not config.force:
                from web.library import find_reusable_local_analysis, load_analysis_detail
                try:
                    existing = await run_in_threadpool(find_reusable_local_analysis, entry_id, self.db_path)
                except Exception:
                    existing = None
                if existing is not None:
                    try:
                        payload = await run_in_threadpool(
                            load_analysis_detail, existing["id"], self.db_path, self.archive_dir
                        )
                        yield {"step": 0, "msg": "命中已有本地文件分析记录，复用已有结果..."}
                        yield {"saved": existing["id"], "step": 4, "msg": "摘要已复用", "reused": True}
                        yield {"done": True, "payload": payload}
                        return
                    except Exception:
                        pass

            info = ContentInfo(
                title=filename,
                owner="本地上传",
                description=f"上传时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                pic=None,
                duration=None,
                external_id=entry_id,
            )

            caps = resolve_model_capabilities(config.model, config.model_modality)
            use_llm_active = bool(config.use_llm and config.effective_api_key())
            media_inputs: list[dict[str, Any]] = []

            if not config.allow_asr:
                is_audio_only = file_path.suffix.lower() in _AUDIO_ONLY_SUFFIXES
                can_multimodal = use_llm_active and self._supports_multimodal_media(
                    caps, is_audio_only
                )
                if not can_multimodal:
                    error_code = "asr_disabled"
                    raise VideoSummaryError("该内容没有可直接读取的字幕，且本地 ASR 已关闭。")
                yield {
                    "step": 1,
                    "msg": "未开启 ASR，使用多模态模型直接解析本地媒体...",
                    "video": {**asdict(info), "platform": "local"},
                }
                await _ensure_connected(request)
                error_code = "media_failed"
                run.worker = media_workers.submit(
                    "media", partial(self._encode_media_inputs, file_path, caps), upload=file_path,
                )
                media_inputs = await asyncio.wrap_future(run.worker)
                if not media_inputs:
                    raise VideoSummaryError("未能从本地媒体文件提取可用于多模态分析的画面或音频输入")
                lines = []
                source = "multimodal"
                yield {"step": 2, "msg": f"已提取 {len(media_inputs)} 份多模态媒体输入"}
            else:
                yield {
                    "step": 1,
                    "stage": "asr",
                    "msg": "上传完成，启动本地 ASR 转写...",
                    "video": {**asdict(info), "platform": "local"},
                }
                await _ensure_connected(request)

                error_code = "asr_failed"
                run.start_asr(config, partial(self._run_local_asr, file_path, config, partial(run.set, "asr")), upload=file_path)
                async for event in run.progress(request):
                    yield event
                lines = run.result()
                if not lines:
                    raise VideoSummaryError("转写结果为空或不可用")
                source = "asr"
                yield {"step": 2, "msg": f"获取到 {len(lines)} 条文本内容"}

            yield {"step": 3, "msg": "正在生成结构化总结..."}
            await _ensure_connected(request)
            error_code = "summary_failed"
            payload = await self.summarize_and_save(
                info=info,
                lines=lines,
                source=source,
                config=config,
                video_extra={
                    "id": entry_id,
                    "platform": "local",
                    "source_url": filename,
                    "embed_url": "",
                },
                transcript_extra={},
                started_at=started_at,
                media_inputs=media_inputs or None,
                persist=not preview,
            )
            if preview:
                yield {'done': True, 'payload': payload}
                return
            yield {"saved": payload["video"]["id"], "step": 4, "msg": "摘要生成完成"}

            self._queue_sync(background_tasks, config, entry_id, self.db_path)

            yield {"done": True, "payload": payload}
        except Exception as exc:
            yield _analysis_error(exc, config, error_code, local=True)
        finally:
            run.close()

    def _start_remote_asr(self, run: _MediaRun, content: ContentItem, entry_id: str, config: AnalyzeRequest) -> None:
        run.start_asr(config, partial(
            self._invoke_remote_asr, content, entry_id, config,
            partial(run.set, "asr"), partial(run.set, "download"), temp_key=run.key,
        ))

    def _invoke_remote_asr(
        self,
        content: ContentItem,
        entry_id: str,
        config: AnalyzeRequest,
        progress_callback: Callable[[float, float], None] | None = None,
        download_callback: Callable[[int, int], None] | None = None,
        *,
        temp_key: str | None = None,
    ) -> tuple[list[SubtitleLine], str | None]:
        try:
            return self._run_remote_asr(
                content,
                entry_id,
                config,
                progress_callback,
                download_callback,
                temp_key=temp_key,
            )
        except TypeError as exc:
            if "temp_key" in str(exc):
                return self._run_remote_asr(
                    content,
                    entry_id,
                    config,
                    progress_callback,
                    download_callback,
                )
            raise

    def _run_remote_asr(
        self,
        content: ContentItem,
        entry_id: str,
        config: AnalyzeRequest,
        progress_callback: Callable[[float, float], None] | None = None,
        download_callback: Callable[[float, float], None] | None = None,
        *,
        temp_key: str | None = None,
    ) -> tuple[list[SubtitleLine], str | None]:
        cached_video_path: str | None = None
        transcribe_url = content.media_url or content.source_url

        def do_download_and_transcribe(work_path: Path) -> list[SubtitleLine]:
            nonlocal cached_video_path

            is_audio = (content.info.content_type or "").lower() == "audio"
            if config.allow_archive and not is_audio:
                video_path, audio_path = download_video_and_audio(
                    transcribe_url, work_path, progress_callback=download_callback
                )
                cached_video_path = str(video_path)
            else:
                audio_path = download_audio(
                    transcribe_url, work_path, progress_callback=download_callback
                )
                cached_video_path = str(audio_path)
            return transcribe_audio(
                audio_path,
                work_path,
                config.asr_model,
                config.asr_language,
                progress_callback=progress_callback,
                backend=config.asr_backend,
                api_base=config.asr_api_base,
                api_key=config.effective_asr_api_key(),
            )

        archived_media = self._find_archived_media(entry_id)
        if archived_media is not None:
            with tempfile.TemporaryDirectory(prefix="vidsight-asr-") as temp_dir:
                return transcribe_local_file(
                    archived_media,
                    Path(temp_dir),
                    config.asr_model,
                    config.asr_language,
                    progress_callback=progress_callback,
                    backend=config.asr_backend,
                    api_base=config.asr_api_base,
                    api_key=config.effective_asr_api_key(),
                ), cached_video_path

        return self._run_with_work_dir(
            entry_id,
            config,
            lambda work_path: (do_download_and_transcribe(work_path), cached_video_path),
            temp_key=temp_key,
        )

    async def _transcribe_remote_content(
        self,
        content: ContentItem,
        entry_id: str,
        config: AnalyzeRequest,
        progress_callback: Callable[[float, float], None] | None = None,
    ) -> tuple[list[SubtitleLine], str | None]:
        return await run_in_threadpool(
            self._run_remote_asr,
            content,
            entry_id,
            config,
            progress_callback,
        )

    async def summarize_and_save(
        self,
        *,
        info: ContentInfo,
        lines: list[Any] | None,
        source: str | None,
        config: AnalyzeRequest,
        video_extra: dict[str, Any],
        transcript_extra: dict[str, Any],
        started_at: float | None = None,
        media_inputs: list[dict[str, Any]] | None = None,
        archive_generation: str | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        lines_list = list(lines or [])
        if not lines_list and not media_inputs:
            raise VideoSummaryError("转写结果为空或不可用")

        yieldable_line_count = len(lines_list)
        plain_text = transcript_lines_to_text(lines_list)
        timestamped_text = transcript_lines_to_timestamped_text(lines_list)

        if lines_list:
            actual_duration = int(max(line.end for line in lines_list))
            if info.duration is None or actual_duration > info.duration:
                info.duration = actual_duration

        if config.use_llm and config.effective_api_key():
            # Timestamped lines let the model cite real [mm:ss] marks that the
            # frontend turns into player seeks; document lines (start=end=0)
            # render identically to plain_text.
            llm_input = transcript_lines_to_prompt_text(lines_list) if lines_list else ""
            summary = await self._summarize_in_worker(info, llm_input, config, media_inputs)
            mode = "llm"
        else:
            if not lines_list:
                raise VideoSummaryError("无文本内容时无法使用本地抽取式摘要，请配置多模态模型 API Key")
            summary = await run_in_threadpool(self.deps.summarize_locally, info, lines_list)
            mode = "local"

        summary_block = {
            **_generated_summary(summary, mode, info.title),
            "mode": mode,
            "llm_model": config.model if mode == "llm" else None,
            "asr_model": config.asr_model if source == "asr" else None,
            "asr_backend": config.asr_backend if source == "asr" else None,
        }
        if config.key_point_count > 0:
            summary_block["key_point_count"] = config.key_point_count
        if mode == "local":
            summary_block["truncated_input"] = False
        if started_at is not None:
            summary_block["elapsed_seconds"] = round(max(0.0, time.monotonic() - started_at), 2)

        payload = {
            "video": {
                **asdict(info),
                **video_extra,
                "source": source,
            },
            "transcript": {
                "plain_text": plain_text,
                "timestamped_text": timestamped_text,
                "line_count": yieldable_line_count,
                "lines": [asdict(line) if is_dataclass(line) else line for line in lines_list],
                **transcript_extra,
            },
            "summary": summary_block,
        }
        if persist:
            await self._save_payload(
                {**payload, "_archive_generation": archive_generation} if archive_generation else payload
            )
        return payload

    _summarize_and_save = summarize_and_save

    def archive_task(
        self,
        url: str,
        platform: str,
        external_id: str,
        images: list[Any] | None,
        entry_id: str,
        existing_video_path: str | None = None,
        *,
        cleanup_temp: bool = True,
        content_type: str = "video",
        temp_key: str | None = None,
        media_url: str | None = None,
        generation: str | None = None,
    ) -> None:
        from web.library import archive_is_current

        try:
            existing_video = Path(existing_video_path) if existing_video_path else None
            if generation is not None and not archive_is_current(entry_id, generation, self.db_path):
                return
            # Never download into a live record directory. A delete or re-import
            # during a download must invalidate only this worker's staging area.
            self.archive_dir.mkdir(parents=True, exist_ok=True)
            folder = safe_archive_id(external_id)
            destination = self.archive_dir / folder
            with tempfile.TemporaryDirectory(dir=self.archive_dir, prefix=".pending-") as work:
                stage = Path(work)
                archive_data = archive_content(
                    url, platform, external_id, images,
                    archive_base_dir=stage, existing_video=existing_video,
                    content_type=content_type, media_url=media_url, reuse_dir=destination,
                )
                if generation and generation.startswith(media_archive.PENDING):
                    media_archive.verify_result(archive_data, content_type, entry_id, stage, self.archive_dir)
                if not archive_data:
                    return

                def publish() -> None:
                    for path in (stage / folder).iterdir():
                        if path.is_symlink() or not path.is_file() or path.name.endswith(".part"):
                            continue
                        destination.mkdir(exist_ok=True)
                        target = destination / path.name
                        if not target.exists():
                            path.rename(target)

                self.deps.update_archive(
                    entry_id, archive_data, self.db_path, generation=generation, publish=publish,
                )
        except Exception:
            logger.exception("Background archiving failed")
            media_archive.fail(self.db_path, entry_id, generation)
        finally:
            if cleanup_temp:
                self.cleanup_asr_temp_parent(existing_video_path)
            unregister_asr_temp_dir(temp_key or entry_id)

    def cover_task(self, cover_url: str, referer: str, external_id: str, entry_id: str) -> None:
        try:
            local = archive_cover(cover_url, external_id, referer=referer, archive_base_dir=self.archive_dir)
            if local:
                self.deps.update_analysis_pic(entry_id, local, self.db_path)
        except Exception:
            logger.exception("Background cover archiving failed")

    @staticmethod
    def cleanup_asr_temp_parent(existing_video_path: str | None) -> None:
        if not existing_video_path:
            return
        parent_dir = Path(existing_video_path).parent
        if "vidsight-asr-" in parent_dir.name:
            shutil.rmtree(parent_dir, ignore_errors=True)

    async def extract_transcript(
        self,
        config: AnalyzeRequest,
        request: Request | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        config = config.model_copy(update={"allow_archive": False})
        run = _MediaRun()
        error_code = "extraction_failed"
        try:
            yield {"step": 0, "msg": "正在拉取视频信息..."}
            content = await run_in_threadpool(
                self._call_resolve_content,
                config.url,
                config.zhihu_cookies,
                include_ocr=config.enable_ocr,
            )
            info = content.info
            entry_id = build_entry_id(content.platform, info, content.source_url or config.url)
            error_code = "empty_content"
            yield {"step": 1, "msg": f"解析成功: {info.title}", "video": asdict(info)}
            await _ensure_connected(request)

            if config.force_asr:
                content.requires_asr = True
                content.transcript = None
            lines = content.transcript
            source = content.transcript_source
            if content.requires_asr:
                if not config.allow_asr:
                    error_code = "asr_disabled"
                    raise VideoSummaryError("该内容没有可直接读取的字幕，且本地 ASR 已关闭。")
                yield {
                    "step": 1,
                    "stage": "download",
                    "msg": "未找到字幕，正在下载媒体文件...",
                }

                error_code = "asr_failed"
                self._start_remote_asr(run, content, entry_id, config)
                async for event in run.progress(request, transcript=True):
                    yield event
                lines, _ = run.result()
                source = "asr"

            if not lines:
                raise VideoSummaryError("转写结果为空或不可用")

            yield {
                "step": 3,
                "stage": "compose",
                "msg": f"获取到 {len(lines)} 条文本，正在整理...",
            }
            yield {
                "step": 3,
                "result": True,
                "text": transcript_lines_to_text(lines),
                "timestamped_text": transcript_lines_to_timestamped_text(lines),
                "srt": to_srt([asdict(line) for line in lines]),
                "source": source,
                "title": info.title,
            }
            yield {"done": True}
        except Exception as exc:
            yield _analysis_error(exc, config, error_code)
        finally:
            run.close()


def sse_message(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
