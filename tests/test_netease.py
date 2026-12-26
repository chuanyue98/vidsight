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
    lrc = "[00:25.23]第一段模拟文本\n[00:31.58]第二段模拟文本\n[00:37.32]"
    lines = netease.parse_lrc(lrc)
    assert [l.text for l in lines] == ["第一段模拟文本", "第二段模拟文本"]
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
            "name": "合成歌词测试",
            "artists": [{"name": "示例作者"}],
            "album": {"name": "示例专辑", "picUrl": "https://p.music.126.net/cover.jpg"},
            "duration": 230487,
        },
    )
    monkeypatch.setattr(
        netease,
        "fetch_lyric_lines",
        lambda song_id: [netease.SubtitleLine(start=0, end=1, text="第一段模拟文本")],
    )

    item = netease.extract("https://music.163.com/song?id=536096151&uct2=x")

    assert item.platform == "netease"
    assert item.info.title == "合成歌词测试"
    assert item.info.author == "示例作者"
    assert item.info.duration == 230
    assert item.requires_asr is False
    assert item.transcript_source == "lyric"
    assert item.transcript[0].text == "第一段模拟文本"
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


def test_resolve_program_id_variants():
    assert netease.resolve_program_id("https://music.163.com/program?id=2519081234") == "2519081234"
    assert netease.resolve_program_id("https://music.163.com/#/program?id=2519081234") == "2519081234"
    assert netease.resolve_program_id("https://music.163.com/program/2519081234") == "2519081234"
    assert netease.resolve_program_id("https://music.163.com/dj?id=998877") == "998877"
    assert netease.resolve_program_id("https://music.163.com/song?id=123") is None


def test_extract_dj_program_without_lyric_requires_asr(monkeypatch):
    import json

    def fake_fetch(url, headers=None):
        if "dj/program/detail" in url:
            return json.dumps({
                "code": 200,
                "program": {
                    "id": 251908,
                    "name": "播客第 10 期",
                    "description": "本期聊聊工程实践",
                    "coverUrl": "http://p1.music.126.net/cover.jpg",
                    "duration": 612000,
                    "mainTrackId": 998811,
                    "dj": {"nickname": "主播A", "avatarUrl": "http://p1.music.126.net/ava.jpg"},
                    "radio": {"name": "技术电台"},
                },
            })
        if "song/enhance/player/url" in url:
            return json.dumps({
                "code": 200,
                "data": [{"id": 998811, "url": "http://m7.music.126.net/track.mp3"}],
            })
        if "song/lyric" in url:
            return json.dumps({"lrc": {"lyric": ""}})
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(netease, "fetch_text", fake_fetch)
    item = netease.extract("https://music.163.com/program?id=251908")
    assert item.platform == "netease"
    assert item.info.content_type == "audio"
    assert item.info.external_id == "251908"
    assert item.info.title == "播客第 10 期"
    assert item.info.author == "主播A"
    assert item.info.owner == "技术电台"
    assert item.info.duration == 612
    assert item.info.pic == "https://p1.music.126.net/cover.jpg"
    assert item.media_url == "https://m7.music.126.net/track.mp3"
    assert item.requires_asr is True
    assert item.transcript is None


def test_extract_dj_program_with_lyric_skips_asr(monkeypatch):
    import json

    def fake_fetch(url, headers=None):
        if "dj/program/detail" in url:
            return json.dumps({
                "code": 200,
                "program": {
                    "id": 777,
                    "name": "有歌词的电台",
                    "mainTrackId": 888,
                    "duration": 100000,
                },
            })
        if "song/enhance/player/url" in url:
            return json.dumps({"data": []})
        if "song/lyric" in url:
            return json.dumps({"lrc": {"lyric": "[00:02.00]欢迎收听"}})
        return "{}"

    monkeypatch.setattr(netease, "fetch_text", fake_fetch)
    item = netease.extract("https://music.163.com/dj/777")
    assert item.info.content_type == "audio"
    assert item.media_url == "https://music.163.com/song?id=888"
    assert item.requires_asr is False
    assert item.transcript_source == "lyric"
    assert item.transcript[0].text == "欢迎收听"


def test_extract_163cn_redirect_to_program(monkeypatch):
    import json

    monkeypatch.setattr(netease, "follow_redirect", lambda u: "https://music.163.com/program/555")

    def fake_fetch(url, headers=None):
        if "dj/program/detail" in url:
            return json.dumps({"program": {"id": 555, "name": "短链播客", "mainTrackId": 666}})
        if "song/enhance/player/url" in url:
            return json.dumps({"data": [{"url": "https://m8.music.126.net/555.mp3"}]})
        return json.dumps({"lrc": {"lyric": ""}})

    monkeypatch.setattr(netease, "fetch_text", fake_fetch)
    item = netease.extract("https://163cn.tv/xyz")
    assert item.info.content_type == "audio"
    assert item.info.external_id == "555"
    assert item.media_url == "https://m8.music.126.net/555.mp3"


def test_extract_song_without_lyric_falls_back_to_audio_asr(monkeypatch):
    import json

    def fake_fetch(url, headers=None):
        if "song/detail" in url:
            return json.dumps({"songs": [{"name": "纯音乐", "artists": [{"name": "作者"}], "album": {}, "duration": 90000}]})
        if "song/lyric" in url:
            return json.dumps({"lrc": {"lyric": ""}})
        if "song/enhance/player/url" in url:
            return json.dumps({"data": [{"url": "https://m7.music.126.net/inst.mp3"}]})
        return "{}"

    monkeypatch.setattr(netease, "fetch_text", fake_fetch)
    item = netease.extract("https://music.163.com/song?id=321")
    assert item.info.content_type == "audio"
    assert item.media_url == "https://m7.music.126.net/inst.mp3"
    assert item.requires_asr is True


def test_fetch_player_audio_url_ssrf_rejected(monkeypatch):
    import json

    monkeypatch.setattr(
        netease,
        "fetch_text",
        lambda url, headers=None: json.dumps({"data": [{"url": "http://127.0.0.1/evil.mp3"}]}),
    )
    with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
        netease.fetch_player_audio_url("123")


def test_follow_redirect_blocks_private_and_off_domain_targets(monkeypatch):
    import http.client
    import urllib.request

    handler = netease._SafeRedirectHandler()
    req = urllib.request.Request("https://163cn.tv/abc")
    with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
        handler.redirect_request(
            req, None, 302, "Found", http.client.HTTPMessage(), "http://127.0.0.1/secret"
        )

    class _MockResp:
        def geturl(self):
            return "https://evil.example/song?id=1"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    monkeypatch.setattr(netease.urllib.request, "urlopen", lambda req, timeout=15: _MockResp())
    with pytest.raises(VideoSummaryError, match="不是有效的网易云音乐地址"):
        netease.follow_redirect("https://163cn.tv/abc")


def test_netease_dj_non_numeric_main_track_and_fetch_json_api(monkeypatch):
    monkeypatch.setattr(
        netease,
        "_fetch_netease_json",
        lambda url, invalid_msg="": {"program": {"id": 55, "name": "Ep", "mainTrackId": "evil/../../x", "dj": {}}},
    )
    prog_item = netease.extract("https://music.163.com/program?id=55")
    assert prog_item.info.metadata["main_track_id"] is None
    assert prog_item.media_url == "https://music.163.com/program?id=55"

    assert netease.fetch_player_audio_url("evil/../../x") is None
    with pytest.raises(VideoSummaryError, match="网易云歌曲 ID"):
        netease.fetch_lyric_lines("evil/../../x")

    monkeypatch.undo()
    called: list[str] = []

    def fake_fetch_json_api(url, headers=None, **kw):
        called.append(url)
        return {"data": [{"url": "https://cdn.music.126.net/a.mp3"}]}

    monkeypatch.setattr(netease, "fetch_json_api", fake_fetch_json_api)
    out = netease._fetch_netease_json(
        "https://music.163.com/api/song/enhance/player/url?ids=[1]&br=320000",
        "invalid json",
    )
    assert called and out["data"][0]["url"] == "https://cdn.music.126.net/a.mp3"
