from __future__ import annotations

import html as html_lib
import json
import os
import re
import sqlite3
import tempfile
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

from fastapi import FastAPI, HTTPException, BackgroundTasks, Request
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from platforms.base import ContentInfo
from core import (
    VideoSummaryError,
    summarize,
    transcript_lines_to_text,
    transcript_lines_to_timestamped_text,
    transcribe_video_url,
    archive_content,
)
from platforms import resolve_content


app = FastAPI(title="Video Summarizer")
PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_DIR / "static"
PROJECT_ROOT = PACKAGE_DIR.parent
ARCHIVE_DIR = STATIC_DIR / "archives"
DB_PATH = Path(os.environ.get("VIDSIGHT_DB_PATH", "library.db"))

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
    max_tokens: int = 1800
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS
    chunk_chars: int = DEFAULT_CHUNK_CHARS
    asr_model: str = DEFAULT_ASR_MODEL
    asr_language: str = DEFAULT_ASR_LANGUAGE
    work_dir: str = ""
    keep_files: bool = False
    allow_asr: bool = True
    allow_archive: bool = False
    custom_prompt: str = ""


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
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("no json object found")
    return json.loads(cleaned[start : end + 1])


def openai_chat_completion(
    api_base: str,
    api_key: str,
    model: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
) -> str:
    base = normalize_api_base(api_base)
    url = f"{base}/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            body = response.read().decode(response.headers.get_content_charset() or "utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(exc.headers.get_content_charset() or "utf-8", errors="replace")
        raise VideoSummaryError(f"LLM 请求失败: HTTP {exc.code} {detail}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"LLM 请求失败: {exc.reason}") from exc

    data = json.loads(body)
    choices = data.get("choices") or []
    if not choices:
        raise VideoSummaryError("LLM 返回为空。")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise VideoSummaryError("LLM 返回内容为空。")
    return content.strip()


def chunk_text(text: str, chunk_chars: int) -> list[str]:
    if len(text) <= chunk_chars:
        return [text]
    sentences = re.split(r"(?<=[。！？!?；;])\s*|\n+", text)
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if current and current_len + len(sentence) > chunk_chars:
            chunks.append("".join(current).strip())
            current = [sentence]
            current_len = len(sentence)
        else:
            current.append(sentence)
            current_len += len(sentence)
    if current:
        chunks.append("".join(current).strip())
    return chunks or [text]


def llm_json_summary(
    api_base: str,
    api_key: str,
    model: str,
    title: str,
    transcript: str,
    temperature: float,
    max_tokens: int,
    custom_prompt: str = "",
) -> dict[str, Any]:
    system_prompt = (
        "你是一个严谨的中文视频总结助手。"
        "只输出严格 JSON，不要输出 Markdown、代码块或额外解释。"
    )
    
    additional_req = f"\n用户附加要求：\n{custom_prompt}\n" if custom_prompt.strip() else ""
    
    user_prompt = f"""
视频标题：{title}

请基于下面的完整转写，输出 JSON，要求：
1. `title`：给这个视频起一个更贴切的标题。
2. `overview`：用 2-4 段话概括视频核心内容，尽量覆盖主线、细节、结论和争议点。
3. `key_points`：5-10 条关键要点，使用简短完整句。
4. `chapter_outline`：3-8 个章节，每个章节包含 `title` 和 `summary`。
5. `keywords`：5-12 个关键词。
6. `action_items`：如果有可执行建议或结论，列出来；否则返回空数组。{additional_req}

转写内容：
{transcript}
"""
    content = openai_chat_completion(
        api_base=api_base,
        api_key=api_key,
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    try:
        payload = extract_json_object(content)
    except Exception:
        payload = {
            "title": title,
            "overview": content,
            "key_points": [],
            "chapter_outline": [],
            "keywords": [],
            "action_items": [],
            "raw": content,
        }
    return payload


def summarize_with_llm(
    info: ContentInfo,
    transcript_text: str,
    config: AnalyzeRequest,
) -> dict[str, Any]:
    chunks = chunk_text(transcript_text, config.chunk_chars)
    if len(chunks) == 1 and len(transcript_text) <= config.max_input_chars:
        return llm_json_summary(
            api_base=config.api_base,
            api_key=config.api_key,
            model=config.model,
            title=info.title,
            transcript=transcript_text,
            temperature=config.temperature,
            max_tokens=config.max_tokens,
            custom_prompt=config.custom_prompt,
        )

    chunk_summaries: list[dict[str, Any]] = []
    for idx, chunk in enumerate(chunks, start=1):
        chunk_summaries.append(
            llm_json_summary(
                api_base=config.api_base,
                api_key=config.api_key,
                model=config.model,
                title=f"{info.title} - 第 {idx} 段",
                transcript=chunk,
                temperature=config.temperature,
                max_tokens=max(900, config.max_tokens // 2),
                custom_prompt=config.custom_prompt,
            )
        )

    merged_input = json.dumps(chunk_summaries, ensure_ascii=False, indent=2)
    additional_req = f"\n用户附加要求：\n{config.custom_prompt}\n" if config.custom_prompt.strip() else ""
    merged_prompt = f"""
视频标题：{info.title}

下面是按段整理后的中间总结，请综合它们，输出最终 JSON：
{merged_input}

要求仍然与前面一致：
1. `title`
2. `overview`
3. `key_points`
4. `chapter_outline`
5. `keywords`
6. `action_items`{additional_req}
"""
    content = openai_chat_completion(
        api_base=config.api_base,
        api_key=config.api_key,
        model=config.model,
        messages=[
            {
                "role": "system",
                "content": "你是一个严谨的中文视频总结助手。只输出严格 JSON。",
            },
            {"role": "user", "content": merged_prompt},
        ],
        temperature=config.temperature,
        max_tokens=config.max_tokens,
    )
    try:
        return extract_json_object(content)
    except Exception:
        return {
            "title": info.title,
            "overview": content,
            "key_points": [],
            "chapter_outline": [],
            "keywords": [],
            "action_items": [],
            "raw": content,
        }


def summarize_locally(info: ContentInfo, lines: list[Any]) -> dict[str, Any]:
    local = summarize(lines, 8)
    return {
        "title": info.title,
        "overview": "未配置 LLM 或未提供 API Key，已使用本地抽取式摘要。",
        "key_points": local["bullets"],
        "chapter_outline": [
            {"title": timestamp, "summary": text} for timestamp, text in local["outline"]
        ],
        "keywords": local["keywords"],
        "action_items": [],
        "summary_text": "\n".join(f"- {bullet}" for bullet in local["bullets"]),
        "mode": "local",
    }


def archive_task(url: str, platform: str, external_id: str, images: list[Any] | None, entry_id: str):
    try:
        archive_data = archive_content(url, platform, external_id, images)
        if archive_data:
            with sqlite3.connect(DB_PATH) as conn:
                conn.execute(
                    "UPDATE analyses SET archive_json = ? WHERE id = ?",
                    (json.dumps(archive_data, ensure_ascii=False), entry_id)
                )
    except Exception as e:
        print(f"Background archiving failed: {e}")


def prepare_video_content(config: AnalyzeRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    content = resolve_content(config.url)
    info = content.info
    lines = content.transcript
    source = content.transcript_source
    # Use a unified ID for database and archiving
    entry_id = info.bvid or info.external_id or "local"

    if content.requires_asr:
        if not config.allow_asr:
            raise VideoSummaryError("该内容没有可直接读取的字幕/文本，且当前关闭了本地 ASR。")

        transcribe_url = content.media_url or content.source_url
        if config.work_dir.strip():
            work_dir = str(Path(config.work_dir).expanduser())
            Path(work_dir).mkdir(parents=True, exist_ok=True)
            lines = transcribe_video_url(
                transcribe_url,
                work_dir=work_dir,
                keep_files=config.keep_files,
                model=config.asr_model,
                language=config.asr_language,
            )
        else:
            with tempfile.TemporaryDirectory(prefix="video-summarizer-web-") as temp_dir:
                lines = transcribe_video_url(
                    transcribe_url,
                    work_dir=temp_dir,
                    keep_files=config.keep_files,
                    model=config.asr_model,
                    language=config.asr_language,
                )
        source = "asr"

    if not lines:
        raise VideoSummaryError("没有可用于总结的文本内容。")

    plain_text = transcript_lines_to_text(lines)
    timestamped_text = transcript_lines_to_timestamped_text(lines)

    if config.use_llm and config.api_key.strip():
        summary = summarize_with_llm(info, plain_text, config)
        mode = "llm"
    else:
        summary = summarize_locally(info, lines)
        mode = "local"

    if config.allow_archive:
        background_tasks.add_task(
            archive_task, 
            config.url, 
            content.platform, 
            entry_id, 
            content.images, 
            entry_id
        )

    return {
        "video": {
            **asdict(info),
            "id": entry_id,
            "author": info.author or info.owner,
            "platform": content.platform,
            "source_url": content.source_url,
            "embed_url": content.embed_url,
            "images": content.images or [],
            "source": source,
        },
        "transcript": {
            "plain_text": plain_text,
            "timestamped_text": timestamped_text,
            "line_count": len(lines),
            "lines": [asdict(l) if hasattr(l, "__dict__") else l for l in lines],
        },
        "summary": {**summary, "mode": mode},
    }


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
                plain_text TEXT,
                timestamped_text TEXT,
                lines_json TEXT,
                summary TEXT,
                archive_json TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # 尝试添加 archive_json 列（如果已存在则忽略）
        try:
            conn.execute("ALTER TABLE analyses ADD COLUMN archive_json TEXT")
        except sqlite3.OperationalError:
            pass


init_db()


def save_analysis(payload: dict[str, Any]):
    video = payload["video"]
    transcript = payload["transcript"]
    summary = payload["summary"]
    archive = payload.get("archive")
    
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            INSERT INTO analyses (
                id, title, owner, description, pic, duration, source_url, embed_url, source, 
                plain_text, timestamped_text, lines_json, summary, archive_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title,
                owner=excluded.owner,
                description=excluded.description,
                pic=excluded.pic,
                duration=excluded.duration,
                source_url=excluded.source_url,
                embed_url=excluded.embed_url,
                source=excluded.source,
                plain_text=excluded.plain_text,
                timestamped_text=excluded.timestamped_text,
                lines_json=excluded.lines_json,
                summary=excluded.summary,
                archive_json=COALESCE(excluded.archive_json, analyses.archive_json),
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
            transcript["plain_text"],
            transcript["timestamped_text"],
            json.dumps(transcript["lines"], ensure_ascii=False),
            json.dumps(summary, ensure_ascii=False),
            json.dumps(archive, ensure_ascii=False) if archive else None
        ))


@app.get("/", response_class=HTMLResponse)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/config")
def get_config() -> dict[str, str]:
    return {"env_api_key": os.getenv("DeepSeek-API_KEY", "")}


async def prepare_video_content_stream(config: AnalyzeRequest, background_tasks: BackgroundTasks):
    async def event_generator():
        try:
            # Step 1: Resolve info
            yield f"data: {json.dumps({'step': 0, 'msg': '正在拉取视频信息...'})}\n\n"
            content = await run_in_threadpool(resolve_content, config.url)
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
                
                # ASR 耗时较长，必须在线程池运行
                async def run_asr():
                    with tempfile.TemporaryDirectory(prefix="vidsight-asr-") as temp_dir:
                        return transcribe_video_url(
                            transcribe_url,
                            work_dir=temp_dir,
                            keep_files=config.keep_files,
                            model=config.asr_model,
                            language=config.asr_language,
                        )
                lines = await run_in_threadpool(run_asr)
                source = "asr"
            yield f"data: {json.dumps({'step': 2, 'msg': f'获取到 {len(lines)} 条文本内容'})}\n\n"

            # Step 3: Summarize
            yield f"data: {json.dumps({'step': 3, 'msg': '正在生成结构化总结...'})}\n\n"
            plain_text = transcript_lines_to_text(lines)
            timestamped_text = transcript_lines_to_timestamped_text(lines)
            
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
                    "images": content.images or [],
                    "source": source,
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
            
            if config.allow_archive:
                background_tasks.add_task(archive_task, config.url, content.platform, entry_id, content.images, entry_id)

            yield f"data: {json.dumps({'done': True, 'payload': payload})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.post("/api/analyze")
async def analyze(request: AnalyzeRequest, background_tasks: BackgroundTasks):
    return await prepare_video_content_stream(request, background_tasks)


@app.get("/api/analyses")
def get_analyses(q: str = "", source: str = "", date_range: str = "", limit: int = 24, offset: int = 0) -> dict[str, Any]:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        
        # Build query
        query = "SELECT id, title, owner, description, pic, duration, source_url, embed_url, source, summary, created_at FROM analyses"
        conditions = []
        params = []
        
        if q:
            conditions.append("(title LIKE ? OR owner LIKE ? OR description LIKE ?)")
            like_q = f"%{q}%"
            params.extend([like_q, like_q, like_q])
            
        if source:
            if source.lower() == "bilibili":
                conditions.append("(source_url LIKE '%bilibili.com%' OR source_url LIKE '%b23.tv%')")
            elif source.lower() == "douyin":
                conditions.append("source_url LIKE '%douyin.com%'")
            elif source.lower() == "asr":
                conditions.append("source = 'asr'")
            else:
                conditions.append("source = ?")
                params.append(source)
                
        if date_range == "30days":
            conditions.append("created_at >= datetime('now', '-30 days')")
            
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
                "created_at": r["created_at"],
                "keywords": summary_data.get("keywords") or [],
            })
            
        return {"total": total, "items": results}


@app.get("/api/analyses/{id}")
def get_analysis_detail(id: str) -> dict[str, Any]:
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

        return {
            "video": {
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
            },
            "transcript": {
                "plain_text": row["plain_text"],
                "timestamped_text": row["timestamped_text"],
                "lines": lines_data,
                "line_count": len(row["plain_text"].splitlines()) if row["plain_text"] else 0,
            },
            "summary": summary_data,
            "archive": archive_data,
        }


@app.delete("/api/analyses/{id}")
def delete_analysis(id: str) -> dict[str, str]:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.execute("DELETE FROM analyses WHERE id = ?", (id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="未找到该分析记录")
        return {"status": "ok", "message": "删除成功"}


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
