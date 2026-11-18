from __future__ import annotations

from platforms.htmlblocks import (
    blocks_to_sections,
    blocks_to_text,
    html_to_blocks,
    images_from_blocks,
    markdown_to_blocks,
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


def test_pre_and_nested_code_preserve_indentation_and_newlines():
    html = (
        '<p>Intro</p>'
        '<pre><code>\n\n  def greet(name):\n      return f"&lt;hi {name}&gt;"\n\n</code></pre>'
        '<pre>  line1\n\n  line2\n</pre>'
    )
    assert html_to_blocks(html) == [
        {"type": "text", "text": "Intro"},
        {"type": "code", "text": '  def greet(name):\n      return f"<hi {name}>"'},
        {"type": "code", "text": "  line1\n\n  line2"},
    ]


def test_blockquote_extracts_quote_and_skips_empty():
    html = (
        "<blockquote>   \n  </blockquote>"
        "<blockquote><p>First line</p><p>Second line</p></blockquote>"
        "<blockquote>  Simple quote  </blockquote>"
    )
    assert html_to_blocks(html) == [
        {"type": "quote", "text": "First line\nSecond line"},
        {"type": "quote", "text": "Simple quote"},
    ]


def test_base_url_resolves_relative_images():
    html = '<img src="/assets/pic.png"><img src="sub/other.jpg"><img src="data:image/gif;base64,R0lGOD">'
    assert html_to_blocks(html, base_url="https://example.com/posts/1") == [
        {"type": "image", "src": "https://example.com/assets/pic.png"},
        {"type": "image", "src": "https://example.com/posts/sub/other.jpg"},
    ]


def test_data_lazy_src_and_srcset_fallback():
    html = (
        '<img data-lazy-src="https://e.com/lazy2.jpg" src="data:image/gif;base64,AAA">'
        '<img srcset="https://e.com/small.jpg 320w, https://e.com/large.jpg 1024w">'
        '<img src="data:image/png;base64,AAA" srcset="https://e.com/1x.png 1x, https://e.com/2x.png 2x">'
    )
    assert html_to_blocks(html) == [
        {"type": "image", "src": "https://e.com/lazy2.jpg"},
        {"type": "image", "src": "https://e.com/large.jpg"},
        {"type": "image", "src": "https://e.com/2x.png"},
    ]


def test_blocks_to_text_and_sections_include_code_and_quote():
    blocks = [
        {"type": "heading", "level": 2, "text": "Sec 1"},
        {"type": "quote", "text": "Wise words"},
        {"type": "code", "text": "x = 1\ny = 2"},
        {"type": "text", "text": "Summary"},
    ]
    assert blocks_to_text(blocks) == "Sec 1 Wise words x = 1 y = 2 Summary"
    assert blocks_to_sections(blocks) == [
        {"title": "Sec 1", "text": "Wise words x = 1 y = 2 Summary"},
    ]


def test_markdown_to_blocks_covers_all_block_types():
    md = (
        "# Main Title\n\n"
        "Paragraph with `inline` code.\n\n"
        "> Quoted thought\n>\n> Second line\n\n"
        "```python\n  def f():\n      return 42\n```\n\n"
        "- item one\n"
        "- item two\n\n"
        "1. first step\n"
        "2. second step\n\n"
        "![Diagram](images/arch.png)\n\n"
        '<p><img src="/raw.jpg"></p>\n'
    )
    blocks = markdown_to_blocks(md, base_url="https://raw.githubusercontent.com/o/r/main/README.md")
    assert blocks == [
        {"type": "heading", "level": 1, "text": "Main Title"},
        {"type": "text", "text": "Paragraph with inline code."},
        {"type": "quote", "text": "Quoted thought\nSecond line"},
        {"type": "code", "text": "  def f():\n      return 42"},
        {"type": "text", "text": "- item one"},
        {"type": "text", "text": "- item two"},
        {"type": "text", "text": "1. first step"},
        {"type": "text", "text": "2. second step"},
        {"type": "image", "src": "https://raw.githubusercontent.com/o/r/main/images/arch.png"},
        {"type": "image", "src": "https://raw.githubusercontent.com/raw.jpg"},
    ]
    assert markdown_to_blocks("![rel](/rel.png)") == []


def test_picture_source_srcset_and_markdown_preserve_links():
    html = '<picture><source srcset="https://e.com/low.webp 1x, https://e.com/high.webp 2x"><img src="data:image/gif;base64,AAA"></picture>'
    assert html_to_blocks(html) == [{"type": "image", "src": "https://e.com/high.webp"}]

    md = "See [Guide](https://example.com/guide) and [![Badge](https://e.com/b.svg)](https://ci.example)."
    blocks = markdown_to_blocks(md, preserve_links=True)
    assert {"type": "image", "src": "https://e.com/b.svg"} in blocks
    text = " ".join(b["text"] for b in blocks if b["type"] == "text")
    assert "https://example.com/guide" in text
    assert "https://ci.example" not in text
