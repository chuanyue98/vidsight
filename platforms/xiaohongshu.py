from __future__ import annotations

import json
import re
import urllib.parse

from .base import ContentItem
from summarize_video import SubtitleLine, VideoInfo, VideoSummaryError, clean_text, fetch_text


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.netloc.endswith("xiaohongshu.com")


def extract(url: str) -> ContentItem:
    page_html = fetch_text(url)
    state = extract_initial_state(page_html)
    note = extract_note(state)

    title = clean_text(note.get("title") or "小红书笔记")
    desc = clean_text(note.get("desc") or "")
    user = note.get("user") if isinstance(note.get("user"), dict) else {}
    video_url = first_video_url(note.get("video"))
    note_id = str(note.get("noteId") or parse_note_id(url) or "xiaohongshu")
    info = VideoInfo(
        title=title,
        bvid=note_id,
        aid=None,
        cid=0,
        owner=user.get("nickname"),
        description=desc or None,
        embed_url=url,
    )

    if desc:
        text = f"{title}\n\n{desc}" if title else desc
        return ContentItem(
            platform="xiaohongshu",
            info=info,
            source_url=url,
            media_url=video_url or url,
            embed_url=url,
            transcript=[SubtitleLine(start=0, end=0, text=text)],
            transcript_source="text",
        )

    return ContentItem(
        platform="xiaohongshu",
        info=info,
        source_url=url,
        media_url=video_url or url,
        embed_url=url,
        requires_asr=bool(video_url),
    )


def extract_initial_state(page_html: str) -> dict:
    match_obj = re.search(r"window\.__INITIAL_STATE__\s*=\s*(.*?)</script>", page_html, re.S)
    if not match_obj:
        raise VideoSummaryError("未能解析小红书页面信息，未找到 INITIAL_STATE。")
    raw = match_obj.group(1).strip().rstrip(";")
    raw = re.sub(r":undefined(?=[,}])", ":null", raw)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError("小红书页面状态不是有效 JSON。") from exc


def extract_note(state: dict) -> dict:
    note_map = (((state.get("note") or {}).get("noteDetailMap")) or {})
    for detail in note_map.values():
        note = detail.get("note") if isinstance(detail, dict) else None
        if isinstance(note, dict):
            return note
    raise VideoSummaryError("未能从小红书页面中提取笔记内容。")


def first_video_url(value: object) -> str | None:
    if isinstance(value, dict):
        for key in ("masterUrl", "backupUrl", "url", "src"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
                return candidate
        for child in value.values():
            found = first_video_url(child)
            if found:
                return found
    if isinstance(value, list):
        for child in value:
            found = first_video_url(child)
            if found:
                return found
    return None


def parse_note_id(url: str) -> str | None:
    match_obj = re.search(r"/(?:item|explore)/([a-fA-F0-9]+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None
