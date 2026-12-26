"""Locate a retrieved passage in the exact revision used to build it."""
from __future__ import annotations

import hashlib
import json
import math


def revision(text: str | None, lines_json: str | None) -> str:
    # A line can keep the same text while its time range changes.
    data = json.dumps([text, lines_json], ensure_ascii=False)
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def anchors(text: str, lines_json: str | None):
    try:
        lines = json.loads(lines_json or '[]')
    except (ValueError, TypeError):
        return []
    if not isinstance(lines, list) or not all(isinstance(line, dict) and isinstance(line.get('text'), str) for line in lines):
        return []
    joined = '\n'.join(line['text'] for line in lines)
    if joined.strip() != text:
        return []  # Legacy or edited text without a provable line mapping.
    pos = len(joined.lstrip()) - len(joined)
    result = []
    for index, line in enumerate(lines):
        start, end = line.get('start'), line.get('end')
        if (line['text'].strip() and type(start) in (int, float) and type(end) in (int, float)
                and 0 <= start < end <= 10**9 and math.isfinite(start) and math.isfinite(end)):
            result.append((pos, pos + len(line['text']), index, start))
        pos += len(line['text']) + 1
    return result


def locate(item: dict, question: str, digest: str, indexed: list[tuple]) -> dict:
    start = item['offset']
    end = start + len(item['excerpt'])
    # Prefer an actual question match in this excerpt. Never search the whole
    # record (a repeated sentence may be present at a different timestamp).
    import re

    hit = re.search(re.escape(question.strip()), item['excerpt'], re.IGNORECASE) if question.strip() else None
    aim_start, aim_end = (start + hit.start(), start + hit.end()) if hit else (start, end)
    location = {'revision': digest, 'start': start, 'end': end}
    for left, right, index, seconds in indexed:
        if left < aim_end and right > aim_start:
            location.update(line_index=index, time_seconds=seconds)
            break
    return location
