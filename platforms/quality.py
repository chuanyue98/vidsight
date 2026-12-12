"""Evaluate the evidence returned by an adapter, without fetching any media.

A status describes the next usable input, never a guarantee of completeness or
playability. Only explicit adapter signals can deny access. Titles, URLs, body
keywords and text length are not evidence of a preview or restriction.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from core.platform_errors import PlatformError

from .base import ContentItem

_RESTRICTIONS = (
    "verification_required", "login_required", "session_required", "access_denied", "rate_limited",
)


@dataclass(frozen=True)
class ExtractionQuality:
    status: Literal["text", "images", "needs_asr", "preview_only", "restricted", "empty", "unknown"]
    error_code: str | None = None


def stops_fallback(error: Exception) -> bool:
    """A typed refusal is final even when another general adapter matches."""
    return isinstance(error, PlatformError) and error.code in ("preview_only", *_RESTRICTIONS)


def _nonblank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def assess_quality(item: ContentItem) -> ExtractionQuality:
    """Inspect structured metadata and extracted content, leaving the item intact."""
    metadata = item.info.metadata or {}
    code = metadata.get("error_code")
    if code == "preview_only" or any(
        metadata.get(key) is True for key in ("preview_only", "is_preview")
    ):
        return ExtractionQuality("preview_only", "preview_only")
    for reason in _RESTRICTIONS:
        if code == reason or metadata.get(reason) is True:
            return ExtractionQuality("restricted", reason)
    if metadata.get("restricted") is True:
        return ExtractionQuality("restricted", "access_denied")
    if code == "empty_content" or metadata.get("description_only") is True:
        return ExtractionQuality("empty", "empty_content")

    if any(_nonblank(line.text) for line in item.transcript or ()):
        return ExtractionQuality("text")
    # Podcast show notes and covers do not substitute for a transcript. Conversely,
    # many article adapters copy the page URL to media_url for archiving.
    if item.info.content_type in ("video", "audio") and _nonblank(item.media_url):
        return ExtractionQuality("needs_asr")
    blocks = item.blocks or ()
    if any(
        block.get("type") in ("text", "code", "quote", "ocr_text") and _nonblank(block.get("text"))
        for block in blocks
    ):
        return ExtractionQuality("text")
    if any(_nonblank(url) for url in item.images or ()) or any(
        block.get("type") == "image" and _nonblank(block.get("src")) for block in blocks
    ):
        return ExtractionQuality("images")
    return ExtractionQuality("unknown")


def validate_content(item: ContentItem) -> ContentItem:
    """Apply the public resolution policy without changing the ContentItem API."""
    quality = assess_quality(item)
    if quality.error_code:
        raise PlatformError(quality.error_code)
    if quality.status == "needs_asr":
        item.requires_asr = True
    return item
