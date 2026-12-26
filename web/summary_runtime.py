"""Process-wide summary limits and per-run, provider-reported measurements."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections import Counter, OrderedDict
from concurrent.futures import CancelledError
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

logger = logging.getLogger(__name__)

# Retain only successful intermediate nodes of *failed* runs. Do not store the
# input text, credentials, media, or any final result. Retry is best effort.
_RETRY_TTL_SECONDS = 900
_MAX_PARTIALS = 256
_MAX_PARTIAL_CHARS = 65536
_retry_cache: OrderedDict[bytes, tuple[float, str]] = OrderedDict()
_cache_lock = threading.Lock()
_slots = threading.Condition()
_active = 0

# copy_context() shares the same event with worker threads even after their
# asyncio waiter has been cancelled. Non-job callers need no cancellation scope.
summary_cancel_event: ContextVar[threading.Event | None] = ContextVar(
    "summary_cancel_event", default=None
)


def check_summary_cancelled() -> None:
    event = summary_cancel_event.get()
    if event is not None and event.is_set():
        raise CancelledError("摘要任务已取消")


def worker_limit() -> int:
    try:
        return max(1, min(16, int(os.getenv("VIDSIGHT_SUMMARY_WORKERS", "8"))))
    except ValueError:
        return 8


@contextmanager
def summary_slot() -> Iterator[None]:
    """Bound aggregate concurrency, including parallel analysis requests."""
    global _active
    limit = worker_limit()
    # A cancellation event cannot wake a Condition directly. Recheck it even
    # when every slot is occupied by a slow, already-started HTTP request.
    interval = 0.1 if summary_cancel_event.get() is not None else None
    with _slots:
        while _active >= limit:
            check_summary_cancelled()
            _slots.wait(interval)
        check_summary_cancelled()
        _active += 1
    try:
        yield
    finally:
        with _slots:
            _active -= 1
            # A cancelled waiter must not consume the only wakeup.
            _slots.notify_all()


class SummaryRun:
    def __init__(self) -> None:
        self._start = time.monotonic()
        self._lock = threading.Lock()
        self._partials: dict[bytes, str] = {}
        self.counters: Counter[str] = Counter(
            calls=0,
            retries=0,
            chunks=1,
            merge_rounds=0,
            cache_hits=0,
            input_chars=0,
            output_chars=0,
            usage_calls=0,
        )

    def request(self, messages: list[dict], attempt: int) -> None:
        size = 0
        for message in messages:
            content = message.get("content")
            if isinstance(content, str):
                size += len(content)
            elif isinstance(content, list):
                size += sum(
                    len(part["text"])
                    for part in content
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                )
        with self._lock:
            self.counters.update(calls=1, retries=int(attempt > 0), input_chars=size)

    def response(self, content: str, usage: Any) -> None:
        reported = {}
        if isinstance(usage, dict):
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                n = usage.get(key)
                if isinstance(n, int) and not isinstance(n, bool) and n >= 0:
                    reported[key] = n
        with self._lock:
            self.counters.update(
                output_chars=len(content), usage_calls=int(bool(reported)), **reported
            )

    def snapshot(self) -> dict[str, Any]:
        return {**self.counters, "elapsed_seconds": round(time.monotonic() - self._start, 3)}

    def resume(self, key: bytes) -> dict[str, Any] | None:
        if private_summary.get():
            return None
        with _cache_lock:
            entry = _retry_cache.pop(key, None)
        if entry is None or entry[0] <= time.monotonic():
            return None
        with self._lock:
            self._partials[key] = entry[1]
            self.counters["cache_hits"] += 1
        return json.loads(entry[1])

    def remember(self, key: bytes, result: dict) -> None:
        if private_summary.get():
            return
        data = json.dumps(result, ensure_ascii=False)
        if len(data) <= _MAX_PARTIAL_CHARS:
            with self._lock:
                self._partials[key] = data

    def save_for_retry(self) -> None:
        now = time.monotonic()
        with _cache_lock:
            for key, data in self._partials.items():
                _retry_cache[key] = (now + _RETRY_TTL_SECONDS, data)
                _retry_cache.move_to_end(key)
            while _retry_cache and (
                len(_retry_cache) > _MAX_PARTIALS or next(iter(_retry_cache.values()))[0] <= now
            ):
                _retry_cache.popitem(last=False)


def partial_key(
    config: Any, position: tuple[int, int], prompt: str, kind: str, media: Any
) -> bytes:
    # Include the exact request parameters and position (repeated identical segments
    # are independent), but not timeouts, so a timeout can be raised for a retry.
    digest = hashlib.sha256()
    for value in (
        config.api_base,
        config.effective_api_key(),
        config.model,
        config.temperature,
        config.max_tokens,
        position,
        kind,
        prompt,
        media,
    ):
        digest.update(json.dumps(value, ensure_ascii=False, sort_keys=True).encode())
        digest.update(b"\0")
    return digest.digest()


# One-off previews must neither consume nor leave retry fragments in the shared cache.
private_summary: ContextVar[bool] = ContextVar('private_summary', default=False)
current_run: ContextVar[SummaryRun | None] = ContextVar("summary_run", default=None)


@contextmanager
def measure_summary() -> Iterator[SummaryRun]:
    run = SummaryRun()
    token = current_run.set(run)
    try:
        yield run
    except Exception:
        run.save_for_retry()
        logger.warning("Summary run failed: %s", run.snapshot())
        raise
    finally:
        current_run.reset(token)
