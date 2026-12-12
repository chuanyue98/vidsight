from __future__ import annotations

import html
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any

from core import (
    USER_AGENT,
    MissingSubtitleError,
    SubtitleLine,
    VideoSummaryError,
    clean_text,
    fetch_text,
    normalize_url,
)
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    SafeRedirectHandler,
    check_url_safety,
    decode_text_bytes,
    read_limited_response_bytes,
    safe_urlopen,
)

from ..base import ContentInfo, ContentItem
from ..cookies import cookie_header
from ..htmlblocks import (
    blocks_to_sections,
    blocks_to_text,
    html_to_blocks,
    images_from_blocks,
)
from ..media_helpers import extract_meta_content, maybe_ocr_images, upgrade_https
from . import extract_script_json

logger = logging.getLogger(__name__)

MAX_OCR_IMAGES = 10
_LRC_TIMESTAMP_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_TITLE_TAG_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)


_ORIG_FETCH_TEXT = fetch_text
_meta_content = extract_meta_content
_upgrade_https = upgrade_https


class _Redirected(Exception):
    def __init__(self, url: str):
        self.url = url


class _CaptureRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise _Redirected(newurl)


class _SafeRedirectHandler(SafeRedirectHandler):
    def __init__(self) -> None:
        super().__init__(cookie_domains=("bilibili.com",))


class _ElementExtractor(HTMLParser):
    """Extract inner HTML of the first element matching a tag/id/class selector."""

    def __init__(self, *, tag: str | None = None, elem_id: str | None = None, class_name: str | None = None) -> None:
        super().__init__(convert_charrefs=False)
        self._target_tag = tag
        self._target_id = elem_id
        self._target_class = class_name
        self._depth = 0
        self._found = False
        self._parts: list[str] = []

    def _matches(self, tag: str, attrs: list[tuple[str, str | None]]) -> bool:
        if self._target_tag and tag.lower() != self._target_tag:
            return False
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if self._target_id and attr_map.get("id") != self._target_id:
            return False
        if self._target_class:
            classes = attr_map.get("class", "").split()
            if self._target_class not in classes:
                return False
        return True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if self._depth > 0:
            self._parts.append(self.get_starttag_text() or f"<{tag}>")
            if lower not in _VOID_TAGS:
                self._depth += 1
            return
        if not self._found and self._matches(lower, attrs):
            self._found = True
            self._depth = 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._depth > 0:
            self._parts.append(self.get_starttag_text() or f"<{tag}/>")

    def handle_endtag(self, tag: str) -> None:
        if self._depth <= 0 or tag.lower() in _VOID_TAGS:
            return
        self._depth -= 1
        if self._depth > 0:
            self._parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._depth > 0:
            self._parts.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._depth > 0:
            self._parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._depth > 0:
            self._parts.append(f"&#{name};")

    def html(self) -> str:
        return "".join(self._parts).strip()


def _extract_element_html(page_html: str, *, tag: str | None = None, elem_id: str | None = None, class_name: str | None = None) -> str:
    parser = _ElementExtractor(tag=tag, elem_id=elem_id, class_name=class_name)
    parser.feed(page_html)
    parser.close()
    return parser.html()


def _cookie_headers(raw_cookies: str | None) -> dict[str, str] | None:
    cookies = cookie_header("bilibili", raw_cookies)
    return {"Cookie": cookies} if cookies else None


def _safe_fetch_text_with_url(
    url: str,
    referer: str = "",
    headers: dict[str, str] | None = None,
) -> tuple[str, str]:
    check_url_safety(url)
    if fetch_text is not _ORIG_FETCH_TEXT:
        if headers:
            return fetch_text(url, referer=referer, headers=headers), url
        return fetch_text(url, referer=referer), url

    all_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/json,text/plain,*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if referer:
        all_headers["Referer"] = referer
    if headers:
        all_headers.update(headers)
    request = urllib.request.Request(url, headers=all_headers)
    try:
        with safe_urlopen(request, timeout=20, cookie_domains=("bilibili.com",)) as response:
            final_url = response.geturl()
            check_url_safety(final_url)
            data = read_limited_response_bytes(response, final_url, max_bytes=MAX_TEXT_FETCH_BYTES)
            charset = response.headers.get_content_charset() or "utf-8"
            return decode_text_bytes(data, charset), final_url
    except VideoSummaryError:
        raise
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"请求失败: HTTP {exc.code} {url}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"请求失败: {exc.reason} {url}") from exc
    except (TimeoutError, OSError) as exc:
        raise VideoSummaryError(f"请求失败: {exc} {url}") from exc


def _safe_fetch_text(
    url: str,
    referer: str = "",
    headers: dict[str, str] | None = None,
) -> str:
    return _safe_fetch_text_with_url(url, referer=referer, headers=headers)[0]


def _fetch_text_with_url_optional_cookies(
    url: str,
    referer: str = "",
    raw_cookies: str | None = None,
) -> tuple[str, str]:
    headers = _cookie_headers(raw_cookies) if _is_bilibili(url) else None
    return _safe_fetch_text_with_url(url, referer=referer, headers=headers)


def _fetch_text_optional_cookies(
    url: str,
    referer: str = "",
    raw_cookies: str | None = None,
) -> str:
    return _fetch_text_with_url_optional_cookies(url, referer=referer, raw_cookies=raw_cookies)[0]


def _fetch_json(url: str, referer: str = "", raw_cookies: str | None = None) -> dict:
    """Fetch a URL and parse JSON, raising VideoSummaryError on decode failure."""
    try:
        headers = _cookie_headers(raw_cookies) if _is_bilibili(url) else None
        raw = _safe_fetch_text(url, referer=referer, headers=headers)
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError(f"Bilibili 接口返回了无效的 JSON 数据: {exc}") from exc


def resolve_b23_short_url(url: str) -> str:
    """Resolve a b23.tv short link to its canonical bilibili URL."""
    opener = urllib.request.build_opener(_CaptureRedirect)
    current = url
    for _ in range(3):
        check_url_safety(current)
        request = urllib.request.Request(current, headers={"User-Agent": USER_AGENT})
        try:
            with opener.open(request, timeout=15):
                return current
        except _Redirected as exc:
            next_url = urllib.parse.urljoin(current, exc.url)
            check_url_safety(next_url)
            current = next_url
            if not _is_b23(current):
                return current
        except urllib.error.URLError as exc:
            raise VideoSummaryError(f"b23.tv 短链解析失败: {exc.reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise VideoSummaryError(f"b23.tv 短链解析失败: {exc}") from exc
    return current


def _host(url: str) -> str:
    try:
        return (urllib.parse.urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _parsed_scheme_and_host(url: str) -> tuple[str, str]:
    try:
        parsed = urllib.parse.urlparse(url)
        return parsed.scheme.lower(), (parsed.hostname or "").lower()
    except ValueError:
        return "", ""


def _is_b23(url: str) -> bool:
    scheme, _ = _parsed_scheme_and_host(url)
    host = _host(url)
    return scheme in ("http", "https") and (host == "b23.tv" or host.endswith(".b23.tv"))


def _is_bilibili(url: str) -> bool:
    scheme, _ = _parsed_scheme_and_host(url)
    host = _host(url)
    return scheme in ("http", "https") and (host == "bilibili.com" or host.endswith(".bilibili.com"))


def _parse_column_id(url: str) -> str | None:
    match_obj = re.search(r"/read/(?:cv|mobile/)(\d+)", urllib.parse.urlparse(url).path, re.I)
    return match_obj.group(1) if match_obj else None


def _parse_dynamic_id(url: str) -> str | None:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if host == "t.bilibili.com":
        match_obj = re.match(r"^/(\d+)", parsed.path)
        return match_obj.group(1) if match_obj else None
    match_obj = re.search(r"/opus/(\d+)", parsed.path, re.I)
    return match_obj.group(1) if match_obj else None


def _parse_audio_id(url: str) -> str | None:
    match_obj = re.search(r"/audio/au(\d+)", urllib.parse.urlparse(url).path, re.I)
    return match_obj.group(1) if match_obj else None


def _is_bangumi_url(url: str) -> bool:
    return bool(re.search(r"/bangumi/play/(?:ep|ss)\d+", urllib.parse.urlparse(url).path, re.I))


def choose_page(pages: list[dict], requested_page: int | None) -> dict:
    if not pages:
        raise VideoSummaryError("未找到视频分 P 信息。")
    if requested_page is None:
        return pages[0]
    for page in pages:
        if int(page.get("page", 0)) == requested_page:
            return page
    raise VideoSummaryError(f"未找到第 {requested_page} P。")


def canonical_bilibili_url(video_id: str, requested_page: int | None) -> str:
    url = f"https://www.bilibili.com/video/{video_id}/"
    if requested_page is not None:
        url += "?" + urllib.parse.urlencode({"p": requested_page})
    return url


def parse_bilibili_url(url: str) -> tuple[str, int | None]:
    url = normalize_url(url)
    # Validate the host (not a substring) before making the outbound resolve
    # request, so a URL like https://attacker.com/b23.tv/ can't trigger SSRF.
    if _is_b23(url):
        url = resolve_b23_short_url(url)
    parsed = urllib.parse.urlparse(url)
    query = urllib.parse.parse_qs(parsed.query)
    requested_page = None
    if "p" in query and query["p"]:
        try:
            requested_page = int(query["p"][0])
        except ValueError:
            pass

    match_obj = re.search(r"/video/(BV[a-zA-Z0-9]+|av\d+)", parsed.path, re.I)
    if not match_obj:
        raise VideoSummaryError("当前只支持形如 https://www.bilibili.com/video/BV... 的链接。")
    vid = match_obj.group(1)
    canonical_id = ("BV" + vid[2:]) if vid.lower().startswith("bv") else vid.lower()
    return canonical_id, requested_page


def get_bilibili_info(video_id: str, requested_page: int | None, *, raw_cookies: str | None = None) -> ContentInfo:
    params = {"bvid": video_id}
    if video_id.lower().startswith("av"):
        params = {"aid": video_id[2:]}
    api = "https://api.bilibili.com/x/web-interface/view?" + urllib.parse.urlencode(params)
    payload = _fetch_json(api, referer="https://www.bilibili.com/", raw_cookies=raw_cookies)
    if payload.get("code") != 0:
        raise VideoSummaryError(f"视频信息接口返回错误: {payload.get('message') or payload.get('code')}")

    video = payload.get("data") or {}
    pages = video.get("pages") or []
    page = choose_page(pages, requested_page)

    bvid = video.get("bvid") or video_id
    owner = None
    owner_pic = None
    if isinstance(video.get("owner"), dict):
        owner = video["owner"].get("name")
        owner_pic = _upgrade_https(video["owner"].get("face"))

    # Bilibili-specific identifiers (bvid/aid/cid/page) live in metadata so
    # ContentInfo stays platform-agnostic; the subtitle/embed helpers read them.
    return ContentInfo(
        title=html.unescape(video.get("title") or "未命名视频"),
        content_type="video",
        external_id=bvid,
        author=owner,
        owner=owner,
        owner_pic=owner_pic,
        description=html.unescape(video.get("desc") or "") or None,
        pic=_upgrade_https(video.get("pic")),
        duration=page.get("duration") or video.get("duration"),
        metadata={
            "bvid": bvid,
            "aid": video.get("aid"),
            "cid": int(page.get("cid") or 0),
            "page_no": int(page.get("page") or 1),
            "page_title": html.unescape(page.get("part") or "") or None,
        },
    )


def get_subtitle_url(info: ContentInfo, *, raw_cookies: str | None = None) -> str:
    meta = info.metadata or {}
    bvid, aid, cid = meta.get("bvid"), meta.get("aid"), meta.get("cid")
    if not bvid or not aid or not cid:
        raise VideoSummaryError("缺少 Bilibili 视频标识符 (bvid/aid/cid)。")
    # x/player/v2 (and its wbi/v2 successor) only list subtitles for logged-in
    # callers now; the danmaku view endpoint still returns the same
    # data.subtitle block anonymously.
    api = "https://api.bilibili.com/x/v2/dm/view?" + urllib.parse.urlencode(
        {"type": 1, "oid": cid, "pid": aid}
    )
    payload = _fetch_json(api, referer=f"https://www.bilibili.com/video/{bvid}", raw_cookies=raw_cookies)
    if payload.get("code") != 0:
        raise VideoSummaryError(f"字幕接口返回错误: {payload.get('message') or payload.get('code')}")

    raw_data = payload.get("data")
    data_obj = raw_data if isinstance(raw_data, dict) else {}
    subtitle_obj = data_obj.get("subtitle") if isinstance(data_obj.get("subtitle"), dict) else {}
    subtitles = subtitle_obj.get("subtitles") or []
    if not subtitles:
        raise MissingSubtitleError("该视频没有公开字幕。")

    # Uploader-made Chinese CC first, then the AI-generated Chinese track.
    by_lan = {str(sub.get("lan") or "").lower(): sub for sub in subtitles}
    preferred = next(
        (by_lan[lan] for lan in ("zh-cn", "zh-hans", "zh", "ai-zh") if lan in by_lan),
        subtitles[0],
    )
    subtitle_url = preferred.get("subtitle_url")
    if not subtitle_url:
        raise VideoSummaryError("字幕列表存在，但没有可下载的字幕地址。")
    if subtitle_url.startswith("//"):
        subtitle_url = "https:" + subtitle_url
    elif subtitle_url.startswith("http://"):
        subtitle_url = "https://" + subtitle_url[len("http://"):]
    return subtitle_url


def load_bilibili_subtitles(info: ContentInfo, *, raw_cookies: str | None = None) -> list[SubtitleLine]:
    bvid = (info.metadata or {}).get("bvid")
    subtitle_url = get_subtitle_url(info, raw_cookies=raw_cookies)
    payload = _fetch_json(subtitle_url, referer=f"https://www.bilibili.com/video/{bvid}", raw_cookies=raw_cookies)
    lines = []
    for item in payload.get("body") or []:
        text = clean_text(str(item.get("content") or ""))
        if text:
            lines.append(
                SubtitleLine(
                    start=float(item.get("from") or 0),
                    end=float(item.get("to") or 0),
                    text=text,
                )
            )
    if not lines:
        raise VideoSummaryError("字幕文件为空。")
    return lines


def video_embed_url(info: ContentInfo) -> str:
    if info.embed_url:
        return info.embed_url
    meta = info.metadata or {}
    bvid = meta.get("bvid")
    if not bvid:
        raise VideoSummaryError("无法生成嵌入链接：缺少 bvid。")
    query = urllib.parse.urlencode({"bvid": bvid, "page": max(1, meta.get("page_no") or 1)})
    return f"https://player.bilibili.com/player.html?{query}"


def _ocr_image_urls(images: list[str], *, referer: str) -> str:
    return maybe_ocr_images(images, max_images=MAX_OCR_IMAGES, referer=referer)


def _upgrade_block_images(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for block in blocks:
        if block.get("type") == "image" and isinstance(block.get("src"), str):
            block["src"] = _upgrade_https(block["src"]) or block["src"]
    return blocks


def _opus_paragraphs_to_blocks(paragraphs: list[Any]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for para in paragraphs:
        if not isinstance(para, dict):
            continue
        para_type = para.get("para_type")
        if para_type == 2:
            pics = ((para.get("pic") or {}).get("pics")) or []
            for pic in pics:
                if isinstance(pic, dict):
                    src = _upgrade_https(pic.get("url"))
                    if src:
                        blocks.append({"type": "image", "src": src})
            continue
        nodes = ((para.get("text") or {}).get("nodes")) or []
        parts: list[str] = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            word = (node.get("word") or {}).get("words")
            if isinstance(word, str):
                parts.append(word)
            elif isinstance((node.get("rich") or {}).get("text"), str):
                parts.append(node["rich"]["text"])
        text = clean_text("".join(parts))
        if not text:
            continue
        if para_type == 3:
            blocks.append({"type": "heading", "level": 2, "text": text})
        else:
            blocks.append({"type": "text", "text": text})
    return blocks


def _check_access_prompt(text: str) -> None:
    if re.match(
        r"^(?:哔哩哔哩[-_ ]*)?(?:安全验证|访问验证|人机验证|请完成(?:安全)?验证|验证中心|验证码|captcha)(?:$|后|[\s，。！_\-])",
        text,
        re.I,
    ):
        raise VideoSummaryError("Bilibili 要求安全验证，未取得公开正文。")
    if re.match(r"^(?:请先登录|登录后(?:才能|可)?(?:查看|阅读)|登录[-_ ]*哔哩哔哩)", text):
        raise VideoSummaryError("Bilibili 需要登录，未取得公开正文。")


def _check_page_access(page_html: str) -> None:
    if re.search(r"window\._riskdata_\s*=", page_html):
        raise VideoSummaryError("Bilibili 要求安全验证，未取得公开正文。")
    title = _TITLE_TAG_RE.search(page_html)
    if title:
        _check_access_prompt(clean_text(title.group(1)))


def _public_page_state(page_html: str) -> dict:
    _check_page_access(page_html)
    state = extract_script_json(page_html, r"window\.__INITIAL_STATE__\s*=\s*")
    return state if isinstance(state, dict) else {}


def _extract_opus_from_html(
    page_html: str, state: dict, expected_id: str | None
) -> tuple[str | None, str | None, str, list[dict[str, Any]]]:
    """Only content modules and the rendered body contain the actual post."""
    author: str | None = None
    owner_pic: str | None = None
    title = ""
    blocks: list[dict[str, Any]] = []
    detail = state.get("detail") if isinstance(state.get("detail"), dict) else {}
    page_id = detail.get("id_str") or detail.get("id")
    if expected_id and page_id and str(page_id) != expected_id:
        raise VideoSummaryError("Bilibili Opus 正文与请求的动态 ID 不匹配。")
    for mod in detail.get("modules") or []:
        if not isinstance(mod, dict):
            continue
        if mod.get("module_type") == "MODULE_TYPE_BLOCKED" or mod.get("module_blocked") is not None:
            raise VideoSummaryError("Bilibili 拒绝访问，未取得公开正文。")
        if isinstance(mod.get("module_author"), dict):
            author = clean_text(str(mod["module_author"].get("name") or "")) or author
            owner_pic = _upgrade_https(mod["module_author"].get("face")) or owner_pic
        if isinstance(mod.get("module_title"), dict):
            title = clean_text(str(mod["module_title"].get("text") or "")) or title
        if isinstance(mod.get("module_content"), dict):
            blocks.extend(_opus_paragraphs_to_blocks(mod["module_content"].get("paragraphs") or []))

    if not blocks:
        body_html = _extract_element_html(page_html, class_name="opus-module-content")
        if body_html:
            blocks = _upgrade_block_images(html_to_blocks(body_html))
    _check_access_prompt(blocks_to_text(blocks))
    return author, owner_pic, title or clean_text(_meta_content(page_html, "og:title") or ""), blocks


def _fetch_opus_body(opus_id: str) -> tuple[str | None, str | None, str, list[dict[str, Any]]]:
    url = f"https://www.bilibili.com/opus/{opus_id}"
    page_html, final_url = _safe_fetch_text_with_url(url, referer="https://www.bilibili.com/")
    state = _public_page_state(page_html)
    if not _is_bilibili(final_url) or _parse_dynamic_id(final_url) != opus_id:
        raise VideoSummaryError("Bilibili Opus 跳转目标与请求的动态不匹配。")
    return _extract_opus_from_html(page_html, state, opus_id)


def _column_opus_id(final_url: str, page_html: str, read_info: dict) -> str | None:
    if opus_id := _parse_dynamic_id(final_url):
        return opus_id
    opus = read_info.get("opus") if isinstance(read_info.get("opus"), dict) else {}
    opus_id = str(read_info.get("opus_id") or opus.get("opus_id") or opus.get("id") or "")
    if re.fullmatch(r"[1-9][0-9]*", opus_id):
        return opus_id
    # Read only the numeric destination of explicit public Opus redirects.
    redirect = re.search(
        r'''<script\b[^>]*>\s*(?:window\.)?location(?:(?:\.href)?\s*=|\.replace\s*\()\s*["']([^"']+)''',
        page_html,
        re.I,
    )
    for target in (_meta_content(page_html, "og:url"), redirect and redirect.group(1)):
        if target and (match := re.fullmatch(
            r"(?:(?:https?:)?//(?:www\.)?bilibili\.com)?/opus/([0-9]+)/?(?:[?#].*)?", target, re.I
        )):
            return match.group(1)
    return None


def _extract_column(cv_id: str, raw_cookies: str | None = None) -> ContentItem:
    canonical_url = f"https://www.bilibili.com/read/cv{cv_id}"
    page_html, final_url = _fetch_text_with_url_optional_cookies(
        canonical_url, referer="https://www.bilibili.com/", raw_cookies=raw_cookies
    )

    if not _is_bilibili(final_url):
        raise VideoSummaryError("Bilibili 专栏跳转目标无效。")
    state = _public_page_state(page_html)
    read_info = state.get("readInfo") if isinstance(state.get("readInfo"), dict) else {}
    opus_id = _column_opus_id(final_url, page_html, read_info)

    title = clean_text(str(read_info.get("title") or _meta_content(page_html, "og:title") or ""))
    if not title:
        title_match = _TITLE_TAG_RE.search(page_html)
        title = clean_text(title_match.group(1)) if title_match else ""

    author_obj = read_info.get("author") if isinstance(read_info.get("author"), dict) else {}
    author = clean_text(str(author_obj.get("name") or _meta_content(page_html, "author") or "")) or None
    owner_pic = _upgrade_https(author_obj.get("face"))
    summary = clean_text(str(read_info.get("summary") or _meta_content(page_html, "og:description") or "")) or None
    banner = _upgrade_https(
        read_info.get("banner_url")
        or ((read_info.get("image_urls") or [None])[0] if isinstance(read_info.get("image_urls"), list) else None)
        or _meta_content(page_html, "og:image")
    )

    # A redirected page can contain an unrelated <article> before the Opus body.
    blocks: list[dict[str, Any]] = []
    if opus_id or state.get("detail") or "opus-module-content" in page_html:
        op_author, op_pic, op_title, blocks = _extract_opus_from_html(page_html, state, opus_id)
        author = op_author or author
        owner_pic = op_pic or owner_pic
        title = op_title or title

    if not blocks:
        opus = read_info.get("opus") if isinstance(read_info.get("opus"), dict) else {}
        content = opus.get("content") if isinstance(opus.get("content"), dict) else {}
        blocks = _opus_paragraphs_to_blocks(content.get("paragraphs") or [])
    if not blocks and isinstance(read_info.get("content"), str):
        blocks = _upgrade_block_images(html_to_blocks(read_info["content"]))
    if opus_id and (not blocks or blocks_to_text(blocks) == summary):
        op_author, op_pic, op_title, blocks = _fetch_opus_body(opus_id)
        final_url = f"https://www.bilibili.com/opus/{opus_id}"
        author = op_author or author
        owner_pic = op_pic or owner_pic
        title = op_title or title
    if not blocks and opus_id:
        dyn_item = _extract_dynamic(opus_id, raw_cookies=raw_cookies, from_column=True)
        if not dyn_item.info.description or dyn_item.info.description == summary:
            raise VideoSummaryError(f"未能从 Bilibili 专栏 cv{cv_id} 提取到公开全文。")
        dyn_item.info.content_type = "article"
        dyn_item.info.external_id = f"cv{cv_id}"
        # The feed can provide a short caption even when the article page is
        # empty. Keep it for adapter callers, never publish it as a column body.
        dyn_item.info.metadata.update(cv_id=cv_id, sections=blocks_to_sections(dyn_item.blocks or []), preview_only=True)
        return dyn_item
    if not blocks:
        body_html = (
            _extract_element_html(page_html, elem_id="read-article-holder")
            or _extract_element_html(page_html, class_name="article-holder")
            or _extract_element_html(page_html, tag="article")
        )
        if body_html:
            blocks = _upgrade_block_images(html_to_blocks(body_html))

    images = images_from_blocks(blocks)
    content_text = blocks_to_text(blocks)
    _check_access_prompt(content_text)
    if summary and content_text == summary:
        raise VideoSummaryError(f"未能从 Bilibili 专栏 cv{cv_id} 提取到摘要以外的正文。")
    if not content_text and images:
        ocr_text = _ocr_image_urls(images, referer=final_url)
        if ocr_text:
            blocks.append({"type": "ocr_text", "text": ocr_text})
            content_text = ocr_text

    if not blocks or (not content_text and not images):
        raise VideoSummaryError(f"未能从 Bilibili 专栏 cv{cv_id} 提取到正文内容。")

    title = title or f"Bilibili 专栏 cv{cv_id}"
    sections = blocks_to_sections(blocks)
    info = ContentInfo(
        title=title,
        content_type="article",
        external_id=f"cv{cv_id}",
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=summary,
        pic=banner or (images[0] if images else None),
        embed_url=final_url,
        metadata={"cv_id": cv_id, "sections": sections},
    )
    return ContentItem(
        platform="bilibili",
        info=info,
        source_url=final_url,
        media_url=final_url,
        embed_url=final_url,
        images=images or None,
        blocks=blocks,
        transcript=[SubtitleLine(start=0, end=0, text=content_text or info.title)],
        transcript_source="text",
        requires_asr=False,
    )


def _extract_dynamic_item_fields(
    item: dict[str, Any],
) -> tuple[str | None, str | None, str, list[str], list[str], list[str] | None]:
    """Return author, avatar, title, text, images and previews to reject.

    A preview list, even an empty one, requires an independent Opus body.
    """
    modules = item.get("modules") if isinstance(item.get("modules"), dict) else {}
    author_mod = modules.get("module_author") if isinstance(modules.get("module_author"), dict) else {}
    author = clean_text(str(author_mod.get("name") or "")) or None
    owner_pic = _upgrade_https(author_mod.get("face"))

    dyn_mod = modules.get("module_dynamic") if isinstance(modules.get("module_dynamic"), dict) else {}
    major = dyn_mod.get("major") if isinstance(dyn_mod.get("major"), dict) else {}
    desc = dyn_mod.get("desc") if isinstance(dyn_mod.get("desc"), dict) else {}

    title = ""
    text_parts: list[str] = []
    images: list[str] = []

    desc_text = clean_text(str(desc.get("text") or ""))
    if desc_text:
        text_parts.append(desc_text)

    needs_body = item.get("type") == "DYNAMIC_TYPE_ARTICLE" or bool(major.get("article"))
    complete_caption = ""
    opus = major.get("opus") if isinstance(major.get("opus"), dict) else {}
    if opus:
        title = clean_text(str(opus.get("title") or ""))
        summary = opus.get("summary") if isinstance(opus.get("summary"), dict) else {}
        summary_text = clean_text(str(summary.get("text") or ""))
        if (
            opus.get("fold_action")
            or opus.get("is_long")
            or summary.get("is_truncated")
            or summary_text.endswith(("…", "...", "展开全文", "查看全文"))
        ):
            needs_body = True
        elif not needs_body and len(summary_text) >= 200:
            # A 237-character preview can lack fold controls. Require a separate
            # body even when the API explicitly says this caption is complete.
            needs_body = True
            if summary.get("is_truncated") is False:
                complete_caption = summary_text
        if summary_text and summary_text not in text_parts:
            text_parts.append(summary_text)
        for pic in opus.get("pics") or []:
            if isinstance(pic, dict):
                src = _upgrade_https(pic.get("url"))
                if src and src not in images:
                    images.append(src)

    draw = major.get("draw") if isinstance(major.get("draw"), dict) else {}
    for draw_item in draw.get("items") or []:
        if isinstance(draw_item, dict):
            src = _upgrade_https(draw_item.get("src"))
            if src and src not in images:
                images.append(src)

    for key in ("archive", "article"):
        card = major.get(key) if isinstance(major.get(key), dict) else {}
        if card:
            card_title = clean_text(str(card.get("title") or ""))
            card_desc = clean_text(str(card.get("desc") or ""))
            if not title and card_title:
                title = card_title
            if card_title and card_title not in text_parts:
                text_parts.append(card_title)
            if card_desc and card_desc not in text_parts:
                text_parts.append(card_desc)
            cover = _upgrade_https(card.get("cover"))
            if cover and cover not in images:
                images.append(cover)
            for cover_url in card.get("covers") or []:
                upgraded = _upgrade_https(cover_url)
                if upgraded and upgraded not in images:
                    images.append(upgraded)

    previews = [part for part in text_parts if part != complete_caption] if needs_body else None
    return author, owner_pic, title, text_parts, images, previews


def _extract_dynamic(
    dyn_id: str, raw_cookies: str | None = None, *, from_column: bool = False
) -> ContentItem:
    canonical_url = f"https://www.bilibili.com/opus/{dyn_id}"
    api_url = (
        "https://api.bilibili.com/x/polymer/web-dynamic/v1/detail?"
        + urllib.parse.urlencode({"id": dyn_id, "features": "itemOpusStyle"})
    )

    try:
        payload = _fetch_json(api_url, referer="https://www.bilibili.com/", raw_cookies=raw_cookies)
    except VideoSummaryError as exc:
        if isinstance(exc.__cause__, json.JSONDecodeError):
            _check_page_access(exc.__cause__.doc)
        if isinstance(exc.__cause__, urllib.error.HTTPError) and exc.__cause__.code in (401, 403, 412, 429):
            raise
        payload = {}
    if payload.get("code") in (-352, -412):
        raise VideoSummaryError("Bilibili 要求安全验证，未取得公开正文。")
    if payload.get("code") == -101:
        raise VideoSummaryError("Bilibili 需要登录，未取得公开正文。")
    data = payload.get("data")
    item_data = data.get("item") if payload.get("code") == 0 and isinstance(data, dict) else None
    if not isinstance(item_data, dict):
        item_data = {}
    if item_data.get("id_str") and str(item_data["id_str"]) != dyn_id:
        raise VideoSummaryError("Bilibili 接口返回的动态 ID 不匹配。")

    author, owner_pic, title, text_parts, images, previews = _extract_dynamic_item_fields(item_data)
    ordered_blocks: list[dict[str, Any]] = []
    if not item_data or previews is not None:
        # A column shell has already tried the public Opus page once.
        if from_column:
            raise VideoSummaryError(f"未能从 Bilibili Opus {dyn_id} 提取到公开全文。")
        op_author, op_pic, op_title, ordered_blocks = _fetch_opus_body(dyn_id)
        page_text = [b["text"] for b in ordered_blocks if b.get("text")]
        if previews is not None and (not page_text or blocks_to_text(ordered_blocks) in previews):
            raise VideoSummaryError(f"未能从 Bilibili Opus {dyn_id} 提取到公开全文。")
        author = op_author or author
        owner_pic = op_pic or owner_pic
        title = op_title or title
        text_parts = page_text
        page_images = images_from_blocks(ordered_blocks)
        images = page_images + [src for src in images if src not in page_images]

    orig = item_data.get("orig")
    if isinstance(orig, dict):
        orig_author, _, orig_title, orig_texts, orig_images, _ = _extract_dynamic_item_fields(orig)
        if orig_title and not title:
            title = orig_title
        if orig_texts:
            prefix = f"转发 @{orig_author}: " if orig_author else "转发内容: "
            forwarded = prefix + "\n".join(orig_texts)
            text_parts.append(forwarded)
            if ordered_blocks:
                ordered_blocks.append({"type": "text", "text": forwarded})
        for src in orig_images:
            if src not in images:
                images.append(src)

    raw_text = "\n\n".join(part for part in text_parts if part).strip()
    if not ordered_blocks:
        _check_access_prompt(raw_text)
    if ordered_blocks:
        blocks = ordered_blocks
        existing_images = set(images_from_blocks(blocks))
        blocks.extend({"type": "image", "src": src} for src in images if src not in existing_images)
    else:
        blocks = []
        for src in images:
            blocks.append({"type": "image", "src": src})
        for para in raw_text.splitlines():
            cleaned = clean_text(para)
            if cleaned:
                blocks.append({"type": "text", "text": cleaned})

    ocr_text = ""
    if not from_column and images and (len(raw_text) < 120 or len(images) > 1 or not raw_text):
        ocr_text = _ocr_image_urls(images, referer=canonical_url)
        if ocr_text:
            blocks.append({"type": "ocr_text", "text": ocr_text})

    full_text = "\n\n".join(part for part in (raw_text, ocr_text) if part).strip()
    if not full_text and not images:
        raise VideoSummaryError(f"未能从 Bilibili 动态 {dyn_id} 提取到有效内容。")

    if not title:
        title = (raw_text[:60].strip() if raw_text else "") or (
            f"{author} 的 Bilibili 动态" if author else f"Bilibili 动态 {dyn_id}"
        )

    content_type = "note" if images else "post"
    info = ContentInfo(
        title=title,
        content_type=content_type,
        external_id=dyn_id,
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=raw_text or None,
        pic=images[0] if images else owner_pic,
        embed_url=canonical_url,
        metadata={"dynamic_id": dyn_id},
    )
    return ContentItem(
        platform="bilibili",
        info=info,
        source_url=canonical_url,
        media_url=canonical_url,
        embed_url=canonical_url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=full_text or title)],
        transcript_source="text",
        requires_asr=False,
    )


def _parse_audio_lyric(raw_lyric: str) -> list[SubtitleLine]:
    entries: list[tuple[float, str]] = []
    plain_lines: list[str] = []
    for raw_line in raw_lyric.splitlines():
        stamps = list(_LRC_TIMESTAMP_RE.finditer(raw_line))
        if not stamps:
            cleaned = clean_text(raw_line)
            if cleaned:
                plain_lines.append(cleaned)
            continue
        text = clean_text(_LRC_TIMESTAMP_RE.sub("", raw_line))
        for stamp in stamps:
            minutes, seconds, frac = int(stamp.group(1)), int(stamp.group(2)), stamp.group(3) or "0"
            start = minutes * 60 + seconds + int(frac.ljust(3, "0")) / 1000
            entries.append((start, text))
    if entries:
        entries.sort(key=lambda item: item[0])
        lines: list[SubtitleLine] = []
        for idx, (start, text) in enumerate(entries):
            if not text:
                continue
            end = entries[idx + 1][0] if idx + 1 < len(entries) else start
            lines.append(SubtitleLine(start=start, end=end, text=text))
        return lines
    if plain_lines:
        return [SubtitleLine(start=0, end=0, text="\n".join(plain_lines))]
    return []


def _extract_audio(au_id: str, raw_cookies: str | None = None) -> ContentItem:
    canonical_url = f"https://www.bilibili.com/audio/au{au_id}"
    info_api = f"https://www.bilibili.com/audio/music-service-c/web/song/info?sid={au_id}"
    payload = _fetch_json(info_api, referer=canonical_url, raw_cookies=raw_cookies)
    if payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
        raise VideoSummaryError(
            f"Bilibili 音频接口返回错误: {payload.get('msg') or payload.get('message') or payload.get('code')}"
        )

    song = payload["data"]
    title = clean_text(str(song.get("title") or "")) or f"Bilibili 音频 au{au_id}"
    author = clean_text(str(song.get("author") or song.get("uname") or "")) or None
    cover = _upgrade_https(song.get("cover"))
    raw_duration = song.get("duration")
    duration = int(raw_duration) if isinstance(raw_duration, (int, float)) and raw_duration > 0 else None
    intro = clean_text(str(song.get("intro") or "")) or None

    media_url = canonical_url
    url_payload: dict[str, Any] = {}
    try:
        url_api = (
            f"https://www.bilibili.com/audio/music-service-c/web/url?sid={au_id}&privilege=2&quality=2"
        )
        url_payload = _fetch_json(url_api, referer=canonical_url, raw_cookies=raw_cookies)
    except VideoSummaryError:
        url_payload = {}
    url_data = url_payload.get("data") if isinstance(url_payload.get("data"), dict) else {}
    cdns = url_data.get("cdns") or []
    if isinstance(cdns, list) and cdns:
        candidate = _upgrade_https(cdns[0])
        if candidate:
            check_url_safety(candidate)
            media_url = candidate

    lines: list[SubtitleLine] | None = None
    lyric_url = _upgrade_https(song.get("lyric"))
    if lyric_url:
        try:
            check_url_safety(lyric_url)
            lyric_raw = _fetch_text_optional_cookies(lyric_url, referer=canonical_url)
            parsed_lines = _parse_audio_lyric(lyric_raw)
            if parsed_lines:
                lines = parsed_lines
        except VideoSummaryError:
            lines = None

    info = ContentInfo(
        title=title,
        content_type="audio",
        external_id=f"au{au_id}",
        author=author,
        owner=author,
        description=intro,
        pic=cover,
        duration=duration,
        embed_url=canonical_url,
        metadata={"au_id": au_id},
    )
    return ContentItem(
        platform="bilibili",
        info=info,
        source_url=canonical_url,
        media_url=media_url,
        embed_url=canonical_url,
        transcript=lines,
        transcript_source="lyric" if lines else None,
        requires_asr=not bool(lines),
    )


def _extract_bangumi(url: str) -> ContentItem:
    from . import ytdlp

    item = ytdlp.extract(url)
    item.platform = "bilibili"
    return item


def _extract_video(url: str, *, raw_cookies: str | None = None) -> ContentItem:
    video_id, requested_page = parse_bilibili_url(url)
    source_url = canonical_bilibili_url(video_id, requested_page)
    info = get_bilibili_info(video_id, requested_page, raw_cookies=raw_cookies)
    embed_url = video_embed_url(info)
    info.embed_url = embed_url
    try:
        lines = load_bilibili_subtitles(info, raw_cookies=raw_cookies)
    except MissingSubtitleError:
        lines = None
    except VideoSummaryError:
        logger.debug("Unable to load subtitles for Bilibili video %s", video_id)
        lines = None

    return ContentItem(
        platform="bilibili",
        info=info,
        source_url=source_url,
        media_url=source_url,
        embed_url=embed_url,
        transcript=lines,
        transcript_source="subtitle" if lines else None,
        requires_asr=not lines,
    )


def match(url: str) -> bool:
    if _is_b23(url):
        return True
    if _is_bilibili(url):
        return (
            "/video/" in urllib.parse.urlparse(url).path
            or _parse_column_id(url) is not None
            or _parse_dynamic_id(url) is not None
            or _parse_audio_id(url) is not None
            or _is_bangumi_url(url)
        )
    return False


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    normalized = normalize_url(url)
    check_url_safety(normalized)
    target_url = resolve_b23_short_url(normalized) if _is_b23(normalized) else normalized
    check_url_safety(target_url)
    if not _is_bilibili(target_url):
        raise VideoSummaryError("短链跳转目标不是有效的 Bilibili 页面。")

    cv_id = _parse_column_id(target_url)
    if cv_id:
        return _extract_column(cv_id, raw_cookies=raw_cookies)

    dyn_id = _parse_dynamic_id(target_url)
    if dyn_id:
        return _extract_dynamic(dyn_id, raw_cookies=raw_cookies)

    au_id = _parse_audio_id(target_url)
    if au_id:
        return _extract_audio(au_id, raw_cookies=raw_cookies)

    if _is_bangumi_url(target_url):
        return _extract_bangumi(target_url)

    return _extract_video(target_url, raw_cookies=raw_cookies)
