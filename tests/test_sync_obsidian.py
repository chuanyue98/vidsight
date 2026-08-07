from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from web.sync.obsidian import sync_to_obsidian

# The /mnt (WSL mount) path rules and drive-letter conversion only make sense
# on POSIX-like platforms: Windows pathlib is drive-rooted and never treats
# /mnt as a mount root, so these tests encode semantics that don't exist there.
# They still run on Linux (CI) and other POSIX systems.
_skipif_windows = pytest.mark.skipif(
    sys.platform == "win32",
    reason="WSL /mnt 路径语义在 Windows 上不成立",
)


SAMPLE_DATA = {
    "video": {"title": "My Test Video"},
    "summary": {"overview": "Great overview."},
}


class TestSyncToObsidian:
    def test_empty_vault_path_raises(self):
        with pytest.raises(ValueError, match="Obsidian vault path missing"):
            sync_to_obsidian({}, "")

    def test_whitespace_path_raises(self):
        with pytest.raises(ValueError, match="Obsidian vault path missing"):
            sync_to_obsidian({}, "   ")

    def test_successful_sync(self, monkeypatch, tmp_path):
        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        with patch("core.export.to_markdown", return_value="# Markdown content"):
            result = sync_to_obsidian(SAMPLE_DATA, str(vault_dir))

        expected = vault_dir / "My Test Video.md"
        assert result == str(expected)
        assert expected.read_text(encoding="utf-8") == "# Markdown content"

    def test_directory_created_if_not_exists(self, monkeypatch, tmp_path):
        vault_dir = tmp_path / "new_vault"
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        with patch("core.export.to_markdown", return_value="# Content"):
            result = sync_to_obsidian(SAMPLE_DATA, str(vault_dir))

        assert vault_dir.exists()
        assert (vault_dir / "My Test Video.md").exists()
        assert result == str(vault_dir / "My Test Video.md")

    def test_mkdir_failure_raises(self, monkeypatch, tmp_path):
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        vault_dir = tmp_path / "unwritable"

        with patch("core.export.to_markdown", return_value="# C"), patch(
            "pathlib.Path.mkdir", side_effect=OSError("Permission denied")
        ):
            with pytest.raises(Exception, match="Unable to create Obsidian vault path"):
                sync_to_obsidian(SAMPLE_DATA, str(vault_dir))

    def test_file_already_exists_appends_timestamp(self, monkeypatch, tmp_path):
        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        existing = vault_dir / "My Test Video.md"
        existing.write_text("old", encoding="utf-8")

        with patch("core.export.to_markdown", return_value="# New content"):
            result = sync_to_obsidian(SAMPLE_DATA, str(vault_dir))

        assert result != str(existing)
        assert "My Test Video_" in result
        assert result.endswith(".md")
        assert vault_dir / "My Test Video.md"  # original still exists
        new_path = Path(result)
        assert new_path.read_text(encoding="utf-8") == "# New content"

    def test_empty_title_after_sanitize_uses_summary(self, monkeypatch, tmp_path):
        data = {"video": {"title": "   "}, "summary": {"overview": "O"}}
        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        with patch("core.export.to_markdown", return_value="# C"):
            result = sync_to_obsidian(data, str(vault_dir))

        assert result.endswith("summary.md")

    def test_sensitive_dir_raises(self, monkeypatch, tmp_path):
        vault_dir = tmp_path / ".ssh" / "notes"
        vault_dir.mkdir(parents=True)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        with pytest.raises(ValueError, match="敏感配置目录"):
            sync_to_obsidian(SAMPLE_DATA, str(vault_dir))

    def test_path_not_in_home_or_mnt_raises(self, monkeypatch, tmp_path):
        vault_dir = tmp_path / "outside"
        vault_dir.mkdir()
        monkeypatch.setattr(Path, "home", lambda: Path("/nonexistent/home"))

        with pytest.raises(ValueError, match="Obsidian 仓库路径必须位于"):
            sync_to_obsidian(SAMPLE_DATA, str(vault_dir))

    @_skipif_windows
    def test_wsl_drive_letter_conversion(self, monkeypatch, tmp_path):
        monkeypatch.setattr("sys.platform", "linux")
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        test_dir = f"/mnt/c/vidsight_test_{__import__('uuid').uuid4().hex[:8]}"
        mnt_path = Path(test_dir)
        try:
            mnt_path.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            pytest.skip("Cannot create /mnt/c/ directory (not running with sufficient privileges)")

        try:
            with patch("core.export.to_markdown", return_value="# Content"):
                result = sync_to_obsidian(SAMPLE_DATA, "C:\\" + test_dir.split("/")[-1])
            assert test_dir in result
        finally:
            import shutil
            shutil.rmtree(mnt_path, ignore_errors=True)

    def test_no_video_title_falls_back(self, monkeypatch, tmp_path):
        data = {"video": {}, "summary": {"overview": "O"}}
        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        with patch("core.export.to_markdown", return_value="# C"):
            result = sync_to_obsidian(data, str(vault_dir))

        assert result.endswith("Video Summary.md")

    @_skipif_windows
    def test_path_under_mnt_is_safe(self, monkeypatch, tmp_path):
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        test_dir = f"/mnt/vidsight_test_{__import__('uuid').uuid4().hex[:8]}"
        mnt_path = Path(test_dir)
        try:
            mnt_path.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            pytest.skip("Cannot create /mnt/ directory")

        try:
            with patch("core.export.to_markdown", return_value="# C"):
                result = sync_to_obsidian(SAMPLE_DATA, test_dir)
            assert result.startswith(test_dir)
        finally:
            import shutil
            shutil.rmtree(mnt_path, ignore_errors=True)

    @_skipif_windows
    def test_mnt_root_raises(self, monkeypatch):
        monkeypatch.setattr("sys.platform", "linux")
        monkeypatch.setattr(Path, "home", lambda: Path("/nonexistent"))

        with pytest.raises(ValueError, match="不允许直接写入挂载根目录"):
            sync_to_obsidian(SAMPLE_DATA, "/mnt")

    @_skipif_windows
    def test_mnt_drive_root_raises(self, monkeypatch):
        monkeypatch.setattr("sys.platform", "linux")
        monkeypatch.setattr(Path, "home", lambda: Path("/nonexistent"))

        with pytest.raises(ValueError, match="不允许直接写入挂载根目录"):
            sync_to_obsidian(SAMPLE_DATA, "C:\\")
