from __future__ import annotations

import concurrent.futures
import http.client
import json
import logging
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from contextvars import copy_context
from typing import Any

from core import VideoSummaryError, build_document_outline, summarize
from platforms.base import ContentInfo
from web.schemas import DEFAULT_API_BASE, AnalyzeRequest
from web.summary_runtime import (
    check_summary_cancelled,
    current_run,
    measure_summary,
    partial_key,
    summary_cancel_event,
    summary_slot,
    worker_limit,
)
from web.summary_schema import (
    LOCAL_OVERVIEW_NOTICE,
    is_valid_summary,
    model_summary,
    normalize_summary,
)

logger = logging.getLogger(__name__)

DOCUMENT_TYPES = {"article", "answer", "note", "post", "profile"}

# Matches the [mm:ss] / [h:mm:ss] marks that transcript_lines_to_prompt_text
# prefixes onto timed transcript lines.
TIMESTAMP_MARK_RE = re.compile(r"\[\d{1,3}:\d{2}(?::\d{2})?\]")


def normalize_api_base(api_base: str) -> str:
    value = api_base.strip().rstrip("/")
    if not value:
        return DEFAULT_API_BASE
    if value.endswith("/chat/completions"):
        return value[: -len("/chat/completions")]
    parsed = urllib.parse.urlparse(value)
    if not parsed.path or parsed.path == "/":
        value = value + "/v1"
    return value


def _object_start(text: str) -> int:
    # Fences and prose may precede the JSON. Never unwrap the first element
    # of a top-level array, even when an introduction precedes its '['.
    first = re.search(r"[\[{]", text)
    if first is None or first.group() != "{":
        raise ValueError("expected a JSON object")
    return first.start()


def extract_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = _object_start(cleaned)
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


def _backoff_sleep(attempt: int, retry_after: str | None) -> None:
    """Use Retry-After seconds or exponential backoff, capped at 30 seconds."""
    try:
        delay = float(retry_after or "")
    except ValueError:
        delay = -1.0
    if not math.isfinite(delay) or delay < 0:
        delay = 2**attempt
    delay = min(delay, 30)
    cancel = summary_cancel_event.get()
    if cancel is None:
        time.sleep(delay)
    elif cancel.wait(delay):
        check_summary_cancelled()


def openai_chat_completion(
    api_base: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    temperature: float,
    max_tokens: int | None,
    timeout: float = 60.0,
    max_retries: int = 3,
) -> str:
    url = f"{normalize_api_base(api_base)}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers
    )

    last_err: Exception | None = None
    run = current_run.get()
    for attempt in range(max_retries + 1):
        check_summary_cancelled()
        if run is not None:
            run.request(messages, attempt)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                res = json.loads(response.read().decode("utf-8"))
            check_summary_cancelled()
            break
        except urllib.error.HTTPError as exc:
            transient = exc.code == 429 or 500 <= exc.code < 600
            with exc:
                try:
                    body = exc.read(200 if transient else 500).decode("utf-8", errors="replace").strip()
                except (AttributeError, OSError, http.client.HTTPException):
                    body = ""
            host = urllib.parse.urlparse(url).netloc
            if transient:
                logger.warning(
                    "LLM request transient error (will retry): "
                    "model=%s, host=%s, HTTP %s, attempt=%d/%d, body=%r",
                    model, host, exc.code, attempt + 1, max_retries + 1, body,
                )
                last_err = VideoSummaryError(f"模型接口请求失败: HTTP {exc.code}")
                if attempt < max_retries:
                    retry_after = (
                        exc.headers.get("Retry-After") if exc.headers else None
                    )
                    _backoff_sleep(attempt, retry_after)
                continue
            request_summary = f"model={model}, host={host}"
            logger.error(
                "LLM request failed: %s, HTTP %s, body=%r",
                request_summary, exc.code, body,
            )
            if body:
                detail = f" HTTP {exc.code}: {body}"
            else:
                detail = (
                    f" HTTP {exc.code}（响应体为空，请检查 API Key 是否有效、"
                    f"模型名 {model!r} 是否正确、api_base 是否匹配该服务商）"
                )
            raise VideoSummaryError(
                f"模型接口请求失败 ({request_summary}){detail}"
            ) from exc
        except urllib.error.URLError as exc:
            host = urllib.parse.urlparse(url).netloc
            logger.warning(
                "LLM request network error (will retry): "
                "model=%s, host=%s, reason=%s",
                model, host, exc.reason,
            )
            last_err = VideoSummaryError(
                f"模型接口请求失败 (model={model}, host={host}): {exc.reason}"
            )
            if attempt < max_retries:
                _backoff_sleep(attempt, None)
            continue
        except (TimeoutError, http.client.HTTPException, OSError) as exc:
            host = urllib.parse.urlparse(url).netloc
            logger.warning(
                "LLM request timeout/transport error (will retry): "
                "model=%s, host=%s, timeout=%ss, error=%s",
                model, host, timeout, exc,
            )
            last_err = VideoSummaryError(
                f"模型接口请求失败 (model={model}, host={host}): {exc}"
            )
            if attempt < max_retries:
                _backoff_sleep(attempt, None)
            continue
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            # A 200 with a non-JSON body is unlikely to succeed on retry, so
            # surface it as a typed error rather than a raw stack trace.
            host = urllib.parse.urlparse(url).netloc
            logger.error(
                "LLM returned non-JSON response: model=%s, host=%s, error=%s",
                model, host, exc,
            )
            raise VideoSummaryError(
                f"模型接口返回了无法解析的 JSON (model={model}, host={host})"
            ) from exc
    else:
        # All retries exhausted; surface the last transient error.
        assert last_err is not None
        raise last_err

    # A 200 response can still carry an error/usage-only body without choices;
    # surface it as a typed error instead of letting KeyError/IndexError escape.
    try:
        raw_content = res["choices"][0]["message"]["content"]
        if isinstance(raw_content, list):
            parts: list[str] = []
            for item in raw_content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
            content = "".join(parts)
        elif isinstance(raw_content, str):
            content = raw_content
        else:
            raise ValueError("missing text content")
        if not content.strip():
            raise ValueError("missing text content")
        if run is not None:
            run.response(content, res.get("usage"))
            if res["choices"][0].get("finish_reason") in ("length", "content_filter"):
                raise VideoSummaryError("模型摘要输出被截断或过滤，请检查 max_tokens 后重试。")
        return content
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        host = urllib.parse.urlparse(url).netloc
        logger.error(
            "LLM returned 200 but malformed body: "
            "model=%s, host=%s, body=%r",
            model, host, str(res)[:500],
        )
        raise VideoSummaryError(
            f"模型接口返回了无法解析的响应 (model={model}, host={host})"
        ) from exc


def call_llm(
    api_base: str = "",
    api_key: str = "",
    model: str = "",
    messages: list[dict[str, Any]] | None = None,
    temperature: float = 0.3,
    max_tokens: int | None = None,
    timeout: float = 60.0,
    **kwargs: Any,
) -> str:
    """Wrapper around openai_chat_completion providing a mockable hook for summarization."""
    return openai_chat_completion(
        api_base=api_base,
        api_key=api_key,
        model=model,
        messages=messages or [],
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
        **kwargs,
    )


def list_openai_models(api_base: str, api_key: str, timeout: float = 15.0) -> list[str]:
    url = f"{normalize_api_base(api_base)}/models"
    headers = {"Authorization": f"Bearer {api_key}"}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            res = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"获取模型列表失败: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"获取模型列表失败: {exc.reason}") from exc
    except TimeoutError as exc:
        raise VideoSummaryError("获取模型列表超时") from exc
    except (json.JSONDecodeError, http.client.HTTPException, OSError, ValueError) as exc:
        raise VideoSummaryError(f"获取模型列表失败: {exc}") from exc

    try:
        items = res["data"]
        if not isinstance(items, list):
            raise TypeError("data must be a list")
    except (KeyError, TypeError) as exc:
        raise VideoSummaryError("模型列表接口返回了无法解析的响应") from exc
    return sorted({
        model_id
        for item in items
        if isinstance(item, dict)
        and isinstance(model_id := item.get("id"), str)
        and model_id.strip()
    })


def chunk_text(text: str, chunk_chars: int) -> list[str]:
    sentences = re.split(r"(?<=[。！？!?；;])\s*|\n+", text)
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) > chunk_chars:
            # A single sentence longer than the budget can't be merged, so
            # hard-split it on character boundaries to keep every chunk bounded.
            if current:
                chunks.append(" ".join(current))
                current = []
                current_len = 0
            for i in range(0, len(sentence), chunk_chars):
                chunks.append(sentence[i : i + chunk_chars])
            continue
        separator_len = 1 if current else 0
        if current_len + separator_len + len(sentence) > chunk_chars and current:
            chunks.append(" ".join(current))
            current = []
            current_len = 0
        current_len += len(sentence) + (1 if current else 0)
        current.append(sentence)
    if current:
        chunks.append(" ".join(current))
    return chunks


_split_text_into_chunks = chunk_text


def is_document(info: ContentInfo) -> bool:
    return (info.content_type or "video") in DOCUMENT_TYPES


def _build_user_message_content(
    prompt_text: str,
    media_inputs: list[dict[str, Any]] | None = None,
) -> str | list[dict[str, Any]]:
    """Build OpenAI chat ``content``: plain string for text-only, content list for multimodal."""
    if not media_inputs:
        return prompt_text
    return [{"type": "text", "text": prompt_text}, *media_inputs]


def _detect_input_modalities(
    transcript_text: str,
    media_inputs: list[dict[str, Any]] | None,
) -> list[str]:
    """Record unique input modalities in order of appearance."""
    modalities: list[str] = []
    if (transcript_text or "").strip():
        modalities.append("text")
    seen = set(modalities)
    for item in media_inputs or []:
        if not isinstance(item, dict):
            continue
        item_type = str(item.get("type") or "").strip().lower()
        if item_type == "image_url" and "image" not in seen:
            modalities.append("image")
            seen.add("image")
        elif item_type == "video_url" and "video" not in seen:
            modalities.append("video")
            seen.add("video")
        elif item_type == "input_audio" and "audio" not in seen:
            modalities.append("audio")
            seen.add("audio")
    return modalities


def _summary_node(
    prompt: str, kind: str, config: AnalyzeRequest, info: ContentInfo, *,
    position: tuple[int, int] | None = None, media_inputs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Only intermediate results are eligible for retry; always regenerate the root."""
    check_summary_cancelled()
    run = current_run.get()
    key = None
    if run is not None and position is not None:
        key = partial_key(config, position, prompt, kind, media_inputs)
        cached = run.resume(key)
        if cached is not None:
            return cached
    with summary_slot():
        if media_inputs:
            result = _call_llm_and_parse(prompt, kind, config, info, media_inputs=media_inputs)
        else:
            result = _call_llm_and_parse(prompt, kind, config, info)
    # The low-level parser retains a raw diagnostic for older callers. It must
    # never be fed to another model, returned as a success, or saved to the DB.
    if "raw" in result:
        raise VideoSummaryError("摘要生成失败：模型未返回有效 JSON，请检查 max_tokens 后重试。")
    if run is not None and key is not None and is_valid_summary(result):
        run.remember(key, result)
    return result


def _partial_text(partial: dict[str, Any]) -> str:
    # Never send internal metadata or repeat the source title in every segment.
    fields = ("overview", "key_points", "chapter_outline", "keywords", "action_items")
    data = {k: partial[k] for k in fields if partial.get(k)}
    if list(data) == ["overview"]:
        return data["overview"]
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _merge_groups(partials: list[dict], budget: int) -> list[list[dict]]:
    """Pack consecutive summaries. Oversized pairs share the budget to guarantee progress."""
    groups = []
    group: list[dict] = []
    size = 0
    for partial in partials:
        cost = len(_partial_text(partial)) + len(f"【第 {len(group) + 1} 段总结】\n\n")
        if len(group) >= 2 and size + cost > budget:
            groups.append(group)
            group = []
            size = 0
        group.append(partial)
        size += cost
    if group:
        groups.append(group)
    return groups


def _summarize_long(
    info: ContentInfo,
    chunks: list[str],
    config: AnalyzeRequest,
    *,
    media_inputs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Map in parallel, then merge bounded groups in chronological order."""
    run = current_run.get()
    if run is not None:
        run.counters["chunks"] = len(chunks)

    def map_chunk(idx: int, chunk: str) -> dict[str, Any]:
        check_summary_cancelled()
        media = media_inputs if idx == 0 else None
        prompt, kind = _build_summary_prompt(info, chunk, config, has_media_inputs=bool(media))
        return _summary_node(prompt, kind, config, info, position=(0, idx), media_inputs=media)

    workers = max(1, min(len(chunks), worker_limit()))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        futures = []
        try:
            for i, chunk in enumerate(chunks):
                check_summary_cancelled()
                futures.append(executor.submit(copy_context().run, map_chunk, i, chunk))
            for future in concurrent.futures.as_completed(futures):
                future.result()
        except Exception:
            for future in futures:
                future.cancel()
            raise
    partials = [future.result() for future in futures]
    budget = _merge_budget(info, config)
    level = 0
    while True:
        check_summary_cancelled()
        level += 1
        if run is not None:
            run.counters["merge_rounds"] = level
        groups = _merge_groups(partials, budget)
        if len(groups) <= 1:
            prompt, kind = _build_merge_prompt(info, partials, config)
            return _summary_node(prompt, kind, config, info)
        partials = []
        for index, group in enumerate(groups):
            if len(group) == 1:
                partials.extend(group)
                continue
            prompt, kind = _build_merge_prompt(info, group, config)
            partials.append(_summary_node(prompt, kind, config, info, position=(level, index)))


def _merge_template(
    info: ContentInfo,
    config: AnalyzeRequest,
    combined: str,
) -> tuple[str, str]:
    additional_req = (
        f"\n用户自定义要求：{config.custom_prompt}" if config.custom_prompt.strip() else ""
    )
    count_text = f"{config.key_point_count} 个" if config.key_point_count > 0 else "5-10 个"
    emoji_rule = "每条要点中加入一个贴切的 emoji。" if config.show_emoji else ""
    is_doc = is_document(info)
    is_audio = (info.content_type or "").lower() == "audio"
    if is_doc:
        kind_label = "图文内容"
        kind_word = "图文"
    elif is_audio:
        kind_label = "音频/播客"
        kind_word = "音频/播客"
    else:
        kind_label = "视频"
        kind_word = "视频"

    prompt = f"""以下是同一{kind_word}内容按时间顺序分多段分别生成的总结，请合并为一份统一、去重、连贯的结构化总结。
标题：{info.title}
作者：{info.author or info.owner or "未知"}

{combined}

请严格按以下 JSON 格式输出，不要包含任何额外文字：
{{
  "title": "内容标题",
  "overview": "500字以内的核心内容综述，整合各段要点",
  "key_points": ["核心要点1", "核心要点2", ...],
  "chapter_outline": [{{ "timestamp": "mm:ss", "title": "章节标题", "summary": "章节简述" }}],
  "keywords": ["关键词1", "关键词2", ...],
  "action_items": ["建议1", "建议2", ...]
}}

要求：
1. 语言必须为中文。
2. `overview` 整合各段核心内容，给出主旨、背景与结论。
3. `key_points` 提取 {count_text}关键细节，去重合并。{emoji_rule}
4. `chapter_outline` 整合各段章节并按时间顺序合并，保留原始时间戳。
5. `keywords` 提供 5-8 个标签。
6. `action_items` 基于全部内容给出 3-5 条建议。{additional_req}
"""
    # Leave at least half the request for evidence when metadata or instructions
    # are very large, or the configured context is unusually small.
    if len(prompt) - len(combined) > config.max_input_chars // 2:
        compact = f"按时间顺序合并{kind_label}总结，去重，返回含overview、key_points的中文JSON。\n"
        room = config.max_input_chars // 2 - len(compact)
        prompt = compact + additional_req[:max(0, room - 1)] + "\n" + combined
    return prompt, kind_label


def _merge_budget(info: ContentInfo, config: AnalyzeRequest) -> int:
    template, _ = _merge_template(info, config, "")
    return config.max_input_chars - len(template)


def _build_merge_prompt(
    info: ContentInfo, partials: list[dict[str, Any]], config: AnalyzeRequest
) -> tuple[str, str]:
    budget = _merge_budget(info, config)
    headings = [f"【第 {i} 段总结】\n" for i in range(1, len(partials) + 1)]
    bodies = [_partial_text(p) for p in partials]
    available = budget - sum(map(len, headings)) - max(0, len(partials) - 1)
    if sum(map(len, bodies)) > available:
        # Even a single model response can exceed the next request's budget.
        # Give both segments space, using prose rather than cutting JSON in half.
        run = current_run.get()
        if run is not None:
            run.counters["compressed_merges"] += 1
        share = max(1, available // len(partials))
        bodies = ["\n".join([p.get("overview", ""), *p.get("key_points", [])])[:share]
                  for p in partials]
    combined = "\n".join(h + b for h, b in zip(headings, bodies))
    return _merge_template(info, config, combined)


def _build_summary_prompt(
    info: ContentInfo,
    full_transcript: str,
    config: AnalyzeRequest,
    has_media_inputs: bool = False,
) -> tuple[str, str]:
    additional_req = f"\n用户自定义要求：{config.custom_prompt}" if config.custom_prompt.strip() else ""
    count_text = f"{config.key_point_count} 个" if config.key_point_count > 0 else "5-10 个"
    emoji_rule = "每条要点中加入一个贴切的 emoji。" if config.show_emoji else ""
    has_text = bool((full_transcript or "").strip())
    effective_transcript = (
        "（无文本/字幕内容，请直接根据附带的图片或视频画面理解并生成结构化总结）"
        if (not has_text and has_media_inputs)
        else full_transcript
    )
    media_note = (
        "你还将直接看到附带的图片/视频画面，请结合画面中的文字、图表与视觉信息进行总结，但只依据实际看到/读到的内容，不要编造。\n"
        if has_media_inputs
        else ""
    )

    if is_document(info):
        kind_label = "图文内容"
        merged_prompt = f"""请为以下图文内容生成结构化总结。
标题：{info.title}
作者：{info.author or info.owner or "未知"}
描述：{info.description or "无"}
{media_note}
正文内容：
{effective_transcript}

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
        is_audio = (info.content_type or "").lower() == "audio"
        kind_label = "音频/播客" if is_audio else "视频"
        media_word = "音频/播客" if is_audio else "视频"
        title_label = "音频标题" if is_audio else "视频标题"
        has_timestamps = bool(TIMESTAMP_MARK_RE.search(effective_transcript))
        if has_timestamps:
            timestamp_note = f"转写内容中的 [mm:ss] 标记表示该句在{media_word}中的开始时间。\n"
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
                if has_text
                else "`chapter_outline` 按内容划分章节；`timestamp` 一律留空字符串，不要编造时间。"
            )
        chapter_ts_example = "mm:ss" if has_timestamps else ""
        asr_rule = (
            "\n7. 转写来自语音识别，可能包含错别字或断句错误，请在总结中自行纠正，无需说明。"
            if has_text
            else ""
        )
        merged_prompt = f"""请为以下{media_word}内容生成结构化总结。
{title_label}：{info.title}
作者：{info.author or info.owner or "未知"}
描述：{info.description or "无"}
{timestamp_note}{media_note}
转写内容：
{effective_transcript}

请严格按以下 JSON 格式输出，不要包含任何额外文字：
{{
  "title": "{title_label}",
  "overview": "500字以内的核心内容综述",
  "key_points": [{key_points_example}],
  "chapter_outline": [{{ "timestamp": "{chapter_ts_example}", "title": "章节标题", "summary": "章节简述" }}, ...],
  "keywords": ["关键词1", "关键词2", ...],
  "action_items": ["待办事项或建议1", ...]
}}

要求：
1. 语言必须为中文。
2. `overview` 需包含{media_word}的主旨、背景及核心结论。
3. {key_point_rule}
4. {chapter_rule}
5. `keywords` 提供 5-8 个标签。
6. `action_items` 基于{media_word}内容给出 3-5 条实际操作建议或深入思考。{asr_rule}{additional_req}
"""
    return merged_prompt, kind_label


def _parse_summary_object(content: str) -> dict[str, Any]:
    """Allow fences/preamble but never accept an array element or a truncated object."""
    if not isinstance(content, str):
        raise VideoSummaryError("模型摘要响应不是文本。")
    start = _object_start(content)
    return json.loads(content[start : content.rfind("}") + 1])


def _call_llm_and_parse(
    merged_prompt: str,
    kind_label: str,
    config: AnalyzeRequest,
    info: ContentInfo,
    media_inputs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    user_content = _build_user_message_content(merged_prompt, media_inputs)
    content = call_llm(
        api_base=config.api_base,
        api_key=config.effective_api_key(),
        model=config.model,
        messages=[
            {
                "role": "system",
                "content": f"你是一个严谨的中文{kind_label}总结助手。只输出严格 JSON。",
            },
            {"role": "user", "content": user_content},
        ],
        temperature=config.temperature,
        max_tokens=config.max_tokens,
        timeout=config.request_timeout,
    )
    try:
        parsed = _parse_summary_object(content)
    except ValueError:
        # Keep best-effort recovery for diagnostic callers only. Even a plausible
        # repaired overview must not make a truncated answer persistable.
        try:
            repaired = extract_json_object(content)
        except ValueError:
            repaired = {}
        overview = (
            "摘要生成失败：模型未返回有效 JSON（可能被 max_tokens 截断，可调高后重试）。"
            if content.lstrip().startswith("{") else content
        )
        return {
            "title": info.title,
            "overview": overview,
            "key_points": [],
            "chapter_outline": [],
            "keywords": [],
            "action_items": [],
            **repaired,
            "raw": content,
        }
    return model_summary(parsed, info.title)


# Cap on partial summaries so an extremely long transcript (e.g. a multi-hour
# lecture) can't trigger an unbounded number of LLM calls. 60 chunks of the
# default 7000 chars covers ~420k chars before the safety net kicks in.
MAX_SUMMARY_CHUNKS = 60


def summarize_with_llm(
    info: ContentInfo,
    transcript_text: str,
    config: AnalyzeRequest,
    *,
    media_inputs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    check_summary_cancelled()
    text = (transcript_text or "").strip()
    if not text and not media_inputs:
        raise VideoSummaryError("没有可用于摘要的文本或媒体。")
    truncated_input = False
    with measure_summary() as run:
        if len(text) <= config.max_input_chars:
            prompt, kind = _build_summary_prompt(info, text, config, has_media_inputs=bool(media_inputs))
            result = _summary_node(prompt, kind, config, info, media_inputs=media_inputs)
        else:
            chunk_chars = max(1, min(config.chunk_chars, config.max_input_chars))
            chunks = chunk_text(text, chunk_chars)
            truncated_input = len(chunks) > MAX_SUMMARY_CHUNKS
            if truncated_input:
                logger.warning(
                    "Transcript produced %d chunks; summarizing the first %d to bound LLM calls.",
                    len(chunks), MAX_SUMMARY_CHUNKS,
                )
                chunks = chunks[:MAX_SUMMARY_CHUNKS]
            result = _summarize_long(info, chunks, config, media_inputs=media_inputs)
        if run.counters["calls"] or run.counters["cache_hits"]:
            result["llm_stats"] = run.snapshot()
    # Surfaced to the UI so an extremely long transcript reads as "summary covers
    # the first N chars" instead of silently answering as if nothing was dropped.
    result["truncated_input"] = truncated_input
    if media_inputs:
        result["input_modalities"] = _detect_input_modalities(transcript_text, media_inputs)
    return result


def answer_question(
    title: str,
    transcript_text: str,
    question: str,
    history: list[dict[str, str]],
    config: Any,
    *,
    media_inputs: list[dict[str, Any]] | None = None,
) -> tuple[str, bool]:
    """Answer a question grounded ONLY in a single record's transcript/body.

    `config` must expose api_base/model/temperature/max_tokens/request_timeout,
    `effective_api_key()` and `max_input_chars` (see web.schemas.AskRequest).

    Returns `(answer, truncated)` — `truncated` is True when the record's
    transcript/body exceeds `max_input_chars` and the tail was dropped before
    being sent to the model, so callers can warn the user the answer may be
    based on incomplete content instead of failing silently.
    """
    full_text = transcript_text or ""
    truncated = len(full_text) > config.max_input_chars
    context = full_text[: config.max_input_chars]
    if media_inputs:
        system = (
            "你是一个严谨的内容问答助手。只能依据用户提供的文本与附带的图片/视频画面回答问题；"
            "如果内容中没有相关信息，请明确说明无法从内容中找到答案，不要编造。"
            "回答使用简洁的中文。"
        )
        if context.strip():
            context_prompt = (
                f"以下是《{title or '该内容'}》的转写/正文内容（附带媒体画面）：\n\n{context}"
            )
        else:
            context_prompt = (
                f"以下是《{title or '该内容'}》附带的图片/视频媒体内容"
                "（无文本/字幕内容），请结合画面回答问题。"
            )
    else:
        system = (
            "你是一个严谨的内容问答助手。只能依据用户提供的内容回答问题；"
            "如果内容中没有相关信息，请明确说明无法从内容中找到答案，不要编造。"
            "回答使用简洁的中文。"
        )
        context_prompt = f"以下是《{title or '该内容'}》的转写/正文内容：\n\n{context}"

    user_context_content = _build_user_message_content(context_prompt, media_inputs)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_context_content},
    ]
    # Carry a short conversation tail so follow-up questions keep context.
    for turn in (history or [])[-6:]:
        role = turn.get("role")
        content = turn.get("content")
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": question})

    answer = openai_chat_completion(
        api_base=config.api_base,
        api_key=config.effective_api_key(),
        model=config.model,
        messages=messages,
        temperature=config.temperature,
        max_tokens=config.max_tokens,
        timeout=config.request_timeout,
    )
    return answer, truncated


def summarize_locally(
    info: ContentInfo,
    lines: list[Any],
    bullet_count: int = 8,
) -> dict[str, Any]:
    local = summarize(lines, max(1, bullet_count), video_duration=info.duration)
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
    return normalize_summary({
        "title": info.title,
        "overview": LOCAL_OVERVIEW_NOTICE,
        "key_points": local["bullets"],
        "chapter_outline": chapter_outline,
        "keywords": local["keywords"],
        "action_items": [],
        "summary_text": "\n".join(f"- {bullet}" for bullet in local["bullets"]),
        "mode": "local",
    }, strict=True)


def rewrite_summary(
    title: str,
    current_summary: dict,
    style: str,
    custom_prompt: str,
    config: Any,
) -> dict:
    """Rewrite content without passing internal provenance to the model."""
    current_summary = normalize_summary(current_summary, fallback_title=title)
    if not is_valid_summary(current_summary):
        raise VideoSummaryError("该记录没有可供改写的有效摘要。")
    current_summary = {key: current_summary[key] for key in (
        "title", "overview", "key_points", "chapter_outline", "keywords", "action_items"
    ) if key in current_summary}
    style_prompts = {
        "concise": "极简风格，使用简短的要点，突出最核心的信息，过滤细枝末节。",
        "professional": "专业深入风格，使用严谨的行业术语，突出商业、技术或学术层面的深度逻辑与洞察。",
        "colloquial": "通俗易懂风格，使用口语化、接地气的语言，就像向朋友介绍一样，通俗易懂。",
        "detailed": "详细全面风格，保留尽可能多的关键细节与背景逻辑，论述详实。",
    }
    
    style_instruction = style_prompts.get(style, "")
    if custom_prompt.strip():
        style_instruction += f"\n用户特定要求：{custom_prompt.strip()}"
        
    system = (
        "你是一个专业的内容改写助手。你需要将已有的结构化总结按照用户要求的风格和提示词进行改写。"
        "必须保持输出格式为相同的 JSON 结构。不要胡编乱造，保持原意，只改变表述风格和结构。"
    )
    
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"""请改写以下总结。
《{title}》的当前总结：
{json.dumps(current_summary, ensure_ascii=False, indent=2)}

改写风格要求：
{style_instruction}

必须返回完全合法的 JSON，字段名与上面一致（title, overview, key_points, chapter_outline, keywords, action_items）。
格式必须如：
{{
  "title": "...",
  "overview": "...",
  "key_points": ["...", "..."],
  "chapter_outline": [{{ "timestamp": "...", "title": "...", "summary": "..." }}, ...],
  "keywords": ["...", "..."],
  "action_items": ["...", "..."]
}}
"""}
    ]
    
    with measure_summary() as run, summary_slot():
        raw_response = openai_chat_completion(
            api_base=config.api_base,
            api_key=config.effective_api_key(),
            model=config.model,
            messages=messages,
            temperature=config.temperature,
            max_tokens=config.max_tokens,
            timeout=config.request_timeout,
        )
        try:
            result = model_summary(_parse_summary_object(raw_response), title)
        except ValueError as exc:
            raise VideoSummaryError("模型改写后的响应无法解析为 JSON。") from exc
        if run.counters["calls"]:
            result["llm_stats"] = run.snapshot()
        return result


def _repair_truncated_json_list(text: str) -> str:
    start = text.find("[")
    if start == -1:
        return text
    
    content = text[start:]
    idx = content.rfind("}")
    while idx != -1:
        candidate = content[:idx+1] + "]"
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            content = content[:idx]
            idx = content.rfind("}")
    return text


def extract_json_list(text: str) -> list[Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("[")
    if start == -1:
        raise ValueError("no json list found")
    
    # Try normal parsing first
    end = cleaned.rfind("]")
    if end > start:
        try:
            return json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError:
            pass
            
    # Try repair if normal parsing fails
    try:
        repaired = _repair_truncated_json_list(cleaned)
        return json.loads(repaired)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError("failed to parse or repair json list") from exc


def chunk_lines_by_char_limit(lines: list[dict], max_chars: int = 1200, max_lines: int = 40) -> list[list[dict]]:
    chunks = []
    current_chunk = []
    current_char_count = 0
    for line in lines:
        text_len = len(line.get("text", ""))
        if (current_chunk and (current_char_count + text_len > max_chars or len(current_chunk) >= max_lines)):
            chunks.append(current_chunk)
            current_chunk = [line]
            current_char_count = text_len
        else:
            current_chunk.append(line)
            current_char_count += text_len
    if current_chunk:
        chunks.append(current_chunk)
    return chunks


def _proofread_chunk(system_prompt: str, chunk: list[dict], config: Any) -> list[dict]:
    chunk_json = json.dumps(chunk, ensure_ascii=False)
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"请校对以下字幕行：\n{chunk_json}"},
    ]
    raw_response = openai_chat_completion(
        api_base=config.api_base,
        api_key=config.effective_api_key(),
        model=config.model,
        messages=messages,
        temperature=config.temperature,
        max_tokens=config.max_tokens,
        timeout=config.request_timeout,
    )
    try:
        corrected_chunk = extract_json_list(raw_response)
    except (json.JSONDecodeError, ValueError):
        corrected_chunk = None

    if not isinstance(corrected_chunk, list) or not all(isinstance(c, dict) for c in corrected_chunk):
        logger.warning("Proofreading chunk failed or returned mismatched list, falling back to original lines.")
        return list(chunk)

    timestamps_aligned = all(
        isinstance(corr.get(field), (int, float))
        and not isinstance(corr[field], bool)
        and corr[field] == orig[field]
        for orig, corr in zip(chunk, corrected_chunk)
        for field in ("start", "end")
    )
    if not timestamps_aligned or len(corrected_chunk) > len(chunk):
        logger.warning("Proofreading response does not align with original line times; preserving originals.")
        return list(chunk)

    result: list[dict] = []
    matched_len = min(len(chunk), len(corrected_chunk))
    for orig, corr in zip(chunk[:matched_len], corrected_chunk[:matched_len]):
        result.append({
            "start": orig["start"],
            "end": orig["end"],
            "text": corr["text"] if isinstance(corr.get("text"), str) and corr["text"].strip() else orig["text"],
        })
    if matched_len < len(chunk):
        logger.warning(
            "Proofread response truncated: matched %d/%d lines, falling back to original for the rest.",
            matched_len,
            len(chunk),
        )
        result.extend(chunk[matched_len:])
    return result


def proofread_subtitles(
    title: str,
    lines: list[dict],
    config: Any,
) -> list[dict]:
    """Proofread subtitle lines to correct typos, homophones, and errors via LLM,
    preserving the timing and structure of each line.
    """
    if not lines:
        return []

    chunks = chunk_lines_by_char_limit(lines, max_chars=1200, max_lines=40)
    system_prompt = (
        f"你是一个专业的视频字幕校对助手。你需要对视频《{title}》的 Whisper 语音识别（ASR）文本进行校对。\n"
        "任务：纠正同音别字、拼写错误、错误的语气词、分词错误并优化标点。\n"
        "重要规则：\n"
        "1. 必须保持原有 JSON 列表结构，不要增加、删除、合并或拆分任何行。\n"
        "2. 保持每一行的 start 和 end 浮点数值绝对不变！只修改 text 字段中的文本。\n"
        "3. 不要添加任何解释，只返回修改后的 JSON 列表。\n"
        "4. 输出必须是合法的 JSON 格式列表。"
    )

    if len(chunks) == 1:
        return _proofread_chunk(system_prompt, chunks[0], config)

    proofread_lines: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(chunks))) as pool:
        futures = [
            pool.submit(copy_context().run, _proofread_chunk, system_prompt, chunk, config)
            for chunk in chunks
        ]
        for future in futures:
            proofread_lines.extend(future.result())
    return proofread_lines

