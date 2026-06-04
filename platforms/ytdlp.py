from __future__ import annotations

import json
import subprocess
import urllib.parse

from .base import ContentInfo, ContentItem
from core import VideoSummaryError, yt_dlp_command


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def extract(url: str) -> ContentItem:
    user_agent = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    command = [
        *yt_dlp_command(),
        "--dump-single-json",
        "--skip-download",
        "--no-playlist",
        "--user-agent", user_agent,
    ]
    if "bilibili.com" in url or "b23.tv" in url:
        command.extend(["--add-header", "Referer:https://www.bilibili.com/"])
    elif "x.com" in url or "twitter.com" in url:
        command.extend(["--add-header", "Referer:https://x.com/"])
    
    command.append(url)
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
