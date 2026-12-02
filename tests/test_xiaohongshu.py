from __future__ import annotations

import logging

import pytest

from core import VideoSummaryError
from platforms.extractors import xiaohongshu


def test_match_url_forms():
    assert xiaohongshu.match("https://www.xiaohongshu.com/explore/abc123")
    assert xiaohongshu.match("https://www.xiaohongshu.com/discovery/item/abc123")
    assert xiaohongshu.match("https://xhslink.com/abcd")
    assert xiaohongshu.match("https://xhslink.cn/o/sjxdFXK9X")
    assert not xiaohongshu.match("https://www.bilibili.com/")


def test_match_rejects_spoofed_hosts():
    assert not xiaohongshu.match("https://attacker.com/xiaohongshu.com/explore/x")
    assert not xiaohongshu.match("https://xiaohongshu.com.attacker.com/x")


def test_extract_user_profile_returns_note_list(monkeypatch):
    """User-profile URLs should return a ContentItem listing the user's notes."""
    state = {
        "user": {
            "userPageData": {
                "basicInfo": {
                    "nickname": "测试用户",
                    "avatar": "https://example.com/avatar.jpg",
                    "desc": "这是简介",
                },
                "notes": [
                    {"noteId": "abc123", "title": "第一篇笔记", "type": "note"},
                    {"noteId": "def456", "title": "第二篇视频", "type": "video"},
                ],
            }
        }
    }
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/user/profile/68935df100000000280349f4"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: state)

    item = xiaohongshu.extract("https://www.xiaohongshu.com/user/profile/68935df100000000280349f4")

    assert item.platform == "xiaohongshu"
    assert item.info.content_type == "profile"
    assert item.info.author == "测试用户"
    assert item.info.owner_pic == "https://example.com/avatar.jpg"
    assert item.info.description == "这是简介"
    # Transcript should list both notes
    transcript = item.transcript[0].text
    assert "测试用户" in transcript
    assert "第一篇笔记" in transcript
    assert "第二篇视频" in transcript
    assert "2 条笔记" in transcript
    # Blocks should exist
    assert item.blocks is not None
    assert len(item.blocks) > 0


def test_parse_note_id_from_path():
    assert (
        xiaohongshu.parse_note_id("https://www.xiaohongshu.com/explore/6512abcdef0123")
        == "6512abcdef0123"
    )
    assert (
        xiaohongshu.parse_note_id("https://www.xiaohongshu.com/discovery/item/deadBEEF")
        == "deadBEEF"
    )
    assert xiaohongshu.parse_note_id("https://www.xiaohongshu.com/user/profile/x") is None


def test_first_video_url_upgrades_http_and_recurses():
    value = {
        "media": {
            "stream": {
                "h264": [
                    {"backupUrl": "http://sns-video.xhscdn.com/clip.mp4"},
                ]
            }
        }
    }
    assert (
        xiaohongshu.first_video_url(value)
        == "https://sns-video.xhscdn.com/clip.mp4"
    )


def test_first_video_url_returns_none_when_absent():
    assert xiaohongshu.first_video_url({"capa": {"duration": 5}}) is None
    assert xiaohongshu.first_video_url(None) is None


def test_video_duration_reads_capa():
    assert xiaohongshu.video_duration({"capa": {"duration": 42}}) == 42
    assert xiaohongshu.video_duration({"capa": {"duration": 0}}) is None
    assert xiaohongshu.video_duration({}) is None
    assert xiaohongshu.video_duration(None) is None


def test_pick_image_url_prefers_url_default():
    item = {
        "urlDefault": "http://sns-img.xhscdn.com/default.jpg",
        "url": "https://sns-img.xhscdn.com/other.jpg",
    }
    assert (
        xiaohongshu.pick_image_url(item)
        == "https://sns-img.xhscdn.com/default.jpg"
    )


def test_pick_image_url_falls_back_to_info_list_scenes():
    item = {
        "url": "",
        "infoList": [
            {"imageScene": "WB_PRV", "url": "https://e.com/prv.jpg"},
            {"imageScene": "WB_DFT", "url": "https://e.com/dft.jpg"},
        ],
    }
    assert xiaohongshu.pick_image_url(item) == "https://e.com/dft.jpg"


def test_image_urls_collects_and_skips_invalid():
    value = [
        {"urlDefault": "https://e.com/a.jpg"},
        "not-a-dict",
        {"url": "ftp://e.com/skip.jpg"},
        {"url": "https://e.com/b.jpg"},
    ]
    assert xiaohongshu.image_urls(value) == [
        "https://e.com/a.jpg",
        "https://e.com/b.jpg",
    ]


def test_build_blocks_images_then_paragraphs():
    blocks = xiaohongshu.build_blocks(
        "第一段\n  \n第二段", ["https://e.com/a.jpg", "https://e.com/b.jpg"]
    )
    assert blocks == [
        {"type": "image", "src": "https://e.com/a.jpg"},
        {"type": "image", "src": "https://e.com/b.jpg"},
        {"type": "text", "text": "第一段"},
        {"type": "text", "text": "第二段"},
    ]


def test_extract_initial_state_parses_and_strips_undefined():
    html = (
        '<script>window.__INITIAL_STATE__={"a":undefined,"b":1}</script>'
    )
    assert xiaohongshu.extract_initial_state(html) == {"a": None, "b": 1}


def test_extract_initial_state_missing_raises():
    with pytest.raises(VideoSummaryError):
        xiaohongshu.extract_initial_state("<html>no state</html>")


def test_extract_note_from_note_detail_map():
    note = {"noteId": "abc", "title": "标题", "desc": "正文"}
    state = {"note": {"noteDetailMap": {"abc": {"note": note}}}}
    assert xiaohongshu.extract_note(state) is note


def test_extract_note_missing_raises():
    with pytest.raises(VideoSummaryError):
        xiaohongshu.extract_note({"note": {"noteDetailMap": {}}})


def _state(note: dict) -> dict:
    return {"note": {"noteDetailMap": {note.get("noteId", "x"): {"note": note}}}}


def test_extract_video_note(monkeypatch):
    note = {
        "noteId": "vid123",
        "title": "视频笔记",
        "desc": "描述",
        "user": {"nickname": "作者", "avatar": "http://example.com/avatar.jpg"},
        "video": {
            "media": {"stream": {"h264": [{"masterUrl": "https://e.com/v.mp4"}]}},
            "capa": {"duration": 30},
        },
    }
    monkeypatch.setattr(
        xiaohongshu,
        "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/explore/vid123"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: _state(note))

    item = xiaohongshu.extract("https://www.xiaohongshu.com/explore/vid123")

    assert item.platform == "xiaohongshu"
    assert item.info.content_type == "video"
    assert item.info.author == "作者"
    # http is upgraded to https so the browser does not block it as mixed content
    assert item.info.owner_pic == "https://example.com/avatar.jpg"
    assert item.info.duration == 30
    assert item.media_url == "https://e.com/v.mp4"
    assert item.requires_asr is True
    assert item.blocks is None


def test_extract_image_note(monkeypatch):
    note = {
        "noteId": "img123",
        "title": "图文笔记",
        "desc": "第一段\n第二段",
        "user": {"nickname": "摄影师", "avatar": "https://example.com/photo-avatar.jpg"},
        "imageList": [{"urlDefault": "https://e.com/a.jpg"}],
    }
    monkeypatch.setattr(
        xiaohongshu,
        "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/explore/img123"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: _state(note))

    item = xiaohongshu.extract("https://www.xiaohongshu.com/explore/img123")

    assert item.info.content_type == "note"
    assert item.requires_asr is False
    assert item.info.owner_pic == "https://example.com/photo-avatar.jpg"
    assert item.images == ["https://e.com/a.jpg"]
    assert item.transcript_source == "text"
    assert "图文笔记" in item.transcript[0].text
    assert "第一段" in item.transcript[0].text
    assert {"type": "image", "src": "https://e.com/a.jpg"} in item.blocks
    assert item.info.pic == "https://e.com/a.jpg"


def test_extract_video_note_pic_is_first_image(monkeypatch):
    note = {
        "noteId": "vid456",
        "title": "视频笔记",
        "desc": "描述",
        "user": {"nickname": "作者", "avatar": "https://example.com/video-avatar.jpg"},
        "video": {
            "media": {"stream": {"h264": [{"masterUrl": "https://e.com/v.mp4"}]}},
            "capa": {"duration": 30},
        },
        "imageList": [{"urlDefault": "https://e.com/cover-frame.jpg"}],
    }
    monkeypatch.setattr(
        xiaohongshu,
        "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/explore/vid456"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: _state(note))

    item = xiaohongshu.extract("https://www.xiaohongshu.com/explore/vid456")

    assert item.info.pic == "https://e.com/cover-frame.jpg"


def test_extract_note_pic_is_none_without_images(monkeypatch):
    note = {
        "noteId": "noimg",
        "title": "无图笔记",
        "desc": "纯文字",
        "user": {"nickname": "作者", "avatar": "https://example.com/noimg-avatar.jpg"},
    }
    monkeypatch.setattr(
        xiaohongshu,
        "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/explore/noimg"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: _state(note))

    item = xiaohongshu.extract("https://www.xiaohongshu.com/explore/noimg")

    assert item.info.pic is None
    assert item.info.owner_pic == "https://example.com/noimg-avatar.jpg"


# --- New tests for uncovered paths ---

def test_extract_video_without_desc_no_transcript(monkeypatch):
    note = {
        "noteId": "v2",
        "title": "视频",
        "desc": "",
        "user": {"nickname": "U", "avatar": "https://e.com/a.jpg"},
        "video": {
            "media": {"stream": {"h264": [{"masterUrl": "https://e.com/v.mp4"}]}},
            "capa": {"duration": 15},
        },
    }
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/explore/v2"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: _state(note))

    item = xiaohongshu.extract("https://www.xiaohongshu.com/explore/v2")
    assert item.info.content_type == "video"
    assert item.info.description is None


def test_extract_image_note_no_desc_no_transcript(monkeypatch):
    note = {
        "noteId": "i2",
        "title": "纯图",
        "desc": "",
        "user": {"nickname": "U", "avatar": "https://e.com/a.jpg"},
        "imageList": [{"urlDefault": "https://e.com/a.jpg"}],
    }
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/explore/i2"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: _state(note))

    item = xiaohongshu.extract("https://www.xiaohongshu.com/explore/i2")
    assert item.info.content_type == "note"
    assert item.transcript is None
    assert item.transcript_source is None
    assert item.blocks == [{"type": "image", "src": "https://e.com/a.jpg"}]


def test_fetch_page_url_error_fallback(monkeypatch):
    import urllib.error

    def fake_open(req, timeout=20):
        raise urllib.error.URLError("fail")

    monkeypatch.setattr(xiaohongshu.urllib.request, "urlopen", fake_open)
    monkeypatch.setattr(xiaohongshu, "fetch_text", lambda url, **kw: "page content")

    html, final_url = xiaohongshu.fetch_page("https://www.xiaohongshu.com/explore/x")
    assert html == "page content"


def test_fetch_page_falls_back_to_mobile_shell_on_login_wall(monkeypatch):
    """A desktop request bounced to /login must be retried in the iOS share shell."""
    note_url = (
        "https://www.xiaohongshu.com/discovery/item/69d9a58b0000000023012b56"
        "?xsec_token=TOKEN&xsec_source=app_share"
    )
    login_url = (
        "https://www.xiaohongshu.com/login?redirectPath="
        + xiaohongshu.urllib.parse.quote(note_url, safe="")
    )
    calls = []
    valid_state = '<script>window.__INITIAL_STATE__={"noteData":{"normalNotePreloadData":{"noteId":"69d9a58b0000000023012b56","title":"笔记"}}};</script>'

    def fake_fetch(url, user_agent):
        calls.append((url, user_agent))
        if len(calls) == 1:
            return "<html>登录</html>", login_url
        assert "app_platform=ios" in url
        return valid_state, note_url

    monkeypatch.setattr(xiaohongshu, "_fetch_html", fake_fetch)

    html, final_url = xiaohongshu.fetch_page("https://xhslink.cn/o/sjxdFXK9X")

    assert "__INITIAL_STATE__" in html
    assert final_url == note_url
    assert len(calls) == 2
    assert calls[0][1] == xiaohongshu._DESKTOP_UA
    assert calls[1][1] == xiaohongshu._MOBILE_UA


def test_fetch_page_keeps_desktop_result_when_not_walled(monkeypatch):
    calls = []

    def fake_fetch(url, user_agent):
        calls.append(url)
        return '<script>window.__INITIAL_STATE__={"noteData":{"normalNotePreloadData":{"noteId":"abc123","title":"笔记"}}};</script>', url

    monkeypatch.setattr(xiaohongshu, "_fetch_html", fake_fetch)

    html, final_url = xiaohongshu.fetch_page("https://www.xiaohongshu.com/explore/abc123")

    assert final_url == "https://www.xiaohongshu.com/explore/abc123"
    assert calls == ["https://www.xiaohongshu.com/explore/abc123"]


def test_extract_reads_nick_name_from_mobile_shell(monkeypatch):
    note = {
        "noteId": "69d9a58b0000000023012b56",
        "title": "手机壳页笔记",
        "desc": "正文",
        "user": {"userId": "u1", "nickName": "虐豆狂人孟德尔"},
        "imageList": [{"url": "http://sns-webpic-qc.xhscdn.com/a.jpg"}],
    }
    monkeypatch.setattr(
        xiaohongshu,
        "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/discovery/item/x"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: {"noteData": {}})
    monkeypatch.setattr(xiaohongshu, "extract_note", lambda state: note)

    item = xiaohongshu.extract("https://xhslink.cn/o/sjxdFXK9X")

    assert item.info.author == "虐豆狂人孟德尔"
    assert item.info.owner == "虐豆狂人孟德尔"
    assert item.info.pic == "https://sns-webpic-qc.xhscdn.com/a.jpg"


def test_extract_note_from_note_data(monkeypatch):
    note = {"noteId": "nd1", "title": "From NoteData", "desc": "body"}
    state = {"noteData": {"data": {"noteData": note}}}
    result = xiaohongshu.extract_note(state)
    assert result is note


def test_extract_note_from_note_data_preload(monkeypatch):
    note = {"noteId": "nd2", "title": "From Preload", "desc": "body"}
    state = {"noteData": {"normalNotePreloadData": note}}
    result = xiaohongshu.extract_note(state)
    assert result is note


def test_extract_note_note_data_empty(monkeypatch):
    state = {"noteData": {}}
    with pytest.raises(VideoSummaryError, match="未能从小红书页面中提取笔记内容"):
        xiaohongshu.extract_note(state)


def test_is_note_candidate_false_for_non_dict():
    assert xiaohongshu.is_note_candidate("string") is False
    assert xiaohongshu.is_note_candidate(123) is False
    assert xiaohongshu.is_note_candidate(None) is False
    assert xiaohongshu.is_note_candidate([]) is False


def test_is_note_candidate_no_matching_keys():
    assert xiaohongshu.is_note_candidate({"other": "value"}) is False


def test_first_video_url_with_url_key():
    result = xiaohongshu.first_video_url(
        {"stream": {"h264": [{"url": "http://e.com/via-url.mp4"}]}}
    )
    assert result == "https://e.com/via-url.mp4"


def test_first_video_url_with_src_key():
    result = xiaohongshu.first_video_url(
        {"media": {"src": "http://e.com/via-src.mp4"}}
    )
    assert result == "https://e.com/via-src.mp4"


def test_image_urls_non_list():
    assert xiaohongshu.image_urls(None) == []
    assert xiaohongshu.image_urls("not list") == []


def test_upgrade_scheme_non_http():
    assert xiaohongshu.upgrade_scheme("ftp://e.com/file") is None
    assert xiaohongshu.upgrade_scheme(None) is None
    assert xiaohongshu.upgrade_scheme(123) is None


def test_parse_note_id_item_path():
    assert (
        xiaohongshu.parse_note_id("https://www.xiaohongshu.com/item/abc123def456")
        == "abc123def456"
    )


def test_parse_note_id_no_match():
    assert xiaohongshu.parse_note_id("https://www.xiaohongshu.com/") is None


def test_pick_image_url_falls_back_to_info_list_values():
    item = {
        "url": "",
        "infoList": [
            {"imageScene": "scene1", "url": "http://e.com/scene1.jpg"},
        ],
    }
    assert xiaohongshu.pick_image_url(item) == "https://e.com/scene1.jpg"


def test_pick_image_url_no_candidates():
    item = {"url": "", "infoList": []}
    assert xiaohongshu.pick_image_url(item) is None


def test_build_blocks_empty_desc():
    assert xiaohongshu.build_blocks("", []) == []


def test_extract_image_note_without_nickname(monkeypatch):
    note = {
        "noteId": "nn",
        "title": "无名",
        "desc": "正文",
        "user": {},
        "imageList": [{"urlDefault": "https://e.com/a.jpg"}],
    }
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/explore/nn"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: _state(note))

    item = xiaohongshu.extract("https://www.xiaohongshu.com/explore/nn")
    assert item.info.author is None
    assert item.info.owner_pic is None


def test_extract_image_note_caps_ocr_image_count(monkeypatch):
    images = [{"urlDefault": f"https://e.com/{i}.jpg"} for i in range(30)]
    note = {
        "noteId": "manyimg",
        "title": "多图笔记",
        "desc": "描述",
        "user": {"nickname": "用户"},
        "imageList": images,
    }
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/explore/manyimg"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: _state(note))

    seen_urls = []

    def fake_download_image(url, work_dir):
        seen_urls.append(url)
        return work_dir / "fake.jpg"

    monkeypatch.setattr(xiaohongshu, "download_image", fake_download_image)
    monkeypatch.setattr(xiaohongshu, "ocr_images", lambda paths: "识别文本")

    item = xiaohongshu.extract("https://www.xiaohongshu.com/explore/manyimg")

    assert len(seen_urls) == xiaohongshu.MAX_OCR_IMAGES
    assert "识别文本" in item.transcript[0].text


def test_extract_image_note_logs_and_swallows_ocr_failure(monkeypatch, caplog):
    note = {
        "noteId": "ocrfail",
        "title": "图文笔记",
        "desc": "正文内容",
        "user": {"nickname": "用户"},
        "imageList": [{"urlDefault": "https://e.com/a.jpg"}],
    }
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/explore/ocrfail"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: _state(note))

    def raise_download_error(url, work_dir):
        raise RuntimeError("network boom")

    monkeypatch.setattr(xiaohongshu, "download_image", raise_download_error)

    with caplog.at_level(logging.WARNING, logger="platforms.extractors.xiaohongshu"):
        item = xiaohongshu.extract("https://www.xiaohongshu.com/explore/ocrfail")

    assert any("ocrfail" in record.message for record in caplog.records)
    # OCR failure degrades gracefully to desc-only text instead of crashing.
    assert "正文内容" in item.transcript[0].text


# --- Profile extraction tests ---


def test_find_note_list_from_user_page_data():
    state = {
        "user": {
            "userPageData": {
                "notes": [
                    {"noteId": "a1", "title": "笔记A"},
                    {"noteId": "b2", "title": "笔记B"},
                ]
            }
        }
    }
    result = xiaohongshu._find_note_list(state)
    assert len(result) == 2
    assert result[0]["noteId"] == "a1"
    assert result[1]["noteId"] == "b2"


def test_find_note_list_from_user_notes():
    state = {
        "user": {
            "notes": [{"noteId": "x1", "title": "X"}]
        }
    }
    result = xiaohongshu._find_note_list(state)
    assert len(result) == 1
    assert result[0]["noteId"] == "x1"


def test_find_note_list_from_note_detail_map():
    state = {
        "note": {
            "noteDetailMap": {
                "id1": {"note": {"noteId": "id1", "title": "MapNote"}},
            }
        }
    }
    result = xiaohongshu._find_note_list(state)
    assert len(result) == 1
    assert result[0]["noteId"] == "id1"


def test_find_note_list_empty():
    assert xiaohongshu._find_note_list({}) == []
    assert xiaohongshu._find_note_list({"user": {}}) == []


def test_clean_note_list_skips_invalid():
    notes = [
        {"noteId": "ok1", "title": "OK"},
        {},  # no noteId
        "string",  # not a dict
        {"id": "ok2", "title": "OK2"},
    ]
    result = xiaohongshu._clean_note_list(notes)
    assert len(result) == 2
    assert result[0]["noteId"] == "ok1"
    assert result[1]["noteId"] == "ok2"


def test_clean_note_list_infers_video_type():
    # When "type" is absent, it should infer from the presence of "video" key.
    notes = [
        {"noteId": "v1", "video": {}},
        {"noteId": "n1"},
        {"noteId": "v2", "type": "video"},
        {"noteId": "n2", "type": "note"},
    ]
    result = xiaohongshu._clean_note_list(notes)
    assert result[0]["type"] == "video"  # inferred from video key
    assert result[1]["type"] == "note"   # no video key
    assert result[2]["type"] == "video"  # explicit type
    assert result[3]["type"] == "note"   # explicit type


def test_extract_profile_empty_notes(monkeypatch):
    """Profile with zero notes should still return a valid ContentItem."""
    state = {
        "user": {
            "userPageData": {
                "basicInfo": {"nickname": "空主页"},
                "notes": [],
            }
        }
    }
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/user/profile/empty"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: state)

    item = xiaohongshu.extract("https://www.xiaohongshu.com/user/profile/empty")
    assert item.info.content_type == "profile"
    assert "0 条笔记" in item.transcript[0].text


def test_extract_short_link_redirecting_to_profile(monkeypatch):
    """A share short link (xhslink.com) that redirects to a user profile should
    be treated as a note list, not a single note."""
    state = {
        "user": {
            "userPageData": {
                "basicInfo": {"nickname": "测试用户"},
                "notes": [{"noteId": "n1", "title": "笔记1"}],
            }
        }
    }
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/user/profile/abc123"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: state)

    item = xiaohongshu.extract("http://xhslink.com/a/xyz")
    assert item.info.content_type == "profile"
    assert item.info.title == "测试用户的主页"
    assert "笔记1" in item.transcript[0].text


def test_extract_expired_token_redirect_raises_clear_error(monkeypatch):
    """An expired xsec_token redirects the profile page to a login/error shell;
    the extractor should raise the clear expired-link hint instead of a
    confusing "no INITIAL_STATE" error."""
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: (
            "<html></html>",
            "https://www.xiaohongshu.com/website-login/error?redirectPath=https%3A%2F%2Fwww.xiaohongshu.com%2Fuser%2Fprofile%2Fx",
        ),
    )
    with pytest.raises(VideoSummaryError, match="已失效或需要登录"):
        xiaohongshu.extract("https://www.xiaohongshu.com/user/profile/deadbeef0000000000000001")


def test_extract_profile_style_note_url_uses_note_path(monkeypatch):
    """/user/profile/{userId}/{noteId} is a single-note link copied from the
    profile page, NOT a profile page — extract() must parse the note."""
    state = {
        "note": {
            "noteDetailMap": {
                "6a7b08d400000000280091d8": {
                    "note": {
                        "noteId": "6a7b08d400000000280091d8",
                        "title": "单条笔记标题",
                        "desc": "正文内容",
                        "user": {"nickname": "婆婆不内耗"},
                        "imageList": [],
                    }
                }
            }
        }
    }
    monkeypatch.setattr(xiaohongshu, "fetch_page", lambda url: ("<html></html>", url))
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: state)

    item = xiaohongshu.extract(
        "https://www.xiaohongshu.com/user/profile/6959e9a3000000000300d3d9/"
        "6a7b08d400000000280091d8?xsec_token=abc"
    )
    assert item.info.content_type == "note"
    assert item.info.title == "单条笔记标题"
    assert item.info.author == "婆婆不内耗"
    assert item.info.external_id == "6a7b08d400000000280091d8"


def test_extract_profile_note_list_helper(monkeypatch):
    """extract_profile_note_list returns (final_url, cleaned notes) for the
    playlist resolver without building a full ContentItem."""
    state = {
        "user": {
            "userPageData": {
                "basicInfo": {"nickname": "用户"},
                "notes": [
                    {"noteId": "a1", "title": "笔记A"},
                    {"noteId": "b2", "title": "笔记B", "type": "video"},
                ],
            }
        }
    }
    monkeypatch.setattr(
        xiaohongshu, "fetch_page",
        lambda url: ("<html></html>", "https://www.xiaohongshu.com/user/profile/xyz"),
    )
    monkeypatch.setattr(xiaohongshu, "extract_initial_state", lambda html: state)

    final_url, notes = xiaohongshu.extract_profile_note_list(
        "https://www.xiaohongshu.com/user/profile/xyz"
    )
    assert final_url == "https://www.xiaohongshu.com/user/profile/xyz"
    assert [n["noteId"] for n in notes] == ["a1", "b2"]
    assert notes[1]["type"] == "video"
