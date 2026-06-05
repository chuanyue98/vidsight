from __future__ import annotations

import html as html_lib
import hashlib
import json
import os
import re
import sqlite3
import shutil
import tempfile
from datetime import datetime
import urllib.error
import urllib.parse
import urllib.request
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

from fastapi import FastAPI, HTTPException, BackgroundTasks, Request, File, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from platforms.base import ContentInfo
from core import (
    VideoSummaryError,
    SubtitleLine,
    summarize,
    build_document_outline,
    transcript_lines_to_text,
    transcript_lines_to_timestamped_text,
    transcribe_video_url,
    transcribe_local_file,
    transcribe_audio,
    download_video_and_audio,
    archive_content,
    USER_AGENT,
)
from core.export import to_markdown, to_srt
from platforms import resolve_content


app = FastAPI(title="Video Summarizer")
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

DEFAULT_API_BASE = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"
DEFAULT_ASR_MODEL = "base"
DEFAULT_ASR_LANGUAGE = "Chinese"
DEFAULT_MAX_INPUT_CHARS = 20000
DEFAULT_CHUNK_CHARS = 7000


class AnalyzeRequest(BaseModel):
    url: str
    use_llm: bool = True
    api_base: str = DEFAULT_API_BASE
    api_key: str = ""
    model: str = DEFAULT_MODEL
    temperature: float = 0.2
    max_tokens: int = 4096
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS
    chunk_chars: int = DEFAULT_CHUNK_CHARS
    request_timeout: float = 60.0
    asr_model: str = DEFAULT_ASR_MODEL
    asr_language: str = DEFAULT_ASR_LANGUAGE
    work_dir: str = ""
    keep_files: bool = False
    allow_asr: bool = True
    allow_archive: bool = False
    custom_prompt: str = ""
    zhihu_cookies: str = ""


class DeleteRequest(BaseModel):
    ids: list[str]


def normalize_api_base(api_base: str) -> str:
    value = api_base.strip().rstrip("/")
    if not value:
        return DEFAULT_API_BASE
    if value.endswith("/chat/completions"):
        return value[: -len("/chat/completions")]
    if not value.endswith("/v1"):
        value = value + "/v1"
    return value


def extract_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    if start == -1:
        raise ValueError("no json object found")
    end = cleaned.rfind("}")
    if end > start:
        try:
            return json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError:
            pass
    # The response was likely truncated (e.g. token limit) — try to repair it.
    return json.loads(_repair_truncated_json(cleaned[start:]))


def _repair_truncated_json(fragment: str) -> str:
    """Best-effort close of a truncated JSON object: balance open braces/brackets,
    terminating an unfinished string and dropping a dangling key/comma."""
    out: list[str] = []
    stack: list[str] = []
    in_string = False
    escaped = False
    for ch in fragment:
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if stack:
                stack.pop()
        out.append(ch)
    if in_string:
        # If truncated right after a backslash, that backslash would escape the
        # quote we add — complete it to a literal backslash first.
        if escaped:
            out.append("\\")
        out.append('"')
    repaired = "".join(out)
    # Drop a trailing incomplete `"key":` or stray comma before closing.
    repaired = re.sub(r",\s*$", "", repaired)
    repaired = re.sub(r'[,{]\s*"[^"]*"\s*:?\s*$', lambda m: m.group(0)[0] if m.group(0)[0] == "{" else "", repaired)
    repaired = re.sub(r",\s*$", "", repaired)
    for closer in reversed(stack):
        repaired += closer
    return repaired


def openai_chat_completion(
    api_base: str,
    api_key: str,
    model: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
    timeout: float = 60.0,
) -> str:
    url = f"{normalize_api_base(api_base)}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            res = json.loads(response.read().decode("utf-8"))
            return res["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"模型接口请求失败: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"模型接口请求失败: {exc.reason}") from exc
    except TimeoutError as exc:
        raise VideoSummaryError("模型接口请求超时") from exc


def chunk_text(text: str, chunk_chars: int) -> list[str]:
    sentences = re.split(r"(?<=[。！？!?；;])\s*|\n+", text)
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if current_len + len(sentence) > chunk_chars and current:
            chunks.append(" ".join(current))
            current = []
            current_len = 0
        current.append(sentence)
        current_len += len(sentence)
    if current:
        chunks.append(" ".join(current))
    return chunks


# Content types that are text documents (no timeline) rather than timed media.
DOCUMENT_TYPES = {"article", "answer", "note", "post"}


def is_document(info: ContentInfo) -> bool:
    return (info.content_type or "video") in DOCUMENT_TYPES


def summarize_with_llm(
    info: ContentInfo,
    transcript_text: str,
    config: AnalyzeRequest,
) -> dict[str, Any]:
    chunks = chunk_text(transcript_text, config.chunk_chars)
    full_transcript = (
        transcript_text[: config.max_input_chars]
        if len(transcript_text) > config.max_input_chars
        else transcript_text
    )

    additional_req = f"\n用户自定义要求：{config.custom_prompt}" if config.custom_prompt.strip() else ""

    if is_document(info):
        kind_label = "图文内容"
        merged_prompt = f"""请为以下图文内容生成结构化总结。
标题：{info.title}
作者：{info.author or info.owner}
描述：{info.description or "无"}

正文内容：
{full_transcript}

请严格按以下 JSON 格式输出，不要包含任何额外文字：
{{
  "title": "内容标题",
  "overview": "500字以内的核心内容综述",
  "key_points": ["核心要点1", "核心要点2", ...],
  "chapter_outline": [{{ "timestamp": "", "title": "小节标题", "summary": "小节简述" }}, ...],
  "keywords": ["关键词1", "关键词2", ...],
  "action_items": ["待办事项或建议1", ...]
}}

要求：
1. 语言必须为中文。
2. `overview` 需包含文章的主旨、背景及核心结论。
3. `key_points` 提取 5-10 个关键细节。
4. `chapter_outline` 按正文的逻辑小节划分，每个小节给出标题和简述；`timestamp` 一律留空字符串，不要编造时间。
5. `keywords` 提供 5-8 个标签。
6. `action_items` 基于内容给出 3-5 条实际操作建议或深入思考。{additional_req}
"""
    else:
        kind_label = "视频"
        merged_prompt = f"""请为以下视频内容生成结构化总结。
视频标题：{info.title}
作者：{info.author or info.owner}
描述：{info.description or "无"}

转写内容：
{full_transcript}

请严格按以下 JSON 格式输出，不要包含任何额外文字：
{{
  "title": "视频标题",
  "overview": "500字以内的核心内容综述",
  "key_points": ["核心要点1", "核心要点2", ...],
  "chapter_outline": [{{ "timestamp": "mm:ss", "title": "章节标题", "summary": "章节简述" }}, ...],
  "keywords": ["关键词1", "关键词2", ...],
  "action_items": ["待办事项或建议1", ...]
}}

要求：
1. 语言必须为中文。
2. `overview` 需包含视频的主旨、背景及核心结论。
3. `key_points` 提取 5-10 个关键细节。
4. `chapter_outline` 必须包含时间戳（如果转写中有）。
5. `keywords` 提供 5-8 个标签。
6. `action_items` 基于视频内容给出 3-5 条实际操作建议或深入思考。{additional_req}
"""
    content = openai_chat_completion(
        api_base=config.api_base,
        api_key=config.api_key,
        model=config.model,
        messages=[
            {
                "role": "system",
                "content": f"你是一个严谨的中文{kind_label}总结助手。只输出严格 JSON。",
            },
            {"role": "user", "content": merged_prompt},
        ],
        temperature=config.temperature,
        max_tokens=config.max_tokens,
        timeout=config.request_timeout,
    )
    try:
        return extract_json_object(content)
    except Exception:
        # Couldn't parse JSON even after repair — surface a clean message, not the raw blob.
        looks_like_json = content.lstrip().startswith("{")
        overview = (
            "摘要生成失败：模型未返回有效 JSON（可能被 max_tokens 截断，可调高后重试）。"
            if looks_like_json
            else content
        )
        return {
            "title": info.title,
            "overview": overview,
            "key_points": [],
            "chapter_outline": [],
            "keywords": [],
            "action_items": [],
            "raw": content,
        }


def summarize_locally(info: ContentInfo, lines: list[Any]) -> dict[str, Any]:
    local = summarize(lines, 8, video_duration=info.duration)
    if is_document(info):
        full_text = "\n".join(line.text for line in lines)
        sections = (info.metadata or {}).get("sections")
        chapter_outline = [
            {"timestamp": "", "title": s["title"], "summary": s["summary"]}
            for s in build_document_outline(full_text, sections)
        ]
    else:
        chapter_outline = [
            {"timestamp": ts, "title": title, "summary": ""} for ts, title in local["outline"]
        ]
    return {
        "title": info.title,
        "overview": "未配置 LLM 或未提供 API Key，已使用本地抽取式摘要。",
        "key_points": local["bullets"],
        "chapter_outline": chapter_outline,
        "keywords": local["keywords"],
        "action_items": [],
        "summary_text": "\n".join(f"- {bullet}" for bullet in local["bullets"]),
        "mode": "local",
    }


def archive_task(url: str, platform: str, external_id: str, images: list[Any] | None, entry_id: str, existing_video_path: str | None = None):
    try:
        evp = Path(existing_video_path) if existing_video_path else None
        archive_data = archive_content(url, platform, external_id, images, archive_base_dir=ARCHIVE_DIR, existing_video=evp)
        if archive_data:
            with sqlite3.connect(DB_PATH) as conn:
                conn.execute(
                    "UPDATE analyses SET archive_json = ? WHERE id = ?",
                    (json.dumps(archive_data, ensure_ascii=False), entry_id)
                )
                # Repoint inline document images to their archived local copies so
                # the saved content survives the original (zhihu) URLs expiring.
                image_map = archive_data.get("image_map") or {}
                if image_map:
                    row = conn.execute("SELECT blocks_json FROM analyses WHERE id = ?", (entry_id,)).fetchone()
                    if row and row[0]:
                        blocks = json.loads(row[0])
                        changed = False
                        for block in blocks:
                            if block.get("type") == "image" and block.get("src") in image_map:
                                block["src"] = image_map[block["src"]]
                                changed = True
                        if changed:
                            conn.execute(
                                "UPDATE analyses SET blocks_json = ? WHERE id = ?",
                                (json.dumps(blocks, ensure_ascii=False), entry_id)
                            )
    except Exception as e:
        print(f"Background archiving failed: {e}")
    finally:
        # 清理由 ASR 阶段遗留的临时下载目录（如果存在）
        if existing_video_path:
            parent_dir = Path(existing_video_path).parent
            if "vidsight-asr-" in parent_dir.name:
                shutil.rmtree(parent_dir, ignore_errors=True)


async def prepare_video_content_stream(config: AnalyzeRequest, background_tasks: BackgroundTasks):
    async def event_generator():
        try:
            # Step 1: Resolve info
            yield f"data: {json.dumps({'step': 0, 'msg': '正在拉取视频信息...'})}\n\n"
            content = resolve_content(config.url, config.zhihu_cookies)
            info = content.info
            entry_id = info.bvid or info.external_id or "local"
            yield f"data: {json.dumps({'step': 1, 'msg': f'解析成功: {info.title}', 'video': asdict(info)})}\n\n"

            # Step 2: Subtitles/ASR
            lines = content.transcript
            source = content.transcript_source
            cached_video_path = None
            
            if content.requires_asr:
                if not config.allow_asr:
                    raise VideoSummaryError("该内容没有可直接读取的字幕，且本地 ASR 已关闭。")
                yield f"data: {json.dumps({'step': 1, 'msg': '未找到字幕，启动本地 ASR 转写...'})}\n\n"
                transcribe_url = content.media_url or content.source_url
                
                # ASR and downloads are blocking; this local app runs them inline
                # to avoid the current anyio/threadpool hang in tests.
                def run_asr_logic():
                    nonlocal cached_video_path
                    
                    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(entry_id))
                    archived_video = ARCHIVE_DIR / safe_id / "video.mp4"
                    
                    # 终极优化：如果本地归档库里已经有这个视频了，直接拿来做 ASR，彻底免下载！
                    if archived_video.exists() and archived_video.is_file():
                        yield_msg = "检测到本地已有归档视频，直接提取音频转写..." # Not yielded here, but logic skips download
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
                            result_lines = do_download_and_transcribe(Path(temp_dir_str))
                            if not config.allow_archive:
                                shutil.rmtree(temp_dir_str, ignore_errors=True)
                            return result_lines
                        except Exception:
                            shutil.rmtree(temp_dir_str, ignore_errors=True)
                            raise
                
                lines = run_asr_logic()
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
                summary = summarize_with_llm(info, plain_text, config)
                mode = "llm"
            else:
                summary = summarize_locally(info, lines)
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
            save_analysis(payload)

            if config.allow_archive:
                background_tasks.add_task(archive_task, content.source_url, content.platform, entry_id, content.images, entry_id, cached_video_path)
            
            yield f"data: {json.dumps({'done': True, 'payload': payload})}\n\n"

        except VideoSummaryError as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': f'系统错误: {str(e)}'})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS analyses (
                id TEXT PRIMARY KEY,
                title TEXT,
                owner TEXT,
                description TEXT,
                pic TEXT,
                duration INTEGER,
                source_url TEXT,
                embed_url TEXT,
                source TEXT,
                platform TEXT,
                media_url TEXT,
                images_json TEXT,
                plain_text TEXT,
                timestamped_text TEXT,
                lines_json TEXT,
                summary TEXT,
                archive_json TEXT,
                blocks_json TEXT,
                content_type TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # 尝试添加新列（如果已存在则忽略）
        for column in ("archive_json TEXT", "blocks_json TEXT", "content_type TEXT", "platform TEXT", "media_url TEXT", "images_json TEXT"):
            try:
                conn.execute(f"ALTER TABLE analyses ADD COLUMN {column}")
            except sqlite3.OperationalError:
                pass


init_db()


def prepare_archive_dir() -> None:
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    if not LEGACY_ARCHIVE_DIR.exists() or LEGACY_ARCHIVE_DIR.resolve() == ARCHIVE_DIR.resolve():
        return
    for item in LEGACY_ARCHIVE_DIR.iterdir():
        merge_legacy_archive_item(item, ARCHIVE_DIR / item.name)
    try:
        LEGACY_ARCHIVE_DIR.rmdir()
    except OSError:
        pass


def merge_legacy_archive_item(source: Path, target: Path) -> None:
    if source.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        for child in source.iterdir():
            merge_legacy_archive_item(child, target / child.name)
        try:
            source.rmdir()
        except OSError:
            pass
        return

    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))


prepare_archive_dir()


def infer_platform(source_url: str | None, stored_source: str | None = None) -> str:
    url = (source_url or "").lower()
    if "bilibili.com" in url or "b23.tv" in url:
        return "bilibili"
    if "douyin.com" in url:
        return "douyin"
    if "xiaohongshu.com" in url or "xhslink.com" in url:
        return "xiaohongshu"
    if "twitter.com" in url or "x.com" in url:
        return "twitter"
    if "zhihu.com" in url:
        return "zhihu"
    if "weixin.qq.com" in url:
        return "weixin"
    if stored_source == "asr":
        return "local"
    return stored_source or "unknown"


def save_analysis(payload: dict[str, Any]):
    video = payload["video"]
    transcript = payload["transcript"]
    summary = payload["summary"]
    archive = payload.get("archive")
    
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (
                id, title, owner, description, pic, duration, source_url, embed_url, source,
                platform, media_url, images_json, plain_text, timestamped_text, lines_json,
                summary, archive_json, blocks_json, content_type
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title,
                owner=excluded.owner,
                description=excluded.description,
                pic=excluded.pic,
                duration=excluded.duration,
                source_url=excluded.source_url,
                embed_url=excluded.embed_url,
                source=excluded.source,
                platform=excluded.platform,
                media_url=excluded.media_url,
                images_json=excluded.images_json,
                plain_text=excluded.plain_text,
                timestamped_text=excluded.timestamped_text,
                lines_json=excluded.lines_json,
                summary=excluded.summary,
                archive_json=COALESCE(excluded.archive_json, analyses.archive_json),
                blocks_json=excluded.blocks_json,
                content_type=excluded.content_type,
                created_at=CURRENT_TIMESTAMP
        """, (
            video.get("id") or video.get("bvid"),
            video["title"],
            video["owner"],
            video["description"],
            video.get("pic"),
            video.get("duration"),
            video["source_url"],
            video["embed_url"],
            video["source"],
            video.get("platform"),
            video.get("media_url"),
            json.dumps(video.get("images") or [], ensure_ascii=False),
            transcript["plain_text"],
            transcript["timestamped_text"],
            json.dumps(transcript["lines"], ensure_ascii=False),
            json.dumps(summary, ensure_ascii=False),
            json.dumps(archive, ensure_ascii=False) if archive else None,
            json.dumps(transcript.get("blocks"), ensure_ascii=False) if transcript.get("blocks") else None,
            video.get("content_type")
        ))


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
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM analyses WHERE id = ?", (id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="未找到该分析记录")
            
        lines_data = json.loads(row["lines_json"])
        # 还原 SubtitleLine 对象
        lines = [SubtitleLine(**l) for l in lines_data]
        
        info = ContentInfo(
            title=row["title"],
            owner=row["owner"],
            description=row["description"],
            pic=row["pic"],
            duration=row["duration"],
            external_id=row["id"]
        )
        
        # 重新生成摘要和章节
        config = AnalyzeRequest(url=row["source_url"], api_key=api_key, model=model, temperature=temperature)
        
        if config.api_key.strip():
            plain_text = transcript_lines_to_text(lines)
            summary = summarize_with_llm(info, plain_text, config)
            mode = "llm"
        else:
            summary = summarize_locally(info, lines)
            mode = "local"
            
        # 更新数据库
        conn.execute(
            "UPDATE analyses SET summary = ? WHERE id = ?",
            (json.dumps({**summary, "mode": mode}, ensure_ascii=False), id)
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
            
            lines = run_asr_logic()
            yield f"data: {json.dumps({'step': 2, 'msg': f'获取到 {len(lines)} 条文本内容'})}\n\n"

            # 总结
            yield f"data: {json.dumps({'step': 3, 'msg': '正在生成结构化总结...'})}\n\n"
            plain_text = transcript_lines_to_text(lines)
            timestamped_text = transcript_lines_to_timestamped_text(lines)
            
            # 估算时长
            duration = max([l.end for l in lines]) if lines else 0
            info.duration = int(duration)
            
            if config.use_llm and config.api_key.strip():
                summary = summarize_with_llm(info, plain_text, config)
                mode = "llm"
            else:
                summary = summarize_locally(info, lines)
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
            save_analysis(payload)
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
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row

        # Build query
        query = """
            SELECT id, title, owner, description, pic, duration, source_url, embed_url,
                   source, platform, media_url, images_json, summary, content_type, created_at
            FROM analyses
        """
        conditions = []
        params = []

        if q:
            # 扩展搜索范围：标题、作者、描述、正文 (避免搜索包含 JSON 键的 summary 列以防误匹配)
            conditions.append("(title LIKE ? OR owner LIKE ? OR description LIKE ? OR plain_text LIKE ?)")
            like_q = f"%{q}%"
            params.extend([like_q, like_q, like_q, like_q])

        if source:
            if source.lower() == "bilibili":
                conditions.append("(platform = 'bilibili' OR source_url LIKE '%bilibili.com%' OR source_url LIKE '%b23.tv%')")
            elif source.lower() == "douyin":
                conditions.append("(platform = 'douyin' OR source_url LIKE '%douyin.com%')")
            elif source.lower() == "xiaohongshu":
                conditions.append("(platform = 'xiaohongshu' OR source_url LIKE '%xiaohongshu.com%' OR source_url LIKE '%xhslink.com%')")
            elif source.lower() == "twitter":
                conditions.append("(platform = 'twitter' OR source_url LIKE '%twitter.com%' OR source_url LIKE '%x.com%')")
            elif source.lower() == "zhihu":
                conditions.append("(platform = 'zhihu' OR source_url LIKE '%zhihu.com%')")
            elif source.lower() == "weixin":
                conditions.append("(platform = 'weixin' OR source_url LIKE '%weixin.qq.com%')")
            elif source.lower() == "asr":
                conditions.append("source = 'asr'")
            else:
                conditions.append("(platform = ? OR source = ?)")
                params.append(source)
                params.append(source)

        if date_range:
            if date_range == "today":
                conditions.append("created_at >= date('now')")
            elif date_range == "3days":
                conditions.append("created_at >= date('now', '-3 days')")
            elif date_range == "7days":
                conditions.append("created_at >= date('now', '-7 days')")
            elif date_range == "30days":
                conditions.append("created_at >= date('now', '-30 days')")

        if conditions:
            query += " WHERE " + " AND ".join(conditions)

        # Get total count
        count_query = f"SELECT COUNT(*) FROM ({query})"
        total = conn.execute(count_query, params).fetchone()[0]

        # Add ordering and pagination
        query += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = conn.execute(query, params).fetchall()

        results = []
        for r in rows:
            summary_data = {}
            try:
                if r["summary"]:
                    summary_data = json.loads(r["summary"])
            except Exception:
                pass
            images_data = []
            try:
                if r["images_json"]:
                    images_data = json.loads(r["images_json"])
            except Exception:
                pass
            platform = r["platform"] or infer_platform(r["source_url"], r["source"])

            results.append({
                "id": r["id"],
                "title": r["title"],
                "owner": r["owner"],
                "description": r["description"],
                "pic": r["pic"],
                "duration": r["duration"],
                "source_url": r["source_url"],
                "embed_url": r["embed_url"],
                "source": r["source"],
                "platform": platform,
                "media_url": r["media_url"],
                "images": images_data,
                "content_type": r["content_type"] or "video",
                "created_at": r["created_at"],
                "keywords": summary_data.get("keywords") or [],
            })

        return {"total": total, "items": results}


@app.delete("/api/analyses")
async def delete_analyses(request: DeleteRequest) -> dict[str, Any]:
    if not request.ids:
        return {"status": "ok", "deleted": 0}
    
    total_deleted = 0
    chunk_size = 500
    with sqlite3.connect(DB_PATH) as conn:
        for i in range(0, len(request.ids), chunk_size):
            chunk = request.ids[i : i + chunk_size]
            placeholders = ",".join(["?"] * len(chunk))
            
            # 删除物理文件
            for entry_id in chunk:
                # 安全清理 ID
                safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(entry_id))
                path = ARCHIVE_DIR / safe_id
                if path.exists() and path.is_dir():
                    try:
                        shutil.rmtree(path)
                    except Exception as e:
                        print(f"Failed to delete archive {path}: {e}")

            cursor = conn.execute(f"DELETE FROM analyses WHERE id IN ({placeholders})", chunk)
            total_deleted += cursor.rowcount
            
    return {"status": "ok", "deleted": total_deleted}


@app.delete("/api/analyses/all/clear")
async def clear_all_analyses() -> dict[str, Any]:
    # 删除所有归档文件
    if ARCHIVE_DIR.exists():
        for item in ARCHIVE_DIR.iterdir():
            if item.is_dir():
                try:
                    shutil.rmtree(item)
                except Exception as e:
                    print(f"Failed to clear archive {item}: {e}")

    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.execute("DELETE FROM analyses")
        return {"status": "ok", "deleted": cursor.rowcount}


def load_analysis_detail(id: str) -> dict[str, Any]:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM analyses WHERE id = ?", (id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="未找到该分析记录")

        summary_data = {}
        try:
            if row["summary"]:
                summary_data = json.loads(row["summary"])
        except Exception:
            pass

        lines_data = []
        try:
            if row["lines_json"]:
                lines_data = json.loads(row["lines_json"])
        except Exception:
            pass

        archive_data = None
        try:
            if row["archive_json"]:
                archive_data = json.loads(row["archive_json"])
        except Exception:
            pass

        blocks_data = []
        try:
            if row["blocks_json"]:
                blocks_data = json.loads(row["blocks_json"])
        except Exception:
            pass

        images_data = []
        try:
            if row["images_json"]:
                images_data = json.loads(row["images_json"])
        except Exception:
            pass
        block_images = [b["src"] for b in blocks_data if b.get("type") == "image" and b.get("src")]
        images_data = list(dict.fromkeys([*(images_data or []), *block_images]))
        platform = row["platform"] or infer_platform(row["source_url"], row["source"])

        return {
            "video": {
                "id": row["id"],
                "title": row["title"],
                "bvid": row["id"],
                "aid": None,
                "cid": 0,
                "owner": row["owner"],
                "description": row["description"],
                "pic": row["pic"],
                "duration": row["duration"],
                "source_url": row["source_url"],
                "embed_url": row["embed_url"],
                "source": row["source"],
                "platform": platform,
                "media_url": row["media_url"],
                "content_type": row["content_type"],
                "images": images_data,
            },
            "transcript": {
                "plain_text": row["plain_text"],
                "timestamped_text": row["timestamped_text"],
                "lines": lines_data,
                "line_count": len(row["plain_text"].splitlines()) if row["plain_text"] else 0,
                "blocks": blocks_data,
            },
            "summary": summary_data,
            "archive": archive_data,
        }


@app.get("/api/analyses/{id}")
async def get_analysis_detail(id: str) -> dict[str, Any]:
    return load_analysis_detail(id)


@app.delete("/api/analyses/{id}")
async def delete_analysis(id: str) -> dict[str, str]:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.execute("DELETE FROM analyses WHERE id = ?", (id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="未找到该分析记录")
        return {"status": "ok"}


@app.get("/api/analyses/{id}/export/markdown")
async def export_markdown(id: str):
    data = load_analysis_detail(id)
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
    data = load_analysis_detail(id)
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


app.mount("/static/archives", StaticFiles(directory=ARCHIVE_DIR), name="archives")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
