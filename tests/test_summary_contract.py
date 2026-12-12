from __future__ import annotations

import io
import json
import threading
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from core import SubtitleLine, VideoSummaryError
from platforms.base import ContentInfo
from web import library, summarization
from web.analysis import AnalysisDependencies, AnalysisService
from web.schemas import AnalyzeRequest, RewriteCommitRequest, RewriteRequest
from web.summary_schema import is_valid_summary, normalize_summary


def test_legacy_read_is_sparse_idempotent_and_does_not_mutate():
    original = {
        "summary": " old ",
        "keywords": [" yes ", None, {}, ""],
        "bullets": [" example "],
        "outline": [["01:02", " intro "], None],
        "mode": "local",
        "elapsed_seconds": 1.2,
    }
    result = normalize_summary(original)
    assert result["overview"] == "old"
    assert result["key_points"] == ["example"]
    assert result["keywords"] == ["yes"]
    assert result["chapter_outline"] == [{"timestamp": "01:02", "title": "intro", "summary": ""}]
    assert result["elapsed_seconds"] == 1.2
    assert result == normalize_summary(result)
    assert is_valid_summary(result)
    assert original["keywords"][0] == " yes "
    assert normalize_summary({"keywords": ["tag"]}) == {"keywords": ["tag"]}
    assert normalize_summary({"overview": {}, "keywords": 42}) == {"overview": "", "keywords": []}
    assert normalize_summary([]) == {}


@pytest.mark.parametrize(
    "value",
    [
        {},
        {"title": "title"},
        {"overview": "   "},
        {"overview": 1},
        {"overview": "diagnostic", "raw": "bad"},
        {"mode": "raw", "overview": "title"},
        {"overview": "摘要生成失败：无法解析"},
        {"overview": "error", "status": "failed"},
    ],
)
def test_invalid_summaries_are_not_reusable(value):
    assert not is_valid_summary(value)
    with pytest.raises(VideoSummaryError):
        normalize_summary(value, strict=True)


@pytest.mark.parametrize(
    "fields",
    [
        {"key_points": ["ok", 2]},
        {"action_items": [{}]},
        {"keywords": "tag"},
        {"chapter_outline": ["not an object"]},
        {"chapter_outline": [{"timestamp": 4}]},
        {"chapter_outline": [{"title": "ok", "summary": [1]}]},
    ],
)
def test_generated_and_commit_validation_agree(fields):
    value = {"overview": "ok", **fields}
    with pytest.raises(VideoSummaryError):
        normalize_summary(value, strict=True)
    with pytest.raises(ValidationError):
        RewriteCommitRequest(summary=value)


@pytest.mark.parametrize(
    "response",
    [
        "not JSON",
        '{"overview":"truncated',
        '[{"overview":"wrapped"}]',
        '{"title":"only a title"}',
        '{"overview":"test","keywords":[{}]}',
    ],
)
def test_invalid_model_responses_are_not_summaries_or_rewrites(monkeypatch, response):
    monkeypatch.setattr(summarization, "openai_chat_completion", lambda **kw: response)
    with pytest.raises(VideoSummaryError):
        summarization.summarize_with_llm(ContentInfo(title="title"), "text", AnalyzeRequest(url=""))
    with pytest.raises(VideoSummaryError):
        summarization.rewrite_summary("title", {"overview": "old"}, "", "", RewriteRequest())


@pytest.mark.anyio
@pytest.mark.parametrize("invalid", [{"overview": "bad", "raw": "bad"}, {}, {"overview": []}])
async def test_invalid_dependency_never_replaces_summary_or_transcript(tmp_path, invalid):
    db = tmp_path / "library.db"
    library.init_db(db)
    previous = {"overview": "old", "mode": "local"}
    library.save_analysis(
        {
            "video": {
                "id": "a",
                "title": "Title",
                "source_url": "https://example.org/a",
                "owner": "",
                "description": "",
                "embed_url": "",
                "source": "subtitle",
            },
            "transcript": {"plain_text": "old text", "timestamped_text": "", "lines": []},
            "summary": previous,
        },
        db,
    )
    deps = AnalysisDependencies(
        resolve_content=MagicMock(),
        summarize_with_llm=MagicMock(return_value=invalid),
        summarize_locally=MagicMock(),
        save_analysis=MagicMock(),
        update_archive=MagicMock(),
        update_analysis_pic=MagicMock(),
    )
    service = AnalysisService(db_path=db, archive_dir=tmp_path, dependencies=deps)
    cfg = AnalyzeRequest(url="", api_key="test", force=True)
    with pytest.raises(VideoSummaryError):
        await service.resummarize_record("a", cfg)
    with pytest.raises(VideoSummaryError):
        await service._summarize_and_save(
            info=ContentInfo(title="Title"),
            lines=[SubtitleLine(0, 1, "new text")],
            source="subtitle",
            config=cfg,
            video_extra={"id": "a"},
            transcript_extra={},
        )
    deps.save_analysis.assert_not_called()
    assert library.load_analysis_summary("a", db) == previous


def _reply(overview, usage=None, finish="stop"):
    body = {
        "choices": [
            {"message": {"content": json.dumps({"overview": overview})}, "finish_reason": finish}
        ],
        "usage": usage,
    }
    return io.BytesIO(json.dumps(body).encode())


def test_bounded_hierarchical_merge_and_provider_usage(monkeypatch):
    merges = []
    cfg = AnalyzeRequest(url="", api_key="test", chunk_chars=80, max_input_chars=200)

    def respond(request, timeout):
        prompt = json.loads(request.data)["messages"][1]["content"]
        if "合并" in prompt:
            merges.append(prompt)
        return _reply(
            "摘要" * 200, {"prompt_tokens": 23, "completion_tokens": 17, "total_tokens": True}
        )

    monkeypatch.setattr(summarization.urllib.request, "urlopen", respond)
    result = summarization.summarize_with_llm(ContentInfo(title="title"), "X" * 560, cfg)
    stats = result["llm_stats"]
    assert stats["merge_rounds"] == 3
    assert stats["chunks"] == 7
    assert len(merges) == 6 and all(len(m) <= cfg.max_input_chars for m in merges)
    assert all(m.count("段总结】") == 2 for m in merges)
    assert stats["calls"] == stats["usage_calls"] == 13
    assert stats["prompt_tokens"] == 23 * 13 and stats["completion_tokens"] == 17 * 13
    assert stats["input_chars"] > 560 and stats["output_chars"] > 0
    assert not {"total_tokens", "cost", "price"}.intersection(stats)


def test_retry_reuses_successful_nodes_only_after_failure(monkeypatch):
    prompts = []
    cfg = AnalyzeRequest(url="", api_key="key", max_input_chars=120, chunk_chars=60)
    info = ContentInfo(title="Retry")
    text = "a" * 60 + "b" * 60 + "c" * 60

    def respond(request, timeout):
        prompt = json.loads(request.data)["messages"][1]["content"]
        prompts.append(prompt)
        if "b" * 60 in prompt and prompts.count(prompt) == 1:
            return _reply("cut", finish="length")
        return _reply("ok")

    monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "1")
    monkeypatch.setattr(summarization.urllib.request, "urlopen", respond)
    with pytest.raises(VideoSummaryError, match="截断"):
        summarization.summarize_with_llm(info, text, cfg)
    stats = summarization.summarize_with_llm(info, text, cfg)["llm_stats"]
    assert stats["cache_hits"] >= 1
    assert sum("a" * 60 in p for p in prompts) == 1
    assert sum("b" * 60 in p for p in prompts) == 2
    assert sum("c" * 60 in p for p in prompts) == 1
    assert stats["usage_calls"] == 0 and "prompt_tokens" not in stats
    assert summarization.summarize_with_llm(info, text, cfg)["llm_stats"]["cache_hits"] == 0


def test_failed_final_merge_reuses_intermediate_merges_but_never_across_keys(monkeypatch):
    cfg = AnalyzeRequest(url="", api_key="first", max_input_chars=200, chunk_chars=100)
    info = ContentInfo(title="retry merge")
    text = "z" * 400
    attempts = 0

    def respond(request, timeout):
        nonlocal attempts
        attempts += 1
        if attempts == 7:
            return _reply("cut", finish="length")
        return _reply("x" * 300)

    monkeypatch.setattr(summarization.urllib.request, "urlopen", respond)
    with pytest.raises(VideoSummaryError):
        summarization.summarize_with_llm(info, text, cfg)
    other = cfg.model_copy(update={"api_key": "second"})
    assert summarization.summarize_with_llm(info, text, other)["llm_stats"]["cache_hits"] == 0
    stats = summarization.summarize_with_llm(info, text, cfg)["llm_stats"]
    assert stats["calls"] == 1 and stats["cache_hits"] == 6


def test_retry_counts_http_attempts_not_invented_usage(monkeypatch):
    calls = []

    def respond(request, timeout):
        calls.append(request)
        if len(calls) == 1:
            raise urllib.error.URLError("transient")
        return _reply("done", {"total_tokens": 12})

    monkeypatch.setattr(summarization.urllib.request, "urlopen", respond)
    monkeypatch.setattr(summarization, "_backoff_sleep", lambda *args: None)
    stats = summarization.rewrite_summary(
        "T", {"overview": "old"}, "concise", "", RewriteRequest()
    )["llm_stats"]
    assert stats["calls"] == 2 and stats["retries"] == 1
    assert stats["total_tokens"] == 12 and stats["usage_calls"] == 1
    assert "prompt_tokens" not in stats and "completion_tokens" not in stats


def test_parallel_requests_share_worker_limit(monkeypatch):
    lock = threading.Lock()
    peak = active = 0

    def respond(**kwargs):
        nonlocal peak, active
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.015)
        with lock:
            active -= 1
        return '{"overview":"ok"}'

    monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "2")
    monkeypatch.setattr(summarization, "call_llm", respond)
    cfg = AnalyzeRequest(url="", max_input_chars=120, chunk_chars=60)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(
            pool.map(
                lambda i: summarization.summarize_with_llm(
                    ContentInfo(title=str(i)), "x" * 180, cfg
                ),
                range(3),
            )
        )
    assert all(r["overview"] == "ok" for r in results)
    assert peak == 2
