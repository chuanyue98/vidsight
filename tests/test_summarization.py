from __future__ import annotations

from core import transcript_lines_to_prompt_text
from core.models import SubtitleLine
from platforms.base import ContentInfo
from web.schemas import DEFAULT_API_BASE, AnalyzeRequest
import web.summarization as summarization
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


def test_transcript_lines_to_prompt_text_prefixes_start_timestamp():
    lines = [
        SubtitleLine(start=0, end=2, text="开场"),
        SubtitleLine(start=155, end=160, text="核心论点"),
    ]
    assert transcript_lines_to_prompt_text(lines) == "[00:00] 开场\n[02:35] 核心论点"


def test_transcript_lines_to_prompt_text_untimed_stays_plain():
    lines = [SubtitleLine(start=0, end=0, text="正文段落")]
    assert transcript_lines_to_prompt_text(lines) == "正文段落"


VALID_SUMMARY_JSON = (
    '{"title": "t", "overview": "o", "key_points": [],'
    ' "chapter_outline": [], "keywords": [], "action_items": []}'
)


def _capture_prompt(monkeypatch) -> dict:
    captured: dict = {}

    def fake_completion(**kwargs):
        captured["messages"] = kwargs["messages"]
        return VALID_SUMMARY_JSON

    monkeypatch.setattr(summarization, "openai_chat_completion", fake_completion)
    return captured


def test_video_prompt_demands_real_timestamps(monkeypatch):
    captured = _capture_prompt(monkeypatch)
    config = AnalyzeRequest(url="https://example.com/v", api_key="k")
    summarization.summarize_with_llm(
        ContentInfo(title="演示视频"), "[00:00] 开场介绍\n[02:35] 核心论点", config
    )
    prompt = captured["messages"][1]["content"]
    assert "[mm:ss] 标记" in prompt
    assert "禁止编造" in prompt
    assert "[02:35] 核心要点1" in prompt  # key_points example carries the prefix


def test_video_prompt_without_timestamps_keeps_them_empty(monkeypatch):
    captured = _capture_prompt(monkeypatch)
    config = AnalyzeRequest(url="https://example.com/v", api_key="k")
    summarization.summarize_with_llm(
        ContentInfo(title="演示视频"), "开场介绍。核心论点。", config
    )
    prompt = captured["messages"][1]["content"]
    assert "[mm:ss] 标记" not in prompt
    assert "留空字符串" in prompt


def test_summary_knobs_wire_into_prompt(monkeypatch):
    captured = _capture_prompt(monkeypatch)
    config = AnalyzeRequest(
        url="https://example.com/v", api_key="k", key_point_count=6, show_emoji=True
    )
    summarization.summarize_with_llm(
        ContentInfo(title="演示视频"), "[00:00] 开场介绍", config
    )
    prompt = captured["messages"][1]["content"]
    assert "6 个" in prompt
    assert "emoji" in prompt
