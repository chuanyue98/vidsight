from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlencode, urlsplit

from web.sync.notes import Block, Note, encode, next_batch, note_parts
from web.sync.progress import AppendRejected, Progress

logger = logging.getLogger(__name__)
_BATCH_SIZE = 99
_KINDS = {
    "heading": "heading_1", "chapter": "heading_3", "text": "paragraph",
    "bullet": "bulleted_list_item", "todo": "to_do",
}


def normalize_notion_parent(parent_id: str) -> str:
    return parent_id.strip().replace("-", "").lower()


def render_notion_note(data: dict[str, Any]) -> Note:
    title, parts = note_parts(data, 2000)
    children = []
    for kind, text in parts:
        name = _KINDS[kind]
        value: Block = {"rich_text": [{"type": "text", "text": {"content": text}}]}
        if kind == "todo":
            value["checked"] = False
        children.append({"object": "block", "type": name, name: value})
    return title, children


def _signature(block: Block) -> tuple[str, str]:
    kind = block["type"]
    return kind, "".join(run["text"]["content"] for run in block[kind]["rich_text"])


def _request(headers: dict[str, str], method: str, path: str, body: Block | None = None) -> Block:
    req = urllib.request.Request(
        f"https://api.notion.com/v1/{path}", data=encode(body) if body is not None else None,
        headers=headers, method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            response = json.load(res)
    except ValueError as exc:
        if isinstance(exc, json.JSONDecodeError):
            raise RuntimeError("Notion sync failed: invalid response; a page may already exist") from exc
        # HTTP libraries can include the raw malformed Authorization header in errors.
        raise RuntimeError("Notion sync failed: invalid request") from exc
    if not isinstance(response, dict) or response.get("object") == "error":
        raise RuntimeError("Notion sync failed: invalid response; a page may already exist")
    return response


def _create(headers: dict[str, str], parent_id: str, title: str, batch: list[Block]) -> Block:
    def create_page(parent_type: str, title_property: str) -> Block:
        return _request(headers, "POST", "pages", {
            "parent": {parent_type: parent_id},
            "properties": {title_property: {"title": [{"text": {"content": title}}]}},
            "children": batch,
        })

    # Only a rejected CREATE can fall back. An append failure is never a
    # reason to create another page under a different parent type.
    try:
        return create_page("database_id", "Name")
    except urllib.error.HTTPError as exc:
        if exc.code not in (400, 404):
            raise
        exc.close()
        logger.info("Notion database parent rejected (HTTP %s); trying page parent", exc.code)
    return create_page("page_id", "title")


def _remote_children(headers: dict[str, str], path: str) -> Iterator[Block]:
    params = {"page_size": "100"}
    while True:
        page = _request(headers, "GET", f"{path}?{urlencode(params)}")
        results = page.get("results")
        if not isinstance(results, list) or type(page.get("has_more")) is not bool:
            raise RuntimeError("Notion cannot verify interrupted append")
        yield from results
        if not page["has_more"]:
            return
        cursor = page.get("next_cursor")
        if not results or not isinstance(cursor, str) or not cursor or cursor == params.get("start_cursor"):
            raise RuntimeError("Notion invalid pagination cursor")
        params["start_cursor"] = cursor


def sync_to_notion(
    data: dict[str, Any], api_key: str, parent_id: str,
    *, note: Note | None = None, progress: Progress | None = None,
) -> str:
    api_key = api_key.strip()
    parent_id = normalize_notion_parent(parent_id)
    if not api_key or not parent_id:
        raise ValueError("Notion credentials or parent ID missing")

    title, children = render_notion_note(data) if note is None else note
    progress = progress or Progress()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Notion-Version": "2022-06-28",
    }
    try:
        if not progress.url:
            first = next_batch(children, 0, _BATCH_SIZE)
            page = _create(headers, parent_id, title, first)
            url = page.get("url")
            parsed = urlsplit(url if isinstance(url, str) else "")
            if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
                raise RuntimeError("Notion create response missing a valid page URL; a page may already exist")
            page_id = page.get("id")
            if len(first) < len(children) and (
                not isinstance(page_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", page_id)
            ):
                raise RuntimeError("Notion page ID missing or invalid; a page may already exist")
            progress.url = url
            progress.remote_id = page_id if len(first) < len(children) else ""
            progress.checkpoint(len(first))

        path = f"blocks/{progress.remote_id}/children"
        progress.reconcile(children, _remote_children(headers, path), _signature)
        while progress.written < len(children):
            batch = next_batch(children, progress.written, _BATCH_SIZE)
            with progress.append(len(batch)):
                try:
                    response = _request(headers, "PATCH", path, {"children": batch})
                except urllib.error.HTTPError as exc:
                    if 400 <= exc.code < 500 and exc.code != 408:
                        exc.close()
                        raise AppendRejected(f"Notion append failed: HTTP {exc.code}") from exc
                    raise
                results = response.get("results")
                if (not isinstance(results, list) or len(results) != len(batch)
                        or any(not isinstance(item, dict) or item.get("object") == "error" for item in results)):
                    raise RuntimeError("Notion append failed: incomplete block receipt")
        return progress.url
    except urllib.error.HTTPError as exc:
        exc.close()
        raise RuntimeError(f"Notion sync failed: HTTP {exc.code}") from exc
    except OSError as exc:
        raise RuntimeError("Notion sync failed: request interrupted; a page may already exist") from exc
