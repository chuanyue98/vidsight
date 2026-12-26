"""Text cleaning, transcript helpers, and the local extractive summarizer.

Pure, dependency-light routines (stdlib + core.models only) so the rest of the
codebase can pull them without dragging in HTTP / yt-dlp / Whisper.
"""

from __future__ import annotations

import html
import math
import os
import re
import urllib.parse
from collections import Counter
from pathlib import Path
from typing import Any

from core.models import SubtitleLine, VideoSummaryError

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_HWS_RE = re.compile(r"[ \t]+")
_EXTRACT_URL_RE = re.compile(r"https?://[^\s\u4e00-\u9fff]+", re.IGNORECASE)
_APPLE_SHARE_RE = re.compile(
    r"https?://podcasts\.apple\.com/(?:[^\s\"'<>/?#]+/)*id\d+/?(?:[?#][^\s\"'<>\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]*)?",
    re.IGNORECASE,
)
_TRAILING_SHARE_PUNCT_RE = re.compile(r"[。、！!？?，,；;：:」』「『~～…\u3000-\u303f\uff00-\uffef]+$")
_ESCAPED_URL_CHARS_RE = re.compile(r"\\([?&=/#:])")
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])\s*|\n+")
_COMMA_SPLIT_RE = re.compile(r"(?<=[,.，])\s*")
_ZH_BLOCK_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_+-]{2,}")

STOPWORDS = {
    "一个",
    "一些",
    "这个",
    "那个",
    "这些",
    "那些",
    "我们",
    "你们",
    "他们",
    "它们",
    "自己",
    "就是",
    "然后",
    "因为",
    "所以",
    "但是",
    "如果",
    "还是",
    "可以",
    "可能",
    "应该",
    "其实",
    "比较",
    "非常",
    "进行",
    "通过",
    "对于",
    "关于",
    "以及",
    "或者",
    "没有",
    "不是",
    "什么",
    "这样",
    "这种",
    "时候",
    "今天",
    "大家",
}


def clean_text(value: str) -> str:
    value = _TAG_RE.sub("", value)
    value = html.unescape(value)
    value = _WS_RE.sub(" ", value)
    return value.strip()


_VTT_TIMECODE_RE = re.compile(
    r"^(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*"
    r"(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{3})(?=\s|$)"
)


def _timecode_to_seconds(hours: str | None, minutes: str, seconds: str, millis: str) -> float:
    h = int(hours) if hours is not None else 0
    m = int(minutes)
    s = int(seconds)
    ms = int(millis)
    return h * 3600.0 + m * 60.0 + s + ms / 1000.0


def clean_subtitle_text(value: str) -> str:
    """Clean subtitle text: strip cue formatting tags, unescape HTML entities, and normalize whitespace."""
    # First strip WebVTT/SRT tags such as <c>, </c>, <b>, <00:00:01.000>
    value = re.sub(r"<[^>]+>", "", value)
    # Then unescape HTML entities so &lt; &gt; are preserved as < > if escaped in text
    value = html.unescape(value)
    value = re.sub(r"[ \t]+", " ", value)
    return value.strip()


def parse_vtt_subtitles(vtt_text: str) -> list[SubtitleLine]:
    """Parse WebVTT subtitle text into a list of SubtitleLine objects."""
    if not vtt_text or not vtt_text.strip():
        return []

    lines = vtt_text.lstrip("﻿").splitlines()
    results: list[SubtitleLine] = []

    idx = 0
    total = len(lines)

    while idx < total:
        line = lines[idx].strip()
        idx += 1

        if not line or line.split(maxsplit=1)[0] == "WEBVTT":
            continue
        if line.split(maxsplit=1)[0] == "NOTE" or line in ("STYLE", "REGION"):
            # A metadata block extends to the next blank line, even if its
            # contents happen to resemble cue timings.
            while idx < total and lines[idx].strip():
                idx += 1
            continue

        match = _VTT_TIMECODE_RE.match(line)
        if not match:
            # Ignore a cue identifier (or an unrecognized line); the timing
            # line is processed on the next iteration.
            continue

        h1, m1, s1, ms1, h2, m2, s2, ms2 = match.groups()
        start = _timecode_to_seconds(h1, m1, s1, ms1)
        end = _timecode_to_seconds(h2, m2, s2, ms2)

        # Collect cue text lines until empty line or next timestamp
        text_lines: list[str] = []
        while idx < total:
            peek = lines[idx].strip()
            if not peek:
                idx += 1
                break
            if _VTT_TIMECODE_RE.match(peek):
                # Next cue starts without empty line
                break
            cleaned = clean_subtitle_text(peek)
            if cleaned:
                text_lines.append(cleaned)
            idx += 1

        raw_text = " ".join(text_lines).strip()
        if raw_text:
            # YouTube rolling captions can duplicate the previous line
            if results and results[-1].text == raw_text:
                continue
            results.append(SubtitleLine(start=start, end=end, text=raw_text))

    return results


def parse_srt_subtitles(srt_text: str) -> list[SubtitleLine]:
    """Parse SubRip (.srt) subtitle text into a list of SubtitleLine objects."""
    if not srt_text or not srt_text.strip():
        return []
    return parse_vtt_subtitles(srt_text)


def parse_json3_subtitles(data: dict[str, Any]) -> list[SubtitleLine]:
    """Parse YouTube json3 subtitle format into a list of SubtitleLine objects."""
    events = data.get("events")
    if not isinstance(events, list):
        return []

    results: list[SubtitleLine] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        segs = event.get("segs")
        if not segs or not isinstance(segs, list):
            continue
        raw_text = clean_subtitle_text("".join(
            value for seg in segs
            if isinstance(seg, dict) and isinstance(value := seg.get("utf8"), str)
        ))
        if not raw_text:
            continue

        try:
            start_ms = float(event.get("tStartMs") or 0)
            duration_ms = float(event.get("dDurationMs") or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        end_ms = start_ms + duration_ms
        if not (math.isfinite(start_ms) and math.isfinite(end_ms)) or start_ms < 0 or duration_ms < 0:
            continue
        start = start_ms / 1000.0
        end = end_ms / 1000.0

        if results and results[-1].text == raw_text:
            continue
        results.append(SubtitleLine(start=start, end=end, text=raw_text))

    return results


def normalize_url(url: str) -> str:
    """Accept URLs copied from shells where query characters were escaped,
    or raw share text containing a URL."""
    url = url.strip()
    lower = url.lower()
    if lower.startswith(("feed:https://", "feed:http://")):
        url = url[5:]
    elif lower.startswith("feed://"):
        url = "https://" + url[7:]

    # 尝试从复杂的分享文本中提取真正的 URL (以 http 开头，直到空格或中文结束)
    match = _EXTRACT_URL_RE.search(url)
    if match:
        url = match.group(0)
        # Apple Podcasts puts the localized show name before the numeric ID.
        if url.lower().startswith(('https://podcasts.apple.com/', 'http://podcasts.apple.com/')):
            apple = _APPLE_SHARE_RE.match(match.string, match.start())
            if apple:
                url = urllib.parse.quote(apple.group(0), safe=":/?&=+#%[]!$'()*+,;~@")
        while True:
            stripped = _TRAILING_SHARE_PUNCT_RE.sub("", url)
            if stripped.endswith(")") and stripped.count(")") > stripped.count("("):
                stripped = stripped[:-1]
            if stripped == url:
                break
            url = stripped

    # 处理从终端复制时可能带有的反斜杠转义
    url = _ESCAPED_URL_CHARS_RE.sub(r"\1", url)
    return url


def is_douyin_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        return parsed.scheme in ("http", "https") and any(
            host == d or host.endswith("." + d) for d in ("douyin.com", "iesdouyin.com")
        )
    except ValueError:
        return False


def format_time(seconds: float) -> str:
    total = max(0, int(seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


def transcript_lines_to_text(lines: list[SubtitleLine]) -> str:
    return "\n".join(line.text for line in lines).strip()


def transcript_lines_to_timestamped_text(lines: list[SubtitleLine]) -> str:
    rendered = []
    for line in lines:
        if line.start or line.end:
            rendered.append(f"[{format_time(line.start)}-{format_time(line.end)}] {line.text}")
        else:
            rendered.append(line.text)
    return "\n".join(rendered).strip()


def transcript_lines_to_prompt_text(lines: list[SubtitleLine]) -> str:
    """Start-timestamp-only rendering fed to the LLM prompt.

    Leaner than the stored ``[mm:ss-mm:ss]`` form; the model is asked to echo
    these ``[mm:ss]`` marks back in key_points/chapter_outline so the frontend
    can turn them into player seeks.
    """
    rendered = []
    for line in lines:
        if line.start or line.end:
            rendered.append(f"[{format_time(line.start)}] {line.text}")
        else:
            rendered.append(line.text)
    return "\n".join(rendered).strip()


def load_transcript_file(path: str) -> list[SubtitleLine]:
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        raw = handle.read()
    suffix = Path(path).suffix.lower()
    if suffix in {".vtt", ".srt"}:
        lines = parse_vtt_subtitles(raw)
        if not lines:
            raise VideoSummaryError("转写文本为空。")
        return lines
    normalized_lines = [_HWS_RE.sub(" ", ln).strip() for ln in raw.splitlines()]
    text = "\n".join(ln for ln in normalized_lines if ln)
    if not text:
        raise VideoSummaryError("转写文本为空。")
    return [SubtitleLine(start=0, end=0, text=text)]


def split_sentences(text: str) -> list[str]:
    parts = _SENT_SPLIT_RE.split(text)
    sentences = [cleaned for part in parts if (cleaned := clean_text(part))]
    if len(sentences) <= 1:
        sentences = [cleaned for s in _COMMA_SPLIT_RE.split(text) if (cleaned := clean_text(s))]
    return sentences


def tokenize(text: str) -> list[str]:
    chinese: list[str] = []
    for block in _ZH_BLOCK_RE.findall(text):
        chinese.extend(block[idx : idx + 2] for idx in range(0, max(0, len(block) - 1)))
    latin = _LATIN_WORD_RE.findall(text.lower())
    tokens = chinese + latin
    return [token for token in tokens if token not in STOPWORDS]


def sentence_scores(sentences: list[str]) -> list[tuple[int, float]]:
    # Tokenize once per sentence and reuse, instead of tokenizing again per score.
    pre_tokenized = [tokenize(sentence) for sentence in sentences]
    freqs = Counter()
    for tokens in pre_tokenized:
        freqs.update(tokens)
    if not freqs:
        return [(idx, 1.0) for idx, _ in enumerate(sentences)]

    max_freq = max(freqs.values())
    normalized = {token: count / max_freq for token, count in freqs.items()}
    scored = []
    for idx, (sentence, tokens) in enumerate(zip(sentences, pre_tokenized)):
        if not tokens:
            score = 0.0
        else:
            score = sum(normalized.get(token, 0.0) for token in tokens) / math.sqrt(len(tokens))
        if 18 <= len(sentence) <= 120:
            score *= 1.15
        scored.append((idx, score))
    return scored


def summarize(lines: list[SubtitleLine], bullet_count: int, video_duration: int | None = None) -> dict[str, Any]:
    transcript = "。".join(line.text.rstrip("。！？!?") for line in lines)
    sentences = split_sentences(transcript)
    if not sentences:
        raise VideoSummaryError("没有足够文本可用于摘要。")

    scored = sentence_scores(sentences)
    selected_idx = {
        idx
        for idx, _ in sorted(scored, key=lambda item: item[1], reverse=True)[
            : max(1, min(bullet_count, len(scored)))
        ]
    }
    bullets = [sentences[idx] for idx in sorted(selected_idx)]

    keywords = extract_keywords(transcript)
    outline = build_outline(lines, video_duration=video_duration)
    return {"bullets": bullets, "keywords": keywords, "outline": outline, "chars": len(transcript)}


def extract_keywords(text: str, limit: int = 12) -> list[str]:
    if limit <= 0:
        return []
    bad_edges = set("的一是在有和与或及就都很也从到把被让对为以会能要个")
    candidates: Counter[str] = Counter()
    for block in _ZH_BLOCK_RE.findall(text):
        for size in range(2, min(4, len(block)) + 1):
            for idx in range(0, len(block) - size + 1):
                phrase = block[idx : idx + size]
                if phrase[0] in bad_edges or phrase[-1] in bad_edges:
                    continue
                if phrase in STOPWORDS:
                    continue
                candidates[phrase] += 1
    for word in _LATIN_WORD_RE.findall(text):
        candidates[word] += 1

    ranked = sorted(
        candidates.items(),
        key=lambda item: (item[1] * 10 + min(len(item[0]), 4), item[1], len(item[0])),
        reverse=True,
    )
    selected: list[str] = []
    for phrase, count in ranked:
        if count == 1 and len(phrase) > 4:
            continue
        if count == 1 and len(selected) >= 6:
            continue
        if any(phrase in existing or existing in phrase for existing in selected):
            continue
        selected.append(phrase)
        if len(selected) >= limit:
            break
    return selected


def build_outline(lines: list[SubtitleLine], video_duration: int | None = None) -> list[tuple[str, str]]:
    if len(lines) < 8 or lines[-1].end <= 0:
        return []
    duration = float(video_duration) if video_duration else lines[-1].end
    bucket_size = max(60, duration / 6)
    buckets: list[list[SubtitleLine]] = []
    current: list[SubtitleLine] = []
    boundary = bucket_size
    for line in lines:
        if line.start > boundary and current:
            buckets.append(current)
            current = []
            while line.start > boundary:
                boundary += bucket_size
        current.append(line)
    if current:
        buckets.append(current)

    outline = []
    for bucket in buckets[:8]:
        text = "。".join(line.text for line in bucket)
        sentences = split_sentences(text)
        if not sentences:
            continue
        best_idx = max(sentence_scores(sentences), key=lambda item: item[1])[0]
        outline.append((format_time(bucket[0].start), sentences[best_idx]))
    return outline


def build_document_outline(
    text: str,
    sections: list[dict[str, Any]] | None = None,
    max_sections: int = 8,
) -> list[dict[str, str]]:
    """Build a table-of-contents style outline for text documents (no timeline).

    Prefers explicit headings (``sections`` with a ``title``) and falls back to
    chunking the full text into roughly equal parts when there are no headings.
    Each entry is ``{"title": ..., "summary": ...}``.
    """
    if max_sections <= 0:
        return []
    titled = [s for s in (sections or []) if (s.get("title") or "").strip()]
    if len(titled) >= 2:
        outline: list[dict[str, str]] = []
        for section in titled[:max_sections]:
            body = section.get("text") or ""
            sentences = split_sentences(body)
            summary = sentences[0] if sentences else ""
            outline.append({"title": section["title"].strip(), "summary": summary})
        return outline

    # Fallback: no usable headings — chunk the body into even sections.
    sentences = split_sentences(text)
    if len(sentences) < 4:
        return []
    count = min(max_sections, max(2, len(sentences) // 5))
    size = math.ceil(len(sentences) / count)
    outline = []
    for start in range(0, len(sentences), size):
        chunk = sentences[start : start + size]
        if not chunk:
            continue
        best_idx = max(sentence_scores(chunk), key=lambda item: item[1])[0]
        title = chunk[0][:24]
        outline.append({"title": title, "summary": chunk[best_idx]})
    return outline


def render_summary(info: Any | None, result: dict[str, Any], source: str) -> str:
    lines = []
    if info:
        lines.append(f"# {info.title}")
        page_title = (getattr(info, "metadata", None) or {}).get("page_title")
        if page_title and page_title != info.title:
            lines.append(f"分 P: {page_title}")
        author = getattr(info, "author", None) or getattr(info, "owner", None)
        if author:
            lines.append(f"作者: {author}")
        content_type = getattr(info, "content_type", None)
        if content_type:
            lines.append(f"类型: {content_type}")
        lines.append("")
    else:
        lines.append(f"# {os.path.basename(source)}")
        lines.append("")

    lines.append("## 快速总结")
    for bullet in result["bullets"]:
        lines.append(f"- {bullet}")

    if result["keywords"]:
        lines.append("")
        lines.append("## 关键词")
        lines.append("、".join(result["keywords"]))

    if result["outline"]:
        lines.append("")
        lines.append("## 时间线")
        for timestamp, text in result["outline"]:
            lines.append(f"- {timestamp} {text}")

    lines.append("")
    lines.append(f"文本量: {result['chars']} 字符")
    return "\n".join(lines)
