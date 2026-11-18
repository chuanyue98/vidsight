from __future__ import annotations

import inspect
import io
import logging
import os
import re
import urllib.parse
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

logger = logging.getLogger(__name__)

# 尝试手动加载项目根目录下的 .env 文件，避免依赖第三方库
_ROOT_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
if _ROOT_ENV_FILE.is_file():
    with _ROOT_ENV_FILE.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export ") :]
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if not k:
                continue
            if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                v = v[1:-1]
            os.environ.setdefault(k, v)

import httpx
from fastapi import BackgroundTasks, Body, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from core import (
    SubtitleLine,
    VideoSummaryError,
    detect_asr_hardware,
    models_store,
    normalize_url,
    transcript_lines_to_text,
    transcript_lines_to_timestamped_text,
)
from core.export import to_markdown, to_srt, to_text, to_vtt
from core.llm_capabilities import resolve_model_capabilities
from core.perception import prepare_vision_image_inputs, sample_video_keyframes
from platforms import resolve_content
from platforms.cookies import cookie_header
from platforms.extractors.douyin import MOBILE_UA, fresh_play_url
from web.agent import UploadTooLargeError, job_manager, max_upload_bytes, stream_upload_to_tempfile
from web.agent import router as agent_router
from web.analysis import (
    _AUDIO_ONLY_SUFFIXES,
    AnalysisDependencies,
    AnalysisService,
    ResummarizeInputError,
    sse_message,
    sweep_stale_asr_temp_dirs,
)
from web.library import (
    AnalysisNotFound,
)
from web.library import (
    clear_all_analyses as repo_clear_all_analyses,
)
from web.library import (
    delete_analyses as repo_delete_analyses,
)
from web.library import (
    delete_analysis as repo_delete_analysis,
)
from web.library import (
    infer_platform as repo_infer_platform,
)
from web.library import (
    init_db as repo_init_db,
)
from web.library import (
    list_analyses as repo_list_analyses,
)
from web.library import (
    load_analysis_detail as repo_load_analysis_detail,
)
from web.library import (
    load_analysis_record as repo_load_analysis_record,
)
from web.library import (
    load_analysis_summary as repo_load_analysis_summary,
)
from web.library import (
    merge_legacy_archive_item as repo_merge_legacy_archive_item,
)
from web.library import (
    prepare_archive_dir as repo_prepare_archive_dir,
)
from web.library import (
    save_analysis as repo_save_analysis,
)
from web.library import (
    update_analysis_pic as repo_update_analysis_pic,
)
from web.library import (
    update_analysis_summary as repo_update_analysis_summary,
)
from web.library import (
    update_analysis_transcript as repo_update_analysis_transcript,
)
from web.library import (
    update_archive as repo_update_archive,
)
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
    AskRequest,
    BatchExportRequest,
    DeleteRequest,
    ExtractRequest,
    ModalityMode,
    ModelInstallRequest,
    ModelListRequest,
    ModelRemoveRequest,
    OcrRecordRequest,
    PlaylistResolveRequest,
    ProofreadRequest,
    ReanalyzeRequest,
    RewriteCommitRequest,
    RewriteRequest,
    SummarizeRecordRequest,
    SyncRequest,
    analyze_request_from_form,
)
from web.summarization import (
    answer_question,
    list_openai_models,
    proofread_subtitles,
    rewrite_summary,
    summarize_locally,
    summarize_with_llm,
)

_RAW_LOG_LEVEL = os.environ.get("VIDSIGHT_LOG_LEVEL", "INFO").upper()
_LOG_LEVEL = getattr(logging, _RAW_LOG_LEVEL, logging.INFO)
logging.basicConfig(
    level=_LOG_LEVEL if isinstance(_LOG_LEVEL, int) else logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)


# 全局 httpx 客户端，供多路复用连接池
_HTTPX_CLIENT: httpx.AsyncClient | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    await run_in_threadpool(init_db)
    await run_in_threadpool(prepare_archive_dir)
    # Remove ASR temp dirs leaked by past crashes/kills (disconnect-path
    # leaks are handled by schedule_asr_temp_cleanup at runtime).
    await run_in_threadpool(sweep_stale_asr_temp_dirs)
    job_manager.configure_persistence(DB_PATH)
    await run_in_threadpool(job_manager.recover_after_restart)
    global _HTTPX_CLIENT
    _HTTPX_CLIENT = httpx.AsyncClient(follow_redirects=True, timeout=30.0)
    try:
        yield
    finally:
        await _HTTPX_CLIENT.aclose()
        _HTTPX_CLIENT = None


_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class RejectCrossOriginWritesMiddleware(BaseHTTPMiddleware):
    """Rejects state-changing requests whose Origin/Referer doesn't match Host.

    Vidsight has no login/session, so a plain <form> auto-submitted from any
    page the operator's browser visits can reach POST endpoints like
    /api/analyze/local (multipart/form-data needs no CORS preflight). Browsers
    always attach Origin (or at least Referer) on such cross-site form
    submissions, so rejecting a mismatch blocks that CSRF path. Non-browser
    clients (curl, the agent API) usually send neither header and pass through
    unaffected.

    When behind a reverse proxy (e.g. Vite dev server, nginx), the original
    Host is carried in X-Forwarded-Host; prefer that over the direct Host
    header, which the proxy may have rewritten.
    """

    async def dispatch(self, request: Request, call_next):
        if request.method in _UNSAFE_METHODS:
            candidate = request.headers.get("origin") or request.headers.get("referer")
            if candidate:
                # Opaque origins (sandboxed iframes, data: URIs) send the literal
                # header "Origin: null", which urlparse() turns into an empty,
                # falsy netloc -- treat that as a mismatch too, not as "no header".
                candidate_host = urllib.parse.urlparse(candidate).netloc
                # Prefer X-Forwarded-Host (set by proxies) over the direct Host header,
                # since the proxy may have rewritten Host to its own address.
                forwarded_host = request.headers.get("x-forwarded-host", "")
                actual_host = (
                    forwarded_host.split(",")[0].strip()
                    if forwarded_host
                    else request.headers.get("host", "")
                )
                if not candidate_host or not actual_host or candidate_host != actual_host:
                    return JSONResponse(
                        {"detail": "Cross-origin request rejected"}, status_code=403
                    )
        response = await call_next(request)
        if request.url.path.startswith("/static/archives/"):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'none'; media-src 'self'; img-src 'self'; style-src 'unsafe-inline'; sandbox",
            )
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
        return response


app = FastAPI(title="Video Summarizer", lifespan=lifespan)
app.add_middleware(RejectCrossOriginWritesMiddleware)
PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_DIR / "static"
PROJECT_ROOT = PACKAGE_DIR.parent
DB_PATH = Path(os.environ.get("VIDSIGHT_DB_PATH", "library.db")).expanduser()


def project_path_from_env(value: str | None, default: Path) -> Path:
    path = Path(value).expanduser() if value else default
    return path if path.is_absolute() else PROJECT_ROOT / path


ARCHIVE_DIR = project_path_from_env(
    os.environ.get("VIDSIGHT_ARCHIVE_DIR"),
    PROJECT_ROOT / "data" / "archives",
)
LEGACY_ARCHIVE_DIR = STATIC_DIR / "archives"


def build_analysis_service() -> AnalysisService:
    return AnalysisService(
        db_path=DB_PATH,
        archive_dir=ARCHIVE_DIR,
        dependencies=AnalysisDependencies(
            resolve_content=resolve_content,
            summarize_with_llm=summarize_with_llm,
            summarize_locally=summarize_locally,
            save_analysis=save_analysis,
            update_archive=repo_update_archive,
            update_analysis_pic=repo_update_analysis_pic,
        ),
    )


def cleanup_asr_temp_parent(existing_video_path: str | None) -> None:
    AnalysisService.cleanup_asr_temp_parent(existing_video_path)


async def prepare_video_content_stream(
    request: Request, config: AnalyzeRequest, background_tasks: BackgroundTasks
):
    async def event_generator():
        service = build_analysis_service()
        async for event in service.analyze_url(config, background_tasks, request):
            yield sse_message(event)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.post("/api/extract")
async def extract_content(req: ExtractRequest, background_tasks: BackgroundTasks):
    service = build_analysis_service()
    try:
        return await service.extract_only_url(req, background_tasks)
    except VideoSummaryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/transcript/extract")
async def transcript_extract(http_request: Request, config: AnalyzeRequest):
    service = build_analysis_service()

    async def event_generator():
        async for event in service.extract_transcript(config, http_request):
            yield sse_message(event)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


def init_db():
    repo_init_db(DB_PATH)


def prepare_archive_dir() -> None:
    repo_prepare_archive_dir(ARCHIVE_DIR, LEGACY_ARCHIVE_DIR)


def merge_legacy_archive_item(source: Path, target: Path) -> None:
    repo_merge_legacy_archive_item(source, target)


def infer_platform(source_url: str | None, stored_source: str | None = None) -> str:
    return repo_infer_platform(source_url, stored_source)


def save_analysis(payload: dict[str, Any]):
    repo_save_analysis(payload, DB_PATH)


@app.get("/", response_class=HTMLResponse)
async def index():
    index_file = STATIC_DIR / "index.html"
    if not index_file.is_file():
        return HTMLResponse(
            "<!doctype html><html><body><h1>Vidsight UI not built</h1>"
            "<p>Run <code>npm run build</code> in the project root to build frontend assets.</p>"
            "</body></html>",
            status_code=503,
        )
    return FileResponse(index_file)


@app.get("/api/config")
async def get_config() -> dict[str, Any]:
    # Never return the key itself — only whether the server has one configured.
    # The server uses its env key internally as a fallback (see
    # AnalyzeRequest.effective_api_key); exposing it would leak it to any client.
    has_key = bool(os.getenv("DEEPSEEK_API_KEY") or os.getenv("DeepSeek-API_KEY"))
    has_asr_key = bool(os.getenv("ASR_API_KEY"))
    hw = await run_in_threadpool(detect_asr_hardware)
    configured_device = os.getenv("VIDSIGHT_ASR_DEVICE", "auto")
    configured_compute_type = os.getenv("VIDSIGHT_ASR_COMPUTE_TYPE", "auto")
    return {
        "has_env_api_key": has_key,
        "has_env_asr_api_key": has_asr_key,
        "asr_hardware": hw,
        "asr_configured_device": configured_device,
        "asr_configured_compute_type": configured_compute_type,
    }


@app.post("/api/analyses/{id}/ocr")
async def ocr_record_endpoint(
    id: str,
    body: OcrRecordRequest = Body(default_factory=OcrRecordRequest),
):
    service = build_analysis_service()
    try:
        return await service.ocr_record(id, body)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")
    except VideoSummaryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/analyses/{id}/resummarize")
async def resummarize(
    id: str,
    api_key: str = "",
    model: str = DEFAULT_MODEL,
    temperature: float = 0.2,
    model_modality: ModalityMode = "auto",
    body: SummarizeRecordRequest | None = Body(default=None),
):
    try:
        row = await run_in_threadpool(repo_load_analysis_record, id, DB_PATH)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")

    base = body.model_dump() if body is not None else SummarizeRecordRequest().model_dump()
    provided = body.model_fields_set if body is not None else set()
    if api_key and "api_key" not in provided:
        base["api_key"] = api_key
    if model != DEFAULT_MODEL and "model" not in provided:
        base["model"] = model
    if temperature != 0.2 and "temperature" not in provided:
        base["temperature"] = temperature
    if model_modality != "auto" and "model_modality" not in provided:
        base["model_modality"] = model_modality

    try:
        config = AnalyzeRequest(url=row.get("source_url") or "", **base)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc

    service = build_analysis_service()
    try:
        summary, persisted_summary = await service.resummarize_record(
            id, config, persist=False
        )
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")
    except ResummarizeInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except VideoSummaryError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    await run_in_threadpool(
        repo_update_analysis_summary,
        id,
        persisted_summary,
        DB_PATH,
    )
    return {"status": "ok", "summary": summary}


def _reanalyze_source_url(row: dict[str, Any]) -> str:
    source_url = row.get("source_url") or ""
    if row.get("platform") == "local" or not source_url.startswith(("http://", "https://")):
        raise HTTPException(
            status_code=400,
            detail="本地上传的文件未保留原始文件，无法重新解析，请重新上传。",
        )
    return source_url


@app.post("/api/analyses/{id}/reanalyze")
async def reanalyze_analysis(id: str, body: ReanalyzeRequest = Body(default_factory=ReanalyzeRequest)):
    try:
        row = await run_in_threadpool(repo_load_analysis_record, id, DB_PATH)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")
    source_url = _reanalyze_source_url(row)
    merged = body.model_dump(exclude_none=True)
    try:
        config = AnalyzeRequest(url=source_url, force=True, **merged)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors())
    job_id = job_manager.submit_job(config)
    return {"job_id": job_id}


@app.post("/api/analyses/{id}/retranscribe")
async def retranscribe_analysis(id: str, body: ReanalyzeRequest = Body(default_factory=ReanalyzeRequest)):
    try:
        row = await run_in_threadpool(repo_load_analysis_record, id, DB_PATH)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")
    source_url = _reanalyze_source_url(row)
    merged = body.model_dump(exclude_none=True)
    merged["force_asr"] = True
    try:
        config = AnalyzeRequest(url=source_url, force=True, **merged)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors())
    job_id = job_manager.submit_job(config)
    return {"job_id": job_id}


@app.post("/api/analyses/{id}/ask")
async def ask_question(id: str, request: AskRequest):
    question = request.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")
    if not request.effective_api_key():
        raise HTTPException(status_code=400, detail="请先在设置中配置 LLM API Key")
    try:
        data = await run_in_threadpool(load_analysis_detail, id)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")

    video = data.get("video") or {}
    context = (data.get("transcript") or {}).get("plain_text") or ""
    title = video.get("title") or ""

    caps = resolve_model_capabilities(request.model, request.model_modality)
    media_inputs: list[dict[str, Any]] = []
    if caps.supports_images:
        images = list(video.get("images") or [])
        if images:
            media_inputs = await run_in_threadpool(
                prepare_vision_image_inputs,
                images,
                referer=video.get("source_url") or None,
                archive_dir=ARCHIVE_DIR,
            )
        if not context.strip():
            service = build_analysis_service()
            archived_media = await run_in_threadpool(service._find_archived_media, id)
            if (
                archived_media is not None
                and archived_media.suffix.lower() not in _AUDIO_ONLY_SUFFIXES
            ):
                media_inputs.extend(
                    await run_in_threadpool(sample_video_keyframes, archived_media)
                )

    if not context.strip() and not media_inputs:
        raise HTTPException(status_code=400, detail="该记录没有可用于问答的文本内容或图像媒体")

    def _invoke_answer() -> tuple[str, bool]:
        if not media_inputs:
            return answer_question(title, context, question, request.history, request)
        try:
            params = inspect.signature(answer_question).parameters
            accepts_media = "media_inputs" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            )
        except (TypeError, ValueError):
            accepts_media = False
        if accepts_media:
            return answer_question(
                title,
                context,
                question,
                request.history,
                request,
                media_inputs=media_inputs,
            )
        if context.strip():
            return answer_question(title, context, question, request.history, request)
        raise VideoSummaryError("当前问答接口不支持无文本的多模态媒体输入")

    try:
        answer, truncated = await run_in_threadpool(_invoke_answer)
    except VideoSummaryError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return {"answer": answer, "truncated": truncated}


@app.post("/api/analyses/{id}/sync")
async def sync_record(id: str, request: SyncRequest):
    from web.sync import sync_analysis
    try:
        results = await run_in_threadpool(sync_analysis, id, request, DB_PATH)
        return results
    except Exception as exc:
        logger.warning("Sync endpoint error: %s", exc)
        raise HTTPException(status_code=500, detail="笔记同步失败，请检查凭证配置后重试")


@app.post("/api/analyses/{id}/rewrite")
async def rewrite_record_summary(id: str, request: RewriteRequest):
    if not request.effective_api_key():
        raise HTTPException(status_code=400, detail="请先在设置中配置 LLM API Key")
    try:
        data = await run_in_threadpool(load_analysis_detail, id)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")

    current_summary = data.get("summary") or {}
    title = (data.get("video") or {}).get("title") or "Video Summary"

    try:
        new_summary = await run_in_threadpool(
            rewrite_summary,
            title,
            current_summary,
            request.style,
            request.custom_prompt,
            request
        )
        # Generating a rewrite is non-destructive. It is only persisted after
        # the user explicitly confirms the preview.
        return {"status": "ok", "summary": new_summary, "preview": True}
    except VideoSummaryError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/analyses/{id}/rewrite/commit")
async def commit_rewrite_record_summary(id: str, request: RewriteCommitRequest):
    try:
        existing_summary = await run_in_threadpool(repo_load_analysis_summary, id, DB_PATH)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")

    if not request.summary or not isinstance(request.summary.get("overview"), str) or not request.summary["overview"].strip():
        raise HTTPException(status_code=400, detail="改写结果缺少 overview 字段，无法保存")

    merged_summary = dict(request.summary)
    for key in ("asr_model", "asr_backend", "llm_model", "elapsed_seconds"):
        if merged_summary.get(key) is None and existing_summary.get(key) is not None:
            merged_summary[key] = existing_summary[key]
    merged_summary.setdefault("mode", existing_summary.get("mode") or "llm")

    await run_in_threadpool(
        repo_update_analysis_summary,
        id,
        merged_summary,
        DB_PATH,
    )
    return {"status": "ok"}


@app.post("/api/analyses/{id}/proofread")
async def proofread_record_subtitles(id: str, request: ProofreadRequest):
    if not request.effective_api_key():
        raise HTTPException(status_code=400, detail="请先在设置中配置 LLM API Key")
    try:
        data = await run_in_threadpool(load_analysis_detail, id)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")

    lines = (data.get("transcript") or {}).get("lines") or []
    if not lines:
        raise HTTPException(status_code=400, detail="该记录没有可校对的字幕")

    title = (data.get("video") or {}).get("title") or "Video Summary"

    try:
        corrected_lines = await run_in_threadpool(
            proofread_subtitles,
            title,
            lines,
            request
        )

        subtitle_objects = [
            SubtitleLine(
                start=line.get("start") or 0.0,
                end=line.get("end") or 0.0,
                text=line.get("text") or "",
            )
            for line in corrected_lines
        ]

        plain_text = transcript_lines_to_text(subtitle_objects)
        timestamped_text = transcript_lines_to_timestamped_text(subtitle_objects)

        await run_in_threadpool(
            repo_update_analysis_transcript,
            id,
            plain_text,
            timestamped_text,
            corrected_lines,
            DB_PATH
        )

        return {
            "status": "ok",
            "transcript": {
                "plain_text": plain_text,
                "timestamped_text": timestamped_text,
                "lines": corrected_lines
            }
        }
    except VideoSummaryError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/models/list")
async def list_models(request: ModelListRequest):
    if not request.effective_api_key():
        raise HTTPException(status_code=400, detail="请先在设置中配置 LLM API Key")
    try:
        models = await run_in_threadpool(
            list_openai_models, request.api_base, request.effective_api_key()
        )
    except VideoSummaryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"models": models}


@app.get("/api/models")
async def get_store_models():
    overview = await run_in_threadpool(models_store.store_overview)
    return overview


def _install_model_safe(model_id: str) -> None:
    try:
        models_store.install(model_id)
    except VideoSummaryError as exc:
        logger.warning("Background model install failed for %s: %s", model_id, exc)


@app.post("/api/models/install")
async def install_store_model(request: ModelInstallRequest, background_tasks: BackgroundTasks):
    try:
        await run_in_threadpool(models_store.get_spec, request.model_id)
    except VideoSummaryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    background_tasks.add_task(_install_model_safe, request.model_id)
    return {"status": "started", "model_id": request.model_id}


@app.post("/api/models/remove")
async def remove_store_model(request: ModelRemoveRequest):
    try:
        await run_in_threadpool(models_store.remove, request.model_id)
    except VideoSummaryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"status": "ok", "model_id": request.model_id}


@app.post("/api/analyze")
async def analyze(
    http_request: Request, config: AnalyzeRequest, background_tasks: BackgroundTasks
):
    return await prepare_video_content_stream(http_request, config, background_tasks)


@app.post("/api/analyze/local")
async def analyze_local(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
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
    force: bool = Form(False),
):
    upload_limit = max_upload_bytes()
    declared_size = file.size
    if declared_size is not None and declared_size == 0:
        await file.close()
        raise HTTPException(status_code=400, detail="上传文件不能为空")
    if declared_size is not None and declared_size > upload_limit:
        await file.close()
        raise HTTPException(
            status_code=413,
            detail=f"上传文件不能超过 {upload_limit // 1024 // 1024} MB",
        )

    filename = file.filename or "local_file"
    upload_suffix = Path(filename).suffix
    # 为上传文件创建临时分析配置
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

    async def event_generator():
        temp_file_path = None
        try:
            yield sse_message({"step": 0, "msg": f"正在上传文件: {filename}"})

            # 流式分块写入并顺带计算摘要，防止大文件占用过多内存或被读取两次
            try:
                temp_file_path, digest = await stream_upload_to_tempfile(
                    file, upload_limit, suffix=upload_suffix
                )
            except UploadTooLargeError as e:
                raise VideoSummaryError(str(e)) from e
            if temp_file_path.stat().st_size == 0:
                raise VideoSummaryError("上传文件不能为空")

            service = build_analysis_service()
            async for event in service.analyze_local_file(
                file_path=temp_file_path,
                filename=filename,
                config=config,
                digest=digest,
                background_tasks=background_tasks,
                request=request,
            ):
                yield sse_message(event)

        except Exception as e:
            yield sse_message({"error": f"本地解析错误: {e}"})
        finally:
            await file.close()
            if temp_file_path and temp_file_path.exists():
                try:
                    temp_file_path.unlink()
                except OSError:
                    pass

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/api/analyses")
async def get_analyses(q: str = "", source: str = "", date_range: str = "", category: str = "", limit: int = Query(24, ge=1, le=500), offset: int = Query(0, ge=0), sort_order: Literal["", "newest", "oldest"] = "") -> dict[str, Any]:
    return await run_in_threadpool(
        repo_list_analyses,
        DB_PATH,
        q,
        source,
        date_range,
        category,
        limit,
        offset,
        ARCHIVE_DIR,
        sort_order,
    )


@app.delete("/api/analyses")
async def delete_analyses(request: DeleteRequest) -> dict[str, Any]:
    return await run_in_threadpool(repo_delete_analyses, request.ids, DB_PATH, ARCHIVE_DIR)


@app.delete("/api/analyses/all/clear")
async def clear_all_analyses() -> dict[str, Any]:
    return await run_in_threadpool(repo_clear_all_analyses, DB_PATH, ARCHIVE_DIR)


def load_analysis_detail(id: str) -> dict[str, Any]:
    try:
        return repo_load_analysis_detail(id, DB_PATH, ARCHIVE_DIR)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")


@app.get("/api/analyses/{id}")
async def get_analysis_detail(id: str) -> dict[str, Any]:
    return await run_in_threadpool(load_analysis_detail, id)


@app.delete("/api/analyses/{id}")
async def delete_analysis(id: str) -> dict[str, str]:
    try:
        await run_in_threadpool(repo_delete_analysis, id, DB_PATH, ARCHIVE_DIR)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")
    return {"status": "ok"}


def _sanitize_export_title(title: str | None, fallback: str = "export") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_\u4e00-\u9fff-]", "_", (title or fallback)[:30]).strip("_")
    return cleaned or fallback


def _export_response(content: str, title: str | None, ext: str, media_type: str) -> StreamingResponse:
    safe_title = _sanitize_export_title(title, fallback="export")
    filename = f"{safe_title}.{ext}"
    encoded_filename = urllib.parse.quote(filename)
    return StreamingResponse(
        iter([content.encode("utf-8")]),
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}"},
    )


@app.get("/api/analyses/{id}/export/markdown")
async def export_markdown(id: str):
    data = await run_in_threadpool(load_analysis_detail, id)
    if not data:
        raise HTTPException(status_code=404, detail="未找到记录")
    content = to_markdown(data)
    return _export_response(content, data["video"].get("title"), "md", "text/markdown")


@app.get("/api/analyses/{id}/export/srt")
async def export_srt(id: str):
    data = await run_in_threadpool(load_analysis_detail, id)
    if not data or not data.get("transcript"):
        raise HTTPException(status_code=404, detail="未找到字幕记录")
    content = to_srt(data["transcript"].get("lines") or [])
    return _export_response(content, data["video"].get("title"), "srt", "text/plain")


@app.get("/api/analyses/{id}/export/vtt")
async def export_vtt(id: str):
    data = await run_in_threadpool(load_analysis_detail, id)
    if not data or not data.get("transcript"):
        raise HTTPException(status_code=404, detail="\u672a\u627e\u5230\u5b57\u5e55\u8bb0\u5f55")
    content = to_vtt(data["transcript"].get("lines") or [])
    return _export_response(content, data["video"].get("title"), "vtt", "text/vtt")


@app.get("/api/analyses/{id}/export/text")
async def export_text(id: str):
    data = await run_in_threadpool(load_analysis_detail, id)
    if not data or not data.get("transcript"):
        raise HTTPException(status_code=404, detail="未找到记录")
    content = to_text(data)
    return _export_response(content, data["video"].get("title"), "txt", "text/plain")


@app.post("/api/analyses/export/batch")
async def export_batch(body: BatchExportRequest):
    ids = body.ids
    fmt = body.format
    if not ids:
        raise HTTPException(status_code=400, detail="请选择要导出的记录")

    MAX_EXPORT_ITEMS = 200
    if len(ids) > MAX_EXPORT_ITEMS:
        raise HTTPException(
            status_code=400,
            detail=f"最多支持导出 {MAX_EXPORT_ITEMS} 条记录",
        )

    valid_formats = {"markdown", "srt", "vtt", "text"}
    if fmt not in valid_formats:
        raise HTTPException(status_code=400, detail=f"不支持的格式: {fmt}")

    def _build_batch_zip() -> io.BytesIO:
        buffer = io.BytesIO()
        used_names: set[str] = set()

        def _unique_zip_name(base: str, ext: str) -> str:
            """Multi-part content shares one title across records; identical zip
            entry names silently overwrite, so suffix duplicates (title_2.md)."""
            name = f"{base}.{ext}"
            n = 2
            while name in used_names:
                name = f"{base}_{n}.{ext}"
                n += 1
            used_names.add(name)
            return name

        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for record_id in ids:
                try:
                    data = repo_load_analysis_detail(record_id, DB_PATH, ARCHIVE_DIR)
                except AnalysisNotFound:
                    continue
                if not data:
                    continue

                if fmt == "markdown":
                    content = to_markdown(data)
                    ext = "md"
                elif fmt == "srt":
                    content = to_srt(data["transcript"].get("lines") or [])
                    ext = "srt"
                elif fmt == "vtt":
                    content = to_vtt(data["transcript"].get("lines") or [])
                    ext = "vtt"
                else:
                    content = to_text(data)
                    ext = "txt"

                video = data.get("video") or {}
                safe_title = _sanitize_export_title(video.get("title"), fallback=f"record_{record_id}")
                filename = _unique_zip_name(safe_title, ext)
                zf.writestr(filename, content)

                archive = data.get("archive") or {}
                files = archive.get("files") or []
                # Pair archive entries with this record's deduped base name so
                # same-title records don't mix their archives into one dir.
                base_name = filename[: -len(f".{ext}")]
                for f in files:
                    if f.get("type") == "video":
                        zf.writestr(
                            f"{base_name}_archive/{f['path'].split('/')[-1]}",
                            "(archived)",
                        )
        buffer.seek(0)
        return buffer

    buffer = await run_in_threadpool(_build_batch_zip)
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''vidsight_batch_export.zip"},
    )


def _item_page_no(item: dict[str, Any]) -> str | None:
    page = item.get("page") or item.get("page_no")
    if page is not None:
        return str(page)
    raw_url = item.get("url") or ""
    if raw_url:
        p_vals = urllib.parse.parse_qs(urllib.parse.urlparse(raw_url).query).get("p")
        if p_vals and p_vals[0].isdigit():
            return p_vals[0]
    return None


async def _annotate_in_library(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flag each item that already has a saved record, so the picker UI can
    default it to unchecked instead of re-summarizing (and re-spending LLM
    tokens on) content that's already in the library."""
    from web.library import existing_analysis_records

    lookup: set[str] = set()
    for item in items:
        if item.get("external_id") and item.get("platform"):
            platform = item["platform"]
            external_id = item["external_id"]
            page_no = _item_page_no(item)
            if page_no and page_no != "1":
                lookup.add(f"{platform}:{external_id}:p{page_no}")
            lookup.add(f"{platform}:{external_id}")
            lookup.add(external_id)
    existing = (
        await run_in_threadpool(existing_analysis_records, list(lookup), DB_PATH)
        if lookup
        else {}
    )
    for item in items:
        if not (item.get("external_id") and item.get("platform")):
            item["in_library"] = False
            continue
        platform = item["platform"]
        external_id = item["external_id"]
        page_no = _item_page_no(item)
        if page_no and page_no != "1":
            item["in_library"] = f"{platform}:{external_id}:p{page_no}" in existing
        else:
            item["in_library"] = (
                f"{platform}:{external_id}" in existing
                or existing.get(external_id) == platform
            )
    return items


@app.post("/api/playlist/resolve")
async def resolve_playlist(body: PlaylistResolveRequest):
    url = normalize_url(body.url)
    if not url:
        raise HTTPException(status_code=400, detail="请提供播放列表链接")
    zhihu_cookies = body.zhihu_cookies.strip() or None

    from platforms.collections import resolve_collection
    from platforms.extractors import xiaohongshu, zhihu
    from platforms.extractors.xiaohongshu import extract_profile_note_list
    from platforms.extractors.ytdlp import extract_playlist
    from platforms.resolver import resolve_content

    # --- Xiaohongshu user-profile pages ---
    # 仅纯主页（/user/profile/{userId} 或带尾斜杠）；/user/profile/{userId}/{noteId}
    # 是从主页复制的单条笔记链接，不属于列表页。
    _xhs_profile = xiaohongshu.match(url) and re.search(
        r"/user/profile/[^/]+/?$", urllib.parse.urlparse(url).path
    )
    if _xhs_profile:
        try:
            _final_url, notes = await run_in_threadpool(extract_profile_note_list, url)
        except VideoSummaryError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        items = []
        for n in notes:
            note_id = n.get("noteId", "")
            note_url = f"https://www.xiaohongshu.com/explore/{note_id}" if note_id else ""
            thumb = None
            cover = n.get("cover")
            if isinstance(cover, list) and cover and isinstance(cover[0], dict):
                thumb = xiaohongshu.pick_image_url(cover[0])
            items.append({
                "title": n.get("title") or "无标题",
                "url": note_url,
                "duration": None,
                "thumbnail": thumb,
                "platform": "xiaohongshu",
                "external_id": note_id,
            })
        if not items:
            raise HTTPException(
                status_code=404,
                detail=(
                    "无法获取该主页的笔记列表：小红书不再向未登录访问返回笔记列表"
                    "（主页笔记需登录后才能获取链接）。"
                    "请在该主页打开任意笔记、复制链接后直接粘贴解析。"
                ),
            )
        items = await _annotate_in_library(items)
        return {"items": items, "platform": "xiaohongshu"}

    try:
        collection_cookies = zhihu_cookies if (zhihu_cookies and zhihu.match_collection(url)) else None
        collection_items = await run_in_threadpool(resolve_collection, url, collection_cookies)
    except VideoSummaryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if collection_items is not None:
        if not collection_items:
            raise HTTPException(status_code=404, detail="收藏夹为空，或内容类型暂不支持（目前仅支持回答/文章）")
        collection_items = await _annotate_in_library(collection_items)
        return {"items": collection_items, "platform": collection_items[0].get("platform")}

    try:
        items = await run_in_threadpool(extract_playlist, url)
        if items:
            items = await _annotate_in_library(items)
            return {"items": items, "platform": items[0].get("platform")}
    except VideoSummaryError:
        pass

    try:
        if zhihu_cookies and zhihu.match(url):
            content = await run_in_threadpool(resolve_content, url, zhihu_cookies)
        else:
            content = await run_in_threadpool(resolve_content, url)
    except VideoSummaryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    item = {
        "title": content.info.title,
        "url": content.source_url,
        "duration": content.info.duration,
        "thumbnail": content.info.pic,
        "platform": content.platform,
        "external_id": content.info.external_id,
    }
    item = (await _annotate_in_library([item]))[0]
    return {"items": [item], "platform": content.platform}


@app.get("/api/media-proxy")
async def media_proxy(request: Request, platform: str, id: str):
    """Stream a platform's media through Vidsight so the browser plays a
    same-origin resource, bypassing Douyin's third-party hotlink block.

    The upstream URL is obtained from our own resolver (never arbitrary user
    input), and we only proxy platforms we explicitly support, so this is not
    an open proxy.
    """
    if platform != "douyin":
        raise HTTPException(status_code=400, detail="不支持的代理平台")
    if not re.fullmatch(r"[0-9]+", id):
        raise HTTPException(status_code=400, detail="无效的抖音作品 ID")

    try:
        play_url = await run_in_threadpool(fresh_play_url, id)
    except VideoSummaryError as exc:
        raise HTTPException(status_code=502, detail=f"获取播放地址失败: {exc}")

    headers = {
        "User-Agent": MOBILE_UA,
        "Referer": "https://www.douyin.com/",
    }
    cookie = cookie_header("douyin")
    if cookie:
        headers["Cookie"] = cookie
    range_header = request.headers.get("Range")
    if range_header:
        headers["Range"] = range_header

    client = _HTTPX_CLIENT or httpx.AsyncClient(follow_redirects=True, timeout=30.0)
    persistent = _HTTPX_CLIENT is not None
    try:
        upstream = await client.send(
            client.build_request("GET", play_url, headers=headers), stream=True
        )
    except httpx.HTTPError as exc:
        if not persistent:
            await client.aclose()
        raise HTTPException(status_code=502, detail=f"拉取视频失败: {exc}")

    if upstream.status_code >= 400:
        await upstream.aclose()
        if not persistent:
            await client.aclose()
        raise HTTPException(status_code=502, detail=f"上游返回错误状态码: {upstream.status_code}")

    out_headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
    }
    content_type = upstream.headers.get("content-type")
    if content_type:
        out_headers["Content-Type"] = content_type
    content_length = upstream.headers.get("content-length")
    if content_length:
        out_headers["Content-Length"] = content_length
    content_range = upstream.headers.get("content-range")
    if content_range:
        out_headers["Content-Range"] = content_range

    closed = False

    async def _close_upstream() -> None:
        nonlocal closed
        if closed:
            return
        closed = True
        await upstream.aclose()
        if not persistent:
            await client.aclose()

    async def _stream():
        try:
            async for chunk in upstream.aiter_bytes(chunk_size=65536):
                yield chunk
        except httpx.HTTPError as exc:
            logger.warning("Upstream stream error in media_proxy: %s", exc)
        finally:
            await _close_upstream()

    return StreamingResponse(
        _stream(),
        status_code=upstream.status_code,
        headers=out_headers,
        background=BackgroundTask(_close_upstream),
    )


app.include_router(agent_router)


@app.api_route("/static/archives/{file_path:path}", methods=["GET", "HEAD"], name="archives")
async def serve_archive_file(file_path: str) -> FileResponse:
    if not file_path or "\\" in file_path or Path(file_path).is_absolute():
        raise HTTPException(status_code=404, detail="Archive file not found")
    base_dir = ARCHIVE_DIR.resolve()
    target = (base_dir / file_path).resolve()
    if not target.is_relative_to(base_dir) or not target.is_file():
        raise HTTPException(status_code=404, detail="Archive file not found")
    return FileResponse(target)


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
