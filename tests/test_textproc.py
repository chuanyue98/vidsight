from core.models import SubtitleLine
from core.textproc import (
    build_document_outline,
    build_outline,
    clean_text,
    extract_keywords,
    format_time,
    is_douyin_url,
    normalize_url,
    parse_json3_subtitles,
    parse_vtt_subtitles,
    render_summary,
    sentence_scores,
    split_sentences,
    tokenize,
    transcript_lines_to_prompt_text,
    transcript_lines_to_text,
    transcript_lines_to_timestamped_text,
)


class TestCleanText:
    def test_removes_html_tags(self):
        assert clean_text("<p>hello</p>") == "hello"

    def test_unescapes_html_entities(self):
        assert clean_text("&amp;lt; &amp;gt;") == "&lt; &gt;"
        assert clean_text("hello &amp; world") == "hello & world"

    def test_collapses_whitespace(self):
        assert clean_text("a    b\n\nc") == "a b c"

    def test_strips_surrounding_whitespace(self):
        assert clean_text("  hello  ") == "hello"


def test_vtt_ignores_note_block_and_keeps_long_hours_and_literal_timing_text():
    caption = (
        "WEBVTT\n\nNOTE example\n00:00.000 --> 00:01.000\nNot a cue.\n\n"
        "123:00:00.000 --> 123:00:01.000 position:10%\n"
        "At 00:00.000 --> 00:01.000, the show begins.\n"
    )
    assert parse_vtt_subtitles(caption) == [
        SubtitleLine(442800, 442801, "At 00:00.000 --> 00:01.000, the show begins."),
    ]


def test_json3_keeps_valid_segments_and_skips_invalid_timestamps():
    data = {"events": [
        {"tStartMs": "bad", "segs": [{"utf8": "Invalid"}]},
        {"dDurationMs": "Infinity", "segs": [{"utf8": "Non-finite"}]},
        {"tStartMs": 1000, "dDurationMs": 1500, "segs": [{"utf8": 0}, {"utf8": "Caption"}]},
    ]}
    assert parse_json3_subtitles(data) == [SubtitleLine(1, 2.5, "Caption")]


def test_nonpositive_summary_limits_return_empty_lists():
    assert extract_keywords("word word word", 0) == []
    assert build_document_outline("One! Two! Three! Four!", max_sections=0) == []


class TestNormalizeUrl:
    def test_handles_escaped_query_params(self):
        assert normalize_url("https://example.com/path\\?a=1\\&b=2") == "https://example.com/path?a=1&b=2"

    def test_extracts_url_from_surrounding_text(self):
        result = normalize_url("分享链接: https://example.com/video 点击查看")
        assert result == "https://example.com/video"

    def test_keeps_localized_apple_podcast_slug_and_episode_id(self):
        assert normalize_url('分享 https://podcasts.apple.com/cn/podcast/中文/id123?i=77。打开') == (
            'https://podcasts.apple.com/cn/podcast/%E4%B8%AD%E6%96%87/id123?i=77'
        )

    def test_returns_clean_url_unchanged(self):
        assert normalize_url("https://example.com") == "https://example.com"


class TestIsDouyinUrl:
    def test_matches_douyin_domain(self):
        assert is_douyin_url("https://douyin.com/video/123") is True
        assert is_douyin_url("https://www.douyin.com/video/123") is True

    def test_rejects_non_douyin(self):
        assert is_douyin_url("https://example.com") is False

    def test_handles_malformed_url(self):
        assert is_douyin_url("not-a-url") is False


class TestFormatTime:
    def test_formats_seconds(self):
        assert format_time(65) == "01:05"
        assert format_time(0) == "00:00"
        assert format_time(3661) == "61:01"


class TestTranscriptHelpers:
    lines = [
        SubtitleLine(start=0, end=5, text="hello"),
        SubtitleLine(start=5, end=10, text="world"),
    ]

    def test_transcript_lines_to_text(self):
        assert transcript_lines_to_text(self.lines) == "hello\nworld"

    def test_transcript_lines_to_timestamped_text(self):
        result = transcript_lines_to_timestamped_text(self.lines)
        assert result == "[00:00-00:05] hello\n[00:05-00:10] world"

    def test_timestamped_handles_missing_timestamps(self):
        bare = [SubtitleLine(start=0, end=0, text="bare")]
        assert transcript_lines_to_timestamped_text(bare) == "bare"

    def test_transcript_lines_to_prompt_text(self):
        result = transcript_lines_to_prompt_text(self.lines)
        assert result == "[00:00] hello\n[00:05] world"

    def test_prompt_handles_missing_timestamps(self):
        bare = [SubtitleLine(start=0, end=0, text="bare")]
        assert transcript_lines_to_prompt_text(bare) == "bare"


class TestSplitSentences:
    def test_splits_on_chinese_punctuation(self):
        result = split_sentences("你好。世界！")
        assert result == ["你好。", "世界！"]

    def test_splits_on_newlines(self):
        result = split_sentences("line1\nline2\nline3")
        assert result == ["line1", "line2", "line3"]

    def test_single_sentence_falls_back_to_comma_split(self):
        result = split_sentences("a,b,c")
        assert len(result) >= 2

    def test_returns_empty_list_for_empty_string(self):
        assert split_sentences("") == []


class TestTokenize:
    def test_extracts_chinese_bigrams(self):
        result = tokenize("人工智能技术")
        assert "人工" in result
        assert "智能" in result
        assert "技术" in result

    def test_extracts_latin_words(self):
        result = tokenize("hello world test")
        assert "hello" in result
        assert "world" in result

    def test_filters_stopwords(self):
        result = tokenize("这是一个测试")
        assert "一个" not in result


class TestSentenceScores:
    def test_returns_equal_scores_when_no_tokens(self):
        result = sentence_scores(["!!!", "???"])
        assert result[0][1] == 1.0

    def test_ranks_by_token_frequency(self):
        result = sentence_scores(["apple apple apple", "banana"])
        assert result[0][1] > result[1][1]


class TestExtractKeywords:
    def test_extracts_from_chinese_text(self):
        text = "人工智能技术在医疗领域有广泛应用，人工智能技术正在改变医疗行业"
        keywords = extract_keywords(text, limit=4)
        assert len(keywords) > 0
        assert len(keywords) <= 4

    def test_filters_single_occurrence_long_phrases(self):
        text = "这是一个a很长sdfsds的测试字符串keyword"
        keywords = extract_keywords(text)
        assert "很长sdfsds的测试字符串keyword" not in keywords

    def test_handles_bad_edges(self):
        text = "的一的是在有了"
        assert extract_keywords(text) == []


class TestBuildOutline:
    def test_returns_empty_for_few_lines(self):
        lines = [SubtitleLine(start=0, end=10, text="hello") for _ in range(4)]
        assert build_outline(lines) == []

    def test_returns_empty_when_no_duration(self):
        lines = [SubtitleLine(start=0, end=0, text="hello") for _ in range(10)]
        assert build_outline(lines) == []

    def test_returns_chapters_for_long_transcript(self):
        lines = [SubtitleLine(start=i * 30, end=i * 30 + 10, text=f"sentence number {i}") for i in range(12)]
        outline = build_outline(lines, video_duration=360)
        assert len(outline) > 0
        assert all(isinstance(t, str) and isinstance(s, str) for t, s in outline)


class TestBuildDocumentOutline:
    def test_uses_titled_sections_when_available(self):
        sections = [{"title": "Intro", "text": "hello world"}, {"title": "Body", "text": "foo bar baz"}]
        result = build_document_outline("background", sections=sections)
        assert len(result) == 2
        assert result[0]["title"] == "Intro"

    def test_chunks_when_no_headings(self):
        text = "这是第一句。这是第二句。这是第三句。这是第四句。这是第五句。这是第六句。"
        result = build_document_outline(text)
        assert len(result) > 0

    def test_returns_empty_for_short_text(self):
        assert build_document_outline("short") == []


class TestRenderSummary:
    def make_result(self, **overrides):
        base = {
            "bullets": ["关键点一", "关键点二"],
            "keywords": ["AI", "技术"],
            "outline": [("00:00", "引言"), ("01:30", "正文")],
            "chars": 100,
        }
        base.update(overrides)
        return base

    def test_renders_with_info(self):
        class MockInfo:
            title = "测试视频"
            author = "测试作者"

        result = render_summary(MockInfo(), self.make_result(), "source_url")
        assert "测试视频" in result
        assert "测试作者" in result
        assert "关键点一" in result
        assert "AI" in result
        assert "00:00" in result

    def test_renders_without_info(self):
        result = render_summary(None, self.make_result(), "source_url")
        assert "source_url" in result
        assert "关键点一" in result

    def test_renders_without_keywords_or_outline(self):
        result = render_summary(None, self.make_result(keywords=[], outline=[]), "src")
        assert "关键词" not in result
        assert "时间线" not in result

    def test_renders_with_content_type_and_page_title(self):
        class MockInfo:
            title = "主标题"
            metadata = {"page_title": "分P标题"}

        result = render_summary(MockInfo(), self.make_result(), "src")
        assert "分P标题" in result
