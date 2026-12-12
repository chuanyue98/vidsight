from __future__ import annotations

import functools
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
    decompress_bytes,
    read_limited_response_bytes,
    safe_urlopen,
    url_has_domain,
    yt_dlp_command,
)
from core.platform_errors import PlatformError
from core.textproc import parse_json3_subtitles, parse_srt_subtitles, parse_vtt_subtitles

from ..base import ContentInfo, ContentItem
from ..media_helpers import parse_duration_seconds, upgrade_https

logger = logging.getLogger(__name__)

_AUDIO_EXTENSIONS = frozenset({"mp3", "m4a", "opus", "ogg", "wav", "flac", "aac"})
_DIRECT_MEDIA_EXTENSIONS = _AUDIO_EXTENSIONS | frozenset({"mp4", "mkv", "webm", "mov", "m4v", "flv", "m3u8"})
_AUDIO_EXTRACTOR_KEYS = frozenset({
    "soundcloud",
    "soundcloud:set",
    "soundcloudset",
    "soundcloud:playlist",
    "soundcloudplaylist",
    "bandcamp",
    "bandcamp:album",
    "bandcampalbum",
    "applepodcasts",
    "ximalaya",
    "bilibiliaudio",
    "bilibili:audio",
    "mixcloud",
    "audiomack",
})


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


@functools.lru_cache(maxsize=1)
def _cached_specific_extractors() -> tuple[Any, ...]:
    """Load and cache yt-dlp extractor classes excluding generic fallbacks."""
    import yt_dlp.extractor

    extractors: list[Any] = []
    for ie in yt_dlp.extractor.gen_extractor_classes():
        ie_name = (getattr(ie, "IE_NAME", "") or "").lower()
        if not ie_name or ie_name == "generic" or ie_name.startswith("generic:"):
            continue
        extractors.append(ie)
    return tuple(extractors)


def has_specific_extractor(url: str) -> bool:
    """Return True if *url* is SSRF-safe and matched by a non-generic yt-dlp extractor or direct media extension."""
    if not match(url):
        return False
    try:
        check_url_safety(url)
    except VideoSummaryError:
        return False

    path_lower = urllib.parse.urlparse(url).path.lower()
    if any(path_lower.endswith(f".{ext}") for ext in _DIRECT_MEDIA_EXTENSIONS):
        return True

    for ie in _cached_specific_extractors():
        try:
            if ie.suitable(url):
                return True
        except Exception:
            continue
    return False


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

            candidates: list[tuple[str, dict[str, Any]]] = []
            for desc in track_items:
                if isinstance(desc, dict) and isinstance(raw_ext := desc.get("ext"), str):
                    ext = raw_ext.lower()
                    if ext in format_order:
                        candidates.append((ext, desc))

            for ext, desc in sorted(candidates, key=lambda candidate: format_order[candidate[0]]):
                raw_content: str | dict[str, Any] | None = desc.get("data")
                sub_url = desc.get("url")
                if not raw_content and isinstance(sub_url, str) and sub_url:
                    try:
                        check_url_safety(sub_url)
                        req = urllib.request.Request(sub_url, headers={"User-Agent": user_agent})
                        with safe_urlopen(req, timeout=15) as resp:
                            final_sub_url = resp.geturl() or sub_url
                            check_url_safety(final_sub_url)
                            raw_bytes = read_limited_response_bytes(
                                resp,
                                final_sub_url,
                                max_bytes=MAX_TEXT_FETCH_BYTES,
                            )
                            enc = resp.headers.get("Content-Encoding") if getattr(resp, "headers", None) else None
                            raw_bytes = decompress_bytes(raw_bytes, enc if isinstance(enc, str) else None, max_bytes=MAX_TEXT_FETCH_BYTES)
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
    return parse_duration_seconds(raw_dur) if isinstance(raw_dur, (int, float)) else None


def _is_audio_only(data: dict[str, Any]) -> bool:
    vcodec = str(data.get("vcodec") or "").strip().lower()
    acodec = str(data.get("acodec") or "").strip().lower()
    if vcodec == "none" and acodec and acodec != "none":
        return True
    ext = str(data.get("ext") or "").strip().lower()
    if ext in _AUDIO_EXTENSIONS:
        return True
    extractor_key = str(data.get("extractor_key") or data.get("extractor") or "").strip().lower()
    if extractor_key in _AUDIO_EXTRACTOR_KEYS or extractor_key.replace(":", "") in _AUDIO_EXTRACTOR_KEYS:
        return True
    req_downloads = data.get("requested_downloads")
    if isinstance(req_downloads, list) and req_downloads:
        if all(
            isinstance(d, dict)
            and str(d.get("vcodec") or "").strip().lower() == "none"
            and str(d.get("acodec") or "").strip().lower() not in ("", "none")
            for d in req_downloads
        ):
            return True
    return False


def _resolve_embed_url(data: dict[str, Any], webpage_url: str) -> str:
    embed_url = data.get("embed_url")
    if isinstance(embed_url, str) and embed_url.strip():
        safe_embed = upgrade_https(embed_url.strip(), safe_only=True)
        if safe_embed:
            return safe_embed

    extractor_key = str(data.get("extractor_key") or data.get("extractor") or "").strip().lower()
    vid = str(data.get("id") or "").strip()

    if extractor_key == "youtube" and vid:
        return f"https://www.youtube.com/embed/{vid}"
    if extractor_key == "vimeo" and vid:
        return f"https://player.vimeo.com/video/{vid}"
    if extractor_key == "dailymotion" and vid:
        return f"https://geo.dailymotion.com/player.html?video={vid}"
    if extractor_key in {"twitchvod", "twitch:vod"} and vid:
        return f"https://player.twitch.tv/?video={vid}&parent=localhost"
    if extractor_key in {"tedtalk", "ted"} and "/talks/" in webpage_url:
        if url_has_domain(webpage_url, "ted.com"):
            parsed = urllib.parse.urlparse(webpage_url)
            return f"https://embed.ted.com{parsed.path}"

    return webpage_url


def _unwrap_playlist_entry(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("_type") != "playlist":
        return data
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise VideoSummaryError("该链接为播放列表，未找到可直接解析的单条媒体。")
    first = next((item for item in entries if isinstance(item, dict)), None)
    if first is None:
        raise VideoSummaryError("该播放列表为空，未找到可解析的视频或音频。")
    merged = dict(first)
    for key in ("extractor", "extractor_key", "uploader", "channel", "thumbnail"):
        if not merged.get(key) and data.get(key):
            merged[key] = data[key]
    if not merged.get("webpage_url"):
        merged["webpage_url"] = merged.get("url") or data.get("webpage_url")
    return merged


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

    if not isinstance(data, dict):
        raise VideoSummaryError("yt-dlp 返回的元数据格式不正确。")

    data = _unwrap_playlist_entry(data)
    # yt-dlp marks SoundCloud snippets on the selected format. A different
    # available format or a song title containing 'preview' is not a signal.
    extractor = str(data.get("extractor_key") or data.get("extractor") or "").lower()
    if data.get("is_preview") is True or (
        extractor == "soundcloud" and str(data.get("format_id") or "").endswith("_preview")
    ):
        raise PlatformError("preview_only")
    content_type = "audio" if _is_audio_only(data) else "video"
    default_title = "未命名音频" if content_type == "audio" else "未命名视频"
    title = data.get("title") or data.get("fulltitle") or default_title
    webpage_url = data.get("webpage_url") or url
    check_url_safety(webpage_url)
    embed_url = _resolve_embed_url(data, webpage_url)

    info = ContentInfo(
        title=title,
        content_type=content_type,
        external_id=str(data.get("id") or "ytdlp"),
        author=data.get("uploader") or data.get("channel"),
        owner=data.get("uploader") or data.get("channel"),
        description=data.get("description"),
        pic=upgrade_https(data.get("thumbnail"), safe_only=True),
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
        if not isinstance(data, dict):
            continue
        for key in ("url", "webpage_url"):
            raw_entry_url = str(data.get(key) or "").strip()
            try:
                check_url_safety(raw_entry_url)
            except (VideoSummaryError, ValueError):
                continue
            if urllib.parse.urlsplit(raw_entry_url).hostname:
                break
        else:
            continue
        items.append({
            "title": data.get("title") or data.get("url") or "未命名",
            "url": raw_entry_url,
            "duration": _safe_duration(data.get("duration")),
            "thumbnail": upgrade_https(data.get("thumbnail"), safe_only=True),
            "platform": data.get("extractor_key") or data.get("extractor") or "yt-dlp",
            "external_id": str(data["id"]) if data.get("id") else None,
        })
    return items
