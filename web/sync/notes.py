"""The complete remote note, before provider-specific formatting and batching."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

Block = dict[str, Any]
Note = tuple[str, list[Block]]


def _chunks(text: str, limit: int = 2000) -> Iterator[str]:
    # Some API limits count UTF-16 code units. Never split a surrogate pair or
    # discard whitespace at a boundary, including for a run of non-BMP text.
    if not isinstance(text, str):
        raise ValueError("Expected text in note")
    start = units = 0
    for i, char in enumerate(text):
        size = 2 if ord(char) > 0xFFFF else 1
        if units + size > limit:
            yield text[start:i]
            start, units = i, 0
        units += size
    if start < len(text):
        yield text[start:]


def _sections(summary: dict[str, Any]) -> Iterator[tuple[str, str]]:
    yield "heading", "📝 Overview"
    yield "text", summary.get("overview") or "No overview provided."
    if points := summary.get("key_points"):
        yield "heading", "💡 Key Highlights"
        for point in points:
            yield "bullet", point
    if chapters := summary.get("chapter_outline"):
        yield "heading", "📑 Chapter Outline"
        for chapter in chapters:
            stamp = (chapter.get("timestamp") or "").strip()
            title = chapter.get("title") or "Untitled"
            yield "chapter", f"[{stamp}] {title}" if stamp else title
            if detail := chapter.get("summary"):
                yield "text", detail
    if keywords := summary.get("keywords"):
        yield "heading", "🏷️ Keywords"
        for keyword in keywords:
            yield "bullet", keyword
    if items := summary.get("action_items"):
        yield "heading", "🚀 Action Items"
        for item in items:
            yield "todo", item


def note_parts(data: dict[str, Any], title_limit: int) -> tuple[str, list[tuple[str, str]]]:
    full_title = (data.get("video") or {}).get("title") or "Video Summary"
    title = next(_chunks(full_title, title_limit))
    # A document title has its own hard limit; keep its overflow in the body.
    parts = [("heading", text) for text in _chunks(full_title[len(title):])]
    for kind, value in _sections(data.get("summary") or {}):
        for index, text in enumerate(_chunks(value)):
            # A continuation must not create another action item or bullet.
            parts.append((kind if index == 0 else "text", text))
    return title, parts


def encode(body: Block) -> bytes:
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def next_batch(children: list[Block], start: int, limit: int) -> list[Block]:
    # Notion caps a request at 500 KB, even with fewer than 100 blocks. Leave
    # space for the page properties, title and other JSON framing.
    batch = []
    size = 0
    for child in children[start:start + limit]:
        size += len(encode(child)) + 1
        if size > 450_000:
            if not batch:
                raise ValueError("Note block exceeds request size limit")
            break
        batch.append(child)
    return batch
