from __future__ import annotations

import gzip
import http.cookiejar
import json
import logging
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path
from typing import Any

from core import SubtitleLine, VideoSummaryError, clean_text
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    check_url_safety,
    decode_text_bytes,
    download_images_concurrent,
    read_limited_response_bytes,
    url_has_domain,
)
from core.ocr import ocr_images

from ..base import ContentInfo, ContentItem
from ..cookies import cookie_header
from ..htmlblocks import (
    blocks_to_sections,
    blocks_to_text,
    html_to_blocks,
    images_from_blocks,
)
from . import extract_script_json

logger = logging.getLogger(__name__)
MAX_PIN_OCR_IMAGES = 10

__all__ = [
    "match",
    "extract",
    "match_collection",
    "extract_collection",
]

COLLECTION_ITEMS_PAGE_SIZE = 20
COLLECTION_ITEMS_MAX = 500
COLLECTION_MAX_PAGES = 60
COLLECTION_MAX_DUP_PAGES = 3

_UDID_TTL = 3600
_UDID_CACHE: tuple[float, str] | None = None
_UDID_LOCK = threading.Lock()


def _upgrade_https(url: object) -> str | None:
    if isinstance(url, str):
        cleaned = url.strip()
        if cleaned.startswith("//"):
            return "https:" + cleaned
        if cleaned.startswith("http://"):
            return "https://" + cleaned[len("http://") :]
        return cleaned or None
    return None


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    return url_has_domain(url, "zhihu.com") and not host.startswith("link.")


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    html_content, final_url = fetch_page(url, raw_cookies)
    pin_id = parse_pin_id(final_url) or parse_pin_id(url)
    try:
        state = extract_initial_state(html_content)
    except VideoSummaryError:
        if not pin_id:
            raise
        state = {}
    entities = state.get("entities") or {}

    if pin_id:
        if entities.get("pins"):
            return extract_pin(state, final_url)
        return _extract_pin_via_api(pin_id, final_url, raw_cookies=raw_cookies)

    # Try Answer, then Article (Column), then Pin (Idea)
    if entities.get("answers"):
        return extract_answer(state, final_url)
    if entities.get("articles"):
        return extract_article(state, final_url)
    if entities.get("pins"):
        return extract_pin(state, final_url)

    raise VideoSummaryError("未能从知乎页面中提取到有效内容。目前仅支持回答（Answer）、专栏文章（Article）和想法（Pin）。")


def match_collection(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    return (
        url_has_domain(url, "zhihu.com")
        and not host.startswith("link.")
        and parse_collection_id(url) is not None
    )


def parse_collection_id(url: str) -> str | None:
    match_obj = re.search(r"/collection/(\d+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None


def extract_collection(url: str, raw_cookies: str | None = None) -> list[dict[str, Any]]:
    """List a 收藏夹 (collection)'s entries as flat {title, url, duration,
    thumbnail, platform} dicts, in the same shape `platforms.extractors.ytdlp
    .extract_playlist` uses -- so the resolve-and-pick-items UI can treat
    playlists and collections identically. Only answer/article entries are
    included since those are the only content types `extract()` can turn
    into a record; pin/zvideo entries are skipped.
    """
    collection_id = parse_collection_id(url)
    if not collection_id:
        raise VideoSummaryError("未能从链接中解析出知乎收藏夹 ID。")

    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    offset = 0
    page_no = 0
    consecutive_dup_pages = 0

    while len(items) < COLLECTION_ITEMS_MAX and page_no < COLLECTION_MAX_PAGES:
        page_no += 1
        api_url = (
            f"https://www.zhihu.com/api/v4/collections/{collection_id}/items"
            f"?offset={offset}&limit={COLLECTION_ITEMS_PAGE_SIZE}"
        )
        body, _ = fetch_page(api_url, raw_cookies)
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise VideoSummaryError("知乎收藏夹接口返回的不是有效 JSON，可能触发了反爬或需要登录。") from exc

        if not isinstance(payload, dict):
            raise VideoSummaryError("知乎收藏夹接口返回的数据格式不正确。")
        if "error" in payload:
            error_message = (payload["error"] or {}).get("message") or "未知错误"
            raise VideoSummaryError(f"知乎收藏夹接口返回错误: {error_message}")

        page_items = payload.get("data") or []
        if not page_items:
            break
        new_count = 0
        for raw_item in page_items:
            entry = collection_entry_from_item(raw_item)
            if entry and entry["url"] not in seen_urls:
                seen_urls.add(entry["url"])
                items.append(entry)
                new_count += 1
        if new_count == 0:
            consecutive_dup_pages += 1
            if consecutive_dup_pages >= COLLECTION_MAX_DUP_PAGES:
                break
        else:
            consecutive_dup_pages = 0

        paging = payload.get("paging") or {}
        if paging.get("is_end", True):
            break
        offset += COLLECTION_ITEMS_PAGE_SIZE
        time.sleep(0.3)

    return items


def collection_entry_from_item(raw_item: dict[str, Any]) -> dict[str, Any] | None:
    content = raw_item.get("content") or raw_item
    content_type = content.get("type")

    if content_type == "answer":
        question = content.get("question") or {}
        question_id = question.get("id") or content.get("question_id")
        answer_id = content.get("id")
        if not (question_id and answer_id):
            return None
        return {
            "title": clean_text(question.get("title") or content.get("excerpt") or "") or "知乎回答",
            "url": f"https://www.zhihu.com/question/{question_id}/answer/{answer_id}",
            "duration": None,
            "thumbnail": _upgrade_https(content.get("thumbnail")),
            "platform": "zhihu",
            "external_id": str(answer_id),
        }
    if content_type == "article":
        article_id = content.get("id")
        if not article_id:
            return None
        return {
            "title": clean_text(content.get("title") or "") or "知乎专栏",
            "url": f"https://zhuanlan.zhihu.com/p/{article_id}",
            "duration": None,
            "thumbnail": _upgrade_https(content.get("image_url")),
            "platform": "zhihu",
            "external_id": str(article_id),
        }
    # 想法(pin)/视频(zvideo)等类型目前没有对应的正文提取器，先跳过。
    return None


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        check_url_safety(target)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_page(url: str, raw_cookies: str | None = None) -> tuple[str, str]:
    global _UDID_CACHE
    check_url_safety(url)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Referer": "https://www.zhihu.com/",
        "Upgrade-Insecure-Requests": "1",
    }

    # Inject cookies from the unified source: the explicit arg, the runtime
    # store, or a per-platform / generic cookie file (Netscape or flat string).
    cookie_dict: dict[str, str] = {}
    cookie_str = cookie_header("zhihu", raw_cookies)
    if cookie_str:
        for chunk in cookie_str.split(";"):
            if "=" in chunk:
                name, _, value = chunk.partition("=")
                name = name.strip()
                if name:
                    cookie_dict[name] = value.strip()

    now = time.monotonic()
    if "d_c0" not in cookie_dict:
        with _UDID_LOCK:
            cached = _UDID_CACHE
            if cached and now - cached[0] < _UDID_TTL and cached[1]:
                cookie_dict["d_c0"] = cached[1]

    if cookie_dict:
        headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookie_dict.items())

    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(cj),
        _SafeRedirectHandler(),
    )

    # Step 1: Get anonymous d_c0 from /udid when not already present/cached.
    if "d_c0" not in cookie_dict:
        try:
            udid_req = urllib.request.Request("https://www.zhihu.com/udid", headers=headers, method="POST")
            opener.open(udid_req, timeout=10)
        except urllib.error.URLError:
            pass
        for cookie in cj:
            if cookie.name == "d_c0" and cookie.value:
                with _UDID_LOCK:
                    _UDID_CACHE = (now, cookie.value)
            cookie_dict.setdefault(cookie.name, cookie.value)
        if cookie_dict:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookie_dict.items())

    # Step 2: Fetch target URL
    request = urllib.request.Request(url, headers=headers)
    try:
        with opener.open(request, timeout=20) as response:
            final_url = response.geturl()
            check_url_safety(final_url)
            raw_bytes = read_limited_response_bytes(response, final_url, max_bytes=MAX_TEXT_FETCH_BYTES)
            data = decode_response_body(raw_bytes, response.headers.get("Content-Encoding"))
            return decode_text_bytes(data, response.headers.get_content_charset()), final_url
    except urllib.error.HTTPError as exc:
        body_bytes = read_limited_response_bytes(exc, url, max_bytes=MAX_TEXT_FETCH_BYTES)
        encoding = exc.headers.get("Content-Encoding") if exc.headers else None
        try:
            body_bytes = decode_response_body(body_bytes, encoding)
        except (zlib.error, OSError):
            pass
        charset = exc.headers.get_content_charset() if exc.headers else None
        body = decode_text_bytes(body_bytes, charset)
        if exc.code == 403 and "zh-zse-ck" in body:
            raise VideoSummaryError("抓取知乎页面失败: HTTP 403。当前网络触发了知乎 JS 反爬挑战，需要浏览器登录态或换网络后再试。") from exc
        raise VideoSummaryError(f"抓取知乎页面失败: HTTP {exc.code}。知乎可能需要登录态或触发了反爬验证。") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抓取知乎页面失败: {exc.reason}") from exc
    except VideoSummaryError:
        raise
    except Exception as exc:
        raise VideoSummaryError(f"抓取知乎页面失败: {exc}") from exc


def decode_response_body(data: bytes, encoding: str | None) -> bytes:
    if not encoding:
        return data
    encoding = encoding.lower()
    if encoding == "gzip":
        return gzip.decompress(data)
    if encoding == "deflate":
        try:
            return zlib.decompress(data)
        except zlib.error:
            return zlib.decompress(data, -zlib.MAX_WBITS)
    return data


def extract_initial_state(page_html: str) -> dict:
    # Try each known embedding prefix; for each, iterate over every
    # `</script>` boundary so JSON payloads containing the literal
    # string `</script>` (e.g. inside article content) are not
    # truncated prematurely.
    for prefix in (
        r'id="js-initialData" type="[^"]+">',
        r'window\.__INITIAL_STATE__\s*=\s*',
    ):
        data = extract_script_json(page_html, prefix)
        if not isinstance(data, dict):
            continue
        return data.get("initialState", {})
    raise VideoSummaryError("未能解析知乎页面信息，未找到 initialData 或 INITIAL_STATE。")


def extract_answer(state: dict, url: str) -> ContentItem:
    answers = (state.get("entities") or {}).get("answers") or {}
    if not answers:
        raise VideoSummaryError("知乎页面中未找到回答实体。")

    answer_id = parse_answer_id(url) or next(iter(answers))
    if answer_id not in answers:
        answer_id = next(iter(answers))
    answer = answers[answer_id]

    question = answer.get("question") or {}
    author_data = answer.get("author") or {}
    title = clean_text(question.get("title") or "") or "知乎回答"
    content_html = answer.get("content") or ""
    blocks = html_to_blocks(content_html)
    content_text = blocks_to_text(blocks)
    sections = blocks_to_sections(blocks)
    images = images_from_blocks(blocks)

    author = author_data.get("name")
    owner_pic = _upgrade_https(author_data.get("avatarUrl") or author_data.get("avatar_url"))
    pic = _upgrade_https(answer.get("thumbnail")) or (images[0] if images else None)

    info = ContentInfo(
        title=title,
        content_type="answer",
        external_id=str(answer_id),
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=None,
        pic=pic,
        embed_url=url,
        metadata={"answer_id": answer_id, "sections": sections},
    )

    return ContentItem(
        platform="zhihu",
        info=info,
        source_url=url,
        media_url=url,
        embed_url=url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=content_text)],
        transcript_source="text",
    )


def extract_article(state: dict, url: str) -> ContentItem:
    articles = (state.get("entities") or {}).get("articles") or {}
    if not articles:
        raise VideoSummaryError("知乎页面中未找到文章实体。")

    article_id = parse_article_id(url) or next(iter(articles))
    if article_id not in articles:
        article_id = next(iter(articles))
    article = articles[article_id]

    author_data = article.get("author") or {}
    title = clean_text(article.get("title") or "") or "知乎专栏"
    content_html = article.get("content") or ""
    blocks = html_to_blocks(content_html)
    content_text = blocks_to_text(blocks)
    sections = blocks_to_sections(blocks)
    images = images_from_blocks(blocks)

    author = author_data.get("name")
    owner_pic = _upgrade_https(author_data.get("avatarUrl") or author_data.get("avatar_url"))
    pic = _upgrade_https(article.get("titleImage") or article.get("image_url")) or (images[0] if images else None)

    info = ContentInfo(
        title=title,
        content_type="article",
        external_id=str(article_id),
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=None,
        pic=pic,
        metadata={"article_id": article_id, "sections": sections},
    )

    return ContentItem(
        platform="zhihu",
        info=info,
        source_url=url,
        media_url=url,
        embed_url=url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=content_text)],
        transcript_source="text",
    )


def _pin_content_to_blocks(pin: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    blocks: list[dict[str, Any]] = []
    images: list[str] = []

    raw_content = pin.get("content")
    if isinstance(raw_content, list):
        for entry in raw_content:
            if not isinstance(entry, dict):
                continue
            item_type = (entry.get("type") or "").lower()
            if item_type == "text":
                html_text = entry.get("content") or entry.get("ownText") or entry.get("own_text") or ""
                if isinstance(html_text, str) and html_text.strip():
                    blocks.extend(html_to_blocks(html_text))
            elif item_type == "image":
                src = _upgrade_https(
                    entry.get("originalUrl") or entry.get("original_url") or entry.get("url")
                )
                if src:
                    blocks.append({"type": "image", "src": src})
                    if src not in images:
                        images.append(src)
            elif item_type == "link":
                link_title = clean_text(str(entry.get("title") or ""))
                link_url = str(entry.get("url") or "").strip()
                text = f"{link_title}: {link_url}" if link_title and link_url else (link_title or link_url)
                if text:
                    blocks.append({"type": "text", "text": text})
    elif isinstance(raw_content, str) and raw_content.strip():
        blocks.extend(html_to_blocks(raw_content))

    content_html = pin.get("contentHtml") or pin.get("content_html")
    if not blocks and isinstance(content_html, str) and content_html.strip():
        blocks.extend(html_to_blocks(content_html))

    for src in images_from_blocks(blocks):
        if src not in images:
            images.append(src)
    return blocks, images


def _ocr_pin_images(images: list[str], referer: str) -> str:
    if not images:
        return ""
    safe_urls: list[str] = []
    for img_url in images[:MAX_PIN_OCR_IMAGES]:
        try:
            check_url_safety(img_url)
            safe_urls.append(img_url)
        except VideoSummaryError:
            continue
    if not safe_urls:
        return ""
    with tempfile.TemporaryDirectory(prefix="vidsight-zhihu-ocr-") as temp_dir:
        try:
            paths = download_images_concurrent(safe_urls, Path(temp_dir), max_workers=4, referer=referer)
            return ocr_images(paths) if paths else ""
        except Exception:
            logger.warning("Zhihu Pin OCR failed", exc_info=True)
            return ""


def _build_pin_item(pin: dict[str, Any], pin_id: str, url: str) -> ContentItem:
    author_data = pin.get("author") if isinstance(pin.get("author"), dict) else {}
    author = clean_text(str(author_data.get("name") or "")) or None
    owner_pic = _upgrade_https(author_data.get("avatarUrl") or author_data.get("avatar_url"))

    blocks, images = _pin_content_to_blocks(pin)

    origin = pin.get("originPin") or pin.get("origin_pin")
    if isinstance(origin, dict):
        orig_author_data = origin.get("author") if isinstance(origin.get("author"), dict) else {}
        orig_author = clean_text(str(orig_author_data.get("name") or ""))
        orig_blocks, orig_images = _pin_content_to_blocks(origin)
        orig_text = blocks_to_text(orig_blocks)
        if orig_text:
            prefix = f"转发 @{orig_author}: " if orig_author else "转发内容: "
            blocks.append({"type": "text", "text": prefix + orig_text})
        for src in orig_images:
            if src not in images:
                images.append(src)
                blocks.append({"type": "image", "src": src})

    content_text = blocks_to_text(blocks)
    if images and (len(content_text) < 120 or not content_text):
        ocr_text = _ocr_pin_images(images, referer=url)
        if ocr_text:
            blocks.append({"type": "ocr_text", "text": ocr_text})
            content_text = "\n\n".join(part for part in (content_text, ocr_text) if part).strip()

    if not content_text and not images:
        raise VideoSummaryError("知乎想法页面中未找到有效正文。")

    raw_title = clean_text(str(pin.get("excerptTitle") or pin.get("excerpt_title") or pin.get("title") or ""))
    title = raw_title or (content_text[:60].strip() if content_text else "") or (
        f"{author} 的知乎想法" if author else "知乎想法"
    )
    sections = blocks_to_sections(blocks)
    pic = images[0] if images else owner_pic

    info = ContentInfo(
        title=title,
        content_type="post",
        external_id=str(pin_id),
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=content_text[:200] if content_text else None,
        pic=pic,
        embed_url=url,
        metadata={"pin_id": str(pin_id), "sections": sections},
    )
    return ContentItem(
        platform="zhihu",
        info=info,
        source_url=url,
        media_url=url,
        embed_url=url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=content_text or title)],
        transcript_source="text",
        requires_asr=False,
    )


def extract_pin(state: dict, url: str) -> ContentItem:
    pins = (state.get("entities") or {}).get("pins") or {}
    if not pins:
        raise VideoSummaryError("知乎页面中未找到想法实体。")

    pin_id = parse_pin_id(url) or next(iter(pins))
    if pin_id not in pins:
        pin_id = next(iter(pins))
    pin = pins[pin_id]
    if not isinstance(pin, dict):
        raise VideoSummaryError("知乎想法数据格式不正确。")
    return _build_pin_item(pin, str(pin.get("id") or pin_id), url)


def _extract_pin_via_api(pin_id: str, page_url: str, raw_cookies: str | None = None) -> ContentItem:
    api_url = f"https://www.zhihu.com/api/v4/pins/{pin_id}"
    body, _ = fetch_page(api_url, raw_cookies)
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError("知乎想法接口返回的不是有效 JSON。") from exc
    if not isinstance(payload, dict) or "error" in payload:
        msg = ((payload.get("error") or {}).get("message") if isinstance(payload, dict) else None) or "未找到想法内容"
        raise VideoSummaryError(f"知乎想法接口返回错误: {msg}")
    return _build_pin_item(payload, str(payload.get("id") or pin_id), page_url)


def parse_answer_id(url: str) -> str | None:
    match_obj = re.search(r"/answer/(\d+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None


def parse_article_id(url: str) -> str | None:
    match_obj = re.search(r"/p/(\d+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None


def parse_pin_id(url: str) -> str | None:
    match_obj = re.search(r"/pin/(\d+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None
