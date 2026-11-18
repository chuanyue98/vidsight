from __future__ import annotations

import json
import logging
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from core import VideoSummaryError, build_ytdlp_metadata_command
from core.models import SubtitleLine
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    check_url_safety,
    decode_text_bytes,
    read_limited_response_bytes,
    yt_dlp_command,
)
from core.textproc import parse_json3_subtitles, parse_srt_subtitles, parse_vtt_subtitles

from ..base import ContentInfo, ContentItem

logger = logging.getLogger(__name__)


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _order_language_keys(subs_dict: dict[str, Any]) -> list[str]:
    """Order subtitle language keys: Chinese first, then English, then remaining."""
    keys = list(subs_dict.keys())
    zh_keys: list[str] = []
    en_keys: list[str] = []
    other_keys: list[str] = []

    preferred_zh = ["zh-hans", "zh-cn", "zh", "zh-hant", "zh-tw"]
    for k in keys:
        kl = k.lower()
        if kl.startswith("zh"):
            zh_keys.append(k)
        elif kl.startswith("en"):
            en_keys.append(k)
        else:
            other_keys.append(k)

    def zh_rank(k: str) -> int:
        kl = k.lower()
        for idx, pref in enumerate(preferred_zh):
            if kl == pref or kl.startswith(pref):
                return idx
        return len(preferred_zh)

    zh_keys.sort(key=zh_rank)
    return zh_keys + en_keys + other_keys


def _extract_subtitles_from_metadata(
    data: dict[str, Any], user_agent: str
) -> tuple[list[SubtitleLine] | None, str | None]:
    """Inspect metadata for manual subtitles then auto captions; parse into SubtitleLine objects."""
    sources: list[tuple[dict[str, Any], str]] = []
    manual_subs = data.get("subtitles")
    if isinstance(manual_subs, dict) and manual_subs:
        sources.append((manual_subs, "subtitle"))
    auto_subs = data.get("automatic_captions")
    if isinstance(auto_subs, dict) and auto_subs:
        sources.append((auto_subs, "auto_subtitle"))

    format_order = {"json3": 0, "vtt": 1, "srt": 2}

    for subs_dict, source_type in sources:
        for lang_key in _order_language_keys(subs_dict):
            track_items = subs_dict.get(lang_key)
            if not isinstance(track_items, list) or not track_items:
                continue

            sorted_items = sorted(
                track_items,
                key=lambda item: format_order.get((item.get("ext") or "").lower(), 99),
            )

            for desc in sorted_items:
                if not isinstance(desc, dict):
                    continue
                ext = (desc.get("ext") or "").lower()
                if ext not in format_order:
                    continue

                raw_content: str | dict[str, Any] | None = None
                if "data" in desc:
                    raw_content = desc["data"]
                elif "url" in desc and desc["url"]:
                    sub_url = desc["url"]
                    try:
                        check_url_safety(sub_url)
                        req = urllib.request.Request(sub_url, headers={"User-Agent": user_agent})
                        with urllib.request.urlopen(req, timeout=15) as resp:
                            raw_bytes = read_limited_response_bytes(
                                resp,
                                sub_url,
                                max_bytes=MAX_TEXT_FETCH_BYTES,
                            )
                            raw_content = decode_text_bytes(
                                raw_bytes,
                                resp.headers.get_content_charset(),
                            )
                    except Exception as exc:
                        logger.warning("Failed to fetch subtitle from %s: %s", sub_url, exc)
                        continue

                if not raw_content:
                    continue

                lines: list[SubtitleLine] = []
                try:
                    if ext == "json3":
                        if isinstance(raw_content, str):
                            raw_content = json.loads(raw_content)
                        if isinstance(raw_content, dict):
                            lines = parse_json3_subtitles(raw_content)
                    elif ext == "vtt":
                        if isinstance(raw_content, str):
                            lines = parse_vtt_subtitles(raw_content)
                    elif ext == "srt":
                        if isinstance(raw_content, str):
                            lines = parse_srt_subtitles(raw_content)
                except Exception as exc:
                    logger.warning("Failed to parse %s subtitle: %s", ext, exc)
                    continue

                if lines:
                    return lines, source_type

    return None, None


def _safe_duration(raw_dur: Any) -> int | None:
    if isinstance(raw_dur, bool):
        return None
    if isinstance(raw_dur, (int, float)) and raw_dur >= 0:
        return int(raw_dur)
    return None


def extract(url: str) -> ContentItem:
    check_url_safety(url)
    user_agent = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    command = build_ytdlp_metadata_command(url, user_agent=user_agent)
    try:
        result = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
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
    embed_url = data.get("embed_url")
    if not embed_url and (data.get("extractor_key") or "").lower() == "youtube" and data.get("id"):
        embed_url = f"https://www.youtube.com/embed/{data['id']}"
    if not embed_url:
        embed_url = webpage_url
    info = ContentInfo(
        title=title,
        content_type="video",
        external_id=str(data.get("id") or "ytdlp"),
        author=data.get("uploader") or data.get("channel"),
        owner=data.get("uploader") or data.get("channel"),
        description=data.get("description"),
        pic=data.get("thumbnail"),
        duration=_safe_duration(data.get("duration")),
        embed_url=embed_url,
        metadata={
            "extractor": data.get("extractor"),
            "extractor_key": data.get("extractor_key"),
            "duration": data.get("duration"),
        },
    )

    lines, transcript_source = _extract_subtitles_from_metadata(data, user_agent=user_agent)
    if lines:
        return ContentItem(
            platform=data.get("extractor_key") or data.get("extractor") or "yt-dlp",
            info=info,
            source_url=webpage_url,
            media_url=webpage_url,
            embed_url=info.embed_url,
            transcript=lines,
            transcript_source=transcript_source,
            requires_asr=False,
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
    check_url_safety(url)
    user_agent = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    command = [
        *yt_dlp_command(),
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
            encoding="utf-8",
            errors="replace",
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
            "duration": _safe_duration(data.get("duration")),
            "thumbnail": data.get("thumbnail"),
            "platform": data.get("extractor_key") or data.get("extractor") or "yt-dlp",
            "external_id": str(data["id"]) if data.get("id") else None,
        })
    return items
