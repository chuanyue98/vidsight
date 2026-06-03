from __future__ import annotations

import json
import re
import urllib.parse

from .base import ContentInfo, ContentItem
from summarize_video import SubtitleLine, VideoSummaryError, clean_text, fetch_text


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.netloc.endswith("xiaohongshu.com") or parsed.netloc.endswith("xhslink.com")


def extract(url: str) -> ContentItem:
    page_html, final_url = fetch_page(url)
    state = extract_initial_state(page_html)
    note = extract_note(state)

    title = clean_text(note.get("title") or "小红书笔记")
    desc = clean_text(note.get("desc") or "")
    user = note.get("user") if isinstance(note.get("user"), dict) else {}
    video_url = first_video_url(note.get("video"))
    images = image_urls(note.get("imageList"))
    note_id = str(note.get("noteId") or parse_note_id(url) or "xiaohongshu")
    info = ContentInfo(
        title=title,
        content_type="note",
        external_id=note_id,
        author=user.get("nickname"),
        owner=user.get("nickname"),
        description=desc or None,
        embed_url=final_url,
        metadata={"note_id": note_id},
    )

    if video_url:
        return ContentItem(
            platform="xiaohongshu",
            info=info,
            source_url=final_url,
            media_url=video_url,
            embed_url=final_url,
            images=images,
            requires_asr=True,
        )

    if desc:
        text = f"{title}\n\n{desc}" if title else desc
        return ContentItem(
            platform="xiaohongshu",
            info=info,
            source_url=final_url,
            media_url=video_url or final_url,
            embed_url=final_url,
            images=images,
            transcript=[SubtitleLine(start=0, end=0, text=text)],
            transcript_source="text",
        )

    return ContentItem(
        platform="xiaohongshu",
        info=info,
        source_url=final_url,
        media_url=video_url or final_url,
        embed_url=final_url,
        images=images,
        requires_asr=bool(video_url),
    )


def fetch_page(url: str) -> tuple[str, str]:
    import urllib.request

    headers = {
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = response.read()
            charset = response.headers.get_content_charset() or "utf-8"
            return data.decode(charset, errors="replace"), response.geturl()
    except Exception:
        return fetch_text(url), url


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
        if is_note_candidate(note):
            return note

    note_data = state.get("noteData") or {}
    if isinstance(note_data, dict):
        nested_note = (((note_data.get("data") or {}).get("noteData")) or {})
        if is_note_candidate(nested_note):
            return nested_note
        preload_note = note_data.get("normalNotePreloadData") or {}
        if is_note_candidate(preload_note):
            return preload_note

    raise VideoSummaryError("未能从小红书页面中提取笔记内容。")


def is_note_candidate(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    return any(value.get(key) for key in ("noteId", "title", "desc", "video", "imageList"))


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


def image_urls(value: object) -> list[str]:
    urls: list[str] = []
    if not isinstance(value, list):
        return urls
    for item in value:
        if not isinstance(item, dict):
            continue
        preferred = None
        info_list = item.get("infoList")
        if isinstance(info_list, list):
            for info in info_list:
                if not isinstance(info, dict):
                    continue
                if info.get("imageScene") == "H5_DTL" and isinstance(info.get("url"), str):
                    preferred = info["url"]
                    break
        candidate = preferred or item.get("url")
        if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
            urls.append(candidate)
    return urls


def parse_note_id(url: str) -> str | None:
    match_obj = re.search(r"/(?:item|explore)/([a-fA-F0-9]+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None
