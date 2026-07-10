from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import patch

import pytest

from web.schemas import SyncRequest
from web.sync import sync_analysis


@pytest.fixture
def db_path() -> Path:
    return Path("/tmp/test_db.sqlite")


@pytest.fixture
def sample_data():
    return {
        "video": {"title": "Test Video", "owner": "Tester", "source_url": "https://example.com/v"},
        "transcript": {"plain_text": "hello world"},
        "summary": {"overview": "An overview.", "key_points": ["Point 1"]},
        "archive": None,
    }


@pytest.fixture
def mock_library(mock_load_analysis_detail, mock_update_status):
    return


@pytest.fixture
def mock_load_analysis_detail(sample_data):
    with patch("web.library.load_analysis_detail") as m:
        m.return_value = sample_data
        yield m


@pytest.fixture
def mock_update_status():
    with patch("web.library.update_analysis_sync_status") as m:
        m.return_value = None
        yield m


@pytest.fixture
def mock_notion():
    with patch("web.sync.sync_to_notion") as m:
        m.return_value = "https://notion.so/page123"
        yield m


@pytest.fixture
def mock_obsidian():
    with patch("web.sync.sync_to_obsidian") as m:
        m.return_value = "/path/to/vault/Test Video.md"
        yield m


@pytest.fixture
def mock_feishu():
    with patch("web.sync.sync_to_feishu") as m:
        m.return_value = "https://open.feishu.cn/docx/doc123"
        yield m


class TestSyncAnalysis:
    def test_all_sync_targets_succeed(
        self,
        mock_load_analysis_detail,
        mock_update_status,
        mock_notion,
        mock_obsidian,
        mock_feishu,
        db_path,
    ):
        req = SyncRequest(
            notion_api_key="key123",
            notion_parent_id="parent456",
            obsidian_vault_path="/tmp/vault",
            feishu_app_id="app_id",
            feishu_app_secret="secret",
            feishu_folder_token="folder_token",
        )
        result = sync_analysis("aid1", req, db_path)

        assert result == {
            "notion": "https://notion.so/page123",
            "obsidian": "/path/to/vault/Test Video.md",
            "feishu": "https://open.feishu.cn/docx/doc123",
        }
        mock_update_status.assert_any_call("aid1", "syncing", None, None, db_path)
        mock_update_status.assert_any_call("aid1", "success", None, "notion,obsidian,feishu", db_path)

    def test_only_notion_configured(
        self,
        mock_load_analysis_detail,
        mock_update_status,
        mock_notion,
        db_path,
    ):
        req = SyncRequest(notion_api_key="key123", notion_parent_id="parent456")
        result = sync_analysis("aid2", req, db_path)

        assert result == {"notion": "https://notion.so/page123"}
        mock_update_status.assert_any_call("aid2", "syncing", None, None, db_path)
        mock_update_status.assert_any_call("aid2", "success", None, "notion", db_path)

    def test_only_obsidian_configured(
        self,
        mock_load_analysis_detail,
        mock_update_status,
        mock_obsidian,
        db_path,
    ):
        req = SyncRequest(obsidian_vault_path="/tmp/vault")
        result = sync_analysis("aid3", req, db_path)

        assert result == {"obsidian": "/path/to/vault/Test Video.md"}
        mock_update_status.assert_any_call("aid3", "syncing", None, None, db_path)
        mock_update_status.assert_any_call("aid3", "success", None, "obsidian", db_path)

    def test_only_feishu_configured(
        self,
        mock_load_analysis_detail,
        mock_update_status,
        mock_feishu,
        db_path,
    ):
        req = SyncRequest(
            feishu_app_id="app_id",
            feishu_app_secret="secret",
            feishu_folder_token="folder_token",
        )
        result = sync_analysis("aid4", req, db_path)

        assert result == {"feishu": "https://open.feishu.cn/docx/doc123"}
        mock_update_status.assert_any_call("aid4", "syncing", None, None, db_path)
        mock_update_status.assert_any_call("aid4", "success", None, "feishu", db_path)

    def test_notion_fails_obsidian_succeeds(
        self,
        mock_load_analysis_detail,
        mock_update_status,
        mock_obsidian,
        mock_feishu,
        db_path,
    ):
        req = SyncRequest(
            notion_api_key="key123",
            notion_parent_id="parent456",
            obsidian_vault_path="/tmp/vault",
        )

        def fail_notion(*_a, **_kw):
            raise Exception("Notion API error")

        with patch("web.sync.sync_to_notion", side_effect=fail_notion):
            result = sync_analysis("aid5", req, db_path)

        assert result["obsidian"] == "/path/to/vault/Test Video.md"
        assert result["errors"] == "Notion: Notion API error"
        mock_update_status.assert_any_call("aid5", "syncing", None, None, db_path)
        mock_update_status.assert_any_call(
            "aid5", "failed", "Notion: Notion API error", "obsidian", db_path
        )

    def test_all_targets_fail(
        self,
        mock_load_analysis_detail,
        mock_update_status,
        db_path,
    ):
        req = SyncRequest(
            notion_api_key="key123",
            notion_parent_id="parent456",
            obsidian_vault_path="/tmp/vault",
        )

        def fail_all(*_a, **_kw):
            raise Exception("Something went wrong")

        with patch("web.sync.sync_to_notion", side_effect=fail_all), \
             patch("web.sync.sync_to_obsidian", side_effect=fail_all):
            result = sync_analysis("aid6", req, db_path)

        assert "errors" in result
        assert "Notion: Something went wrong" in result["errors"]
        assert "Obsidian: Something went wrong" in result["errors"]
        assert "notion" not in result
        assert "obsidian" not in result
        mock_update_status.assert_any_call("aid6", "syncing", None, None, db_path)
        mock_update_status.assert_any_call(
            "aid6", "failed", result["errors"], None, db_path
        )

    def test_no_targets_configured(
        self,
        mock_load_analysis_detail,
        mock_update_status,
        db_path,
    ):
        req = SyncRequest()
        with pytest.raises(Exception, match="没有配置任何同步的目标"):
            sync_analysis("aid7", req, db_path)

        mock_update_status.assert_any_call("aid7", "syncing", None, None, db_path)
        mock_update_status.assert_any_call(
            "aid7", "failed", '没有配置任何同步的目标。请在\u201c设置\u201d中填写 Notion、Obsidian 或飞书配置。', None, db_path
        )

    def test_load_analysis_detail_raises(
        self,
        mock_update_status,
        db_path,
    ):
        def fail_load(*_a, **_kw):
            raise ValueError("DB corrupted")

        with patch("web.library.load_analysis_detail", side_effect=fail_load):
            with pytest.raises(Exception, match="Failed to load analysis record"):
                sync_analysis("aid8", SyncRequest(notion_api_key="key123", notion_parent_id="pid"), db_path)

        mock_update_status.assert_any_call("aid8", "failed", "DB corrupted", None, db_path)

    def test_error_logging(
        self,
        mock_load_analysis_detail,
        mock_update_status,
        db_path,
        caplog,
    ):
        req = SyncRequest(
            notion_api_key="key123",
            notion_parent_id="parent456",
            obsidian_vault_path="/tmp/vault",
        )

        def fail_all(*_a, **_kw):
            raise Exception("Something went wrong")

        caplog.set_level(logging.ERROR)

        with patch("web.sync.sync_to_notion", side_effect=fail_all), \
             patch("web.sync.sync_to_obsidian", side_effect=fail_all):
            sync_analysis("aid9", req, db_path)

        assert any(
            "Note sync failed for analysis aid9: Notion: Something went wrong; Obsidian: Something went wrong"
            in record.message
            for record in caplog.records
        ), f"Expected error log not found. Captured: {[r.message for r in caplog.records]}"

    def test_empty_string_treated_as_not_configured(
        self,
        mock_load_analysis_detail,
        mock_update_status,
        db_path,
    ):
        req = SyncRequest(
            notion_api_key="",
            notion_parent_id="",
            obsidian_vault_path="",
            feishu_app_id="",
            feishu_app_secret="",
            feishu_folder_token="",
        )
        with pytest.raises(Exception, match="没有配置任何同步的目标"):
            sync_analysis("aid10", req, db_path)

    def test_feishu_fails_notion_obsidian_not_configured(
        self,
        mock_load_analysis_detail,
        mock_update_status,
        db_path,
    ):
        req = SyncRequest(
            feishu_app_id="app_id",
            feishu_app_secret="secret",
            feishu_folder_token="folder_token",
        )

        def fail_feishu(*_a, **_kw):
            raise Exception("Feishu API error")

        with patch("web.sync.sync_to_feishu", side_effect=fail_feishu):
            result = sync_analysis("aid11", req, db_path)

        assert result["errors"] == "Feishu: Feishu API error"
        mock_update_status.assert_any_call("aid11", "syncing", None, None, db_path)
        mock_update_status.assert_any_call(
            "aid11", "failed", "Feishu: Feishu API error", None, db_path
        )
