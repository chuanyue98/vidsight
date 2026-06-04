import pytest
from core.main import (
    normalize_url,
    parse_bilibili_url,
    is_douyin_url,
    format_time,
    clean_text,
    transcript_lines_to_text,
    transcript_lines_to_timestamped_text,
    SubtitleLine,
    VideoSummaryError,
)

def test_normalize_url():
    assert normalize_url("https://www.bilibili.com/video/BV1xK4y1A7Wz\\?p=1") == "https://www.bilibili.com/video/BV1xK4y1A7Wz?p=1"
    assert normalize_url("  https://google.com  ") == "https://google.com"

def test_parse_bilibili_url():
    bvid, page = parse_bilibili_url("https://www.bilibili.com/video/BV1xK4y1A7Wz")
    assert bvid == "BV1xK4y1A7Wz"
    assert page is None

    bvid, page = parse_bilibili_url("https://www.bilibili.com/video/BV1xK4y1A7Wz?p=2")
    assert bvid == "BV1xK4y1A7Wz"
    assert page == 2

    with pytest.raises(VideoSummaryError):
        parse_bilibili_url("https://www.youtube.com/watch?v=8x3aT4xfH0w")

def test_is_douyin_url():
    assert is_douyin_url("https://www.douyin.com/video/1234567") is True
    assert is_douyin_url("https://v.douyin.com/abcde/") is True
    assert is_douyin_url("https://www.bilibili.com/") is False

def test_format_time():
    assert format_time(0) == "00:00"
    assert format_time(61) == "01:01"
    assert format_time(3661) == "61:01"  # Note: current implementation doesn't handle hours in HH:MM:SS format but MM:SS

def test_clean_text():
    assert clean_text("Hello &amp; World") == "Hello & World"
    assert clean_text("<p>Stripped <b>Tags</b></p>") == "Stripped Tags"
    assert clean_text("  Multiple   Spaces  ") == "Multiple Spaces"

def test_transcript_lines_to_text():
    lines = [
        SubtitleLine(0, 1, "Hello"),
        SubtitleLine(1, 2, "World"),
    ]
    assert transcript_lines_to_text(lines) == "Hello\nWorld"

def test_transcript_lines_to_timestamped_text():
    lines = [
        SubtitleLine(0, 5, "Hello"),
        SubtitleLine(60, 65, "World"),
    ]
    expected = "[00:00-00:05] Hello\n[01:00-01:05] World"
    assert transcript_lines_to_timestamped_text(lines) == expected
