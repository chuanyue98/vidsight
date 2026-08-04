from __future__ import annotations

import pytest

from core import models_store
from core.models import VideoSummaryError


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


class TestModelsDir:
    def test_defaults_to_project_models(self, monkeypatch):
        monkeypatch.delenv("VIDSIGHT_MODELS_DIR", raising=False)
        assert models_store.models_dir().name == "models"

    def test_env_override(self, monkeypatch, tmp_path):
        monkeypatch.setenv("VIDSIGHT_MODELS_DIR", str(tmp_path))
        assert models_store.models_dir() == tmp_path
        assert models_store.models_dir().is_dir()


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
