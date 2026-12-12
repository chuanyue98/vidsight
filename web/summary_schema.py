"""Shared summary contract for generated content and sparse, older library rows."""

from __future__ import annotations

from typing import Any

from core.models import VideoSummaryError

LOCAL_OVERVIEW_NOTICE = "未配置 LLM 或未提供 API Key，已使用本地抽取式摘要。"
_LIST_FIELDS = ("key_points", "keywords", "action_items")
_CHAPTER_FIELDS = ("timestamp", "title", "summary")
_FAILURE_PREFIXES = ("摘要生成失败", "总结生成失败")


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def validate_summary_fields(value: dict[str, Any]) -> None:
    """Validate supplied collections separately from the required overview (HTTP 400)."""
    for field in _LIST_FIELDS:
        if field in value and (
            not isinstance(value[field], list)
            or not all(isinstance(item, str) for item in value[field])
        ):
            raise ValueError(f"summary.{field} must be a list of strings")
    chapters = value.get("chapter_outline", [])
    if not isinstance(chapters, list):
        raise ValueError("summary.chapter_outline must be a list of objects")
    for chapter in chapters:
        if (
            not isinstance(chapter, dict)
            or any(not isinstance(chapter.get(key, ""), str) for key in _CHAPTER_FIELDS)
            or not (_text(chapter.get("title")) or _text(chapter.get("summary")))
        ):
            raise ValueError("summary.chapter_outline must contain chapters with text fields")


def _chapters(items: Any) -> list[dict[str, str]]:
    result = []
    for item in items if isinstance(items, list) else []:
        # Old local summaries stored [timestamp, title] pairs instead of objects.
        if isinstance(item, (list, tuple)) and len(item) == 2:
            item = {"timestamp": item[0], "title": item[1]}
        if isinstance(item, str):
            item = {"title": item}
        if isinstance(item, dict):
            chapter = {key: _text(item.get(key)) for key in _CHAPTER_FIELDS}
            if chapter["title"] or chapter["summary"]:
                result.append(chapter)
    return result


def _failed(summary: dict[str, Any]) -> bool:
    return (
        "raw" in summary
        or bool(summary.get("error"))
        or summary.get("mode") in ("raw", "error", "failed")
        or summary.get("status") in ("error", "failed")
        or _text(summary.get("overview")).startswith(_FAILURE_PREFIXES)
    )


def normalize_summary(
    value: Any, *, fallback_title: str = "", strict: bool = False
) -> dict[str, Any]:
    """Normalize without mutating the source or filling absent optional fields.

    Reads tolerate legacy names and discard malformed nested values. New writes must
    have a real overview and well-typed fields, never a raw model fallback.
    """
    result = dict(value) if isinstance(value, dict) else {}
    if strict:
        if _failed(result) or not _text(result.get("overview")):
            raise VideoSummaryError("摘要生成失败：缺少有效的 overview 或模型未返回有效 JSON。")
        if not isinstance(result.get("title", ""), str):
            raise VideoSummaryError("摘要格式无效：title 必须为字符串。")
        try:
            validate_summary_fields(result)
        except ValueError as exc:
            raise VideoSummaryError(f"摘要格式无效：{exc}") from exc
    else:
        for key, aliases in (
            ("overview", ("summary", "summary_text")),
            ("key_points", ("key_takeaways", "bullets")),
            ("chapter_outline", ("chapters", "outline")),
        ):
            for alias in aliases:
                if key not in result and alias in result:
                    result[key] = result[alias]
    if "title" in result or fallback_title:
        result["title"] = _text(result.get("title")) or _text(fallback_title)
    if "overview" in result:
        result["overview"] = _text(result["overview"])
    for key in _LIST_FIELDS:
        if key not in result:
            continue
        items = result[key]
        if isinstance(items, str):
            items = items.splitlines()
        result[key] = [s for item in items if (s := _text(item))] if isinstance(items, list) else []
    if "chapter_outline" in result:
        result["chapter_outline"] = _chapters(result["chapter_outline"])
    return result


def is_valid_summary(value: Any) -> bool:
    """Only reuse substantive summaries, including legacy bullet-only records."""
    summary = normalize_summary(value)
    if _failed(summary):
        return False
    if "overview" in summary:
        return bool(summary["overview"])
    return bool(summary.get("key_points") or summary.get("chapter_outline"))


def model_summary(value: Any, title: str) -> dict[str, Any]:
    """Keep model-generated content only; provenance and usage belong to the server."""
    summary = normalize_summary(value, fallback_title=title, strict=True)
    return {
        "title": summary.get("title", ""),
        "overview": summary["overview"],
        **{key: summary.get(key, []) for key in (*_LIST_FIELDS, "chapter_outline")},
    }
