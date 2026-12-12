"""Process-wide media limits. A cancelled asyncio waiter does not stop a worker."""
from __future__ import annotations

import asyncio
import logging
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from contextvars import copy_context
from pathlib import Path
from typing import Callable, TypeVar

from starlette.background import BackgroundTasks

logger = logging.getLogger(__name__)
_T = TypeVar("_T")


def _limit(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


class ManagedBackgroundTasks(BackgroundTasks):
    """Release resources even if the owner cancels before dispatch."""

    def __init__(self) -> None:
        super().__init__()
        self.resources = ExitStack()


class MediaWorkers:
    def __init__(self) -> None:
        self._pools: dict[str, ThreadPoolExecutor] = {}
        self._lock = threading.Lock()
        self._active: set[Future] = set()
        self._readers: dict[Path, set[Future]] = {}
        self._pending_delete: set[Path] = set()

    def submit(self, kind: str, work: Callable[[], _T], *, upload: Path | None = None) -> Future[_T]:
        # Use the concurrent Future for ownership, never the cancellable asyncio
        # wrapper. Its callbacks also run if the request's loop has already closed.
        with self._lock:
            if kind not in self._pools:
                limits = {
                    "archive": _limit("VIDSIGHT_ARCHIVE_MAX_WORKERS", 2),
                    "asr": _limit("VIDSIGHT_LOCAL_ASR_MAX_WORKERS", 1),
                    "media": 4,  # cloud ASR, hashing and multimodal preparation
                }
                self._pools[kind] = ThreadPoolExecutor(
                    max_workers=limits[kind], thread_name_prefix=f"vidsight-{kind}"
                )
            future = self._pools[kind].submit(copy_context().run, work)
            self._active.add(future)
            if upload is not None:
                self._readers.setdefault(upload, set()).add(future)
        # add_done_callback may run inline if the job already finished.
        future.add_done_callback(lambda done: self._release(done, upload))
        return future

    def _release(self, done: Future, path: Path | None) -> None:
        with self._lock:
            self._active.remove(done)
            if path is None:
                return
            readers = self._readers[path]
            readers.remove(done)
            if readers:
                return
            del self._readers[path]
            if path not in self._pending_delete:
                return
            self._pending_delete.remove(path)
        _unlink(path)

    def cleanup_upload(self, path: Path) -> None:
        with self._lock:
            if path in self._readers:
                self._pending_delete.add(path)
                return
        _unlink(path)

    async def shutdown(self, timeout: float = 5.0) -> None:
        with self._lock:
            pending = list(self._active)
        for future in pending:
            future.cancel()
        if pending:
            drain = asyncio.gather(*(asyncio.wrap_future(f) for f in pending), return_exceptions=True)
            with_timeout = await asyncio.wait([drain], timeout=timeout)
            if with_timeout[1]:
                # Keep the same pools if a new lifespan starts before these
                # workers finish. Replacing them would double the actual quota.
                logger.warning("Media workers still draining after shutdown deadline")
                return
        with self._lock:
            if self._active:
                return
            pools, self._pools = self._pools, {}
        for pool in pools.values():
            pool.shutdown(wait=False, cancel_futures=True)


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Failed to remove temporary upload", exc_info=True)


media_workers = MediaWorkers()


def cleanup_upload(path: Path) -> None:
    media_workers.cleanup_upload(path)
