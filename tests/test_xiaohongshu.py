from __future__ import annotations

import json

import pytest

from core import VideoSummaryError
from platforms.extractors import xiaohongshu


def test_match_url_forms():
    assert xiaohongshu.match("https://www.xiaohongshu.com/explore/abc123")
    assert xiaohongshu.match("https://www.xiaohongshu.com/discovery/item/abc123")
    assert xiaohongshu.match("https://xhslink.com/abcd")
    assert not xiaohongshu.match("https://www.bilibili.com/")


def test_match_rejects_spoofed_hosts():
    assert not xiaohongshu.match("https://attacker.com/xiaohongshu.com/explore/x")
    assert not xiaohongshu.match("https://xiaohongshu.com.attacker.com/x")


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
