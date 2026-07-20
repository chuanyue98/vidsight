from __future__ import annotations

import json
import logging
import re
import tempfile
import urllib.parse
from pathlib import Path

from core import SubtitleLine, VideoSummaryError, clean_text, fetch_text
from core.net import download_image
from core.ocr import ocr_images

from ..base import ContentInfo, ContentItem
from ..cookies import cookie_header

logger = logging.getLogger(__name__)

# Caps how many images from one note get OCR'd -- a note with an unusually
# large gallery shouldn't trigger unbounded sequential downloads + OCR calls.
MAX_OCR_IMAGES = 20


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
    # A video note is a timed medium ("video"), not a document ("note") — the
    # latter makes the frontend hide the player and treat it as image-text.
    info = ContentInfo(
        title=title,
        content_type="video" if video_url else "note",
        external_id=note_id,
        author=user.get("nickname"),
        owner=user.get("nickname"),
        owner_pic=upgrade_scheme(user.get("avatar")),
        description=desc or None,
        duration=video_duration(note.get("video")),
        embed_url=final_url,
        metadata={"note_id": note_id},
        pic=images[0] if images else None,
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

    # Image-text note (document): build ordered blocks so the photo carousel and
    # its caption render inline in the reading view instead of vanishing — the
    # workbench hides the flat image gallery for document-type content.
    blocks = build_blocks(desc, images)
    transcript = None
    transcript_source = None

    ocr_text = ""
    if images:
        ocr_images_urls = images[:MAX_OCR_IMAGES]
        if len(images) > MAX_OCR_IMAGES:
            logger.warning(
                "Note %s has %d images, only OCR-ing the first %d",
                note_id, len(images), MAX_OCR_IMAGES,
            )
        with tempfile.TemporaryDirectory(prefix="vidsight-xhs-ocr-") as temp_dir:
            try:
                image_paths = [download_image(url, Path(temp_dir)) for url in ocr_images_urls]
                ocr_text = ocr_images(image_paths)
            except Exception:
                logger.warning("OCR failed for note %s", note_id, exc_info=True)
                ocr_text = ""

    if ocr_text:
        blocks.append({"type": "ocr_text", "text": ocr_text})

    text_parts: list[str] = []
    if desc:
        if title:
            text_parts.append(title)
        text_parts.append(desc)
    if ocr_text:
        text_parts.append(ocr_text)

    if text_parts:
        text = "\n\n".join(text_parts).strip()
        transcript = [SubtitleLine(start=0, end=0, text=text)]
        transcript_source = "text"

    return ContentItem(
        platform="xiaohongshu",
        info=info,
        source_url=final_url,
        media_url=video_url or final_url,
        embed_url=final_url,
        images=images or None,
        blocks=blocks or None,
        transcript=transcript,
        transcript_source=transcript_source,
        requires_asr=False,
    )


def build_blocks(desc: str, images: list[str]) -> list[dict]:
    """Compose ordered blocks for an image-text note: photos first (as on the
    native carousel), then the caption split into paragraphs."""
    blocks: list[dict] = []
    for src in images:
        blocks.append({"type": "image", "src": src})
    for para in (desc or "").split("\n"):
        para = para.strip()
        if para:
            blocks.append({"type": "text", "text": para})
    return blocks


def fetch_page(url: str) -> tuple[str, str]:
    import urllib.request

    # Use a desktop UA: the mobile-web shell withholds note content (empty
    # noteData) for some feed-sourced links, while the desktop page embeds the
    # full INITIAL_STATE note detail.
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    cookies = cookie_header("xiaohongshu")
    if cookies:
        headers["Cookie"] = cookies
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = response.read()
            charset = response.headers.get_content_charset() or "utf-8"
            return data.decode(charset, errors="replace"), response.geturl()
    except urllib.error.URLError:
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
                # Serve over https so the browser doesn't block it as mixed content.
                return candidate.replace("http://", "https://", 1)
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


def video_duration(value: object) -> int | None:
    """Read the clip length (seconds) from ``video.capa.duration``."""
    if isinstance(value, dict):
        capa = value.get("capa")
        if isinstance(capa, dict):
            duration = capa.get("duration")
            if isinstance(duration, (int, float)) and duration > 0:
                return int(duration)
    return None


def image_urls(value: object) -> list[str]:
    urls: list[str] = []
    if not isinstance(value, list):
        return urls
    for item in value:
        if not isinstance(item, dict):
            continue
        candidate = pick_image_url(item)
        if candidate:
            urls.append(candidate)
    return urls


def upgrade_scheme(url: object) -> str | None:
    """Upgrade an http image URL to https so the browser does not block it as
    mixed content; xiaohongshu CDN URLs are served under both schemes."""
    if isinstance(url, str) and url.startswith(("http://", "https://")):
        return url.replace("http://", "https://", 1)
    return None


def pick_image_url(item: dict) -> str | None:
    """Resolve the best image URL across desktop and mobile page variants.

    Desktop notes expose ``urlDefault`` plus ``infoList`` scenes (``WB_DFT`` /
    ``WB_PRV``) with an empty top-level ``url``; mobile notes use ``H5_DTL`` and
    a populated ``url``. Prefer the highest-fidelity source available."""
    scene_url: dict[str, str] = {}
    info_list = item.get("infoList")
    if isinstance(info_list, list):
        for info in info_list:
            if isinstance(info, dict) and isinstance(info.get("url"), str):
                scene_url[info.get("imageScene")] = info["url"]

    candidates = [
        item.get("urlDefault"),
        item.get("url"),
        scene_url.get("WB_DFT"),
        scene_url.get("H5_DTL"),
        scene_url.get("WB_PRV"),
        *scene_url.values(),
    ]
    for candidate in candidates:
        upgraded = upgrade_scheme(candidate)
        if upgraded:
            return upgraded
    return None


def parse_note_id(url: str) -> str | None:
    match_obj = re.search(r"/(?:item|explore)/([a-fA-F0-9]+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None
