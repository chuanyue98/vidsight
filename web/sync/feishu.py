from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlencode

from web.sync.notes import Block, Note, encode, next_batch, note_parts
from web.sync.progress import AppendRejected, Progress

_KINDS = {
    "heading": (3, "heading1"), "chapter": (5, "heading3"), "text": (2, "text"),
    "bullet": (12, "bullet"), "todo": (17, "todo"),
}
_NAMES = dict(_KINDS.values())


def render_feishu_note(data: dict[str, Any]) -> Note:
    title, parts = note_parts(data, 800)
    children = []
    for kind, text in parts:
        block_type, name = _KINDS[kind]
        value: Block = {"elements": [{"text_run": {"content": text, "text_element_style": {}}}]}
        if kind == "todo":
            value["style"] = {"done": False}
        children.append({"block_type": block_type, name: value})
    return title, children


def _signature(block: Block) -> tuple[int, str]:
    kind = block["block_type"]
    runs = block[_NAMES[kind]]["elements"]
    return kind, "".join(run["text_run"]["content"] for run in runs)


def _request(
    path: str, body: Block | None, error: str, *, token: str | None = None, timeout: int = 15,
) -> Block:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"https://open.feishu.cn/open-apis/{path}",
        data=encode(body) if body is not None else None,
        headers=headers,
        method="POST" if body is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            response = json.load(res)
    except urllib.error.HTTPError as exc:
        exc.close()
        if 400 <= exc.code < 500 and exc.code != 408:
            raise AppendRejected(f"{error}: HTTP {exc.code}") from exc
        raise RuntimeError(f"{error}: HTTP {exc.code}") from exc
    except OSError as exc:
        raise RuntimeError(f"{error}: request interrupted") from exc
    except ValueError as exc:
        raise RuntimeError(f"{error}: invalid response") from exc
    if not isinstance(response, dict):
        raise RuntimeError(f"{error}: invalid response")
    return response


def _api_code(response: Block) -> str:
    # Remote free-text errors can contain input values; the caller stores errors locally.
    code = response.get("code")
    return str(code) if type(code) is int else "unknown"


def _remote_children(path: str, token: str) -> Iterator[Block]:
    params = {"page_size": "100"}
    error = "Feishu cannot verify interrupted append"
    while True:
        response = _request(f"{path}?{urlencode(params)}", None, error, token=token)
        data = response.get("data")
        if _api_code(response) != "0" or not isinstance(data, dict):
            raise RuntimeError(error)
        items = data.get("items")
        if not isinstance(items, list) or type(data.get("has_more")) is not bool:
            raise RuntimeError(error)
        yield from items
        if not data["has_more"]:
            return
        cursor = data.get("page_token")
        if not items or not isinstance(cursor, str) or not cursor or cursor == params.get("page_token"):
            raise RuntimeError("Feishu invalid pagination cursor")
        params["page_token"] = cursor


def sync_to_feishu(
    data: dict[str, Any], app_id: str, app_secret: str, folder_token: str | None = None,
    *, note: Note | None = None, progress: Progress | None = None,
) -> str:
    app_id = app_id.strip()
    app_secret = app_secret.strip()
    if not app_id or not app_secret:
        raise ValueError("Feishu credentials missing")

    title, children = render_feishu_note(data) if note is None else note
    progress = progress or Progress()
    if progress.url and progress.written == len(children):
        return progress.url
    token_response = _request(
        "auth/v3/tenant_access_token/internal", {"app_id": app_id, "app_secret": app_secret},
        "Feishu authentication failed", timeout=10,
    )
    token = token_response.get("tenant_access_token")
    if (("code" in token_response and _api_code(token_response) != "0")
            or not isinstance(token, str) or not token.strip()):
        raise RuntimeError(f"Failed to retrieve tenant_access_token (code {_api_code(token_response)})")

    documents_path = "docx/v1/documents"
    if not progress.remote_id:
        create_body = {"title": title}
        if folder_token and folder_token.strip():
            create_body["folder_token"] = folder_token.strip()
        response = _request(
            documents_path, create_body, "Feishu document creation failed (document may already exist)",
            token=token,
        )
        if _api_code(response) != "0":
            raise RuntimeError(f"Failed to create document (code {_api_code(response)})")
        payload = response.get("data")
        document = payload.get("document") if isinstance(payload, dict) else None
        doc_id = document.get("document_id") if isinstance(document, dict) else None
        if not isinstance(doc_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", doc_id):
            raise RuntimeError("document_id missing from response or invalid; a document may already exist")
        progress.remote_id = doc_id
        # Docx returns an ID; resolving a tenant-specific URL needs Drive permissions.
        progress.url = f"https://open.feishu.cn/docx/{doc_id}"
        progress.checkpoint(0)

    doc_id = progress.remote_id
    path = f"{documents_path}/{doc_id}/blocks/{doc_id}/children"
    progress.reconcile(children, _remote_children(path, token), _signature)
    while progress.written < len(children):
        batch = next_batch(children, progress.written, 50)
        with progress.append(len(batch)):
            response = _request(
                path, {"index": -1, "children": batch},
                "Feishu block append failed (document may already exist)", token=token,
            )
            code = _api_code(response)
            if code == "unknown":
                raise RuntimeError("Feishu block append failed: missing response code")
            if code != "0":
                raise AppendRejected(f"Failed to append blocks (code {code}); document may already exist")
            if "data" in response:
                data = response["data"]
                receipt = data.get("children") if isinstance(data, dict) else None
                if (not isinstance(receipt, list) or len(receipt) != len(batch)
                        or not all(isinstance(child, dict) for child in receipt)):
                    raise RuntimeError("Feishu append failed: incomplete block receipt")
    return progress.url
