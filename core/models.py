from __future__ import annotations

from dataclasses import dataclass


@dataclass
class VideoInfo:
    title: str
    bvid: str
    aid: int | None
    cid: int
    page_no: int = 1
    page_title: str | None = None
    owner: str | None = None
    description: str | None = None
    embed_url: str | None = None
    pic: str | None = None
    duration: int | None = None


@dataclass
class SubtitleLine:
    start: float
    end: float
    text: str


class VideoSummaryError(RuntimeError):
    pass


class MissingSubtitleError(VideoSummaryError):
    pass
