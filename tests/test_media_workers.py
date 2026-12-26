"""Exercise thread lifetimes independently of any local Whisper installation."""

import asyncio
from threading import Event

import pytest

from web import analysis
from web.media_workers import MediaWorkers
from web.schemas import AnalyzeRequest

pytestmark = pytest.mark.anyio


async def test_cancelled_waiter_does_not_free_worker_or_remove_live_upload(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDSIGHT_LOCAL_ASR_MAX_WORKERS", "1")
    workers = MediaWorkers()
    monkeypatch.setattr(analysis, "media_workers", workers)
    upload = tmp_path / "video.mp4"
    upload.write_bytes(b"fixture")
    first, second = analysis._MediaRun(), analysis._MediaRun()
    started, release, next_started = Event(), Event(), Event()
    config = AnalyzeRequest(url="file.mp4")
    folder = tmp_path / "temp"

    def work():
        started.set()
        assert release.wait(5)
        # Cancellation can precede registration of the working directory.
        folder.mkdir()
        analysis.register_asr_temp_dir(first.key, folder)
        return upload.read_bytes()

    try:
        first.start_asr(config, work, upload=upload)
        assert await asyncio.to_thread(started.wait, 3)
        first.close()
        workers.cleanup_upload(upload)
        second.start_asr(config, next_started.set)
        assert not await asyncio.to_thread(next_started.wait, 0.05)
        assert upload.exists()
        assert (
            await asyncio.wrap_future(workers.submit("archive", lambda: "independent"))
            == "independent"
        )
        release.set()
        assert await asyncio.wrap_future(first.worker) == b"fixture"
        await asyncio.wait_for(asyncio.wrap_future(second.worker), 3)
        assert not upload.exists() and not folder.exists()
    finally:
        release.set()
        second.close()
        await workers.shutdown()


async def test_cancel_queued_job_never_executes_it(monkeypatch):
    monkeypatch.setenv("VIDSIGHT_ARCHIVE_MAX_WORKERS", "1")
    workers = MediaWorkers()
    started, release, abandoned = Event(), Event(), Event()
    try:
        one = workers.submit("archive", lambda: (started.set(), release.wait(5)))
        assert await asyncio.to_thread(started.wait, 3)
        two = workers.submit("archive", abandoned.set)
        assert two.cancel()
        release.set()
        await asyncio.wrap_future(one)
    finally:
        release.set()
        await workers.shutdown()
    assert not abandoned.is_set()


async def test_cancellation_during_upsert_rolls_back_record_and_history(tmp_path, monkeypatch):
    from concurrent.futures import CancelledError
    from contextlib import contextmanager

    from core import SubtitleLine
    from platforms.base import ContentInfo
    from web import library
    from web.services import create_analysis_service
    from web.summary_runtime import summary_cancel_event

    db = tmp_path / "library.db"
    library.init_db(db)
    service = create_analysis_service(db, tmp_path / "archives")
    payload = await service.summarize_and_save(
        info=ContentInfo(title="original"),
        lines=[SubtitleLine(1, 2, "sample")],
        source="subtitle",
        config=AnalyzeRequest(url="test", use_llm=False),
        video_extra={"id": "test", "source_url": "test", "embed_url": ""},
        transcript_extra={},
    )
    signal = Event()
    real_connect = library._connect

    @contextmanager
    def cancel_during_write(path):
        with real_connect(path) as conn:
            conn.set_trace_callback(
                lambda sql: signal.set() if "INSERT INTO analyses (" in sql else None
            )
            yield conn

    token = summary_cancel_event.set(signal)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(library, "_connect", cancel_during_write)
            with pytest.raises(CancelledError):
                library.save_analysis({**payload, "summary": {"overview": "discarded"}}, db)
    finally:
        summary_cancel_event.reset(token)
    assert library.load_analysis_summary("test", db) == payload["summary"]
    with real_connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM summary_history").fetchone() == (0,)


async def test_summary_thread_receives_cancellation_outside_job_manager(tmp_path):
    import anyio

    from platforms.base import ContentInfo
    from web.services import create_analysis_service
    from web.summary_runtime import summary_cancel_event

    service = create_analysis_service(tmp_path / "db", tmp_path / "archives")
    started, stopped = Event(), Event()

    def summarize(*args):
        signal = summary_cancel_event.get()
        started.set()
        if signal.wait(3):
            stopped.set()
        return {"overview": "discarded"}

    service.deps.summarize_with_llm = summarize
    async with anyio.create_task_group() as group:
        group.start_soon(
            service._summarize_in_worker,
            ContentInfo(title="Test"),
            "text",
            AnalyzeRequest(url="test"),
            None,
        )
        assert await asyncio.to_thread(started.wait, 2)
        group.cancel_scope.cancel()
    assert await asyncio.to_thread(stopped.wait, 2)
    assert summary_cancel_event.get() is None


@pytest.mark.parametrize("when", ["queued", "downloading", "replaced", "success"])
async def test_only_current_record_can_publish_archive(tmp_path, monkeypatch, when):
    from core import SubtitleLine
    from core.archive import safe_archive_id
    from platforms.base import ContentInfo, ContentItem
    from web import library
    from web.media_workers import ManagedBackgroundTasks
    from web.services import create_analysis_service

    db, archives = tmp_path / "test.db", tmp_path / "archives"
    library.init_db(db)
    service = create_analysis_service(db, archives)
    item = ContentItem(
        "video",
        ContentInfo(title="Original", external_id="test"),
        "https://example.org/test",
        transcript=[SubtitleLine(0, 1, "Subtitle text.")],
        transcript_source="subtitle",
    )
    service.deps.resolve_content = lambda *_args, **_kwargs: item
    tasks = ManagedBackgroundTasks()
    config = AnalyzeRequest(url=item.source_url, allow_archive=True, use_llm=False)
    events = [event async for event in service.analyze_url(config, tasks)]
    payload = events[-1]["payload"]
    assert "_archive_generation" not in payload
    rid = payload["video"]["id"]
    folder = safe_archive_id(rid)
    started, release = Event(), Event()

    def download(*args, archive_base_dir, **kwargs):
        directory = archive_base_dir / folder
        directory.mkdir(parents=True)
        (directory / "video.mp4").write_bytes(b"original")
        started.set()
        assert release.wait(5)
        return {"files": [{"type": "video", "path": f"/static/archives/{folder}/video.mp4"}]}

    # This race fixture uses sentinel bytes, not a decodable media container.
    monkeypatch.setattr(analysis.media_archive, 'verify_file', lambda *_: None)
    monkeypatch.setattr(analysis, "archive_content", download)
    if when == "queued":
        library.delete_analysis(rid, db, archives)
    task = asyncio.create_task(tasks())
    try:
        if when != "queued":
            assert await asyncio.to_thread(started.wait, 3)
            assert not (archives / folder).exists()
            if when != "success":
                library.delete_analysis(rid, db, archives)
            if when == "replaced":
                library.save_analysis(payload, db)
                (archives / folder).mkdir()
                (archives / folder / "video.mp4").write_bytes(b"replacement")
    finally:
        release.set()
        await task
        tasks.resources.close()
    assert not list(archives.glob(".pending-*"))
    if when in ("queued", "downloading"):
        assert not (archives / folder).exists()
        assert started.is_set() == (when == "downloading")
    else:
        expected = b"original" if when == "success" else b"replacement"
        assert (archives / folder / "video.mp4").read_bytes() == expected
        assert bool(library.load_analysis_archive(rid, db)) == (when == "success")


async def test_archive_owns_temp_directory_until_completion(tmp_path, monkeypatch):
    from platforms.base import ContentInfo, ContentItem
    from web.media_workers import ManagedBackgroundTasks
    from web.services import create_analysis_service

    service = create_analysis_service(tmp_path / "db", tmp_path / "archive")
    tasks = ManagedBackgroundTasks()
    run = analysis._MediaRun()
    directory = tmp_path / "temp"
    directory.mkdir()
    analysis.register_asr_temp_dir(run.key, directory)
    started, release, done = Event(), Event(), Event()

    def archive(**kwargs):
        started.set()
        release.wait(5)
        done.set()

    monkeypatch.setattr(service, "archive_task", archive)
    service._queue_archive(
        tasks, ContentItem("example", ContentInfo(title="Test"), "url"), "id", run
    )
    task = asyncio.create_task(tasks())
    try:
        assert await asyncio.to_thread(started.wait, 3)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        tasks.resources.close()
        assert directory.is_dir()
    finally:
        release.set()
        assert await asyncio.to_thread(done.wait, 3)
    # The worker removes its directory after returning from the callback.
    for _ in range(100):
        if not directory.exists():
            break
        await asyncio.sleep(0.01)
    assert not directory.exists()
