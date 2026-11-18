"""Per-site content extractors. Each module exposes match(url) and extract(url)."""

from __future__ import annotations

import json
import re
from typing import Callable, Optional

_SCRIPT_END_RE = re.compile(r"</script\s*>", re.I)


def extract_script_json(
    html: str,
    prefix_pattern: str,
    raw_processor: Optional[Callable[[str], str]] = None,
) -> Optional[object]:
    """Extract a JSON payload embedded inside a ``<script>`` tag.

    Uses ``JSONDecoder.raw_decode`` directly when no post-processing is needed,
    falling back to ``</script>`` boundary slices when a ``raw_processor``
    must clean non-JSON tokens before parsing (handling embedded
    ``</script>`` literals inside article content).
    """
    decoder = json.JSONDecoder()
    for prefix_match in re.finditer(prefix_pattern, html):
        body_start = prefix_match.end()
        if raw_processor is None:
            candidate = html[body_start:].lstrip()
            try:
                value, _ = decoder.raw_decode(candidate)
                return value
            except json.JSONDecodeError:
                continue
        for stop in _SCRIPT_END_RE.finditer(html, body_start):
            raw = html[body_start : stop.start()].strip().rstrip(";")
            raw = raw_processor(raw)
            try:
                value, _ = decoder.raw_decode(raw.lstrip())
                return value
            except json.JSONDecodeError:
                continue
    return None
