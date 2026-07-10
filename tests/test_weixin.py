from __future__ import annotations

import pytest

from core import VideoSummaryError
from platforms.extractors import weixin


def test_match_url_forms():
    assert weixin.match("https://mp.weixin.qq.com/s/abcDEF123")
    assert weixin.match("https://mp.weixin.qq.com/s?__biz=x&mid=1&idx=2&sn=abc")
    assert not weixin.match("https://www.bilibili.com/")


def test_match_rejects_spoofed_hosts():
    assert not weixin.match("https://attacker.com/mp.weixin.qq.com/s/x")
    assert not weixin.match("https://mp.weixin.qq.com.attacker.com/s/x")


def test_parse_article_id_short_link():
    assert weixin.parse_article_id("https://mp.weixin.qq.com/s/AbC-123_x") == "AbC-123_x"


def test_parse_article_id_long_link_uses_mid_idx():
    url = "https://mp.weixin.qq.com/s?__biz=MzA5&mid=2650000&idx=1&sn=deadbeef"
    assert weixin.parse_article_id(url) == "2650000_1"


def test_parse_article_id_falls_back_to_sn():
    url = "https://mp.weixin.qq.com/s?__biz=MzA5&sn=deadbeef"
    assert weixin.parse_article_id(url) == "deadbeef"


def test_parse_article_id_none_when_no_signal():
    assert weixin.parse_article_id("https://mp.weixin.qq.com/s?__biz=MzA5") is None


def test_slice_js_content_balances_nested_divs():
    html = (
        "<div>chrome</div>"
        '<div id="js_content">'
        "<p>正文</p><div>嵌套</div>"
        "</div>"
        "<div>footer</div>"
    )
    inner = weixin.slice_js_content(html)
    assert inner == "<p>正文</p><div>嵌套</div>"


def test_slice_js_content_ignores_div_in_scripts():
    html = (
        "<script>var x = '<div></div>';</script>"
        '<div id="js_content"><p>真正内容</p></div>'
    )
    inner = weixin.slice_js_content(html)
    assert inner == "<p>真正内容</p>"


def test_slice_js_content_missing_returns_none():
    assert weixin.slice_js_content("<html><body>no content</body></html>") is None


def test_meta_content_unescapes_entities():
    html = '<meta property="og:title" content="A &amp; B">'
    assert weixin.meta_content(html, "og:title") == "A & B"
    assert weixin.meta_content(html, "og:description") is None


def test_article_title_reads_activity_name():
    html = '<h1 class="rich_media_title" id="activity-name">  标题文字  </h1>'
    assert weixin.article_title(html).strip() == "标题文字"


def test_account_name_handles_htmldecode_wrapper_and_escapes():
    html = r'var nickname = htmlDecode("张三\"工作室");'
    assert weixin.account_name(html) == '张三"工作室'


def test_account_name_plain():
    assert weixin.account_name('var nickname = "示例公众号";') == "示例公众号"


def test_account_name_missing():
    assert weixin.account_name("<html>no nickname</html>") is None


def test_extract_builds_article(monkeypatch):
    page_html = (
        '<meta property="og:title" content="文章标题">'
        '<meta property="og:description" content="文章摘要">'
        'var nickname = "公众号名";'
        '<div id="js_content">'
        "<h2>小标题</h2><p>正文段落</p>"
        '<img data-src="https://e.com/pic.jpg">'
        "</div>"
    )
    monkeypatch.setattr(
        weixin,
        "fetch_page",
        lambda url: (page_html, "https://mp.weixin.qq.com/s/token123"),
    )

    item = weixin.extract("https://mp.weixin.qq.com/s/token123")

    assert item.platform == "weixin"
    assert item.info.content_type == "article"
    assert item.info.title == "文章标题"
    assert item.info.description == "文章摘要"
    assert item.info.author == "公众号名"
    assert item.info.external_id == "token123"
    assert item.requires_asr is False
    assert item.transcript_source == "text"
    assert "正文段落" in item.transcript[0].text
    assert item.images == ["https://e.com/pic.jpg"]
    assert {"type": "heading", "level": 2, "text": "小标题"} in item.blocks
    assert item.info.metadata["sections"]


def test_extract_no_content_raises(monkeypatch):
    monkeypatch.setattr(
        weixin,
        "fetch_page",
        lambda url: ("<html>deleted</html>", "https://mp.weixin.qq.com/s/x"),
    )
    with pytest.raises(VideoSummaryError):
        weixin.extract("https://mp.weixin.qq.com/s/x")


def test_extract_empty_body_raises(monkeypatch):
    monkeypatch.setattr(
        weixin,
        "fetch_page",
        lambda url: ('<div id="js_content"></div>', "https://mp.weixin.qq.com/s/x"),
    )
    with pytest.raises(VideoSummaryError):
        weixin.extract("https://mp.weixin.qq.com/s/x")


# --- New tests for uncovered paths ---

def test_extract_og_title_falls_back_to_article_title(monkeypatch):
    page_html = (
        '<h1 id="activity-name">活动标题</h1>'
        'var nickname = "号";'
        '<div id="js_content"><p>正文</p></div>'
    )
    monkeypatch.setattr(
        weixin, "fetch_page",
        lambda url: (page_html, "https://mp.weixin.qq.com/s/token"),
    )
    item = weixin.extract("https://mp.weixin.qq.com/s/token")
    assert item.info.title == "活动标题"


def test_extract_no_og_title_no_article_title_uses_default(monkeypatch):
    page_html = (
        'var nickname = "号";'
        '<div id="js_content"><p>正文</p></div>'
    )
    monkeypatch.setattr(
        weixin, "fetch_page",
        lambda url: (page_html, "https://mp.weixin.qq.com/s/token"),
    )
    item = weixin.extract("https://mp.weixin.qq.com/s/token")
    assert item.info.title == "公众号文章"


def test_extract_missing_og_description(monkeypatch):
    page_html = (
        '<meta property="og:title" content="标题">'
        'var nickname = "号";'
        '<div id="js_content"><p>正文</p></div>'
    )
    monkeypatch.setattr(
        weixin, "fetch_page",
        lambda url: (page_html, "https://mp.weixin.qq.com/s/token"),
    )
    item = weixin.extract("https://mp.weixin.qq.com/s/token")
    assert item.info.description is None


def test_extract_no_author(monkeypatch):
    page_html = (
        '<meta property="og:title" content="标题">'
        '<div id="js_content"><p>正文</p></div>'
    )
    monkeypatch.setattr(
        weixin, "fetch_page",
        lambda url: (page_html, "https://mp.weixin.qq.com/s/token"),
    )
    item = weixin.extract("https://mp.weixin.qq.com/s/token")
    assert item.info.author is None


def test_fetch_page_http_error(monkeypatch):
    import urllib.error

    def fake_open(req, timeout=20):
        raise urllib.error.HTTPError(
            "https://mp.weixin.qq.com/s/x", 404, "Not Found", {}, None,
        )

    monkeypatch.setattr(weixin.urllib.request, "urlopen", fake_open)
    with pytest.raises(VideoSummaryError, match="HTTP 404"):
        weixin.fetch_page("https://mp.weixin.qq.com/s/x")


def test_fetch_page_url_error(monkeypatch):
    import urllib.error

    def fake_open(req, timeout=20):
        raise urllib.error.URLError("timeout")

    monkeypatch.setattr(weixin.urllib.request, "urlopen", fake_open)
    with pytest.raises(VideoSummaryError, match="timeout"):
        weixin.fetch_page("https://mp.weixin.qq.com/s/x")


def test_fetch_page_generic_exception(monkeypatch):
    def fake_open(req, timeout=20):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(weixin.urllib.request, "urlopen", fake_open)
    with pytest.raises(VideoSummaryError, match="unexpected"):
        weixin.fetch_page("https://mp.weixin.qq.com/s/x")


def test_slice_js_content_unclosed_div():
    html = '<div id="js_content"><p>open div<div>nested</p>'
    inner = weixin.slice_js_content(html)
    # Depth never reaches 0, so it returns everything from start
    assert inner is not None
    assert "open div" in inner


def test_slice_js_content_cleans_comments():
    html = (
        '<!-- comment with <div> inside -->'
        '<div id="js_content"><p>real</p></div>'
    )
    inner = weixin.slice_js_content(html)
    assert inner == "<p>real</p>"


def test_meta_content_with_name_attribute():
    html = '<meta name="description" content="named desc">'
    # meta_content only matches `property=` attribute, not `name=`
    assert weixin.meta_content(html, "description") is None


def test_article_title_no_match():
    assert weixin.article_title("<html></html>") is None


def test_account_name_without_nickname():
    assert weixin.account_name('var other = "x";') is None


def test_parse_article_id_no_mid_or_sn():
    url = "https://mp.weixin.qq.com/s?__biz=x"
    assert weixin.parse_article_id(url) is None


def test_extract_without_nickname_author_none(monkeypatch):
    page_html = (
        '<meta property="og:title" content="标题">'
        '<div id="js_content"><p>正文</p></div>'
    )
    monkeypatch.setattr(
        weixin, "fetch_page",
        lambda url: (page_html, "https://mp.weixin.qq.com/s/token"),
    )
    item = weixin.extract("https://mp.weixin.qq.com/s/token")
    assert item.info.author is None
