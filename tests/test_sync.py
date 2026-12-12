from __future__ import annotations

import json
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, patch

import pytest

from web.library import init_db
from web.schemas import SyncRequest
from web.sync import sync_analysis


@pytest.fixture
def db_path(tmp_path) -> Path:
    path = tmp_path / "sync.sqlite"
    init_db(path)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executemany(
            "INSERT INTO analyses (id, title, plain_text, summary) VALUES (?, 'Test Video', 'hello world', ?)",
            [(f"aid{i}", '{"overview":"An overview.","key_points":["Point 1"]}') for i in range(1, 12)],
        )
    return path


@pytest.fixture
def sample_data():
    return {
        "video": {"title": "Test Video", "owner": "Tester", "source_url": "https://example.com/v"},
        "transcript": {"plain_text": "hello world"},
        "summary": {"overview": "An overview.", "key_points": ["Point 1"]},
        "archive": None,
    }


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


def _mock_response(body):
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = json.dumps(body).encode("utf-8")
    return response


def test_partial_success_retry_resumes_failed_target(db_path):
    req = SyncRequest(
        notion_api_key="notion-secret-123", notion_parent_id="abcd-ef01",
        feishu_app_id="cli_test", feishu_app_secret="feishu-secret-456", feishu_folder_token="private-folder-token",
    )
    notion_url = "https://www.notion.so/page1"
    token = {"code": 0, "tenant_access_token": "issued-tenant-token"}
    first_doc = {"code": 0, "data": {"document": {"document_id": "first-doc"}}}
    failed_append = {"code": 20001, "msg": "feishu-secret-456 issued-tenant-token"}

    with patch("urllib.request.urlopen") as open_url:
        open_url.side_effect = list(map(_mock_response, [{"url": notion_url}, token, first_doc, failed_append]))
        first = sync_analysis("aid1", req, db_path)
        assert first["notion"] == notion_url
        assert "feishu" not in first
        assert "20001" in first["errors"] and "document may already exist" in first["errors"]
        assert open_url.call_count == 4

        with closing(sqlite3.connect(db_path)) as conn:
            assert conn.execute("SELECT platform FROM analysis_sync_links").fetchall() == [("notion",)]
            assert conn.execute("SELECT sync_status, sync_platforms FROM analyses WHERE id='aid1'").fetchone() == (
                "failed", "notion",
            )
            dump = "\n".join(conn.iterdump())
        for value in (req.notion_api_key, req.feishu_app_secret, req.feishu_folder_token, token["tenant_access_token"]):
            assert value not in dump

        # Reopening the same DB and rebuilding the request doesn't rely on an in-memory cache.
        init_db(db_path)
        retry = req.model_copy(update={
            "notion_parent_id": " ABCDEF01 ", "notion_api_key": " rotated-key ",
            "feishu_app_id": " cli_test ", "feishu_folder_token": " private-folder-token ",
        })
        open_url.reset_mock()
        open_url.side_effect = list(map(_mock_response, [token, {"code": 0}]))
        expected = {"notion": notion_url, "feishu": "https://open.feishu.cn/docx/first-doc"}
        assert sync_analysis("aid1", retry, db_path) == expected
        assert open_url.call_count == 2
        assert open_url.call_args.args[0].full_url.endswith("/first-doc/blocks/first-doc/children")

        open_url.reset_mock()
        open_url.side_effect = AssertionError("cache hit must not make a network request")
        assert sync_analysis("aid1", retry.model_copy(update={"feishu_app_secret": "rotated"}), db_path) == expected
        open_url.assert_not_called()

    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT sync_status, sync_platforms FROM analyses WHERE id='aid1'").fetchone() == (
            "success", "notion,feishu",
        )
        assert conn.execute("SELECT count(*) FROM analysis_sync_links").fetchone() == (2,)


@pytest.mark.parametrize("platform, title_limit", [("notion", 2000), ("feishu", 800)])
def test_versions_track_only_content_actually_sent(platform, title_limit, db_path):
    req = SyncRequest(notion_api_key="key", notion_parent_id="parent") if platform == "notion" else SyncRequest(
        feishu_app_id="app", feishu_app_secret="secret",
    )
    links = [f"https://example.com/{platform}/page{i}" for i in range(4)]
    title_prefix = "T" * title_limit
    overview = "Overview"
    key_points = [f"Point {i}" for i in range(170)]

    def set_content(title, summary):
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute("UPDATE analyses SET title=?, summary=? WHERE id='aid1'", (title, json.dumps(summary)))

    set_content(title_prefix, {"overview": overview, "key_points": key_points})
    with patch(f"web.sync.sync_to_{platform}", side_effect=links) as create:
        assert sync_analysis("aid1", req, db_path) == {platform: links[0]}
        set_content(title_prefix + " extra title", {"overview": overview, "key_points": key_points})
        assert sync_analysis("aid1", req, db_path) == {platform: links[1]}
        set_content(title_prefix, {"overview": overview, "key_points": key_points + ["last batch"]})
        assert sync_analysis("aid1", req, db_path) == {platform: links[2]}
        set_content(title_prefix, {"overview": "New overview", "key_points": key_points})
        assert sync_analysis("aid1", req, db_path) == {platform: links[3]}
        set_content(title_prefix, {"key_points": key_points, "overview": overview, "other": "ignored"})
        assert sync_analysis("aid1", req, db_path) == {platform: links[0]}
        assert create.call_count == 4


@pytest.mark.parametrize("field, new_value", [
    ("notion_parent_id", "other-parent"), ("feishu_app_id", "other-app"), ("feishu_folder_token", "other-folder"),
])
def test_destination_and_record_isolation(field, new_value, db_path):
    platform = field.split("_")[0]
    req = SyncRequest(notion_api_key="key", notion_parent_id="parent") if platform == "notion" else SyncRequest(
        feishu_app_id="app", feishu_app_secret="secret",
    )
    links = [f"https://example.com/{platform}/page{i}" for i in (1, 2, 3)]
    with patch(f"web.sync.sync_to_{platform}", side_effect=links) as create:
        assert sync_analysis("aid1", req, db_path) == {platform: links[0]}
        assert sync_analysis("aid1", req.model_copy(update={field: new_value}), db_path) == {platform: links[1]}
        assert sync_analysis("aid2", req, db_path) == {platform: links[2]}
        assert create.call_count == 3


def test_invalid_success_placeholder_is_not_persisted(db_path):
    req = SyncRequest(notion_api_key="key", notion_parent_id="parent")
    url = "https://www.notion.so/page1"
    with patch("web.sync.sync_to_notion", side_effect=["Success", url]) as create:
        assert "errors" in sync_analysis("aid1", req, db_path)
        assert sync_analysis("aid1", req, db_path) == {"notion": url}
        assert create.call_count == 2


def test_invalid_notion_header_does_not_expose_credentials(db_path, caplog):
    req = SyncRequest(notion_api_key="key-with\ninvalid-newline", notion_parent_id="parent")
    with patch("urllib.request.urlopen", side_effect=ValueError(f"Invalid header: {req.notion_api_key!r}")):
        result = sync_analysis("aid1", req, db_path)
    assert result == {"errors": "Notion: Notion sync failed: invalid request"}
    assert "key-with" not in caplog.text
    with closing(sqlite3.connect(db_path)) as conn:
        assert "key-with" not in "\n".join(conn.iterdump())


def test_deleted_record_does_not_reuse_an_old_link_when_reimported(db_path):
    req = SyncRequest(notion_api_key="key", notion_parent_id="parent")
    urls = ["https://www.notion.so/page1", "https://www.notion.so/page2"]
    with patch("web.sync.sync_to_notion", side_effect=urls):
        assert sync_analysis("aid1", req, db_path) == {"notion": urls[0]}
        with closing(sqlite3.connect(db_path)) as conn, conn:
            title, summary = conn.execute("SELECT title, summary FROM analyses WHERE id='aid1'").fetchone()
            conn.execute("DELETE FROM analyses WHERE id='aid1'")
            assert conn.execute("SELECT count(*) FROM analysis_sync_links").fetchone() == (0,)
            conn.execute("INSERT INTO analyses (id, title, summary) VALUES ('aid1', ?, ?)", (title, summary))
        assert sync_analysis("aid1", req, db_path) == {"notion": urls[1]}


def test_concurrent_sync_reuses_first_success(db_path):
    req = SyncRequest(notion_api_key="key", notion_parent_id="parent")
    first_in_remote, second_requested, release_remote = Event(), Event(), Event()
    url = "https://www.notion.so/page1"

    def create(*args, **kwargs):
        first_in_remote.set()
        assert release_remote.wait(5), "test timed out"
        return url

    def sync_again():
        second_requested.set()
        return sync_analysis("aid1", req, db_path)

    with patch("web.sync.sync_to_notion", side_effect=create) as remote, ThreadPoolExecutor(2) as pool:
        first = pool.submit(sync_analysis, "aid1", req, db_path)
        try:
            assert first_in_remote.wait(5)
            second = pool.submit(sync_again)
            assert second_requested.wait(5)
            # No write transaction may be held by the first sync while its remote call is in flight.
            with closing(sqlite3.connect(db_path, timeout=0.2)) as conn, conn:
                conn.execute("UPDATE analyses SET plain_text='edited' WHERE id='aid2'")
        finally:
            release_remote.set()
        assert first.result(5) == second.result(5) == {"notion": url}
        remote.assert_called_once()
