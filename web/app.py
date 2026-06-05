from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime
import urllib.parse
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

# 尝试手动加载 .env 文件，避免依赖第三方库
if os.path.exists(".env"):
    with open(".env", "r") as f:
        for line in f:
            if "=" in line:
                k, v = line.strip().split("=", 1)
                os.environ[k] = v

from fastapi import FastAPI, HTTPException, BackgroundTasks, File, UploadFile
from fastapi.responses import HTMLResponse, FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from platforms.base import ContentInfo
from core import (
    VideoSummaryError,
    SubtitleLine,
    transcript_lines_to_text,
    transcript_lines_to_timestamped_text,
    transcribe_local_file,
    transcribe_audio,
    download_video_and_audio,
    archive_content,
)
from core.export import to_markdown, to_srt
from platforms import resolve_content
from web.schemas import (
    AnalyzeRequest,
    DeleteRequest,
    DEFAULT_API_BASE,
    DEFAULT_ASR_LANGUAGE,
    DEFAULT_ASR_MODEL,
    DEFAULT_MODEL,
)
from web.library import (
    AnalysisNotFound,
    clear_all_analyses as repo_clear_all_analyses,
    delete_analysis as repo_delete_analysis,
    delete_analyses as repo_delete_analyses,
    infer_platform as repo_infer_platform,
    init_db as repo_init_db,
    list_analyses as repo_list_analyses,
    load_analysis_record as repo_load_analysis_record,
    load_analysis_detail as repo_load_analysis_detail,
    merge_legacy_archive_item as repo_merge_legacy_archive_item,
    prepare_archive_dir as repo_prepare_archive_dir,
    save_analysis as repo_save_analysis,
    update_analysis_summary as repo_update_analysis_summary,
    update_archive as repo_update_archive,
)
from web.summarization import summarize_locally, summarize_with_llm


@asynccontextmanager
async def lifespan(_: FastAPI):
    await run_in_threadpool(init_db)
    await run_in_threadpool(prepare_archive_dir)
    yield


app = FastAPI(title="Video Summarizer", lifespan=lifespan)
PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_DIR / "static"
PROJECT_ROOT = PACKAGE_DIR.parent
DB_PATH = Path(os.environ.get("VIDSIGHT_DB_PATH", "library.db"))


def project_path_from_env(value: str | None, default: Path) -> Path:
    path = Path(value).expanduser() if value else default
    return path if path.is_absolute() else PROJECT_ROOT / path


ARCHIVE_DIR = project_path_from_env(
    os.environ.get("VIDSIGHT_ARCHIVE_DIR"),
    PROJECT_ROOT / "data" / "archives",
)
LEGACY_ARCHIVE_DIR = STATIC_DIR / "archives"

def archive_task(url: str, platform: str, external_id: str, images: list[Any] | None, entry_id: str, existing_video_path: str | None = None):
    try:
        evp = Path(existing_video_path) if existing_video_path else None
        archive_data = archive_content(url, platform, external_id, images, archive_base_dir=ARCHIVE_DIR, existing_video=evp)
        if archive_data:
            repo_update_archive(entry_id, archive_data, DB_PATH)
    except Exception as e:
        print(f"Background archiving failed: {e}")
    finally:
        cleanup_asr_temp_parent(existing_video_path)


def cleanup_asr_temp_parent(existing_video_path: str | None) -> None:
    if not existing_video_path:
        return
    parent_dir = Path(existing_video_path).parent
    if "vidsight-asr-" in parent_dir.name:
        shutil.rmtree(parent_dir, ignore_errors=True)


async def prepare_video_content_stream(config: AnalyzeRequest, background_tasks: BackgroundTasks):
    async def event_generator():
        cached_video_path = None
        archive_scheduled = False
        try:
            # Step 1: Resolve info
            yield f"data: {json.dumps({'step': 0, 'msg': '正在拉取视频信息...'})}\n\n"
            content = await run_in_threadpool(resolve_content, config.url, config.zhihu_cookies)
            info = content.info
            entry_id = info.bvid or info.external_id or "local"
            yield f"data: {json.dumps({'step': 1, 'msg': f'解析成功: {info.title}', 'video': asdict(info)})}\n\n"

            # Step 2: Subtitles/ASR
            lines = content.transcript
            source = content.transcript_source
            if content.requires_asr:
                if not config.allow_asr:
                    raise VideoSummaryError("该内容没有可直接读取的字幕，且本地 ASR 已关闭。")
                yield f"data: {json.dumps({'step': 1, 'msg': '未找到字幕，启动本地 ASR 转写...'})}\n\n"
                transcribe_url = content.media_url or content.source_url
                
                def run_asr_logic():
                    nonlocal cached_video_path
                    
                    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(entry_id))
                    archived_video = ARCHIVE_DIR / safe_id / "video.mp4"
                    
                    # 终极优化：如果本地归档库里已经有这个视频了，直接拿来做 ASR，彻底免下载！
                    if archived_video.exists() and archived_video.is_file():
                        with tempfile.TemporaryDirectory(prefix="vidsight-asr-") as temp_dir:
                            return transcribe_local_file(
                                archived_video,
                                Path(temp_dir),
                                config.asr_model,
                                config.asr_language,
                            )
                    
                    # 否则，下载到临时目录
                    actual_work_dir = Path(config.work_dir).expanduser() if config.work_dir.strip() else None
                    
                    def do_download_and_transcribe(work_path: Path):
                        nonlocal cached_video_path
                        v_path, a_path = download_video_and_audio(transcribe_url, work_path)
                        cached_video_path = str(v_path)
                        return transcribe_audio(a_path, work_path, config.asr_model, config.asr_language)

                    if actual_work_dir:
                        actual_work_dir.mkdir(parents=True, exist_ok=True)
                        return do_download_and_transcribe(actual_work_dir)
                    else:
                        # 手动管理临时目录，如果需要归档，则不要在 ASR 结束后立即删除
                        temp_dir_str = tempfile.mkdtemp(prefix="vidsight-asr-")
                        try:
                            return do_download_and_transcribe(Path(temp_dir_str))
                        except Exception:
                            shutil.rmtree(temp_dir_str, ignore_errors=True)
                            raise
                
                lines = await run_in_threadpool(run_asr_logic)
                source = "asr"
            
            if not lines:
                raise VideoSummaryError("转写结果为空或不可用")

            yield f"data: {json.dumps({'step': 2, 'msg': f'获取到 {len(lines)} 条文本内容'})}\n\n"

            # Step 3: Summarize
            yield f"data: {json.dumps({'step': 3, 'msg': '正在生成结构化总结...'})}\n\n"
            plain_text = transcript_lines_to_text(lines)
            timestamped_text = transcript_lines_to_timestamped_text(lines)
            
            # 校准时长：如果转写结果的最后一条字幕时间超过了 API 给的原始视频时长，则修正
            if lines:
                actual_duration = int(max([l.end for l in lines]))
                if info.duration is None or actual_duration > info.duration:
                    info.duration = actual_duration

            if config.use_llm and config.api_key.strip():
                summary = await run_in_threadpool(summarize_with_llm, info, plain_text, config)
                mode = "llm"
            else:
                summary = await run_in_threadpool(summarize_locally, info, lines)
                mode = "local"
            yield f"data: {json.dumps({'step': 4, 'msg': '摘要生成完成'})}\n\n"

            # Final Payload
            payload = {
                "video": {
                    **asdict(info),
                    "id": entry_id,
                    "author": info.author or info.owner,
                    "platform": content.platform,
                    "source_url": content.source_url,
                    "embed_url": content.embed_url,
                    "media_url": content.media_url,
                    "images": content.images or [],
                    "source": source,
                },
                "transcript": {
                    "plain_text": plain_text,
                    "timestamped_text": timestamped_text,
                    "line_count": len(lines),
                    "lines": [asdict(l) if hasattr(l, "__dict__") else l for l in lines],
                    "blocks": content.blocks or [],
                },
                "summary": {**summary, "mode": mode},
            }
            await run_in_threadpool(save_analysis, payload)

            if config.allow_archive:
                background_tasks.add_task(archive_task, content.source_url, content.platform, entry_id, content.images, entry_id, cached_video_path)
                archive_scheduled = True
            
            yield f"data: {json.dumps({'done': True, 'payload': payload})}\n\n"

        except VideoSummaryError as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': f'系统错误: {str(e)}'})}\n\n"
        finally:
            if not archive_scheduled:
                cleanup_asr_temp_parent(cached_video_path)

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
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/config")
async def get_config() -> dict[str, str]:
    return {"env_api_key": os.getenv("DeepSeek-API_KEY", "")}


@app.post("/api/analyses/{id}/resummarize")
async def resummarize(
    id: str,
    api_key: str = "",
    model: str = DEFAULT_MODEL,
    temperature: float = 0.2,
):
    try:
        row = await run_in_threadpool(repo_load_analysis_record, id, DB_PATH)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")

    lines_data = json.loads(row["lines_json"])
    lines = [SubtitleLine(**l) for l in lines_data]

    info = ContentInfo(
        title=row["title"],
        owner=row["owner"],
        description=row["description"],
        pic=row["pic"],
        duration=row["duration"],
        external_id=row["id"],
    )
    config = AnalyzeRequest(url=row["source_url"], api_key=api_key, model=model, temperature=temperature)

    if config.api_key.strip():
        plain_text = transcript_lines_to_text(lines)
        summary = await run_in_threadpool(summarize_with_llm, info, plain_text, config)
        mode = "llm"
    else:
        summary = await run_in_threadpool(summarize_locally, info, lines)
        mode = "local"

    await run_in_threadpool(
        repo_update_analysis_summary,
        id,
        {**summary, "mode": mode},
        DB_PATH,
    )
    return {"status": "ok", "summary": summary}


@app.post("/api/analyze")
async def analyze(request: AnalyzeRequest, background_tasks: BackgroundTasks):
    return await prepare_video_content_stream(request, background_tasks)


@app.post("/api/analyze/local")
async def analyze_local(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    use_llm: bool = True,
    api_base: str = DEFAULT_API_BASE,
    api_key: str = "",
    model: str = DEFAULT_MODEL,
    temperature: float = 0.2,
    asr_model: str = DEFAULT_ASR_MODEL,
    asr_language: str = DEFAULT_ASR_LANGUAGE,
):
    filename = file.filename or "local_file"
    # 为上传文件创建临时分析配置
    config = AnalyzeRequest(
        url=filename,
        use_llm=use_llm,
        api_base=api_base,
        api_key=api_key,
        model=model,
        temperature=temperature,
        asr_model=asr_model,
        asr_language=asr_language,
    )

    async def event_generator():
        temp_file_path = None
        try:
            yield f"data: {json.dumps({'step': 0, 'msg': f'正在上传文件: {filename}'})}\n\n"
            
            # 使用流式分块写入，防止大文件占用过多内存
            digest = hashlib.sha256()
            with tempfile.NamedTemporaryFile(delete=False, suffix=Path(filename).suffix) as tmp:
                while chunk := await file.read(1024 * 1024): # 1MB chunks
                    digest.update(chunk)
                    tmp.write(chunk)
                temp_file_path = Path(tmp.name)
            
            yield f"data: {json.dumps({'step': 1, 'msg': '上传完成，启动本地 ASR 转写...'})}\n\n"
            
            entry_id = f"local_{digest.hexdigest()[:16]}"

            # 构建本地视频信息
            info = ContentInfo(
                title=filename,
                owner="本地上传",
                description=f"上传时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                pic=None,
                duration=None,
                external_id=entry_id
            )

            # 启动转写
            def run_asr_logic():
                with tempfile.TemporaryDirectory(prefix="vidsight-asr-local-") as temp_dir:
                    return transcribe_local_file(
                        temp_file_path,
                        work_dir=Path(temp_dir),
                        model=config.asr_model,
                        language=config.asr_language,
                    )
            
            lines = await run_in_threadpool(run_asr_logic)
            yield f"data: {json.dumps({'step': 2, 'msg': f'获取到 {len(lines)} 条文本内容'})}\n\n"

            # 总结
            yield f"data: {json.dumps({'step': 3, 'msg': '正在生成结构化总结...'})}\n\n"
            plain_text = transcript_lines_to_text(lines)
            timestamped_text = transcript_lines_to_timestamped_text(lines)
            
            # 估算时长
            duration = max([l.end for l in lines]) if lines else 0
            info.duration = int(duration)
            
            if config.use_llm and config.api_key.strip():
                summary = await run_in_threadpool(summarize_with_llm, info, plain_text, config)
                mode = "llm"
            else:
                summary = await run_in_threadpool(summarize_locally, info, lines)
                mode = "local"
            yield f"data: {json.dumps({'step': 4, 'msg': '摘要生成完成'})}\n\n"

            payload = {
                "video": {
                    **asdict(info),
                    "id": entry_id,
                    "platform": "local",
                    "source_url": filename,
                    "embed_url": "",
                    "source": "asr",
                },
                "transcript": {
                    "plain_text": plain_text,
                    "timestamped_text": timestamped_text,
                    "line_count": len(lines),
                    "lines": [asdict(l) if hasattr(l, "__dict__") else l for l in lines],
                },
                "summary": {**summary, "mode": mode},
            }
            await run_in_threadpool(save_analysis, payload)
            yield f"data: {json.dumps({'done': True, 'payload': payload})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'error': f'本地解析错误: {str(e)}'})}\n\n"
        finally:
            await file.close()
            if temp_file_path and temp_file_path.exists():
                try:
                    temp_file_path.unlink()
                except Exception:
                    pass

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/api/analyses")
async def get_analyses(q: str = "", source: str = "", date_range: str = "", limit: int = 24, offset: int = 0) -> dict[str, Any]:
    return await run_in_threadpool(
        repo_list_analyses,
        DB_PATH,
        q,
        source,
        date_range,
        limit,
        offset,
    )


@app.delete("/api/analyses")
async def delete_analyses(request: DeleteRequest) -> dict[str, Any]:
    return await run_in_threadpool(repo_delete_analyses, request.ids, DB_PATH, ARCHIVE_DIR)


@app.delete("/api/analyses/all/clear")
async def clear_all_analyses() -> dict[str, Any]:
    return await run_in_threadpool(repo_clear_all_analyses, DB_PATH, ARCHIVE_DIR)


def load_analysis_detail(id: str) -> dict[str, Any]:
    try:
        return repo_load_analysis_detail(id, DB_PATH)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")


@app.get("/api/analyses/{id}")
async def get_analysis_detail(id: str) -> dict[str, Any]:
    return await run_in_threadpool(load_analysis_detail, id)


@app.delete("/api/analyses/{id}")
async def delete_analysis(id: str) -> dict[str, str]:
    try:
        await run_in_threadpool(repo_delete_analysis, id, DB_PATH)
    except AnalysisNotFound:
        raise HTTPException(status_code=404, detail="未找到该分析记录")
    return {"status": "ok"}


@app.get("/api/analyses/{id}/export/markdown")
async def export_markdown(id: str):
    data = await run_in_threadpool(load_analysis_detail, id)
    if not data:
        raise HTTPException(status_code=404, detail="未找到记录")
    content = to_markdown(data)
    # 提取合法的文件名
    safe_title = re.sub(r'[^a-zA-Z0-9_\u4e00-\u9fa5-]', '_', data['video']['title'][:30])
    filename = f"{safe_title}.md"
    encoded_filename = urllib.parse.quote(filename)
    return StreamingResponse(
        iter([content.encode("utf-8")]),
        media_type="text/markdown",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}"}
    )


@app.get("/api/analyses/{id}/export/srt")
async def export_srt(id: str):
    data = await run_in_threadpool(load_analysis_detail, id)
    if not data or not data.get("transcript"):
        raise HTTPException(status_code=404, detail="未找到字幕记录")
    content = to_srt(data["transcript"].get("lines") or [])
    safe_title = re.sub(r'[^a-zA-Z0-9_\u4e00-\u9fa5-]', '_', data['video']['title'][:30])
    filename = f"{safe_title}.srt"
    encoded_filename = urllib.parse.quote(filename)
    return StreamingResponse(
        iter([content.encode("utf-8")]),
        media_type="text/plain",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}"}
    )


app.mount("/static/archives", StaticFiles(directory=ARCHIVE_DIR, check_dir=False), name="archives")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
