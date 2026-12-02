"""Regressions found by the November 2026 repository audit.

Exercise real protocol/SQLite boundaries and resource ownership; external
media, models and paid APIs stay mocked.
"""
from __future__ import annotations

import asyncio
import io
import json
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

import cli.client
import cli.export_cmd
import cli.list_cmd
import cli.search
import cli.summarize
import cli.transcribe
import core.asr
import core.net
import web.agent
import web.app
import web.library as library
import web.summarization as summarization
from core.models import SubtitleLine, VideoSummaryError
from platforms.base import ContentInfo, ContentItem, extract_text_content
from platforms.cookies import parse_cookie_header
from platforms.extractors import netease, weixin, xiaohongshu, zhihu
from web.analysis import AnalysisDependencies, AnalysisService, sse_message
from web.schemas import AnalyzeRequest, ProofreadRequest


def payload(record_id="record", **video):
    return {
        "video": {
            "id": record_id, "title": "Audit", "owner": "Author",
            "description": "", "pic": None, "duration": 10,
            "source_url": "https://example.com/video", "embed_url": "",
            "platform": "bilibili", "source": "subtitle", "content_type": "video",
            **video,
        },
        "transcript": {
            "plain_text": "original text", "timestamped_text": "[00:01] original text",
            "lines": [{"start": 1, "end": 2, "text": "original text"}],
        },
        "summary": {"overview": "Overview", "keywords": ["审计", "searchable"]},
    }


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "nested" / "library.db"
    library.init_db(path)
    monkeypatch.setattr(web.app, "DB_PATH", path)
    return path


@pytest.mark.parametrize("action", ["reanalyze", "retranscribe"])
def test_explicit_reruns_bypass_reuse(action, db, monkeypatch):
    library.save_analysis(payload(), db)
    submit = MagicMock(return_value="new-job")
    monkeypatch.setattr(web.app.job_manager, "submit_job", submit)
    response = TestClient(web.app.app).post(f"/api/analyses/record/{action}", json={})
    assert response.status_code == 200
    config = submit.call_args.args[0]
    assert config.force
    assert config.force_asr == (action == "retranscribe")


@pytest.mark.anyio
async def test_force_asr_bypasses_reuse_and_existing_subtitles(db, tmp_path):
    library.save_analysis(payload(), db)
    content = ContentItem(
        platform="bilibili", source_url="https://example.com/video",
        info=ContentInfo(title="Fresh", external_id="fresh"),
        transcript=[SubtitleLine(0, 1, "old subtitles")],
    )
    deps = AnalysisDependencies(
        resolve_content=MagicMock(return_value=content),
        summarize_with_llm=MagicMock(),
        summarize_locally=MagicMock(return_value={"overview": "Fresh"}),
        save_analysis=MagicMock(), update_archive=MagicMock(), update_analysis_pic=MagicMock(),
    )
    service = AnalysisService(db_path=db, archive_dir=tmp_path, dependencies=deps)
    service._run_remote_asr = MagicMock(return_value=([SubtitleLine(0, 2, "fresh ASR")], None))
    config = AnalyzeRequest(url="https://example.com/video", force_asr=True, use_llm=False)
    events = [event async for event in service.analyze_url(config)]
    service._run_remote_asr.assert_called_once()
    assert events[-1]["payload"]["transcript"]["plain_text"] == "fresh ASR"


def test_fts_executes_without_silent_like_fallback_and_keeps_total(db):
    library.save_analysis(payload("a", title="searchable guide"), db)
    library.save_analysis(payload("b", title="another searchable guide"), db)
    with library._connect(db) as conn:
        conn.row_factory = sqlite3.Row
        result = library._list_analyses_fts(conn, "searchable", "", "", "", 2, 99)
    assert result == {"total": 2, "items": []}


@pytest.mark.parametrize("query", ["", "searchable"])
def test_library_honors_oldest_and_newest_sort(db, query):
    library.save_analysis(payload("old", title="searchable"), db)
    library.save_analysis(payload("new", title="searchable"), db)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE analyses SET created_at = '2020-01-01' WHERE id = 'old'")
        conn.execute("UPDATE analyses SET created_at = '2025-01-01' WHERE id = 'new'")
    assert [r["id"] for r in library.list_analyses(db, q=query, sort_order="oldest")["items"]] == ["old", "new"]
    assert [r["id"] for r in library.list_analyses(db, q=query, sort_order="newest")["items"]] == ["new", "old"]


def test_short_query_searches_summary_keywords(db):
    library.save_analysis(payload(), db)
    assert library.list_analyses(db, q="审计")["total"] == 1


def test_batch_export_skips_deleted_records_using_real_repository(db):
    library.save_analysis(payload(), db)
    response = TestClient(web.app.app).post(
        "/api/analyses/export/batch", json={"ids": ["record", "deleted"], "format": "text"}
    )
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == ["Audit.txt"]
        assert "original text" in archive.read("Audit.txt").decode()


@pytest.mark.parametrize("body", [{"ids": 1}, {"ids": [None]}, {"ids": ["record"], "format": {}}])
def test_batch_export_rejects_malformed_body(body):
    assert TestClient(web.app.app).post("/api/analyses/export/batch", json=body).status_code == 422


@pytest.mark.parametrize("endpoint", ["/api/analyze/local", "/api/agent/analyze/local"])
def test_upload_validation_returns_422_before_tempfile_write(endpoint, monkeypatch):
    upload = AsyncMock()
    monkeypatch.setattr(web.agent, "stream_upload_to_tempfile", upload)
    monkeypatch.setattr(web.app, "stream_upload_to_tempfile", upload)
    response = TestClient(web.app.app).post(
        endpoint, files={"file": ("media.wav", b"audio")},
        data={"temperature": "5", "force": "true"},
    )
    assert response.status_code == 422
    upload.assert_not_called()


@pytest.mark.anyio
async def test_cancelled_upload_removes_partial_file(tmp_path, monkeypatch):
    real_tempfile = web.agent.tempfile.NamedTemporaryFile
    monkeypatch.setattr(
        web.agent.tempfile, "NamedTemporaryFile",
        lambda **kwargs: real_tempfile(dir=tmp_path, **kwargs),
    )
    upload = MagicMock()
    upload.read = AsyncMock(side_effect=[b"partial", asyncio.CancelledError()])
    with pytest.raises(asyncio.CancelledError):
        await web.agent.stream_upload_to_tempfile(upload, 1000)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.anyio
async def test_job_persistence_serializes_progress_before_terminal_state(monkeypatch):
    manager = web.agent.JobManager()
    manager.configure_persistence(Path("/unused-test-db"))
    manager._jobs["job"] = {"status": "running"}
    started, release = asyncio.Event(), asyncio.Event()
    saved = []

    async def save_in_threadpool(_fn, snapshot, _db):
        if not saved:
            started.set()
            await release.wait()
        saved.append(snapshot["status"])

    monkeypatch.setattr(web.agent, "run_in_threadpool", save_in_threadpool)
    manager._persist("job")
    await asyncio.wait_for(started.wait(), 2)
    manager._jobs["job"]["status"] = "done"
    terminal = asyncio.create_task(manager._persist_now("job"))
    await asyncio.sleep(0)
    release.set()
    await asyncio.wait_for(terminal, 2)
    assert saved == ["running", "done"]


@pytest.mark.parametrize("module,argv", [
    (cli.list_cmd, ["--json"]),
    (cli.search, ["Audit", "--json"]),
    (cli.export_cmd, ["record", "text"]),
])
def test_explicit_database_overrides_environment_and_skips_server(module, argv, db, tmp_path, monkeypatch, capsys):
    library.save_analysis(payload(), db)
    monkeypatch.setenv("VIDSIGHT_DB_PATH", str(tmp_path / "other.db"))
    server = MagicMock(return_value=True)
    monkeypatch.setattr(module, "is_server_available", server)
    assert module.main([*argv, "--db-path", str(db)]) == 0
    server.assert_not_called()
    assert "Audit" in capsys.readouterr().out


def test_delegated_summarize_reads_real_sse_payload_and_preserves_options(capsys, monkeypatch):
    seen = []
    result = payload()

    def handle(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, text=sse_message({"step": 1, "msg": "Working"}) + sse_message({"done": True, "payload": result}))

    client = httpx.Client(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(httpx, "Client", lambda **_: client)
    assert cli.client.delegate_api_call(
        "summarize", ["https://example.com/video.mp4", "--no-asr", "--asr-model", "tiny", "--format", "json"]
    ) == 0
    assert json.loads(capsys.readouterr().out) == result["summary"]
    assert seen[0]["allow_asr"] is False
    assert seen[0]["asr_model"] == "tiny"


@pytest.mark.parametrize("module", [cli.summarize, cli.transcribe])
def test_remote_media_extension_is_not_classified_as_missing_local_file(module, db, monkeypatch, capsys):
    content = ContentItem(
        platform="bilibili", source_url="https://example.com/video.mp4",
        info=ContentInfo(
            title="Remote title", external_id="BV123", owner="Remote owner",
            content_type="article", pic="https://example.com/cover.jpg",
        ),
        transcript=[SubtitleLine(0, 1, "remote transcript")], transcript_source="text",
        blocks=[{"type": "text", "text": "remote transcript"}],
    )
    resolve = MagicMock(return_value=content)
    monkeypatch.setattr("platforms.resolve_content", resolve)
    monkeypatch.setenv("VIDSIGHT_DB_PATH", str(db))
    assert module.main(["https://example.com/video.mp4", "--local-only"]) == 0
    resolve.assert_called_once()
    assert "remote transcript" in capsys.readouterr().out
    if module is cli.summarize:
        stored = library.load_analysis_detail("bilibili:BV123", db)
        assert stored["video"]["owner"] == "Remote owner"
        assert stored["video"]["content_type"] == "article"
        assert stored["transcript"]["blocks"] == content.blocks


@pytest.mark.parametrize("fail", [False, True])
def test_local_transcription_cleans_only_owned_workdir(tmp_path, monkeypatch, fail):
    media = tmp_path / "audio.wav"
    media.write_bytes(b"audio")
    seen = []

    def transcribe(_media, work_dir, *_args):
        assert work_dir.is_dir()
        seen.append(work_dir)
        (work_dir / "transcript.txt").write_text("text")
        if fail:
            raise VideoSummaryError("failed")
        return [SubtitleLine(0, 1, "text")]

    monkeypatch.setattr(core.asr, "transcribe_audio", transcribe)
    if fail:
        with pytest.raises(VideoSummaryError):
            core.asr.transcribe_local_file(media)
    else:
        core.asr.transcribe_local_file(media)
    assert not seen[0].exists()

    explicit = tmp_path / "user-work"
    explicit.mkdir()
    try:
        core.asr.transcribe_local_file(media, explicit)
    except VideoSummaryError:
        pass
    assert (explicit / "transcript.txt").exists()


def test_stream_download_is_atomic_on_size_limit(tmp_path, monkeypatch):
    target = tmp_path / "image.jpg"
    target.write_bytes(b"cached")
    monkeypatch.setattr(core.net.urllib.request, "urlopen", lambda *_a, **_k: io.BytesIO(b"too large"))
    with pytest.raises(VideoSummaryError, match="大小限制"):
        core.net.stream_download("https://example.com/image.jpg", target, max_bytes=2)
    assert target.read_bytes() == b"cached"
    assert list(tmp_path.iterdir()) == [target]


def test_progress_callback_failure_reaps_child(monkeypatch):
    popen = subprocess.Popen
    processes = []

    def capture(*args, **kwargs):
        process = popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(core.net.subprocess, "Popen", capture)

    def fail(*_args):
        raise RuntimeError("consumer failed")

    with pytest.raises(RuntimeError, match="consumer failed"):
        core.net.run_command_with_progress(
            [sys.executable, "-c", "print('VSDLPROGRESS 1 2 NA', flush=True); import time; time.sleep(30)"],
            "download", fail,
        )
    assert processes[0].returncode is not None


@pytest.mark.parametrize("extractor,domain,path", [
    (zhihu, "zhihu.com", "/question/1/answer/2"),
    (xiaohongshu, "xiaohongshu.com", "/explore/abc"),
    (weixin, "mp.weixin.qq.com", "/s/abc"),
    (netease, "music.163.com", "/song?id=1"),
])
def test_platform_matchers_use_hostname_boundaries(extractor, domain, path):
    assert extractor.match(f"https://{domain}:443{path}")
    assert not extractor.match(f"https://attacker{domain}{path}")
    assert not extractor.match(f"https://{domain}.attacker.example{path}")
    assert not extractor.match(f"ftp://{domain}{path}")


def test_netscape_httponly_cookie_is_not_a_comment():
    raw = "# Netscape HTTP Cookie File\n#HttpOnly_.zhihu.com\tTRUE\t/\tTRUE\t0\tsession\tsecret"
    assert parse_cookie_header(raw) == "session=secret"


def test_html_compatibility_helper_uses_real_parser():
    assert extract_text_content("<p>Hello</p><script>ignore()</script><p>world</p>") == "Hello world"


def test_chunk_budget_includes_joined_spaces():
    chunks = summarization.chunk_text("abcd!\nefgh!\nijkl!", 10)
    assert all(len(chunk) <= 10 for chunk in chunks)
    assert "".join(chunks).replace(" ", "") == "abcd!efgh!ijkl!"


def test_llm_preserves_custom_versioned_api_path():
    assert summarization.normalize_api_base("https://example.com/api/v3") == "https://example.com/api/v3"


def test_null_llm_content_is_a_typed_failure(monkeypatch):
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = b'{"choices":[{"message":{"content":null}}]}'
    monkeypatch.setattr(summarization.urllib.request, "urlopen", lambda *_a, **_k: response)
    with pytest.raises(VideoSummaryError, match="无法解析"):
        summarization.openai_chat_completion("https://example.com/v1", "test", "model", [], 0, 100)


def test_invalid_proofread_text_preserves_original(monkeypatch):
    monkeypatch.setattr(summarization, "openai_chat_completion", lambda **_: '[{"start":0,"end":1,"text":null}]')
    lines = [{"start": 2, "end": 3, "text": "original"}]
    assert summarization.proofread_subtitles("Title", lines, ProofreadRequest(api_key="test")) == lines

@pytest.mark.anyio
async def test_cancelling_queued_upload_cleans_file(tmp_path):
    media = tmp_path / "queued.wav"
    media.write_bytes(b"audio")
    manager = web.agent.JobManager()
    manager._semaphore = asyncio.Semaphore(0)
    job_id = manager.submit_job(AnalyzeRequest(url="queued.wav"), local_file_path=media)
    task = manager._active_tasks[job_id]
    await asyncio.sleep(0)
    await manager.cancel_job(job_id)
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0)
    assert not media.exists()
    assert manager.get_job(job_id)["status"] == "cancelled"


@pytest.mark.anyio
@pytest.mark.parametrize("extract_only", [False, True])
async def test_user_workdir_is_preserved_even_if_name_looks_temporary(tmp_path, db, extract_only):
    directory = tmp_path / "vidsight-asr-my-work"
    directory.mkdir()
    media = directory / "video.mp4"
    media.write_bytes(b"user media")
    content = ContentItem(
        platform="bilibili", source_url="https://example.com/video",
        info=ContentInfo(title="Title", external_id="id"), requires_asr=True,
    )
    deps = AnalysisDependencies(
        resolve_content=MagicMock(return_value=content), summarize_with_llm=MagicMock(),
        summarize_locally=MagicMock(return_value={"overview": "Overview"}),
        save_analysis=MagicMock(), update_archive=MagicMock(), update_analysis_pic=MagicMock(),
    )
    service = AnalysisService(db_path=db, archive_dir=tmp_path / "archive", dependencies=deps)
    service._run_remote_asr = MagicMock(return_value=([SubtitleLine(0, 1, "text")], str(media)))
    config = AnalyzeRequest(url=content.source_url, work_dir=str(directory), force=True, use_llm=False)
    stream = service.extract_transcript(config) if extract_only else service.analyze_url(config)
    events = [event async for event in stream]
    assert events[-1].get("done")
    assert media.read_bytes() == b"user media"


def test_rewrite_snapshot_restore_keeps_provenance(db):
    original = {"overview": "Original", "key_points": ["point"], "keywords": ["tag"], "mode": "local"}
    library.save_analysis(payload(), db)
    response = TestClient(web.app.app).post(
        "/api/analyses/record/rewrite/commit", json={"summary": original}
    )
    assert response.status_code == 200
    assert library.load_analysis_detail("record", db)["summary"] == original


def test_job_status_returns_live_progress(monkeypatch):
    monkeypatch.setattr(web.agent.job_manager, "get_job", lambda _: {
        "status": "running", "message": "Transcribing", "step": 1,
        "video": None, "created_at": 1, "completed_at": None,
        "stage": "asr", "asr_progress": 0.4, "download_progress": 1.0,
    })
    response = TestClient(web.app.app).get("/api/agent/jobs/test")
    assert response.status_code == 200
    assert response.json()["asr_progress"] == 0.4
    assert response.json()["stage"] == "asr"

def test_archived_image_cannot_get_executable_html_extension(tmp_path, monkeypatch):
    import core.archive

    def download(_url, destination, **_kwargs):
        destination.write_bytes(b"image bytes")

    monkeypatch.setattr(core.archive, "stream_download", download)
    archive = core.archive.archive_content(
        "https://example.com/note", "xiaohongshu", "note",
        ["https://example.com/untrusted.html"], archive_base_dir=tmp_path,
    )
    directory = core.archive.safe_archive_id("note")
    assert archive["images"] == [f"/static/archives/{directory}/image_0.jpg"]
    assert (tmp_path / directory / "image_0.jpg").read_bytes() == b"image bytes"
