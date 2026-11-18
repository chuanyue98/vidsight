from __future__ import annotations

import asyncio
import json
import logging
import shutil
import tempfile
import threading
import time
import uuid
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
from core.archive import _AUDIO_ARCHIVE_SUFFIXES, safe_archive_id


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
from core.export import to_srt
from platforms.base import ContentInfo, ContentItem
from web.schemas import AnalyzeRequest, SyncRequest

logger = logging.getLogger(__name__)


class ClientDisconnected(VideoSummaryError):
    """Raised when the SSE client disconnects mid-analysis so we stop spending
    CPU/LLM on a result nobody will read."""


# --- Orphaned ASR temp-dir tracking -----------------------------------------
# future.cancel() cannot stop an executor thread that is already downloading
# or transcribing, so when the client disconnects mid-ASR the worker keeps
# writing into its mkdtemp() dir and the generator's finally sees
# cached_video_path=None — the old cleanup was a no-op and the whole
# downloaded video stayed in /tmp forever. Registering the dir at creation
# lets the disconnect path schedule a delayed rmtree (the thread gets the
# delay to finish and be gone) and lets startup sweep dirs leaked by past
# crashes.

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


class _ASRProgress:
    """Progress shared between the worker thread and the SSE generator.

    ``stage`` distinguishes the two long phases that used to look identical
    from the outside — pulling the media file down, then transcribing it — so
    the UI can name the one it is actually waiting on.
    """

    def __init__(self) -> None:
        self.stage = "asr"
        self.current = 0.0
        self.total = 0.0
        self.lock = threading.Lock()

    def set(self, stage: str, current: float, total: float) -> None:
        with self.lock:
            self.stage = stage
            self.current = current
            self.total = total

    def snapshot(self) -> tuple[str, float, float]:
        with self.lock:
            return self.stage, self.current, self.total


@dataclass
class AnalysisDependencies:
    resolve_content: Callable[[str, str | None], ContentItem]
    summarize_with_llm: Callable[[ContentInfo, str, AnalyzeRequest], dict[str, Any]]
    summarize_locally: Callable[[ContentInfo, list[Any]], dict[str, Any]]
    save_analysis: Callable[[dict[str, Any]], None]
    update_archive: Callable[[str, dict[str, Any], Path], None]
    update_analysis_pic: Callable[[str, str, Path], None]


def build_entry_id(platform: str, info: ContentInfo) -> str:
    """Namespace the DB primary key / archive dir name for a NEW record by
    platform (and, for multi-part content like bilibili `?p=2`, by page).

    Without this, two platforms that happen to emit the same raw external_id
    collide, and bilibili's different pages of the same BV share one bare
    bvid id and overwrite each other. This only changes how new ids are
    minted -- existing rows already in the DB keep their old bare-external_id
    primary key, so no migration/backfill is needed.
    """
    external_id = info.external_id or "local"
    page_no = (info.metadata or {}).get("page_no")
    if page_no and page_no != 1:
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

    async def analyze_url(
        self,
        config: AnalyzeRequest,
        background_tasks: BackgroundTasks | None = None,
        request: Request | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        started_at = time.monotonic()
        cached_video_path: str | None = None
        archive_scheduled = False
        stream_completed = False
        entry_id: str | None = None
        run_key: str | None = None

        async def _ensure_connected() -> None:
            if request is not None and await request.is_disconnected():
                raise ClientDisconnected("客户端已断开连接，已中止分析")

        try:
            if not config.force and not config.force_asr:
                from web.library import find_reusable_analysis, load_analysis_detail
                try:
                    existing = await run_in_threadpool(find_reusable_analysis, config.url, self.db_path)
                except Exception:
                    existing = None
                if existing is not None:
                    try:
                        payload = await run_in_threadpool(
                            load_analysis_detail, existing["id"], self.db_path, self.archive_dir
                        )
                        yield {"step": 0, "msg": "命中已有分析记录，复用已有结果..."}
                        yield {"saved": existing["id"], "step": 4, "msg": "摘要已复用", "reused": True}
                        yield {"done": True, "payload": payload}
                        return
                    except Exception:
                        pass

            yield {"step": 0, "msg": "正在拉取视频信息..."}
            def _call_resolve_content(url: str, cookies: str | None) -> ContentItem:
                try:
                    return self.deps.resolve_content(url, cookies)
                except TypeError as exc:
                    if "positional argument" in str(exc):
                        return self.deps.resolve_content(url)
                    raise

            content = await run_in_threadpool(
                _call_resolve_content,
                config.url,
                config.zhihu_cookies,
            )
            info = content.info
            entry_id = build_entry_id(content.platform, info)
            run_key = f"{entry_id}:{uuid.uuid4().hex}"
            yield {"step": 1, "msg": f"解析成功: {info.title}", "video": asdict(info)}
            await _ensure_connected()

            if info.pic and info.pic.startswith(("http://", "https://")):
                local = await run_in_threadpool(
                    archive_cover, info.pic, entry_id, content.source_url, self.archive_dir
                )
                if local:
                    info.pic = local

            if config.force_asr:
                content.requires_asr = True
                content.transcript = None
            lines = content.transcript
            source = content.transcript_source
            if content.requires_asr:
                if not config.allow_asr:
                    raise VideoSummaryError("该内容没有可直接读取的字幕，且本地 ASR 已关闭。")
                yield {"step": 1, "msg": "未找到字幕，启动本地 ASR 转写..."}

                progress = _ASRProgress()
                loop = asyncio.get_running_loop()
                future = loop.run_in_executor(
                    None,
                    partial(
                        self._invoke_remote_asr,
                        content,
                        entry_id,
                        config,
                        lambda current, total: progress.set("asr", current, total),
                        lambda current, total: progress.set("download", current, total),
                        temp_key=run_key,
                    ),
                )

                last_emitted: tuple[str, int] | None = None
                while not future.done():
                    if request is not None and await request.is_disconnected():
                        future.cancel()
                        raise ClientDisconnected("客户端已断开连接，已中止分析")
                    await asyncio.sleep(0.3)
                    stage, current, total = progress.snapshot()
                    if total <= 0:
                        continue
                    pct = min(current / total, 0.95 if stage == "asr" else 0.99)
                    pct_int = int(pct * 100)
                    if last_emitted == (stage, pct_int):
                        continue
                    last_emitted = (stage, pct_int)
                    if stage == "download":
                        yield {
                            "step": 1,
                            "stage": "download",
                            "msg": f"正在下载媒体... {pct_int}% ({current / 1024 / 1024:.1f}/{total / 1024 / 1024:.1f} MB)",
                            "download_progress": pct,
                        }
                    else:
                        yield {
                            "step": 1,
                            "stage": "asr",
                            "msg": f"ASR 转写中... {pct_int}%",
                            "asr_progress": pct,
                        }

                lines, cached_video_path = future.result()
                source = "asr"

            if not lines:
                raise VideoSummaryError("转写结果为空或不可用")
            yield {"step": 2, "msg": f"获取到 {len(lines)} 条文本内容"}
            yield {"step": 3, "msg": "正在生成结构化总结..."}
            await _ensure_connected()
            payload = await self._summarize_and_save(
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
            )
            # Signal the record id the moment it is persisted: the job layer
            # uses it to keep a cancel that lands during post-save work
            # (archive/sync) from marking an already-saved record cancelled.
            yield {"saved": payload["video"]["id"], "step": 4, "msg": "摘要生成完成"}

            if config.allow_archive and background_tasks is not None:
                background_tasks.add_task(
                    self.archive_task,
                    content.source_url,
                    content.platform,
                    entry_id,
                    content.images,
                    entry_id,
                    cached_video_path,
                    cleanup_temp=not config.work_dir.strip(),
                    content_type=content.info.content_type,
                    temp_key=run_key,
                    media_url=content.media_url,
                )
                archive_scheduled = True

            if config.sync_on_complete and background_tasks is not None:
                from web.sync import sync_analysis
                sync_req = _sync_request_from_config(config)
                background_tasks.add_task(
                    sync_analysis,
                    entry_id,
                    sync_req,
                    self.db_path
                )

            stream_completed = True
            yield {"done": True, "payload": payload}
        except VideoSummaryError as exc:
            yield {"error": str(exc)}
        except (OSError, asyncio.TimeoutError, ConnectionError) as exc:
            logger.warning("Network/IO error during analysis: %s", exc)
            yield {"error": f"网络或 IO 错误: {exc}"}
        except Exception as exc:
            logger.exception("URL analysis failed")
            yield {"error": f"系统错误: {exc}"}
        finally:
            if not (archive_scheduled and stream_completed):
                if not config.work_dir.strip():
                    self.cleanup_asr_temp_parent(cached_video_path)
                temp_key = run_key or entry_id
                if cached_video_path:
                    # Cleanup handled above; the registry entry is done.
                    if temp_key is not None:
                        unregister_asr_temp_dir(temp_key)
                elif temp_key is not None:
                    # Disconnect/error before the worker reported a video
                    # path: the executor thread may still be running, so
                    # hand the registered dir to delayed cleanup.
                    schedule_asr_temp_cleanup(temp_key)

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
        background_tasks: BackgroundTasks,
        request: Request | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        async def _ensure_connected() -> None:
            if request is not None and await request.is_disconnected():
                raise ClientDisconnected("客户端已断开连接，已中止分析")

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
            yield {
                "step": 1,
                "stage": "asr",
                "msg": "上传完成，启动本地 ASR 转写...",
                "video": {**asdict(info), "platform": "local"},
            }
            await _ensure_connected()

            progress = _ASRProgress()

            def progress_cb(current: float, total: float) -> None:
                with progress.lock:
                    progress.current = current
                    progress.total = total

            loop = asyncio.get_running_loop()
            future = loop.run_in_executor(
                None,
                self._run_local_asr,
                file_path,
                config,
                progress_cb,
            )

            last_pct = -1
            while not future.done():
                if request is not None and await request.is_disconnected():
                    future.cancel()
                    raise ClientDisconnected("客户端已断开连接，已中止分析")
                await asyncio.sleep(0.3)
                _, current, total = progress.snapshot()
                if total > 0:
                    pct = min(current / total, 0.95)
                    pct_int = int(pct * 100)
                    if pct_int > last_pct:
                        last_pct = pct_int
                        yield {
                            "step": 1,
                            "stage": "asr",
                            "msg": f"ASR 转写中... {pct_int}%",
                            "asr_progress": pct,
                        }

            lines = future.result()
            if not lines:
                raise VideoSummaryError("转写结果为空或不可用")
            yield {"step": 2, "msg": f"获取到 {len(lines)} 条文本内容"}
            yield {"step": 3, "msg": "正在生成结构化总结..."}
            await _ensure_connected()
            payload = await self._summarize_and_save(
                info=info,
                lines=lines,
                source="asr",
                config=config,
                video_extra={
                    "id": entry_id,
                    "platform": "local",
                    "source_url": filename,
                    "embed_url": "",
                },
                transcript_extra={},
                started_at=started_at,
            )
            yield {"saved": payload["video"]["id"], "step": 4, "msg": "摘要生成完成"}

            if config.sync_on_complete:
                from web.sync import sync_analysis
                sync_req = _sync_request_from_config(config)
                background_tasks.add_task(
                    sync_analysis,
                    entry_id,
                    sync_req,
                    self.db_path
                )

            yield {"done": True, "payload": payload}
        except VideoSummaryError as exc:
            yield {"error": str(exc)}
        except (OSError, asyncio.TimeoutError, ConnectionError) as exc:
            logger.warning("Network/IO error during local analysis: %s", exc)
            yield {"error": f"网络或 IO 错误: {exc}"}
        except Exception as exc:
            logger.exception("Local file analysis failed")
            yield {"error": f"本地解析错误: {exc}"}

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

        safe_id = safe_archive_id(str(entry_id))
        archived_media: Path | None = None
        if safe_id:
            archive_subdir = self.archive_dir / safe_id
            candidate_video = archive_subdir / "video.mp4"
            if candidate_video.exists() and candidate_video.is_file():
                archived_media = candidate_video
            elif archive_subdir.is_dir():
                archived_audios = sorted(
                    p for p in archive_subdir.glob("audio.*")
                    if p.is_file() and p.suffix.lower() in _AUDIO_ARCHIVE_SUFFIXES
                )
                if archived_audios:
                    archived_media = archived_audios[0]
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

        actual_work_dir = Path(config.work_dir).expanduser() if config.work_dir.strip() else None

        if actual_work_dir:
            actual_work_dir.mkdir(parents=True, exist_ok=True)
            return do_download_and_transcribe(actual_work_dir), cached_video_path

        reg_key = temp_key or entry_id
        temp_dir_str = tempfile.mkdtemp(prefix="vidsight-asr-")
        register_asr_temp_dir(reg_key, Path(temp_dir_str))
        try:
            return do_download_and_transcribe(Path(temp_dir_str)), cached_video_path
        except Exception:
            shutil.rmtree(temp_dir_str, ignore_errors=True)
            unregister_asr_temp_dir(reg_key)
            raise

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

    async def _summarize_and_save(
        self,
        *,
        info: ContentInfo,
        lines: list[Any] | None,
        source: str | None,
        config: AnalyzeRequest,
        video_extra: dict[str, Any],
        transcript_extra: dict[str, Any],
        started_at: float | None = None,
    ) -> dict[str, Any]:
        if not lines:
            raise VideoSummaryError("转写结果为空或不可用")

        yieldable_line_count = len(lines)
        plain_text = transcript_lines_to_text(lines)
        timestamped_text = transcript_lines_to_timestamped_text(lines)

        actual_duration = int(max(line.end for line in lines))
        if info.duration is None or actual_duration > info.duration:
            info.duration = actual_duration

        if config.use_llm and config.effective_api_key():
            # Timestamped lines let the model cite real [mm:ss] marks that the
            # frontend turns into player seeks; document lines (start=end=0)
            # render identically to plain_text.
            llm_input = transcript_lines_to_prompt_text(lines)
            summary = await run_in_threadpool(self.deps.summarize_with_llm, info, llm_input, config)
            mode = "llm"
        else:
            summary = await run_in_threadpool(self.deps.summarize_locally, info, lines)
            mode = "local"

        summary_block = {
            **summary,
            "mode": mode,
            "llm_model": config.model if mode == "llm" else None,
            "asr_model": config.asr_model if source == "asr" else None,
            "asr_backend": config.asr_backend if source == "asr" else None,
        }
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
                "lines": [asdict(line) if is_dataclass(line) else line for line in lines],
                **transcript_extra,
            },
            "summary": summary_block,
        }
        try:
            await run_in_threadpool(self.deps.save_analysis, payload)
        except TypeError as exc:
            if "positional argument" in str(exc):
                await run_in_threadpool(self.deps.save_analysis, payload, self.db_path)
            else:
                raise
        return payload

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
    ) -> None:
        try:
            existing_video = Path(existing_video_path) if existing_video_path else None
            archive_data = archive_content(
                url,
                platform,
                external_id,
                images,
                archive_base_dir=self.archive_dir,
                existing_video=existing_video,
                content_type=content_type,
                media_url=media_url,
            )
            if archive_data:
                self.deps.update_archive(entry_id, archive_data, self.db_path)
        except Exception:
            logger.exception("Background archiving failed")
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
        cached_video_path: str | None = None
        entry_id: str | None = None
        run_key: str | None = None

        async def _ensure_connected() -> None:
            if request is not None and await request.is_disconnected():
                raise ClientDisconnected("客户端已断开连接，已中止分析")

        try:
            yield {"step": 0, "msg": "正在拉取视频信息..."}
            content = await run_in_threadpool(
                self.deps.resolve_content,
                config.url,
                config.zhihu_cookies,
            )
            info = content.info
            entry_id = build_entry_id(content.platform, info)
            run_key = f"{entry_id}:{uuid.uuid4().hex}"
            yield {"step": 1, "msg": f"解析成功: {info.title}", "video": asdict(info)}
            await _ensure_connected()

            if config.force_asr:
                content.requires_asr = True
                content.transcript = None
            lines = content.transcript
            source = content.transcript_source
            if content.requires_asr:
                if not config.allow_asr:
                    raise VideoSummaryError("该内容没有可直接读取的字幕，且本地 ASR 已关闭。")
                yield {
                    "step": 1,
                    "stage": "download",
                    "msg": "未找到字幕，正在下载媒体文件...",
                }

                progress = _ASRProgress()
                loop = asyncio.get_running_loop()
                future = loop.run_in_executor(
                    None,
                    partial(
                        self._invoke_remote_asr,
                        content,
                        entry_id,
                        config,
                        lambda current, total: progress.set("asr", current, total),
                        lambda current, total: progress.set("download", current, total),
                        temp_key=run_key,
                    ),
                )

                last_emitted: tuple[str, int] | None = None
                while not future.done():
                    if request is not None and await request.is_disconnected():
                        future.cancel()
                        raise ClientDisconnected("已中止分析")
                    await asyncio.sleep(0.3)
                    stage, current, total = progress.snapshot()
                    if total <= 0:
                        continue
                    # Cap below 100% so a finished sub-phase doesn't read as
                    # "done" while the next one is still spinning up.
                    pct = min(current / total, 0.99)
                    pct_int = int(pct * 100)
                    if last_emitted == (stage, pct_int):
                        continue
                    last_emitted = (stage, pct_int)
                    if stage == "download":
                        yield {
                            "step": 1,
                            "stage": "download",
                            "msg": f"正在下载媒体... {pct_int}% "
                            f"({current / 1024 / 1024:.1f}/{total / 1024 / 1024:.1f} MB)",
                            "download_progress": pct,
                        }
                    else:
                        yield {
                            "step": 2,
                            "stage": "asr",
                            "msg": f"语音转写中... {pct_int}%",
                            "asr_progress": pct,
                        }

                lines, cached_video_path = future.result()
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
        except VideoSummaryError as exc:
            yield {"error": str(exc)}
        except (OSError, asyncio.TimeoutError, ConnectionError) as exc:
            logger.warning("Network/IO error during transcript extract: %s", exc)
            yield {"error": f"网络或 IO 错误: {exc}"}
        except Exception as exc:
            logger.exception("Transcript extract failed")
            yield {"error": f"系统错误: {exc}"}
        finally:
            temp_key = run_key or entry_id
            if cached_video_path:
                if not config.work_dir.strip():
                    self.cleanup_asr_temp_parent(cached_video_path)
                if temp_key is not None:
                    unregister_asr_temp_dir(temp_key)
            elif temp_key is not None:
                schedule_asr_temp_cleanup(temp_key)


def sse_message(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
