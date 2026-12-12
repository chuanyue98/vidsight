"""Gallery extractor powered by gallery-dl with bounded image extraction and HTML/OG fallback."""

from __future__ import annotations

import logging
import urllib.parse
from typing import Any

from core import VideoSummaryError, clean_text
from core.net import MAX_TEXT_FETCH_BYTES, check_url_safety, url_has_domain
from core.platform_errors import PlatformError

from ..base import ContentInfo, ContentItem
from ..media_helpers import (
    dedupe_images,
    extract_page_metadata,
    fetch_html_page,
    safe_external_id,
)
from .webpage import build_document_item

logger = logging.getLogger(__name__)

MAX_GALLERY_IMAGES = 30

_EXCLUDED_DOMAINS = (
    "bit.ly",
    "t.co",
    "twitter.com",
    "x.com",
    "vxtwitter.com",
    "fixupx.com",
    "fxtwitter.com",
    "xiaohongshu.com",
    "xhslink.com",
    "xhslink.cn",
    "weibo.com",
    "weibo.cn",
    "m.weibo.cn",
    "video.weibo.com",
    "card.weibo.com",
    "bilibili.com",
    "b23.tv",
    "douyin.com",
    "iesdouyin.com",
    "zhihu.com",
    "reddit.com",
    "redd.it",
    "v.redd.it",
    "i.redd.it",
    "instagram.com",
    "instagr.am",
    "github.com",
    "gist.github.com",
    "tiktok.com",
    "bsky.app",
    "threads.net",
    "threads.com",
    "youtube.com",
    "youtu.be",
    "mp.weixin.qq.com",
    "music.163.com",
    "163cn.tv",
    "kuaishou.com",
    "xiaoyuzhoufm.com",
    "telegra.ph",
    "graph.org",
    "t.me",
    "telegram.me",
    "telegram.dog",
    "substack.com",
    "dev.to",
    "hashnode.dev",
    "hashnode.com",
    "medium.com",
    "wikipedia.org",
    "stackoverflow.com",
    "stackexchange.com",
    "arxiv.org",
    "huggingface.co",
    "podcasts.apple.com",
    "mastodon.social",
    "mstdn.social",
    "fosstodon.org",
    "hachyderm.io",
    "mas.to",
    "techhub.social",
    "infosec.exchange",
    "chaos.social",
    "fediscience.org",
    "pawoo.net",
    "bgme.me",
    "cmx.im",
    "linux.do",
    "discuss.huggingface.co",
    "community.openai.com",
    "meta.discourse.org",
    "discuss.python.org",
    "forums.swift.org",
)

_EXCLUDED_CATEGORIES = frozenset({
    "",
    "generic",
    "urlshortener",
    "directlink",
    "twitter",
    "xiaohongshu",
    "weibo",
    "bilibili",
    "douyin",
    "zhihu",
    "reddit",
    "instagram",
    "github",
    "bluesky",
    "mastodon",
    "tiktok",
    "telegraph",
})

_NON_IMAGE_MEDIA_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".mp3", ".m4a", ".wav", ".ogg", ".zip")


def _find_extractor(url: str) -> Any | None:
    try:
        import gallery_dl.extractor as gdl_extractor
    except ImportError:
        return None
    try:
        return gdl_extractor.find(url)
    except Exception:
        return None


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    try:
        check_url_safety(url)
    except VideoSummaryError:
        return False
    if url_has_domain(url, *_EXCLUDED_DOMAINS):
        return False

    extr = _find_extractor(url)
    if extr is None:
        return False
    category = str(getattr(extr, "category", "") or "").strip().lower()
    basecategory = str(getattr(extr, "basecategory", "") or "").strip().lower()
    if category in _EXCLUDED_CATEGORIES:
        return False
    if basecategory and basecategory in _EXCLUDED_CATEGORIES:
        return False
    return True


def _pick_meta_str(dicts: list[dict[str, Any]], *keys: str) -> str:
    for d in dicts:
        if not isinstance(d, dict):
            continue
        for key in keys:
            val = d.get(key)
            if isinstance(val, str) and val.strip():
                return clean_text(val)
            if isinstance(val, dict):
                nested = val.get("name") or val.get("nick") or val.get("username") or val.get("account")
                if isinstance(nested, str) and nested.strip():
                    return clean_text(nested)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return str(val)
    return ""


def _is_safe_image_url(candidate: str) -> bool:
    if not isinstance(candidate, str) or not candidate.startswith(("http://", "https://")):
        return False
    path_lower = urllib.parse.urlparse(candidate).path.lower()
    if path_lower.endswith(_NON_IMAGE_MEDIA_EXTS):
        return False
    try:
        check_url_safety(candidate)
        return True
    except VideoSummaryError:
        return False


class _GallerySecurityError(VideoSummaryError):
    """Raised on SSRF or size-limit violations inside gallery-dl; never falls back."""


def _install_safe_session_guard(session: Any) -> None:
    """Wrap requests.Session.send on a gallery-dl extractor session with SSRF & size checks."""
    if session is None or getattr(session, "_vidsight_ssrf_guarded", False):
        return
    orig_send = getattr(session, "send", None)
    if not callable(orig_send):
        return
    session._vidsight_ssrf_guarded = True

    def _guarded_send(request: Any, **kwargs: Any) -> Any:
        req_url = str(getattr(request, "url", "") or "")
        try:
            check_url_safety(req_url)
        except VideoSummaryError as exc:
            raise _GallerySecurityError(str(exc)) from exc

        orig_stream = bool(kwargs.get("stream", False))
        send_kwargs = dict(kwargs)
        if not orig_stream:
            send_kwargs["stream"] = True

        resp = orig_send(request, **send_kwargs)
        try:
            resp_url = getattr(resp, "url", None)
            if isinstance(resp_url, str) and resp_url:
                try:
                    check_url_safety(resp_url)
                except VideoSummaryError as exc:
                    raise _GallerySecurityError(str(exc)) from exc

            headers = getattr(resp, "headers", None)
            raw_cl = headers.get("Content-Length") if headers else None
            if isinstance(raw_cl, str) and raw_cl.strip().isdigit():
                if int(raw_cl.strip()) > MAX_TEXT_FETCH_BYTES:
                    raise _GallerySecurityError(
                        f"响应体积超过限制 ({MAX_TEXT_FETCH_BYTES} 字节): {resp_url or req_url}"
                    )

            if not orig_stream and callable(getattr(resp, "iter_content", None)):
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_TEXT_FETCH_BYTES:
                        raise _GallerySecurityError(
                            f"响应体积超过限制 ({MAX_TEXT_FETCH_BYTES} 字节): {resp_url or req_url}"
                        )
                    chunks.append(chunk)
                resp._content = b"".join(chunks)
                resp._content_consumed = True
                if callable(getattr(resp, "close", None)):
                    resp.close()
        except Exception:
            if callable(getattr(resp, "close", None)):
                resp.close()
            raise
        return resp

    session.send = _guarded_send


def _run_gallery_dl_job(url: str) -> tuple[list[str], list[dict[str, Any]]]:
    try:
        import gallery_dl.exception as gdl_exception
        import gallery_dl.job as gdl_job
    except ImportError as exc:
        raise VideoSummaryError("未安装 gallery-dl。") from exc

    data_job_cls = gdl_job.DataJob
    if isinstance(data_job_cls, type) and getattr(data_job_cls, "__module__", "") == "gallery_dl.job":
        class _BoundedDataJob(data_job_cls):  # type: ignore[valid-type, misc]
            def _init(self) -> None:
                super()._init()
                extr = getattr(self, "extractor", None)
                if extr is not None:
                    _install_safe_session_guard(getattr(extr, "session", None))

            def handle_url(self, item_url: str, kwdict: dict[str, Any]) -> None:
                super().handle_url(item_url, kwdict)
                if len(self.data_urls) >= MAX_GALLERY_IMAGES:
                    raise gdl_exception.StopExtraction()

            def handle_queue_resolve(self, item_url: str, kwdict: dict[str, Any]) -> None:
                if len(self.data_urls) >= MAX_GALLERY_IMAGES:
                    raise gdl_exception.StopExtraction()
                try:
                    check_url_safety(item_url)
                except VideoSummaryError as exc:
                    raise _GallerySecurityError(str(exc)) from exc
                super().handle_queue_resolve(item_url, kwdict)

        job_cls = _BoundedDataJob
    else:
        job_cls = data_job_cls

    try:
        job = job_cls(url, file=None, resolve=4)
    except TypeError:
        try:
            job = job_cls(url, file=None)
        except TypeError:
            job = job_cls(url)

    job.run()
    exc_obj = getattr(job, "exception", None)
    if isinstance(exc_obj, VideoSummaryError):
        raise _GallerySecurityError(str(exc_obj)) from exc_obj
    raw_urls = list(getattr(job, "data_urls", None) or [])
    if not raw_urls and exc_obj is not None:
        raise VideoSummaryError(f"gallery-dl 解析失败: {exc_obj}")

    safe_urls = dedupe_images([u for u in raw_urls if _is_safe_image_url(u)])[:MAX_GALLERY_IMAGES]
    meta_dicts: list[dict[str, Any]] = []
    for attr in ("data_post", "data_meta"):
        items = getattr(job, attr, None)
        if isinstance(items, list):
            meta_dicts.extend(d for d in items if isinstance(d, dict))
    return safe_urls, meta_dicts


def _is_pixiv_decoration(url: str) -> bool:
    if not url_has_domain(url, "pixiv.net", "pximg.net"):
        return False
    path = urllib.parse.unquote(urllib.parse.urlparse(url).path).lower()
    return path == "/decorate.php" or path.startswith(
        ("/www/images/", "/common/images/", "/user-profile/", "/user-cover/")
    )


def _fallback_from_webpage_metadata(url: str, platform: str) -> ContentItem:
    html_text, final_url = fetch_html_page(url)
    meta = extract_page_metadata(html_text, final_url)
    # A site logo can precede a real Twitter Card or JSON-LD artwork image.
    images = []
    for img in meta.get("images") or [meta.get("image")]:
        if _is_safe_image_url(img) and not _is_pixiv_decoration(img):
            images.append(img)
            break
    caption = clean_text(meta.get("description") or "")
    title = meta.get("title") or f"{platform} 图集"
    if not images and not caption:
        raise PlatformError("empty_content", "未能从该图集页面提取到公开图片或说明文本。")

    blocks: list[dict[str, Any]] = []
    if caption:
        blocks.append({"type": "text", "text": caption})
    for img_url in images:
        blocks.append({"type": "image", "src": img_url})

    info = ContentInfo(
        title=title,
        content_type="note",
        external_id=safe_external_id(final_url, platform),
        author=meta.get("author") or None,
        owner=meta.get("author") or None,
        description=caption or None,
        pic=images[0] if images else None,
        embed_url=final_url,
        metadata={"image_count": len(images), "category": platform, "description_only": not images},
    )
    return build_document_item(
        platform,
        info,
        final_url,
        blocks=blocks,
        images=images,
        text=caption,
        ocr_if_short=True,
    )


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    check_url_safety(url)
    extr = _find_extractor(url)
    platform = str(getattr(extr, "category", "") or "").strip().lower() or "gallery"
    if platform in _EXCLUDED_CATEGORIES:
        platform = "gallery"

    try:
        images, meta_dicts = _run_gallery_dl_job(url)
    except _GallerySecurityError:
        raise
    except Exception as exc:
        logger.debug("gallery-dl failed for %s (%s), falling back to OG metadata", url, exc)
        images, meta_dicts = [], []

    images = [img for img in images if not _is_pixiv_decoration(img)]
    if not images:
        fallback = _fallback_from_webpage_metadata(url, platform)
        if not fallback.images:
            raise PlatformError("empty_content", "图集仅有说明，未取得公开作品图片。")
        return fallback

    caption = _pick_meta_str(meta_dicts, "description", "caption", "content", "summary", "comment", "text")
    author = _pick_meta_str(meta_dicts, "author", "artist", "user", "uploader", "username", "blogger") or None
    title = (
        _pick_meta_str(meta_dicts, "title", "subject")
        or (caption[:80] if caption else "")
        or _pick_meta_str(meta_dicts, "filename")
        or f"{platform} 图集"
    )
    ext_id = (
        _pick_meta_str(meta_dicts, "id", "work_id", "artwork_id", "post_id", "pin_id", "deviationid", "album_id")
        or safe_external_id(url, platform)
    )

    blocks: list[dict[str, Any]] = []
    if caption:
        blocks.append({"type": "text", "text": caption})
    for img_url in images:
        blocks.append({"type": "image", "src": img_url})

    info = ContentInfo(
        title=title,
        content_type="note",
        external_id=ext_id,
        author=author,
        owner=author,
        description=caption or None,
        pic=images[0],
        embed_url=url,
        metadata={"image_count": len(images), "category": platform},
    )
    return build_document_item(
        platform,
        info,
        url,
        blocks=blocks,
        images=images,
        text=caption,
        ocr_if_short=True,
    )
