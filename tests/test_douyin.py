from __future__ import annotations

import json

from platforms.extractors import douyin


def _stub_detail(monkeypatch, detail):
    monkeypatch.setattr(douyin, "resolve_aweme", lambda url: ("7653132922644313829", "https://www.douyin.com/video/7653132922644313829"))
    monkeypatch.setattr(douyin, "fetch_detail", lambda aweme_id: detail)


def test_match_url_forms():
    assert douyin.match("https://www.douyin.com/video/1234567")
    assert douyin.match("https://v.douyin.com/SyGZDomfHGU/")
    assert not douyin.match("https://www.bilibili.com/")


def test_extract_long_article(monkeypatch):
    markdown = " 1. 自我介绍\n 2. 为什么Agent经常出现幻觉？\n 3. 如何评价Agent系统？"
    _stub_detail(
        monkeypatch,
        {
            "desc": "阿里agent暑期实习一面。#阿里巴巴",
            "author": {"nickname": "懒大王成长日记"},
            "video": {"play_addr": {"url_list": ["https://example.com/header.mp4"]}, "duration": 0},
            "article_info": {"article_content": json.dumps({"markdown": markdown})},
        },
    )

    item = douyin.extract("https://v.douyin.com/SyGZDomfHGU/")

    assert item.platform == "douyin"
    assert item.info.content_type == "article"
    assert item.info.author == "懒大王成长日记"
    assert item.requires_asr is False
    assert len(item.blocks) == 3
    assert item.blocks[0] == {"type": "text", "text": "1. 自我介绍"}
    assert "自我介绍" in item.transcript[0].text


def test_extract_image_album(monkeypatch):
    _stub_detail(
        monkeypatch,
        {
            "desc": "九宫格图集",
            "author": {"nickname": "摄影师"},
            "images": [
                {"url_list": ["http://example.com/a.jpg"]},
                {"url_list": ["https://example.com/b.jpg"]},
            ],
        },
    )

    item = douyin.extract("https://v.douyin.com/abc/")

    assert item.info.content_type == "note"
    assert item.requires_asr is False
    # http is upgraded to https so the browser does not block it as mixed content
    assert item.images == ["https://example.com/a.jpg", "https://example.com/b.jpg"]
    assert {"type": "image", "src": "https://example.com/a.jpg"} in item.blocks
    assert {"type": "text", "text": "九宫格图集"} in item.blocks


def test_extract_video(monkeypatch):
    _stub_detail(
        monkeypatch,
        {
            "desc": "一条普通视频",
            "author": {"nickname": "UP主"},
            "video": {
                "play_addr": {"url_list": ["https://example.com/play.mp4"]},
                "cover": {"url_list": ["https://example.com/cover.jpg"]},
                "duration": 30000,
            },
        },
    )

    item = douyin.extract("https://www.douyin.com/video/123")

    assert item.info.content_type == "video"
    assert item.media_url == "https://example.com/play.mp4"
    assert item.info.pic == "https://example.com/cover.jpg"
    assert item.info.duration == 30
    assert item.requires_asr is True
    assert item.blocks is None


def test_article_blocks_parses_headings_and_images():
    blocks = douyin.article_blocks("# 标题\n正文段落\n![alt](https://example.com/p.jpg)")
    assert blocks == [
        {"type": "heading", "level": 1, "text": "标题"},
        {"type": "text", "text": "正文段落"},
        {"type": "image", "src": "https://example.com/p.jpg"},
    ]
