from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any

from core import VideoSummaryError, build_document_outline, summarize
from platforms.base import ContentInfo
from web.schemas import AnalyzeRequest, DEFAULT_API_BASE


DOCUMENT_TYPES = {"article", "answer", "note", "post"}

# Matches the [mm:ss] / [h:mm:ss] marks that transcript_lines_to_prompt_text
# prefixes onto timed transcript lines.
TIMESTAMP_MARK_RE = re.compile(r"\[\d{1,3}:\d{2}(?::\d{2})?\]")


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
    return json.loads(_repair_truncated_json(cleaned[start:]))


def _repair_truncated_json(fragment: str) -> str:
    """Best-effort close of a truncated JSON object."""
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
        if escaped:
            out.append("\\")
        out.append('"')
    repaired = "".join(out)
    repaired = re.sub(r",\s*$", "", repaired)
    repaired = re.sub(
        r'[,{]\s*"[^"]*"\s*:?\s*$',
        lambda m: m.group(0)[0] if m.group(0)[0] == "{" else "",
        repaired,
    )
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
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"模型接口请求失败: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"模型接口请求失败: {exc.reason}") from exc
    except TimeoutError as exc:
        raise VideoSummaryError("模型接口请求超时") from exc

    # A 200 response can still carry an error/usage-only body without choices;
    # surface it as a typed error instead of letting KeyError/IndexError escape.
    try:
        return res["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise VideoSummaryError("模型接口返回了无法解析的响应") from exc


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


def is_document(info: ContentInfo) -> bool:
    return (info.content_type or "video") in DOCUMENT_TYPES


def prompt_input_text(transcript_text: str, config: AnalyzeRequest) -> str:
    chunks = chunk_text(transcript_text, max(1, config.chunk_chars))
    return "\n\n".join(chunks)[: config.max_input_chars]


def summarize_with_llm(
    info: ContentInfo,
    transcript_text: str,
    config: AnalyzeRequest,
) -> dict[str, Any]:
    full_transcript = prompt_input_text(transcript_text, config)
    additional_req = f"\n用户自定义要求：{config.custom_prompt}" if config.custom_prompt.strip() else ""
    count_text = f"{config.key_point_count} 个" if config.key_point_count > 0 else "5-10 个"
    emoji_rule = "每条要点中加入一个贴切的 emoji。" if config.show_emoji else ""

    if is_document(info):
        kind_label = "图文内容"
        merged_prompt = f"""请为以下图文内容生成结构化总结。
标题：{info.title}
作者：{info.author or info.owner or "未知"}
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
3. `key_points` 提取 {count_text}关键细节。{emoji_rule}
4. `chapter_outline` 按正文的逻辑小节划分，每个小节给出标题和简述；`timestamp` 一律留空字符串，不要编造时间。
5. `keywords` 提供 5-8 个标签。
6. `action_items` 基于内容给出 3-5 条实际操作建议或深入思考。{additional_req}
"""
    else:
        kind_label = "视频"
        has_timestamps = bool(TIMESTAMP_MARK_RE.search(full_transcript))
        if has_timestamps:
            timestamp_note = "转写内容中的 [mm:ss] 标记表示该句在视频中的开始时间。\n"
            key_points_example = '"[02:35] 核心要点1", "[08:12] 核心要点2", ...'
            key_point_rule = (
                f"`key_points` 提取 {count_text}关键细节，每条以其出处的时间戳开头"
                f'（格式如 "[02:35] 要点内容"），时间戳必须取自转写内容，禁止编造。{emoji_rule}'
            )
            chapter_rule = "`chapter_outline` 按内容划分章节，`timestamp` 必须取自转写内容中出现的时间戳。"
        else:
            timestamp_note = ""
            key_points_example = '"核心要点1", "核心要点2", ...'
            key_point_rule = f"`key_points` 提取 {count_text}关键细节。{emoji_rule}"
            chapter_rule = (
                "`chapter_outline` 按内容划分章节；转写中没有时间戳，"
                "`timestamp` 一律留空字符串，不要编造时间。"
            )
        merged_prompt = f"""请为以下视频内容生成结构化总结。
视频标题：{info.title}
作者：{info.author or info.owner or "未知"}
描述：{info.description or "无"}
{timestamp_note}
转写内容：
{full_transcript}

请严格按以下 JSON 格式输出，不要包含任何额外文字：
{{
  "title": "视频标题",
  "overview": "500字以内的核心内容综述",
  "key_points": [{key_points_example}],
  "chapter_outline": [{{ "timestamp": "mm:ss", "title": "章节标题", "summary": "章节简述" }}, ...],
  "keywords": ["关键词1", "关键词2", ...],
  "action_items": ["待办事项或建议1", ...]
}}

要求：
1. 语言必须为中文。
2. `overview` 需包含视频的主旨、背景及核心结论。
3. {key_point_rule}
4. {chapter_rule}
5. `keywords` 提供 5-8 个标签。
6. `action_items` 基于视频内容给出 3-5 条实际操作建议或深入思考。
7. 转写来自语音识别，可能包含错别字或断句错误，请在总结中自行纠正，无需说明。{additional_req}
"""
    content = openai_chat_completion(
        api_base=config.api_base,
        api_key=config.effective_api_key(),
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


def answer_question(
    title: str,
    transcript_text: str,
    question: str,
    history: list[dict[str, str]],
    config: Any,
) -> str:
    """Answer a question grounded ONLY in a single record's transcript/body.

    `config` must expose api_base/model/temperature/max_tokens/request_timeout,
    `effective_api_key()` and `max_input_chars` (see web.schemas.AskRequest).
    """
    context = (transcript_text or "")[: config.max_input_chars]
    system = (
        "你是一个严谨的内容问答助手。只能依据用户提供的内容回答问题；"
        "如果内容中没有相关信息，请明确说明无法从内容中找到答案，不要编造。"
        "回答使用简洁的中文。"
    )
    messages: list[dict[str, str]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"以下是《{title or '该内容'}》的转写/正文内容：\n\n{context}"},
    ]
    # Carry a short conversation tail so follow-up questions keep context.
    for turn in (history or [])[-6:]:
        role = turn.get("role")
        content = turn.get("content")
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": question})

    return openai_chat_completion(
        api_base=config.api_base,
        api_key=config.effective_api_key(),
        model=config.model,
        messages=messages,
        temperature=config.temperature,
        max_tokens=config.max_tokens,
        timeout=config.request_timeout,
    )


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
