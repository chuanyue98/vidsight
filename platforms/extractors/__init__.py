"""Per-site content extractors. Each module exposes match(url) and extract(url)."""
import json
import re
from typing import Callable, Optional


def extract_script_json(
    html: str,
    prefix_pattern: str,
    raw_processor: Optional[Callable[[str], str]] = None,
) -> Optional[object]:
    """Extract a JSON payload embedded inside a ``<script>`` tag.

    The naive ``prefix + (.*?)</script>`` regex stops at the first
    ``</script>``, which breaks when the JSON payload itself contains
    the literal string ``</script>`` (e.g. inside article content).
    We iterate over every ``</script>`` boundary after the prefix and
    return the first payload that parses as JSON, so embedded
    ``</script>`` literals are handled correctly.
    """
    for prefix_match in re.finditer(prefix_pattern, html):
        body_start = prefix_match.end()
        for stop in re.finditer(r"</script\s*>", html[body_start:], re.I):
            raw = html[body_start: body_start + stop.start()].strip().rstrip(";")
            if raw_processor is not None:
                raw = raw_processor(raw)
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                continue
    return None
