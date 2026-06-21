from __future__ import annotations

from platforms.base import ContentInfo
from web.schemas import DEFAULT_API_BASE
from web.summarization import (
    chunk_text,
    extract_json_object,
    is_document,
    normalize_api_base,
)


def test_normalize_api_base():
    assert normalize_api_base("") == DEFAULT_API_BASE
    assert normalize_api_base("https://api.x.com") == "https://api.x.com/v1"
    assert normalize_api_base("https://api.x.com/v1") == "https://api.x.com/v1"
    assert normalize_api_base("https://api.x.com/v1/") == "https://api.x.com/v1"
    assert normalize_api_base("https://api.x.com/v1/chat/completions") == "https://api.x.com/v1"


def test_extract_json_object_plain():
    assert extract_json_object('{"a": 1, "b": "x"}') == {"a": 1, "b": "x"}


def test_extract_json_object_strips_code_fence():
    assert extract_json_object('```json\n{"a": 1}\n```') == {"a": 1}


def test_extract_json_object_ignores_surrounding_text():
    assert extract_json_object('好的，结果如下：{"a": 1} 以上。') == {"a": 1}


def test_extract_json_object_repairs_truncated_array():
    # Missing closing brackets (e.g. cut off by max_tokens).
    assert extract_json_object('{"a": 1, "b": [1, 2') == {"a": 1, "b": [1, 2]}


def test_extract_json_object_repairs_unterminated_string():
    assert extract_json_object('{"a": "hel') == {"a": "hel"}


def test_chunk_text_splits_on_sentence_boundaries():
    text = "第一句。第二句！第三句？"
    chunks = chunk_text(text, chunk_chars=4)
    # Each sentence (~3 chars) exceeds the small budget, so they don't merge.
    assert chunks == ["第一句。", "第二句！", "第三句？"]
    # Round-trips the content regardless of chunk size.
    assert "".join(chunks).replace(" ", "") == "第一句。第二句！第三句？"


def test_is_document_by_content_type():
    for t in ("article", "answer", "note", "post"):
        assert is_document(ContentInfo(title="x", content_type=t)) is True
    assert is_document(ContentInfo(title="x", content_type="video")) is False
