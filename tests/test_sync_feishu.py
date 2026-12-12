from __future__ import annotations

import json
import urllib.request
from unittest.mock import MagicMock, patch

import pytest

from web.sync.feishu import sync_to_feishu

SAMPLE_DATA = {
    "video": {"title": "My Video"},
    "summary": {
        "overview": "A great video.",
        "key_points": ["Key point 1", "Key point 2"],
        "chapter_outline": [
            {"timestamp": "00:00", "title": "Intro", "summary": "Beginning"},
            {"timestamp": "10:00", "title": "Middle", "summary": ""},
        ],
        "action_items": ["Do X", "Do Y"],
    },
}


def _mock_response(data: dict) -> MagicMock:
    resp = MagicMock()
    resp.__enter__.return_value = resp
    resp.read.return_value = json.dumps(data).encode("utf-8")
    return resp


class TestSyncToFeishu:
    def test_missing_app_id_raises(self):
        with pytest.raises(ValueError, match="Feishu credentials missing"):
            sync_to_feishu({}, "", "secret")

    def test_missing_app_secret_raises(self):
        with pytest.raises(ValueError, match="Feishu credentials missing"):
            sync_to_feishu({}, "appid", "")

    def test_both_missing_raises(self):
        with pytest.raises(ValueError, match="Feishu credentials missing"):
            sync_to_feishu({}, "", "")

    def test_whitespace_credentials_raises(self):
        with pytest.raises(ValueError, match="Feishu credentials missing"):
            sync_to_feishu({}, "  ", "  ")

    def test_successful_sync(self):
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc123"}}}
        )
        append_resp = _mock_response({"code": 0})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_resp]
            result = sync_to_feishu(SAMPLE_DATA, "appid", "secret")

        assert result == "https://open.feishu.cn/docx/doc123"
        assert mock_urlopen.call_count == 3
        auth, create, append = [call.args[0] for call in mock_urlopen.call_args_list]
        assert auth.full_url == "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
        assert create.full_url == "https://open.feishu.cn/open-apis/docx/v1/documents"
        assert append.full_url == f"{create.full_url}/doc123/blocks/doc123/children"
        assert [request.get_method() for request in (auth, create, append)] == ["POST"] * 3
        assert append.get_header("Authorization") == "Bearer token123"

    def test_successful_sync_with_folder_token(self):
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc456"}}}
        )
        append_resp = _mock_response({"code": 0})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_resp]
            result = sync_to_feishu(SAMPLE_DATA, "appid", "secret", folder_token="ftok123")

        assert result == "https://open.feishu.cn/docx/doc456"
        create_req = mock_urlopen.call_args_list[1][0][0]
        create_body = json.loads(create_req.data)
        assert create_body["folder_token"] == "ftok123"

    def test_empty_folder_token_not_included(self):
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc789"}}}
        )
        append_resp = _mock_response({"code": 0})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_resp]
            result = sync_to_feishu(SAMPLE_DATA, "appid", "secret", folder_token="")

        assert result == "https://open.feishu.cn/docx/doc789"
        create_req = mock_urlopen.call_args_list[1][0][0]
        create_body = json.loads(create_req.data)
        assert "folder_token" not in create_body

    def test_none_folder_token_not_included(self):
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc000"}}}
        )
        append_resp = _mock_response({"code": 0})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_resp]
            result = sync_to_feishu(SAMPLE_DATA, "appid", "secret")

        assert result == "https://open.feishu.cn/docx/doc000"
        create_req = mock_urlopen.call_args_list[1][0][0]
        create_body = json.loads(create_req.data)
        assert "folder_token" not in create_body

    def test_auth_missing_token_raises(self):
        token_resp = _mock_response({"msg": "invalid credentials"})
        with patch("urllib.request.urlopen", return_value=token_resp):
            with pytest.raises(Exception, match="Failed to retrieve tenant_access_token"):
                sync_to_feishu(SAMPLE_DATA, "appid", "secret")

    def test_auth_http_error_raises(self):
        error = urllib.error.URLError("Connection error")
        with patch("urllib.request.urlopen", side_effect=error):
            with pytest.raises(Exception, match="Feishu authentication failed"):
                sync_to_feishu(SAMPLE_DATA, "appid", "secret")

    def test_document_creation_error_code_raises(self):
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response({"code": 10001, "msg": "bad request"})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp]
            with pytest.raises(Exception, match="Failed to create document"):
                sync_to_feishu(SAMPLE_DATA, "appid", "secret")

    def test_document_creation_missing_id_raises(self):
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {}}}
        )

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp]
            with pytest.raises(Exception, match="document_id missing from response"):
                sync_to_feishu(SAMPLE_DATA, "appid", "secret")

    def test_block_append_error_code_raises(self):
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc123"}}}
        )
        append_resp = _mock_response({"code": 20001, "msg": "block error"})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_resp]
            with pytest.raises(Exception, match="Failed to append blocks"):
                sync_to_feishu(SAMPLE_DATA, "appid", "secret")

    def test_block_append_http_error_raises(self):
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc123"}}}
        )
        append_error = urllib.error.URLError("Timeout")

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_error]
            with pytest.raises(Exception, match="Feishu block append failed"):
                sync_to_feishu(SAMPLE_DATA, "appid", "secret")

    def test_verify_block_content_types(self):
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc123"}}}
        )
        append_resp = _mock_response({"code": 0})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_resp]
            sync_to_feishu(SAMPLE_DATA, "appid", "secret")

        append_req = mock_urlopen.call_args_list[2][0][0]
        append_body = json.loads(append_req.data)
        children = append_body["children"]

        block_types = [b["block_type"] for b in children]
        assert 3 in block_types  # headings
        assert 2 in block_types  # text / paragraph
        assert 12 in block_types  # bullet
        assert 5 in block_types  # heading3 (chapters)
        assert 17 in block_types  # todo (action items)

    def test_no_key_points_skips_highlights(self):
        data = {"video": {"title": "T"}, "summary": {"overview": "O", "key_points": []}}
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc123"}}}
        )
        append_resp = _mock_response({"code": 0})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_resp]
            sync_to_feishu(data, "appid", "secret")

        append_body = json.loads(
            mock_urlopen.call_args_list[2][0][0].data
        )
        block_types = [b["block_type"] for b in append_body["children"]]
        assert 12 not in block_types

    def test_no_chapters_skips_outline(self):
        data = {"video": {"title": "T"}, "summary": {"overview": "O", "key_points": ["P"], "chapter_outline": []}}
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc123"}}}
        )
        append_resp = _mock_response({"code": 0})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_resp]
            sync_to_feishu(data, "appid", "secret")

        append_body = json.loads(
            mock_urlopen.call_args_list[2][0][0].data
        )
        block_types = [b["block_type"] for b in append_body["children"]]
        assert 5 not in block_types

    def test_no_action_items_skips_action_block(self):
        data = {"video": {"title": "T"}, "summary": {"overview": "O", "key_points": ["P"], "action_items": []}}
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc123"}}}
        )
        append_resp = _mock_response({"code": 0})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_resp]
            sync_to_feishu(data, "appid", "secret")

        append_body = json.loads(
            mock_urlopen.call_args_list[2][0][0].data
        )
        block_types = [b["block_type"] for b in append_body["children"]]
        assert 17 not in block_types

    def test_default_overview_when_missing(self):
        data = {"video": {"title": "T"}, "summary": {}}
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc123"}}}
        )
        append_resp = _mock_response({"code": 0})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_resp]
            sync_to_feishu(data, "appid", "secret")

        append_body = json.loads(
            mock_urlopen.call_args_list[2][0][0].data
        )
        assert append_body["children"][1]["text"]["elements"][0]["text_run"]["content"] == "No overview provided."

    def test_title_truncated_to_800_chars(self):
        long_title = "x" * 1000
        data = {"video": {"title": long_title}, "summary": {"overview": "O"}}
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc999"}}}
        )
        append_resp = _mock_response({"code": 0})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_resp]
            sync_to_feishu(data, "appid", "secret")

        create_req = mock_urlopen.call_args_list[1][0][0]
        create_body = json.loads(create_req.data)
        assert len(create_body["title"]) == 800

    def test_children_batched_at_50_blocks(self):
        data = {
            "video": {"title": "T"},
            "summary": {
                "overview": "O",
                "key_points": [f"p{i}" for i in range(30)],
                "chapter_outline": [
                    {"timestamp": f"{i:02d}:00", "title": f"Ch{i}"} for i in range(30)
                ],
                "action_items": [f"a{i}" for i in range(20)],
            },
        }
        token_resp = _mock_response({"tenant_access_token": "token123"})
        create_resp = _mock_response(
            {"code": 0, "data": {"document": {"document_id": "doc555"}}}
        )
        append_resp = _mock_response({"code": 0})

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [token_resp, create_resp, append_resp, append_resp]
            sync_to_feishu(data, "appid", "secret")

        batches = [json.loads(call.args[0].data) for call in mock_urlopen.call_args_list[2:]]
        assert [len(batch["children"]) for batch in batches] == [50, 35]
        assert all(batch["index"] == -1 for batch in batches)
        assert batches[-1]["children"][-1]["todo"]["elements"][0]["text_run"]["content"] == "a19"
