from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from web.schemas import ProofreadRequest
from web.summarization import extract_json_list, proofread_subtitles
from web.sync import sync_to_feishu, sync_to_notion, sync_to_obsidian


def test_extract_json_list():
    # Simple list
    assert extract_json_list("[1, 2, 3]") == [1, 2, 3]

    # Markdown wrapped list
    markdown_list = "```json\n[\"apple\", \"banana\"]\n```"
    assert extract_json_list(markdown_list) == ["apple", "banana"]

    # Invalid list
    with pytest.raises(ValueError):
        extract_json_list("not a list")


def test_sync_to_obsidian_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    data = {
        "video": {
            "title": "Obsidian Test Video",
            "source_url": "https://example.com/video",
            "owner": "Creator",
            "platform": "youtube",
        },
        "summary": {
            "overview": "Test Overview",
            "key_points": ["Point 1", "Point 2"],
            "chapter_outline": [],
            "keywords": ["tag1"],
            "action_items": ["Action 1"],
        }
    }

    result_path = sync_to_obsidian(data, str(vault_dir))
    path = Path(result_path)
    assert path.exists()
    assert path.name.startswith("Obsidian Test Video")

    content = path.read_text(encoding="utf-8")
    assert "Test Overview" in content
    assert "Point 1" in content
    assert "tag1" in content


def test_sync_to_obsidian_forbidden_path():
    data = {"video": {"title": "Test"}}
    # System path outside home directory
    with pytest.raises(ValueError, match="主目录"):
        sync_to_obsidian(data, "/etc")
    # Sensitive hidden directory under home
    with pytest.raises(ValueError, match="配置目录"):
        sync_to_obsidian(data, str(Path.home() / ".ssh"))


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="WSL /mnt 路径规则在 Windows 上不生效",
)
def test_sync_to_obsidian_forbidden_mnt_path():
    data = {"video": {"title": "Test"}}
    # Direct writes to /mnt or drive roots
    with pytest.raises(ValueError, match="驱动器根目录"):
        sync_to_obsidian(data, "/mnt")
    with pytest.raises(ValueError, match="驱动器根目录"):
        sync_to_obsidian(data, "/mnt/e")
    # Sensitive hidden directory under /mnt
    with pytest.raises(ValueError, match="配置目录"):
        sync_to_obsidian(data, "/mnt/e/.ssh/vault")


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows 盘符到 /mnt 的转换在 Windows 上不成立",
)
@pytest.mark.parametrize('vault_path', [r'D:\example-vault\inbox', 'D:/example-vault/inbox'])
def test_sync_to_obsidian_wsl_path(vault_path):
    data = {
        "video": {
            "title": "Obsidian WSL Test Video",
        },
        "summary": {
            "overview": "Test Overview",
        }
    }
    expected = Path('/mnt/d/example-vault/inbox/Obsidian WSL Test Video.md')
    with (
        patch.object(Path, 'exists', return_value=True),
        patch.object(Path, 'open', autospec=True) as open_mock,
    ):
        result = sync_to_obsidian(data, vault_path)

    assert result == str(expected)
    open_mock.assert_called_once_with(expected, 'x', encoding='utf-8')
    written = open_mock.return_value.write.call_args.args[0]
    assert 'Test Overview' in written


@patch("urllib.request.urlopen")
def test_sync_to_notion_pagination(mock_urlopen):
    # Construct more than 100 children blocks to exercise the append request.
    key_points = [f"Highlight {i}" for i in range(60)]
    chapters = [{"timestamp": "01:00", "title": f"Chapter {i}", "summary": "Sum"} for i in range(40)]
    
    data = {
        "video": {"title": "Notion Test"},
        "summary": {
            "overview": "Overview text",
            "key_points": key_points,
            "chapter_outline": chapters,
        }
    }

    mock_response = MagicMock()
    mock_response.read.side_effect = [
        json.dumps({"url": "https://notion.so/testpage", "id": "testpage"}).encode(),
        json.dumps({"results": [{"object": "block"}] * 45}).encode(),
    ]
    mock_urlopen.return_value.__enter__.return_value = mock_response

    result_url = sync_to_notion(data, "test-api-key", "test-parent-id")
    assert result_url == "https://notion.so/testpage"
    batches = [json.loads(call.args[0].data)["children"] for call in mock_urlopen.call_args_list]
    assert [len(batch) for batch in batches] == [99, 45]


@patch("urllib.request.urlopen")
def test_sync_to_feishu_doc_creation(mock_urlopen):
    data = {
        "video": {"title": "Feishu Test"},
        "summary": {
            "overview": "Overview text",
            "key_points": ["Point A"],
        }
    }

    # Mock token request response
    mock_token_resp = MagicMock()
    mock_token_resp.read.return_value = json.dumps({"tenant_access_token": "token123"}).encode("utf-8")

    # Mock doc creation response
    mock_doc_resp = MagicMock()
    mock_doc_resp.read.return_value = json.dumps({
        "code": 0,
        "data": {"document": {"document_id": "doc456"}}
    }).encode("utf-8")

    # Mock block append response
    mock_append_resp = MagicMock()
    mock_append_resp.read.return_value = json.dumps({"code": 0}).encode("utf-8")

    mock_urlopen.side_effect = [
        MagicMock(__enter__=MagicMock(return_value=mock_token_resp)),
        MagicMock(__enter__=MagicMock(return_value=mock_doc_resp)),
        MagicMock(__enter__=MagicMock(return_value=mock_append_resp)),
    ]

    result_url = sync_to_feishu(data, "app_id", "app_secret", "folder_token")
    assert result_url == "https://open.feishu.cn/docx/doc456"


@patch("web.summarization.openai_chat_completion")
def test_proofread_subtitles_success(mock_chat):
    lines = [
        {"start": 0.0, "end": 2.0, "text": "hello raw text"},
        {"start": 2.0, "end": 4.0, "text": "second line"}
    ]
    
    # Correct response returning clean list
    corrected_data = [
        {"start": 0.0, "end": 2.0, "text": "Hello clean text."},
        {"start": 2.0, "end": 4.0, "text": "Second line."}
    ]
    mock_chat.return_value = json.dumps(corrected_data)

    config = ProofreadRequest(api_key="key")
    result = proofread_subtitles("Test", lines, config)
    assert len(result) == 2
    assert result[0]["text"] == "Hello clean text."
    assert result[1]["text"] == "Second line."


@patch("web.summarization.openai_chat_completion")
def test_proofread_subtitles_fallback_on_error(mock_chat):
    lines = [
        {"start": 0.0, "end": 2.0, "text": "original raw text"}
    ]
    
    # Mock LLM returning malformed string that fails JSON parsing
    mock_chat.return_value = "malformed output"

    config = ProofreadRequest(api_key="key")
    result = proofread_subtitles("Test", lines, config)
    
    # Verifies it fell back to original ASR lines
    assert len(result) == 1
    assert result[0]["text"] == "original raw text"


def test_truncated_json_list_repair():
    truncated_json = '[{"start": 0.0, "end": 2.0, "text": "Hello"}, {"start": 2.0, "end":'
    assert extract_json_list(truncated_json) == [{"start": 0.0, "end": 2.0, "text": "Hello"}]


def test_chunk_lines_by_char_limit():
    from web.summarization import chunk_lines_by_char_limit
    lines = [
        {"text": "A" * 500},
        {"text": "B" * 500},
        {"text": "C" * 500},
    ]
    # Max chars 800 should split each 500-char line into its own chunk
    chunks = chunk_lines_by_char_limit(lines, max_chars=800, max_lines=10)
    assert len(chunks) == 3
    assert len(chunks[0]) == 1
    assert len(chunks[1]) == 1
    assert len(chunks[2]) == 1


@patch("web.summarization.openai_chat_completion")
def test_proofread_subtitles_title_context(mock_chat):
    lines = [{"start": 0.0, "end": 2.0, "text": "test"}]
    mock_chat.return_value = json.dumps([{"start": 0.0, "end": 2.0, "text": "test"}])
    
    config = ProofreadRequest(api_key="key")
    proofread_subtitles("My Awesome Video Title", lines, config)
    
    args, kwargs = mock_chat.call_args
    messages = kwargs["messages"]
    system_msg = messages[0]["content"]
    assert "My Awesome Video Title" in system_msg
