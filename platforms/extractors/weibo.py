from __future__ import annotations

import gzip
import html as html_module
import json
import logging
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zlib
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from core import USER_AGENT, SubtitleLine, VideoSummaryError, clean_text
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

MAX_OCR_IMAGES = 10
_RESERVED_PATHS = frozenset(
    {"u", "n", "p", "login", "signup", "tv", "ttarticle", "ajax", "static", "favicon.ico", "hot", "search"}
)
_NON_STATUS_TABS = frozenset({"profile", "followers", "following", "album", "super", "article"})
_BR_RE = re.compile(r"<br\s*/?>", re.I)
_META_TAG_RE = re.compile(r"<meta\b([^>]*)>", re.I)
_META_KEY_RE = re.compile(r"""(?:property|name)\s*=\s*(?:["']([^"']+)["']|([^\s>]+))""", re.I)
_META_CONTENT_RE = re.compile(r"""content\s*=\s*(?:["']([^"']*)["']|([^\s>]+))""", re.I)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        check_url_safety(target)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _DivClassExtractor(HTMLParser):
    def __init__(self, class_name: str) -> None:
        super().__init__(convert_charrefs=False)
        self._class_name = class_name
        self._depth = 0
        self._found = False
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if self._depth > 0:
            self._parts.append(self.get_starttag_text() or f"<{tag}>")
            if lower not in _VOID_TAGS:
                self._depth += 1
            return
        if not self._found:
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            if self._class_name in attr_map.get("class", "").split():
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


def _upgrade_https(url: object) -> str | None:
    if isinstance(url, str):
        cleaned = url.strip()
        if cleaned.startswith("//"):
            return "https:" + cleaned
        if cleaned.startswith("http://"):
            return "https://" + cleaned[len("http://") :]
        return cleaned or None
    return None


def _meta_content(page_html: str, key_name: str) -> str | None:
    target = key_name.lower()
    for match_obj in _META_TAG_RE.finditer(page_html):
        attrs = match_obj.group(1)
        key_match = _META_KEY_RE.search(attrs)
        if not key_match:
            continue
        key = (key_match.group(1) or key_match.group(2) or "").strip().lower()
        if key != target:
            continue
        content_match = _META_CONTENT_RE.search(attrs)
        if content_match:
            raw = content_match.group(1) if content_match.group(1) is not None else content_match.group(2)
            return html_module.unescape(raw or "").strip() or None
    return None


def _decode_body(data: bytes, encoding: str | None) -> bytes:
    if not encoding:
        return data
    enc = encoding.lower().strip()
    if enc == "gzip":
        return gzip.decompress(data)
    if enc == "deflate":
        try:
            return zlib.decompress(data)
        except zlib.error:
            return zlib.decompress(data, -zlib.MAX_WBITS)
    return data


def _http_request(
    url: str,
    *,
    referer: str = "https://m.weibo.cn/",
    raw_cookies: str | None = None,
    extra_headers: dict[str, str] | None = None,
    data: bytes | None = None,
) -> tuple[str, str]:
    check_url_safety(url)
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/html, application/xhtml+xml, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Referer": referer,
    }
    cookies = cookie_header("weibo", raw_cookies)
    if cookies:
        headers["Cookie"] = cookies
    if extra_headers:
        headers.update(extra_headers)

    opener = urllib.request.build_opener(_SafeRedirectHandler())
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with opener.open(req, timeout=20) as resp:
            final_url = resp.geturl()
            check_url_safety(final_url)
            raw_bytes = read_limited_response_bytes(resp, final_url, max_bytes=MAX_TEXT_FETCH_BYTES)
            decoded = _decode_body(raw_bytes, resp.headers.get("Content-Encoding"))
            return decode_text_bytes(decoded, resp.headers.get_content_charset()), final_url
    except VideoSummaryError:
        raise
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"微博请求失败: HTTP {exc.code}（可能需要登录 Cookie 或已触发反爬）") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"微博请求失败: {exc.reason}") from exc
    except (TimeoutError, OSError, zlib.error) as exc:
        raise VideoSummaryError(f"微博请求失败: {exc}") from exc


def _fetch_json(
    url: str,
    *,
    referer: str = "https://m.weibo.cn/",
    raw_cookies: str | None = None,
    extra_headers: dict[str, str] | None = None,
    data: bytes | None = None,
) -> dict[str, Any]:
    text, _ = _http_request(
        url, referer=referer, raw_cookies=raw_cookies, extra_headers=extra_headers, data=data
    )
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError("微博接口返回的不是有效 JSON（可能需要登录 Cookie）。") from exc
    if not isinstance(payload, dict):
        raise VideoSummaryError("微博接口返回的数据格式不正确。")
    return payload


def parse_weibo_target(url: str) -> tuple[str, str] | None:
    """Return (kind, identifier) for supported Weibo URLs: article, video, or status."""
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    query = urllib.parse.parse_qs(parsed.query)

    # Toutiao Article
    m = re.search(r"/article/m/show/id/([A-Za-z0-9:_]+)", path)
    if m:
        return "article", m.group(1)
    if "/ttarticle/" in path:
        if query.get("id"):
            return "article", query["id"][0]
        frag_match = re.search(r"id=([A-Za-z0-9:_]+)|/id/([A-Za-z0-9:_]+)", parsed.fragment or "")
        if frag_match:
            return "article", frag_match.group(1) or frag_match.group(2)

    # Video Weibo
    m = re.search(r"/tv/show/([^/?#]+)", path)
    if m:
        return "video", m.group(1)
    if host.startswith("video.") and path.rstrip("/") == "/show" and query.get("fid"):
        return "video", query["fid"][0]

    # Status / Detail
    m = re.search(r"/(?:detail|status|statuses)/([A-Za-z0-9]+)", path)
    if m:
        return "status", m.group(1)

    parts = [seg for seg in path.split("/") if seg]
    if len(parts) >= 2 and parts[0] not in _RESERVED_PATHS:
        seg = parts[1]
        if seg.isdigit() or (
            parts[0].isdigit()
            and re.fullmatch(r"[A-Za-z0-9]{7,16}", seg)
            and seg.lower() not in _NON_STATUS_TABS
        ):
            return "status", seg

    return None


def match(url: str) -> bool:
    return url_has_domain(url, "weibo.com", "weibo.cn") and parse_weibo_target(url) is not None


def _html_lines_to_paragraphs(raw_html: str) -> list[str]:
    text_with_breaks = _BR_RE.sub("\n", raw_html or "")
    lines: list[str] = []
    for line in text_with_breaks.splitlines():
        cleaned = clean_text(line)
        if cleaned:
            lines.append(cleaned)
    return lines


def _ocr_image_urls(images: list[str], referer: str) -> str:
    if not images:
        return ""
    safe_urls: list[str] = []
    for img_url in images[:MAX_OCR_IMAGES]:
        try:
            check_url_safety(img_url)
            safe_urls.append(img_url)
        except VideoSummaryError:
            continue
    if not safe_urls:
        return ""
    with tempfile.TemporaryDirectory(prefix="vidsight-weibo-ocr-") as temp_dir:
        try:
            paths = download_images_concurrent(safe_urls, Path(temp_dir), max_workers=4, referer=referer)
            return ocr_images(paths) if paths else ""
        except Exception:
            logger.warning("Weibo OCR failed", exc_info=True)
            return ""


def _extract_article(article_id: str, raw_cookies: str | None = None) -> ContentItem:
    canonical_url = f"https://card.weibo.com/article/m/show/id/{article_id}"
    api_url = f"https://card.weibo.com/article/m/aj/detail?id={urllib.parse.quote(article_id)}"

    data: dict[str, Any] = {}
    try:
        payload = _fetch_json(
            api_url,
            referer=canonical_url,
            raw_cookies=raw_cookies,
            extra_headers={"X-Requested-With": "XMLHttpRequest"},
        )
        if isinstance(payload.get("data"), dict):
            data = payload["data"]
    except VideoSummaryError:
        data = {}

    title = clean_text(str(data.get("title") or ""))
    content_html = str(data.get("content") or "")
    summary = clean_text(str(data.get("summary") or "")) or None
    cover = _upgrade_https(data.get("cover_img") or data.get("image"))
    userinfo = data.get("userinfo") if isinstance(data.get("userinfo"), dict) else {}
    author = clean_text(str(userinfo.get("screen_name") or "")) or None
    owner_pic = _upgrade_https(userinfo.get("avatar_hd") or userinfo.get("profile_image_url"))

    if not content_html.strip():
        page_html, final_url = _http_request(
            canonical_url, referer="https://weibo.com/", raw_cookies=raw_cookies
        )
        canonical_url = final_url
        if not title:
            title = clean_text(str(_meta_content(page_html, "og:title") or ""))
        if not title:
            title_match = _TITLE_RE.search(page_html)
            title = clean_text(title_match.group(1)) if title_match else ""
        if not summary:
            summary = _meta_content(page_html, "og:description")
        if not cover:
            cover = _upgrade_https(_meta_content(page_html, "og:image"))
        for cls in ("WB_editor_iframe_new", "article-content", "f-art"):
            parser = _DivClassExtractor(cls)
            parser.feed(page_html)
            parser.close()
            snippet = parser.html()
            if snippet:
                content_html = snippet
                break
        if not content_html.strip():
            render_data = extract_script_json(page_html, r"\$render_data\s*=\s*")
            if isinstance(render_data, dict):
                article_obj = render_data.get("article") or render_data.get("data") or {}
                if isinstance(article_obj, dict):
                    content_html = str(article_obj.get("content") or "")
                    title = title or clean_text(str(article_obj.get("title") or ""))

    blocks = html_to_blocks(content_html) if content_html.strip() else []
    for block in blocks:
        if block.get("type") == "image" and isinstance(block.get("src"), str):
            block["src"] = _upgrade_https(block["src"]) or block["src"]

    images = images_from_blocks(blocks)
    content_text = blocks_to_text(blocks)
    if not content_text and images:
        ocr_text = _ocr_image_urls(images, referer=canonical_url)
        if ocr_text:
            blocks.append({"type": "ocr_text", "text": ocr_text})
            content_text = ocr_text

    if not content_text and not images:
        raise VideoSummaryError("未能从微博头条文章提取到正文内容。")

    title = title or f"微博文章 {article_id}"
    sections = blocks_to_sections(blocks)
    info = ContentInfo(
        title=title,
        content_type="article",
        external_id=article_id,
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=summary,
        pic=cover or (images[0] if images else None),
        embed_url=canonical_url,
        metadata={"article_id": article_id, "sections": sections},
    )
    return ContentItem(
        platform="weibo",
        info=info,
        source_url=canonical_url,
        media_url=canonical_url,
        embed_url=canonical_url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=content_text or title)],
        transcript_source="text",
        requires_asr=False,
    )


def _pick_best_video_url(page_info: dict[str, Any]) -> str | None:
    urls = page_info.get("urls") if isinstance(page_info.get("urls"), dict) else {}
    media_info = page_info.get("media_info") if isinstance(page_info.get("media_info"), dict) else {}
    candidates = [
        urls.get("mp4_720p_mp4"),
        urls.get("mp4_hd_mp4"),
        urls.get("mp4_ld_mp4"),
        media_info.get("mp4_720p_mp4"),
        media_info.get("mp4_hd_mp4"),
        media_info.get("stream_url_hd"),
        media_info.get("stream_url"),
        media_info.get("mp4_sd_url"),
        media_info.get("h5_url"),
    ]
    # Named quality map (e.g. from weibo.com/tv/api/component: {"超清 720p": ...})
    for key in ("超清 720p", "高清 480p", "标清 360p"):
        if key in urls:
            candidates.insert(0, urls[key])
    for candidate in candidates:
        upgraded = _upgrade_https(candidate)
        if upgraded and upgraded.startswith(("http://", "https://")):
            check_url_safety(upgraded)
            return upgraded
    return None


def _extract_tv_video(fid: str, raw_cookies: str | None = None) -> ContentItem:
    canonical_url = f"https://weibo.com/tv/show/{fid}"
    api_url = f"https://weibo.com/tv/api/component?page={urllib.parse.quote('/tv/show/' + fid)}"
    body = urllib.parse.urlencode({"data": json.dumps({"Component_Play_Playinfo": {"oid": fid}})}).encode("utf-8")

    playinfo: dict[str, Any] = {}
    try:
        payload = _fetch_json(
            api_url,
            referer=canonical_url,
            raw_cookies=raw_cookies,
            extra_headers={"Content-Type": "application/x-www-form-urlencoded"},
            data=body,
        )
        playinfo = ((payload.get("data") or {}).get("Component_Play_Playinfo")) or {}
    except VideoSummaryError:
        playinfo = {}

    if isinstance(playinfo, dict) and playinfo:
        video_url = _pick_best_video_url(playinfo)
        if video_url:
            title = clean_text(str(playinfo.get("title") or "")) or f"微博视频 {fid}"
            author = clean_text(str(playinfo.get("author") or "")) or None
            cover = _upgrade_https(playinfo.get("cover_image"))
            avatar = _upgrade_https(playinfo.get("avatar"))
            raw_duration = playinfo.get("duration")
            duration = int(raw_duration) if isinstance(raw_duration, (int, float)) and raw_duration > 0 else None
            info = ContentInfo(
                title=title,
                content_type="video",
                external_id=fid,
                author=author,
                owner=author,
                owner_pic=avatar,
                description=clean_text(str(playinfo.get("text") or "")) or None,
                pic=cover,
                duration=duration,
                embed_url=canonical_url,
                metadata={"fid": fid},
            )
            return ContentItem(
                platform="weibo",
                info=info,
                source_url=canonical_url,
                media_url=video_url,
                embed_url=canonical_url,
                requires_asr=True,
            )

    page_html, final_url = _http_request(canonical_url, referer="https://weibo.com/", raw_cookies=raw_cookies)
    og_video = _upgrade_https(_meta_content(page_html, "og:video") or _meta_content(page_html, "og:video:url"))
    if og_video:
        check_url_safety(og_video)
    title = clean_text(str(_meta_content(page_html, "og:title") or "")) or f"微博视频 {fid}"
    cover = _upgrade_https(_meta_content(page_html, "og:image"))
    desc = clean_text(str(_meta_content(page_html, "og:description") or "")) or None

    if not og_video:
        raise VideoSummaryError("未能从微博视频页面中提取到视频播放地址。")

    info = ContentInfo(
        title=title,
        content_type="video",
        external_id=fid,
        description=desc,
        pic=cover,
        embed_url=final_url,
        metadata={"fid": fid},
    )
    return ContentItem(
        platform="weibo",
        info=info,
        source_url=final_url,
        media_url=og_video,
        embed_url=final_url,
        requires_asr=True,
    )


def _fetch_status_payload(status_id: str, raw_cookies: str | None = None) -> dict[str, Any]:
    headers = {"X-Requested-With": "XMLHttpRequest", "MWeibo-Pwa": "1"}
    show_url = f"https://m.weibo.cn/statuses/show?id={urllib.parse.quote(status_id)}"
    try:
        payload = _fetch_json(show_url, referer="https://m.weibo.cn/", raw_cookies=raw_cookies, extra_headers=headers)
        if payload.get("ok") == 1 and isinstance(payload.get("data"), dict):
            status = payload["data"]
            if status.get("isLongText"):
                long_id = str(status.get("id") or status_id)
                extend_url = f"https://m.weibo.cn/statuses/extend?id={urllib.parse.quote(long_id)}"
                try:
                    ext = _fetch_json(
                        extend_url,
                        referer=f"https://m.weibo.cn/detail/{long_id}",
                        raw_cookies=raw_cookies,
                        extra_headers=headers,
                    )
                    if ext.get("ok") == 1 and isinstance(ext.get("data"), dict):
                        long_html = ext["data"].get("longTextContent")
                        if isinstance(long_html, str) and long_html.strip():
                            status["text"] = long_html
                except VideoSummaryError:
                    pass
            return status
    except VideoSummaryError:
        pass

    # Fallback 1: desktop ajax API
    try:
        ajax_url = f"https://weibo.com/ajax/statuses/show?id={urllib.parse.quote(status_id)}"
        ajax_payload = _fetch_json(ajax_url, referer="https://weibo.com/", raw_cookies=raw_cookies)
        if isinstance(ajax_payload, dict) and (ajax_payload.get("id") or ajax_payload.get("text")):
            return ajax_payload
    except VideoSummaryError:
        pass

    # Fallback 2: SSR HTML $render_data
    detail_url = f"https://m.weibo.cn/detail/{urllib.parse.quote(status_id)}"
    page_html, _ = _http_request(detail_url, referer="https://m.weibo.cn/", raw_cookies=raw_cookies)
    render_data = extract_script_json(page_html, r"var\s+\$render_data\s*=\s*")
    if isinstance(render_data, list) and render_data and isinstance(render_data[0], dict):
        status = render_data[0].get("status")
        if isinstance(status, dict):
            return status
    if isinstance(render_data, dict) and isinstance(render_data.get("status"), dict):
        return render_data["status"]

    raise VideoSummaryError("未能获取微博内容（可能已删除、仅粉丝可见或需要登录 Cookie）。")


def _extract_pics(status: dict[str, Any]) -> list[str]:
    images: list[str] = []
    for pic in status.get("pics") or []:
        if not isinstance(pic, dict):
            continue
        large = pic.get("large") if isinstance(pic.get("large"), dict) else {}
        src = _upgrade_https(large.get("url") or pic.get("url"))
        if src and src not in images:
            images.append(src)
    pic_infos = status.get("pic_infos")
    if isinstance(pic_infos, dict):
        for info in pic_infos.values():
            if not isinstance(info, dict):
                continue
            largest = info.get("largest") or info.get("original") or info.get("large") or {}
            if isinstance(largest, dict):
                src = _upgrade_https(largest.get("url"))
                if src and src not in images:
                    images.append(src)
    return images


def _extract_status(status_id: str, raw_cookies: str | None = None) -> ContentItem:
    status = _fetch_status_payload(status_id, raw_cookies=raw_cookies)
    mid = str(status.get("id") or status.get("mid") or status_id)
    canonical_url = f"https://m.weibo.cn/detail/{mid}"

    user = status.get("user") if isinstance(status.get("user"), dict) else {}
    author = clean_text(str(user.get("screen_name") or "")) or None
    owner_pic = _upgrade_https(user.get("avatar_hd") or user.get("profile_image_url"))

    paragraphs = _html_lines_to_paragraphs(str(status.get("text") or status.get("text_raw") or ""))
    retweeted = status.get("retweeted_status") if isinstance(status.get("retweeted_status"), dict) else None
    retweet_paragraphs: list[str] = []
    retweet_author: str | None = None
    if retweeted:
        rt_user = retweeted.get("user") if isinstance(retweeted.get("user"), dict) else {}
        retweet_author = clean_text(str(rt_user.get("screen_name") or "")) or None
        retweet_paragraphs = _html_lines_to_paragraphs(
            str(retweeted.get("text") or retweeted.get("text_raw") or "")
        )

    page_info = status.get("page_info") if isinstance(status.get("page_info"), dict) else {}
    if not page_info and retweeted and isinstance(retweeted.get("page_info"), dict):
        page_info = retweeted["page_info"]

    if page_info.get("type") == "video":
        video_url = _pick_best_video_url(page_info)
        if video_url:
            media_info = page_info.get("media_info") if isinstance(page_info.get("media_info"), dict) else {}
            raw_duration = media_info.get("duration")
            duration = int(raw_duration) if isinstance(raw_duration, (int, float)) and raw_duration > 0 else None
            page_pic = page_info.get("page_pic") if isinstance(page_info.get("page_pic"), dict) else {}
            cover = _upgrade_https(page_pic.get("url"))
            main_text = "\n".join(paragraphs)
            title = (
                clean_text(str(page_info.get("title") or page_info.get("content2") or ""))
                or (main_text[:60].strip() if main_text else "")
                or (f"{author} 的微博视频" if author else f"微博视频 {mid}")
            )
            info = ContentInfo(
                title=title,
                content_type="video",
                external_id=mid,
                author=author,
                owner=author,
                owner_pic=owner_pic,
                description=main_text or None,
                pic=cover or owner_pic,
                duration=duration,
                embed_url=canonical_url,
                metadata={"mid": mid},
            )
            return ContentItem(
                platform="weibo",
                info=info,
                source_url=canonical_url,
                media_url=video_url,
                embed_url=canonical_url,
                requires_asr=True,
            )

    images = _extract_pics(status)
    if not images and retweeted:
        images = _extract_pics(retweeted)

    blocks: list[dict[str, Any]] = []
    for para in paragraphs:
        blocks.append({"type": "text", "text": para})
    if retweet_paragraphs:
        rt_text = "\n".join(retweet_paragraphs)
        prefix = f"转发 @{retweet_author}: " if retweet_author else "转发内容: "
        blocks.append({"type": "text", "text": prefix + rt_text})
    for src in images:
        blocks.append({"type": "image", "src": src})

    plain_parts = list(paragraphs)
    if retweet_paragraphs:
        prefix = f"转发 @{retweet_author}: " if retweet_author else "转发内容: "
        plain_parts.append(prefix + "\n".join(retweet_paragraphs))
    plain_text = "\n\n".join(plain_parts).strip()

    ocr_text = ""
    if images and (len(plain_text) < 120 or len(images) > 1 or not plain_text):
        ocr_text = _ocr_image_urls(images, referer=canonical_url)
        if ocr_text:
            blocks.append({"type": "ocr_text", "text": ocr_text})

    full_text = "\n\n".join(part for part in (plain_text, ocr_text) if part).strip()
    if not full_text and not images:
        raise VideoSummaryError("微博正文为空，无法提取有效内容。")

    content_type = "note" if images else "post"
    title = (plain_text[:60].strip() if plain_text else "") or (
        f"{author} 的微博" if author else f"微博 {mid}"
    )
    info = ContentInfo(
        title=title,
        content_type=content_type,
        external_id=mid,
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=plain_text or None,
        pic=images[0] if images else owner_pic,
        embed_url=canonical_url,
        metadata={"mid": mid},
    )
    return ContentItem(
        platform="weibo",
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


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    check_url_safety(url)
    target = parse_weibo_target(url)
    if not target:
        raise VideoSummaryError("未能识别的微博链接格式。")
    kind, identifier = target
    if kind == "article":
        return _extract_article(identifier, raw_cookies=raw_cookies)
    if kind == "video":
        return _extract_tv_video(identifier, raw_cookies=raw_cookies)
    return _extract_status(identifier, raw_cookies=raw_cookies)
