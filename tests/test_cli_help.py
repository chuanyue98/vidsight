"""Check discovery through the CLI with disposable data and no external services."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from cli.__main__ import main
from cli.guide import TOPICS, _parser
from core import runtime


def read_help(capsys, *args):
    assert main([*args, "--json"]) == 0
    out, err = capsys.readouterr()
    assert not err and len(out.splitlines()) == 1
    guide = json.loads(out)
    assert guide["version"] == 1
    return guide


def test_menu_and_examples_are_discoverable_without_running_commands(monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        pytest.fail(
            "Help should not read runtime settings, open the library, probe HTTP or manage models"
        )

    # Patch the agent's imported binding before the runtime module so both restore cleanly.
    monkeypatch.setattr("cli.agent.load_project_env", unexpected)
    monkeypatch.setattr(runtime, "load_project_env", unexpected)
    monkeypatch.setattr("sqlite3.connect", unexpected)
    monkeypatch.setattr("urllib.request.urlopen", unexpected)
    monkeypatch.setattr("core.models_store.install", unexpected)
    monkeypatch.setattr("core.models_store.remove", unexpected)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "dummy-private-value")
    seen = set()

    def visit(*argv):
        page = read_help(capsys, *argv)
        assert "dummy-private-value" not in str(page)
        if "commands" in page:
            for cmd in page["commands"]:
                path = page["help"][1:-1]
                path[path.index("COMMAND")] = cmd
                visit(*path)
            return
        name = page["command"]
        seen.add(name)
        parser = _parser(name)
        for example in page["examples"]:
            prefix = ["vidsight", *name.split()]
            assert example["argv"][: len(prefix)] == prefix
            parser.parse_args(example["argv"][len(prefix) :])
        assert main(["help", *name.split()]) == 0
        out, _ = capsys.readouterr()
        assert out == parser.format_help() and "示例" in out

    visit("help")
    assert seen == set(TOPICS) - {"models"}
    assert not runtime.database_path().exists()


def test_agent_help_aliases_constraints_and_exits(capsys):
    page = read_help(capsys, "help", "agent")
    assert read_help(capsys, "agent", "--help") == page
    assert read_help(capsys, "--help", "agent") == page
    assert read_help(capsys, "models", "help", "install") == read_help(
        capsys, "help", "models", "install"
    )
    fields = {a["name"]: a for a in page["arguments"]}
    assert fields["asr_backend"]["choices"] == ["faster-whisper", "funasr", "cloud"]
    assert fields["bullets"]["default"] == 6
    assert any("truncated_input" in line for line in page["output"])
    assert fields["no_save"]["default"] is False
    assert {"required": True, "members": ["source", "--transcript-file"]} in page[
        "mutually_exclusive"
    ]
    assert {"required": False, "members": ["--no-save", "--db-path"]} in page["mutually_exclusive"]
    assert set(page["exit_codes"]) == {"0", "1", "2", "130"}
    assert main(["help", "agent"]) == 0
    text = capsys.readouterr().out
    assert "preview_only" in text and "error.code" in text and "record_id" in text
    with pytest.raises(SystemExit) as stopped:
        main(["agent", "--help"])
    assert stopped.value.code == 0
    assert capsys.readouterr().out == text


@pytest.mark.parametrize("name", ["ask", "export", "list", "search", "summarize", "extract"])
def test_legacy_commands_reject_blank_library_path_before_dispatch(name):
    parser = _parser(name)
    with pytest.raises(SystemExit) as stopped:
        parser.parse_args(["--db-path", " ", *([] if name == "list" else ["sample"])])
    assert stopped.value.code == 2


def test_invalid_topic_cannot_dispatch_or_echo_arguments(monkeypatch, capsys):
    monkeypatch.setattr(
        "core.models_store.remove", lambda *_: pytest.fail("help dispatched remove")
    )
    assert main(["help", "models", "remove", "private-value", "--json"]) == 2
    out, err = capsys.readouterr()
    assert json.loads(out)["error"]["code"] == "unknown_command"
    assert "private-value" not in out + err
    assert main(["help", "unknown"]) == 2
    assert "vidsight help" in capsys.readouterr().err


def test_follow_menu_examples_from_subprocess(tmp_path):
    source = tmp_path / "演示 01.srt"
    source.write_text("1\n00:00:01,000 --> 00:00:03,000\n这是帮助菜单测试。\n", encoding="utf-8")

    def invoke(argv):
        assert argv[0] == "vidsight"
        result = subprocess.run(
            [sys.executable, "-m", "cli", *argv[1:]],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "PYTHONIOENCODING": "gbk"},
            check=True,
            capture_output=True,
            timeout=30,
        )
        return json.loads(result.stdout.decode("utf-8"))

    guide = invoke(["vidsight", "--help", "--json"])
    temporary, save = guide["examples"]

    def follow(example):
        return invoke([str(source) if part == "INPUT" else part for part in example["argv"]])

    result = follow(temporary)
    assert not result["saved"] and "帮助菜单测试" in result["transcript"]
    assert not runtime.database_path().exists()
    result = follow(save)
    assert result["saved"] and result["record_id"] and runtime.database_path().is_file()
    assert follow(save)["reused"]
