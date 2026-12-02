from __future__ import annotations

import json

import pytest

import web.summarization as summarization
from core import VideoSummaryError, transcript_lines_to_prompt_text
from core.models import SubtitleLine
from platforms.base import ContentInfo
from web.schemas import DEFAULT_API_BASE, AnalyzeRequest, AskRequest, ProofreadRequest
from web.summarization import (
    chunk_text,
    extract_json_object,
    is_document,
    normalize_api_base,
)


@pytest.mark.parametrize("reordered", [False, True])
def test_proofread_preserves_original_line_alignment(monkeypatch, reordered):
    originals = [
        {"start": 0.0, "end": 0.2, "text": "first"},
        {"start": 0.2, "end": 0.4, "text": "second"},
    ]
    corrected = [{**line, "text": line["text"].upper()} for line in originals]
    returned = corrected[::-1] if reordered else corrected[:1]
    monkeypatch.setattr(summarization, "openai_chat_completion", lambda **kwargs: json.dumps(returned))
    result = summarization.proofread_subtitles("Title", originals, ProofreadRequest(api_key="test"))
    assert result == (originals if reordered else [corrected[0], originals[1]])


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


def test_chunk_text_hard_splits_oversized_sentence():
    # A single sentence far longer than the budget must be split, not left whole.
    text = "短句一。" + ("字" * 50) + "。短句二。"
    chunks = chunk_text(text, chunk_chars=10)
    assert all(len(c) <= 10 for c in chunks)
    # Round-trips the original characters.
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")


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


def _count_calls(monkeypatch) -> list:
    calls: list = []

    def fake_completion(**kwargs):
        calls.append(kwargs["messages"])
        return VALID_SUMMARY_JSON

    monkeypatch.setattr(summarization, "openai_chat_completion", fake_completion)
    return calls


def test_short_transcript_uses_single_call(monkeypatch):
    calls = _count_calls(monkeypatch)
    config = AnalyzeRequest(url="https://example.com/v", api_key="k")
    result = summarization.summarize_with_llm(
        ContentInfo(title="演示视频"), "[00:00] 开场介绍\n[02:35] 核心论点", config
    )
    assert len(calls) == 1
    assert result == {**json.loads(VALID_SUMMARY_JSON), "truncated_input": False}


def test_long_transcript_uses_map_reduce(monkeypatch):
    calls = _count_calls(monkeypatch)
    config = AnalyzeRequest(
        url="https://example.com/v",
        api_key="k",
        max_input_chars=20000,
        chunk_chars=7000,
    )
    # ~60k chars => many chunks, each summarized then merged (>= 2 LLM calls).
    long_text = " ".join(f"[00:{i:02d}] 这是第{i}段转写内容。" for i in range(4000))
    assert len(long_text) > config.max_input_chars
    result = summarization.summarize_with_llm(
        ContentInfo(title="长视频"), long_text, config
    )
    assert len(calls) >= 2
    assert result == {**json.loads(VALID_SUMMARY_JSON), "truncated_input": False}
    # The final (merge) call must consolidate the partial summaries.
    merge_prompt = calls[-1][1]["content"]
    assert "合并" in merge_prompt
    assert "按时间顺序" in merge_prompt


def test_summary_chunks_respect_smaller_input_limit(monkeypatch):
    calls = _count_calls(monkeypatch)
    config = AnalyzeRequest(
        url="https://example.com/v", api_key="k", max_input_chars=100, chunk_chars=1000
    )
    marker = "夔"
    summarization.summarize_with_llm(ContentInfo(title="Title"), marker * 250, config)
    assert len(calls) == 4  # Three partial requests and one merge request.
    assert sorted(messages[1]["content"].count(marker) for messages in calls[:-1]) == [50, 100, 100]


def test_long_transcript_keeps_all_content_in_partials(monkeypatch):
    calls = _count_calls(monkeypatch)
    config = AnalyzeRequest(
        url="https://example.com/v", api_key="k", max_input_chars=20000, chunk_chars=7000
    )
    long_text = " ".join(f"[00:{i:02d}] 内容片段编号{i}。" for i in range(4000))
    summarization.summarize_with_llm(ContentInfo(title="长视频"), long_text, config)
    # Every chunk is passed to an LLM call (no transcript tail dropped).
    all_content = "".join(m[1]["content"] for m in calls)
    for i in (0, 1000, 3999):
        assert f"编号{i}" in all_content


def test_extremely_long_transcript_is_chunk_capped(monkeypatch):
    calls = _count_calls(monkeypatch)
    config = AnalyzeRequest(
        url="https://example.com/v", api_key="k", max_input_chars=20000, chunk_chars=7000
    )
    # Far more than MAX_SUMMARY_CHUNKS (60) chunks of ~7k chars each.
    big_text = " ".join(f"[00:{i:02d}] 内容片段编号{i}。" for i in range(50000))
    result = summarization.summarize_with_llm(ContentInfo(title="超长视频"), big_text, config)
    # Capped at 60 partials + 1 merge call.
    assert len(calls) == summarization.MAX_SUMMARY_CHUNKS + 1
    # Only the first 60 chunks' content reaches the LLM, bounding the call count.
    all_content = "".join(m[1]["content"] for m in calls[:-1])
    assert "编号0" in all_content
    assert "编号49999" not in all_content
    # The UI needs to know content was dropped instead of silently answering
    # as if the whole transcript was covered.
    assert result["truncated_input"] is True


def test_list_openai_models_returns_sorted_ids(monkeypatch):
    from web.summarization import list_openai_models

    class FakeResponse:
        def __init__(self, body):
            self._body = body
        def read(self):
            return self._body
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    body = json.dumps({"data": [
        {"id": "deepseek-reasoner"}, {"id": "deepseek-chat"}, {"id": "deepseek-chat"},
        {"id": 123}, {"id": " "},
    ]}).encode("utf-8")
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: FakeResponse(body))

    result = list_openai_models("https://api.deepseek.com/v1", "test-key")
    assert result == ["deepseek-chat", "deepseek-reasoner"]


@pytest.mark.parametrize("response", [{"unexpected": "shape"}, {"data": {"id": "not a list"}}])
def test_list_openai_models_raises_on_malformed_response(monkeypatch, response):
    from core import VideoSummaryError
    from web.summarization import list_openai_models

    class FakeResponse:
        def __init__(self, body):
            self._body = body
        def read(self):
            return self._body
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    body = json.dumps(response).encode("utf-8")
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: FakeResponse(body))

    with pytest.raises(VideoSummaryError, match="无法解析"):
        list_openai_models("https://api.deepseek.com/v1", "test-key")


def test_list_openai_models_skips_non_dict_data_items_instead_of_crashing(monkeypatch):
    from web.summarization import list_openai_models

    class FakeResponse:
        def __init__(self, body):
            self._body = body
        def read(self):
            return self._body
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    # A malformed upstream response where `data` is a list of bare strings
    # instead of {"id": ...} objects must be skipped gracefully, not crash
    # with an unhandled AttributeError from calling .get() on a str.
    body = json.dumps({"data": ["deepseek-chat", "deepseek-reasoner"]}).encode("utf-8")
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: FakeResponse(body))

    result = list_openai_models("https://api.deepseek.com/v1", "test-key")
    assert result == []


def test_list_openai_models_raises_on_http_error(monkeypatch):
    import urllib.error

    from core import VideoSummaryError
    from web.summarization import list_openai_models

    def raise_http_error(req, timeout=None):
        raise urllib.error.HTTPError("url", 401, "Unauthorized", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", raise_http_error)

    with pytest.raises(VideoSummaryError, match="HTTP 401"):
        list_openai_models("https://api.deepseek.com/v1", "bad-key")


class FakeJSONResponse:
    def __init__(self, body):
        self._body = body
    def read(self):
        return self._body
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


def _openai_chat_completion_args():
    return dict(
        api_base="https://api.x.com/v1",
        api_key="k",
        model="m",
        messages=[{"role": "user", "content": "x"}],
        temperature=0.2,
        max_tokens=10,
    )


def test_chat_completion_retries_on_500_then_succeeds(monkeypatch):
    import urllib.error

    calls = {"n": 0}

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        if calls["n"] < 3:
            raise urllib.error.HTTPError("url", 500, "Server Error", {}, None)
        return FakeJSONResponse(
            json.dumps({"choices": [{"message": {"content": VALID_SUMMARY_JSON}}]}).encode()
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr(summarization.time, "sleep", lambda *a, **k: None)

    result = summarization.openai_chat_completion(**_openai_chat_completion_args())
    assert calls["n"] == 3
    assert result == VALID_SUMMARY_JSON


def test_chat_completion_honors_retry_after(monkeypatch):
    import urllib.error

    sleeps = []
    monkeypatch.setattr(summarization.time, "sleep", lambda s: sleeps.append(s))

    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(
            "url", 429, "Too Many Requests", {"Retry-After": "7"}, None
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    with pytest.raises(VideoSummaryError, match="HTTP 429"):
        summarization.openai_chat_completion(**_openai_chat_completion_args())
    # max_retries=3 -> 4 attempts, sleeping 3 times with the Retry-After value.
    assert sleeps == [7, 7, 7]


def test_chat_completion_does_not_retry_client_errors(monkeypatch):
    import urllib.error

    calls = {"n": 0}

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        raise urllib.error.HTTPError("url", 400, "Bad Request", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr(summarization.time, "sleep", lambda *a, **k: None)

    with pytest.raises(VideoSummaryError, match="HTTP 400"):
        summarization.openai_chat_completion(**_openai_chat_completion_args())
    assert calls["n"] == 1


def test_chat_completion_retries_transient_network_error(monkeypatch):
    import urllib.error

    calls = {"n": 0}

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.URLError("Temporary failure")
        return FakeJSONResponse(
            json.dumps({"choices": [{"message": {"content": VALID_SUMMARY_JSON}}]}).encode()
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr(summarization.time, "sleep", lambda *a, **k: None)

    result = summarization.openai_chat_completion(**_openai_chat_completion_args())
    assert calls["n"] == 2
    assert result == VALID_SUMMARY_JSON


def test_answer_question_reports_truncation(monkeypatch):
    def fake_completion(**kwargs):
        return "答案"

    monkeypatch.setattr(summarization, "openai_chat_completion", fake_completion)
    config = AskRequest(question="q", api_key="k", max_input_chars=100)

    answer, truncated = summarization.answer_question(
        "标题", "0123456789" * 15, "问题", [], config
    )
    assert answer == "答案"
    assert truncated is True


def test_answer_question_not_truncated_when_content_fits(monkeypatch):
    def fake_completion(**kwargs):
        return "答案"

    monkeypatch.setattr(summarization, "openai_chat_completion", fake_completion)
    config = AskRequest(question="q", api_key="k", max_input_chars=1000)

    answer, truncated = summarization.answer_question(
        "标题", "短内容", "问题", [], config
    )
    assert answer == "答案"
    assert truncated is False


def test_summarize_long_parallel_chronological_order(monkeypatch):
    import threading
    import time

    thread_ids = set()
    info = ContentInfo(title="Test", duration=100)
    chunks = [f"Chunk_{i}" for i in range(4)]
    cfg = AnalyzeRequest(url="https://example.com")

    def fake_call_and_parse(prompt, kind_label, config, info):
        thread_ids.add(threading.get_ident())
        time.sleep(0.01)
        for i in range(4):
            if f"Chunk_{i}" in prompt:
                return {"index": i}
        return {"title": "Merged"}

    merge_partials = []

    def fake_merge_prompt(info, partials, config):
        merge_partials.extend(partials)
        return "merge_prompt", "video"

    monkeypatch.setattr(summarization, "_call_llm_and_parse", fake_call_and_parse)
    monkeypatch.setattr(summarization, "_build_merge_prompt", fake_merge_prompt)

    res = summarization._summarize_long(info, chunks, cfg)
    assert res.get("title") == "Merged"
    assert len(thread_ids) > 1
    assert [p["index"] for p in merge_partials] == [0, 1, 2, 3]


def test_summarize_long_propagates_worker_error(monkeypatch):
    info = ContentInfo(title="Test", duration=100)
    chunks = ["c1", "c2", "c3"]
    cfg = AnalyzeRequest(url="https://example.com")

    def fail_worker(prompt, kind_label, config, info):
        if "c2" in prompt:
            raise VideoSummaryError("Worker failed")
        return {"title": "OK"}

    monkeypatch.setattr(summarization, "_call_llm_and_parse", fail_worker)

    with pytest.raises(VideoSummaryError, match="Worker failed"):
        summarization._summarize_long(info, chunks, cfg)
