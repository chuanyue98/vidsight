from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from core import models_store
from core.models import VideoSummaryError


@pytest.fixture(autouse=True)
def _isolate_hf_cache(tmp_path, monkeypatch):
    # Never read the developer's real ~/.cache/huggingface/hub during tests.
    # Adoption tests override this with their own cache root.
    monkeypatch.setattr(models_store, "_hf_cache_root", lambda: tmp_path / "hfhub-empty")


class TestManifest:
    def test_manifest_covers_expected_ids(self):
        manifest = models_store.load_manifest()
        assert set(models_store.MANIFEST_IDS) <= set(manifest)
        assert len(manifest) >= 8

    def test_manifest_entries_are_well_formed(self):
        manifest = models_store.load_manifest()
        for spec in manifest.values():
            assert spec.backend in ("faster-whisper", "funasr")
            assert spec.source
            assert spec.revision
            assert spec.size_bytes > 0

    def test_whisper_sources_match_faster_whisper_mapping(self):
        manifest = models_store.load_manifest()
        assert manifest["whisper-tiny"].source == "Systran/faster-whisper-tiny"
        assert manifest["whisper-base"].source == "Systran/faster-whisper-base"
        assert manifest["whisper-large"].source == "Systran/faster-whisper-large-v3"
        assert manifest["whisper-large-v3-turbo"].source == "mobiuslabsgmbh/faster-whisper-large-v3-turbo"

    def test_manifest_ids_match_spec_model_ids(self):
        manifest = models_store.load_manifest()
        for model_id, spec in manifest.items():
            assert spec.model_id == model_id


    @pytest.mark.parametrize("contents", [b'[]', b'\xff', b'{"model":{"backend":"funasr","source":null,"revision":"v1","size_bytes":true}}'])
    def test_malformed_manifest_is_reported_as_a_model_error(self, tmp_path, monkeypatch, contents):
        path = tmp_path / "manifest.json"
        path.write_bytes(contents)
        monkeypatch.setattr(models_store, "manifest_path", lambda: path)
        with pytest.raises(VideoSummaryError, match="模型清单"):
            models_store.load_manifest()


class TestModelsDir:
    def test_defaults_to_project_models(self, monkeypatch):
        monkeypatch.delenv("VIDSIGHT_MODELS_DIR", raising=False)
        assert models_store.models_dir().name == "models"

    def test_env_override(self, monkeypatch, tmp_path):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        assert models_store.models_dir() == tmp_path
        assert models_store.models_dir().is_dir()

    def test_manifest_path_ignores_env(self, monkeypatch, tmp_path):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        assert models_store.manifest_path() == Path(__file__).resolve().parents[1] / "models" / "manifest.json"


class TestResolveModelId:
    def test_whisper_bare_id(self):
        assert models_store.resolve_whisper_model_id("base") == "whisper-base"
        assert models_store.resolve_whisper_model_id("large-v3-turbo") == "whisper-large-v3-turbo"
        assert models_store.resolve_whisper_model_id("large") == "whisper-large"

    def test_whisper_repo_id(self):
        assert models_store.resolve_whisper_model_id("Systran/faster-whisper-small") == "whisper-small"
        assert models_store.resolve_whisper_model_id("mobiuslabsgmbh/faster-whisper-large-v3-turbo") == "whisper-large-v3-turbo"

    def test_unknown_whisper_id_raises(self):
        with pytest.raises(VideoSummaryError, match="未知的 ASR 模型"):
            models_store.resolve_whisper_model_id("Systran/some-unknown-model")

    def test_unknown_whisper_id_lists_available(self):
        with pytest.raises(VideoSummaryError, match="whisper-base"):
            models_store.resolve_whisper_model_id("nope")

    def test_funasr_id(self):
        assert models_store.resolve_funasr_model_id("paraformer-zh") == "funasr-paraformer-zh"
        assert models_store.resolve_funasr_model_id("iic/SenseVoiceSmall") == "funasr-sensevoice-small"

    def test_unknown_funasr_id_raises(self):
        with pytest.raises(VideoSummaryError, match="未知的 ASR 模型"):
            models_store.resolve_funasr_model_id("iic/no-such-model")


class TestStatus:
    def test_not_installed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        rows = models_store.list_installed()
        by_id = {r["id"]: r for r in rows}
        assert by_id["whisper-base"]["status"] == "not_installed"
        assert by_id["whisper-base"]["installed_bytes"] == 0

    def test_installed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * spec.size_bytes)
        models_store._write_marker("whisper-tiny", spec.revision)
        row = next(r for r in models_store.list_installed() if r["id"] == "whisper-tiny")
        assert row["status"] == "installed"
        assert row["installed_bytes"] == spec.size_bytes

    def test_corrupt_when_size_mismatch(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * (spec.size_bytes // 10))
        models_store._write_marker("whisper-tiny", spec.revision)
        row = next(r for r in models_store.list_installed() if r["id"] == "whisper-tiny")
        assert row["status"] == "corrupt"

    def test_version_mismatch(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * 1024)
        models_store._write_marker("whisper-tiny", "deadbeef")
        row = next(r for r in models_store.list_installed() if r["id"] == "whisper-tiny")
        assert row["status"] == "version_mismatch"

    def test_missing_marker_is_corrupt(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * 1024)
        row = next(r for r in models_store.list_installed() if r["id"] == "whisper-tiny")
        assert row["status"] == "corrupt"

    def test_disk_usage_includes_funasr_cache(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        cache = models_store.funasr_cache_dir()
        (cache / "vad").write_bytes(b"y" * 1024)
        assert models_store.disk_usage() == 1024

    def test_verify_reports_uninstalled(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        reports = models_store.verify()
        assert any(r["id"] == "whisper-tiny" and r["status"] == "not_installed" for r in reports)

    def test_verify_single_unknown_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        with pytest.raises(VideoSummaryError, match="未知的 ASR 模型"):
            models_store.verify("nope")

class TestEnsureInstallRemove:
    def test_ensure_returns_existing_when_installed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * spec.size_bytes)
        models_store._write_marker("whisper-tiny", spec.revision)
        with patch("huggingface_hub.snapshot_download") as mock_dl:
            path = models_store.ensure("whisper-tiny")
        assert path == dest
        mock_dl.assert_not_called()

    def test_ensure_downloads_missing(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")

        def fake_hf(**kwargs):
            Path(kwargs["local_dir"]).mkdir(parents=True, exist_ok=True)
            (Path(kwargs["local_dir"]) / "model.bin").write_bytes(b"x" * spec.size_bytes)

        with patch("huggingface_hub.snapshot_download", side_effect=fake_hf) as mock_dl:
            path = models_store.ensure("whisper-tiny")
        assert path.is_dir()
        mock_dl.assert_called_once()
        assert models_store._read_marker("whisper-tiny") == spec.revision

    def test_ensure_failure_raises_actionable_error(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        with patch("huggingface_hub.snapshot_download", side_effect=OSError("offline")):
            with pytest.raises(VideoSummaryError, match="whisper-tiny"):
                models_store.ensure("whisper-tiny")

    def test_ensure_unknown_id_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        with pytest.raises(VideoSummaryError, match="未知的 ASR 模型"):
            models_store.ensure("nope")

    def test_install_registers_error_state(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        with patch("huggingface_hub.snapshot_download", side_effect=OSError("offline")):
            with pytest.raises(VideoSummaryError):
                models_store.install("whisper-tiny")
        row = next(r for r in models_store.list_installed() if r["id"] == "whisper-tiny")
        assert row["status"] == "error"
        assert "whisper-tiny" in (row["error"] or "")

    def test_install_progress_cb_reports(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        calls = []
        started = threading.Event()
        release = threading.Event()
        outcome = {}

        def fake_hf(**kwargs):
            Path(kwargs["local_dir"]).mkdir(parents=True, exist_ok=True)
            (Path(kwargs["local_dir"]) / "model.bin").write_bytes(b"x" * spec.size_bytes)
            started.set()
            assert release.wait(5)  # keep the download alive so the watcher ticks

        def worker():
            try:
                models_store.install("whisper-tiny", progress_cb=lambda d, t: calls.append((d, t)))
                outcome["ok"] = True
            except Exception as exc:  # pragma: no cover - failure path surfaced below
                outcome["err"] = exc

        with patch("huggingface_hub.snapshot_download", side_effect=fake_hf):
            t = threading.Thread(target=worker)
            t.start()
            assert started.wait(2)
            release.set()
            t.join(timeout=5)
        assert outcome.get("ok") is True
        assert calls  # the watcher ticked at least once

    def test_successful_ensure_clears_stale_error(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        with patch("huggingface_hub.snapshot_download", side_effect=OSError("offline")):
            with pytest.raises(VideoSummaryError):
                models_store.install("whisper-tiny")
        row = next(r for r in models_store.list_installed() if r["id"] == "whisper-tiny")
        assert row["status"] == "error"

        def fake_hf(**kwargs):
            Path(kwargs["local_dir"]).mkdir(parents=True, exist_ok=True)
            (Path(kwargs["local_dir"]) / "model.bin").write_bytes(b"x" * spec.size_bytes)

        with patch("huggingface_hub.snapshot_download", side_effect=fake_hf):
            models_store.ensure("whisper-tiny")
        row = next(r for r in models_store.list_installed() if r["id"] == "whisper-tiny")
        assert row["status"] == "installed"
        assert row["error"] is None

    def test_funasr_download_uses_modelscope(self, tmp_path, monkeypatch):
        pytest.importorskip("modelscope")
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("funasr-sensevoice-small")

        def fake_ms(**kwargs):
            Path(kwargs["local_dir"]).mkdir(parents=True, exist_ok=True)
            (Path(kwargs["local_dir"]) / "model.pt").write_bytes(b"x" * spec.size_bytes)

        with patch("modelscope.hub.snapshot_download.snapshot_download", side_effect=fake_ms) as mock_ms:
            path = models_store.ensure("funasr-sensevoice-small")
        assert path.is_dir()
        mock_ms.assert_called_once()
        assert models_store._read_marker("funasr-sensevoice-small") == "master"

    def test_remove_deletes_dir(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * 1024)
        models_store.remove("whisper-tiny")
        assert not dest.exists()

    def test_remove_unknown_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        with pytest.raises(VideoSummaryError, match="未知的 ASR 模型"):
            models_store.remove("nope")


class TestAdoption:
    def test_adopts_from_hf_cache_when_revision_matches(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        cache_root = tmp_path / "hfhub"
        snapshot = cache_root / f"models--{spec.source.replace('/', '--')}" / "snapshots" / spec.revision
        snapshot.mkdir(parents=True)
        (snapshot / "model.bin").write_bytes(b"x" * spec.size_bytes)
        monkeypatch.setattr(models_store, "_hf_cache_root", lambda: cache_root)
        with patch("huggingface_hub.snapshot_download") as mock_dl:
            path = models_store.ensure("whisper-tiny")
        mock_dl.assert_not_called()
        assert (path / "model.bin").is_file()
        assert models_store._read_marker("whisper-tiny") == spec.revision

    def test_downloads_when_cache_revision_differs(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")
        cache_root = tmp_path / "hfhub"
        snapshot = cache_root / f"models--{spec.source.replace('/', '--')}" / "snapshots" / "stale"
        snapshot.mkdir(parents=True)
        (snapshot / "model.bin").write_bytes(b"x" * spec.size_bytes)
        monkeypatch.setattr(models_store, "_hf_cache_root", lambda: cache_root)

        def fake_hf(**kwargs):
            Path(kwargs["local_dir"]).mkdir(parents=True, exist_ok=True)
            (Path(kwargs["local_dir"]) / "model.bin").write_bytes(b"x" * spec.size_bytes)

        with patch("huggingface_hub.snapshot_download", side_effect=fake_hf) as mock_dl:
            models_store.ensure("whisper-tiny")
        mock_dl.assert_called_once()


class TestLocking:
    def test_model_file_lock_blocks_second_holder(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        entered = threading.Event()

        def worker():
            with models_store._model_file_lock("whisper-tiny"):
                entered.set()

        with models_store._model_file_lock("whisper-tiny"):
            t = threading.Thread(target=worker)
            t.start()
            assert entered.wait(1.0) is False  # blocked while main holds the lock
        t.join(timeout=2)
        assert entered.is_set()

    def test_remove_fails_fast_when_install_lock_held(self, tmp_path, monkeypatch):
        """A hung download holds the install flock indefinitely; remove()
        used to block on it forever (occupying an executor thread). The new
        contract: fail fast with an actionable error instead of blocking."""
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * 1024)

        with models_store._model_file_lock("whisper-tiny"):
            with pytest.raises(VideoSummaryError, match="正在"):
                models_store.remove("whisper-tiny")

        # After the install lock is released, remove works normally.
        models_store.remove("whisper-tiny")
        assert not dest.exists()

    def test_remove_fails_fast_when_in_process_install_running(self, tmp_path, monkeypatch):
        """The in-process per-model lock must also fail fast, not block."""
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * 1024)

        with models_store._model_lock("whisper-tiny"):
            with pytest.raises(VideoSummaryError, match="正在"):
                models_store.remove("whisper-tiny")

    def test_install_does_not_clear_or_update_a_replacement_entry(self, monkeypatch):
        model_id = "whisper-tiny"
        replacement = {"state": models_store.STATUS_INSTALLING, "progress": 0.7, "error": None}
        with patch.dict(models_store._INSTALLS, {}, clear=True):
            def complete_old_install(spec, callback):
                with models_store._INSTALLS_LOCK:
                    models_store._INSTALLS[model_id] = replacement
                callback(1, 2)
                return Path(spec.model_id)

            monkeypatch.setattr(models_store, "_ensure_installed", complete_old_install)
            models_store.install(model_id)
            assert models_store._INSTALLS[model_id] is replacement
            assert replacement["progress"] == 0.7

    def test_install_dedups_while_already_installing(self, tmp_path, monkeypatch):
        """A repeated install while one is already in flight must not pretend
        success (the model isn't downloaded yet — CLI would print 完成 and a
        following ASR run would re-queue). It must fail fast with an
        actionable message instead of queueing another (flock-blocking)
        background thread behind the running download."""
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        with models_store._INSTALLS_LOCK:
            models_store._INSTALLS["whisper-tiny"] = {
                "state": models_store.STATUS_INSTALLING, "progress": 0.4, "error": None,
            }
        try:
            with patch("huggingface_hub.snapshot_download") as mock_dl:
                with pytest.raises(VideoSummaryError, match="正在安装"):
                    models_store.install("whisper-tiny")
            mock_dl.assert_not_called()
        finally:
            with models_store._INSTALLS_LOCK:
                models_store._INSTALLS.pop("whisper-tiny", None)


class TestStoreOverview:
    def test_returns_rows_and_total_in_one_call(self, tmp_path, monkeypatch):
        """The /api/models route used to walk every model dir twice (once
        via list_installed, once via disk_usage). store_overview() computes
        both from a single set of per-model scans."""
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        dest = tmp_path / "whisper-tiny"
        dest.mkdir()
        (dest / "model.bin").write_bytes(b"x" * 2048)
        marker = dest / models_store._MARKER_FILENAME
        spec = models_store.get_spec("whisper-tiny")
        marker.write_text(f'{{"revision": "{spec.revision}"}}', encoding="utf-8")

        with patch.object(models_store, "_dir_size", wraps=models_store._dir_size) as spy:
            overview = models_store.store_overview()

        row = next(r for r in overview["models"] if r["id"] == "whisper-tiny")
        assert row["installed_bytes"] == 2048
        assert overview["total_bytes"] >= 2048
        # One scan per existing model dir + one for the funasr cache — not
        # a second full-tree walk of models_dir.
        assert spy.call_count <= len(overview["models"]) + 1

    def test_install_of_one_model_not_blocked_by_anothers_lock(self, tmp_path, monkeypatch):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        spec = models_store.get_spec("whisper-tiny")

        def fake_hf(**kwargs):
            Path(kwargs["local_dir"]).mkdir(parents=True, exist_ok=True)
            (Path(kwargs["local_dir"]) / "model.bin").write_bytes(b"x" * spec.size_bytes)

        with models_store._model_file_lock("whisper-base"):
            with patch("huggingface_hub.snapshot_download", side_effect=fake_hf):
                path = models_store.ensure("whisper-tiny")
        assert (path / "model.bin").is_file()


def test_core_reexports_models_store_api():
    from core import ensure, install, list_installed, models_store, remove, verify
    assert install is models_store.install
    assert ensure is models_store.ensure
    assert remove is models_store.remove
    assert list_installed is models_store.list_installed
    assert verify is models_store.verify
