"""Offline regression tests for full-note exports and durable append recovery."""

from __future__ import annotations

import io
import json
import sqlite3
import urllib.error
from contextlib import closing
from unittest.mock import patch

import pytest

from web.library import init_db, save_analysis_sync_link
from web.schemas import SyncRequest
from web.sync import _digest, sync_analysis
from web.sync.feishu import render_feishu_note
from web.sync.notion import render_notion_note, sync_to_notion

NOTION = SyncRequest(notion_api_key="key", notion_parent_id="parent")
FEISHU = SyncRequest(feishu_app_id="app", feishu_app_secret="secret")
PAGE = {"url": "https://notion.so/first", "id": "page-1"}
TOKEN = {"code": 0, "tenant_access_token": "private-access-token"}
DOC = {"code": 0, "data": {"document": {"document_id": "doc-1"}}}
DOC_URL = "https://open.feishu.cn/docx/doc-1"


def response(body):
    return io.BytesIO(json.dumps(body).encode())


def blocks(request):
    return json.loads(request.data)["children"]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "resume.sqlite"
    init_db(path)
    summary = {"overview": "intro", "key_points": [f"point {i}" for i in range(211)]}
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("INSERT INTO analyses(id, summary) VALUES ('n', ?)", (json.dumps(summary),))
    return path


def state(db):
    with closing(sqlite3.connect(db)) as conn:
        status = conn.execute("SELECT sync_status FROM analyses").fetchone()[0]
        links = conn.execute("SELECT COUNT(*) FROM analysis_sync_links").fetchone()[0]
        progress = conn.execute("SELECT remote_id, written, pending_end FROM analysis_sync_progress").fetchall()
        return status, links, progress


@pytest.mark.parametrize("render", [render_notion_note, render_feishu_note])
def test_every_section_preserves_unicode_and_whitespace(render):
    long = "汉" * 1999 + "\U00020000\n " + "字" * 2500
    title, children = render({
        "video": {"title": long},
        "summary": {
            "overview": long, "key_points": [long], "keywords": [long],
            "chapter_outline": [{"timestamp": "01:00", "title": long, "summary": long}],
            "action_items": [long],
        },
    })
    if render is render_notion_note:
        texts = [b[b["type"]]["rich_text"][0]["text"]["content"] for b in children]
        assert sum(b["type"] == "to_do" for b in children) == 1
    else:
        texts = [next(v for v in b.values() if isinstance(v, dict))["elements"][0]["text_run"]["content"]
                 for b in children]
        assert sum(b["block_type"] == 17 for b in children) == 1
    assert all(len(text.encode("utf-16-le")) <= 4000 for text in [title, *texts])
    assert (title + "".join(texts)).count(long) == 7


def test_notion_batches_respect_encoded_request_size():
    bodies = []

    def send(request, timeout):
        assert len(request.data) < 500_000
        bodies.append(blocks(request))
        return response(PAGE if len(bodies) == 1 else {"results": bodies[-1]})

    overview = "中" * 400_000
    with patch("urllib.request.urlopen", side_effect=send):
        sync_to_notion({"summary": {"overview": overview}}, "key", "parent")
    assert len(bodies[0]) < 99
    assert "".join(b["paragraph"]["rich_text"][0]["text"]["content"]
                   for batch in bodies for b in batch if b["type"] == "paragraph") == overview


def test_notion_rejected_append_resumes_exact_batch_after_reopen(db):
    with patch("urllib.request.urlopen") as send:
        send.side_effect = [
            response(PAGE), response({"results": [{"object": "block"}] * 99}),
            urllib.error.HTTPError("", 400, "rejected", {}, None),
        ]
        assert "400" in sync_analysis("n", NOTION, db)["errors"]
        assert state(db) == ("failed", 0, [("page-1", 198, None)])
        failed = send.call_args.args[0]
        assert send.call_count == 3
        init_db(db)
        send.reset_mock()
        send.side_effect = [response({"results": blocks(failed)})]
        assert sync_analysis("n", NOTION, db) == {"notion": PAGE["url"]}
        assert state(db) == ("success", 1, [])
        assert sync_analysis("n", NOTION, db) == {"notion": PAGE["url"]}
        send.assert_called_once()
        retried = send.call_args.args[0]
        assert retried.get_method() == "PATCH" and retried.full_url == failed.full_url
        assert blocks(retried) == blocks(failed) and len(blocks(retried)) == 16


def test_feishu_rejected_batch_resumes_without_recreating_or_replaying(db):
    with patch("urllib.request.urlopen") as send:
        send.side_effect = [response(v) for v in (TOKEN, DOC, {"code": 0}, {"code": 99})]
        assert "99" in sync_analysis("n", FEISHU, db)["errors"]
        assert state(db) == ("failed", 0, [("doc-1", 50, None)])
        failed = send.call_args.args[0]
        send.reset_mock()
        send.side_effect = [response(TOKEN), *(response({"code": 0}) for _ in range(4))]
        assert sync_analysis("n", FEISHU, db) == {"feishu": DOC_URL}
        batches = [blocks(call.args[0]) for call in send.call_args_list[1:]]
        assert [len(batch) for batch in batches] == [50, 50, 50, 14]
        assert batches[0] == blocks(failed)
        assert state(db) == ("success", 1, [])


def test_notion_lost_receipt_verifies_paginated_prefix_before_resuming(db):
    with patch("urllib.request.urlopen") as send:
        send.side_effect = [response(PAGE), TimeoutError()]
        assert "errors" in sync_analysis("n", NOTION, db)
        assert state(db) == ("failed", 0, [("page-1", 99, 198)])
        existing = [block for call in send.call_args_list for block in blocks(call.args[0])]
        send.reset_mock()
        send.side_effect = [
            response({"results": existing[:100], "has_more": True, "next_cursor": "cursor"}),
            response({"results": existing[100:], "has_more": False}),
            response({"results": [{"object": "block"}] * 16}),
        ]
        assert sync_analysis("n", NOTION, db) == {"notion": PAGE["url"]}
        first, second, append = [call.args[0] for call in send.call_args_list]
        assert first.get_method() == second.get_method() == "GET"
        assert "start_cursor=cursor" in second.full_url
        assert len(blocks(append)) == 16
        assert state(db) == ("success", 1, [])


def test_feishu_incomplete_receipt_checks_remote_edits_before_retry(db):
    with patch("urllib.request.urlopen") as send:
        send.side_effect = [response(v) for v in (TOKEN, DOC, {"code": 0, "data": {"children": []}})]
        assert "errors" in sync_analysis("n", FEISHU, db)
        existing = blocks(send.call_args.args[0])
        existing[1]["text"]["elements"][0]["text_run"]["content"] = "remote edit"
        send.reset_mock()
        send.side_effect = [response(TOKEN), response({"code": 0, "data": {"items": existing, "has_more": False}})]
        assert "errors" in sync_analysis("n", FEISHU, db)
        assert send.call_count == 2 and send.call_args.args[0].get_method() == "GET"
        assert state(db) == ("failed", 0, [("doc-1", 0, 50)])
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("DELETE FROM analyses WHERE id='n'")
            assert not conn.execute("SELECT * FROM analysis_sync_progress").fetchall()


def test_notion_missing_id_and_short_receipt_never_create_success_link(db):
    with patch("urllib.request.urlopen") as send:
        send.side_effect = [response({"url": PAGE["url"]})]
        assert "errors" in sync_analysis("n", NOTION, db)
        assert state(db) == ("failed", 0, [])
        send.side_effect = [response(PAGE), response({"results": []})]
        assert "errors" in sync_analysis("n", NOTION, db)
        assert state(db) == ("failed", 0, [("page-1", 99, 198)])


def test_local_link_failure_retries_commit_only(db):
    with patch("urllib.request.urlopen") as send:
        send.side_effect = [response(PAGE), *(response({"results": [{"object": "block"}] * n}) for n in (99, 16))]
        with patch("web.library.save_analysis_sync_link", side_effect=sqlite3.OperationalError()):
            assert "errors" in sync_analysis("n", NOTION, db)
        assert state(db) == ("failed", 0, [("page-1", 214, None)])
        send.reset_mock()
        assert sync_analysis("n", NOTION, db) == {"notion": PAGE["url"]}
        send.assert_not_called()
        assert state(db) == ("success", 1, [])


def test_v1_truncated_link_is_not_used_for_v2(db):
    # The current note could exactly match an old, silently truncated export.
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE analyses SET summary='{}'")
    old_hash = _digest((1, render_notion_note({})))
    save_analysis_sync_link("n", "notion", _digest(("parent",)), old_hash, "https://notion.so/old", db)
    with patch("urllib.request.urlopen", return_value=response(PAGE)) as send:
        assert sync_analysis("n", NOTION, db) == {"notion": PAGE["url"]}
        assert sync_analysis("n", NOTION, db) == {"notion": PAGE["url"]}
        send.assert_called_once()
    assert state(db) == ("success", 2, [])


def test_failed_version_is_isolated_and_can_be_resumed_after_edit_and_revert(db):
    with closing(sqlite3.connect(db)) as conn, conn:
        original = conn.execute("SELECT summary FROM analyses").fetchone()[0]
        with patch("urllib.request.urlopen") as send:
            send.side_effect = [response(PAGE), urllib.error.HTTPError("", 429, "busy", {}, None)]
            assert "errors" in sync_analysis("n", NOTION, db)
            conn.execute("UPDATE analyses SET summary='{}'")
            conn.commit()
            send.side_effect = [response({"url": "https://notion.so/other"})]
            assert sync_analysis("n", NOTION, db) == {"notion": "https://notion.so/other"}
            assert state(db) == ("success", 1, [("page-1", 99, None)])
            conn.execute("UPDATE analyses SET summary=?", (original,))
            conn.commit()
            send.side_effect = [response({"results": [{"object": "block"}] * n}) for n in (99, 16)]
            assert sync_analysis("n", NOTION, db) == {"notion": PAGE["url"]}
            assert state(db) == ("success", 2, [])


def test_concurrent_summary_edit_never_returns_stale_success(db):
    def create(*args, **kwargs):
        with closing(sqlite3.connect(db, timeout=0.2)) as conn, conn:
            conn.execute("UPDATE analyses SET summary='{}' WHERE id='n'")
        return PAGE["url"]

    with patch("web.sync.sync_to_notion", side_effect=create):
        assert set(sync_analysis("n", NOTION, db)) == {"errors"}
    assert state(db) == ("stale", 1, [])
