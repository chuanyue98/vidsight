from __future__ import annotations

import io
import json
import sqlite3
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import web.app
import web.library
from web.app import app


@dataclass
class CliResult:
    exit_code: int
    stdout: str
    stderr: str


@dataclass
class LLMCallRecord:
    url: str
    headers: dict[str, str]
    payload: dict[str, Any]


class MockLLMHandler:
    """Opaque-box transport mock for external LLM API endpoints."""

    def __init__(self):
        self.calls: list[LLMCallRecord] = []
        self.default_model_used: str | None = None

    def __call__(self, request, *args, **kwargs):
        if isinstance(request, urllib.request.Request):
            url = request.full_url
            headers = dict(request.headers)
            body_bytes = request.data or b"{}"
            try:
                payload = json.loads(body_bytes.decode("utf-8"))
            except Exception:
                payload = {}
        else:
            url = str(request)
            headers = {}
            payload = {}

        self.calls.append(LLMCallRecord(url=url, headers=headers, payload=payload))
        if "model" in payload:
            self.default_model_used = payload["model"]

        # Synthesize appropriate response based on payload messages
        messages = payload.get("messages", [])
        last_content = messages[-1].get("content", "") if messages else ""

        # Determine response type
        if "question" in last_content.lower() or "回答" in last_content or "q&a" in last_content.lower():
            response_text = "根据视频内容，主要结论是该系统具备高可靠性与扩展性。"
        elif "proofread" in last_content.lower() or "校对" in last_content:
            response_text = json.dumps([{"start": 0.0, "end": 2.0, "text": "校对后的文本"}], ensure_ascii=False)
        else:
            # Default structured summary response
            summary_data = {
                "title": "E2E Test Video Summary",
                "overview": "这是一个由真实流程生成的全面总结，涵盖核心观点与架构设计。",
                "key_takeaways": [
                    "核心结论一：测试基础设施完备且真实。",
                    "核心结论二：端到端验证覆盖全生命周期。",
                ],
                "topics": [
                    {
                        "title": "系统架构解析",
                        "bullets": [
                            "采用混合客户端与服务器端架构设计",
                            "通过 SQLite FTS5 实现高效全文检索",
                        ],
                    }
                ],
            }
            response_text = json.dumps(summary_data, ensure_ascii=False)

        completion = {
            "id": "chatcmpl-e2e-test",
            "object": "chat.completion",
            "created": 1700000000,
            "model": payload.get("model", "deepseek-chat"),
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": response_text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50, "total_tokens": 100},
        }

        resp_bytes = json.dumps(completion).encode("utf-8")
        mock_resp = MagicMock()
        mock_resp.read.return_value = resp_bytes
        mock_resp.status = 200
        mock_resp.headers = {"Content-Type": "application/json"}
        mock_resp.getcode.return_value = 200
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = None
        return mock_resp


@pytest.fixture
def mock_llm():
    handler = MockLLMHandler()
    with patch("urllib.request.urlopen", side_effect=handler):
        yield handler


@pytest.fixture
def e2e_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Provide an isolated, fully initialized SQLite database for E2E tests."""
    db_file = tmp_path / "e2e_library.db"
    monkeypatch.setenv("VIDSIGHT_DB_PATH", str(db_file))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-e2e-test-key")
    monkeypatch.setattr(web.app, "DB_PATH", db_file)
    web.library.init_db(db_file)
    return db_file


@pytest.fixture
def e2e_archive_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Provide an isolated archive directory for media files."""
    archive_dir = tmp_path / "archives"
    archive_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("VIDSIGHT_ARCHIVE_DIR", str(archive_dir))
    monkeypatch.setattr(web.app, "ARCHIVE_DIR", archive_dir)
    return archive_dir


@pytest.fixture
def test_client(e2e_db: Path, e2e_archive_dir: Path) -> TestClient:
    """Provide a configured FastAPI TestClient with proper CSRF headers."""
    client = TestClient(
        app,
        base_url="http://127.0.0.1:8527",
        headers={"Host": "127.0.0.1:8527"},
    )
    return client


@pytest.fixture
def run_cli():
    """In-process CLI runner capturing stdout, stderr, and exit codes."""

    def _runner(argv: list[str]) -> CliResult:
        old_stdout = sys.stdout
        old_stderr = sys.stderr
        capture_out = io.StringIO()
        capture_err = io.StringIO()
        sys.stdout = capture_out
        sys.stderr = capture_err
        try:
            import cli.__main__

            code = cli.__main__.main(list(argv))
            exit_code = code if isinstance(code, int) else 0
        except SystemExit as exc:
            exit_code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        except Exception as exc:
            capture_err.write(f"Exception: {exc}\n")
            exit_code = 1
        finally:
            sys.stdout = old_stdout
            sys.stderr = old_stderr

        return CliResult(
            exit_code=exit_code,
            stdout=capture_out.getvalue(),
            stderr=capture_err.getvalue(),
        )

    return _runner


@pytest.fixture
def sample_audio_file(tmp_path: Path) -> Path:
    """Create a dummy audio file for testing local file processing."""
    audio_path = tmp_path / "sample_meeting.mp3"
    audio_path.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00#dummy_audio_stream_data_for_e2e_testing")
    return audio_path


@pytest.fixture
def sample_transcript_file(tmp_path: Path) -> Path:
    """Create a sample transcript text file for testing summarize --transcript-file."""
    transcript_path = tmp_path / "meeting_notes.txt"
    content = """\
[00:00:01] 大家好，今天我们讨论 Vidsight 系统的端到端测试与性能优化。
[00:00:15] 第一项关键改进是将默认模型统一更新为 deepseek-chat。
[00:00:30] 第二项是将 ASR 设备自动解析为 GPU 加速环境。
[00:00:45] 第三项是提供全套现代化的 CLI 命令套件，支持搜索与导出。
[00:01:00] 总结完毕，感谢大家的参与。
"""
    transcript_path.write_text(content, encoding="utf-8")
    return transcript_path


def insert_test_analysis(
    db_path: Path,
    id: str,
    title: str,
    plain_text: str = "",
    summary: dict[str, Any] | None = None,
    owner: str = "Test Owner",
    source: str = "local",
    lines: list[dict[str, Any]] | None = None,
) -> None:
    """Helper to insert an analysis record directly into SQLite for E2E tests."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO analyses (
                id, title, owner, description, source_url, embed_url, source,
                plain_text, timestamped_text, lines_json, summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                id,
                title,
                owner,
                f"Description for {title}",
                f"https://example.com/{id}",
                f"https://example.com/embed/{id}",
                source,
                plain_text,
                plain_text,
                json.dumps(lines or [], ensure_ascii=False),
                json.dumps(
                    summary or {"title": title, "overview": "Summary overview"},
                    ensure_ascii=False,
                ),
            ),
        )
