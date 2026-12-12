"""Keep analysis credentials and private source links out of job history."""

from __future__ import annotations

import hashlib
import os
import re
import urllib.parse
from pathlib import PureWindowsPath
from typing import Any

from web.schemas import AnalyzeRequest

_SECRET_FIELDS = (
    "api_key", "asr_api_key", "notion_api_key", "feishu_app_secret", "feishu_folder_token",
    "zhihu_cookies",
)
_PRIVATE_PARAM = re.compile(r"token|secret|key|auth|signature|password|cookie|^sig$", re.I)
_PRIVATE_TEXT = re.compile(
    r"https?://\S+|\b(?:authorization|cookie|bearer|api[_-]?key|token|secret|password)"
    r"[\"']?\s*[:= ]\s*.*|\bsk-[a-z0-9_-]{8,}",
    re.I,
)


def request_fingerprint(config: AnalyzeRequest, upload_id: str | None) -> str:
    # Compare the complete execution config (including credentials) without
    # retaining it as a dictionary key or joining different clients' jobs.
    digest = hashlib.sha256(config.model_dump_json().encode())
    if upload_id is not None:
        digest.update(b"\0local\0" + upload_id.encode())
    return digest.hexdigest()


def can_keep_for_retry(config: AnalyzeRequest) -> bool:
    # Never silently switch a request with a client key to the server key.
    if any(getattr(config, field) for field in _SECRET_FIELDS):
        return False
    try:
        for value in (config.url, config.api_base, config.asr_api_base):
            parsed = urllib.parse.urlsplit(value)
            if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
                return False
            if parsed.fragment or any(_PRIVATE_PARAM.search(k) for k, _ in urllib.parse.parse_qsl(parsed.query)):
                return False
    except ValueError:
        return False
    return True


def public_text(text: str, config: AnalyzeRequest | None = None) -> str:
    if config is not None:
        values = [getattr(config, field) for field in _SECRET_FIELDS]
        values.extend((config.effective_api_key(), config.effective_asr_api_key()))
        for value in values:
            if value.strip():
                text = text.replace(value.strip(), "[已隐藏]")
    token = os.getenv("VIDSIGHT_AGENT_TOKEN", "").strip()
    if token:
        text = text.replace(token, "[已隐藏]")
    return _PRIVATE_TEXT.sub("[已隐藏]", text)[:512]


def job_label(config: AnalyzeRequest, local: bool) -> str:
    if local:
        label = PureWindowsPath(config.url).name or "本地文件"
    else:
        try:
            label = urllib.parse.urlsplit(config.url).hostname or "链接分析"
        except ValueError:
            label = "链接分析"
    return public_text(label, config)


def public_video(video: dict[str, Any], config: AnalyzeRequest | None = None) -> dict[str, Any]:
    # Raw extractor metadata may include signed URLs, cookies and headers.
    return {
        key: public_text(value, config) if isinstance(value, str) else value
        for key, value in video.items()
        if key in ("id", "title", "owner", "author", "duration", "platform", "source", "content_type", "external_id")
        and (value is None or isinstance(value, (str, int, float)))
    }
