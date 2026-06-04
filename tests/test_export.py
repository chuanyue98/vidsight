import pytest
from core.export import to_srt, to_markdown

def test_to_srt():
    lines = [
        {"start": 1.5, "end": 4.2, "text": "Hello world"},
        {"start": 60.0, "end": 65.5, "text": "Subtitle in a minute"}
    ]
    srt = to_srt(lines)
    assert "1\n00:00:01,500 --> 00:00:04,200\nHello world" in srt
    assert "2\n00:01:00,000 --> 00:01:05,500\nSubtitle in a minute" in srt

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
