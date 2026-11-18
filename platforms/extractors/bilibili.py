from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from core import (
    USER_AGENT,
    MissingSubtitleError,
    SubtitleLine,
    VideoSummaryError,
    clean_text,
    fetch_text,
    normalize_url,
)
from core.net import check_url_safety

from ..base import ContentInfo, ContentItem


class _Redirected(Exception):
    def __init__(self, url: str):
        self.url = url


class _CaptureRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise _Redirected(newurl)


def _fetch_json(url: str, referer: str = "") -> dict:
    """Fetch a URL and parse JSON, raising VideoSummaryError on decode failure."""
    try:
        return json.loads(fetch_text(url, referer=referer))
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


def _upgrade_https(url: str | None) -> str | None:
    if isinstance(url, str) and url.startswith("http://"):
        return "https://" + url[len("http://") :]
    return url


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

    match = re.search(r"/video/(BV[a-zA-Z0-9]+|av\d+)", parsed.path, re.I)
    if not match:
        raise VideoSummaryError("当前只支持形如 https://www.bilibili.com/video/BV... 的链接。")
    vid = match.group(1)
    canonical_id = ("BV" + vid[2:]) if vid.lower().startswith("bv") else vid.lower()
    return canonical_id, requested_page


def get_bilibili_info(video_id: str, requested_page: int | None) -> ContentInfo:
    params = {"bvid": video_id}
    if video_id.lower().startswith("av"):
        params = {"aid": video_id[2:]}
    api = "https://api.bilibili.com/x/web-interface/view?" + urllib.parse.urlencode(params)
    payload = _fetch_json(api, referer="https://www.bilibili.com/")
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


def get_subtitle_url(info: ContentInfo) -> str:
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
    payload = _fetch_json(api, referer=f"https://www.bilibili.com/video/{bvid}")
    if payload.get("code") != 0:
        raise VideoSummaryError(f"字幕接口返回错误: {payload.get('message') or payload.get('code')}")

    subtitles = (((payload.get("data") or {}).get("subtitle") or {}).get("subtitles") or [])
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


def load_bilibili_subtitles(info: ContentInfo) -> list[SubtitleLine]:
    bvid = (info.metadata or {}).get("bvid")
    subtitle_url = get_subtitle_url(info)
    payload = _fetch_json(subtitle_url, referer=f"https://www.bilibili.com/video/{bvid}")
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


def match(url: str) -> bool:
    if _is_b23(url):
        return True
    if _is_bilibili(url):
        return "/video/" in urllib.parse.urlparse(url).path
    return False


def extract(url: str) -> ContentItem:
    video_id, requested_page = parse_bilibili_url(url)
    source_url = canonical_bilibili_url(video_id, requested_page)
    info = get_bilibili_info(video_id, requested_page)
    embed_url = video_embed_url(info)
    info.embed_url = embed_url
    try:
        lines = load_bilibili_subtitles(info)
    except MissingSubtitleError:
        return ContentItem(
            platform="bilibili",
            info=info,
            source_url=source_url,
            media_url=source_url,
            embed_url=embed_url,
            requires_asr=True,
        )

    return ContentItem(
        platform="bilibili",
        info=info,
        source_url=source_url,
        media_url=source_url,
        embed_url=embed_url,
        transcript=lines,
        transcript_source="subtitle",
    )
