from __future__ import annotations

import builtins
import json
import threading
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, patch

import httpx
import pytest

from core import models_store
from core.asr import (
    _WHISPER_MODELS,
    _FunASRWorker,
    get_whisper_model,
    normalize_asr_api_base,
    normalize_asr_language,
    normalize_backend,
    transcribe_audio,
    transcribe_local_file,
    transcribe_video_url,
    transcribe_with_cloud_asr,
    transcribe_with_funasr,
)
from core.models import SubtitleLine, VideoSummaryError


class TestNormalizeAsrLanguage:
    def test_empty_string_returns_none(self):
        assert normalize_asr_language("") is None

    def test_whitespace_only_returns_none(self):
        assert normalize_asr_language("  ") is None

    def test_auto_returns_none(self):
        assert normalize_asr_language("auto") is None
        assert normalize_asr_language("Auto") is None
        assert normalize_asr_language("AUTO") is None

    def test_chinese_alias_returns_zh(self):
        assert normalize_asr_language("chinese") == "zh"
        assert normalize_asr_language("Chinese") == "zh"

    def test_chinese_characters_returns_zh(self):
        assert normalize_asr_language("中文") == "zh"

    def test_zh_cn_returns_zh(self):
        assert normalize_asr_language("zh-cn") == "zh"

    def test_mandarin_returns_zh(self):
        assert normalize_asr_language("mandarin") == "zh"
        assert normalize_asr_language("Mandarin") == "zh"

    def test_unknown_language_passes_through(self):
        assert normalize_asr_language("en") == "en"
        assert normalize_asr_language("ja") == "ja"
        assert normalize_asr_language("fr") == "fr"


class MockSegment:
    def __init__(self, start: float, end: float, text: str):
        self.start = start
        self.end = end
        self.text = text


class TestTranscribeAudio:
    def test_normal_transcription(self, tmp_path):
        audio_path = tmp_path / "test_audio.mp3"
        audio_path.touch()
        mock_segments = [
            MockSegment(0.0, 1.5, "Hello world"),
            MockSegment(2.0, 3.5, "This is a test"),
        ]
        mock_whisper = MagicMock()
        mock_whisper.transcribe.return_value = (mock_segments, None)

        with patch("core.asr.get_whisper_model", return_value=mock_whisper):
            result = transcribe_audio(audio_path, tmp_path, "base", "en")

        assert len(result) == 2
        assert result[0] == SubtitleLine(start=0.0, end=1.5, text="Hello world")
        assert result[1] == SubtitleLine(start=2.0, end=3.5, text="This is a test")

        transcript_file = tmp_path / "test_audio.txt"
        assert transcript_file.exists()
        assert transcript_file.read_text(encoding="utf-8") == "Hello world\nThis is a test"

    def test_empty_segments_skipped(self, tmp_path):
        audio_path = tmp_path / "silent.mp3"
        audio_path.touch()
        mock_segments = [
            MockSegment(0.0, 1.0, ""),
            MockSegment(1.0, 2.0, "  "),
        ]
        mock_whisper = MagicMock()
        mock_whisper.transcribe.return_value = (mock_segments, None)

        with patch("core.asr.get_whisper_model", return_value=mock_whisper):
            result = transcribe_audio(audio_path, tmp_path, "base", "en")

        assert result == []

        transcript_file = tmp_path / "silent.txt"
        assert transcript_file.exists()
        assert transcript_file.read_text(encoding="utf-8") == ""

    def test_passes_language_after_normalization(self, tmp_path):
        audio_path = tmp_path / "test.mp3"
        audio_path.touch()
        mock_whisper = MagicMock()
        mock_whisper.transcribe.return_value = ([], None)

        with patch("core.asr.get_whisper_model", return_value=mock_whisper):
            transcribe_audio(audio_path, tmp_path, "base", "Chinese")

        mock_whisper.transcribe.assert_called_once_with(
            str(audio_path),
            language="zh",
            condition_on_previous_text=False,
            vad_filter=True,
        )

    def test_auto_language_passes_none(self, tmp_path):
        audio_path = tmp_path / "test.mp3"
        audio_path.touch()
        mock_whisper = MagicMock()
        mock_whisper.transcribe.return_value = ([], None)

        with patch("core.asr.get_whisper_model", return_value=mock_whisper):
            transcribe_audio(audio_path, tmp_path, "base", "auto")

        mock_whisper.transcribe.assert_called_once_with(
            str(audio_path),
            language=None,
            condition_on_previous_text=False,
            vad_filter=True,
        )

    def test_progress_callback_called_with_current_and_total(self, tmp_path):
        audio_path = tmp_path / "test_audio.mp3"
        audio_path.touch()
        mock_segments = [
            MockSegment(0.0, 2.0, "Hello world"),
            MockSegment(2.0, 5.0, "This is a test"),
        ]

        mock_info = MagicMock()
        mock_info.duration = 10.0

        mock_whisper = MagicMock()
        mock_whisper.transcribe.return_value = (mock_segments, mock_info)

        progress_calls: list[tuple[float, float]] = []

        def progress_callback(current: float, total: float) -> None:
            progress_calls.append((current, total))

        with patch("core.asr.get_whisper_model", return_value=mock_whisper):
            result = transcribe_audio(audio_path, tmp_path, "base", "en", progress_callback)

        assert len(result) == 2
        assert progress_calls == [(2.0, 10.0), (5.0, 10.0)]

    def test_no_callback_backward_compatible(self, tmp_path):
        audio_path = tmp_path / "test_audio.mp3"
        audio_path.touch()
        mock_segments = [
            MockSegment(0.0, 1.5, "Hello world"),
            MockSegment(2.0, 3.5, "This is a test"),
        ]
        mock_info = MagicMock()
        mock_info.duration = 5.0
        mock_whisper = MagicMock()
        mock_whisper.transcribe.return_value = (mock_segments, mock_info)

        with patch("core.asr.get_whisper_model", return_value=mock_whisper):
            result = transcribe_audio(audio_path, tmp_path, "base", "en")

        assert len(result) == 2
        assert result[0] == SubtitleLine(start=0.0, end=1.5, text="Hello world")
        assert result[1] == SubtitleLine(start=2.0, end=3.5, text="This is a test")


@pytest.fixture(autouse=True)
def _isolate_whisper_cache():
    _WHISPER_MODELS.clear()
    yield
    _WHISPER_MODELS.clear()


class TestGetWhisperModel:
    def setup_method(self):
        _WHISPER_MODELS.clear()

    def _patch_store(self, model_id="whisper-base", path="/tmp/fake/whisper-base"):
        return (
            patch("core.asr.resolve_whisper_model_id", return_value=model_id),
            patch("core.asr._ensure_model", return_value=Path(path)),
        )

    def _store_ctx(self, model_id="whisper-base", path="/tmp/fake/whisper-base"):
        stack = ExitStack()
        for p in self._patch_store(model_id, path):
            stack.enter_context(p)
        return stack

    def test_import_error_raises_video_summary_error(self):
        original_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if name == "faster_whisper":
                raise ImportError("No module named faster_whisper")
            return original_import(name, *args, **kwargs)

        with patch.object(builtins, "__import__", mock_import):
            with pytest.raises(VideoSummaryError, match="缺少 Python 包"):
                get_whisper_model("base")

    def test_first_call_creates_model(self, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cpu")
        with self._store_ctx():
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                mock_instance = MagicMock()
                MockWhisperModel.return_value = mock_instance
                result = get_whisper_model("base")

        assert result is mock_instance
        MockWhisperModel.assert_called_once_with("/tmp/fake/whisper-base", device="cpu", compute_type="int8")

    def test_auto_device_resolves_to_cuda_when_available(self, monkeypatch):
        monkeypatch.delenv("VIDSIGHT_ASR_DEVICE", raising=False)
        monkeypatch.delenv("VIDSIGHT_ASR_COMPUTE_TYPE", raising=False)
        with self._store_ctx():
            with (
                patch("core.asr.detect_asr_hardware", return_value={
                    "cuda_available": True,
                    "cuda_devices": ["Test NVIDIA GPU"],
                    "recommended_device": "cuda",
                    "recommended_compute_type": "float16",
                }),
                patch("faster_whisper.WhisperModel") as MockWhisperModel,
            ):
                mock_instance = MagicMock()
                MockWhisperModel.return_value = mock_instance
                result = get_whisper_model("base")

        assert result is mock_instance
        MockWhisperModel.assert_called_once_with("/tmp/fake/whisper-base", device="cuda", compute_type="float16")

    def test_auto_device_resolves_to_cpu_when_no_cuda(self, monkeypatch):
        monkeypatch.delenv("VIDSIGHT_ASR_DEVICE", raising=False)
        monkeypatch.delenv("VIDSIGHT_ASR_COMPUTE_TYPE", raising=False)
        with self._store_ctx():
            with (
                patch("core.asr.detect_asr_hardware", return_value={
                    "cuda_available": False,
                    "cuda_devices": [],
                    "recommended_device": "cpu",
                    "recommended_compute_type": "int8",
                }),
                patch("faster_whisper.WhisperModel") as MockWhisperModel,
            ):
                mock_instance = MagicMock()
                MockWhisperModel.return_value = mock_instance
                result = get_whisper_model("base")

        assert result is mock_instance
        MockWhisperModel.assert_called_once_with("/tmp/fake/whisper-base", device="cpu", compute_type="int8")

    def test_auto_device_with_explicit_compute_type(self, monkeypatch):
        monkeypatch.delenv("VIDSIGHT_ASR_DEVICE", raising=False)
        monkeypatch.setenv("VIDSIGHT_ASR_COMPUTE_TYPE", "float32")
        with self._store_ctx():
            with (
                patch("core.asr.detect_asr_hardware", return_value={
                    "cuda_available": True,
                    "cuda_devices": ["Test NVIDIA GPU"],
                    "recommended_device": "cuda",
                    "recommended_compute_type": "float16",
                }),
                patch("faster_whisper.WhisperModel") as MockWhisperModel,
            ):
                mock_instance = MagicMock()
                MockWhisperModel.return_value = mock_instance
                result = get_whisper_model("base")

        assert result is mock_instance
        MockWhisperModel.assert_called_once_with("/tmp/fake/whisper-base", device="cuda", compute_type="float32")

    def test_auto_device_with_explicit_auto_compute_type(self, monkeypatch):
        monkeypatch.delenv("VIDSIGHT_ASR_DEVICE", raising=False)
        monkeypatch.setenv("VIDSIGHT_ASR_COMPUTE_TYPE", "auto")
        with self._store_ctx():
            with (
                patch("core.asr.detect_asr_hardware", return_value={
                    "cuda_available": True,
                    "cuda_devices": ["Test NVIDIA GPU"],
                    "recommended_device": "cuda",
                    "recommended_compute_type": "float16",
                }),
                patch("faster_whisper.WhisperModel") as MockWhisperModel,
            ):
                mock_instance = MagicMock()
                MockWhisperModel.return_value = mock_instance
                result = get_whisper_model("base")

        assert result is mock_instance
        MockWhisperModel.assert_called_once_with("/tmp/fake/whisper-base", device="cuda", compute_type="float16")

    def test_second_call_returns_cached(self):
        with self._store_ctx():
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                mock_instance = MagicMock()
                MockWhisperModel.return_value = mock_instance

                result1 = get_whisper_model("base")
                result2 = get_whisper_model("base")

        assert result1 is result2
        assert MockWhisperModel.call_count == 1

    def test_different_models_not_cached_together(self):
        patches1 = self._patch_store("whisper-base", "/tmp/fake/whisper-base")
        patches2 = self._patch_store("whisper-small", "/tmp/fake/whisper-small")
        with patches1[0], patches1[1]:
            with patches2[0], patches2[1]:
                with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                    mock_base = MagicMock()
                    mock_small = MagicMock()
                    MockWhisperModel.side_effect = [mock_base, mock_small]

                    r1 = get_whisper_model("base")
                    r2 = get_whisper_model("small")

        assert r1 is mock_base
        assert r2 is mock_small
        assert MockWhisperModel.call_count == 2

    def test_respects_device_env(self, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cuda")
        with self._store_ctx("whisper-large", "/tmp/fake/whisper-large"):
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                mock_instance = MagicMock()
                MockWhisperModel.return_value = mock_instance
                get_whisper_model("large")

        MockWhisperModel.assert_called_once_with("/tmp/fake/whisper-large", device="cuda", compute_type="float16")

    def test_respects_compute_type_env(self, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cpu")
        monkeypatch.setenv("VIDSIGHT_ASR_COMPUTE_TYPE", "float16")
        with self._store_ctx():
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                mock_instance = MagicMock()
                MockWhisperModel.return_value = mock_instance
                get_whisper_model("base")

        MockWhisperModel.assert_called_once_with("/tmp/fake/whisper-base", device="cpu", compute_type="float16")

    def test_cache_key_includes_device(self, monkeypatch):
        with self._store_ctx():
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                mock_cpu = MagicMock()
                mock_cuda = MagicMock()
                MockWhisperModel.side_effect = [mock_cpu, mock_cuda]

                monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cpu")
                r1 = get_whisper_model("base")
                monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cuda")
                r2 = get_whisper_model("base")

        assert r1 is mock_cpu
        assert r2 is mock_cuda
        assert MockWhisperModel.call_count == 2

    def test_ensure_runs_outside_cache_lock(self):
        real_lock = threading.Lock()
        with self._store_ctx():
            with patch("core.asr._WHISPER_MODELS_LOCK", real_lock):
                held_while_ensuring = []

                def fake_ensure(model_id, progress_cb=None):
                    held_while_ensuring.append(real_lock.locked())
                    return Path("/tmp/fake/whisper-base")

                with patch("core.asr._ensure_model", side_effect=fake_ensure):
                    with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                        MockWhisperModel.return_value = MagicMock()
                        get_whisper_model("base")

        assert held_while_ensuring == [False]

    def test_cache_lock_guards_reads_and_inserts(self):
        mock_lock = MagicMock()
        mock_lock.__enter__ = MagicMock(return_value=mock_lock)
        mock_lock.__exit__ = MagicMock(return_value=None)
        with self._store_ctx():
            with patch("core.asr._WHISPER_MODELS_LOCK", mock_lock):
                with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                    MockWhisperModel.return_value = MagicMock()
                    get_whisper_model("base")
                get_whisper_model("base")

        assert mock_lock.__enter__.call_count == 3
        assert mock_lock.__exit__.call_count == 3

    def test_lru_eviction_bounds_cache_size(self):
        store_patches = [self._patch_store(f"whisper-{m}", f"/tmp/fake/{m}") for m in ("base", "small", "medium", "base")]
        for a, b in store_patches:
            a.start()
            b.start()
        try:
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                instances = [MagicMock() for _ in range(4)]
                MockWhisperModel.side_effect = instances

                get_whisper_model("base")
                get_whisper_model("small")
                get_whisper_model("medium")  # overflows cap, evicts oldest ("base")
                get_whisper_model("base")  # evicted -> must reload
        finally:
            for a, b in store_patches:
                a.stop()
                b.stop()

        assert MockWhisperModel.call_count == 4
        assert len(_WHISPER_MODELS) <= 2

    def test_cache_hit_keeps_model_resident(self):
        store_patches = [self._patch_store(f"whisper-{m}", f"/tmp/fake/{m}") for m in ("base", "base", "small")]
        for a, b in store_patches:
            a.start()
            b.start()
        try:
            with patch("faster_whisper.WhisperModel") as MockWhisperModel:
                MockWhisperModel.return_value = MagicMock()

                get_whisper_model("base")
                get_whisper_model("base")  # hit, no new load
                get_whisper_model("small")  # second distinct model, still within cap
        finally:
            for a, b in store_patches:
                a.stop()
                b.stop()

        assert MockWhisperModel.call_count == 2
        assert len(_WHISPER_MODELS) == 2


class TestGetWhisperModelStorePath:
    def setup_method(self):
        _WHISPER_MODELS.clear()

    def test_first_call_resolves_manifest_id_and_passes_path(self, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cpu")
        fake_path = Path("/tmp/fake/whisper-base")
        with (
            patch("core.asr.resolve_whisper_model_id", return_value="whisper-base") as mock_resolve,
            patch("core.asr._ensure_model", return_value=fake_path) as mock_ensure,
            patch("faster_whisper.WhisperModel") as MockWhisperModel,
        ):
            mock_instance = MagicMock()
            MockWhisperModel.return_value = mock_instance
            result = get_whisper_model("base")

        assert result is mock_instance
        mock_resolve.assert_called_once_with("base")
        mock_ensure.assert_called_once_with("whisper-base", progress_cb=None)
        MockWhisperModel.assert_called_once_with(str(fake_path), device="cpu", compute_type="int8")

    def test_second_call_returns_cached(self):
        fake_path = Path("/tmp/fake/whisper-base")
        with (
            patch("core.asr.resolve_whisper_model_id", return_value="whisper-base"),
            patch("core.asr._ensure_model", return_value=fake_path),
            patch("faster_whisper.WhisperModel") as MockWhisperModel,
        ):
            MockWhisperModel.return_value = MagicMock()
            r1 = get_whisper_model("base")
            r2 = get_whisper_model("base")

        assert r1 is r2
        assert MockWhisperModel.call_count == 1

    def test_respects_device_env(self, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cuda")
        fake_path = Path("/tmp/fake/whisper-large")
        with (
            patch("core.asr.resolve_whisper_model_id", return_value="whisper-large"),
            patch("core.asr._ensure_model", return_value=fake_path),
            patch("faster_whisper.WhisperModel") as MockWhisperModel,
        ):
            MockWhisperModel.return_value = MagicMock()
            get_whisper_model("large")
        MockWhisperModel.assert_called_once_with(str(fake_path), device="cuda", compute_type="float16")

    def test_download_progress_forwarded_on_first_load(self):
        fake_path = Path("/tmp/fake/whisper-base")
        cb = MagicMock()
        with (
            patch("core.asr.resolve_whisper_model_id", return_value="whisper-base"),
            patch("core.asr._ensure_model", return_value=fake_path) as mock_ensure,
            patch("faster_whisper.WhisperModel") as MockWhisperModel,
        ):
            MockWhisperModel.return_value = MagicMock()
            get_whisper_model("base", progress_callback=cb)
        mock_ensure.assert_called_once_with("whisper-base", progress_cb=cb)


class TestTranscribeWithFunasrStorePath:
    def test_worker_receives_local_path(self, tmp_path):
        audio_path = tmp_path / "a.mp3"
        audio_path.touch()
        fake_worker = MagicMock()
        fake_worker.transcribe.return_value = [{"start": 0.0, "end": 1.0, "text": "你好"}]
        with (
            patch("core.asr._get_funasr_worker", return_value=fake_worker),
            patch("core.asr.resolve_funasr_model", return_value="paraformer-zh"),
            patch("core.asr.resolve_funasr_model_id", return_value="funasr-paraformer-zh") as mock_resolve,
            patch("core.asr._ensure_model", return_value=Path("/store/funasr-paraformer-zh")) as mock_ensure,
        ):
            lines = transcribe_with_funasr(audio_path, tmp_path, "zh", model="paraformer-zh")
        assert lines == [SubtitleLine(start=0.0, end=1.0, text="你好")]
        mock_resolve.assert_called_once_with("paraformer-zh")
        mock_ensure.assert_called_once_with("funasr-paraformer-zh", progress_cb=None)
        fake_worker.transcribe.assert_called_once_with(audio_path, "/store/funasr-paraformer-zh")

    def test_funasr_worker_env_sets_modelscope_cache(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        cache = models_store.funasr_cache_dir()
        with patch("core.asr.subprocess.Popen") as MockPopen:
            proc = MagicMock()
            proc.poll.return_value = None
            proc.stderr = None
            proc.stdout = None
            proc.stdin = None
            MockPopen.return_value = proc
            worker = _FunASRWorker(python="python3")
            worker._ensure_alive()
        env = MockPopen.call_args.kwargs["env"]
        assert env["MODELSCOPE_CACHE"] == str(cache)


class TestFunASRWorkerSerialization:
    def test_concurrent_transcribes_do_not_interleave_write_and_read(self):
        """The worker speaks one-request/one-response over a single pipe.
        Two concurrent transcribe() calls must be serialized: the second
        request's write must not happen before the first response's read,
        or callers read each other's responses (results get swapped)."""
        first_write = threading.Event()
        second_write = threading.Event()
        writes_seen_at_first_read: list[int] = []

        class FakeStdin:
            def __init__(self):
                self.count = 0

            def write(self, payload):
                self.count += 1
                if self.count == 1:
                    first_write.set()
                else:
                    second_write.set()

            def flush(self):
                pass

        class FakeStdout:
            def readline(self):
                # Hold the read open long enough for an unsynchronized second
                # caller to sneak its write in (0.5s). A serialized
                # implementation keeps the lock, so the second write can't
                # arrive and this just costs the timeout.
                second_write.wait(timeout=0.5)
                writes_seen_at_first_read.append(_current_write_count())
                return json.dumps([{"start": 0.0, "end": 1.0, "text": "ok"}])

        stdin_holder = FakeStdin()

        def _current_write_count() -> int:
            return stdin_holder.count

        proc = MagicMock()
        proc.poll.return_value = None
        proc.stdin = stdin_holder
        proc.stdout = FakeStdout()
        proc.kill = MagicMock()
        worker = _FunASRWorker(python="python3")
        worker._proc = proc

        errors: list[Exception] = []

        def run(path: str) -> None:
            try:
                worker.transcribe(Path(path), "paraformer-zh")
            except Exception as exc:  # pragma: no cover - only on regression
                errors.append(exc)

        t1 = threading.Thread(target=run, args=("a.mp3",))
        t1.start()
        # Wait until t1 has written its request, then start t2 while t1 is
        # still waiting between write and read.
        assert first_write.wait(timeout=5)
        t2 = threading.Thread(target=run, args=("b.mp3",))
        t2.start()
        t2.join(timeout=10)
        t1.join(timeout=10)

        assert not errors
        assert len(writes_seen_at_first_read) == 2
        # The first read must have observed exactly one write. If it saw
        # two, t2's request interleaved into t1's request/response round
        # trip — the results-swapping bug. (The second read legitimately
        # sees two writes: both requests have been written by then.)
        assert writes_seen_at_first_read[0] == 1


class TestFunASRWorkerTimeoutCleanup:
    def test_read_timeout_kills_subprocess(self, monkeypatch):
        monkeypatch.setattr("core.asr._FUNASR_READ_TIMEOUT", 0.1)

        class BlockingStdout:
            def readline(self):
                # Never produces a line: simulates a hung funasr process.
                threading.Event().wait(timeout=5)
                return ""

        proc = MagicMock()
        proc.poll.return_value = None
        proc.stdout = BlockingStdout()
        proc.kill = MagicMock()
        worker = _FunASRWorker(python="python3")
        worker._proc = proc

        with pytest.raises(VideoSummaryError, match="输出为空"):
            worker.transcribe(Path("a.mp3"), "paraformer-zh")

        proc.kill.assert_called_once()
        assert worker._proc is None

    def test_broken_pipe_kills_subprocess(self):
        class BrokenStdin:
            def write(self, payload):
                raise BrokenPipeError()

            def flush(self):
                pass

        proc = MagicMock()
        proc.poll.return_value = None
        proc.stdin = BrokenStdin()
        proc.kill = MagicMock()
        worker = _FunASRWorker(python="python3")
        worker._proc = proc

        with pytest.raises(VideoSummaryError, match="已终止"):
            worker.transcribe(Path("a.mp3"), "paraformer-zh")

        proc.kill.assert_called_once()
        assert worker._proc is None


class TestFunASRWorkerClose:
    def test_close_does_not_hang_when_transcribe_lock_is_held(self):
        """transcribe() holds the lock for the whole round trip (up to the
        read timeout). atexit's close() must not queue behind that — force
        kill the subprocess and move on, or process exit can hang for the
        length of a transcription."""
        import threading

        proc = MagicMock()
        proc.poll.return_value = None
        proc.kill = MagicMock()
        worker = _FunASRWorker(python="python3")
        worker._proc = proc

        worker._lock.acquire()  # simulate an in-flight transcribe

        done = threading.Event()

        def run_close():
            worker.close()
            done.set()

        t = threading.Thread(target=run_close)
        t.start()
        # close() waits up to 5s for the lock before force-killing, so give
        # it a comfortable margin past that before declaring it hung.
        assert done.wait(timeout=12), "close() queued behind the transcribe lock"
        proc.kill.assert_called()
        t.join(timeout=5)
        assert not t.is_alive()


class TestFunASRStderrBuffer:
    def test_stderr_lines_are_bounded(self):
        worker = _FunASRWorker(python="python3")
        drain = worker._stderr_lines
        assert hasattr(drain, "maxlen"), "stderr drain buffer must be bounded"
        for i in range(500):
            drain.append(f"line {i}\n")
        assert len(drain) == drain.maxlen


def test_transcribe_audio_forwards_progress_to_get_whisper_model(tmp_path):
    audio_path = tmp_path / "a.mp3"
    audio_path.touch()
    mock_whisper = MagicMock()
    mock_whisper.transcribe.return_value = ([], None)
    cb = MagicMock()
    with patch("core.asr.get_whisper_model", return_value=mock_whisper) as mock_get:
        transcribe_audio(audio_path, tmp_path, "base", "en", cb)
    mock_get.assert_called_once_with("base", cb)


class TestTranscribeVideoUrl:
    def test_with_work_dir(self, tmp_path):
        audio_path = tmp_path / "video.mp3"
        audio_path.touch()

        mock_segments = [
            MockSegment(0.0, 1.0, "Hello"),
            MockSegment(1.0, 2.0, "World"),
        ]
        mock_whisper = MagicMock()
        mock_whisper.transcribe.return_value = (mock_segments, None)

        with (
            patch("core.asr.download_audio", return_value=audio_path) as mock_download,
            patch("core.asr.get_whisper_model", return_value=mock_whisper),
        ):
            result = transcribe_video_url(
                url="https://example.com/video",
                work_dir=str(tmp_path),
                keep_files=False,
                model="base",
                language="en",
            )

        assert len(result) == 2
        assert result[0] == SubtitleLine(start=0.0, end=1.0, text="Hello")
        assert result[1] == SubtitleLine(start=1.0, end=2.0, text="World")
        mock_download.assert_called_once_with("https://example.com/video", tmp_path)

    def test_without_work_dir(self):
        mock_segments = [
            MockSegment(0.0, 1.0, "Hello"),
        ]
        mock_whisper = MagicMock()
        mock_whisper.transcribe.return_value = (mock_segments, None)

        def _download_side_effect(url, directory):
            audio_path = directory / "audio.mp3"
            audio_path.touch()
            return audio_path

        with (
            patch("core.asr.download_audio", side_effect=_download_side_effect),
            patch("core.asr.get_whisper_model", return_value=mock_whisper),
        ):
            result = transcribe_video_url(
                url="https://example.com/video",
                work_dir=None,
                keep_files=False,
                model="base",
                language="en",
            )

        assert len(result) == 1
        assert result[0] == SubtitleLine(start=0.0, end=1.0, text="Hello")

    def test_without_work_dir_keep_files(self):
        keep_path = Path("video-summarizer-work")
        if keep_path.exists():
            for p in keep_path.iterdir():
                p.unlink()
            keep_path.rmdir()

        mock_segments = [
            MockSegment(0.0, 1.0, "Hello"),
        ]
        mock_whisper = MagicMock()
        mock_whisper.transcribe.return_value = (mock_segments, None)

        temp_files = [Path("/tmp/tempdir/audio.mp3"), Path("/tmp/tempdir/audio.txt")]
        for p in temp_files:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.touch()

        mock_audio = MagicMock(spec=Path)
        mock_audio.__str__ = lambda s: "/tmp/tempdir/audio.mp3"  # type: ignore[assignment]
        type(mock_audio).stem = PropertyMock(return_value="audio")

        with (
            patch("core.asr.download_audio", return_value=mock_audio),
            patch("core.asr.get_whisper_model", return_value=mock_whisper),
            patch("core.asr.tempfile.TemporaryDirectory") as mock_tempdir,
            patch("core.asr.Path.iterdir", return_value=iter(temp_files)),
            patch("core.asr.shutil.copy2") as mock_copy,
        ):
            mock_tempdir.return_value.__enter__.return_value = "/tmp/tempdir"
            result = transcribe_video_url(
                url="https://example.com/video",
                work_dir=None,
                keep_files=True,
                model="base",
                language="en",
            )

        assert len(result) == 1
        mock_copy.assert_any_call(temp_files[0], keep_path / temp_files[0].name)
        mock_copy.assert_any_call(temp_files[1], keep_path / temp_files[1].name)

        for p in temp_files:
            p.unlink()
        temp_files[0].parent.rmdir()
        if keep_path.exists():
            for p in keep_path.iterdir():
                p.unlink()
            keep_path.rmdir()

    def test_empty_transcript_raises_error(self, tmp_path):
        audio_path = tmp_path / "video.mp3"
        audio_path.touch()

        mock_whisper = MagicMock()
        mock_whisper.transcribe.return_value = ([], None)

        with (
            patch("core.asr.download_audio", return_value=audio_path),
            patch("core.asr.get_whisper_model", return_value=mock_whisper),
        ):
            with pytest.raises(VideoSummaryError, match="转写结果为空。"):
                transcribe_video_url(
                    url="https://example.com/video",
                    work_dir=str(tmp_path),
                    keep_files=False,
                    model="base",
                    language="en",
                )


class TestTranscribeLocalFile:
    def test_file_not_found_raises_error(self):
        missing = Path("/nonexistent/file.mp3")
        with pytest.raises(VideoSummaryError, match="文件不存在或不是有效文件"):
            transcribe_local_file(missing, Path("/tmp"), "base", "en")

    def test_existing_file_calls_transcribe_audio(self, tmp_path):
        audio_path = tmp_path / "local.mp3"
        audio_path.touch()
        mock_segments = [MockSegment(0.0, 1.0, "Hello")]
        mock_whisper = MagicMock()
        mock_whisper.transcribe.return_value = (mock_segments, None)

        with patch("core.asr.get_whisper_model", return_value=mock_whisper):
            result = transcribe_local_file(audio_path, tmp_path, "tiny", "zh")

        assert len(result) == 1
        assert result[0] == SubtitleLine(start=0.0, end=1.0, text="Hello")


class TestDetectAsrHardware:
    def test_detect_asr_hardware_returns_dict(self):
        from core.asr import detect_asr_hardware
        res = detect_asr_hardware()
        assert isinstance(res, dict)
        assert "cuda_available" in res
        assert "cuda_devices" in res
        assert "recommended_device" in res
        assert "recommended_compute_type" in res

    def test_get_whisper_model_honors_env_device(self, monkeypatch):
        from unittest.mock import MagicMock
        monkeypatch.setenv("VIDSIGHT_ASR_DEVICE", "cpu")
        monkeypatch.setenv("VIDSIGHT_ASR_COMPUTE_TYPE", "int8")

        mock_whisper_cls = MagicMock()
        monkeypatch.setattr("core.asr._ensure_model", lambda model_id, progress_cb=None: Path("/fake/model"))
        with patch.dict("sys.modules", {"faster_whisper": MagicMock(WhisperModel=mock_whisper_cls)}):
            from core.asr import _WHISPER_MODELS, get_whisper_model
            _WHISPER_MODELS.clear()
            get_whisper_model("tiny")
            assert mock_whisper_cls.called
            _, kwargs = mock_whisper_cls.call_args
            assert kwargs["device"] == "cpu"
            assert kwargs["compute_type"] == "int8"



class TestNormalizeBackendCloud:
    def test_cloud_aliases_normalize_to_cloud(self):
        assert normalize_backend("cloud") == "cloud"
        assert normalize_backend("openai") == "cloud"
        assert normalize_backend("OpenAI") == "cloud"
        assert normalize_backend("openai-asr") == "cloud"


class TestNormalizeAsrApiBase:
    def test_appends_v1_when_no_path(self):
        assert normalize_asr_api_base("https://api.openai.com") == "https://api.openai.com/v1"
        assert normalize_asr_api_base("https://api.openai.com/") == "https://api.openai.com/v1"

    def test_leaves_v1_suffix_unchanged(self):
        assert normalize_asr_api_base("https://api.openai.com/v1") == "https://api.openai.com/v1"

    def test_preserves_custom_path(self):
        assert normalize_asr_api_base("https://api.example.com/v2") == "https://api.example.com/v2"
        assert (
            normalize_asr_api_base("http://localhost:8080/custom/path")
            == "http://localhost:8080/custom/path"
        )

    def test_rejects_file_scheme(self):
        with pytest.raises(VideoSummaryError, match="不支持的 ASR 接口地址协议"):
            normalize_asr_api_base("file:///etc/passwd")

    def test_rejects_ftp_scheme(self):
        with pytest.raises(VideoSummaryError, match="不支持的 ASR 接口地址协议"):
            normalize_asr_api_base("ftp://example.com/asr")

    def test_rejects_empty_scheme(self):
        with pytest.raises(VideoSummaryError, match="不支持的 ASR 接口地址协议"):
            normalize_asr_api_base("not-a-url")


def _mock_httpx_client(response):
    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.post.return_value = response
    return mock_client


class TestTranscribeWithCloudAsr:
    def test_missing_api_base_raises(self, tmp_path):
        audio_path = tmp_path / "a.mp3"
        audio_path.touch()
        with pytest.raises(VideoSummaryError, match="未配置云端 ASR 接口地址"):
            transcribe_with_cloud_asr(audio_path, tmp_path, "zh", api_base="")

    def test_happy_path_parses_segments(self, tmp_path):
        audio_path = tmp_path / "a.mp3"
        audio_path.write_bytes(b"fake-audio")

        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "segments": [
                {"start": 0.0, "end": 1.5, "text": "Hello"},
                {"start": 1.5, "end": 3.0, "text": " world "},
            ]
        }

        with patch("core.asr.httpx.Client", return_value=_mock_httpx_client(mock_response)):
            result = transcribe_with_cloud_asr(
                audio_path,
                tmp_path,
                "Chinese",
                model="whisper-1",
                api_base="https://api.openai.com/v1",
                api_key="sk-test",
            )

        assert result == [
            SubtitleLine(start=0.0, end=1.5, text="Hello"),
            SubtitleLine(start=1.5, end=3.0, text="world"),
        ]
        transcript_path = tmp_path / f"{audio_path.stem}.txt"
        assert transcript_path.read_text(encoding="utf-8") == "Hello\nworld"

    def test_falls_back_to_plain_text_when_no_segments(self, tmp_path):
        audio_path = tmp_path / "a.mp3"
        audio_path.write_bytes(b"fake-audio")
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {"text": "plain transcript", "duration": 5.0}

        with patch("core.asr.httpx.Client", return_value=_mock_httpx_client(mock_response)):
            result = transcribe_with_cloud_asr(
                audio_path, tmp_path, "en", api_base="https://api.openai.com/v1"
            )

        assert result == [SubtitleLine(start=0.0, end=5.0, text="plain transcript")]

    def test_progress_callback_reports_completion(self, tmp_path):
        audio_path = tmp_path / "a.mp3"
        audio_path.write_bytes(b"fake-audio")
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {"segments": [{"start": 0.0, "end": 4.0, "text": "hi"}]}

        calls = []
        with patch("core.asr.httpx.Client", return_value=_mock_httpx_client(mock_response)):
            transcribe_with_cloud_asr(
                audio_path,
                tmp_path,
                "en",
                progress_callback=lambda current, total: calls.append((current, total)),
                api_base="https://api.openai.com/v1",
            )
        assert calls == [(4.0, 4.0)]

    def test_connection_error_raises_video_summary_error(self, tmp_path):
        audio_path = tmp_path / "a.mp3"
        audio_path.write_bytes(b"fake-audio")
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.post.side_effect = httpx.ConnectError("boom")

        with patch("core.asr.httpx.Client", return_value=mock_client):
            with pytest.raises(VideoSummaryError, match="云端 ASR 请求失败"):
                transcribe_with_cloud_asr(
                    audio_path, tmp_path, "en", api_base="https://api.openai.com/v1"
                )

    def test_http_status_error_raises_video_summary_error(self, tmp_path):
        audio_path = tmp_path / "a.mp3"
        audio_path.write_bytes(b"fake-audio")
        mock_response = MagicMock()
        mock_response.text = "invalid api key"
        mock_response.status_code = 401
        mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
            "401", request=MagicMock(), response=mock_response
        )

        with patch("core.asr.httpx.Client", return_value=_mock_httpx_client(mock_response)):
            with pytest.raises(VideoSummaryError, match="HTTP 401"):
                transcribe_with_cloud_asr(
                    audio_path, tmp_path, "en", api_base="https://api.openai.com/v1"
                )

    def test_non_dict_payload_raises_video_summary_error(self, tmp_path):
        audio_path = tmp_path / "a.mp3"
        audio_path.write_bytes(b"fake-audio")
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = ["not", "a", "dict"]

        with patch("core.asr.httpx.Client", return_value=_mock_httpx_client(mock_response)):
            with pytest.raises(VideoSummaryError, match="无效的 JSON 格式"):
                transcribe_with_cloud_asr(
                    audio_path, tmp_path, "en", api_base="https://api.openai.com/v1"
                )

    def test_non_list_segments_falls_back_to_plain_text(self, tmp_path):
        audio_path = tmp_path / "a.mp3"
        audio_path.write_bytes(b"fake-audio")
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "segments": {"not": "a list"},
            "text": "fallback transcript",
            "duration": 2.0,
        }

        with patch("core.asr.httpx.Client", return_value=_mock_httpx_client(mock_response)):
            result = transcribe_with_cloud_asr(
                audio_path, tmp_path, "en", api_base="https://api.openai.com/v1"
            )

        assert result == [SubtitleLine(start=0.0, end=2.0, text="fallback transcript")]


class TestTranscribeAudioDispatchesToCloud:
    def test_cloud_backend_calls_transcribe_with_cloud_asr(self, tmp_path):
        audio_path = tmp_path / "a.mp3"
        audio_path.touch()
        with patch("core.asr.transcribe_with_cloud_asr", return_value=[]) as mock_cloud:
            transcribe_audio(
                audio_path,
                tmp_path,
                "whisper-1",
                "en",
                backend="cloud",
                api_base="https://api.openai.com/v1",
                api_key="sk-x",
            )
        mock_cloud.assert_called_once_with(
            audio_path, tmp_path, "en", None, "whisper-1", "https://api.openai.com/v1", "sk-x"
        )
