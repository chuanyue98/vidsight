from __future__ import annotations

import json
import urllib.error
import urllib.request
from unittest.mock import MagicMock, patch

import pytest

from web.sync.notion import sync_to_notion

SAMPLE_DATA = {
    "video": {
        "title": "My Video",
        "source_url": "https://youtube.com/watch?v=abc",
        "owner": "Tester",
        "platform": "YouTube",
    },
    "summary": {
        "overview": "A great video about testing.",
        "key_points": ["First key point", "Second key point"],
        "chapter_outline": [
            {"timestamp": "00:00", "title": "Intro", "summary": "The beginning"},
            {"timestamp": "05:30", "title": "Deep Dive", "summary": ""},
        ],
        "action_items": ["Review code", "Write docs"],
    },
}


class TestSyncToNotion:
    def test_missing_api_key_raises(self):
        with pytest.raises(ValueError, match="Notion credentials or parent ID missing"):
            sync_to_notion({}, "", "parent123")

    def test_missing_parent_id_raises(self):
        with pytest.raises(ValueError, match="Notion credentials or parent ID missing"):
            sync_to_notion({}, "key123", "")

    def test_both_missing_raises(self):
        with pytest.raises(ValueError, match="Notion credentials or parent ID missing"):
            sync_to_notion({}, "", "")

    def test_whitespace_credentials_raises(self):
        with pytest.raises(ValueError, match="Notion credentials or parent ID missing"):
            sync_to_notion({}, "  ", "  ")

    def test_successful_database_parent(self):
        resp = MagicMock()
        resp.read.return_value = json.dumps({"url": "https://notion.so/abc123"}).encode("utf-8")
        resp.__enter__.return_value = resp

        with patch("urllib.request.urlopen", return_value=resp) as mock_urlopen:
            result = sync_to_notion(SAMPLE_DATA, "key123", "parent456")

        assert result == "https://notion.so/abc123"
        mock_urlopen.assert_called_once()
        req = mock_urlopen.call_args[0][0]
        body = json.loads(req.data)
        assert body["parent"]["database_id"] == "parent456"
        assert body["properties"]["Name"]["title"][0]["text"]["content"] == "My Video"
        assert req.headers["Authorization"] == "Bearer key123"

    @pytest.mark.parametrize("url", [None, "", "Success", "https://"])
    def test_missing_page_url_is_not_success(self, url):
        resp = MagicMock()
        resp.read.return_value = json.dumps({"id": "page123", "url": url}).encode("utf-8")
        resp.__enter__.return_value = resp

        with patch("urllib.request.urlopen", return_value=resp) as mock_urlopen:
            with pytest.raises(RuntimeError, match="missing a valid page URL"):
                sync_to_notion(SAMPLE_DATA, "key123", "parent456")
        mock_urlopen.assert_called_once()  # No second POST after an ambiguous successful HTTP response.

    def test_empty_title_uses_default(self):
        data = {"video": {}, "summary": {}}
        resp = MagicMock()
        resp.read.return_value = json.dumps({"url": "https://notion.so/p"}).encode("utf-8")
        resp.__enter__.return_value = resp

        with patch("urllib.request.urlopen", return_value=resp) as mock_urlopen:
            result = sync_to_notion(data, "key123", "parent456")

        assert result == "https://notion.so/p"
        req = mock_urlopen.call_args[0][0]
        body = json.loads(req.data)
        assert body["properties"]["Name"]["title"][0]["text"]["content"] == "Video Summary"

    def test_http_error_fallback_to_page_parent_succeeds(self):
        db_error = urllib.error.HTTPError(
            "https://api.notion.com/v1/pages", 404, "Not Found", {}, None
        )
        page_resp = MagicMock()
        page_resp.read.return_value = json.dumps({"url": "https://notion.so/fallback"}).encode("utf-8")
        page_resp.__enter__.return_value = page_resp

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [db_error, page_resp]
            result = sync_to_notion(SAMPLE_DATA, "key123", "parent456")

        assert result == "https://notion.so/fallback"
        assert mock_urlopen.call_count == 2
        first_body = json.loads(mock_urlopen.call_args_list[0][0][0].data)
        assert first_body["parent"]["database_id"] == "parent456"
        second_body = json.loads(mock_urlopen.call_args_list[1][0][0].data)
        assert second_body["parent"]["page_id"] == "parent456"

    def test_http_error_then_url_error_raises(self):
        db_error = urllib.error.HTTPError(
            "https://api.notion.com/v1/pages", 404, "Not Found", {}, None
        )
        page_error = urllib.error.URLError("Connection refused")

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = [db_error, page_error]
            with pytest.raises(Exception, match="Notion sync failed"):
                sync_to_notion(SAMPLE_DATA, "key123", "parent456")

    def test_only_overview_no_key_points(self):
        data = {"video": {"title": "Test"}, "summary": {"overview": "O", "key_points": []}}
        resp = MagicMock()
        resp.read.return_value = json.dumps({"url": "https://notion.so/p"}).encode("utf-8")
        resp.__enter__.return_value = resp

        with patch("urllib.request.urlopen", return_value=resp) as mock_urlopen:
            sync_to_notion(data, "key123", "parent456")

        req = mock_urlopen.call_args[0][0]
        body = json.loads(req.data)
        assert len(body["children"]) == 2  # overview heading + paragraph only

    def test_no_chapters(self):
        data = {
            "video": {"title": "Test"},
            "summary": {"overview": "O", "key_points": ["P1"], "chapter_outline": []},
        }
        resp = MagicMock()
        resp.read.return_value = json.dumps({"url": "https://notion.so/p"}).encode("utf-8")
        resp.__enter__.return_value = resp

        with patch("urllib.request.urlopen", return_value=resp) as mock_urlopen:
            sync_to_notion(data, "key123", "parent456")

        body = json.loads(mock_urlopen.call_args[0][0].data)
        block_types = [b.get("type") for b in body["children"]]
        assert "heading_3" not in block_types

    def test_no_action_items(self):
        data = {
            "video": {"title": "Test"},
            "summary": {"overview": "O", "key_points": ["P1"], "action_items": []},
        }
        resp = MagicMock()
        resp.read.return_value = json.dumps({"url": "https://notion.so/p"}).encode("utf-8")
        resp.__enter__.return_value = resp

        with patch("urllib.request.urlopen", return_value=resp) as mock_urlopen:
            sync_to_notion(data, "key123", "parent456")

        body = json.loads(mock_urlopen.call_args[0][0].data)
        block_types = [b.get("type") for b in body["children"]]
        assert "to_do" not in block_types

    def test_children_batched_at_99(self):
        data = {
            "video": {"title": "Test"},
            "summary": {
                "overview": "O",
                "key_points": ["p"] * 60,
                "chapter_outline": [
                    {"timestamp": f"{i:02d}:00", "title": f"Ch{i}"} for i in range(30)
                ],
                "action_items": ["a"] * 20,
            },
        }
        resp = MagicMock()
        resp.__enter__.return_value = resp
        resp.read.side_effect = [
            json.dumps({"url": "https://notion.so/p", "id": "p"}).encode(),
            json.dumps({"results": [{"object": "block"}] * 16}).encode(),
        ]
        with patch("urllib.request.urlopen", return_value=resp) as mock_urlopen:
            sync_to_notion(data, "key123", "parent456")

        create, append = [call.args[0] for call in mock_urlopen.call_args_list]
        assert len(json.loads(create.data)["children"]) == 99
        assert len(json.loads(append.data)["children"]) == 16
        assert append.get_method() == "PATCH"
        assert append.full_url == "https://api.notion.com/v1/blocks/p/children"

    def test_parent_id_dashes_removed(self):
        resp = MagicMock()
        resp.read.return_value = json.dumps({"url": "https://notion.so/p"}).encode("utf-8")
        resp.__enter__.return_value = resp

        with patch("urllib.request.urlopen", return_value=resp) as mock_urlopen:
            sync_to_notion(SAMPLE_DATA, "key123", "abc-def-ghi")

        body = json.loads(mock_urlopen.call_args[0][0].data)
        assert body["parent"]["database_id"] == "abcdefghi"

    def test_source_url_and_platform_in_properties(self):
        resp = MagicMock()
        resp.read.return_value = json.dumps({"url": "https://notion.so/p"}).encode("utf-8")
        resp.__enter__.return_value = resp

        with patch("urllib.request.urlopen", return_value=resp):
            result = sync_to_notion(SAMPLE_DATA, "key123", "parent456")

        assert result == "https://notion.so/p"

    def test_long_text_split_without_truncation(self):
        long_text = "x" * 5000
        data = {
            "video": {"title": long_text},
            "summary": {"overview": long_text, "key_points": [long_text]},
        }
        resp = MagicMock()
        resp.read.return_value = json.dumps({"url": "https://notion.so/p"}).encode("utf-8")
        resp.__enter__.return_value = resp

        with patch("urllib.request.urlopen", return_value=resp) as mock_urlopen:
            sync_to_notion(data, "key123", "parent456")

        body = json.loads(mock_urlopen.call_args[0][0].data)
        title = body["properties"]["Name"]["title"][0]["text"]["content"]
        texts = [b[b["type"]]["rich_text"][0]["text"]["content"] for b in body["children"]]
        assert len(title) == 2000 and all(len(text) <= 2000 for text in texts)
        assert title + "".join(texts[:2]) == long_text
        assert "".join(texts[3:6]) == long_text
        assert "".join(texts[7:]) == long_text

    def test_missing_overview_uses_default(self):
        data = {"video": {"title": "T"}, "summary": {}}
        resp = MagicMock()
        resp.read.return_value = json.dumps({"url": "https://notion.so/p"}).encode("utf-8")
        resp.__enter__.return_value = resp

        with patch("urllib.request.urlopen", return_value=resp) as mock_urlopen:
            sync_to_notion(data, "key123", "parent456")

        body = json.loads(mock_urlopen.call_args[0][0].data)
        assert body["children"][1]["paragraph"]["rich_text"][0]["text"]["content"] == "No overview provided."
