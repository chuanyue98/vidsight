from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SubtitleLine:
    start: float
    end: float
    text: str


class VideoSummaryError(RuntimeError):
    pass


class MissingSubtitleError(VideoSummaryError):
    pass
