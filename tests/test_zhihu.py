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


# --- New tests for uncovered paths ---

def test_extract_dispatches_to_article(monkeypatch):
    state = {
        "entities": {
            "articles": {
                "987": {
                    "title": "专栏",
                    "content": "<p>正文</p>",
                    "author": {"name": "作者"},
                }
            }
        }
    }
    monkeypatch.setattr(
        zhihu, "fetch_page", lambda url, raw_cookies=None: ("<html></html>", url),
    )
    monkeypatch.setattr(zhihu, "extract_initial_state", lambda html: state)

    item = zhihu.extract("https://zhuanlan.zhihu.com/p/987")
    assert item.info.content_type == "article"
    assert item.info.title == "专栏"
    assert item.info.author == "作者"


def test_extract_answer_missing_id_in_url_uses_first():
    state = {
        "entities": {
            "answers": {
                "1": {
                    "question": {"title": "Q"},
                    "content": "<p>A</p>",
                    "author": {"name": "X"},
                }
            }
        }
    }
    # URL without /answer/ path -> parse_answer_id returns None -> uses first key
    item = zhihu.extract_answer(state, "https://www.zhihu.com/question/1")
    assert item.info.external_id == "1"


def test_extract_answer_no_question_title():
    state = {
        "entities": {
            "answers": {
                "1": {
                    "content": "<p>body</p>",
                    "author": {"name": "X"},
                }
            }
        }
    }
    item = zhihu.extract_answer(state, "https://www.zhihu.com/question/1/answer/1")
    assert item.info.title == "知乎回答"


def test_extract_answer_empty_content():
    state = {
        "entities": {
            "answers": {
                "1": {
                    "question": {"title": "Q"},
                    "content": "",
                    "author": {"name": "X"},
                }
            }
        }
    }
    item = zhihu.extract_answer(state, "https://www.zhihu.com/question/1/answer/1")
    assert item.transcript[0].text == ""


def test_extract_answer_no_entities_raises():
    with pytest.raises(VideoSummaryError, match="未找到回答实体"):
        zhihu.extract_answer({"entities": {"answers": {}}}, "https://x.com")


def test_extract_article_missing_id_in_url_uses_first():
    state = {
        "entities": {
            "articles": {
                "42": {
                    "title": "A",
                    "content": "<p>body</p>",
                    "author": {"name": "X"},
                }
            }
        }
    }
    item = zhihu.extract_article(state, "https://zhuanlan.zhihu.com/p/999")
    assert item.info.external_id == "42"


def test_extract_article_no_entities_raises():
    with pytest.raises(VideoSummaryError, match="未找到文章实体"):
        zhihu.extract_article({"entities": {"articles": {}}}, "https://x.com")


def test_extract_initial_state_json_fallback_without_initialstate(monkeypatch):
    """When initialState key is missing but JSON is valid, the fallback path
    in extract_initial_state re-parses the raw JSON. This exercises lines
    141-145."""
    payload = json.dumps({"direct": "value"})
    html = f'<script id="js-initialData" type="application/json">{payload}</script>'
    # The JSON has no "initialState" key, so .get("initialState", {}) returns {}
    assert zhihu.extract_initial_state(html) == {}


def test_decode_response_body_unknown_encoding():
    raw = b"hello"
    assert zhihu.decode_response_body(raw, "br") == raw


def test_decode_response_body_none_encoding():
    assert zhihu.decode_response_body(b"data", None) == b"data"


def test_fetch_page_step2_generic_exception(monkeypatch):
    import io

    class FakeResponse:
        def __init__(self):
            self.headers = type("h", (), {"get_content_charset": lambda s=None: "utf-8"})()

        def read(self):
            return b""
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass

    call_count = 0

    class FakeOpener:
        def open(self, req, timeout=20):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return io.BytesIO(b"{}")
            raise RuntimeError("unexpected crash")

    monkeypatch.setattr(zhihu.urllib.request, "build_opener", lambda *args: FakeOpener())
    monkeypatch.setattr(zhihu, "cookie_header", lambda p, rc=None: "")

    with pytest.raises(VideoSummaryError, match="unexpected crash"):
        zhihu.fetch_page("https://www.zhihu.com/question/1")


def test_parse_answer_id_no_match():
    assert zhihu.parse_answer_id("https://zhuanlan.zhihu.com/p/123") is None


def test_parse_article_id_no_match():
    assert zhihu.parse_article_id("https://www.zhihu.com/question/1/answer/2") is None


def test_match_collection():
    assert zhihu.match_collection("https://www.zhihu.com/collection/123456")
    assert not zhihu.match_collection("https://www.zhihu.com/question/1/answer/2")
    assert not zhihu.match_collection("https://link.zhihu.com/collection/123456")
    assert not zhihu.match_collection("https://www.bilibili.com/collection/123")


def test_parse_collection_id():
    assert zhihu.parse_collection_id("https://www.zhihu.com/collection/123456") == "123456"
    assert zhihu.parse_collection_id("https://www.zhihu.com/collection/123456?p=2") == "123456"
    assert zhihu.parse_collection_id("https://www.zhihu.com/question/1/answer/2") is None


def test_collection_entry_from_item_answer():
    raw_item = {
        "content": {
            "type": "answer",
            "id": 222,
            "question": {"id": 111, "title": "怎样学习编程？"},
        }
    }
    entry = zhihu.collection_entry_from_item(raw_item)
    assert entry == {
        "title": "怎样学习编程？",
        "url": "https://www.zhihu.com/question/111/answer/222",
        "duration": None,
        "thumbnail": None,
        "platform": "zhihu",
        "external_id": "222",
    }


def test_collection_entry_from_item_article():
    raw_item = {"content": {"type": "article", "id": 987654, "title": "专栏标题"}}
    entry = zhihu.collection_entry_from_item(raw_item)
    assert entry == {
        "title": "专栏标题",
        "url": "https://zhuanlan.zhihu.com/p/987654",
        "duration": None,
        "thumbnail": None,
        "platform": "zhihu",
        "external_id": "987654",
    }


def test_collection_entry_from_item_unsupported_type_returns_none():
    assert zhihu.collection_entry_from_item({"content": {"type": "pin", "id": 1}}) is None
    assert zhihu.collection_entry_from_item({"content": {"type": "zvideo", "id": 1}}) is None


def test_collection_entry_from_item_missing_ids_returns_none():
    assert zhihu.collection_entry_from_item({"content": {"type": "answer", "id": 222}}) is None
    assert zhihu.collection_entry_from_item({"content": {"type": "article"}}) is None


def test_extract_collection_paginates_until_is_end(monkeypatch):
    pages = [
        {
            "data": [
                {"content": {"type": "answer", "id": 1, "question": {"id": 10, "title": "Q1"}}},
                {"content": {"type": "pin", "id": 2}},
            ],
            "paging": {"is_end": False},
        },
        {
            "data": [
                {"content": {"type": "article", "id": 3, "title": "A3"}},
            ],
            "paging": {"is_end": True},
        },
    ]
    calls = []

    def fake_fetch_page(url, raw_cookies=None):
        calls.append(url)
        page = pages[len(calls) - 1]
        return json.dumps(page), url

    monkeypatch.setattr(zhihu, "fetch_page", fake_fetch_page)
    monkeypatch.setattr(zhihu.time, "sleep", lambda s: None)

    items = zhihu.extract_collection("https://www.zhihu.com/collection/555")

    assert len(calls) == 2
    assert "offset=0" in calls[0]
    assert "offset=20" in calls[1]
    assert [item["url"] for item in items] == [
        "https://www.zhihu.com/question/10/answer/1",
        "https://zhuanlan.zhihu.com/p/3",
    ]


def test_extract_collection_stops_on_empty_page(monkeypatch):
    def fake_fetch_page(url, raw_cookies=None):
        return json.dumps({"data": [], "paging": {"is_end": False}}), url

    monkeypatch.setattr(zhihu, "fetch_page", fake_fetch_page)
    assert zhihu.extract_collection("https://www.zhihu.com/collection/555") == []


def test_extract_collection_no_id_raises():
    with pytest.raises(VideoSummaryError, match="收藏夹 ID"):
        zhihu.extract_collection("https://www.zhihu.com/question/1/answer/2")


def test_extract_collection_invalid_json_raises(monkeypatch):
    monkeypatch.setattr(zhihu, "fetch_page", lambda url, raw_cookies=None: ("not json", url))
    with pytest.raises(VideoSummaryError, match="不是有效 JSON"):
        zhihu.extract_collection("https://www.zhihu.com/collection/555")


def test_extract_collection_error_field_raises_instead_of_empty(monkeypatch):
    # 知乎接口报错时是 HTTP 200 + {"error": {...}}，不是 HTTP 状态码错误，
    # 也不是 {"data": [...]}；不能被静默当成"收藏夹为空"。
    payload = json.dumps({"error": {"need_login": True, "message": "请先登录"}})
    monkeypatch.setattr(zhihu, "fetch_page", lambda url, raw_cookies=None: (payload, url))
    with pytest.raises(VideoSummaryError, match="请先登录"):
        zhihu.extract_collection("https://www.zhihu.com/collection/555")


def test_extract_collection_error_field_without_message_uses_fallback(monkeypatch):
    payload = json.dumps({"error": {"need_login": True}})
    monkeypatch.setattr(zhihu, "fetch_page", lambda url, raw_cookies=None: (payload, url))
    with pytest.raises(VideoSummaryError, match="未知错误"):
        zhihu.extract_collection("https://www.zhihu.com/collection/555")


def test_extract_collection_non_dict_payload_raises(monkeypatch):
    monkeypatch.setattr(zhihu, "fetch_page", lambda url, raw_cookies=None: ("[1, 2, 3]", url))
    with pytest.raises(VideoSummaryError, match="数据格式不正确"):
        zhihu.extract_collection("https://www.zhihu.com/collection/555")


def test_zhihu_missing_pin_falls_back_to_api_and_bomb_rejected(monkeypatch):
    import zlib

    bomb = zlib.compress(b"z" * 2048)
    monkeypatch.setattr(zhihu, "MAX_TEXT_FETCH_BYTES", 1024)
    with pytest.raises(VideoSummaryError, match="大小限制"):
        zhihu.decode_response_body(bomb, "deflate")

    pin_state = {"initialState": {"entities": {"pins": {"other": {"id": "other"}}}}}
    html = f'<script id="js-initialData" type="application/json">{json.dumps(pin_state)}</script>'
    called: list[str] = []
    monkeypatch.setattr(
        zhihu,
        "_extract_pin_via_api",
        lambda pin_id, final_url=None, raw_cookies=None: called.append(pin_id) or zhihu.ContentItem(
            platform="zhihu",
            info=zhihu.ContentInfo(title="API Pin", content_type="note", external_id=pin_id),
            source_url=f"https://www.zhihu.com/pin/{pin_id}",
            media_url=f"https://www.zhihu.com/pin/{pin_id}",
            transcript=[zhihu.SubtitleLine(start=0, end=0, text="API Pin")],
            transcript_source="text",
            requires_asr=False,
        ),
    )
    monkeypatch.setattr(zhihu, "fetch_page", lambda u, raw_cookies=None: (html, u))
    item = zhihu.extract("https://www.zhihu.com/pin/123456")
    assert called == ["123456"]
    assert item.info.title == "API Pin"
