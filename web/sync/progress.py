"""Durable append checkpoints, separate from the cache of completed links."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from web.migrations import connect
from web.sync.notes import Block


class AppendRejected(RuntimeError):
    """The service explicitly rejected the request; it is safe to resend."""


@dataclass
class Progress:
    remote_id: str = ""
    url: str = ""
    written: int = 0
    pending_end: int | None = None
    # Standalone adapters work without a DB. sync_analysis supplies a durable writer.
    save: Callable[[Progress], None] | None = None

    def checkpoint(self, written: int, pending_end: int | None = None) -> None:
        self.written = written
        self.pending_end = pending_end
        if self.save:
            self.save(self)

    @contextmanager
    def append(self, count: int) -> Iterator[None]:
        # A timeout, malformed receipt or process exit may happen *after* a
        # remote write. Remember the attempted range before sending it.
        end = self.written + count
        self.checkpoint(self.written, end)
        try:
            yield
        except AppendRejected:
            self.checkpoint(self.written)
            raise
        self.checkpoint(end)

    def reconcile(
        self, children: list[Block], remote: Iterable[Block], signature: Callable[[Block], tuple],
    ) -> None:
        """After an ambiguous append, resume only from a matching remote prefix."""
        if self.pending_end is None:
            return
        error = "Cannot verify interrupted append; check the remote note before retrying"
        count = 0
        for block in remote:
            try:
                if count >= self.pending_end or signature(block) != signature(children[count]):
                    raise RuntimeError(error)
            except (KeyError, TypeError, IndexError) as exc:
                # Do not put unexpected remote values in the persisted error.
                raise RuntimeError(error) from exc
            count += 1
        if count < self.written:
            raise RuntimeError(error)
        self.checkpoint(count)


def load_progress(
    analysis_id: str, platform: str, destination_hash: str, content_hash: str, db_path: Path,
) -> Progress:
    key = (analysis_id, platform, destination_hash, content_hash)
    with connect(db_path) as conn:
        row = conn.execute("""
            SELECT remote_id, remote_url, written, pending_end FROM analysis_sync_progress
            WHERE analysis_id = ? AND platform = ? AND destination_hash = ? AND content_hash = ?
        """, key).fetchone()

    def save(progress: Progress) -> None:
        with connect(db_path, immediate=True) as conn:
            cursor = conn.execute("""
                INSERT OR REPLACE INTO analysis_sync_progress
                    (analysis_id, platform, destination_hash, content_hash, remote_id, remote_url, written, pending_end)
                SELECT ?, ?, ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM analyses WHERE id = ?)
            """, (*key, progress.remote_id, progress.url, progress.written, progress.pending_end, analysis_id))
            if not cursor.rowcount:
                raise RuntimeError("Analysis deleted during sync")

    return Progress(*(row or ()), save=save)
