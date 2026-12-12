from __future__ import annotations

import logging
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core import SubtitleLine, VideoSummaryError, clean_text, fetch_text
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    check_url_safety,
    decode_text_bytes,
    download_image,
    read_limited_response_bytes,
    safe_urlopen,
    url_has_domain,
)
from core.ocr import ocr_images
from core.platform_errors import PlatformError

from ..base import ContentInfo, ContentItem
from ..cookies import cookie_header
from ..options import is_ocr_enabled
from . import extract_script_json

logger = logging.getLogger(__name__)

# Caps how many images from one note get OCR'd -- a note with an unusually
# large gallery shouldn't trigger unbounded sequential downloads + OCR calls.
MAX_OCR_IMAGES = 20

# Desktop UA returns the richest INITIAL_STATE (urlDefault + WB_DFT scenes), but
# anonymous requests for App-shared links get bounced to /login. The iOS share
# shell keeps serving the note to guests -- just with H5_* scenes.
_DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
_MOBILE_SHARE_PARAMS = {
    "app_platform": "ios",
    "app_version": "9.55",
    "xsec_source": "app_share",
    "type": "normal",
}


def match(url: str) -> bool:
    # xhslink.cn is the share host the App hands out on iOS ("复制链接" / 口令),
    # xhslink.com the older one; both 302 to the real note URL.
    return url_has_domain(url, "xiaohongshu.com", "xhslink.com", "xhslink.cn")


# 精确匹配纯主页（/user/profile/{userId} 或带尾斜杠）。从主页复制的单条
# 笔记链接形如 /user/profile/{userId}/{noteId}，必须走单条笔记解析。
_USER_PROFILE_RE = re.compile(r"/user/profile/[^/]+/?$")

# 链接中的 xsec_token 会过期：过期后小红书把页面重定向到登录/错误壳页。
_LOGIN_ERROR_HINT = (
    "小红书链接已失效或需要登录。请在浏览器中打开原页面，重新复制链接后再试"
    "（链接中的临时 token 会过期）。"
)


def _check_page_ok(final_url: str) -> None:
    """Raise a clear error when the request redirected to a login/error shell
    (expired xsec_token) instead of the real content page."""
    if _is_login_shell(final_url):
        raise PlatformError("login_required", _LOGIN_ERROR_HINT)


def extract(url: str) -> ContentItem:
    # User-profile pages list a user's notes but don't embed a single note's
    # content.  Handle them by returning a structured note list.
    if _USER_PROFILE_RE.search(urllib.parse.urlparse(url).path):
        return _extract_profile(url)

    page_html, final_url = fetch_page(url)
    _check_page_ok(final_url)

    # Share short links (xhslink.com) redirect to the real page; when the
    # redirect target is a user profile, route to the note-list extractor
    # instead of trying (and failing) to read a single note from it.
    if _USER_PROFILE_RE.search(urllib.parse.urlparse(final_url).path):
        return _extract_profile(final_url, page_html=page_html)

    state = extract_initial_state(page_html)
    note = extract_note(state)

    title = clean_text(note.get("title") or "") or "小红书笔记"
    desc_raw = note.get("desc") or ""
    desc = clean_text(desc_raw)
    user = note.get("user") if isinstance(note.get("user"), dict) else {}
    # Desktop INITIAL_STATE spells it ``nickname``; the App share shell uses
    # ``nickName`` -- accept either.
    nickname = user.get("nickname") or user.get("nickName")
    video_url = first_video_url(note.get("video"))
    images = image_urls(note.get("imageList"))
    note_id = str(note.get("noteId") or parse_note_id(url) or "xiaohongshu")
    # A video note is a timed medium ("video"), not a document ("note") — the
    # latter makes the frontend hide the player and treat it as image-text.
    info = ContentInfo(
        title=title,
        content_type="video" if video_url else "note",
        external_id=note_id,
        author=nickname,
        owner=nickname,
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
    blocks = build_blocks(desc_raw, images)
    transcript = None
    transcript_source = None

    ocr_text = ""
    if images and is_ocr_enabled():
        ocr_images_urls = images[:MAX_OCR_IMAGES]
        if len(images) > MAX_OCR_IMAGES:
            logger.warning(
                "Note %s has %d images, only OCR-ing the first %d",
                note_id, len(images), MAX_OCR_IMAGES,
            )
        with tempfile.TemporaryDirectory(prefix="vidsight-xhs-ocr-") as temp_dir:
            try:
                target_dir = Path(temp_dir)
                with ThreadPoolExecutor(max_workers=min(4, len(ocr_images_urls))) as pool:
                    image_paths = list(pool.map(lambda img_url: download_image(img_url, target_dir), ocr_images_urls))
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


def _extract_profile(url: str, page_html: str | None = None) -> ContentItem:
    """Extract a user profile page: user info + note list.

    The profile INITIAL_STATE embeds note cards under various keys.  We try
    several common paths and build a "profile" ContentItem whose *transcript*
    lists every visible note with a clickable link.

    ``page_html`` may be passed in when the caller already fetched the page
    (e.g. extract() followed a share short-link redirect to a profile) so the
    page isn't downloaded twice.
    """
    if page_html is None:
        page_html, final_url = fetch_page(url)
    else:
        final_url = url
    _check_page_ok(final_url)
    state = extract_initial_state(page_html)

    # ── user info ──────────────────────────────────────────────────────
    user_info = (
        (state.get("user") or {}).get("userPageData") or
        (state.get("user") or {}).get("userInfo") or
        state.get("userProfile") or
        {}
    )
    if not isinstance(user_info, dict):
        user_info = {}
    # The note list may be nested under different keys depending on the
    # page variant (web / mobile-web / SSR).
    user_data = user_info.get("basicInfo") if isinstance(user_info.get("basicInfo"), dict) else {}
    nickname = (
        user_data.get("nickname")
        or user_info.get("nickname")
        or "小红书用户"
    )
    avatar = upgrade_scheme(
        user_data.get("avatar")
        or user_info.get("avatar")
    )
    desc = clean_text(user_data.get("desc") or user_info.get("desc") or "")

    # ── note list ──────────────────────────────────────────────────────
    note_list = _find_note_list(state)

    # ── build transcript (plain text list of notes) ─────────────────────
    lines: list[str] = []
    if desc:
        lines.append(f"{nickname}：{desc}")
    else:
        lines.append(f"{nickname}的主页")
    lines.append("")  # blank separator
    lines.append(f"共 {len(note_list)} 条笔记：")
    lines.append("")
    for i, n in enumerate(note_list, 1):
        title = clean_text(n.get("title") or "无标题")
        note_id = n.get("noteId") or n.get("id") or ""
        link = f"https://www.xiaohongshu.com/explore/{note_id}" if note_id else ""
        tag = "📹" if n.get("type") == "video" else "📝"
        lines.append(f"{i}. {tag} {title}")
        if link:
            lines.append(f"   {link}")

    transcript_text = "\n".join(lines)

    # ── build blocks for the reading panel ──────────────────────────────
    blocks: list[dict] = []
    blocks.append({"type": "text", "text": f"👤 {nickname}"})
    if desc:
        blocks.append({"type": "text", "text": desc})
    blocks.append({"type": "text", "text": ""})
    blocks.append({"type": "text", "text": f"📋 共 {len(note_list)} 条笔记"})
    blocks.append({"type": "text", "text": ""})
    for i, n in enumerate(note_list, 1):
        title = clean_text(n.get("title") or "无标题")
        note_id = n.get("noteId") or n.get("id") or ""
        link = f"https://www.xiaohongshu.com/explore/{note_id}" if note_id else ""
        tag = "📹" if n.get("type") == "video" else "📝"
        # Add cover image block if available
        cover = n.get("cover") or n.get("imageList")
        if isinstance(cover, list) and cover:
            first_img = cover[0]
            if isinstance(first_img, dict):
                img_url = pick_image_url(first_img)
                if img_url:
                    blocks.append({"type": "image", "src": img_url})
        blocks.append({"type": "text", "text": f"{i}. {tag} {title}"})
        if link:
            blocks.append({"type": "text", "text": f"   链接：{link}"})

    info = ContentInfo(
        title=f"{nickname}的主页",
        content_type="profile",
        external_id=urllib.parse.urlparse(final_url).path.rstrip("/").split("/")[-1],
        author=nickname,
        owner=nickname,
        owner_pic=avatar,
        description=desc or None,
        embed_url=final_url,
        metadata={"note_count": len(note_list)},
        pic=avatar,
    )

    return ContentItem(
        platform="xiaohongshu",
        info=info,
        source_url=final_url,
        media_url=final_url,
        embed_url=final_url,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=transcript_text)],
        transcript_source="text",
        requires_asr=False,
    )


def extract_profile_note_list(url: str) -> tuple[str, list[dict]]:
    """Fetch a profile URL (following redirects) and return the cleaned note list.

    Used by the playlist resolver to power the note-list picker without
    building a full ContentItem.  Raises VideoSummaryError when the page has
    no embedded note list (e.g. an anti-bot wall).
    """
    page_html, final_url = fetch_page(url)
    _check_page_ok(final_url)
    state = extract_initial_state(page_html)
    return final_url, _find_note_list(state)


def _find_note_list(state: dict) -> list[dict]:
    """Walk common INITIAL_STATE paths to locate the user's note list."""
    # Path 1: state.user.userPageData.notes
    user_page = state.get("user") or {}
    if isinstance(user_page, dict):
        page_data = user_page.get("userPageData")
        if isinstance(page_data, dict):
            notes = page_data.get("notes") or page_data.get("noteList")
            if isinstance(notes, list):
                return _clean_note_list(notes)

    # Path 2: state.user.notes (flat)
    if isinstance(user_page, dict):
        notes = user_page.get("notes") or user_page.get("noteList")
        if isinstance(notes, list):
            return _clean_note_list(notes)

    # Path 3: state.note.noteList / state.note.noteDetailMap (profile-adjacent)
    note_section = state.get("note") or {}
    if isinstance(note_section, dict):
        note_list = note_section.get("noteList")
        if isinstance(note_list, list):
            return _clean_note_list(note_list)
        detail_map = note_section.get("noteDetailMap")
        if isinstance(detail_map, dict):
            notes = [v.get("note") for v in detail_map.values() if isinstance(v, dict)]
            notes = [n for n in notes if isinstance(n, dict)]
            if notes:
                return _clean_note_list(notes)

    # Path 4: state.userProfile
    profile = state.get("userProfile") or {}
    if isinstance(profile, dict):
        notes = profile.get("notes") or profile.get("noteList")
        if isinstance(notes, list):
            return _clean_note_list(notes)

    return []


def _clean_note_list(notes: list) -> list[dict]:
    """Normalise note dicts to a uniform shape (noteId, title, type, cover)."""
    cleaned: list[dict] = []
    for n in notes:
        if not isinstance(n, dict):
            continue
        note_id = n.get("noteId") or n.get("id") or n.get("note_id")
        if not note_id:
            continue
        # Normalise cover: may be a list of image dicts, a single image dict, or a URL string.
        cover_raw = n.get("cover") or n.get("imageList")
        cover = cover_raw
        if isinstance(cover_raw, list) and cover_raw:
            cover = cover_raw  # keep as-is; _extract_profile handles it
        elif isinstance(cover_raw, dict):
            cover = [cover_raw]
        elif isinstance(cover_raw, str):
            cover = [{"urlDefault": cover_raw}]  # wrap for pick_image_url
        note_type = n.get("type")
        if not note_type:
            note_type = "video" if "video" in n else "note"
        cleaned.append({
            "noteId": str(note_id),
            "title": n.get("title") or n.get("displayTitle") or "",
            "type": note_type,
            "cover": cover,
        })
    return cleaned


def build_blocks(desc: str, images: list[str]) -> list[dict]:
    """Compose ordered blocks for an image-text note: photos first (as on the
    native carousel), then the caption split into paragraphs."""
    blocks: list[dict] = []
    for src in images:
        blocks.append({"type": "image", "src": src})
    for para in (desc or "").split("\n"):
        cleaned_para = clean_text(para)
        if cleaned_para:
            blocks.append({"type": "text", "text": cleaned_para})
    return blocks


def fetch_page(url: str) -> tuple[str, str]:
    check_url_safety(url)
    # Use a desktop UA: the mobile-web shell withholds note content (empty
    # noteData) for some feed-sourced links, while the desktop page embeds the
    # full INITIAL_STATE note detail.
    desktop = None
    final_url = url
    try:
        desktop = _fetch_html(url, _DESKTOP_UA)
        page_html, final_url = desktop
        if _page_has_note(page_html, final_url):
            return desktop
    except urllib.error.URLError:
        pass

    # App-shared links can render in the mobile shell even when desktop hits a login page.
    target = _note_url_from_login(final_url) or _note_url_from_login(url)
    candidates = [_with_mobile_params(target), target, url] if target else [url]
    for candidate in dict.fromkeys(candidates):
        try:
            mobile_html, mobile_final = _fetch_html(candidate, _MOBILE_UA)
        except urllib.error.URLError:
            continue
        if _page_has_note(mobile_html, mobile_final):
            return mobile_html, mobile_final

    return desktop if desktop is not None else (fetch_text(url), url)


def _fetch_html(url: str, user_agent: str) -> tuple[str, str]:
    headers = {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    check_url_safety(url)
    if not match(url):
        raise VideoSummaryError("无效的小红书页面地址。")
    cookie_domains = ("xiaohongshu.com",)
    if url_has_domain(url, *cookie_domains) and (cookies := cookie_header("xiaohongshu")):
        headers["Cookie"] = cookies
    request = urllib.request.Request(url, headers=headers)
    with safe_urlopen(request, timeout=20, cookie_domains=cookie_domains) as response:
        final_url = response.geturl()
        check_url_safety(final_url)
        if not match(final_url):
            raise VideoSummaryError("小红书页面跳转到了非小红书网站。")
        data = read_limited_response_bytes(response, final_url, max_bytes=MAX_TEXT_FETCH_BYTES)
        return decode_text_bytes(data, response.headers.get_content_charset()), final_url


def _is_login_shell(url: str) -> bool:
    path = urllib.parse.urlparse(url).path
    return "website-login" in path or path.startswith("/login")


def _page_has_note(page_html: str, final_url: str) -> bool:
    if _is_login_shell(final_url):
        return False
    try:
        state = extract_initial_state(page_html)
        if not _USER_PROFILE_RE.search(urllib.parse.urlsplit(final_url).path):
            extract_note(state)
    except (VideoSummaryError, AttributeError, TypeError):
        return False
    return True


def _note_url_from_login(final_url: str) -> str | None:
    """Resolve a login page's note destination within Xiaohongshu."""
    query = urllib.parse.parse_qs(urllib.parse.urlparse(final_url).query)
    for value in query.get("redirectPath", []):
        try:
            target = urllib.parse.urljoin(final_url, value)
            path = urllib.parse.urlsplit(target).path
        except ValueError:
            continue
        if url_has_domain(target, "xiaohongshu.com") and ("/item/" in path or "/explore/" in path):
            return target
    return None


def _with_mobile_params(url: str) -> str:
    """Stamp the App-share query params the iOS shell needs to render a note."""
    parts = urllib.parse.urlsplit(url)
    query = dict(urllib.parse.parse_qsl(parts.query))
    query.update(_MOBILE_SHARE_PARAMS)
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def extract_initial_state(page_html: str) -> dict:
    def _normalize(raw: str) -> str:
        return re.sub(r"(?<=[:\[,])\s*undefined(?=\s*[,}\]])", "null", raw)
    data = extract_script_json(
        page_html,
        r"window\.__INITIAL_STATE__\s*=\s*",
        raw_processor=_normalize,
    )
    if not isinstance(data, dict) or not data:
        raise VideoSummaryError("未能解析小红书页面信息，未找到 INITIAL_STATE。")
    return data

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
    path = urllib.parse.urlparse(url).path
    match_obj = re.search(r"/(?:item|explore)/([a-fA-F0-9]+)", path) or re.search(
        r"/user/profile/[^/]+/([a-fA-F0-9]+)", path
    )
    return match_obj.group(1) if match_obj else None
