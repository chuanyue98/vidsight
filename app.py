from __future__ import annotations

import html as html_lib
import json
import os
import re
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

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from summarize_video import (
    MissingSubtitleError,
    VideoInfo,
    VideoSummaryError,
    canonical_bilibili_url,
    get_bilibili_info,
    get_douyin_info,
    is_douyin_url,
    load_bilibili_subtitles,
    normalize_url,
    parse_bilibili_url,
    summarize,
    transcript_lines_to_text,
    transcript_lines_to_timestamped_text,
    transcribe_video_url,
    video_embed_url,
)


app = FastAPI(title="Video Summarizer")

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
    info: VideoInfo,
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


def summarize_locally(info: VideoInfo, lines: list[Any]) -> dict[str, Any]:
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


def prepare_video_content(config: AnalyzeRequest) -> dict[str, Any]:
    url = normalize_url(config.url)
    
    if is_douyin_url(url):
        info, play_url = get_douyin_info(url)
        source_url = url  # Keep original URL as source_url
        transcribe_url = play_url # Use play_url for transcription
        
        # Douyin doesn't have public subtitles
        if not config.allow_asr:
            raise VideoSummaryError("抖音视频没有公开字幕，且当前关闭了本地 ASR。")
        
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
    else:
        video_id, requested_page = parse_bilibili_url(url)
        info = get_bilibili_info(video_id, requested_page)
        source_url = canonical_bilibili_url(video_id, requested_page)
        transcribe_url = source_url

        try:
            lines = load_bilibili_subtitles(info)
            source = "subtitle"
        except MissingSubtitleError:
            if not config.allow_asr:
                raise VideoSummaryError("该视频没有公开字幕，且当前关闭了本地 ASR。")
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

    plain_text = transcript_lines_to_text(lines)
    timestamped_text = transcript_lines_to_timestamped_text(lines)

    if config.use_llm and config.api_key.strip():
        summary = summarize_with_llm(info, plain_text, config)
        mode = "llm"
    else:
        summary = summarize_locally(info, lines)
        mode = "local"

    return {
        "video": {
            **asdict(info),
            "source_url": source_url,
            "embed_url": video_embed_url(info),
            "source": source,
        },
        "transcript": {
            "plain_text": plain_text,
            "timestamped_text": timestamped_text,
            "line_count": len(lines),
        },
        "summary": {**summary, "mode": mode},
    }


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    # 尝试从环境变量获取 API Key，作为前端的默认值
    env_api_key = os.getenv("DeepSeek-API_KEY", "")
    return f"""
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Vidsight</title>
  <style>
    :root {{
      --bg: #f6f1e8;
      --panel: rgba(255, 255, 255, 0.8);
      --panel-strong: #ffffff;
      --text: #1d242c;
      --muted: #5f6b77;
      --accent: #176b87;
      --accent-2: #e68a00;
      --border: rgba(29, 36, 44, 0.12);
      --shadow: 0 16px 40px rgba(24, 36, 44, 0.10);
      --radius: 20px;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: Inter, "PingFang SC", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif;
      color: var(--text);
      background:
        radial-gradient(circle at top left, rgba(23, 107, 135, 0.20), transparent 34%),
        radial-gradient(circle at top right, rgba(230, 138, 0, 0.16), transparent 30%),
        linear-gradient(180deg, #faf7f1 0%, var(--bg) 100%);
      min-height: 100vh;
    }}
    a {{ color: var(--accent); }}
    .wrap {{
      width: min(1400px, calc(100vw - 32px));
      margin: 0 auto;
      padding: 24px 0 40px;
    }}
    .hero {{
      padding: 24px 0 18px;
      display: grid;
      gap: 14px;
    }}
    .eyebrow {{
      text-transform: uppercase;
      letter-spacing: .16em;
      color: var(--accent);
      font-size: 12px;
      font-weight: 700;
    }}
    h1 {{
      margin: 0;
      font-size: clamp(30px, 4vw, 54px);
      line-height: 1.02;
    }}
    .sub {{
      max-width: 780px;
      color: var(--muted);
      font-size: 15px;
      line-height: 1.7;
    }}
    .grid {{
      display: grid;
      grid-template-columns: 360px minmax(0, 1fr);
      gap: 18px;
      align-items: start;
    }}
    .card {{
      background: var(--panel);
      backdrop-filter: blur(12px);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      box-shadow: var(--shadow);
    }}
    .controls {{
      padding: 18px;
      position: sticky;
      top: 16px;
    }}
    .controls h2,
    .panel h2 {{
      margin: 0 0 14px;
      font-size: 18px;
    }}
    label {{
      display: block;
      font-size: 12px;
      font-weight: 700;
      color: var(--muted);
      margin: 14px 0 6px;
      text-transform: uppercase;
      letter-spacing: .08em;
    }}
    input[type="text"],
    input[type="password"],
    input[type="number"],
    textarea,
    select {{
      width: 100%;
      border: 1px solid rgba(29, 36, 44, 0.12);
      border-radius: 14px;
      background: rgba(255, 255, 255, 0.9);
      color: var(--text);
      padding: 12px 14px;
      font-size: 14px;
      outline: none;
    }}
    textarea {{ min-height: 110px; resize: vertical; }}
    input:focus, textarea:focus, select:focus {{
      border-color: rgba(23, 107, 135, 0.5);
      box-shadow: 0 0 0 4px rgba(23, 107, 135, 0.12);
    }}
    .row {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
    }}
    .check {{
      display: flex;
      align-items: center;
      gap: 10px;
      margin-top: 14px;
      color: var(--text);
      font-size: 14px;
      text-transform: none;
      letter-spacing: 0;
    }}
    .check input {{ width: 16px; height: 16px; }}
    .actions {{
      display: flex;
      gap: 10px;
      margin-top: 16px;
      flex-wrap: wrap;
    }}
    button {{
      appearance: none;
      border: 0;
      border-radius: 999px;
      padding: 12px 18px;
      font-size: 14px;
      font-weight: 700;
      cursor: pointer;
    }}
    .primary {{
      background: linear-gradient(135deg, var(--accent), #0f5a73);
      color: white;
    }}
    .primary:disabled {{
      opacity: 0.6;
      cursor: not-allowed;
    }}
    .ghost {{
      background: rgba(255, 255, 255, 0.8);
      color: var(--text);
      border: 1px solid var(--border);
    }}
    .stack {{
      display: grid;
      gap: 18px;
    }}
    .panel {{
      padding: 18px;
    }}
    .video-frame {{
      aspect-ratio: 16 / 9;
      width: 100%;
      border: 0;
      border-radius: 16px;
      overflow: hidden;
      background: #000;
    }}
    .meta {{
      display: grid;
      gap: 10px;
      margin-top: 14px;
      color: var(--muted);
      font-size: 14px;
    }}
    .summary-box {{
      display: grid;
      gap: 12px;
    }}
    .summary-title {{
      margin: 0;
      font-size: 24px;
      line-height: 1.2;
    }}
    .pill {{
      display: inline-flex;
      align-items: center;
      padding: 6px 10px;
      border-radius: 999px;
      background: rgba(23, 107, 135, 0.10);
      color: var(--accent);
      font-size: 12px;
      font-weight: 700;
      width: fit-content;
    }}
    .two-col {{
      display: grid;
      grid-template-columns: 1fr 300px;
      gap: 18px;
    }}
    .transcript {{
      white-space: pre-wrap;
      line-height: 1.8;
      font-size: 15px;
    }}
    .empty {{
      padding: 40px;
      text-align: center;
      color: var(--muted);
      font-style: italic;
      border: 2px dashed var(--border);
      border-radius: 16px;
    }}
    .status {{
      margin-top: 12px;
      font-size: 13px;
      font-weight: 600;
    }}
    .status.error {{ color: #9c2f2f; }}
    .status.good {{ color: #146c43; }}
    .section-title {{
      font-size: 16px;
      font-weight: 700;
      margin: 16px 0 8px;
      color: var(--accent);
    }}
    .list {{
      margin: 0;
      padding-left: 20px;
      line-height: 1.8;
    }}
    .chapters {{
      display: grid;
      gap: 12px;
    }}
    .chapter {{
      padding: 12px;
      background: rgba(255,255,255,0.5);
      border-radius: 12px;
      border: 1px solid var(--border);
    }}

    @media (max-width: 1000px) {{
      .grid {{ grid-template-columns: 1fr; }}
      .two-col {{ grid-template-columns: 1fr; }}
      .controls {{ position: static; }}
      .wrap {{ width: min(100vw - 20px, 1400px); }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hero">
      <div class="eyebrow">Vidsight</div>
      <h1>网页直接播放原视频，提取原文，并用可配置 LLM 做全文总结</h1>
      <div class="sub">
        输入 B 站链接后，页面会先尝试公开视频字幕；没有字幕时可用本地 `yt-dlp + faster-whisper` 转写。
        右侧的 LLM 配置支持 DeepSeek 这类 OpenAI 兼容接口，API Key 只保存在浏览器本地。
      </div>
    </div>

    <div class="grid">
      <div class="card controls">
        <h2>分析设置</h2>
        <label for="url">视频链接</label>
        <input id="url" type="text" placeholder="https://www.bilibili.com/video/BV..." />

        <label for="api_base">LLM API Base</label>
        <input id="api_base" type="text" value="https://api.deepseek.com/v1" />

        <label for="api_key">LLM API Key</label>
        <input id="api_key" type="password" placeholder="只存浏览器本地" value="{env_api_key}" />

        <label for="custom_prompt">自定义提示词 (可选)</label>
        <textarea id="custom_prompt" placeholder="例如：请重点提取视频中的食谱配料表，或者提取主讲人提到的书单。"></textarea>

        <div class="row">
          <div>
            <label for="model">Model</label>
            <input id="model" type="text" value="deepseek-chat" />
          </div>
          <div>
            <label for="temperature">Temperature</label>
            <input id="temperature" type="number" step="0.1" min="0" max="2" value="0.2" />
          </div>
        </div>

        <div class="row">
          <div>
            <label for="max_tokens">Max Tokens</label>
            <input id="max_tokens" type="number" min="128" value="1800" />
          </div>
          <div>
            <label for="chunk_chars">Chunk Size</label>
            <input id="chunk_chars" type="number" min="2000" value="7000" />
          </div>
        </div>

        <div class="row">
          <div>
            <label for="asr_model">ASR Model</label>
            <select id="asr_model">
              <option value="tiny">tiny</option>
              <option value="base" selected>base</option>
              <option value="small">small</option>
              <option value="medium">medium</option>
            </select>
          </div>
          <div>
            <label for="asr_language">ASR Language</label>
            <input id="asr_language" type="text" value="Chinese" />
          </div>
        </div>

        <label for="work_dir">下载目录（可选）</label>
        <input id="work_dir" type="text" placeholder="/path/to/cache" />

        <label for="max_input_chars">LLM 直传上限</label>
        <input id="max_input_chars" type="number" min="5000" value="20000" />

        <label class="check"><input id="use_llm" type="checkbox" checked /> 使用 LLM 总结</label>
        <label class="check"><input id="allow_asr" type="checkbox" checked /> 无字幕时自动本地转写</label>
        <label class="check"><input id="keep_files" type="checkbox" /> 保留临时音频/转写文件</label>

        <div class="actions">
          <button id="analyze" class="primary">开始分析</button>
          <button id="clear" class="ghost">清空结果</button>
        </div>
        <div id="status" class="status"></div>
      </div>

      <div class="stack">
        <div class="card panel">
          <h2>视频播放</h2>
          <iframe id="player" class="video-frame" title="Bilibili Player" src="about:blank" allowfullscreen></iframe>
          <div class="meta" id="video_meta">
            <div class="empty">输入链接并点击“开始分析”。</div>
          </div>
        </div>

        <div class="two-col">
          <div class="card panel">
            <div class="pill" id="summary_mode">Summary</div>
            <h2 class="summary-title" id="summary_title">等待分析</h2>
            <div class="summary-box" id="summary_box">
              <div class="empty">这里会显示 LLM 全文总结或本地摘要。</div>
            </div>
          </div>

          <div class="card panel">
            <h2>关键词</h2>
            <div id="keywords" class="empty">暂无数据</div>
          </div>
        </div>

        <div class="card panel">
          <h2>章节结构</h2>
          <div id="chapters" class="empty">暂无数据</div>
        </div>

        <div class="card panel">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px;">
            <h2 style="margin: 0;">原文</h2>
            <button class="ghost" style="padding: 6px 12px; font-size: 12px;" onclick="copyTranscript()">复制原文</button>
          </div>
          <div id="transcript" class="transcript empty">这里会显示完整转写文本。</div>
        </div>
      </div>
    </div>
  </div>

  <script>
    const $ = (id) => document.getElementById(id);
    const stateKeys = [
      "api_base", "api_key", "custom_prompt", "model", "temperature", "max_tokens", "chunk_chars",
      "asr_model", "asr_language", "work_dir", "max_input_chars",
      "use_llm", "allow_asr", "keep_files"
    ];

    function saveSettings() {{
      try {{
        for (const key of stateKeys) {{
          const el = $(key);
          if (!el) continue;
          localStorage.setItem(key, el.type === "checkbox" ? String(el.checked) : el.value);
        }}
      }} catch (e) {{
        console.warn("LocalStorage save failed:", e);
      }}
    }}

    function loadSettings() {{
      try {{
        for (const key of stateKeys) {{
          const el = $(key);
          if (!el) continue;
          const value = localStorage.getItem(key);
          if (value === null) continue;
          if (el.type === "checkbox") {{
            el.checked = value === "true";
          }} else {{
            if (key === "api_key" && !value) continue;
            el.value = value;
          }}
        }}
      }} catch (e) {{
        console.warn("LocalStorage load failed:", e);
      }}
    }}

    function escapeHtml(text) {{
      return String(text)
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#39;");
    }}

    function renderSummary(summary) {{
      $("summary_mode").textContent = summary.mode === "llm" ? "LLM Summary" : "Local Summary";
      $("summary_title").textContent = summary.title || "未命名视频";
      const box = $("summary_box");
      const overview = summary.overview ? summary.overview.split(/\\n+/).filter(Boolean) : [];
      const bullets = summary.key_points || [];
      box.innerHTML = "";
      for (const paragraph of overview) {{
        const p = document.createElement("p");
        p.textContent = paragraph;
        p.style.margin = "0";
        p.style.lineHeight = "1.75";
        box.appendChild(p);
      }}
      if (bullets.length) {{
        const title = document.createElement("div");
        title.className = "section-title";
        title.textContent = "关键点";
        box.appendChild(title);
        const ul = document.createElement("ul");
        ul.className = "list";
        for (const item of bullets) {{
          const li = document.createElement("li");
          li.textContent = item;
          ul.appendChild(li);
        }}
        box.appendChild(ul);
      }}
      if (!overview.length && !bullets.length && summary.summary_text) {{
        const pre = document.createElement("pre");
        pre.style.whiteSpace = "pre-wrap";
        pre.style.margin = "0";
        pre.textContent = summary.summary_text;
        box.appendChild(pre);
      }}
    }}

    function renderKeywords(keywords) {{
      const node = $("keywords");
      if (!keywords || !keywords.length) {{
        node.className = "empty";
        node.textContent = "暂无数据";
        return;
      }}
      node.className = "";
      node.innerHTML = keywords.map((item) => `<span class="pill" style="margin:0 8px 8px 0;">${{escapeHtml(item)}}</span>`).join("");
    }}

    function renderChapters(chapters) {{
      const node = $("chapters");
      node.innerHTML = "";
      if (!chapters || !chapters.length) {{
        node.className = "empty";
        node.textContent = "暂无数据";
        return;
      }}
      node.className = "chapters";
      for (const chapter of chapters) {{
        const div = document.createElement("div");
        div.className = "chapter";
        const title = document.createElement("b");
        title.textContent = chapter.title || "章节";
        const summary = document.createElement("div");
        summary.textContent = chapter.summary || "";
        div.appendChild(title);
        div.appendChild(summary);
        node.appendChild(div);
      }}
    }}

    function renderTranscript(text) {{
      const node = $("transcript");
      node.className = "transcript";
      node.textContent = text || "暂无原文。";
    }}

    function renderMeta(video, transcript) {{
      const meta = $("video_meta");
      meta.innerHTML = "";
      const items = [
        ["标题", video.title],
        ["UP 主", video.owner],
        ["分 P", video.page_title || video.page_no],
        ["来源", video.source],
        ["字幕/转写行数", transcript.line_count],
      ];
      for (const [k, v] of items) {{
        const line = document.createElement("div");
        line.innerHTML = `<strong>${{escapeHtml(String(k))}}：</strong>${{escapeHtml(String(v ?? ""))}}`;
        meta.appendChild(line);
      }}
      const link = document.createElement("div");
      link.innerHTML = `<strong>原视频链接：</strong><a href="${{escapeHtml(video.source_url)}}" target="_blank" rel="noreferrer">打开原页面</a>`;
      meta.appendChild(link);
      $("player").src = video.embed_url;
    }}

    function setStatus(text, kind = "") {{
      const node = $("status");
      if (!node) return;
      node.className = `status ${{kind}}`.trim();
      node.textContent = text;
    }}

    async function analyze() {{
      saveSettings();
      const payload = {{
        url: $("url").value.trim(),
        api_base: $("api_base").value.trim(),
        api_key: $("api_key").value,
        model: $("model").value.trim(),
        temperature: parseFloat($("temperature").value || "0.2"),
        max_tokens: parseInt($("max_tokens").value || "1800", 10),
        max_input_chars: parseInt($("max_input_chars").value || "20000", 10),
        chunk_chars: parseInt($("chunk_chars").value || "7000", 10),
        asr_model: $("asr_model").value,
        asr_language: $("asr_language").value.trim(),
        work_dir: $("work_dir").value.trim(),
        use_llm: $("use_llm").checked,
        allow_asr: $("allow_asr").checked,
        keep_files: $("keep_files").checked,
      }};

      if (!payload.url) {{
        setStatus("请先输入视频链接。", "error");
        return;
      }}

      setStatus("正在分析，请稍候...", "");
      $("analyze").disabled = true;
      try {{
        const response = await fetch("/api/analyze", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify(payload),
        }});
        const data = await response.json();
        if (!response.ok) {{
          throw new Error(data.detail || "分析失败");
        }}
        renderMeta(data.video, data.transcript);
        renderSummary(data.summary);
        renderKeywords(data.summary.keywords || []);
        renderChapters(data.summary.chapter_outline || []);
        renderTranscript(data.transcript.timestamped_text || data.transcript.plain_text || "");
        setStatus(
          data.summary.mode === "llm"
            ? "分析完成，已使用 LLM 总结。"
            : "分析完成，当前使用本地摘要。",
          "good"
        );
        localStorage.setItem("last_url", payload.url);
      }} catch (error) {{
        setStatus(error.message || String(error), "error");
      }} finally {{
        $("analyze").disabled = false;
      }}
    }}

    $("analyze").addEventListener("click", analyze);
    $("clear").addEventListener("click", () => {{
      $("summary_mode").textContent = "Summary";
      $("summary_title").textContent = "等待分析";
      $("summary_box").innerHTML = '<div class="empty">这里会显示 LLM 全文总结或本地摘要。</div>';
      $("keywords").className = "empty";
      $("keywords").textContent = "暂无数据";
      $("chapters").className = "empty";
      $("chapters").textContent = "暂无数据";
      $("transcript").className = "transcript empty";
      $("transcript").textContent = "这里会显示完整转写文本。";
      $("video_meta").innerHTML = '<div class="empty">输入链接并点击“开始分析”。</div>';
      $("player").src = "about:blank";
      setStatus("");
    }});

    for (const key of stateKeys) {{
      const el = $(key);
      if (el) {{
        el.addEventListener("change", saveSettings);
        el.addEventListener("input", saveSettings);
      }}
    }}

    loadSettings();
    const lastUrl = localStorage.getItem("last_url");
    if (lastUrl) $("url").value = lastUrl;
  </script>
</body>
</html>
    """
@app.post("/api/analyze")
def analyze(request: AnalyzeRequest) -> JSONResponse:
    try:
        payload = prepare_video_content(request)
    except VideoSummaryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return JSONResponse(payload)
xc))
    return JSONResponse(payload)
 as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return JSONResponse(payload)
xc))
    return JSONResponse(payload)
