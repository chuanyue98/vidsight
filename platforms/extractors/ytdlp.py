from __future__ import annotations

import json
import subprocess
import urllib.parse
from typing import Any

from core import VideoSummaryError, build_ytdlp_metadata_command

from ..base import ContentInfo, ContentItem


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def extract(url: str) -> ContentItem:
    user_agent = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    command = build_ytdlp_metadata_command(url, user_agent=user_agent)
    try:
        result = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        raise VideoSummaryError(f"yt-dlp 无法解析该链接: {detail or url}") from exc
    except subprocess.TimeoutExpired as exc:
        raise VideoSummaryError("yt-dlp 解析链接超时。") from exc

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError("yt-dlp 返回的元数据不是有效 JSON。") from exc

    title = data.get("title") or data.get("fulltitle") or "未命名视频"
    webpage_url = data.get("webpage_url") or url
    info = ContentInfo(
        title=title,
        content_type="video",
        external_id=str(data.get("id") or "ytdlp"),
        author=data.get("uploader") or data.get("channel"),
        owner=data.get("uploader") or data.get("channel"),
        description=data.get("description"),
        duration=data.get("duration"),
        embed_url=data.get("embed_url") or webpage_url,
        metadata={
            "extractor": data.get("extractor"),
            "extractor_key": data.get("extractor_key"),
            "duration": data.get("duration"),
        },
    )
    return ContentItem(
        platform=data.get("extractor_key") or data.get("extractor") or "yt-dlp",
        info=info,
        source_url=webpage_url,
        media_url=webpage_url,
        embed_url=info.embed_url,
        requires_asr=True,
    )


def extract_playlist(url: str) -> list[dict[str, Any]]:
    """Return a flat list of playlist entries via yt-dlp --flat-playlist."""
    if not match(url):
        raise VideoSummaryError("播放列表链接必须是 http(s) 地址。")
    user_agent = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    command = [
        "yt-dlp",
        "--flat-playlist",
        "--dump-json",
        "--no-warnings",
        "--user-agent", user_agent,
        "--",
        url,
    ]
    try:
        result = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        raise VideoSummaryError(f"yt-dlp 无法解析播放列表: {detail or url}") from exc
    except subprocess.TimeoutExpired as exc:
        raise VideoSummaryError("yt-dlp 解析播放列表超时。") from exc

    items: list[dict[str, Any]] = []
    for line in result.stdout.strip().splitlines():
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        items.append({
            "title": data.get("title") or data.get("url") or "未命名",
            "url": data.get("url") or data.get("webpage_url") or "",
            "duration": data.get("duration"),
            "thumbnail": data.get("thumbnail"),
            "platform": data.get("extractor_key") or data.get("extractor") or "yt-dlp",
            "external_id": str(data["id"]) if data.get("id") else None,
        })
    return items
