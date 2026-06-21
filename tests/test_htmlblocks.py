from __future__ import annotations

from platforms.htmlblocks import (
    blocks_to_sections,
    blocks_to_text,
    html_to_blocks,
    images_from_blocks,
)


def test_preserves_reading_order():
    html = '<h2>标题</h2><p>段落一</p><img src="http://e.com/a.jpg"><p>段落二</p>'
    assert html_to_blocks(html) == [
        {"type": "heading", "level": 2, "text": "标题"},
        {"type": "text", "text": "段落一"},
        {"type": "image", "src": "http://e.com/a.jpg"},
        {"type": "text", "text": "段落二"},
    ]


def test_heading_levels():
    blocks = html_to_blocks("<h1>一</h1><h3>三</h3>")
    assert [(b["level"], b["text"]) for b in blocks] == [(1, "一"), (3, "三")]


def test_lazy_image_sources():
    # data-original (zhihu) and data-src (wechat) win over the placeholder src.
    blocks = html_to_blocks(
        '<img data-original="http://e.com/o.jpg" src="http://e.com/placeholder.jpg">'
        '<img data-src="http://e.com/lazy.jpg">'
    )
    assert [b["src"] for b in blocks] == ["http://e.com/o.jpg", "http://e.com/lazy.jpg"]


def test_non_http_image_is_skipped():
    assert html_to_blocks('<img src="/relative.jpg"><p>正文</p>') == [
        {"type": "text", "text": "正文"}
    ]


def test_script_and_style_are_ignored():
    html = "<style>.a{color:red}</style><p>真正内容</p><script>var x=1;</script>"
    assert html_to_blocks(html) == [{"type": "text", "text": "真正内容"}]


def test_blocks_to_text_joins_text_and_headings_skips_images():
    blocks = [
        {"type": "heading", "level": 2, "text": "标题"},
        {"type": "image", "src": "http://e.com/a.jpg"},
        {"type": "text", "text": "正文"},
    ]
    # clean_text collapses the join newline into a space.
    assert blocks_to_text(blocks) == "标题 正文"


def test_blocks_to_sections_groups_under_headings():
    blocks = [
        {"type": "text", "text": "引言"},
        {"type": "heading", "level": 2, "text": "第一节"},
        {"type": "text", "text": "内容A"},
        {"type": "heading", "level": 2, "text": "第二节"},
        {"type": "text", "text": "内容B"},
    ]
    assert blocks_to_sections(blocks) == [
        {"title": "", "text": "引言"},
        {"title": "第一节", "text": "内容A"},
        {"title": "第二节", "text": "内容B"},
    ]


def test_images_from_blocks_dedupes_preserving_order():
    blocks = [
        {"type": "image", "src": "http://e.com/a.jpg"},
        {"type": "text", "text": "x"},
        {"type": "image", "src": "http://e.com/b.jpg"},
        {"type": "image", "src": "http://e.com/a.jpg"},
    ]
    assert images_from_blocks(blocks) == ["http://e.com/a.jpg", "http://e.com/b.jpg"]
