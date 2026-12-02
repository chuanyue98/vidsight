import importlib

import pytest

from core import (
    SubtitleLine,
    VideoSummaryError,
    archive_content,
    clean_text,
    format_time,
    is_douyin_url,
    normalize_url,
    split_sentences,
    summarize,
    tokenize,
    transcript_lines_to_text,
    transcript_lines_to_timestamped_text,
)
from platforms.extractors.bilibili import parse_bilibili_url


def test_normalize_url():
    assert normalize_url("https://www.bilibili.com/video/BV1xK4y1A7Wz\\?p=1") == "https://www.bilibili.com/video/BV1xK4y1A7Wz?p=1"
    assert normalize_url("  https://google.com  ") == "https://google.com"
    # Noisy share text
    noisy = "Check this out! https://v.douyin.com/abcde/ Open Douyin to watch."
    assert normalize_url(noisy) == "https://v.douyin.com/abcde/"
    
    # Real user noisy string
    user_noisy = "0.25 > 0.25 :8pm G@i.Cu 04/03 oDU:/ 苹果新CEO凭啥是他？ https://v.douyin.com/nizGPeOsUlo/ 复制此链接"
    assert normalize_url(user_noisy) == "https://v.douyin.com/nizGPeOsUlo/"

def test_parse_bilibili_url():
    # BV ID
    bvid, page = parse_bilibili_url("https://www.bilibili.com/video/BV1xK4y1A7Wz")
    assert bvid == "BV1xK4y1A7Wz"
    assert page is None

    # av ID
    bvid, page = parse_bilibili_url("https://www.bilibili.com/video/av123456")
    assert bvid == "av123456"

    # With page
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
    assert format_time(3661) == "61:01"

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

def test_split_sentences():
    text = "这是第一句。这是第二句！那是第三句吗？最后一句"
    sentences = split_sentences(text)
    assert len(sentences) == 4
    assert sentences[0] == "这是第一句。"
    assert sentences[1] == "这是第二句！"

def test_tokenize():
    text = "这是一个测试 Python code"
    tokens = tokenize(text)
    # Check for some expected tokens
    assert "测试" in tokens
    assert "python" in tokens
    # STOPWORDS should be removed
    assert "这个" not in tokens

def test_summarize_local():
    lines = [
        SubtitleLine(0, 5, "今天我们来学习 Python 编程。"),
        SubtitleLine(5, 10, "Python 是一种非常流行的语言。"),
        SubtitleLine(10, 15, "它在人工智能领域应用广泛。"),
        SubtitleLine(15, 20, "我们先从基础语法开始。"),
        SubtitleLine(20, 25, "希望大家能够喜欢这个课程。"),
        SubtitleLine(25, 30, "有问题随时提问。"),
        SubtitleLine(30, 35, "接下来我们看第一个例子。"),
        SubtitleLine(35, 40, "这就是今天的全部内容。"),
    ]
    result = summarize(lines, bullet_count=3)
    assert "bullets" in result
    assert "keywords" in result
    assert len(result["bullets"]) <= 3
    assert result["chars"] > 0

def test_archive_twitter_article_skips_video_download(tmp_path, monkeypatch):
    core_archive = importlib.import_module("core.archive")

    def fail_run_command(*args, **kwargs):
        raise AssertionError("Twitter article archive should not download video")

    class FakeResponse:
        headers = {}
        _consumed = False

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self, size=-1):
            if self._consumed:
                return b""
            self._consumed = True
            return b"image"

    monkeypatch.setattr(core_archive, "run_command", fail_run_command)
    monkeypatch.setattr(core_archive.urllib.request, "urlopen", lambda *args, **kwargs: FakeResponse())

    result = archive_content(
        "https://x.com/user/status/12345",
        "twitter",
        "12345",
        images=["https://pbs.twimg.com/media/photo.jpg"],
        archive_base_dir=tmp_path,
    )

    assert result["images"] == [f"/static/archives/{core_archive.safe_archive_id('12345')}/image_0.jpg"]
