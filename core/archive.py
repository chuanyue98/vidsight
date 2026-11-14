"""Archive original content (video, danmaku, images) to the local data dir."""

from __future__ import annotations

import logging
import os
import re
import shutil
import urllib.parse
from pathlib import Path
from typing import Any

from core.models import VideoSummaryError
from core.net import (
    MAX_IMAGE_DOWNLOAD_BYTES,
    build_ytdlp_download_command,
    run_command,
    should_write_danmaku,
    stream_download,
)
from core.textproc import normalize_url

logger = logging.getLogger(__name__)


def _safe_id(external_id: str) -> str:
    """Sanitize an external id for use as a directory name (prevents path traversal)."""
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(external_id))
    return safe_id or "unknown"


def _resolve_archive_base_dir(archive_base_dir: Path | None) -> Path:
    """Resolve the archive base dir, falling back to the project's default data dir."""
    if archive_base_dir is not None:
        return archive_base_dir
    # 默认使用项目根目录下的数据目录；URL 仍保持 /static/archives/...
    project_root = Path(__file__).resolve().parent.parent
    configured_dir = os.environ.get("VIDSIGHT_ARCHIVE_DIR")
    archive_base_dir = Path(configured_dir).expanduser() if configured_dir else project_root / "data" / "archives"
    if not archive_base_dir.is_absolute():
        archive_base_dir = project_root / archive_base_dir
    return archive_base_dir


def archive_content(
    url: str,
    platform: str,
    external_id: str,
    images: list[str] | None = None,
    archive_base_dir: Path | None = None,
    existing_video: Path | None = None
) -> dict[str, Any]:
    """Archive original content (video, danmaku, images)."""
    url = normalize_url(url)
    # 安全检查：对 external_id 进行脱敏处理，防止目录穿越
    safe_id = _safe_id(external_id)
    archive_base_dir = _resolve_archive_base_dir(archive_base_dir)

    archive_dir = archive_base_dir / safe_id
    archive_dir.mkdir(parents=True, exist_ok=True)
    results = {"files": [], "platform": platform}

    # 1. 下载视频 (Bilibili/Douyin/etc via yt-dlp)
    should_archive_video = platform in ("bilibili", "douyin", "ytdlp") or (
        platform == "twitter" and existing_video and existing_video.exists()
    )
    if should_archive_video:
        video_out = archive_dir / "video.mp4"
        if not video_out.exists():
            if existing_video and existing_video.exists():
                shutil.copy2(existing_video, video_out)
                # If there are subtitles/danmaku in the existing dir, copy them too
                existing_dir = existing_video.parent
                for subs in existing_dir.glob("*.danmaku.xml"):
                    shutil.copy2(subs, archive_dir / subs.name)
            else:
                command = build_ytdlp_download_command(
                    url,
                    output_template=str(video_out),
                    format_selector="bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4] / bv*+ba/b",
                    write_danmaku=should_write_danmaku(url),
                )
                run_command(command, "归档视频失败")

            if video_out.exists():
                results["files"].append({"type": "video", "path": f"/static/archives/{safe_id}/video.mp4"})
                # 检查弹幕
                danmaku_file = archive_dir / "video.zh-Hans.danmaku.xml"
                if not danmaku_file.exists():
                        danmaku_file = archive_dir / "video.danmaku.xml"
                if danmaku_file.exists():
                    results["files"].append({"type": "danmaku", "path": f"/static/archives/{safe_id}/{danmaku_file.name}"})
        else:
            results["files"].append({"type": "video", "path": f"/static/archives/{safe_id}/video.mp4"})

    # 2. 下载图片 (小红书/知乎 etc)
    # image_map keeps an explicit original-URL -> local-path mapping so callers can
    # rewrite inline references even when some downloads fail (indexes would shift).
    if images:
        results["images"] = []
        results["image_map"] = {}
        for i, img_url in enumerate(images):
            parsed_img_url = urllib.parse.urlparse(img_url)
            # Only fetch over HTTP(S); a file:// URL would read a local file.
            if parsed_img_url.scheme not in ("http", "https"):
                logger.warning("Skipping unsafe image URL: %s", img_url)
                continue
            raw_ext = Path(parsed_img_url.path).suffix.lower()
            img_ext = raw_ext if raw_ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif") else ".jpg"
            img_name = f"image_{i}{img_ext}"
            img_path = archive_dir / img_name
            local_path = f"/static/archives/{safe_id}/{img_name}"
            if not img_path.exists():
                try:
                    stream_download(
                        img_url, img_path,
                        headers={"Referer": url},
                        max_bytes=MAX_IMAGE_DOWNLOAD_BYTES,
                        timeout=10,
                    )
                    results["images"].append(local_path)
                    results["image_map"][img_url] = local_path
                except (VideoSummaryError, OSError) as e:
                    logger.error("Archiving image %s failed: %s", img_url, e)
            else:
                results["images"].append(local_path)
                results["image_map"][img_url] = local_path

    return results


def archive_cover(
    cover_url: str,
    external_id: str,
    referer: str | None = None,
    archive_base_dir: Path | None = None,
) -> str | None:
    """Download the cover image into the archive dir; return its /static path or None.

    Cover URLs from platforms like Xiaohongshu/Douyin are signed and expire
    (~1 day); this makes the download unconditional (independent of
    allow_archive) so covers survive after the signed URL 403s.
    """
    try:
        parsed = urllib.parse.urlparse(cover_url)
        # Only fetch over HTTP(S); a file:// URL would read a local file.
        if parsed.scheme not in ("http", "https"):
            logger.warning("Skipping unsafe cover URL: %s", cover_url)
            return None

        safe_id = _safe_id(external_id)
        archive_base_dir = _resolve_archive_base_dir(archive_base_dir)
        archive_dir = archive_base_dir / safe_id
        raw_ext = Path(parsed.path).suffix.lower()
        ext = raw_ext if raw_ext in (".jpg", ".jpeg", ".png", ".gif", ".webp") else ".jpg"
        cover_path = archive_dir / f"cover{ext}"
        local_path = f"/static/archives/{safe_id}/cover{ext}"

        if cover_path.exists():
            return local_path

        archive_dir.mkdir(parents=True, exist_ok=True)
        headers = {"Referer": referer} if referer else None
        stream_download(
            cover_url, cover_path,
            headers=headers,
            max_bytes=MAX_IMAGE_DOWNLOAD_BYTES,
            timeout=10,
        )
        return local_path
    except (VideoSummaryError, OSError) as e:
        logger.error("Archiving cover %s failed: %s", cover_url, e)
        return None
