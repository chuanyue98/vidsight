from __future__ import annotations

import pytest

from core import VideoSummaryError
from platforms.extractors import netease


def test_match_url_forms():
    assert netease.match("https://music.163.com/song?id=536096151")
    assert netease.match("https://y.music.163.com/m/song?id=1")
    assert netease.match("https://163cn.tv/abcd")
    assert not netease.match("https://www.bilibili.com/")


def test_resolve_song_id_query_and_path():
    assert netease.resolve_song_id("https://music.163.com/song?id=536096151&uct2=x") == "536096151"
    assert netease.resolve_song_id("https://music.163.com/#/song?id=42") == "42"
    assert netease.resolve_song_id("https://music.163.com/song/777") == "777"


def test_resolve_song_id_missing_raises():
    with pytest.raises(VideoSummaryError):
        netease.resolve_song_id("https://music.163.com/playlist?x=1")


def test_parse_lrc_timed_lines():
    lrc = "[00:25.23]左手握大地\n[00:31.58]右手握着天\n[00:37.32]"
    lines = netease.parse_lrc(lrc)
    assert [l.text for l in lines] == ["左手握大地", "右手握着天"]
    assert lines[0].start == pytest.approx(25.23)
    # end of a cue is the start of the next timestamp (incl. trailing empty one)
    assert lines[0].end == pytest.approx(31.58)
    assert lines[1].end == pytest.approx(37.32)


def test_parse_lrc_repeated_timestamps_expand():
    lines = netease.parse_lrc("[00:01.00][00:05.00]副歌")
    assert [l.start for l in lines] == [pytest.approx(1.0), pytest.approx(5.0)]


def test_extract_builds_lyric_transcript(monkeypatch):
    monkeypatch.setattr(
        netease,
        "fetch_song_detail",
        lambda song_id: {
            "name": "左手指月",
            "artists": [{"name": "萨顶顶"}],
            "album": {"name": "香蜜沉沉烬如霜", "picUrl": "https://p.music.126.net/cover.jpg"},
            "duration": 230487,
        },
    )
    monkeypatch.setattr(
        netease,
        "fetch_lyric_lines",
        lambda song_id: [netease.SubtitleLine(start=0, end=1, text="左手握大地")],
    )

    item = netease.extract("https://music.163.com/song?id=536096151&uct2=x")

    assert item.platform == "netease"
    assert item.info.title == "左手指月"
    assert item.info.author == "萨顶顶"
    assert item.info.duration == 230
    assert item.requires_asr is False
    assert item.transcript_source == "lyric"
    assert item.transcript[0].text == "左手握大地"
    assert "outchain/player" in item.info.embed_url


def test_fetch_lyric_lines_empty_raises(monkeypatch):
    monkeypatch.setattr(netease, "fetch_text", lambda url, headers=None: '{"lrc": {"lyric": ""}}')
    with pytest.raises(VideoSummaryError):
        netease.fetch_lyric_lines("1")


# --- New tests for uncovered paths ---

def test_extract_no_artists(monkeypatch):
    monkeypatch.setattr(
        netease, "fetch_song_detail",
        lambda sid: {
            "name": "纯音乐",
            "artists": [],
            "album": {"name": "专辑", "picUrl": "https://e.com/cover.jpg"},
            "duration": 0,
        },
    )
    monkeypatch.setattr(
        netease, "fetch_lyric_lines",
        lambda sid: [netease.SubtitleLine(start=0, end=1, text="...")],
    )

    item = netease.extract("https://music.163.com/song?id=1")
    assert item.info.author is None
    assert item.info.duration is None
    assert item.info.description == "专辑"


def test_extract_no_album_name(monkeypatch):
    monkeypatch.setattr(
        netease, "fetch_song_detail",
        lambda sid: {
            "name": "歌",
            "artists": [{"name": "歌手"}],
            "album": {},
            "duration": 0,
        },
    )
    monkeypatch.setattr(
        netease, "fetch_lyric_lines",
        lambda sid: [netease.SubtitleLine(start=0, end=1, text="lyric")],
    )

    item = netease.extract("https://music.163.com/song?id=1")
    assert item.info.description is None
    assert item.info.duration is None


def test_resolve_song_id_share_link_redirect(monkeypatch):
    monkeypatch.setattr(netease, "follow_redirect", lambda url: "https://music.163.com/song?id=42")
    assert netease.resolve_song_id("https://163cn.tv/abc") == "42"


def test_follow_redirect_error(monkeypatch):
    import urllib.error

    def fake_open(req, timeout=15):
        raise urllib.error.URLError("timeout")

    monkeypatch.setattr(netease.urllib.request, "urlopen", fake_open)
    with pytest.raises(VideoSummaryError, match="timeout"):
        netease.follow_redirect("https://163cn.tv/abc")


def test_fetch_song_detail_json_error(monkeypatch):
    monkeypatch.setattr(netease, "fetch_text", lambda url, headers=None: "not json")
    with pytest.raises(VideoSummaryError, match="不是有效 JSON"):
        netease.fetch_song_detail("1")


def test_fetch_song_detail_no_songs(monkeypatch):
    monkeypatch.setattr(netease, "fetch_text", lambda url, headers=None: '{"songs": []}')
    with pytest.raises(VideoSummaryError, match="未找到"):
        netease.fetch_song_detail("1")


def test_fetch_song_detail_songs_key_missing(monkeypatch):
    monkeypatch.setattr(netease, "fetch_text", lambda url, headers=None: "{}")
    with pytest.raises(VideoSummaryError, match="未找到"):
        netease.fetch_song_detail("1")


def test_fetch_lyric_lines_json_error(monkeypatch):
    monkeypatch.setattr(netease, "fetch_text", lambda url, headers=None: "not json")
    with pytest.raises(VideoSummaryError, match="不是有效 JSON"):
        netease.fetch_lyric_lines("1")


def test_parse_lrc_varying_fractional_digits():
    lrc = "[00:01.0]one\n[00:02.00]two\n[00:03.000]three\n"
    lines = netease.parse_lrc(lrc)
    assert len(lines) == 3
    assert lines[0].start == pytest.approx(1.0)
    assert lines[1].start == pytest.approx(2.0)
    assert lines[2].start == pytest.approx(3.0)


def test_parse_lrc_with_colon_fraction():
    lrc = "[00:01:23]dot notation\n"
    lines = netease.parse_lrc(lrc)
    assert len(lines) == 1
    # ":23" is padded to "230" -> 230/1000 = 0.23
    assert lines[0].start == pytest.approx(1.23)


def test_parse_lrc_empty_text_skipped():
    lrc = "[00:01.00] hello\n[00:02.00]\n[00:03.00] world\n"
    lines = netease.parse_lrc(lrc)
    assert [l.text for l in lines] == ["hello", "world"]


def test_parse_lrc_no_timestamps():
    assert netease.parse_lrc("plain text without timestamps") == []


def test_parse_lrc_single_timestamp():
    lines = netease.parse_lrc("[01:30.50]最后一句\n")
    assert len(lines) == 1
    assert lines[0].start == pytest.approx(90.5)
    assert lines[0].end == pytest.approx(90.5)
