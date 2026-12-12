"""CLI contract tests run with synthetic local media or an offline resolver."""

import io
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from cli.__main__ import main
from core import SubtitleLine, runtime
from core.platform_errors import PlatformError
from platforms.base import ContentInfo, ContentItem
from web import library


def call(capsys, *args, status=0):
    assert main(["agent", *args]) == status
    stdout, stderr = capsys.readouterr()
    assert len(stdout.strip().splitlines()) == 1
    result = json.loads(stdout)
    assert result["version"] == 1 and result["ok"] is (status == 0)
    return result


def test_agent_url_share_text_reuse_and_force(monkeypatch, capsys):
    url = "https://example.org/video?p=2"

    def resolve(target, *_args, **_kwargs):
        assert target == url
        print("progress on stderr")
        return ContentItem(
            "site",
            ContentInfo(title="示例", external_id="a"),
            target,
            transcript=[SubtitleLine(2, 5, "正文段落。")],
            transcript_source="subtitle",
        )

    resolver = Mock(side_effect=resolve)
    monkeypatch.setattr("platforms.resolve_content", resolver)
    monkeypatch.setattr("cli.client.is_server_available", lambda: pytest.fail("probed service"))
    monkeypatch.setattr("sys.stdin", io.StringIO("分享 " + url + "。"))
    one = call(capsys, "-", "--no-llm", "--include-transcript")
    assert one["saved"] and not one["reused"] and one["record_id"] == "site:a"
    assert "正文段落" in one["transcript"] and one["source"] == "subtitle"
    assert one["summary"]["mode"] == "local"
    two = call(capsys, url, "--no-llm")
    assert two["reused"] and "transcript" not in two
    assert not call(capsys, url, "--force", "--no-llm")["reused"]
    assert resolver.call_count == 2
    assert library.list_analyses(runtime.database_path())["total"] == 1


@pytest.mark.parametrize("empty", ["", "  ", "\t"])
def test_explicit_blank_db_never_uses_default(empty, tmp_path, capsys):
    src = tmp_path / "example.txt"
    src.write_text("测试内容。", encoding="utf-8")
    result = call(capsys, str(src), "--no-llm", "--db-path=" + empty, status=2)
    assert result["error"]["code"] == "invalid_arguments"
    with pytest.raises(ValueError):
        runtime.database_path(empty)
    assert not runtime.database_path().exists()


def test_canonical_share_url_reuses_by_page_and_preserves_model(monkeypatch, capsys):
    url = "https://example.org/watch?p=2&share_source=test"
    canonical = "https://example.org/watch?p=2"
    monkeypatch.setattr(
        "platforms.resolve_content",
        Mock(
            return_value=ContentItem(
                "bilibili",
                ContentInfo(title="视频", external_id="BVtest", metadata={"page_no": 2}),
                canonical,
                transcript=[SubtitleLine(0, 3, "一段字幕。")],
                transcript_source="subtitle",
            )
        ),
    )
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    generate = Mock(return_value={"overview": "模型摘要", "truncated_input": True})
    monkeypatch.setattr("web.summarization.summarize_with_llm", generate)
    original = call(capsys, url)
    assert original["summary"]["truncated_input"] is True
    assert original["record_id"] == "bilibili:BVtest:p2"
    for link in (url, canonical):
        cached = call(capsys, link, "--no-llm")
        assert cached["reused"] and cached["summary"] == original["summary"]
    generate.assert_called_once()
    assert not call(capsys, url, "--force", "--no-llm")["reused"]


def test_bullet_request_and_approved_rewrite(monkeypatch, tmp_path, capsys):
    from fastapi.testclient import TestClient

    from web import app

    src = tmp_path / "source.txt"
    src.write_text(
        "\n".join(f"这是第{i}条独立内容，包含若干重要文字。" for i in range(10)), encoding="utf-8"
    )
    base = (str(src), "--no-llm")
    one = call(capsys, *base, "--bullets=1")
    assert len(one["summary"]["key_points"]) == 1
    four = call(capsys, *base, "--bullets", "4")
    assert not four["reused"] and len(four["summary"]["key_points"]) == 4
    assert call(capsys, *base, "--bullets=4")["reused"]
    approved = {"overview": "已确认的结论", "key_points": ["第一点", "第二点"]}
    db = runtime.database_path()
    rid = four["record_id"]
    library.update_analysis_summary(rid, {**approved, "mode": "local", "truncated_input": True}, db)
    assert call(capsys, *base)["summary"]["overview"] == approved["overview"]
    monkeypatch.setattr(
        app, "rewrite_summary", Mock(return_value={**approved, "overview": "新结论"})
    )
    client = TestClient(app.app)
    path = f"/api/analyses/{rid}/rewrite"
    preview = client.post(path, json={"model": "new", "api_key": "test"}).json()["summary"]
    assert client.post(path + "/commit", json={"summary": preview}).status_code == 200
    result = call(capsys, *base)
    assert result["reused"]
    assert result["summary"]["overview"] == "新结论"
    assert result["summary"]["mode"] == "llm" and result["summary"]["llm_model"] == "new"
    assert result["summary"]["truncated_input"] is True


def test_agent_local_video_no_save(monkeypatch, tmp_path, capsys):
    video = tmp_path / "带 空格.mp4"
    video.write_bytes(b"video")
    monkeypatch.setattr(
        "core.asr.transcribe_local_file", lambda *a, **kw: [SubtitleLine(1, 4, "本地转写结果。")]
    )
    result = call(capsys, str(video), "--no-save", "--no-llm", "--include-transcript")
    assert result["source"] == "asr" and "本地转写结果" in result["transcript"]
    assert not result["saved"] and result["record_id"] is None
    assert not runtime.database_path().exists() and video.read_bytes() == b"video"
    error = call(capsys, str(video), "--no-save", "--no-asr", status=1)
    assert error["error"]["code"] == "asr_disabled"


def test_agent_transcript_prompt_and_model_failure_preserve_record(monkeypatch, tmp_path, capsys):
    source = tmp_path / "sample.txt"
    source.write_text("保存这段文本。", encoding="utf-8")
    assert (
        call(capsys, str(source), "--require-llm", status=2)["error"]["code"] == "llm_unavailable"
    )
    assert not runtime.database_path().exists()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-secret")

    def generate(info, text, config):
        assert "保存" in text and config.custom_prompt == "总结重点"
        return {"overview": "测试摘要", "key_points": ["一"]}

    monkeypatch.setattr("web.summarization.summarize_with_llm", generate)
    first = call(capsys, "--transcript-file", str(source), "--prompt", "总结重点")
    assert first["summary"]["mode"] == "llm"
    assert call(capsys, str(source), "--no-llm")["reused"]
    with monkeypatch.context() as patch:
        patch.delenv("DEEPSEEK_API_KEY")
        failed = call(capsys, str(source), "--model", "other-model", status=2)
        assert failed["error"]["code"] == "llm_unavailable"
        assert call(capsys, str(source))["summary"]["overview"] == "测试摘要"
    monkeypatch.setattr("web.summarization.summarize_with_llm", Mock(return_value={"overview": []}))
    failed = call(capsys, str(source), "--force", status=1)
    assert failed["error"]["code"] == "summary_failed" and "test-secret" not in str(failed)
    assert (
        library.load_analysis_detail(first["record_id"], runtime.database_path())["summary"][
            "overview"
        ]
        == "测试摘要"
    )


@pytest.mark.parametrize(
    "code", ["preview_only", "verification_required", "login_required", "not_found"]
)
def test_platform_failures_are_safe_and_not_saved(code, monkeypatch, capsys):
    monkeypatch.setattr(
        "platforms.resolve_content", Mock(side_effect=PlatformError(code, "private-debug"))
    )
    result = call(capsys, "https://example.org/one", status=1)
    assert result["error"]["code"] == code and "private-debug" not in str(result)
    assert library.list_analyses(runtime.database_path())["total"] == 0


def test_invalid_input_and_incompatible_database(tmp_path, capsys):
    assert "secret" not in str(call(capsys, "--api-key", "secret", status=2))
    assert (
        call(capsys, str(tmp_path / "missing.mp4"), status=2)["error"]["code"] == "file_not_found"
    )
    root = runtime.RuntimeConfig.current().sandbox
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(runtime.database_path())) as db:
        db.execute("PRAGMA user_version=900")
    failure = call(capsys, "https://example.org", status=1)
    assert failure["error"]["code"] == "incompatible_database"


def test_custom_database_and_failed_save_do_not_touch_default(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "独立库.txt"
    source.write_text("这是独立库的内容。", encoding="utf-8")
    args = (source.name, "--db-path", "sub/custom.db", "--no-llm")
    first = call(capsys, *args)
    assert first["saved"] and not first["reused"]
    assert call(capsys, *args)["reused"]
    assert library.list_analyses(tmp_path / "sub/custom.db")["total"] == 1
    assert call(capsys, *args, "--no-save", status=2)["error"]["code"] == "invalid_arguments"
    monkeypatch.setattr(
        library, "save_analysis", Mock(side_effect=sqlite3.OperationalError("private"))
    )
    failed = call(capsys, *args, "--force", status=1)
    assert failed["error"]["code"] == "storage_error" and "private" not in str(failed)
    assert not runtime.database_path().exists()


def test_media_failure_and_non_json_results_are_structured(tmp_path, monkeypatch, capsys):
    source = tmp_path / "movie.mp4"
    source.write_bytes(b"video")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key")
    monkeypatch.setattr("web.analysis.AnalysisService._supports_multimodal_media", lambda *a: True)
    monkeypatch.setattr("web.analysis.AnalysisService._encode_media_inputs", lambda *a: [])
    failed = call(capsys, str(source), "--no-asr", "--no-save", status=1)
    assert failed["error"]["code"] == "media_failed"
    monkeypatch.setattr("cli.agent._run", lambda args: {"ok": True, "duration": float("inf")})
    failed = call(capsys, str(source), status=1)
    assert failed["error"]["code"] == "analysis_failed"


def test_project_paths_and_service_policy(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("VIDSIGHT_SANDBOX_DIR")
    monkeypatch.delenv("VIDSIGHT_DB_PATH")
    monkeypatch.setattr(runtime, "PROJECT_ROOT", tmp_path / "project")
    assert runtime.allow_service_discovery()
    assert runtime.database_path() == tmp_path / "project" / "library.db"
    monkeypatch.setenv("VIDSIGHT_DB_PATH", "custom/other.db")
    assert runtime.database_path() == tmp_path / "project" / "custom" / "other.db"
    assert not runtime.allow_service_discovery()
    assert runtime.database_path("explicit.db") == tmp_path / "explicit.db"


def test_subprocess_agent_and_list_utf8(tmp_path):
    source = tmp_path / "中文.txt"
    source.write_text("中文演示内容。", encoding="utf-8")

    def invoke(*args):
        result = subprocess.run(
            [sys.executable, "-m", "cli", *args],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "PYTHONIOENCODING": "gbk"},
            capture_output=True,
            timeout=30,
            check=True,
        )
        return json.loads(result.stdout.decode("utf-8"))

    one = invoke("agent", str(source), "--no-llm")
    assert one["title"] == "中文"
    assert invoke("list", "--json")["items"][0]["id"] == one["record_id"]
