from core.export import to_markdown, to_srt, to_text, to_vtt


def test_to_srt():
    lines = [
        {"start": 1.5, "end": 4.2, "text": "Hello world"},
        {"start": 60.0, "end": 65.5, "text": "Subtitle in a minute"}
    ]
    srt = to_srt(lines)
    assert "1\n00:00:01,500 --> 00:00:04,200\nHello world" in srt
    assert "2\n00:01:00,000 --> 00:01:05,500\nSubtitle in a minute" in srt


def test_to_vtt():
    lines = [
        {"start": 1.5, "end": 4.2, "text": "Hello world"},
        {"start": 60.0, "end": 65.5, "text": "Subtitle in a minute"},
    ]
    vtt = to_vtt(lines)
    assert vtt.startswith("WEBVTT\n")
    # VTT uses '.' as the millisecond separator (not ',') and has no cue numbers.
    assert "00:00:01.500 --> 00:00:04.200\nHello world" in vtt
    assert "00:01:00.000 --> 00:01:05.500\nSubtitle in a minute" in vtt


def test_subtitle_export_collapses_whitespace_only_lines_and_handles_cr():
    cue = {"start": 1, "end": 2, "text": "First\r\n \t\rSecond"}
    assert "First\nSecond\n" in to_srt([cue])
    assert "First\nSecond\n" in to_vtt([cue])


def test_to_vtt_empty():
    assert to_vtt([]).strip() == "WEBVTT"


def test_timestamp_rounds_and_carries():
    # A fraction >= 0.9995 must carry into the next second, never emit 4-digit ms.
    srt = to_srt([{"start": 59.9997, "end": 60.4999, "text": "carry"}])
    assert "00:01:00,000 --> 00:01:00,500" in srt
    vtt = to_vtt([{"start": 1.9996, "end": 2.0, "text": "carry"}])
    assert "00:00:02.000 --> 00:00:02.000" in vtt
    # No millisecond field ever has four digits.
    for chunk in (srt, vtt):
        assert ",1000" not in chunk and ".1000" not in chunk


def test_to_text():
    data = {
        "video": {
            "title": "Test Video",
            "owner": "Author Name",
            "source_url": "https://example.com/v1",
        },
        "transcript": {"plain_text": "line one\nline two"},
    }
    text = to_text(data)
    assert text.startswith("Test Video\n")
    assert "作者：Author Name" in text
    assert "来源：https://example.com/v1" in text
    assert "line one\nline two" in text


def test_to_text_empty():
    assert to_text({}) == ""

def test_to_markdown():
    data = {
        "video": {
            "title": "Test Video",
            "owner": "Author Name",
            "source_url": "https://example.com/v1"
        },
        "summary": {
            "overview": "This is an overview.",
            "key_points": ["Point 1", "Point 2"],
            "chapter_outline": [
                {"timestamp": "01:23", "title": "Chapter 1", "summary": "Chap summary"}
            ],
            "keywords": ["test", "md"]
        }
    }
    md = to_markdown(data)
    assert "# Test Video" in md
    assert "**Author:** Author Name" in md
    assert "## 📝 Overview" in md
    assert "This is an overview." in md
    assert "- Point 1" in md
    assert "### [01:23] Chapter 1" in md
    assert "Chap summary" in md
    assert "`test`, `md`" in md


def test_to_markdown_empty():
    assert to_markdown({}) == "# No Data"


def test_to_markdown_with_cover_and_duration():
    data = {
        "video": {
            "title": "With Cover",
            "owner": "Me",
            "source": "bilibili",
            "source_url": "https://b23.tv/xxx",
            "pic": "https://example.com/cover.jpg",
            "duration": 180,
        },
        "summary": {},
    }
    md = to_markdown(data)
    assert "![Cover]" in md
    assert "180s" in md


def test_format_time_invalid_input():
    from core.export import _format_time
    result = _format_time(None)
    assert result == "00:00:00,000"
    result = _format_time("abc")
    assert result == "00:00:00,000"


def test_to_srt_empty():
    from core.export import to_srt
    assert to_srt([]) == ""
