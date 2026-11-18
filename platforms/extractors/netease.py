from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from core import SubtitleLine, VideoSummaryError, clean_text, fetch_text
from core.net import check_url_safety, url_has_domain

from ..base import ContentInfo, ContentItem

_ORIG_URLOPEN = urllib.request.urlopen

API_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Referer": "https://music.163.com/",
}


def _upgrade_https(url: object) -> str | None:
    if isinstance(url, str):
        cleaned = url.strip()
        if cleaned.startswith("//"):
            return "https:" + cleaned
        if cleaned.startswith("http://"):
            return "https://" + cleaned[len("http://") :]
        return cleaned or None
    return None


def match(url: str) -> bool:
    return url_has_domain(url, "music.163.com", "163cn.tv")


def extract(url: str) -> ContentItem:
    check_url_safety(url)
    if url_has_domain(url, "163cn.tv"):
        url = follow_redirect(url)

    program_id = resolve_program_id(url)
    if program_id:
        return _extract_program(program_id)

    song_id = resolve_song_id(url)
    with ThreadPoolExecutor(max_workers=2) as pool:
        song_fut = pool.submit(fetch_song_detail, song_id)
        lines_fut = pool.submit(_try_fetch_lyric_lines, song_id)
        song = song_fut.result()
        lines, lyric_error = lines_fut.result()

    title = clean_text(song.get("name") or "") or "网易云音乐"
    artists = "/".join(a.get("name", "") for a in (song.get("artists") or []) if a.get("name"))
    album = song.get("album") or {}
    pic_url = _upgrade_https(album.get("picUrl"))
    duration_ms = song.get("duration") or 0
    page_url = f"https://music.163.com/song?id={song_id}"
    embed_url = f"https://music.163.com/outchain/player?type=2&id={song_id}&auto=0&height=66"

    if lines:
        info = ContentInfo(
            title=title,
            content_type="video",
            external_id=song_id,
            author=artists or None,
            owner=artists or None,
            description=clean_text(album.get("name") or "") or None,
            pic=pic_url,
            duration=duration_ms // 1000 if duration_ms > 0 else None,
            # Official iframe player; lets the workbench embed the audio inline.
            embed_url=embed_url,
            metadata={"song_id": song_id, "album": album.get("name")},
        )
        return ContentItem(
            platform="netease",
            info=info,
            source_url=page_url,
            media_url=page_url,
            embed_url=info.embed_url,
            transcript=lines,
            transcript_source="lyric",
            requires_asr=False,
        )

    audio_url = fetch_player_audio_url(song_id)
    if not audio_url and lyric_error and "没有可用歌词" not in str(lyric_error):
        raise lyric_error

    info = ContentInfo(
        title=title,
        content_type="audio",
        external_id=song_id,
        author=artists or None,
        owner=artists or None,
        description=clean_text(album.get("name") or "") or None,
        pic=pic_url,
        duration=duration_ms // 1000 if duration_ms > 0 else None,
        embed_url=embed_url,
        metadata={"song_id": song_id, "album": album.get("name")},
    )
    return ContentItem(
        platform="netease",
        info=info,
        source_url=page_url,
        media_url=audio_url or page_url,
        embed_url=info.embed_url,
        transcript=None,
        transcript_source=None,
        requires_asr=True,
    )


def _extract_program(program_id: str) -> ContentItem:
    program = fetch_program_detail(program_id)
    title = clean_text(program.get("name") or "") or "网易云播客"
    dj = program.get("dj") if isinstance(program.get("dj"), dict) else {}
    radio = program.get("radio") if isinstance(program.get("radio"), dict) else {}
    main_song = program.get("mainSong") if isinstance(program.get("mainSong"), dict) else {}

    author = clean_text(dj.get("nickname") or radio.get("name") or "") or None
    owner = clean_text(radio.get("name") or dj.get("nickname") or "") or None
    owner_pic = _upgrade_https(dj.get("avatarUrl") or radio.get("picUrl"))
    pic_url = _upgrade_https(program.get("coverUrl") or radio.get("picUrl"))
    description = clean_text(program.get("description") or radio.get("desc") or "") or None
    duration_ms = program.get("duration") or main_song.get("duration") or 0
    duration = int(duration_ms) // 1000 if duration_ms and duration_ms > 0 else None

    main_track_id_raw = program.get("mainTrackId") or main_song.get("id")
    main_track_id = str(main_track_id_raw) if main_track_id_raw else ""

    lines: list[SubtitleLine] | None = None
    audio_url: str | None = None
    if main_track_id:
        with ThreadPoolExecutor(max_workers=2) as pool:
            audio_fut = pool.submit(fetch_player_audio_url, main_track_id)
            lyric_fut = pool.submit(_try_fetch_lyric_lines, main_track_id)
            audio_url = audio_fut.result()
            lines, _ = lyric_fut.result()

    page_url = f"https://music.163.com/program?id={program_id}"
    embed_url = f"https://music.163.com/outchain/player?type=3&id={program_id}&auto=0&height=66"
    fallback_media = (
        f"https://music.163.com/song?id={main_track_id}" if main_track_id else page_url
    )
    media_url = audio_url or fallback_media

    info = ContentInfo(
        title=title,
        content_type="audio",
        external_id=program_id,
        author=author,
        owner=owner,
        owner_pic=owner_pic,
        description=description,
        pic=pic_url,
        duration=duration,
        embed_url=embed_url,
        metadata={
            "program_id": program_id,
            "main_track_id": main_track_id or None,
            "radio": radio.get("name"),
        },
    )
    return ContentItem(
        platform="netease",
        info=info,
        source_url=page_url,
        media_url=media_url,
        embed_url=embed_url,
        transcript=lines,
        transcript_source="lyric" if lines else None,
        requires_asr=not bool(lines),
    )


def resolve_program_id(url: str) -> str | None:
    parsed = urllib.parse.urlparse(url.replace("/#/", "/"))
    path = parsed.path.rstrip("/")
    match_obj = re.search(r"/(?:program|dj)/(\d+)", path)
    if match_obj:
        return match_obj.group(1)
    if path.endswith(("/program", "/dj")):
        query_id = urllib.parse.parse_qs(parsed.query).get("id")
        if query_id and query_id[0].isdigit():
            return query_id[0]
    return None


def resolve_song_id(url: str) -> str:
    # 163cn.tv share links redirect to the real song page.
    if url_has_domain(url, "163cn.tv"):
        url = follow_redirect(url)

    parsed = urllib.parse.urlparse(url.replace("/#/", "/"))
    query_id = urllib.parse.parse_qs(parsed.query).get("id")
    if query_id and query_id[0].isdigit():
        return query_id[0]
    match_obj = re.search(r"/song/(\d+)", parsed.path)
    if match_obj:
        return match_obj.group(1)
    raise VideoSummaryError("未能从网易云音乐链接中解析歌曲 ID。")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        check_url_safety(target)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def follow_redirect(url: str) -> str:
    check_url_safety(url)
    request = urllib.request.Request(url, headers=API_HEADERS)
    try:
        if urllib.request.urlopen is not _ORIG_URLOPEN:
            resp_ctx = urllib.request.urlopen(request, timeout=15)
        else:
            resp_ctx = urllib.request.build_opener(_SafeRedirectHandler()).open(request, timeout=15)
        with resp_ctx as resp:
            final = resp.geturl()
            check_url_safety(final)
            if not url_has_domain(final, "music.163.com", "163cn.tv"):
                raise VideoSummaryError("网易云短链跳转目标不是有效的网易云音乐地址。")
            return final
    except VideoSummaryError:
        raise
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"网易云短链解析失败: {exc.reason}") from exc


def fetch_song_detail(song_id: str) -> dict:
    raw = fetch_text(
        f"https://music.163.com/api/song/detail?ids=%5B{song_id}%5D",
        headers=API_HEADERS,
    )
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError("网易云歌曲详情接口返回的不是有效 JSON。") from exc
    songs = payload.get("songs") or []
    if not songs:
        raise VideoSummaryError("未找到该网易云歌曲（可能已下架或需要登录）。")
    return songs[0]


def fetch_program_detail(program_id: str) -> dict:
    raw = fetch_text(
        f"https://music.163.com/api/dj/program/detail?id={program_id}",
        headers=API_HEADERS,
    )
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError("网易云播客节目接口返回的不是有效 JSON。") from exc
    program = payload.get("program")
    if not isinstance(program, dict) or not program:
        raise VideoSummaryError("未找到该网易云播客节目（可能已下架或需要登录）。")
    return program


def fetch_player_audio_url(track_id: str) -> str | None:
    if not track_id:
        return None
    try:
        raw = fetch_text(
            f"https://music.163.com/api/song/enhance/player/url?ids=%5B{track_id}%5D&br=320000",
            headers=API_HEADERS,
        )
        payload = json.loads(raw)
    except (VideoSummaryError, json.JSONDecodeError):
        return None
    items = payload.get("data") or []
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        return None
    candidate = _upgrade_https(items[0].get("url"))
    if not candidate:
        return None
    check_url_safety(candidate)
    return candidate


def _try_fetch_lyric_lines(song_id: str) -> tuple[list[SubtitleLine] | None, VideoSummaryError | None]:
    try:
        return fetch_lyric_lines(song_id), None
    except VideoSummaryError as exc:
        return None, exc


def fetch_lyric_lines(song_id: str) -> list[SubtitleLine]:
    raw = fetch_text(
        f"https://music.163.com/api/song/lyric?id={song_id}&lv=1&kv=1&tv=-1",
        headers=API_HEADERS,
    )
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError("网易云歌词接口返回的不是有效 JSON。") from exc

    lrc = (payload.get("lrc") or {}).get("lyric") or ""
    lines = parse_lrc(lrc)
    if not lines:
        raise VideoSummaryError("该歌曲没有可用歌词（纯音乐或未收录）。")
    return lines


_TIMESTAMP = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")


def parse_lrc(lrc: str) -> list[SubtitleLine]:
    """Parse an LRC lyric body into timed lines. A line may carry several
    timestamps (repeated lyric); each becomes its own cue."""
    entries: list[tuple[float, str]] = []
    for raw_line in lrc.splitlines():
        stamps = list(_TIMESTAMP.finditer(raw_line))
        if not stamps:
            continue
        text = clean_text(_TIMESTAMP.sub("", raw_line))
        for stamp in stamps:
            minutes, seconds, frac = int(stamp.group(1)), int(stamp.group(2)), stamp.group(3) or "0"
            start = minutes * 60 + seconds + int(frac.ljust(3, "0")) / 1000
            entries.append((start, text))

    entries.sort(key=lambda item: item[0])
    lines: list[SubtitleLine] = []
    for index, (start, text) in enumerate(entries):
        if not text:
            continue
        end = entries[index + 1][0] if index + 1 < len(entries) else start
        lines.append(SubtitleLine(start=start, end=end, text=text))
    return lines
