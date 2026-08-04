from unittest.mock import patch

from cli.__main__ import main


class TestCliMain:
    def test_help_with_no_args(self):
        assert main([]) == 0

    def test_help_with_dash_h(self):
        assert main(["-h"]) == 0

    def test_help_with_help_command(self):
        assert main(["help"]) == 0

    def test_unknown_command_returns_2(self):
        assert main(["unknown"]) == 2

    def test_download_dispatches(self):
        with patch("cli.__main__.download_main", return_value=0) as mock:
            assert main(["download", "https://example.com/video"]) == 0
            mock.assert_called_once_with(["https://example.com/video"])

    def test_summarize_dispatches(self):
        with patch("cli.__main__.summarize_main", return_value=0) as mock:
            assert main(["summarize", "--transcript-file", "test.txt"]) == 0
            mock.assert_called_once_with(["--transcript-file", "test.txt"])

    def test_models_dispatches(self):
        with patch("cli.__main__.models_main", return_value=0) as mock:
            assert main(["models", "list"]) == 0
            mock.assert_called_once_with(["list"])
