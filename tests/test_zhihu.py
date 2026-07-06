from __future__ import annotations

import gzip
import json
import zlib

import pytest

from core import VideoSummaryError
from platforms.extractors import zhihu


def test_match_url_forms():
    assert zhihu.match("https://www.zhihu.com/question/1/answer/2")
    assert zhihu.match("https://zhuanlan.zhihu.com/p/123456")
    assert not zhihu.match("https://link.zhihu.com/?target=x")
    assert not zhihu.match("https://www.bilibili.com/")


def test_parse_answer_id():
    assert (
        zhihu.parse_answer_id("https://www.zhihu.com/question/111/answer/222")
        == "222"
    )
    assert zhihu.parse_answer_id("https://zhuanlan.zhihu.com/p/123") is None


def test_parse_article_id():
    assert zhihu.parse_article_id("https://zhuanlan.zhihu.com/p/987654") == "987654"
    assert zhihu.parse_article_id("https://www.zhihu.com/question/1/answer/2") is None


def test_decode_response_body_gzip_and_deflate():
    raw = "你好".encode("utf-8")
    assert zhihu.decode_response_body(raw, None) == raw
    assert zhihu.decode_response_body(gzip.compress(raw), "gzip") == raw
    assert zhihu.decode_response_body(zlib.compress(raw), "deflate") == raw


def test_extract_initial_state_from_js_initialdata():
    payload = json.dumps({"initialState": {"entities": {"answers": {}}}})
    html = f'<script id="js-initialData" type="application/json">{payload}</script>'
    assert zhihu.extract_initial_state(html) == {"entities": {"answers": {}}}


def test_extract_initial_state_window_fallback():
    payload = json.dumps({"initialState": {"entities": {"articles": {}}}})
    # With semicolon
    html = f"<script>window.__INITIAL_STATE__ = {payload};</script>"
    assert zhihu.extract_initial_state(html) == {"entities": {"articles": {}}}
    # Without semicolon
    html_no_semi = f"<script>window.__INITIAL_STATE__ = {payload}</script>"
    assert zhihu.extract_initial_state(html_no_semi) == {"entities": {"articles": {}}}


def test_extract_initial_state_without_initialstate_key_returns_empty():
    # Quirk: when the parsed JSON has no "initialState" key, .get(..., {})
    # silently yields an empty dict rather than the raw payload.
    payload = json.dumps({"entities": {"articles": {}}})
    html = f'<script id="js-initialData" type="application/json">{payload}</script>'
    assert zhihu.extract_initial_state(html) == {}


def test_extract_initial_state_missing_raises():
    with pytest.raises(VideoSummaryError):
        zhihu.extract_initial_state("<html>nothing</html>")


def test_extract_answer():
    state = {
        "entities": {
            "answers": {
                "222": {
                    "question": {"title": "怎样学习编程？"},
                    "content": "<p>多写代码</p><img src=\"https://e.com/a.jpg\">",
                    "author": {"name": "答主"},
                }
            }
        }
    }
    item = zhihu.extract_answer(state, "https://www.zhihu.com/question/1/answer/222")

    assert item.platform == "zhihu"
    assert item.info.content_type == "answer"
    assert item.info.external_id == "222"
    assert item.info.title == "怎样学习编程？"
    assert item.info.author == "答主"
    assert item.transcript_source == "text"
    assert "多写代码" in item.transcript[0].text
    assert item.images == ["https://e.com/a.jpg"]
    assert item.info.metadata["answer_id"] == "222"


def test_extract_answer_unknown_id_uses_first():
    state = {
        "entities": {
            "answers": {
                "999": {
                    "question": {"title": "Q"},
                    "content": "<p>A</p>",
                    "author": {"name": "X"},
                }
            }
        }
    }
    # URL answer id (222) is absent from entities -> falls back to first key.
    item = zhihu.extract_answer(state, "https://www.zhihu.com/question/1/answer/222")
    assert item.info.external_id == "999"


def test_extract_article():
    state = {
        "entities": {
            "articles": {
                "987654": {
                    "title": "专栏标题",
                    "content": "<h2>引子</h2><p>正文</p>",
                    "author": {"name": "作者"},
                }
            }
        }
    }
    item = zhihu.extract_article(state, "https://zhuanlan.zhihu.com/p/987654")

    assert item.info.content_type == "article"
    assert item.info.external_id == "987654"
    assert item.info.title == "专栏标题"
    assert item.info.author == "作者"
    assert {"type": "heading", "level": 2, "text": "引子"} in item.blocks
    assert "正文" in item.transcript[0].text


def test_extract_dispatches_to_answer(monkeypatch):
    state = {
        "entities": {
            "answers": {
                "222": {
                    "question": {"title": "Q"},
                    "content": "<p>body</p>",
                    "author": {"name": "auth"},
                }
            }
        }
    }
    monkeypatch.setattr(
        zhihu,
        "fetch_page",
        lambda url, raw_cookies=None: ("<html></html>", url),
    )
    monkeypatch.setattr(zhihu, "extract_initial_state", lambda html: state)

    item = zhihu.extract("https://www.zhihu.com/question/1/answer/222")
    assert item.info.content_type == "answer"


def test_extract_no_supported_entity_raises(monkeypatch):
    monkeypatch.setattr(
        zhihu,
        "fetch_page",
        lambda url, raw_cookies=None: ("<html></html>", url),
    )
    monkeypatch.setattr(zhihu, "extract_initial_state", lambda html: {"entities": {}})

    with pytest.raises(VideoSummaryError):
        zhihu.extract("https://www.zhihu.com/question/1")
