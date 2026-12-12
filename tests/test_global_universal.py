from __future__ import annotations

import io
import json

import pytest

from core import VideoSummaryError
from platforms.extractors import (
    gallerydl,
    global_publishing,
    knowledge_qa,
    podcasts_rss,
    webpage,
)


class _FakeHeaders:
    def __init__(self, mapping: dict[str, str] | None = None) -> None:
        self._data = {k.lower(): v for k, v in (mapping or {}).items()}

    def get(self, key: str, default: str | None = None) -> str | None:
        return self._data.get(key.lower(), default)

    def get_content_charset(self, default: str | None = None) -> str | None:
        ct = self._data.get("content-type", "")
        if "charset=" in ct.lower():
            return ct.split("charset=", 1)[1].split(";", 1)[0].strip()
        return default

    def items(self):
        return list(self._data.items())


class _FakeHTTPResponse:
    def __init__(
        self,
        body: bytes | str,
        url: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._raw = body.encode("utf-8") if isinstance(body, str) else body
        self._stream = io.BytesIO(self._raw)
        self._url = url
        self.headers = _FakeHeaders(headers or {"Content-Type": "text/html; charset=utf-8"})
        self.closed = False

    def geturl(self) -> str:
        return self._url

    def read(self, n: int = -1) -> bytes:
        return self._stream.read(n)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.closed = True


# ── Global Publishing: Substack, Dev.to, Hashnode, Medium, Telegraph, Telegram ─

def test_global_publishing_match_patterns():
    assert global_publishing.match("https://newsletter.substack.com/p/ai-agents")
    assert global_publishing.match("https://show.substack.com/podcast/ep-12")
    assert global_publishing.match("https://open.substack.com/pub/stratechery/p/post-slug")
    assert global_publishing.match("https://dev.to/alice/my-great-post-1a2b")
    assert not global_publishing.match("https://dev.to/t/python")
    assert global_publishing.match("https://eng.hashnode.dev/distributed-systems")
    assert not global_publishing.match("https://eng.hashnode.dev/rss.xml")
    assert global_publishing.match("https://medium.com/@author/deep-dive-123456")
    assert global_publishing.match("https://towardsdatascience.com/some-ml-post-abc")
    assert not global_publishing.match("https://medium.com/tag/python")
    assert global_publishing.match("https://telegra.ph/My-Notes-01-01")
    assert global_publishing.match("https://t.me/my_channel/42")
    assert global_publishing.match("https://t.me/s/my_channel/42")
    assert not global_publishing.match("https://t.me/my_channel")


def test_substack_newsletter_article(monkeypatch):
    api_payload = {
        "id": 9901,
        "slug": "future-of-code",
        "title": "Future of Code",
        "subtitle": "Weekly deep dive",
        "canonical_url": "https://demo.substack.com/p/future-of-code",
        "cover_image": "https://cdn.example.com/cover.jpg",
        "publishedBylines": [{"name": "Jane Doe", "photo_url": "https://cdn.example.com/jane.jpg"}],
        "body_html": "<h2>Intro</h2><p>First paragraph of newsletter.</p><img src='https://cdn.example.com/fig1.png'>",
    }
    monkeypatch.setattr(
        global_publishing,
        "fetch_json_api",
        lambda url, **kwargs: api_payload,
    )

    item = global_publishing.extract("https://demo.substack.com/p/future-of-code")

    assert item.platform == "substack"
    assert item.info.content_type == "article"
    assert item.info.title == "Future of Code"
    assert item.info.author == "Jane Doe"
    assert item.requires_asr is False
    assert item.images == ["https://cdn.example.com/fig1.png"]
    assert {"type": "heading", "level": 2, "text": "Intro"} in item.blocks


def test_substack_podcast_episode(monkeypatch):
    api_payload = {
        "id": 9902,
        "slug": "ep-10",
        "title": "Episode 10",
        "subtitle": "Podcast notes",
        "podcast_url": "https://cdn.substack.com/audio/ep10.mp3",
        "podcast_duration": 1845,
        "publishedBylines": [{"name": "Host"}],
        "body_html": "<p>In this episode we discuss ASR pipelines.</p>",
    }
    monkeypatch.setattr(global_publishing, "fetch_json_api", lambda url, **kwargs: api_payload)

    item = global_publishing.extract("https://demo.substack.com/podcast/ep-10")

    assert item.platform == "substack"
    assert item.info.content_type == "audio"
    assert item.info.duration == 1845
    assert item.media_url == "https://cdn.substack.com/audio/ep10.mp3"
    assert item.requires_asr is True
    assert item.blocks and "ASR pipelines" in item.blocks[0]["text"]


def test_devto_api_and_html_fallback(monkeypatch):
    api_data = {
        "id": 777,
        "title": "Python Tips",
        "description": "Useful tricks",
        "canonical_url": "https://dev.to/alice/python-tips",
        "cover_image": "https://dev-to-uploads.s3.amazonaws.com/cover.png",
        "user": {"name": "Alice", "profile_image": "https://dev.to/alice.jpg"},
        "body_html": "<h2>Tip 1</h2><pre><code>print('hi')</code></pre><p>Explanation here.</p>",
        "tag_list": ["python"],
    }
    monkeypatch.setattr(global_publishing, "fetch_json_api", lambda url, **kwargs: api_data)

    item = global_publishing.extract("https://dev.to/alice/python-tips")
    assert item.platform == "devto"
    assert item.info.content_type == "article"
    assert item.info.author == "Alice"
    assert {"type": "code", "text": "print('hi')"} in item.blocks
    assert "Explanation here." in item.transcript[0].text

    # Fallback to HTML when API fails
    monkeypatch.setattr(
        global_publishing,
        "fetch_json_api",
        lambda url, **kwargs: (_ for _ in ()).throw(VideoSummaryError("rate limit")),
    )
    html = (
        "<html><head><title>Fallback DevTo</title><meta name='author' content='Bob'></head>"
        "<body><div id='article-body'><p>HTML fallback article body.</p></div></body></html>"
    )
    monkeypatch.setattr(global_publishing, "fetch_html_page", lambda url, **kwargs: (html, url))
    fallback_item = global_publishing.extract("https://dev.to/bob/fallback")
    assert fallback_item.platform == "devto"
    assert fallback_item.info.title == "Fallback DevTo"
    assert "HTML fallback article body." in fallback_item.transcript[0].text


def test_hashnode_next_data_extraction(monkeypatch):
    next_data = {
        "props": {
            "pageProps": {
                "post": {
                    "id": "hn1",
                    "slug": "rust-async",
                    "title": "Rust Async Deep Dive",
                    "brief": "How futures work",
                    "author": {"name": "Charlie", "profilePicture": "https://cdn.hashnode.com/c.png"},
                    "coverImage": {"url": "https://cdn.hashnode.com/cover.png"},
                    "content": {"markdown": "## Futures\n\n```rust\nasync fn run() {}\n```\n\nDetails."},
                }
            }
        }
    }
    html = f"<html><body><script id='__NEXT_DATA__' type='application/json'>{json.dumps(next_data)}</script></body></html>"
    monkeypatch.setattr(global_publishing, "fetch_html_page", lambda url, **kwargs: (html, url))

    item = global_publishing.extract("https://charlie.hashnode.dev/rust-async")
    assert item.platform == "hashnode"
    assert item.info.content_type == "article"
    assert item.info.title == "Rust Async Deep Dive"
    assert any(b.get("type") == "code" and "async fn run" in b.get("text", "") for b in item.blocks)


def test_medium_public_and_paywall_handling(monkeypatch):
    # Paywalled preview with real content -> returns preview + metadata flag
    html_preview = """
    <html><head>
      <title>Medium Essay</title>
      <script type="application/ld+json">{"@type":"NewsArticle","isAccessibleForFree":false,"author":{"name":"M. Writer"}}</script>
    </head><body>
      <article>
        <p>Member-only story</p>
        <p>This is a detailed public preview paragraph that contains substantial technical insights for readers.</p>
        <blockquote>Good code is easy to delete.</blockquote>
      </article>
    </body></html>
    """
    monkeypatch.setattr(global_publishing, "fetch_html_page", lambda url, **kwargs: (html_preview, url))
    item = global_publishing.extract("https://medium.com/@writer/essay-123")
    assert item.platform == "medium"
    assert item.info.metadata["member_only"] is True
    assert not any("Member-only story" in b.get("text", "") for b in item.blocks)
    assert {"type": "quote", "text": "Good code is easy to delete."} in item.blocks

    # Blocked paywall with no meaningful content -> raises VideoSummaryError
    html_locked = """
    <html><head><title>Locked</title></head><body>
      <div id="paywall-background-color">Member-only story</div>
      <article><p>Sign up to discover human stories</p></article>
    </body></html>
    """
    monkeypatch.setattr(global_publishing, "fetch_html_page", lambda url, **kwargs: (html_locked, url))
    with pytest.raises(VideoSummaryError, match="会员专享"):
        global_publishing.extract("https://medium.com/@writer/locked-456")


def test_telegraph_recursive_node_tree(monkeypatch):
    api_payload = {
        "ok": True,
        "result": {
            "path": "Demo-Page-01-01",
            "url": "https://telegra.ph/Demo-Page-01-01",
            "title": "Telegraph Notes",
            "author_name": "Pavel",
            "content": [
                {"tag": "h3", "children": ["Section One"]},
                {"tag": "p", "children": ["Hello ", {"tag": "strong", "children": ["Telegraph"]}, "!"]},
                {"tag": "blockquote", "children": ["Simplicity wins."]},
                {"tag": "pre", "children": ["x = 1\ny = 2"]},
                {"tag": "figure", "children": [{"tag": "img", "attrs": {"src": "/file/abc123.jpg"}}]},
            ],
        },
    }
    monkeypatch.setattr(global_publishing, "fetch_json_api", lambda url, **kwargs: api_payload)

    item = global_publishing.extract("https://telegra.ph/Demo-Page-01-01")
    assert item.platform == "telegraph"
    assert item.info.content_type == "article"
    assert item.blocks == [
        {"type": "heading", "level": 3, "text": "Section One"},
        {"type": "text", "text": "Hello Telegraph!"},
        {"type": "quote", "text": "Simplicity wins."},
        {"type": "code", "text": "x = 1\ny = 2"},
        {"type": "image", "src": "https://telegra.ph/file/abc123.jpg"},
    ]
    assert item.images == ["https://telegra.ph/file/abc123.jpg"]


def test_telegram_public_channel_variants(monkeypatch):
    # 1. Photo + short caption note (OCR triggered)
    photo_html = """
    <div class="tgme_widget_message">
      <div class="tgme_widget_message_author_name">Tech Channel</div>
      <div class="tgme_widget_message_text">Look at this slide</div>
      <a class="tgme_widget_message_photo_wrap" style="background-image:url('https://cdn.telesco.pe/file/p1.jpg')"></a>
    </div>
    """
    monkeypatch.setattr(global_publishing, "fetch_html_page", lambda url, **kwargs: (photo_html, url))
    monkeypatch.setattr("platforms.extractors.webpage.maybe_ocr_images", lambda imgs, **kw: "OCR Slide Text")
    item_note = global_publishing.extract("https://t.me/tech_channel/101")
    assert item_note.platform == "telegram"
    assert item_note.info.content_type == "note"
    assert item_note.images == ["https://cdn.telesco.pe/file/p1.jpg"]
    assert "OCR Slide Text" in item_note.transcript[0].text

    # 2. Video without text -> video with requires_asr=True
    video_html = """
    <div class="tgme_widget_message">
      <div class="tgme_widget_message_author_name">Video Channel</div>
      <div class="tgme_widget_message_video_wrap"><video src="https://cdn.telesco.pe/file/clip.mp4"></video></div>
    </div>
    """
    monkeypatch.setattr(global_publishing, "fetch_html_page", lambda url, **kwargs: (video_html, url))
    item_vid = global_publishing.extract("https://t.me/s/video_channel/202")
    assert item_vid.info.content_type == "video"
    assert item_vid.media_url == "https://cdn.telesco.pe/file/clip.mp4"
    assert item_vid.requires_asr is True

    # 3. Audio without text -> audio with requires_asr=True
    audio_html = """
    <div class="tgme_widget_message">
      <div class="tgme_widget_message_author_name">Voice Channel</div>
      <audio class="tgme_widget_message_voice" src="https://cdn.telesco.pe/file/voice.ogg"></audio>
    </div>
    """
    monkeypatch.setattr(global_publishing, "fetch_html_page", lambda url, **kwargs: (audio_html, url))
    item_aud = global_publishing.extract("https://t.me/voice_channel/303")
    assert item_aud.info.content_type == "audio"
    assert item_aud.media_url == "https://cdn.telesco.pe/file/voice.ogg"
    assert item_aud.requires_asr is True


# ── Knowledge & Q&A: Wikipedia, StackOverflow, arXiv/HF, Discourse ───────────

def test_knowledge_qa_match_patterns():
    assert knowledge_qa.match("https://en.wikipedia.org/wiki/Transformer_(deep_learning)")
    assert knowledge_qa.match("https://zh.wikipedia.org/zh-cn/%E4%BA%BA%E5%B7%A5%E6%99%BA%E8%83%BD")
    assert knowledge_qa.match("https://stackoverflow.com/questions/123456/how-to-parse")
    assert knowledge_qa.match("https://unix.stackexchange.com/questions/42/bash")
    assert knowledge_qa.match("https://serverfault.com/questions/1/dns")
    assert knowledge_qa.match("https://superuser.com/questions/2/ssh")
    assert knowledge_qa.match("https://askubuntu.com/questions/3/apt")
    assert knowledge_qa.match("https://arxiv.org/abs/2401.12345")
    assert knowledge_qa.match("https://arxiv.org/pdf/2401.12345v2")
    assert knowledge_qa.match("https://huggingface.co/papers/2401.12345")
    assert knowledge_qa.match("https://linux.do/t/topic/98765")
    assert knowledge_qa.match("https://discuss.huggingface.co/t/transformers-help/54321")
    assert knowledge_qa.match("https://community.openai.com/t/api-question/11111")
    assert knowledge_qa.match("https://meta.discourse.org/t/new-feature/22222")
    assert knowledge_qa.match("https://discuss.python.org/t/pep-xyz/33333")
    assert knowledge_qa.match("https://forums.swift.org/t/concurrency/44444")


def test_wikipedia_extract_preserves_sections(monkeypatch):
    def fake_json(url: str, **kwargs):
        if "/rest_v1/page/summary/" in url:
            return {
                "title": "Attention Is All You Need",
                "pageid": 555,
                "description": "2017 landmark paper",
                "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Attention_Is_All_You_Need"}},
            }
        return {
            "query": {
                "pages": {
                    "555": {
                        "pageid": 555,
                        "title": "Attention Is All You Need",
                        "thumbnail": {"source": "https://upload.wikimedia.org/thumb.png"},
                        "extract": "Intro paragraph.\n\n== Architecture ==\nSelf-attention mechanism.\n\n=== Multi-Head ===\nParallel heads.",
                    }
                }
            }
        }

    monkeypatch.setattr(knowledge_qa, "fetch_json_api", fake_json)
    item = knowledge_qa.extract("https://en.wikipedia.org/wiki/Attention_Is_All_You_Need")

    assert item.platform == "wikipedia"
    assert item.info.content_type == "article"
    assert item.info.pic == "https://upload.wikimedia.org/thumb.png"
    assert {"type": "heading", "level": 2, "text": "Architecture"} in item.blocks
    assert {"type": "heading", "level": 3, "text": "Multi-Head"} in item.blocks
    assert len(item.info.metadata["sections"]) == 3


def test_stackoverflow_renders_question_and_code_answers(monkeypatch):
    def fake_json(url: str, **kwargs):
        if "/answers?" in url:
            return {
                "items": [
                    {
                        "score": 15,
                        "is_accepted": False,
                        "owner": {"display_name": "LowVote"},
                        "body": "<p>Unaccepted answer</p>",
                    },
                    {
                        "score": 42,
                        "is_accepted": True,
                        "owner": {"display_name": "AcceptedDev"},
                        "body": "<p>Use pathlib:</p><pre><code>from pathlib import Path\nPath('a').read_text()</code></pre>",
                    },
                ]
            }
        return {
            "items": [
                {
                    "title": "How to read a file in Python?",
                    "score": 99,
                    "tags": ["python"],
                    "link": "https://stackoverflow.com/questions/12345/how-to-read",
                    "owner": {"display_name": "Asker", "profile_image": "https://i.sstatic.net/a.png"},
                    "body": "<p>Question body here.</p>",
                }
            ]
        }

    monkeypatch.setattr(knowledge_qa, "fetch_json_api", fake_json)
    item = knowledge_qa.extract("https://stackoverflow.com/questions/12345/how-to-read")

    assert item.platform == "stackoverflow"
    assert item.info.content_type == "answer"
    assert item.info.external_id == "12345"
    assert any(b.get("type") == "heading" and "已采纳回答 · AcceptedDev" in b.get("text", "") for b in item.blocks)
    assert {"type": "code", "text": "from pathlib import Path\nPath('a').read_text()"} in item.blocks


def test_arxiv_and_huggingface_papers(monkeypatch):
    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
      <entry>
        <id>http://arxiv.org/abs/2401.12345v1</id>
        <published>2024-01-22T00:00:00Z</published>
        <title>Scaling Laws for Retrieval</title>
        <summary>We study scaling behavior across dense retrieval models.</summary>
        <author><name>Alice Smith</name></author>
        <author><name>Bob Jones</name></author>
        <category term="cs.CL"/>
        <link title="pdf" href="https://arxiv.org/pdf/2401.12345v1" rel="related"/>
        <link href="https://arxiv.org/abs/2401.12345v1" rel="alternate"/>
      </entry>
    </feed>
    """.encode("utf-8")

    monkeypatch.setattr(knowledge_qa, "fetch_response", lambda url, **kwargs: (atom_xml, url, "application/atom+xml", {}))
    monkeypatch.setattr(
        knowledge_qa,
        "fetch_html_page",
        lambda url, **kwargs: (
            "<html><body><article class='ltx_document'><h2>1 Introduction</h2><p>"
            + ("Retrieval augmented systems benefit greatly from scaling. " * 4)
            + "</p></article></body></html>",
            url,
        ),
    )

    arxiv_item = knowledge_qa.extract("https://arxiv.org/abs/2401.12345")
    assert arxiv_item.platform == "arxiv"
    assert arxiv_item.info.content_type == "article"
    assert arxiv_item.info.title == "Scaling Laws for Retrieval"
    assert arxiv_item.info.metadata["has_full_html"] is True
    assert {"type": "heading", "level": 2, "text": "1 Introduction"} in arxiv_item.blocks

    # HuggingFace URL preserves platform="huggingface" even when HTML section fetch is unavailable
    monkeypatch.setattr(
        knowledge_qa,
        "fetch_html_page",
        lambda url, **kwargs: (_ for _ in ()).throw(VideoSummaryError("404")),
    )
    hf_item = knowledge_qa.extract("https://huggingface.co/papers/2401.12345")
    assert hf_item.platform == "huggingface"
    assert hf_item.info.metadata["has_full_html"] is False
    assert "We study scaling behavior" in hf_item.transcript[0].text


def test_discourse_topic_json_extraction(monkeypatch):
    discourse_json = {
        "title": "Best practices for local LLM serving",
        "slug": "best-practices-local-llm",
        "posts_count": 2,
        "post_stream": {
            "posts": [
                {
                    "post_number": 1,
                    "username": "op_user",
                    "name": "OP User",
                    "avatar_template": "/user_avatar/linux.do/op_user/{size}/1.png",
                    "cooked": "<p>Here is our benchmark setup.</p><pre><code>vllm serve model</code></pre>",
                },
                {
                    "post_number": 2,
                    "username": "helper",
                    "name": "Helper",
                    "cooked": "<blockquote>Use quantized KV cache</blockquote><p>Saves 40% VRAM.</p>",
                },
            ]
        },
    }
    monkeypatch.setattr(knowledge_qa, "fetch_json_api", lambda url, **kwargs: discourse_json)

    item = knowledge_qa.extract("https://linux.do/t/best-practices-local-llm/4567")
    assert item.platform == "discourse"
    assert item.info.content_type == "post"
    assert item.info.owner_pic == "https://linux.do/user_avatar/linux.do/op_user/120/1.png"
    assert {"type": "code", "text": "vllm serve model"} in item.blocks
    assert {"type": "heading", "level": 2, "text": "回复 #2 · Helper"} in item.blocks
    assert {"type": "quote", "text": "Use quantized KV cache"} in item.blocks


# ── Podcasts & RSS ───────────────────────────────────────────────────────────

def test_apple_podcasts_single_and_collection(monkeypatch):
    itunes_payload = {
        "results": [
            {
                "wrapperType": "collection",
                "kind": "podcast",
                "collectionName": "Tech Talk Weekly",
                "artistName": "Tech Host",
                "artworkUrl600": "https://is1-ssl.mzstatic.com/show.jpg",
                "feedUrl": "https://example.com/podcast.xml",
            },
            {
                "wrapperType": "podcastEpisode",
                "trackId": 1000654321,
                "trackName": "Episode 42: Compilers",
                "episodeUrl": "https://cdn.example.com/ep42.mp3",
                "description": "<p>Compiler optimization deep dive.</p>",
                "trackTimeMillis": 3600000,
                "artworkUrl600": "https://is1-ssl.mzstatic.com/ep42.jpg",
            },
            {
                "wrapperType": "podcastEpisode",
                "trackId": 1000654320,
                "trackName": "Episode 41: Linkers",
                "episodeUrl": "https://cdn.example.com/ep41.mp3",
                "trackTimeMillis": 1800000,
            },
        ]
    }
    monkeypatch.setattr(podcasts_rss, "fetch_json_api", lambda url, **kwargs: itunes_payload)

    ep_url = "https://podcasts.apple.com/us/podcast/tech-talk/id123456?i=1000654321"
    show_url = "https://podcasts.apple.com/us/podcast/tech-talk/id123456"
    assert podcasts_rss.match(ep_url)
    assert not podcasts_rss.match_collection(ep_url)
    assert podcasts_rss.match_collection(show_url)

    item = podcasts_rss.extract(ep_url)
    assert item.platform == "apple_podcasts"
    assert item.info.content_type == "audio"
    assert item.media_url == "https://cdn.example.com/ep42.mp3"
    assert item.info.duration == 3600
    assert item.requires_asr is True
    assert "Compiler optimization deep dive." in item.info.description

    collection = podcasts_rss.extract_collection(show_url)
    assert len(collection) == 2
    assert collection[0]["platform"] == "apple_podcasts"
    assert collection[0]["url"] == "https://podcasts.apple.com/podcast/id123456?i=1000654321"
    assert collection[1]["duration"] == 1800


def test_rss_audio_podcast_and_article_and_collection(monkeypatch):
    assert podcasts_rss.match("https://example.com/feed.xml")
    assert podcasts_rss.match("https://example.com/feed")
    assert podcasts_rss.match("feed://example.com/podcast.rss")
    assert podcasts_rss.match("https://feeds.feedburner.com/example")
    assert not podcasts_rss.match("https://example.com/sitemap.xml")

    podcast_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
      <channel>
        <title>Indie Pod</title>
        <item>
          <title>Ep 1: Launch</title>
          <link>https://example.com/ep1</link>
          <guid>ep-1</guid>
          <description><![CDATA[<p>Show notes here.</p>]]></description>
          <itunes:duration>01:02:03</itunes:duration>
          <enclosure url="https://cdn.example.com/ep1.mp3" type="audio/mpeg" length="12345"/>
        </item>
        <item>
          <title>Ep 0: Trailer</title>
          <link>https://example.com/ep0</link>
          <enclosure url="https://cdn.example.com/ep0.mp3" type="audio/mpeg" length="1000"/>
        </item>
      </channel>
    </rss>"""

    monkeypatch.setattr(podcasts_rss, "fetch_response", lambda url, **kwargs: (podcast_rss, url, "application/rss+xml", {}))
    audio_item = podcasts_rss.extract("feed://example.com/podcast.rss")
    assert audio_item.platform == "rss"
    assert audio_item.info.content_type == "audio"
    assert audio_item.media_url == "https://cdn.example.com/ep1.mp3"
    assert audio_item.info.duration == 3723
    assert audio_item.requires_asr is True

    entries = podcasts_rss.extract_collection("https://example.com/podcast.rss")
    assert len(entries) == 2
    assert entries[0]["title"] == "Ep 1: Launch"
    assert entries[0]["duration"] == 3723

    # Atom article feed without enclosure -> article
    atom_feed = b"""<?xml version="1.0" encoding="utf-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Engineering Blog</title>
      <entry>
        <title>Zero-Copy Parsers</title>
        <link href="https://example.com/posts/zero-copy"/>
        <id>tag:example.com,2026:1</id>
        <content type="html">&lt;h2&gt;Overview&lt;/h2&gt;&lt;p&gt;Fast parsing techniques.&lt;/p&gt;</content>
      </entry>
    </feed>"""
    monkeypatch.setattr(podcasts_rss, "fetch_response", lambda url, **kwargs: (atom_feed, url, "application/atom+xml", {}))
    article_item = podcasts_rss.extract("https://example.com/atom.xml")
    assert article_item.platform == "rss"
    assert article_item.info.content_type == "article"
    assert article_item.requires_asr is False
    assert "Fast parsing techniques." in article_item.transcript[0].text


def test_rss_ssrf_blocks_private_feed_url():
    with pytest.raises(VideoSummaryError, match="禁止访问"):
        podcasts_rss.extract("feed://127.0.0.1/private.rss")


# ── gallery-dl Extractor ─────────────────────────────────────────────────────

def test_gallerydl_match_excludes_tier1_and_generic():
    assert gallerydl.match("https://www.pixiv.net/en/artworks/123456")
    assert gallerydl.match("https://www.artstation.com/artwork/abcde")
    assert gallerydl.match("https://www.flickr.com/photos/user/123456")
    assert not gallerydl.match("https://x.com/user/status/123456")
    assert not gallerydl.match("https://www.reddit.com/r/python/comments/abc/test/")
    assert not gallerydl.match("https://www.instagram.com/p/abc123/")
    assert not gallerydl.match("https://weibo.com/123/abc")
    assert not gallerydl.match("https://example.com/photo.jpg")
    assert not gallerydl.match("http://127.0.0.1/gallery")


def test_gallerydl_extract_bounded_images_and_ocr(monkeypatch):
    import gallery_dl.job as gdl_job

    fake_urls = [f"https://i.pximg.net/img-original/img/p{i}.png" for i in range(40)]

    class _FakeDataJob:
        def __init__(self, url, file=None, resolve=4):
            self.url = url
            self.data_urls = []
            self.data_post = []
            self.data_meta = []
            self.exception = None

        def run(self):
            self.data_urls = list(fake_urls)
            self.data_post = [{"id": "123456", "title": "Artwork Title", "user": {"name": "Illustrator"}, "caption": "Short"}]

    monkeypatch.setattr(gdl_job, "DataJob", _FakeDataJob)
    monkeypatch.setattr("platforms.extractors.webpage.maybe_ocr_images", lambda imgs, **kw: "Image Text OCR")

    item = gallerydl.extract("https://www.pixiv.net/en/artworks/123456")

    assert item.platform == "pixiv"
    assert item.info.content_type == "note"
    assert item.info.title == "Artwork Title"
    assert item.info.author == "Illustrator"
    assert len(item.images) == gallerydl.MAX_GALLERY_IMAGES
    assert any(b.get("type") == "ocr_text" for b in item.blocks)
    assert "Image Text OCR" in item.transcript[0].text


def test_gallerydl_extract_falls_back_to_og_on_failure(monkeypatch):
    import gallery_dl.job as gdl_job

    class _FailingJob:
        def __init__(self, url, file=None, resolve=4):
            self.data_urls = []
            self.data_post = []
            self.data_meta = []
            self.exception = RuntimeError("403")

        def run(self):
            pass

    monkeypatch.setattr(gdl_job, "DataJob", _FailingJob)
    og_html = (
        "<html><head>"
        "<meta property='og:title' content='ArtStation Piece'>"
        "<meta property='og:description' content='Detailed 3D concept art render description for fallback verification.'>"
        "<meta property='og:image' content='https://cdna.artstation.com/p/assets/render.jpg'>"
        "</head><body></body></html>"
    )
    monkeypatch.setattr(gallerydl, "fetch_html_page", lambda url, **kwargs: (og_html, url))
    monkeypatch.setattr("platforms.extractors.webpage.maybe_ocr_images", lambda imgs, **kw: "")

    item = gallerydl.extract("https://www.artstation.com/artwork/xyz")
    assert item.platform == "artstation"
    assert item.info.content_type == "note"
    assert item.images == ["https://cdna.artstation.com/p/assets/render.jpg"]


def test_pixiv_fallback_ignores_decorative_embed_image(monkeypatch):
    html = (
        '<meta property="og:description" content="Public artwork description">'
        '<meta property="og:image" content="https://embed.pixiv.net/decorate.php?illust_id=123456">'
    )
    monkeypatch.setattr(gallerydl, "fetch_html_page", lambda url: (html, url))

    item = gallerydl._fallback_from_webpage_metadata("https://www.pixiv.net/artworks/123456", "pixiv")

    assert not item.images
    assert item.transcript[0].text == "Public artwork description"


# ── Universal Webpage Fallback ───────────────────────────────────────────────

def test_webpage_match_and_ssrf_safety(monkeypatch):
    assert webpage.match("https://example.com/article")
    assert webpage.match("http://example.org/post")
    assert not webpage.match("ftp://example.com/file")
    assert not webpage.match("file:///etc/passwd")

    with pytest.raises(VideoSummaryError, match="禁止访问"):
        webpage.extract("http://127.0.0.1/admin")

    # Redirect target to private IP is blocked
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse("<html></html>", "http://192.168.1.1/internal"),
    )
    with pytest.raises(VideoSummaryError, match="禁止访问"):
        webpage.extract("https://example.com/redir")


def test_webpage_direct_audio_video_and_rss_content_types(monkeypatch):
    # Direct audio/* Content-Type does not read stream and sets requires_asr=True
    audio_resp = _FakeHTTPResponse(b"ID3" + b"\x00" * 100, "https://cdn.example.com/talk.mp3", {"Content-Type": "audio/mpeg"})
    monkeypatch.setattr(webpage.urllib.request, "urlopen", lambda req, timeout=20: audio_resp)
    audio_item = webpage.extract("https://cdn.example.com/talk.mp3")
    assert audio_item.platform == "webpage"
    assert audio_item.info.content_type == "audio"
    assert audio_item.media_url == "https://cdn.example.com/talk.mp3"
    assert audio_item.requires_asr is True
    assert audio_resp._stream.tell() == 0

    # Direct video/* Content-Type
    video_resp = _FakeHTTPResponse(b"\x00\x00\x00\x18ftyp", "https://cdn.example.com/demo.mp4", {"Content-Type": "video/mp4"})
    monkeypatch.setattr(webpage.urllib.request, "urlopen", lambda req, timeout=20: video_resp)
    video_item = webpage.extract("https://cdn.example.com/demo.mp4")
    assert video_item.info.content_type == "video"
    assert video_item.requires_asr is True

    # Feed without a recognizable extension is parsed from the already-fetched body.
    rss_resp = _FakeHTTPResponse(
        b'<rss version="2.0"><channel><title>Podcast</title><item><title>Episode</title>'
        b'<enclosure url="episode.mp3" type="audio/mpeg"/></item></channel></rss>',
        "https://cdn.example.com/shows/custom-feed",
        {"Content-Type": "application/rss+xml"},
    )
    called: list[str] = []

    def serve_feed(req, timeout=20):
        called.append(req.full_url)
        return rss_resp

    monkeypatch.setattr(webpage.urllib.request, "urlopen", serve_feed)
    delegated = webpage.extract("https://example.com/custom-feed")
    assert called == ["https://example.com/custom-feed"]
    assert delegated.platform == "rss"
    assert delegated.info.title == "Episode"
    assert delegated.media_url == "https://cdn.example.com/shows/episode.mp3"


def test_rss_relative_enclosures_from_redirected_feed(monkeypatch):
    rss = b'''<rss version="2.0"><channel><title>Podcast</title>
        <item><title>Episode</title><enclosure url="../audio/episode.mp3" type="audio/mpeg"/></item>
        </channel></rss>'''
    url = "https://example.com/feed.xml"
    redirected = "https://cdn.example.com/podcasts/feed.xml"
    monkeypatch.setattr(podcasts_rss, "fetch_response", lambda *args, **kwargs: (rss, redirected, "", {}))
    assert podcasts_rss.extract(url).media_url == "https://cdn.example.com/audio/episode.mp3"
    assert podcasts_rss.extract_collection(url)[0]["url"] == "https://cdn.example.com/audio/episode.mp3"


def test_webpage_keeps_open_graph_canonical_url(monkeypatch):
    url = "https://example.com/post?ref=tracking"
    page = (
        '<html><head><meta property="og:url" content="/post"><title>Example</title></head>'
        f'<body><article><p>{"This is a paragraph with enough article text. " * 6}</p></article></body></html>'
    )
    monkeypatch.setattr(webpage, "fetch_response", lambda *args, **kwargs: (page.encode(), url, "text/html", {}))
    assert webpage.extract(url).info.metadata["canonical_url"] == "https://example.com/post"


def test_webpage_jsonld_video_object_and_article_blocks(monkeypatch):
    # JSON-LD VideoObject with tiny text -> video item requiring ASR
    video_page = """
    <html><head>
      <title>Webinar Recording</title>
      <script type="application/ld+json">
        {"@type": "VideoObject", "name": "Keynote", "contentUrl": "https://cdn.example.com/keynote.mp4"}
      </script>
    </head><body><main><p>Watch keynote.</p></main></body></html>
    """
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(video_page, "https://example.com/webinar"),
    )
    vid_item = webpage.extract("https://example.com/webinar")
    assert vid_item.info.content_type == "video"
    assert vid_item.media_url == "https://cdn.example.com/keynote.mp4"
    assert vid_item.requires_asr is True

    # Rich article HTML with headings, code block, blockquote, and relative image
    article_html = """
    <html><head>
      <meta property="og:title" content="Architecture Guide">
      <meta name="author" content="Staff Eng">
    </head><body>
      <article>
        <h1>Architecture Guide</h1>
        <p>Designing resilient distributed services requires careful attention to backpressure, timeouts, and observability across boundaries.</p>
        <h2>Code Example</h2>
        <pre><code>def retry(fn):\n    return fn()</code></pre>
        <blockquote>Simplicity is prerequisite for reliability.</blockquote>
        <p>By isolating failure domains and bounding queues cleanly, systems stay responsive even under heavy partial degradation.</p>
        <img src="/img/diagram.png">
      </article>
    </body></html>
    """
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(article_html, "https://example.com/posts/arch"),
    )
    art_item = webpage.extract("https://example.com/posts/arch")
    assert art_item.platform == "webpage"
    assert art_item.info.content_type == "article"
    assert art_item.info.title == "Architecture Guide"
    assert art_item.info.author == "Staff Eng"
    assert {"type": "code", "text": "def retry(fn):\n    return fn()"} in art_item.blocks
    assert {"type": "quote", "text": "Simplicity is prerequisite for reliability."} in art_item.blocks
    assert "https://example.com/img/diagram.png" in (art_item.images or [])


def test_webpage_gbk_charset_and_blocked_shell_error(monkeypatch):
    gbk_html = (
        '<html><head><meta charset="gbk"><title>中文测试</title></head>'
        '<body><article><p>这是一篇使用 GBK 编码发布的中文长篇文章内容，用于验证编码检测逻辑是否正常工作。</p></article></body></html>'
    ).encode("gbk")
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(gbk_html, "https://example.cn/news/1", {"Content-Type": "text/html"}),
    )
    gbk_item = webpage.extract("https://example.cn/news/1")
    assert "中文长篇文章内容" in gbk_item.transcript[0].text

    blocked_html = "<html><head><title>Just a moment...</title></head><body><div id='root'>Enable JavaScript and cookies to continue</div></body></html>"
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(blocked_html, "https://example.com/protected"),
    )
    with pytest.raises(VideoSummaryError, match="暂不支持该链接"):
        webpage.extract("https://example.com/protected")


def test_webpage_delegates_substack_custom_domain(monkeypatch):
    preloads = {
        "post": {
            "id": 501,
            "slug": "custom-post",
            "title": "Custom Domain Newsletter",
            "body_html": "<p>Published on a custom Substack domain with full text.</p>",
        }
    }
    html = (
        '<html><head><meta name="generator" content="Substack"></head>'
        f"<body><script>window._preloads = JSON.parse({json.dumps(json.dumps(preloads))});</script></body></html>"
    )
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(html, "https://www.stratechery.example/p/custom-post"),
    )
    item = webpage.extract("https://www.stratechery.example/p/custom-post")
    assert item.platform == "substack"
    assert item.info.title == "Custom Domain Newsletter"
    assert "custom Substack domain" in item.transcript[0].text


def test_apple_podcasts_rss_fallback_when_episode_url_missing(monkeypatch):
    itunes_payload = {
        "results": [
            {
                "wrapperType": "collection",
                "kind": "podcast",
                "collectionName": "Fallback Show",
                "artistName": "Host",
                "artworkUrl600": "https://cdn.example.com/show.jpg",
                "feedUrl": "https://example.com/feed.xml",
            }
        ]
    }
    rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Fallback Show</title>
      <item>
        <title>Old Episode</title>
        <guid>ep-9999</guid>
        <description>Show notes from RSS.</description>
        <enclosure url="https://cdn.example.com/old.mp3" type="audio/mpeg"/>
      </item>
    </channel></rss>"""

    monkeypatch.setattr(podcasts_rss, "fetch_json_api", lambda url, **kwargs: itunes_payload)
    monkeypatch.setattr(podcasts_rss, "fetch_response", lambda url, **kwargs: (rss_xml, url, "application/rss+xml", {}))

    item = podcasts_rss.extract("https://podcasts.apple.com/podcast/fallback/id555?i=9999")
    assert item.platform == "apple_podcasts"
    assert item.info.content_type == "audio"
    assert item.media_url == "https://cdn.example.com/old.mp3"
    assert item.requires_asr is True


def test_arxiv_rejects_xxe_doctype(monkeypatch):
    bad_xml = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><feed/>'
    monkeypatch.setattr(knowledge_qa, "fetch_response", lambda url, **kwargs: (bad_xml, url, "application/xml", {}))

    with pytest.raises(VideoSummaryError, match="DTD"):
        knowledge_qa.extract("https://arxiv.org/abs/2401.12345")


def test_wikipedia_and_telegraph_html_fallbacks(monkeypatch):
    # Wikipedia REST HTML fallback when query API fails
    def fake_wiki_json(url: str, **kwargs):
        if "/rest_v1/page/summary/" in url:
            return {"title": "Python", "pageid": 10}
        raise VideoSummaryError("extracts disabled")

    monkeypatch.setattr(knowledge_qa, "fetch_json_api", fake_wiki_json)
    monkeypatch.setattr(
        knowledge_qa,
        "fetch_html_page",
        lambda url, **kwargs: ("<html><body><h2>History</h2><p>Python was created by Guido.</p></body></html>", url),
    )
    wiki_item = knowledge_qa.extract("https://en.wikipedia.org/wiki/Python")
    assert wiki_item.platform == "wikipedia"
    assert "Python was created by Guido." in wiki_item.transcript[0].text

    # Telegraph HTML fallback when API returns ok=False
    monkeypatch.setattr(global_publishing, "fetch_json_api", lambda url, **kwargs: {"ok": False})
    monkeypatch.setattr(
        global_publishing,
        "fetch_html_page",
        lambda url, **kwargs: ("<html><head><title>TG Fallback</title></head><body><article><p>Fallback body.</p></article></body></html>", url),
    )
    tg_item = global_publishing.extract("https://telegra.ph/Fallback-01-01")
    assert tg_item.platform == "telegraph"
    assert "Fallback body." in tg_item.transcript[0].text


def test_webpage_jsonld_audio_and_xml_feed_sniffing(monkeypatch):
    audio_page = """
    <html><head>
      <title>Podcast Web Page</title>
      <script type="application/ld+json">
        {"@type": "AudioObject", "name": "Ep 7", "contentUrl": "https://cdn.example.com/ep7.m4a"}
      </script>
    </head><body><p>Listen now.</p></body></html>
    """
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(audio_page, "https://example.com/pod/ep7"),
    )
    aud_item = webpage.extract("https://example.com/pod/ep7")
    assert aud_item.info.content_type == "audio"
    assert aud_item.media_url == "https://cdn.example.com/ep7.m4a"
    assert aud_item.requires_asr is True

    # A generic XML MIME type still supports recognizing a feed by its body.
    rss = (b"<?xml version='1.0'?><rss version='2.0'><channel><title>XML Feed</title>"
           b"<item><title>XML item</title><description>Article body.</description></item></channel></rss>")
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(rss, "https://example.com/xml", {"Content-Type": "text/xml"}),
    )
    sniffed = webpage.extract("https://example.com/xml")
    assert sniffed.platform == "rss"
    assert sniffed.info.title == "XML item"


def test_global_publishing_fallbacks_and_edge_cases(monkeypatch):
    # Substack only_paid empty article raises
    monkeypatch.setattr(
        global_publishing,
        "fetch_json_api",
        lambda url, **kwargs: {"id": 1, "title": "Paid", "audience": "only_paid", "body_html": ""},
    )
    monkeypatch.setattr(
        global_publishing,
        "fetch_html_page",
        lambda url, **kwargs: ("<html><body>No body</body></html>", url),
    )
    with pytest.raises(VideoSummaryError, match="Substack"):
        global_publishing.extract("https://demo.substack.com/p/paid-only")

    # Dev.to cross-post keeps dev.to source_url while preserving external canonical_url in metadata
    monkeypatch.setattr(
        global_publishing,
        "fetch_json_api",
        lambda url, **kwargs: {
            "id": 2,
            "title": "Cross Post",
            "url": "https://dev.to/u/cross-post",
            "canonical_url": "https://myblog.example.com/cross-post",
            "user": {"name": "Author"},
            "body_html": "<p>Cross posted content.</p>",
        },
    )
    cross_item = global_publishing.extract("https://dev.to/u/cross-post")
    assert cross_item.source_url == "https://dev.to/u/cross-post"
    assert cross_item.info.metadata["canonical_url"] == "https://myblog.example.com/cross-post"

    # Hashnode HTML fallback when __NEXT_DATA__ is absent
    monkeypatch.setattr(
        global_publishing,
        "fetch_html_page",
        lambda url, **kwargs: ("<html><head><title>HN HTML</title></head><body><div class='prose'><p>Hashnode fallback body.</p></div></body></html>", url),
    )
    hn_item = global_publishing.extract("https://eng.hashnode.dev/fallback-post")
    assert hn_item.platform == "hashnode"
    assert "Hashnode fallback body." in hn_item.transcript[0].text

    # Telegram pure text post + error post
    monkeypatch.setattr(
        global_publishing,
        "fetch_html_page",
        lambda url, **kwargs: (
            "<div class='tgme_widget_message'><div class='tgme_widget_message_author_name'>Ch</div>"
            "<div class='tgme_widget_message_text'>Pure text update from channel.</div></div>",
            url,
        ),
    )
    tg_post = global_publishing.extract("https://t.me/tech_news/55")
    assert tg_post.info.content_type == "post"

    monkeypatch.setattr(
        global_publishing,
        "fetch_html_page",
        lambda url, **kwargs: ("<div class='tgme_widget_message_error'>Post not found</div>", url),
    )
    with pytest.raises(VideoSummaryError, match="Telegram"):
        global_publishing.extract("https://t.me/tech_news/999")


def test_knowledge_qa_html_fallbacks(monkeypatch):
    # StackOverflow HTML fallback
    monkeypatch.setattr(
        knowledge_qa,
        "fetch_json_api",
        lambda url, **kwargs: (_ for _ in ()).throw(VideoSummaryError("throttle")),
    )
    so_html = (
        "<html><head><title>SO Fallback</title></head><body>"
        "<div id='question'><div class='s-prose'><p>Question?</p></div></div>"
        "<div class='answer accepted-answer'><div class='s-prose'><pre><code>x = 1</code></pre></div></div>"
        "</body></html>"
    )
    monkeypatch.setattr(knowledge_qa, "fetch_html_page", lambda url, **kwargs: (so_html, url))
    so_item = knowledge_qa.extract("https://stackoverflow.com/questions/999/test")
    assert so_item.info.content_type == "answer"
    assert {"type": "code", "text": "x = 1"} in so_item.blocks

    # Discourse HTML fallback
    disc_html = (
        "<html><head><title>Discourse Topic</title></head><body>"
        "<div class='topic-body'><div class='cooked'><p>OP post text.</p></div></div>"
        "<div class='topic-body'><div class='cooked'><p>Reply text.</p></div></div>"
        "</body></html>"
    )
    monkeypatch.setattr(knowledge_qa, "fetch_html_page", lambda url, **kwargs: (disc_html, url))
    disc_item = knowledge_qa.extract("https://discuss.python.org/t/topic/123")
    assert disc_item.platform == "discourse"
    assert "Reply text." in disc_item.transcript[0].text


def test_podcasts_rss_ssrf_derived_urls_and_gallerydl_mastodon_excluded(monkeypatch):
    # Derived private audio enclosure triggers SSRF block
    bad_rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Pod</title>
      <item><title>Bad Ep</title><enclosure url="http://127.0.0.1/internal.mp3" type="audio/mpeg"/></item>
    </channel></rss>"""
    monkeypatch.setattr(podcasts_rss, "fetch_response", lambda url, **kwargs: (bad_rss, url, "application/rss+xml", {}))
    with pytest.raises(VideoSummaryError, match="禁止访问"):
        podcasts_rss.extract("https://example.com/feed.xml")

    # Relative/unsafe RSS entry link is sanitized to feed_url / ignored
    rel_rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Blog</title>
      <item><title>Post</title><link>javascript:alert(1)</link><description>Body text.</description></item>
    </channel></rss>"""
    monkeypatch.setattr(podcasts_rss, "fetch_response", lambda url, **kwargs: (rel_rss, url, "application/rss+xml", {}))
    art = podcasts_rss.extract("https://example.com/feed.xml")
    assert art.source_url == "https://example.com/feed.xml"

    # Mastodon excluded from gallerydl
    assert not gallerydl.match("https://mastodon.social/@user/123456")

    # Non-image & unsafe URLs filtered in gallerydl
    import gallery_dl.job as gdl_job

    class _MixedJob:
        def __init__(self, url, file=None, resolve=4):
            self.data_urls = [
                "http://127.0.0.1/secret.png",
                "https://cdn.example.com/video.mp4",
                "https://cdn.example.com/valid.jpg",
            ]
            self.data_post = [{"title": "Mixed", "description": "Gallery caption long enough to skip OCR cleanly " * 4}]
            self.data_meta = []
            self.exception = None

        def run(self):
            pass

    monkeypatch.setattr(gdl_job, "DataJob", _MixedJob)
    g_item = gallerydl.extract("https://www.pixiv.net/en/artworks/777")
    assert g_item.images == ["https://cdn.example.com/valid.jpg"]


def test_webpage_max_bytes_limit_and_pre_br_handling(monkeypatch):
    # Response exceeding MAX_TEXT_FETCH_BYTES raises VideoSummaryError
    huge = b"a" * (webpage.MAX_TEXT_FETCH_BYTES + 10)
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(huge, "https://example.com/huge"),
    )
    with pytest.raises(VideoSummaryError, match="大小限制"):
        webpage.extract("https://example.com/huge")

    # <pre> with <br> preserves newlines & <picture><source srcset> wins over data: URI placeholder (via BS4 fallback)
    monkeypatch.setattr(webpage, "_extract_with_trafilatura", lambda h, u: "")
    html = """
    <html><head><title>Code & Picture</title></head><body><article>
      <p>Introduction paragraph explaining how code formatting and responsive picture tags work across modern static site generators.</p>
      <pre><code>line1<br>line2</code></pre>
      <picture><source srcset="https://example.com/high.webp"><img src="data:image/gif;base64,R0lGOD"></picture>
    </article></body></html>
    """
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(html, "https://example.com/code-pic"),
    )
    item = webpage.extract("https://example.com/code-pic")
    assert {"type": "code", "text": "line1\nline2"} in item.blocks
    assert "https://example.com/high.webp" in (item.images or [])

    # _SafeRedirectHandler blocks private redirects and strips Cookie on cross-host redirects
    import urllib.request
    import zlib

    handler = webpage._SafeRedirectHandler()
    req = urllib.request.Request("https://a.example.com/start", headers={"Cookie": "sid=secret"})
    with pytest.raises(VideoSummaryError, match="禁止访问"):
        handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1/internal")
    cross_req = handler.redirect_request(req, None, 302, "Found", {}, "https://b.example.com/end")
    assert cross_req is not None
    assert "Cookie" not in cross_req.headers

    # Bounded gzip decompression rejects zip bombs
    bomb = zlib.compress(b"x" * 2048)
    with pytest.raises(VideoSummaryError, match="大小限制"):
        webpage._decompress_bytes(bomb, "deflate", max_bytes=1024)


def test_global_universal_regressions(monkeypatch):
    # 1. gallerydl excludes bit.ly / t.co / urlshortener category and propagates SSRF VideoSummaryError
    assert not gallerydl.match("https://bit.ly/3xyz")
    assert not gallerydl.match("https://t.co/abc")

    class _ShortenerExt:
        category = "urlshortener"
        basecategory = ""

    monkeypatch.setattr(gallerydl, "_find_extractor", lambda u: _ShortenerExt())
    assert not gallerydl.match("https://tinyurl.com/abc")

    import requests

    sess = requests.Session()
    gallerydl._install_safe_session_guard(sess)
    req = requests.Request("GET", "http://127.0.0.1/secret").prepare()
    with pytest.raises(VideoSummaryError, match="禁止访问"):
        sess.send(req)

    import gallery_dl.job as gdl_job

    class _SSRFJob:
        def __init__(self, url, file=None, resolve=4):
            self.data_urls = []
            self.data_post = []
            self.data_meta = []
            self.exception = VideoSummaryError("禁止访问本地或私有内网地址: 127.0.0.1")

        def run(self):
            pass

    monkeypatch.setattr(gdl_job, "DataJob", _SSRFJob)
    with pytest.raises(VideoSummaryError, match="禁止访问"):
        gallerydl.extract("https://www.pixiv.net/en/artworks/999")

    # 2. webpage rejects PDF/binary blobs, handles octet-stream .mp3, and delegates non-.rss feed via raw_bytes
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(b"%PDF-1.5\n1 0 obj\n", "https://example.com/doc.pdf", {"Content-Type": "application/pdf"}),
    )
    with pytest.raises(VideoSummaryError, match="暂不支持该链接的文件类型"):
        webpage.extract("https://example.com/doc.pdf")

    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(b"\x00\x01\x02\x03binary", "https://example.com/blob", {"Content-Type": "text/plain"}),
    )
    with pytest.raises(VideoSummaryError, match="暂不支持该链接的文件类型"):
        webpage.extract("https://example.com/blob")

    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(b"ID3", "https://cdn.example.com/track.mp3", {"Content-Type": "application/octet-stream"}),
    )
    oct_audio = webpage.extract("https://cdn.example.com/track.mp3")
    assert oct_audio.info.content_type == "audio"

    rss_xml = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>
      <item><title>Custom URL Ep</title><link>https://example.com/ep1</link><description>Detailed show notes here</description></item>
    </channel></rss>"""
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(rss_xml, "https://example.com/custom-feed", {"Content-Type": "application/rss+xml"}),
    )
    rss_item = webpage.extract("https://example.com/custom-feed")
    assert rss_item.platform == "rss"
    assert rss_item.info.title == "Custom URL Ep"

    # 3. knowledge_qa maps meta.stackoverflow.com distinctly
    site, origin = knowledge_qa._stackexchange_site("https://meta.stackoverflow.com/questions/123")
    assert site == "meta.stackoverflow"
    assert origin == "https://meta.stackoverflow.com"


def test_live_diagnosed_fixes_substack_arxiv_webpage(monkeypatch):
    # 1. Substack long written article with TTS audio_items stays article (not audio/ASR)
    long_html = "<p>" + ("Detailed written newsletter essay paragraph. " * 25) + "</p>"
    substack_post = {
        "id": 9903,
        "slug": "long-essay",
        "type": "newsletter",
        "title": "Long Written Essay",
        "audio_items": [{"audio_url": "https://cdn.substack.com/tts/long-essay.mp3"}],
        "body_html": long_html,
    }
    monkeypatch.setattr(global_publishing, "fetch_json_api", lambda url, **kwargs: substack_post)
    essay_item = global_publishing.extract("https://demo.substack.com/p/long-essay")
    assert essay_item.info.content_type == "article"
    assert essay_item.requires_asr is False
    assert essay_item.info.metadata["audio_url"] == "https://cdn.substack.com/tts/long-essay.mp3"
    assert "Detailed written newsletter essay" in essay_item.transcript[0].text

    # 2. arXiv Atom API 429 falls back cleanly to arxiv.org/abs HTML and HF /api/papers/{id}
    monkeypatch.setattr(
        knowledge_qa,
        "fetch_response",
        lambda url, **kwargs: (_ for _ in ()).throw(VideoSummaryError("请求失败: HTTP 429")),
    )
    abs_html = """
    <html><head>
      <meta name="citation_title" content="Attention Is All You Need"/>
      <meta name="citation_author" content="Ashish Vaswani"/>
      <meta name="citation_date" content="2017/06/12"/>
      <meta name="citation_pdf_url" content="https://arxiv.org/pdf/1706.03762"/>
    </head><body>
      <blockquote class="abstract">Abstract: The dominant sequence transduction models...</blockquote>
    </body></html>
    """
    monkeypatch.setattr(
        knowledge_qa,
        "fetch_html_page",
        lambda url, **kwargs: (abs_html, url) if "/abs/" in url else (_ for _ in ()).throw(VideoSummaryError("404")),
    )
    arxiv_item = knowledge_qa.extract("https://arxiv.org/abs/1706.03762")
    assert arxiv_item.platform == "arxiv"
    assert arxiv_item.info.title == "Attention Is All You Need"
    assert arxiv_item.info.author == "Ashish Vaswani"
    assert "dominant sequence transduction" in arxiv_item.transcript[0].text

    # arXiv URL also falls back to HF API when both Atom (HTML 429) and abs_html fail
    monkeypatch.setattr(
        knowledge_qa,
        "fetch_response",
        lambda url, **kwargs: (b"<!DOCTYPE html><html><body>Rate limited</body></html>", url, "text/html", {}),
    )
    monkeypatch.setattr(
        knowledge_qa,
        "fetch_html_page",
        lambda url, **kwargs: (_ for _ in ()).throw(VideoSummaryError("404")),
    )
    monkeypatch.setattr(
        knowledge_qa,
        "fetch_json_api",
        lambda url, **kwargs: {
            "title": "HF Fallback For Arxiv",
            "summary": "Transformer fallback summary.",
            "publishedAt": "2017-06-12T00:00:00Z",
            "authors": [{"name": "Ashish Vaswani"}],
        },
    )
    arxiv_hf_fallback = knowledge_qa.extract("https://arxiv.org/abs/1706.03762")
    assert arxiv_hf_fallback.platform == "arxiv"
    assert arxiv_hf_fallback.info.title == "HF Fallback For Arxiv"

    # Normal tutorial page containing "confirm that you have Python" must NOT be blocked
    normal_doc = "<html><head><title>Setup Guide</title></head><body><article><p>Run python --version to confirm that you have Python installed properly.</p></article></body></html>"
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(normal_doc, "https://example.com/setup"),
    )
    ok_doc = webpage.extract("https://example.com/setup")
    assert "confirm that you have Python" in ok_doc.transcript[0].text

    monkeypatch.setattr(
        knowledge_qa,
        "fetch_json_api",
        lambda url, **kwargs: {
            "title": "HF Attention Paper",
            "summary": "Transformer architecture without recurrence.",
            "publishedAt": "2017-06-12T00:00:00Z",
            "authors": [{"name": "Ashish Vaswani"}],
        },
    )
    hf_item = knowledge_qa.extract("https://huggingface.co/papers/1706.03762")
    assert hf_item.platform == "huggingface"
    assert hf_item.info.title == "HF Attention Paper"
    assert "Transformer architecture" in hf_item.transcript[0].text

    # 3. webpage rejects Vimeo/YouTube/Douban/Weibo verify shells
    vimeo_verify = "<html><head><title>The New Vimeo Player</title></head><body><p>Verify to continue To continue, please confirm that you are not a robot.</p></body></html>"
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(vimeo_verify, "https://vimeo.com/76979871"),
    )
    with pytest.raises(VideoSummaryError, match="暂不支持该链接"):
        webpage.extract("https://vimeo.com/76979871")

    yt_shell = "<html><head><title>- YouTube</title></head><body><p>关于 新闻 版权 联系我们 创作者</p></body></html>"
    monkeypatch.setattr(
        webpage.urllib.request,
        "urlopen",
        lambda req, timeout=20: _FakeHTTPResponse(yt_shell, "https://www.youtube.com/watch?v=x"),
    )
    with pytest.raises(VideoSummaryError, match="暂不支持该链接"):
        webpage.extract("https://www.youtube.com/watch?v=x")
