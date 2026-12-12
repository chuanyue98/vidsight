from __future__ import annotations

import json
import os
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core import VideoSummaryError
from core.models import SubtitleLine
from platforms.base import ContentInfo, ContentItem
from web.analysis import (
    AnalysisDependencies,
    AnalysisService,
    _sync_request_from_config,
    build_entry_id,
    register_asr_temp_dir,
    schedule_asr_temp_cleanup,
    sse_message,
    sweep_stale_asr_temp_dirs,
    unregister_asr_temp_dir,
)


class FakeRequest:
    """Minimal stand-in for starlette.requests.Request."""

    def __init__(self, connected: bool = True):
        self._connected = connected

    async def is_disconnected(self) -> bool:
        return not self._connected
from web.schemas import AnalyzeRequest

pytestmark = [pytest.mark.anyio]


@pytest.fixture
def deps():
    return AnalysisDependencies(
        resolve_content=MagicMock(),
        summarize_with_llm=MagicMock(return_value={"overview": "Summary"}),
        summarize_locally=MagicMock(return_value={"overview": "Local summary"}),
        save_analysis=MagicMock(),
        update_archive=MagicMock(),
        update_analysis_pic=MagicMock(),
    )


@pytest.fixture
def service(deps, tmp_path):
    return AnalysisService(
        db_path=tmp_path / "test.db",
        archive_dir=tmp_path / "test_archive",
        dependencies=deps,
    )


@pytest.fixture
def config():
    return AnalyzeRequest(
        url="https://example.com/video",
        allow_asr=True,
        use_llm=True,
        allow_archive=False,
        sync_on_complete=False,
    )


class TestSyncRequestFromConfig:
    def test_extracts_sync_fields(self):
        config = AnalyzeRequest(
            url="https://example.com",
            notion_api_key="nk",
            notion_parent_id="np",
            obsidian_vault_path="/obs",
            feishu_app_id="fa",
            feishu_app_secret="fs",
            feishu_folder_token="ff",
        )
        sync = _sync_request_from_config(config)
        assert sync.notion_api_key == "nk"
        assert sync.notion_parent_id == "np"
        assert sync.obsidian_vault_path == "/obs"
        assert sync.feishu_app_id == "fa"
        assert sync.feishu_app_secret == "fs"
        assert sync.feishu_folder_token == "ff"


class TestBuildEntryId:
    def test_namespaces_by_platform(self):
        info = ContentInfo(title="T", external_id="12345")
        assert build_entry_id("douyin", info) == "douyin:12345"
        assert build_entry_id("netease", info) == "netease:12345"

    def test_cross_platform_same_external_id_no_longer_collides(self):
        info = ContentInfo(title="T", external_id="12345")
        assert build_entry_id("douyin", info) != build_entry_id("netease", info)

    def test_missing_external_id_falls_back_to_local(self):
        info = ContentInfo(title="T", external_id=None)
        assert build_entry_id("xiaohongshu", info) == "xiaohongshu:local"

    def test_missing_external_id_uses_source_url_fingerprint(self):
        import hashlib

        info = ContentInfo(title="T", external_id=None)
        url = "https://example.com/first"
        expected = hashlib.sha256(url.encode()).hexdigest()[:16]
        assert build_entry_id("webpage", info, url) == f"webpage:{expected}"
        assert build_entry_id("webpage", info, url) != build_entry_id(
            "webpage", info, "https://example.com/second"
        )

    def test_bilibili_page_1_or_absent_page_no_gets_bare_bvid(self):
        info = ContentInfo(title="T", external_id="BV1xx", metadata={"page_no": 1})
        assert build_entry_id("bilibili", info) == "bilibili:BV1xx"
        info.metadata["page_no"] = "1"
        assert build_entry_id("bilibili", info) == "bilibili:BV1xx"
        info_no_meta = ContentInfo(title="T", external_id="BV1xx")
        assert build_entry_id("bilibili", info_no_meta) == "bilibili:BV1xx"

    def test_bilibili_multi_part_pages_get_distinct_ids(self):
        info_p1 = ContentInfo(title="T", external_id="BV1xx", metadata={"page_no": 1})
        info_p2 = ContentInfo(title="T", external_id="BV1xx", metadata={"page_no": 2})
        id_p1 = build_entry_id("bilibili", info_p1)
        id_p2 = build_entry_id("bilibili", info_p2)
        assert id_p1 != id_p2
        assert id_p2 == "bilibili:BV1xx:p2"


class TestSseMessage:
    def test_serializes_event(self):
        msg = sse_message({"step": 1, "msg": "hello"})
        assert msg.startswith("data: ")
        assert msg.endswith("\n\n")
        parsed = json.loads(msg[6:].strip())
        assert parsed == {"step": 1, "msg": "hello"}


class TestCleanupAsrTempParent:
    def test_noop_when_none(self):
        AnalysisService.cleanup_asr_temp_parent(None)

    def test_noop_when_non_temp_path(self, monkeypatch):
        mock_rm = MagicMock()
        monkeypatch.setattr("shutil.rmtree", mock_rm)
        AnalysisService.cleanup_asr_temp_parent("/some/data/file.mp4")
        mock_rm.assert_not_called()

    def test_removes_temp_dir(self, monkeypatch):
        mock_rm = MagicMock()
        monkeypatch.setattr("shutil.rmtree", mock_rm)
        AnalysisService.cleanup_asr_temp_parent("/tmp/vidsight-asr-abc123/video.mp4")
        mock_rm.assert_called_once()


class TestAsrTempDirRegistry:
    def test_register_then_schedule_cleanup_removes_dir(self, tmp_path):
        d = tmp_path / "vidsight-asr-abc"
        d.mkdir()
        (d / "video.mp4").touch()
        register_asr_temp_dir("entry-cleanup", d)
        assert schedule_asr_temp_cleanup("entry-cleanup", delay=0.0) is True
        deadline = time.monotonic() + 5
        while d.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not d.exists()

    def test_schedule_without_registration_returns_false(self):
        assert schedule_asr_temp_cleanup("never-registered") is False

    def test_unregister_prevents_scheduled_cleanup(self, tmp_path):
        d = tmp_path / "vidsight-asr-x"
        d.mkdir()
        register_asr_temp_dir("entry-unreg", d)
        unregister_asr_temp_dir("entry-unreg")
        assert schedule_asr_temp_cleanup("entry-unreg", delay=0.0) is False
        assert d.exists()

    def test_register_keeps_first_dir_on_duplicate_entry(self, tmp_path):
        """The same content parsed concurrently twice registers two temp
        dirs under one entry_id. The registry must keep the first: if the
        second overwrote it, a disconnect of the first request would delay-
        delete the dir the still-running second request is writing into."""
        d1 = tmp_path / "vidsight-asr-first"
        d2 = tmp_path / "vidsight-asr-second"
        d1.mkdir()
        d2.mkdir()
        register_asr_temp_dir("dup-entry", d1)
        register_asr_temp_dir("dup-entry", d2)
        assert schedule_asr_temp_cleanup("dup-entry", delay=0.0) is True
        deadline = time.monotonic() + 5
        while d1.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not d1.exists()
        assert d2.exists()  # second run's dir survives

    def test_sweep_removes_only_stale_vidsight_dirs(self, tmp_path, monkeypatch):
        monkeypatch.setattr("web.analysis.tempfile.gettempdir", lambda: str(tmp_path))
        stale = tmp_path / "vidsight-asr-old"
        stale.mkdir()
        old_ts = time.time() - 48 * 3600
        os.utime(stale, (old_ts, old_ts))
        fresh = tmp_path / "vidsight-asr-new"
        fresh.mkdir()
        unrelated = tmp_path / "unrelated-dir"
        unrelated.mkdir()

        sweep_stale_asr_temp_dirs(max_age_hours=24)

        assert not stale.exists()
        assert fresh.exists()
        assert unrelated.exists()


class TestAnalyzeUrl:
    @staticmethod
    def _make_content(info=None, lines=None, **kw) -> ContentItem:
        kwargs = dict(
            info=info or ContentInfo(title="T", owner="O", description="D"),
            transcript=lines or [],
            transcript_source="youtube",
            platform="youtube",
            source_url="https://youtube.com/watch?v=123",
            embed_url="",
            media_url="",
        )
        kwargs.update(kw)
        return ContentItem(**kwargs)

    async def test_happy_path_with_transcript(self, service, deps, config):
        info = ContentInfo(title="Test", owner="auth", description="desc")
        lines = [SubtitleLine(text="hello", start=0, end=100)]
        content = self._make_content(info=info, lines=lines)
        deps.resolve_content.return_value = content
        deps.summarize_with_llm.return_value = {"summary": "test"}
        with patch.object(AnalyzeRequest, "effective_api_key", return_value="key"):
            events = [e async for e in service.analyze_url(config, MagicMock())]

        assert events[0]["step"] == 0
        assert events[1]["step"] == 1
        assert "解析成功" in events[1]["msg"]
        assert events[2]["step"] == 2
        assert events[3]["step"] == 3
        assert events[4]["step"] == 4
        assert events[5]["done"] is True
        assert events[5]["payload"]["summary"]["summary"] == "test"
        deps.summarize_with_llm.assert_called_once()
        deps.save_analysis.assert_called_once()

    async def test_requires_asr_raises_when_disabled(self, service, deps, config):
        content = self._make_content(requires_asr=True)
        config.allow_asr = False
        deps.resolve_content.return_value = content

        events = [e async for e in service.analyze_url(config, MagicMock())]
        assert "error" in events[-1]
        assert "ASR 已关闭" in events[-1]["error"]

    async def test_empty_transcript_after_asr(self, service, deps, config):
        content = self._make_content(requires_asr=True)
        deps.resolve_content.return_value = content
        service._run_remote_asr = MagicMock(return_value=([], None))

        events = [e async for e in service.analyze_url(config, MagicMock())]
        assert "error" in events[-1]
        assert "转写结果为空" in events[-1]["error"]

    async def test_aborts_before_summarize_when_client_disconnected(self, service, deps, config):
        info = ContentInfo(title="T", owner="O", description="D")
        lines = [SubtitleLine(text="hello", start=0, end=100)]
        deps.resolve_content.return_value = self._make_content(info=info, lines=lines)
        deps.summarize_with_llm.return_value = {"summary": "test"}
        request = FakeRequest(connected=False)
        with patch.object(AnalyzeRequest, "effective_api_key", return_value="key"):
            events = [e async for e in service.analyze_url(config, MagicMock(), request)]

        assert "error" in events[-1]
        assert "断开" in events[-1]["error"]
        deps.summarize_with_llm.assert_not_called()
        deps.save_analysis.assert_not_called()

    async def test_aborts_during_asr_when_client_disconnected(self, service, deps, config):
        deps.resolve_content.return_value = self._make_content(requires_asr=True)
        service._run_remote_asr = MagicMock(
            return_value=([SubtitleLine(text="x", start=0, end=1)], None)
        )
        request = FakeRequest(connected=False)
        events = [e async for e in service.analyze_url(config, MagicMock(), request)]

        assert "error" in events[-1]
        deps.summarize_with_llm.assert_not_called()

    async def test_disconnect_schedules_delayed_temp_cleanup(self, service, deps, config):
        """future.cancel() can't stop the executor thread, and the generator's
        finally sees cached_video_path=None so the old cleanup was a no-op —
        the downloaded GB-scale video dir leaked. The finally must hand the
        registered temp dir to delayed cleanup instead."""
        deps.resolve_content.return_value = self._make_content(requires_asr=True)
        service._run_remote_asr = MagicMock(
            return_value=([SubtitleLine(text="x", start=0, end=1)], None)
        )
        request = FakeRequest(connected=False)
        with patch("web.analysis.schedule_asr_temp_cleanup") as mock_schedule:
            events = [e async for e in service.analyze_url(config, MagicMock(), request)]

        assert "error" in events[-1]
        mock_schedule.assert_called_once()

    async def test_archive_background_scheduled(self, service, deps, config):
        config.allow_archive = True
        info = ContentInfo(title="T", owner="O", description="D", pic="https://example.com/cover.jpg", external_id="e1")
        lines = [SubtitleLine(text="hello", start=0, end=100)]
        content = self._make_content(info=info, lines=lines, images=["img1"], blocks=[])
        deps.resolve_content.return_value = content
        deps.summarize_with_llm.return_value = {"summary": "t"}
        background = MagicMock()

        with patch.object(AnalyzeRequest, "effective_api_key", return_value="key"):
            async for _ in service.analyze_url(config, background):
                pass

        assert background.add_task.call_count == 1

    async def test_sync_on_complete_scheduled(self, service, deps, config):
        config.sync_on_complete = True
        info = ContentInfo(title="T", owner="O", description="D")
        lines = [SubtitleLine(text="hello", start=0, end=100)]
        content = self._make_content(info=info, lines=lines)
        deps.resolve_content.return_value = content
        deps.summarize_with_llm.return_value = {"summary": "t"}
        background = MagicMock()

        with patch.object(AnalyzeRequest, "effective_api_key", return_value="key"):
            async for _ in service.analyze_url(config, background):
                pass

        assert background.add_task.call_count == 1

    async def test_error_yields_video_summary_error(self, service, deps, config):
        deps.resolve_content.side_effect = VideoSummaryError("custom error")
        events = [e async for e in service.analyze_url(config, MagicMock())]
        assert events[-1]["error"] == "custom error"

    async def test_error_yields_system_error_on_unexpected(self, service, deps, config):
        deps.resolve_content.side_effect = RuntimeError("unexpected")
        events = [e async for e in service.analyze_url(config, MagicMock())]
        assert "系统错误" in events[-1]["error"]

    async def test_cleanup_in_finally_when_no_archive(self, service, deps, config):
        info = ContentInfo(title="T", owner="O", description="D")
        lines = [SubtitleLine(text="hello", start=0, end=100)]
        content = self._make_content(info=info, lines=lines)
        deps.resolve_content.return_value = content
        deps.summarize_with_llm.return_value = {"summary": "t"}
        # Only registered temporary directories belong to the run. Never infer
        # ownership from a user-supplied filename (or a missing media path).
        with patch('web.analysis.schedule_asr_temp_cleanup') as release:
            events = [event async for event in service.analyze_url(config, MagicMock())]
            assert events[-1]['done']
            release.assert_called_once()
            assert release.call_args.args[0] and release.call_args.kwargs['delay'] == 0


class TestAnalyzeLocalFile:
    async def test_happy_path(self, service, deps, config):
        deps.summarize_with_llm.return_value = {"summary": "local_result"}
        digest = MagicMock()
        digest.hexdigest.return_value = "aabbccddee11223344556677"
        file_path = Path("/tmp/test.mp4")

        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch("web.analysis.transcribe_local_file", return_value=[SubtitleLine(text="hello", start=0, end=50)]),
        ):
            events = [e async for e in service.analyze_local_file(
                file_path=file_path,
                filename="test.mp4",
                config=config,
                digest=digest,
                background_tasks=MagicMock(),
            )]

        assert events[0]["step"] == 1
        assert "ASR 转写" in events[0]["msg"]
        assert events[1]["step"] == 2
        assert "正在生成结构化总结" in events[2]["msg"]
        assert events[-1]["done"] is True

    async def test_empty_transcript_raises_error(self, service, deps, config):
        digest = MagicMock()
        digest.hexdigest.return_value = "aabbccddee11223344556677"
        file_path = Path("/tmp/test.mp4")

        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch("web.analysis.transcribe_local_file", return_value=[]),
        ):
            events = [e async for e in service.analyze_local_file(
                file_path=file_path,
                filename="test.mp4",
                config=config,
                digest=digest,
                background_tasks=MagicMock(),
            )]

        assert "转写结果为空" in events[-1]["error"]

    async def test_sync_on_complete(self, service, deps, config):
        config.sync_on_complete = True
        deps.summarize_with_llm.return_value = {"summary": "t"}
        digest = MagicMock()
        digest.hexdigest.return_value = "aabbccddee11223344556677"
        file_path = Path("/tmp/test.mp4")
        background = MagicMock()

        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch("web.analysis.transcribe_local_file", return_value=[SubtitleLine(text="hello", start=0, end=50)]),
        ):
            async for _ in service.analyze_local_file(
                file_path=file_path,
                filename="test.mp4",
                config=config,
                digest=digest,
                background_tasks=background,
            ):
                pass

        assert background.add_task.call_count == 1

    async def test_system_error_caught(self, service, deps, config):
        digest = MagicMock()
        digest.hexdigest.return_value = "aabbccddee11223344556677"
        file_path = Path("/tmp/test.mp4")

        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch("web.analysis.transcribe_local_file", side_effect=RuntimeError("boom")),
        ):
            events = [e async for e in service.analyze_local_file(
                file_path=file_path,
                filename="test.mp4",
                config=config,
                digest=digest,
                background_tasks=MagicMock(),
            )]

        assert "本地解析错误" in events[-1]["error"]

    async def test_aborts_when_client_disconnected(self, service, deps, config):
        deps.summarize_with_llm.return_value = {"summary": "local_result"}
        digest = MagicMock()
        digest.hexdigest.return_value = "aabbccddee11223344556677"
        file_path = Path("/tmp/test.mp4")
        request = FakeRequest(connected=False)
        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch("web.analysis.transcribe_local_file", return_value=[SubtitleLine(text="hello", start=0, end=50)]),
        ):
            events = [e async for e in service.analyze_local_file(
                file_path=file_path,
                filename="test.mp4",
                config=config,
                digest=digest,
                background_tasks=MagicMock(),
                request=request,
            )]

        assert "error" in events[-1]
        deps.summarize_with_llm.assert_not_called()


class TestTranscribeRemoteContent:
    async def test_uses_archived_video_when_exists(self, service, config, tmp_path):
        from core.archive import safe_archive_id

        service.db_path = tmp_path / "library.db"
        service.archive_dir = tmp_path / "archives"
        video = service.archive_dir / safe_archive_id("e1") / "video.webm"
        video.parent.mkdir(parents=True)
        video.write_bytes(b"test video")
        content = ContentItem(
            info=ContentInfo(title="T", owner="O", description="D", external_id="e1"),
            transcript=[],
            transcript_source="",
            requires_asr=True,
            platform="youtube",
            source_url="https://youtube.com/watch?v=123",
            embed_url="",
            media_url="",
        )
        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch("web.analysis.download_audio", side_effect=AssertionError("unexpected download")),
            patch("web.analysis.transcribe_local_file", return_value=[SubtitleLine(text="hello", start=0, end=100)]) as transcribe,
        ):
            lines, path = await service._transcribe_remote_content(content, "e1", config)
        assert len(lines) == 1
        assert path is None
        assert transcribe.call_args.args[0] == video

    async def test_downloads_when_not_archived(self, service, deps, config):
        content = ContentItem(
            info=ContentInfo(title="T", owner="O", description="D", external_id="e2"),
            transcript=[],
            transcript_source="",
            requires_asr=True,
            platform="youtube",
            source_url="https://youtube.com/watch?v=123",
            embed_url="",
            media_url="",
        )
        config.work_dir = ""
        config.allow_archive = False
        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch.object(Path, "exists", return_value=False),
            patch("web.analysis.download_audio", return_value=Path("/tmp/a.mp3")) as mock_dl_audio,
            patch("web.analysis.transcribe_audio", return_value=[SubtitleLine(text="hello", start=0, end=100)]),
            patch("web.analysis.tempfile.mkdtemp", return_value="/tmp/vidsight-asr-test"),
        ):
            lines, path = await service._transcribe_remote_content(content, "e2", config)
        assert path == str(Path("/tmp/a.mp3"))
        mock_dl_audio.assert_called_once()

    async def test_downloads_when_archived(self, service, deps, config):
        content = ContentItem(
            info=ContentInfo(title="T", owner="O", description="D", external_id="e2_arch"),
            transcript=[],
            transcript_source="",
            requires_asr=True,
            platform="youtube",
            source_url="https://youtube.com/watch?v=123",
            embed_url="",
            media_url="",
        )
        config.work_dir = ""
        config.allow_archive = True
        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch.object(Path, "exists", return_value=False),
            patch("web.analysis.download_video_and_audio", return_value=(Path("/tmp/v.mp4"), Path("/tmp/a.mp3"))) as mock_dl_both,
            patch("web.analysis.transcribe_audio", return_value=[SubtitleLine(text="hello", start=0, end=100)]),
            patch("web.analysis.tempfile.mkdtemp", return_value="/tmp/vidsight-asr-test"),
        ):
            lines, path = await service._transcribe_remote_content(content, "e2_arch", config)
        assert path == str(Path("/tmp/v.mp4"))
        mock_dl_both.assert_called_once()

    async def test_downloads_with_work_dir(self, service, deps, config):
        content = ContentItem(
            info=ContentInfo(title="T", owner="O", description="D", external_id="e3"),
            transcript=[],
            transcript_source="",
            requires_asr=True,
            platform="youtube",
            source_url="https://youtube.com/watch?v=123",
            embed_url="",
            media_url="",
        )
        config.work_dir = "/tmp/custom_work"
        config.allow_archive = False
        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch.object(Path, "exists", return_value=False),
            patch("web.analysis.download_audio", return_value=Path("/tmp/a.mp3")),
            patch("web.analysis.transcribe_audio", return_value=[SubtitleLine(text="hello", start=0, end=100)]),
        ):
            lines, path = await service._transcribe_remote_content(content, "e3", config)
        assert len(lines) == 1
        assert path == str(Path("/tmp/a.mp3"))


class TestSummarizeAndSave:
    async def test_uses_llm_when_configured(self, service, deps, config):
        info = ContentInfo(title="T", owner="O", description="D", duration=50)
        lines = [SubtitleLine(text="hello", start=0, end=100), SubtitleLine(text="world", start=100, end=200)]
        deps.summarize_with_llm.return_value = {"llm_result": "ok"}

        with patch.object(AnalyzeRequest, "effective_api_key", return_value="key"):
            result = await service._summarize_and_save(
                info=info,
                lines=lines,
                source="youtube",
                config=config,
                video_extra={"extra": "val"},
                transcript_extra={"blocks": []},
            )

        assert result["summary"]["mode"] == "llm"
        assert result["summary"]["llm_result"] == "ok"
        assert result["video"]["duration"] == 200
        deps.summarize_with_llm.assert_called_once()
        deps.save_analysis.assert_called_once()

    async def test_falls_back_to_local(self, service, deps, config):
        config.use_llm = False
        info = ContentInfo(title="T", owner="O", description="D")
        lines = [SubtitleLine(text="hello", start=0, end=100)]
        deps.summarize_locally.return_value = {"local_result": "ok"}

        result = await service._summarize_and_save(
            info=info,
            lines=lines,
            source="youtube",
            config=config,
            video_extra={},
            transcript_extra={},
        )

        assert result["summary"]["mode"] == "local"
        deps.summarize_locally.assert_called_once()
        deps.save_analysis.assert_called_once()

    async def test_local_fallback_when_llm_no_key(self, service, deps, config):
        info = ContentInfo(title="T", owner="O", description="D")
        lines = [SubtitleLine(text="hello", start=0, end=100)]
        deps.summarize_locally.return_value = {"local_result": "ok"}

        with patch.object(AnalyzeRequest, "effective_api_key", return_value=""):
            result = await service._summarize_and_save(
                info=info,
                lines=lines,
                source="youtube",
                config=config,
                video_extra={},
                transcript_extra={},
            )

        assert result["summary"]["mode"] == "local"

    async def test_raises_on_empty_lines(self, service, deps, config):
        with pytest.raises(VideoSummaryError, match="转写结果为空"):
            await service._summarize_and_save(
                info=MagicMock(),
                lines=[],
                source="youtube",
                config=config,
                video_extra={},
                transcript_extra={},
            )


class TestArchiveTask:
    def test_happy_path(self, service, deps):
        with patch("web.analysis.archive_content", return_value={"path": "/archive/data"}):
            service.archive_task("https://example.com/video", "youtube", "e1", None, "e1")
        deps.update_archive.assert_called_once()

    def test_cleans_up_existing_video_path(self, service, deps):
        with (
            patch("web.analysis.archive_content", return_value=None),
            patch.object(service, "cleanup_asr_temp_parent") as mock_cleanup,
        ):
            service.archive_task("url", "yt", "e1", None, "e1", "/tmp/vidsight-asr-xxx/v.mp4")
        mock_cleanup.assert_called_once_with("/tmp/vidsight-asr-xxx/v.mp4")

    def test_exception_logged(self, service, deps):
        with (
            patch("web.analysis.archive_content", side_effect=RuntimeError("archive fail")),
            patch("web.analysis.logger.exception") as mock_log,
        ):
            service.archive_task("url", "yt", "e1", None, "e1")
        mock_log.assert_called_once_with("Background archiving failed")


class TestCoverTask:
    def test_happy_path(self, service, deps):
        with patch("web.analysis.archive_cover", return_value="/covers/pic.jpg"):
            service.cover_task("https://example.com/cover.jpg", "https://example.com", "e1", "e1")
        deps.update_analysis_pic.assert_called_once()

    def test_exception_logged(self, service, deps):
        with (
            patch("web.analysis.archive_cover", side_effect=RuntimeError("cover fail")),
            patch("web.analysis.logger.exception") as mock_log,
        ):
            service.cover_task("https://example.com/cover.jpg", "https://example.com", "e1", "e1")
        mock_log.assert_called_once_with("Background cover archiving failed")


class TestAnalyzeUrlAsrProgress:
    async def test_yields_asr_progress_events(self, service, deps, config):
        content = TestAnalyzeUrl._make_content(requires_asr=True)
        deps.resolve_content.return_value = content

        def fake_run_remote_asr(content, entry_id, config, progress_callback, download_callback=None):
            for pct in [0.1, 0.3, 0.5, 0.7, 0.9]:
                progress_callback(pct * 10, 10.0)
                time.sleep(0.03)
            return [SubtitleLine(text="hello", start=0, end=100)], None

        orig_sleep = __import__("asyncio").sleep

        async def fast_sleep(_delay):
            await orig_sleep(0.01)

        with (
            patch.object(service, "_run_remote_asr", side_effect=fake_run_remote_asr),
            patch("web.analysis.asyncio.sleep", side_effect=fast_sleep),
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
        ):
            events = [e async for e in service.analyze_url(config, MagicMock())]

        progress_events = [e for e in events if "asr_progress" in e]
        assert len(progress_events) >= 2
        values = [e["asr_progress"] for e in progress_events]
        assert values == sorted(values)
        assert events[-1]["done"] is True

    async def test_progress_monotonically_increases(self, service, deps, config):
        content = TestAnalyzeUrl._make_content(requires_asr=True)
        deps.resolve_content.return_value = content

        def fake_run_remote_asr(content, entry_id, config, progress_callback, download_callback=None):
            for pct in [0.2, 0.4, 0.6, 0.8]:
                progress_callback(pct * 10, 10.0)
                time.sleep(0.03)
            return [SubtitleLine(text="hello", start=0, end=100)], None

        orig_sleep = __import__("asyncio").sleep

        async def fast_sleep(_delay):
            await orig_sleep(0.01)

        with (
            patch.object(service, "_run_remote_asr", side_effect=fake_run_remote_asr),
            patch("web.analysis.asyncio.sleep", side_effect=fast_sleep),
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
        ):
            events = [e async for e in service.analyze_url(config, MagicMock())]

        progress_events = [e for e in events if "asr_progress" in e]
        assert len(progress_events) >= 2
        values = [e["asr_progress"] for e in progress_events]
        for i in range(1, len(values)):
            assert values[i] >= values[i - 1]

    async def test_yields_download_progress_events(self, service, deps, config):
        content = TestAnalyzeUrl._make_content(requires_asr=True)
        deps.resolve_content.return_value = content

        def fake_run_remote_asr(content, entry_id, config, progress_callback, download_callback=None):
            if download_callback:
                for cur in [1000, 3000, 5000]:
                    download_callback(cur, 5000)
                    time.sleep(0.03)
            return [SubtitleLine(text="hello", start=0, end=100)], None

        orig_sleep = __import__("asyncio").sleep

        async def fast_sleep(_delay):
            await orig_sleep(0.01)

        with (
            patch.object(service, "_run_remote_asr", side_effect=fake_run_remote_asr),
            patch("web.analysis.asyncio.sleep", side_effect=fast_sleep),
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
        ):
            events = [e async for e in service.analyze_url(config, MagicMock())]

        dl_events = [e for e in events if "download_progress" in e]
        assert len(dl_events) >= 1
        assert dl_events[0]["stage"] == "download"
        assert dl_events[-1]["download_progress"] <= 1.0
        assert events[-1]["done"] is True


class TestAnalyzeLocalFileAsrProgress:
    async def test_yields_asr_progress_events(self, service, deps, config):
        digest = MagicMock()
        digest.hexdigest.return_value = "aabbccddee11223344556677"
        file_path = Path("/tmp/test.mp4")

        def fake_run_local_asr(file_path, config, progress_callback):
            for pct in [0.1, 0.3, 0.5, 0.7, 0.9]:
                progress_callback(pct * 10, 10.0)
                time.sleep(0.03)
            return [SubtitleLine(text="hello", start=0, end=50)]

        orig_sleep = __import__("asyncio").sleep

        async def fast_sleep(_delay):
            await orig_sleep(0.01)

        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch.object(service, "_run_local_asr", side_effect=fake_run_local_asr),
            patch("web.analysis.asyncio.sleep", side_effect=fast_sleep),
        ):
            events = [e async for e in service.analyze_local_file(
                file_path=file_path,
                filename="test.mp4",
                config=config,
                digest=digest,
                background_tasks=MagicMock(),
            )]

        progress_events = [e for e in events if "asr_progress" in e]
        assert len(progress_events) >= 2
        values = [e["asr_progress"] for e in progress_events]
        assert values == sorted(values)
        assert events[-1]["done"] is True

    async def test_progress_monotonically_increases(self, service, deps, config):
        digest = MagicMock()
        digest.hexdigest.return_value = "aabbccddee11223344556677"
        file_path = Path("/tmp/test.mp4")

        def fake_run_local_asr(file_path, config, progress_callback):
            for pct in [0.2, 0.4, 0.6, 0.8]:
                progress_callback(pct * 10, 10.0)
                time.sleep(0.03)
            return [SubtitleLine(text="hello", start=0, end=50)]

        orig_sleep = __import__("asyncio").sleep

        async def fast_sleep(_delay):
            await orig_sleep(0.01)

        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch.object(service, "_run_local_asr", side_effect=fake_run_local_asr),
            patch("web.analysis.asyncio.sleep", side_effect=fast_sleep),
        ):
            events = [e async for e in service.analyze_local_file(
                file_path=file_path,
                filename="test.mp4",
                config=config,
                digest=digest,
                background_tasks=MagicMock(),
            )]

        progress_events = [e for e in events if "asr_progress" in e]
        values = [e["asr_progress"] for e in progress_events]
        for i in range(1, len(values)):
            assert values[i] >= values[i - 1]


class TestExtractTranscript:
    @staticmethod
    def _make_content(info=None, lines=None, **kw) -> ContentItem:
        kwargs = dict(
            info=info or ContentInfo(title="T", owner="O", description="D"),
            transcript=lines or [],
            transcript_source="youtube",
            platform="youtube",
            source_url="https://youtube.com/watch?v=123",
            embed_url="",
            media_url="",
        )
        kwargs.update(kw)
        return ContentItem(**kwargs)

    async def test_returns_text_without_summarize(self, service, deps, config):
        info = ContentInfo(title="Hello World", owner="auth", description="desc")
        lines = [SubtitleLine(text="hello", start=0, end=1),
                 SubtitleLine(text="world", start=1, end=2)]
        deps.resolve_content.return_value = self._make_content(info=info, lines=lines)

        events = [e async for e in service.extract_transcript(config)]

        assert events[0]["step"] == 0
        assert events[1]["step"] == 1
        # The result is flagged by `result`, not by a step number, so the step
        # sequence can grow without breaking consumers.
        text_event = next(e for e in events if e.get("result"))
        assert text_event["text"] == "hello\nworld"
        assert text_event["timestamped_text"] == "[00:00-00:01] hello\n[00:01-00:02] world"
        assert "--> " in text_event["srt"]
        assert text_event["title"] == "Hello World"
        assert events[-1]["done"] is True
        deps.summarize_with_llm.assert_not_called()
        deps.summarize_locally.assert_not_called()
        deps.save_analysis.assert_not_called()

    async def test_requires_asr_when_disabled(self, service, deps, config):
        deps.resolve_content.return_value = self._make_content(requires_asr=True)
        config.allow_asr = False

        events = [e async for e in service.extract_transcript(config)]
        assert "error" in events[-1]
        assert "ASR 已关闭" in events[-1]["error"]
        deps.save_analysis.assert_not_called()

    async def test_empty_transcript(self, service, deps, config):
        deps.resolve_content.return_value = self._make_content(requires_asr=True)
        service._run_remote_asr = MagicMock(return_value=([], None))

        events = [e async for e in service.extract_transcript(config)]
        assert "error" in events[-1]
        assert "转写结果为空" in events[-1]["error"]

    async def test_asr_fallback(self, service, deps, config):
        info = ContentInfo(title="T", owner="O", description="D")
        deps.resolve_content.return_value = self._make_content(info=info, requires_asr=True)
        service._run_remote_asr = MagicMock(
            return_value=([SubtitleLine(text="spoken", start=0, end=100)], None)
        )

        events = [e async for e in service.extract_transcript(config)]
        final_event = next(e for e in events if e.get("result"))
        assert final_event["source"] == "asr"
        assert final_event["text"] == "spoken"
        # The download stage is announced before ASR starts, so a long
        # transfer no longer looks like a stalled transcription.
        assert any(e.get("stage") == "download" for e in events)
        deps.save_analysis.assert_not_called()


class TestAnalysisDeduplication:
    async def test_analyze_url_deduplication_reuse(self, service, deps, config):
        config.url = "https://www.youtube.com/watch?v=reuse_me"
        config.force = False

        fake_record = {"id": "reused_yt_123", "title": "Cached YT"}
        fake_payload = {"video": {"id": "reused_yt_123", "title": "Cached YT"}}

        with patch("web.library.find_reusable_analysis", return_value=fake_record), \
             patch("web.library.load_analysis_detail", return_value=fake_payload):
            events = [e async for e in service.analyze_url(config)]

        assert any(e.get("reused") is True for e in events)
        assert events[-1]["done"] is True
        assert events[-1]["payload"]["video"]["id"] == "reused_yt_123"
        deps.resolve_content.assert_not_called()

    async def test_analyze_local_file_deduplication_reuse(self, service, deps, config, tmp_path):
        import hashlib
        config.force = False
        fake_file = tmp_path / "audio.mp3"
        fake_file.write_bytes(b"some-bytes")
        fake_digest = hashlib.sha256(b"some-bytes")

        fake_record = {"id": f"local_{fake_digest.hexdigest()}", "title": "Cached Local"}
        fake_payload = {"video": {"id": fake_record["id"], "title": "Cached Local"}}

        with patch("web.library.find_reusable_local_analysis", return_value=fake_record), \
             patch("web.library.load_analysis_detail", return_value=fake_payload):
            events = [
                e async for e in service.analyze_local_file(
                    file_path=fake_file,
                    filename="audio.mp3",
                    config=config,
                    digest=fake_digest,
                    background_tasks=MagicMock(),
                )
            ]

        assert any(e.get("reused") is True for e in events)
        assert events[-1]["done"] is True
        assert events[-1]["payload"]["video"]["id"] == fake_record["id"]

    async def test_analyze_url_forwards_media_url_to_archive_task(self, service, deps, config):
        config.allow_archive = True
        audio_item = ContentItem(
            platform="bilibili",
            info=ContentInfo(
                title="B站音频直链",
                content_type="audio",
                external_id="au12345",
            ),
            source_url="https://www.bilibili.com/audio/au12345",
            media_url="https://cdn.example.com/audio/au12345.m4a",
            transcript=[SubtitleLine(start=0, end=0, text="歌词正文")],
            transcript_source="lyric",
            requires_asr=False,
        )
        deps.resolve_content.return_value = audio_item
        deps.summarize_with_llm.return_value = {"summary": "ok"}
        background = MagicMock()

        with patch.object(AnalyzeRequest, "effective_api_key", return_value="key"):
            events = [e async for e in service.analyze_url(config, background)]

        assert events[-1]["done"] is True
        assert background.add_task.call_count == 1
        assert background.add_task.call_args.kwargs["media_url"] == "https://cdn.example.com/audio/au12345.m4a"

    async def test_audio_remote_asr_uses_download_audio_and_cached_audio(self, service, deps, config, tmp_path):
        audio_item = ContentItem(
            platform="rss",
            info=ContentInfo(title="Podcast Ep", content_type="audio", external_id="ep1"),
            source_url="https://example.com/ep1",
            media_url="https://cdn.example.com/ep1.mp3",
            requires_asr=True,
        )
        from web import library

        entry_id = "rss_ep1"
        service.db_path = tmp_path / "library.db"
        service.archive_dir = tmp_path / "archives"
        entry_dir = service.archive_dir / entry_id
        entry_dir.mkdir(parents=True, exist_ok=True)
        cached_audio = entry_dir / "audio.mp3"
        cached_audio.write_bytes(b"ID3test")
        library.init_db(service.db_path)
        with library._connect(service.db_path) as conn:
            conn.execute("INSERT INTO analyses (id, title) VALUES (?, ?)", (entry_id, "Podcast Ep"))
        library.update_archive(entry_id, {
            "files": [{"type": "audio", "path": f"/static/archives/{entry_id}/audio.mp3"}],
        }, service.db_path)
        with library._connect(service.db_path) as conn:
            conn.execute("INSERT INTO analyses (id, title) VALUES (?, ?)", ("rss:_EP1", "Other episode"))
        assert service._find_archived_media("rss:_EP1") is None
        assert service._find_archived_media("rss:_ep1") is None

        # force_asr=True should reuse cached audio.mp3 cleanly without invoking video downloader
        config.force_asr = True
        config.allow_archive = False
        expected_lines = [SubtitleLine(text="reused audio", start=0, end=100)]
        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch("web.analysis.download_video_and_audio") as mock_dl_both,
            patch("web.analysis.download_audio") as mock_dl_audio,
            patch("web.analysis.transcribe_local_file", return_value=expected_lines) as mock_transcribe,
        ):
            lines, dl_path = await service._transcribe_remote_content(audio_item, entry_id, config)

        assert lines == expected_lines
        assert dl_path is None
        mock_dl_both.assert_not_called()
        mock_dl_audio.assert_not_called()
        mock_transcribe.assert_called_once()
        assert mock_transcribe.call_args[0][0] == cached_audio

        # Without cached audio, should invoke download_audio instead of download_video_and_audio
        cached_audio.unlink()
        config.force_asr = False
        config.allow_archive = True
        dl_audio_file = tmp_path / "dl.mp3"
        dl_audio_file.write_bytes(b"ID3test")
        with (
            patch.object(AnalyzeRequest, "effective_api_key", return_value="key"),
            patch("web.analysis.download_video_and_audio") as mock_dl_both,
            patch("web.analysis.download_audio", return_value=dl_audio_file) as mock_dl_audio,
            patch("web.analysis.transcribe_local_file", return_value=expected_lines),
            patch("web.analysis.transcribe_audio", return_value=expected_lines),
            patch("web.analysis.tempfile.mkdtemp", return_value=str(tmp_path / "asr")),
        ):
            (tmp_path / "asr").mkdir(exist_ok=True)
            lines2, _ = await service._transcribe_remote_content(audio_item, entry_id, config)

        assert lines2 == expected_lines
        mock_dl_both.assert_not_called()
        mock_dl_audio.assert_called_once()
