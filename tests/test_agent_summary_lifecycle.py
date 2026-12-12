"""Offline regressions for cancellation across the async/threaded summary boundary."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import urllib.error
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextvars import copy_context
from types import SimpleNamespace

import pytest
from starlette.concurrency import run_in_threadpool

from core import VideoSummaryError
from platforms.base import ContentInfo
from web import agent, summarization, summary_runtime
from web.schemas import AnalyzeRequest, RewriteRequest
from web.summary_runtime import summary_cancel_event, summary_slot


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def unexpected_request(*args, **kwargs):
        pytest.fail("unexpected model request")

    monkeypatch.setattr(summarization.urllib.request, "urlopen", unexpected_request)
    monkeypatch.setattr(summary_runtime, "_retry_cache", summary_runtime.OrderedDict())


@pytest.fixture
def cancel():
    event = threading.Event()
    token = summary_cancel_event.set(event)
    try:
        yield event
    finally:
        summary_cancel_event.reset(token)


@pytest.mark.anyio
@pytest.mark.parametrize("stop", ["cancel", "timeout", "shutdown"])
async def test_stop_job_blocks_remaining_chunks_and_merge(monkeypatch, stop):
    manager = agent.JobManager()
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def respond(**kwargs):
        calls.append(summary_cancel_event.get())
        started.set()
        assert release.wait(5)
        return '{"overview":"first"}'

    def summarize(config):
        try:
            summarization.summarize_with_llm(ContentInfo(title="test"), "x" * 300, config)
        finally:
            finished.set()

    async def analyze(config, tasks):
        yield {"step": 3}
        await run_in_threadpool(summarize, config)
        yield {"saved": "unexpected"}

    async def timeout_during_request(coro, timeout):
        # Exercise the wait_for timeout path without racing a wall-clock deadline.
        task = asyncio.create_task(coro)
        try:
            assert await asyncio.to_thread(started.wait, 2)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        raise asyncio.TimeoutError

    if stop == "timeout":
        monkeypatch.setattr(asyncio, "wait_for", timeout_during_request)
    monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "1")
    monkeypatch.setattr(summarization, "call_llm", respond)
    monkeypatch.setattr(agent, "build_analysis_service", lambda: SimpleNamespace(analyze_url=analyze))
    job_id = manager.submit_job(AnalyzeRequest(url="", max_input_chars=120, chunk_chars=60))
    task = manager._active_tasks[job_id]
    try:
        assert await asyncio.to_thread(started.wait, 2)
        if stop == "cancel":
            await manager.cancel_job(job_id)
        elif stop == "shutdown":
            await manager.shutdown()
        await asyncio.gather(task, return_exceptions=True)
        assert calls[0] is not None and calls[0].is_set()
    finally:
        release.set()
        assert await asyncio.to_thread(finished.wait, 2)
    assert len(calls) == 1
    job = manager.get_job(job_id)
    if stop == "timeout":
        assert job["error_code"] == "timeout" and "30 分钟" in job["error"]
    else:
        assert job["status"] == "cancelled"
    assert not manager._cancel_events and summary_cancel_event.get() is None


def test_cancel_during_intermediate_merge_prevents_more_calls(monkeypatch, cancel):
    merges = []

    def respond(**kwargs):
        prompt = kwargs["messages"][1]["content"]
        if "合并" in prompt:
            merges.append(prompt)
            cancel.set()
        return '{"overview":"' + "x" * 300 + '"}'

    monkeypatch.setattr(summarization, "call_llm", respond)
    config = AnalyzeRequest(url="", max_input_chars=200, chunk_chars=100)
    with pytest.raises(CancelledError):
        summarization.summarize_with_llm(ContentInfo(title="test"), "a" * 400, config)
    assert len(merges) == 1


def test_cancel_while_waiting_for_slot_does_not_require_release(monkeypatch, cancel):
    waiting = threading.Event()
    wait = summary_runtime._slots.wait

    def signal_wait(timeout=None):
        waiting.set()
        return wait(timeout)

    def queued():
        with summary_slot():
            pytest.fail("cancelled worker took a slot")

    monkeypatch.setenv("VIDSIGHT_SUMMARY_WORKERS", "1")
    monkeypatch.setattr(summary_runtime._slots, "wait", signal_wait)
    with ThreadPoolExecutor(1) as pool, summary_slot():
        worker = pool.submit(copy_context().run, queued)
        assert waiting.wait(2)
        cancel.set()
        with pytest.raises(CancelledError):
            worker.result(timeout=2)
    assert summary_runtime._active == 0


def test_cancel_interrupts_retry_after_and_prevents_new_attempts(monkeypatch, cancel):
    waiting = threading.Event()
    wait = cancel.wait
    attempts = []

    def signal_wait(timeout):
        waiting.set()
        return wait(timeout)

    def busy(request, timeout):
        attempts.append(request)
        raise urllib.error.HTTPError(request.full_url, 429, "busy", {"Retry-After": "30"}, None)

    def request():
        return summarization.openai_chat_completion("https://example.org", "test", "m", [], 0, 100)

    monkeypatch.setattr(cancel, "wait", signal_wait)
    monkeypatch.setattr(summarization.urllib.request, "urlopen", busy)
    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(copy_context().run, request)
        try:
            assert waiting.wait(2)
        finally:
            cancel.set()
        with pytest.raises(CancelledError):
            worker.result(timeout=2)
    with pytest.raises(CancelledError):
        request()
    assert len(attempts) == 1


@pytest.mark.anyio
async def test_terminal_history_failure_still_dispatches_post_save_once(monkeypatch, caplog):
    manager = agent.JobManager()
    order = []

    async def analyze(config, tasks):
        yield {"saved": "record"}
        tasks.resources.callback(order.append, "closed")
        tasks.add_task(order.append, "archive")
        yield {"done": True, "payload": {"video": {"id": "record"}}}

    async def fail_history(job_id):
        assert manager.get_job(job_id)["status"] == "done"
        order.append("history")
        raise sqlite3.OperationalError("private diagnostic")

    monkeypatch.setattr(manager, "_persist_now", fail_history)
    monkeypatch.setattr(agent, "build_analysis_service", lambda: SimpleNamespace(analyze_url=analyze))
    job_id = manager.submit_job(AnalyzeRequest(url=""))
    await manager._active_tasks[job_id]
    await asyncio.gather(*manager._background_tasks)
    assert order == ["history", "archive", "closed"]
    assert manager.get_job(job_id)["record_id"] == "record"
    assert "OperationalError" in caplog.text and "private diagnostic" not in caplog.text


@pytest.mark.anyio
@pytest.mark.parametrize("code", ["summary_failed", None])
async def test_model_auth_failure_is_not_a_platform_login_hint(monkeypatch, code):
    async def analyze(config, tasks):
        if not code:
            yield {"step": 3}
        yield {"error": f"模型接口请求失败: HTTP 401 {config.api_key}", "error_code": code}

    monkeypatch.setattr(agent, "build_analysis_service", lambda: SimpleNamespace(analyze_url=analyze))
    manager = agent.JobManager()
    job_id = manager.submit_job(AnalyzeRequest(url="", api_key="test-only-key"))
    await manager._active_tasks[job_id]
    job = manager.get_job(job_id)
    assert job["error_code"] == "summary_failed"
    assert "模型" in job["error"] and "HTTP 401" in job["error"]
    assert "test-only-key" not in job["message"]


@pytest.mark.parametrize("response", [
    '结果如下：[ {"overview":"wrapped"} ]',
    'Here is the result:\n```json\n[null, {"overview":"wrapped"}]\n```',
    '结果：[[{"overview":"wrapped"}]]',
])
def test_prefixed_array_is_not_a_summary_or_rewrite(monkeypatch, response):
    monkeypatch.setattr(summarization, "openai_chat_completion", lambda **kwargs: response)
    with pytest.raises(ValueError):
        summarization.extract_json_object(response)
    with pytest.raises(VideoSummaryError):
        summarization.summarize_with_llm(ContentInfo(title="test"), "x", AnalyzeRequest(url=""))
    with pytest.raises(VideoSummaryError):
        summarization.rewrite_summary("test", {"overview": "old"}, "", "", RewriteRequest())


def test_prefixed_fenced_object_with_nested_array_is_valid():
    value = '结果：\n```json\n{"overview":"ok", "key_points":["one"]}\n```'
    assert summarization._parse_summary_object(value) == {"overview": "ok", "key_points": ["one"]}
