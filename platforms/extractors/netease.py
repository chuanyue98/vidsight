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

API_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Referer": "https://music.163.com/",
}


def match(url: str) -> bool:
    return url_has_domain(url, "music.163.com", "163cn.tv")


def extract(url: str) -> ContentItem:
    song_id = resolve_song_id(url)
    with ThreadPoolExecutor(max_workers=2) as pool:
        song_fut = pool.submit(fetch_song_detail, song_id)
        lines_fut = pool.submit(fetch_lyric_lines, song_id)
        song = song_fut.result()
        lines = lines_fut.result()

    title = clean_text(song.get("name") or "") or "网易云音乐"
    artists = "/".join(a.get("name", "") for a in (song.get("artists") or []) if a.get("name"))
    album = song.get("album") or {}
    pic_url = album.get("picUrl")
    if isinstance(pic_url, str) and pic_url.startswith("http://"):
        pic_url = "https://" + pic_url[len("http://") :]
    duration_ms = song.get("duration") or 0
    page_url = f"https://music.163.com/song?id={song_id}"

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
        embed_url=f"https://music.163.com/outchain/player?type=2&id={song_id}&auto=0&height=66",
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


def follow_redirect(url: str) -> str:
    check_url_safety(url)
    request = urllib.request.Request(url, headers=API_HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=15) as resp:
            final = resp.geturl()
            check_url_safety(final)
            return final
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
