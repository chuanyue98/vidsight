from __future__ import annotations

import json
import subprocess
import urllib.parse

from .base import ContentItem
from summarize_video import VideoInfo, VideoSummaryError, require_command


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def extract(url: str) -> ContentItem:
    yt_dlp = require_command(
        "yt-dlp",
        "  ./install_local_deps.sh\n"
        "或手动执行: uv sync",
    )
    command = [
        yt_dlp,
        "--dump-single-json",
        "--skip-download",
        "--no-playlist",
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
        raise VideoSummaryError(f"yt-dlp 无法解析该链接: {detail or url}") from exc
    except subprocess.TimeoutExpired as exc:
        raise VideoSummaryError("yt-dlp 解析链接超时。") from exc

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError("yt-dlp 返回的元数据不是有效 JSON。") from exc

    title = data.get("title") or data.get("fulltitle") or "未命名视频"
    webpage_url = data.get("webpage_url") or url
    info = VideoInfo(
        title=title,
        bvid=str(data.get("id") or "ytdlp"),
        aid=None,
        cid=0,
        owner=data.get("uploader") or data.get("channel"),
        description=data.get("description"),
        embed_url=data.get("embed_url") or webpage_url,
    )
    return ContentItem(
        platform=data.get("extractor_key") or data.get("extractor") or "yt-dlp",
        info=info,
        source_url=webpage_url,
        media_url=webpage_url,
        embed_url=info.embed_url,
        requires_asr=True,
    )
