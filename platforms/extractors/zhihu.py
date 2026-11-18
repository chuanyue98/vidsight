from __future__ import annotations

import gzip
import http.cookiejar
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any

from core import SubtitleLine, VideoSummaryError, clean_text
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    check_url_safety,
    decode_text_bytes,
    read_limited_response_bytes,
    url_has_domain,
)

from ..base import ContentInfo, ContentItem
from ..cookies import cookie_header
from ..htmlblocks import (
    blocks_to_sections,
    blocks_to_text,
    html_to_blocks,
    images_from_blocks,
)
from . import extract_script_json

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
    if isinstance(url, str) and url.startswith("http://"):
        return "https://" + url[len("http://") :]
    return url if isinstance(url, str) and url else None


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    return url_has_domain(url, "zhihu.com") and not host.startswith("link.")


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    html_content, final_url = fetch_page(url, raw_cookies)
    state = extract_initial_state(html_content)
    entities = state.get("entities") or {}

    # Try to extract Answer first, then Article (Column)
    if entities.get("answers"):
        return extract_answer(state, final_url)
    if entities.get("articles"):
        return extract_article(state, final_url)

    raise VideoSummaryError("未能从知乎页面中提取到有效内容。目前仅支持回答（Answer）和专栏文章（Article）。")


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
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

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


def parse_answer_id(url: str) -> str | None:
    match_obj = re.search(r"/answer/(\d+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None


def parse_article_id(url: str) -> str | None:
    match_obj = re.search(r"/p/(\d+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None
