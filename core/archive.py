"""Archive original content (video, danmaku, images) to the local data dir."""

from __future__ import annotations

import os
import re
import shutil
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from core.net import (
    USER_AGENT,
    build_ytdlp_download_command,
    run_command,
    should_write_danmaku,
)
from core.textproc import normalize_url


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
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(external_id))
    if not safe_id:
        safe_id = "unknown"

    if archive_base_dir is None:
        # 默认使用项目根目录下的数据目录；URL 仍保持 /static/archives/...
        project_root = Path(__file__).resolve().parent.parent
        configured_dir = os.environ.get("VIDSIGHT_ARCHIVE_DIR")
        archive_base_dir = Path(configured_dir).expanduser() if configured_dir else project_root / "data" / "archives"
        if not archive_base_dir.is_absolute():
            archive_base_dir = project_root / archive_base_dir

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
                print(f"Skipping unsafe image URL: {img_url}", file=sys.stderr)
                continue
            img_ext = Path(parsed_img_url.path).suffix or ".jpg"
            img_name = f"image_{i}{img_ext}"
            img_path = archive_dir / img_name
            local_path = f"/static/archives/{safe_id}/{img_name}"
            if not img_path.exists():
                try:
                    headers = {"User-Agent": USER_AGENT, "Referer": url}
                    req = urllib.request.Request(img_url, headers=headers)
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        img_path.write_bytes(resp.read())
                    results["images"].append(local_path)
                    results["image_map"][img_url] = local_path
                except Exception as e:
                    print(f"Archiving image {img_url} failed: {e}", file=sys.stderr)
            else:
                results["images"].append(local_path)
                results["image_map"][img_url] = local_path

    return results
