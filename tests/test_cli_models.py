from unittest.mock import patch

import pytest

from cli.models import main
from core.models import VideoSummaryError


class TestCliModels:
    def test_help(self, capsys):
        assert main(["--help"]) == 0
        assert "models" in capsys.readouterr().out

    def test_unknown_subcommand_returns_2(self, capsys):
        assert main(["bogus"]) == 2
        assert "未知子命令" in capsys.readouterr().err

    def test_list_prints_rows_and_status(self, capsys):
        rows = [
            {
                "id": "whisper-base", "backend": "faster-whisper", "source": "s", "revision": "r",
                "expected_bytes": 100, "installed_bytes": 100,
                "status": "installed", "progress": None, "error": None,
            },
        ]
        with patch("core.models_store.list_installed", return_value=rows) as mock_list:
            assert main(["list"]) == 0
        mock_list.assert_called_once()
        out = capsys.readouterr().out
        assert "whisper-base" in out
        assert "已安装" in out

    @pytest.mark.parametrize(("option", "exit_code"), [("--help", 0), ("--typo", 2)])
    def test_list_handles_options_before_reading_store(self, option, exit_code):
        with patch("core.models_store.list_installed") as list_installed:
            with pytest.raises(SystemExit) as exc:
                main(["list", option])
        assert exc.value.code == exit_code
        list_installed.assert_not_called()

    def test_install_all(self):
        manifest = {"whisper-base": object(), "whisper-tiny": object()}
        with (
            patch("core.models_store.load_manifest", return_value=manifest),
            patch("core.models_store.install") as mock_install,
        ):
            assert main(["install", "--all"]) == 0
        assert mock_install.call_count == 2

    def test_install_multiple_ids(self):
        with patch("core.models_store.install") as mock_install:
            assert main(["install", "whisper-base", "whisper-tiny"]) == 0
        assert mock_install.call_count == 2

    def test_install_no_args_returns_2(self, capsys):
        assert main(["install"]) == 2
        assert "usage" in capsys.readouterr().out

    def test_install_failure_returns_1(self, capsys):
        with patch("core.models_store.install", side_effect=VideoSummaryError("下载失败")):
            assert main(["install", "whisper-base"]) == 1
        assert "下载失败" in capsys.readouterr().err

    def test_remove(self):
        with patch("core.models_store.remove") as mock_remove:
            assert main(["remove", "whisper-base"]) == 0
        mock_remove.assert_called_once_with("whisper-base")

    def test_remove_failure_returns_1(self, capsys):
        with patch("core.models_store.remove", side_effect=VideoSummaryError("未知的 ASR 模型")):
            assert main(["remove", "nope"]) == 1
        assert "未知的 ASR 模型" in capsys.readouterr().err

    def test_verify_ok_returns_0(self):
        rows = [{"id": "whisper-base", "status": "installed", "installed_bytes": 1, "expected_bytes": 1}]
        with patch("core.models_store.verify", return_value=rows):
            assert main(["verify"]) == 0

    def test_verify_flags_corrupt_returns_1(self):
        rows = [{"id": "whisper-base", "status": "corrupt", "installed_bytes": 1, "expected_bytes": 1}]
        with patch("core.models_store.verify", return_value=rows):
            assert main(["verify"]) == 1
