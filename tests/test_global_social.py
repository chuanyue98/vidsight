from __future__ import annotations

import base64
import json
import urllib.error
from email.message import EmailMessage
from pathlib import Path

import pytest

from core import VideoSummaryError
from platforms.base import ContentInfo, ContentItem
from platforms.extractors import (
    fediverse,
    github_ext,
    hackernews,
    instagram,
    reddit,
    twitter,
)


class _FakeResponse:
    def __init__(self, body: bytes | str, url: str = "https://example.com", charset: str = "utf-8"):
        self._body = body.encode(charset) if isinstance(body, str) else body
        self._url = url
        self.headers = EmailMessage()
        self.headers["content-type"] = f"text/plain; charset={charset}"

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            return self._body
        return self._body[:n]

    def geturl(self) -> str:
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeOpener:
    def __init__(self, handler):
        self._handler = handler

    def open(self, req, timeout=20):
        return self._handler(req)


# ═════════════════════════════════════════════════════════════════════════════
# 1. Twitter / X proxy hosts (vxtwitter / fixupx / fxtwitter)
# ═════════════════════════════════════════════════════════════════════════════


def test_twitter_proxy_hosts_match_and_spoof_rejection():
    assert twitter.match("https://vxtwitter.com/alice/status/123456789")
    assert twitter.match("https://fixupx.com/alice/status/123456789")
    assert twitter.match("https://fxtwitter.com/alice/status/123456789")
    assert twitter.match("https://www.vxtwitter.com/alice/status/123456789")
    assert twitter.match("https://d.fxtwitter.com/alice/status/123456789/en")
    assert not twitter.match("https://vxtwitter.com/alice")
    assert not twitter.match("https://attacker.com/vxtwitter.com/alice/status/123")
    assert not twitter.match("https://vxtwitter.com.evil.com/alice/status/123")


def test_twitter_normalize_proxy_url():
    assert twitter.normalize_twitter_url("https://vxtwitter.com/alice/status/999?s=20") == "https://x.com/alice/status/999?s=20"
    assert twitter.normalize_twitter_url("https://fixupx.com/bob/status/888") == "https://x.com/bob/status/888"
    assert twitter.normalize_twitter_url("https://fxtwitter.com/carol/status/777") == "https://x.com/carol/status/777"
    assert twitter.normalize_twitter_url("https://x.com/alice/status/999") == "https://x.com/alice/status/999"
    assert twitter.normalize_twitter_url("https://twitter.com/alice/status/999") == "https://twitter.com/alice/status/999"


def test_twitter_extract_proxy_host_normalizes_for_public_metadata(monkeypatch):
    seen_urls: list[str] = []

    def fake_ytdlp(u):
        seen_urls.append(u)
        raise VideoSummaryError("no video")

    monkeypatch.setattr(twitter.ytdlp, "extract", fake_ytdlp)
    monkeypatch.setattr(twitter, "fetch_tweet_result", lambda sid: {})
    monkeypatch.setattr(
        twitter,
        "fetch_fxtwitter_result",
        lambda u: (
            seen_urls.append(f"fx:{u}")
            or {
                "tweet": {
                    "url": "https://x.com/alice/status/12345",
                    "author": {"name": "Alice", "screen_name": "alice"},
                    "text": "Hello from proxy link",
                    "media": {},
                }
            }
        ),
    )

    item = twitter.extract("https://vxtwitter.com/alice/status/12345")
    assert item.platform == "twitter"
    assert item.info.external_id == "12345"
    assert item.transcript[0].text == "Hello from proxy link"
    assert seen_urls == ["fx:https://x.com/alice/status/12345"]


def test_twitter_extract_blocks_ssrf_url():
    with pytest.raises(VideoSummaryError):
        twitter.extract("http://127.0.0.1/user/status/12345")


# ═════════════════════════════════════════════════════════════════════════════
# 2. Reddit
# ═════════════════════════════════════════════════════════════════════════════


def test_reddit_match_variants_and_rejects_spoofs():
    assert reddit.match("https://www.reddit.com/r/Python/comments/1abcde/title/")
    assert reddit.match("https://old.reddit.com/r/Python/comments/1abcde")
    assert reddit.match("https://new.reddit.com/r/Python/comments/1abcde")
    assert reddit.match("https://www.reddit.com/r/Python/s/xyzShare")
    assert reddit.match("https://www.reddit.com/gallery/1abcde")
    assert reddit.match("https://redd.it/1abcde")
    assert reddit.match("https://v.redd.it/xyzvideo")
    assert reddit.match("https://i.redd.it/photo.jpg")

    assert not reddit.match("https://www.reddit.com/")
    assert not reddit.match("https://out.reddit.com/t3_123")
    assert not reddit.match("https://evilreddit.com/r/Python/comments/1abcde")
    assert not reddit.match("https://reddit.com.attacker.com/r/Python/comments/1abcde")
    assert not reddit.match("ftp://reddit.com/r/Python/comments/1abcde")


def test_reddit_redirect_ssrf_blocked(monkeypatch):
    def fake_opener(*handlers):
        class RedirectToLocal:
            def open(self, req, timeout=15):
                for h in handlers:
                    if hasattr(h, "redirect_request"):
                        return h().redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1/secret")
                raise AssertionError("No redirect handler")

        return RedirectToLocal()

    monkeypatch.setattr(reddit.urllib.request, "build_opener", fake_opener)
    with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
        reddit.extract("https://redd.it/abc123")


def test_reddit_safe_redirect_handler_blocks_private_target():
    handler = reddit._SafeRedirectHandler()
    req = urllib.request.Request("https://www.reddit.com/r/test/s/xyz")
    with pytest.raises(VideoSummaryError, match="禁止访问本地或私有内网地址"):
        handler.redirect_request(req, None, 302, "Found", {}, "http://169.254.169.254/latest/meta-data/")
    with pytest.raises(VideoSummaryError, match="不支持的 URL 协议"):
        handler.redirect_request(req, None, 302, "Found", {}, "file:///etc/passwd")


def test_reddit_short_share_link_and_text_discussion_post(monkeypatch):
    seen_headers: list[dict[str, str]] = []
    monkeypatch.setattr(
        reddit,
        "_resolve_redirects",
        lambda url, headers: "https://www.reddit.com/r/LocalLLaMA/comments/abc123/my_post/",
    )

    payload = [
        {
            "data": {
                "children": [
                    {
                        "data": {
                            "id": "abc123",
                            "title": "Benchmarking Local Models",
                            "author": "op_user",
                            "subreddit_name_prefixed": "r/LocalLLaMA",
                            "score": 420,
                            "is_self": False,
                            "url": "https://example.org/benchmark",
                            "selftext": "Check out the results below.",
                            "selftext_html": "&lt;p&gt;Check out the results below.&lt;/p&gt;",
                        }
                    }
                ]
            }
        },
        {
            "data": {
                "children": [
                    {
                        "kind": "t1",
                        "data": {
                            "author": "AutoModerator",
                            "score": 1,
                            "body": "Automated reminder",
                        },
                    },
                    {
                        "kind": "t1",
                        "data": {
                            "author": "[deleted]",
                            "score": 50,
                            "body": "[deleted]",
                        },
                    },
                    {
                        "kind": "t1",
                        "data": {
                            "author": "low_score_user",
                            "score": 12,
                            "body": "Nice post",
                        },
                    },
                    {
                        "kind": "t1",
                        "data": {
                            "author": "top_commenter",
                            "score": 250,
                            "body": "Detailed analysis here",
                            "replies": {
                                "data": {
                                    "children": [
                                        {
                                            "kind": "t1",
                                            "data": {
                                                "author": "replier",
                                                "score": 40,
                                                "body": "Agreed with this point.",
                                            },
                                        }
                                    ]
                                }
                            },
                        },
                    },
                    {"kind": "more", "data": {"children": ["x1"]}},
                ]
            }
        },
    ]

    def fake_fetch(url, headers):
        seen_headers.append(dict(headers))
        return json.dumps(payload), url

    monkeypatch.setattr(reddit, "_fetch_text_safe", fake_fetch)

    item = reddit.extract("https://www.reddit.com/r/LocalLLaMA/s/shareXYZ", raw_cookies="reddit_session=secret123")
    assert item.platform == "reddit"
    assert item.info.content_type == "post"
    assert item.info.external_id == "abc123"
    assert item.info.author == "op_user"
    assert "https://example.org/benchmark" in (item.info.description or "")
    assert item.requires_asr is False
    text = item.transcript[0].text
    assert "AutoModerator" not in text
    assert "[deleted]" not in text
    assert "u/top_commenter (250 points)" in text
    assert text.index("top_commenter") < text.index("low_score_user")
    assert "↳ u/replier (40 points)" in text
    assert seen_headers[0]["User-Agent"].startswith("Vidsight/")
    assert seen_headers[0]["Cookie"] == "reddit_session=secret123"


def test_reddit_video_post_ytdlp_and_fallback(monkeypatch):
    video_payload = [
        {
            "data": {
                "children": [
                    {
                        "data": {
                            "id": "vid1",
                            "title": "Cool Clip",
                            "author": "videomaker",
                            "subreddit_name_prefixed": "r/videos",
                            "is_video": True,
                            "thumbnail": "https://b.thumbs.redditmedia.com/thumb.jpg",
                            "secure_media": {
                                "reddit_video": {
                                    "fallback_url": "https://v.redd.it/xyz/DASH_720.mp4",
                                    "duration": 45,
                                }
                            },
                        }
                    }
                ]
            }
        },
        {"data": {"children": []}},
    ]
    monkeypatch.setattr(reddit, "_fetch_text_safe", lambda u, h: (json.dumps(video_payload), u))
    monkeypatch.setattr(
        reddit.ytdlp,
        "extract",
        lambda u: (_ for _ in ()).throw(VideoSummaryError("ytdlp failed")),
    )

    item = reddit.extract("https://www.reddit.com/r/videos/comments/vid1/cool_clip/")
    assert item.platform == "reddit"
    assert item.info.content_type == "video"
    assert item.media_url == "https://v.redd.it/xyz/DASH_720.mp4"
    assert item.info.duration == 45
    assert item.requires_asr is True


def test_reddit_gallery_post_ordered_and_capped_ocr(monkeypatch, tmp_path):
    gallery_items = [{"media_id": f"m{i}", "caption": f"Slide {i}"} for i in range(12)]
    media_meta = {
        f"m{i}": {"s": {"u": f"https://preview.redd.it/img{i}.jpg?auto=webp&amp;s=1"}}
        for i in range(12)
    }
    gallery_payload = [
        {
            "data": {
                "children": [
                    {
                        "data": {
                            "id": "gal1",
                            "title": "Infographics",
                            "author": "gal_user",
                            "is_gallery": True,
                            "selftext": "Short",
                            "gallery_data": {"items": gallery_items},
                            "media_metadata": media_meta,
                        }
                    }
                ]
            }
        },
        {"data": {"children": []}},
    ]
    monkeypatch.setattr(reddit, "_fetch_text_safe", lambda u, h: (json.dumps(gallery_payload), u))

    downloaded_batches: list[list[str]] = []

    def fake_dl(urls, work_dir, referer=None):
        downloaded_batches.append(list(urls))
        p = Path(work_dir) / "img.jpg"
        p.write_bytes(b"fake")
        return [p]

    monkeypatch.setattr(reddit, "download_images_concurrent", fake_dl)
    monkeypatch.setattr(reddit, "ocr_images", lambda paths: "OCR extracted slide text")

    item = reddit.extract("https://www.reddit.com/gallery/gal1")
    assert item.platform == "reddit"
    assert item.info.content_type == "note"
    assert len(item.images) == 12
    assert item.images[0] == "https://preview.redd.it/img0.jpg?auto=webp&s=1"
    assert len(downloaded_batches[0]) == reddit.MAX_OCR_IMAGES
    assert "OCR extracted slide text" in item.transcript[0].text
    assert any(b["type"] == "ocr_text" for b in item.blocks)


def test_reddit_old_html_fallback(monkeypatch):
    def fake_fetch(url, headers):
        if url.endswith(".json?raw_json=1") or ".json?" in url:
            raise VideoSummaryError("HTTP 429")
        html = """
        <html>
          <meta property="og:title" content="Fallback Post Title">
          <div id="siteTable"><a class="title">Fallback Post Title</a><a class="author">html_op</a></div>
          <div class="expando"><div class="usertext-body"><div class="md"><p>Post body paragraph</p></div></div></div>
          <div class="commentarea">
            <a class="author">AutoModerator</a><div class="usertext-body"><div class="md"><p>ignore me</p></div></div>
            <a class="author">alice</a><div class="usertext-body"><div class="md"><p>Helpful HTML comment</p></div></div>
          </div>
        </html>
        """
        return html, url

    monkeypatch.setattr(reddit, "_fetch_text_safe", fake_fetch)
    item = reddit.extract("https://www.reddit.com/r/test/comments/xyz999/fallback/")
    assert item.platform == "reddit"
    assert item.info.title == "Fallback Post Title"
    assert item.info.author == "html_op"
    assert "Post body paragraph" in item.transcript[0].text
    assert "Helpful HTML comment" in item.transcript[0].text
    assert "ignore me" not in item.transcript[0].text


def test_reddit_direct_i_redd_it(monkeypatch):
    monkeypatch.setattr(reddit, "_maybe_ocr", lambda imgs, referer=None: "Meme caption text")
    item = reddit.extract("https://i.redd.it/cat123.png")
    assert item.platform == "reddit"
    assert item.info.content_type == "note"
    assert item.images == ["https://i.redd.it/cat123.png"]
    assert "Meme caption text" in item.transcript[0].text


# ═════════════════════════════════════════════════════════════════════════════
# 3. GitHub & Gist
# ═════════════════════════════════════════════════════════════════════════════


def test_github_match_variants():
    assert github_ext.match("https://github.com/octocat/Hello-World")
    assert github_ext.match("https://github.com/octocat/Hello-World/tree/main")
    assert github_ext.match("https://github.com/octocat/Hello-World/issues/42")
    assert github_ext.match("https://github.com/octocat/Hello-World/pull/7")
    assert github_ext.match("https://github.com/octocat/Hello-World/discussions/10")
    assert github_ext.match("https://github.com/octocat/Hello-World/blob/main/src/app.py")
    assert github_ext.match("https://gist.github.com/octocat/6cad326836d38bd3a7ae")
    assert github_ext.match("https://gist.github.com/6cad326836d38bd3a7ae")

    assert not github_ext.match("https://github.com/explore")
    assert not github_ext.match("https://github.com/octocat")
    assert not github_ext.match("https://evilgithub.com/octocat/Hello-World")


def test_github_repo_root_with_relative_url_rewrite(monkeypatch):
    readme_md = (
        "# Hello World\n\n"
        "![Banner](./docs/banner.png)\n\n"
        "See [Guide](docs/guide.md) and [External](https://example.com) and [Anchor](#top).\n\n"
        "```python\nprint('hi')\n```\n"
    )
    readme_b64 = base64.b64encode(readme_md.encode("utf-8")).decode("ascii")

    def fake_api(url):
        if url == "https://api.github.com/repos/octo/repo":
            return {
                "full_name": "octo/repo",
                "description": "Demo repository",
                "stargazers_count": 1200,
                "language": "Python",
                "topics": ["ai", "video"],
                "default_branch": "develop",
                "html_url": "https://github.com/octo/repo",
                "owner": {"avatar_url": "https://avatars.githubusercontent.com/u/1"},
            }
        if url.startswith("https://api.github.com/repos/octo/repo/readme"):
            return {"encoding": "base64", "content": readme_b64}
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(github_ext, "_fetch_api_json", fake_api)

    item = github_ext.extract("https://github.com/octo/repo")
    assert item.platform == "github"
    assert item.info.content_type == "article"
    assert item.info.title == "octo/repo"
    assert item.info.owner_pic == "https://avatars.githubusercontent.com/u/1"
    assert item.images == ["https://raw.githubusercontent.com/octo/repo/develop/docs/banner.png"]
    text = item.transcript[0].text
    assert "Stars: 1200" in text
    assert "Language: Python" in text
    assert "https://raw.githubusercontent.com/octo/repo/develop/docs/guide.md" in text
    assert "https://example.com" in text
    assert "#top" in text
    assert any(b["type"] == "code" and "print('hi')" in b["text"] for b in item.blocks)


def test_github_repo_rate_limit_html_fallback(monkeypatch):
    monkeypatch.setattr(
        github_ext,
        "_fetch_api_json",
        lambda u: (_ for _ in ()).throw(github_ext._GitHubRateLimitError("HTTP 403")),
    )
    html = (
        '<meta property="og:title" content="octo/repo">'
        '<meta property="og:description" content="Fallback description">'
        '<article class="markdown-body"><h2>Install</h2><p>Run uv sync</p><img src="/img/logo.png"></article>'
    )
    monkeypatch.setattr(github_ext, "_fetch_text_safe", lambda u, **kw: (html, u))

    item = github_ext.extract("https://github.com/octo/repo")
    assert item.platform == "github"
    assert item.info.content_type == "article"
    assert "Run uv sync" in item.transcript[0].text
    assert item.images == ["https://raw.githubusercontent.com/octo/repo/HEAD/img/logo.png"]


def test_github_issue_and_pr_and_discussion(monkeypatch):
    def fake_api(url):
        if url.endswith("/issues/15"):
            return {
                "title": "Fix bug in parser",
                "state": "open",
                "labels": [{"name": "bug"}, {"name": "high"}],
                "user": {"login": "reporter", "avatar_url": "https://avatars.githubusercontent.com/u/2"},
                "body": "Steps to reproduce\n\n> quoted line",
                "html_url": "https://github.com/octo/repo/issues/15",
            }
        if "/issues/15/comments" in url:
            return [{"user": {"login": "maintainer"}, "body": "Working on a fix."}]
        if url.endswith("/pulls/22"):
            return {
                "title": "Add Reddit extractor",
                "state": "closed",
                "merged": True,
                "base": {"ref": "main"},
                "head": {"ref": "feat/reddit"},
                "changed_files": 4,
                "additions": 210,
                "deletions": 12,
                "user": {"login": "contributor"},
                "body": "Implements Reddit extraction.",
                "html_url": "https://github.com/octo/repo/pull/22",
            }
        if "/issues/22/comments" in url:
            return [{"user": {"login": "bot"}, "body": "All checks passed."}]
        if "/pulls/22/comments" in url:
            return [{"user": {"login": "reviewer"}, "path": "reddit.py", "body": "Check SSRF here."}]
        raise AssertionError(url)

    monkeypatch.setattr(github_ext, "_fetch_api_json", fake_api)

    issue_item = github_ext.extract("https://github.com/octo/repo/issues/15")
    assert issue_item.platform == "github"
    assert issue_item.info.content_type == "post"
    assert "bug, high" in issue_item.transcript[0].text
    assert "Working on a fix." in issue_item.transcript[0].text

    pr_item = github_ext.extract("https://github.com/octo/repo/pull/22")
    assert pr_item.platform == "github"
    assert pr_item.info.content_type == "post"
    pr_text = pr_item.transcript[0].text
    assert "main <- feat/reddit" in pr_text
    assert "4 files (+210/-12)" in pr_text
    assert "Check SSRF here." in pr_text

    disc_html = (
        '<bdi class="js-issue-title">Architecture Discussion</bdi>'
        '<a class="author">alice</a><div class="js-comment-body"><p>Should we use async?</p><div>nested div</div></div>'
        '<a class="author">bob</a><div class="js-comment-body"><p>Sync urllib is simpler.</p></div>'
    )
    monkeypatch.setattr(github_ext, "_fetch_text_safe", lambda u, **kw: (disc_html, u))
    disc_item = github_ext.extract("https://github.com/octo/repo/discussions/9")
    assert disc_item.platform == "github"
    assert disc_item.info.content_type == "post"
    assert disc_item.info.title == "Architecture Discussion"
    assert "Sync urllib is simpler." in disc_item.transcript[0].text


def test_github_blob_and_gist(monkeypatch):
    monkeypatch.setattr(github_ext, "_fetch_bytes_safe", lambda u, **kw: b"def hello():\n    return 42\n")
    blob_item = github_ext.extract("https://github.com/octo/repo/blob/main/src/hello.py")
    assert blob_item.platform == "github"
    assert blob_item.info.content_type == "article"
    assert any(b["type"] == "code" and "return 42" in b["text"] for b in blob_item.blocks)

    monkeypatch.setattr(
        github_ext,
        "_fetch_api_json",
        lambda u: {
            "description": "Utility script",
            "html_url": "https://gist.github.com/octo/abc123",
            "owner": {"login": "octo"},
            "files": {
                "notes.md": {"content": "# Notes\n\nUseful info.", "truncated": False},
                "run.sh": {"content": "", "truncated": True, "raw_url": "https://gist.githubusercontent.com/raw/run.sh"},
            },
        },
    )
    monkeypatch.setattr(github_ext, "_fetch_text_safe", lambda u, **kw: ("#!/bin/sh\necho ok\n", u))
    gist_item = github_ext.extract("https://gist.github.com/octo/abc123")
    assert gist_item.platform == "github"
    assert gist_item.info.content_type == "article"
    assert "Useful info." in gist_item.transcript[0].text
    assert "echo ok" in gist_item.transcript[0].text


# ═════════════════════════════════════════════════════════════════════════════
# 4. Hacker News
# ═════════════════════════════════════════════════════════════════════════════


def test_hackernews_match_and_algolia(monkeypatch):
    assert hackernews.match("https://news.ycombinator.com/item?id=40000001")
    assert hackernews.match("https://ycombinator.com/item?id=40000001")
    assert not hackernews.match("https://news.ycombinator.com/news")
    assert not hackernews.match("https://news.ycombinator.com/item?id=abc")
    assert not hackernews.match("https://evil.com/news.ycombinator.com/item?id=1")

    algolia_tree = {
        "id": 40000001,
        "title": "Show HN: Vidsight AI",
        "url": "https://github.com/chuanyue98/vidsight",
        "author": "builder",
        "points": 310,
        "text": "",
        "children": [
            {
                "id": 40000002,
                "author": "commenter1",
                "points": 55,
                "text": "<p>Great tool!<p>Does it support <i>Reddit</i>?",
                "children": [
                    {
                        "id": 40000003,
                        "author": "builder",
                        "points": 20,
                        "text": "<p>Yes, it&#x27;s built in.",
                        "children": [],
                    }
                ],
            },
            {"id": 40000004, "author": None, "text": None, "deleted": True, "children": []},
        ],
    }
    monkeypatch.setattr(hackernews, "_fetch_json", lambda u: algolia_tree)

    item = hackernews.extract("https://news.ycombinator.com/item?id=40000001")
    assert item.platform == "hackernews"
    assert item.info.content_type == "post"
    assert item.info.external_id == "40000001"
    assert item.info.metadata["story_url"] == "https://github.com/chuanyue98/vidsight"
    assert "https://github.com/chuanyue98/vidsight" in (item.info.description or "")
    text = item.transcript[0].text
    assert "Great tool!" in text
    assert "Yes, it's built in." in text
    assert any(b["type"] == "quote" and "↳ [builder" in b["text"] for b in item.blocks)


def test_hackernews_firebase_fallback(monkeypatch):
    firebase_items = {
        "https://hacker-news.firebaseio.com/v0/item/100.json": {
            "id": 100,
            "title": "Ask HN: Best local LLM?",
            "by": "asker",
            "score": 99,
            "text": "<p>Looking for recommendations.",
            "kids": [101, 102],
        },
        "https://hacker-news.firebaseio.com/v0/item/101.json": {
            "id": 101,
            "by": "helper",
            "score": 30,
            "text": "<p>Try Qwen3 or Llama 4.",
            "kids": [],
        },
        "https://hacker-news.firebaseio.com/v0/item/102.json": {
            "id": 102,
            "deleted": True,
        },
    }

    def fake_fetch_json(url):
        if "algolia.com" in url:
            raise VideoSummaryError("algolia unavailable")
        return firebase_items[url]

    monkeypatch.setattr(hackernews, "_fetch_json", fake_fetch_json)
    item = hackernews.extract("https://news.ycombinator.com/item?id=100")
    assert item.platform == "hackernews"
    assert item.info.title == "Ask HN: Best local LLM?"
    text = item.transcript[0].text
    assert "Looking for recommendations." in text
    assert "Try Qwen3 or Llama 4." in text


# ═════════════════════════════════════════════════════════════════════════════
# 5. Fediverse (Bluesky / Mastodon / Threads)
# ═════════════════════════════════════════════════════════════════════════════


def test_fediverse_match_all_three():
    assert fediverse.match("https://bsky.app/profile/jay.bsky.team/post/3kabc")
    assert fediverse.match("https://mastodon.social/@gargron/112233445566")
    assert fediverse.match("https://hachyderm.io/users/alice/statuses/987654321")
    assert fediverse.match("https://custom.instance.org/@bob/1122334455")
    assert fediverse.match("https://www.threads.net/@zuck/post/C8abcXYZ")
    assert fediverse.match("https://threads.com/@zuck/post/C8abcXYZ")

    assert not fediverse.match("https://medium.com/@author/2025")
    assert not fediverse.match("https://custom.blog/@author/2025")
    assert not fediverse.match("https://bsky.app/profile/jay.bsky.team")


def test_bluesky_handle_resolution_images_quote_external_and_replies(monkeypatch):
    def fake_fetch_json(url):
        if "resolveHandle" in url:
            assert "handle=jay.bsky.team" in url
            return {"did": "did:plc:jay123"}
        if "getPostThread" in url:
            assert "did%3Aplc%3Ajay123" in url or "did:plc:jay123" in url
            return {
                "thread": {
                    "parent": {
                        "post": {
                            "author": {"handle": "jay.bsky.team"},
                            "record": {"text": "Thread start"},
                        }
                    },
                    "post": {
                        "author": {
                            "handle": "jay.bsky.team",
                            "displayName": "Jay",
                            "avatar": "https://cdn.bsky.app/avatar.jpg",
                        },
                        "record": {"text": "Check this chart"},
                        "embed": {
                            "$type": "app.bsky.embed.recordWithMedia#view",
                            "media": {
                                "$type": "app.bsky.embed.images#view",
                                "images": [{"fullsize": "https://cdn.bsky.app/img1.jpg", "alt": "Growth chart"}],
                            },
                            "record": {
                                "record": {
                                    "author": {"handle": "other.bsky.social"},
                                    "value": {"text": "Original quote insight"},
                                    "embeds": [
                                        {
                                            "$type": "app.bsky.embed.external#view",
                                            "external": {
                                                "uri": "https://example.com/paper",
                                                "title": "Research Paper",
                                                "description": "Abstract summary",
                                            },
                                        }
                                    ],
                                }
                            },
                        },
                    },
                    "replies": [
                        {
                            "post": {
                                "author": {"handle": "replier.bsky.social"},
                                "record": {"text": "Awesome data!"},
                            },
                            "replies": [],
                        }
                    ],
                }
            }
        raise AssertionError(url)

    monkeypatch.setattr(fediverse, "_fetch_json", fake_fetch_json)
    monkeypatch.setattr(fediverse, "_maybe_ocr", lambda imgs, referer=None: "Chart OCR: 200%")

    item = fediverse.extract("https://bsky.app/profile/jay.bsky.team/post/3kabc")
    assert item.platform == "bluesky"
    assert item.info.content_type == "note"
    assert item.info.author == "Jay"
    assert item.images == ["https://cdn.bsky.app/img1.jpg"]
    text = item.transcript[0].text
    assert "Thread start" in text
    assert "Original quote insight" in text
    assert "Research Paper" in text
    assert "Chart OCR: 200%" in text
    assert "Awesome data!" in text


def test_bluesky_video_playlist(monkeypatch):
    monkeypatch.setattr(
        fediverse,
        "_fetch_json",
        lambda u: {
            "thread": {
                "post": {
                    "author": {"handle": "did:plc:v1", "displayName": "VidUser"},
                    "record": {"text": "Watch this clip"},
                    "embed": {
                        "$type": "app.bsky.embed.video#view",
                        "playlist": "https://video.bsky.app/watch/did:plc:v1/cid/playlist.m3u8",
                        "thumbnail": "https://video.bsky.app/thumb.jpg",
                    },
                }
            }
        },
    )
    item = fediverse.extract("https://bsky.app/profile/did:plc:v1/post/vid123")
    assert item.platform == "bluesky"
    assert item.info.content_type == "video"
    assert item.media_url == "https://video.bsky.app/watch/did:plc:v1/cid/playlist.m3u8"
    assert item.requires_asr is True


def test_mastodon_text_context_and_video(monkeypatch):
    def fake_fetch_json(url):
        if url.endswith("/api/v1/statuses/112233"):
            return {
                "id": "112233",
                "url": "https://mastodon.social/@alice/112233",
                "spoiler_text": "Tech news",
                "content": "<p>Fediverse is <strong>growing</strong> fast!</p>",
                "account": {
                    "acct": "alice",
                    "display_name": "Alice",
                    "avatar_static": "https://files.mastodon.social/avatar.png",
                },
                "media_attachments": [
                    {
                        "type": "image",
                        "url": "https://files.mastodon.social/pic.png",
                        "description": "ActivityPub diagram",
                    }
                ],
                "card": {"title": "ActivityPub Spec", "url": "https://www.w3.org/TR/activitypub/"},
            }
        if url.endswith("/api/v1/statuses/112233/context"):
            return {
                "ancestors": [{"account": {"acct": "root"}, "content": "<p>Question?</p>"}],
                "descendants": [{"account": {"acct": "bob"}, "content": "<p>Indeed!</p>"}],
            }
        raise AssertionError(url)

    monkeypatch.setattr(fediverse, "_fetch_json", fake_fetch_json)
    monkeypatch.setattr(fediverse, "_maybe_ocr", lambda imgs, referer=None: "Diagram label")

    item = fediverse.extract("https://mastodon.social/@alice/112233")
    assert item.platform == "mastodon"
    assert item.info.content_type == "note"
    assert item.info.author == "Alice"
    assert item.images == ["https://files.mastodon.social/pic.png"]
    text = item.transcript[0].text
    assert "CW: Tech news" in text
    assert "Fediverse is growing fast!" in text
    assert "Question?" in text
    assert "Indeed!" in text
    assert "Diagram label" in text

    # Video Mastodon status
    monkeypatch.setattr(
        fediverse,
        "_fetch_json",
        lambda u: {
            "id": "999",
            "content": "<p>Demo video</p>",
            "account": {"acct": "bob", "display_name": "Bob"},
            "media_attachments": [{"type": "video", "url": "https://files.mastodon.social/v.mp4", "preview_url": "https://files.mastodon.social/v.jpg"}],
        },
    )
    vid_item = fediverse.extract("https://fosstodon.org/users/bob/statuses/999")
    assert vid_item.platform == "mastodon"
    assert vid_item.info.content_type == "video"
    assert vid_item.media_url == "https://files.mastodon.social/v.mp4"
    assert vid_item.requires_asr is True


def test_threads_ssr_json_and_og_extraction(monkeypatch):
    ssr_payload = json.dumps({
        "post": {
            "user": {"username": "zuck", "profile_pic_url": "https://scontent.cdninstagram.com/av.jpg"},
            "caption": {"text": "Threads now supports Fediverse sharing"},
            "carousel_media": [
                {"image_versions2": {"candidates": [{"url": "https://scontent.cdninstagram.com/p1.jpg"}]}},
                {"image_versions2": {"candidates": [{"url": "https://scontent.cdninstagram.com/p2.jpg"}]}},
            ],
        }
    })
    html = f'<html><meta property="og:title" content="Mark Zuckerberg (@zuck) on Threads"><script type="application/json" data-sjs>{ssr_payload}</script></html>'
    monkeypatch.setattr(fediverse, "_fetch_text_safe", lambda u, **kw: (html, u))
    monkeypatch.setattr(fediverse, "_maybe_ocr", lambda imgs, referer=None: "Slide OCR")

    item = fediverse.extract("https://www.threads.net/@zuck/post/C8abcXYZ")
    assert item.platform == "threads"
    assert item.info.content_type == "note"
    assert item.info.author == "zuck"
    assert len(item.images) == 2
    assert "Threads now supports Fediverse sharing" in item.transcript[0].text
    assert "Slide OCR" in item.transcript[0].text


def test_threads_falls_back_to_public_browser_post(monkeypatch):
    url = "https://www.threads.net/@example/post/TARGET"
    public_url = "https://www.threads.com/@example/post/TARGET"
    monkeypatch.setattr(fediverse, "_fetch_text_safe", lambda u: ("<title>Threads</title>", u))
    records = [
        {"code": "OTHER", "user": {"username": "other"}, "caption": {"text": "Unrelated post"}},
        {"code": "TARGET", "user": {"username": "example"}, "caption": {"text": "Public Threads post"}},
    ]

    def browser_html(request_url, *, hosts):
        assert request_url == public_url
        assert "www.threads.com" in hosts
        return f'<script type="application/json">{json.dumps(records)}</script>', public_url

    monkeypatch.setattr(fediverse, "fetch_public_browser_html", browser_html)
    item = fediverse.extract(url)

    assert item.info.external_id == "TARGET"
    assert item.info.author == "example"
    assert item.source_url == public_url
    assert item.transcript[0].text == "Public Threads post"


# ═════════════════════════════════════════════════════════════════════════════
# 6. Instagram
# ═════════════════════════════════════════════════════════════════════════════


def test_instagram_match_variants():
    assert instagram.match("https://www.instagram.com/p/C123abc/")
    assert instagram.match("https://instagram.com/reel/C123abc")
    assert instagram.match("https://www.instagram.com/reels/C123abc/")
    assert instagram.match("https://instagr.am/tv/C123abc")
    assert instagram.match("https://www.instagram.com/natgeo/reel/C123abc/")

    assert not instagram.match("https://www.instagram.com/natgeo/")
    assert not instagram.match("https://www.instagram.com/accounts/login/")
    assert not instagram.match("https://evilinstagram.com/p/C123abc/")


def test_instagram_reel_uses_ytdlp_then_falls_back_to_embed(monkeypatch):
    monkeypatch.setattr(
        instagram.ytdlp,
        "extract",
        lambda u: ContentItem(
            platform="Instagram",
            info=ContentInfo(title="Reel Clip", content_type="video"),
            source_url=u,
            media_url=u,
            requires_asr=True,
        ),
    )
    item = instagram.extract("https://www.instagram.com/reel/R123/")
    assert item.platform == "instagram"
    assert item.info.content_type == "video"
    assert item.info.external_id == "R123"

    # Fallback when yt-dlp fails
    monkeypatch.setattr(
        instagram.ytdlp,
        "extract",
        lambda u: (_ for _ in ()).throw(VideoSummaryError("login required")),
    )
    embed_html = """
    <html>
      <span class="UsernameText">creator_name</span>
      <video src="https://scontent.cdninstagram.com/reel.mp4"></video>
      <img class="EmbeddedMediaImage" src="https://scontent.cdninstagram.com/thumb.jpg">
      <div class="Caption"><a class="CaptionUsername">creator_name</a>Reel caption text</div>
    </html>
    """
    monkeypatch.setattr(instagram, "_fetch_embed_html", lambda u, raw_cookies=None: (embed_html, u))
    fb_item = instagram.extract("https://www.instagram.com/reels/R123/")
    assert fb_item.platform == "instagram"
    assert fb_item.info.content_type == "video"
    assert fb_item.media_url == "https://scontent.cdninstagram.com/reel.mp4"
    assert fb_item.info.author == "creator_name"
    assert fb_item.requires_asr is True


def test_instagram_post_carousel_embed_and_ocr(monkeypatch):
    additional_json = json.dumps({
        "graphql": {
            "shortcode_media": {
                "owner": {"username": "design_daily", "profile_pic_url": "https://cdn.ig/av.jpg"},
                "edge_media_to_caption": {"edges": [{"node": {"text": "Swipe!"}}]},
                "edge_sidecar_to_children": {
                    "edges": [
                        {"node": {"display_url": "https://cdn.ig/slide1.jpg"}},
                        {"node": {"display_url": "https://cdn.ig/slide2.jpg"}},
                    ]
                },
            }
        }
    })
    embed_html = f"<script>window.__additionalDataLoaded('extra', {additional_json});</script>"
    monkeypatch.setattr(instagram, "_fetch_embed_html", lambda u, raw_cookies=None: (embed_html, u))
    monkeypatch.setattr(instagram, "_maybe_ocr", lambda imgs, referer=None: "Carousel OCR Text")

    item = instagram.extract("https://www.instagram.com/p/POST123/")
    assert item.platform == "instagram"
    assert item.info.content_type == "note"
    assert item.info.author == "design_daily"
    assert item.images == ["https://cdn.ig/slide1.jpg", "https://cdn.ig/slide2.jpg"]
    assert "Swipe!" in item.transcript[0].text
    assert "Carousel OCR Text" in item.transcript[0].text
    assert any(b["type"] == "ocr_text" for b in item.blocks)


def test_instagram_empty_embed_raises(monkeypatch):
    monkeypatch.setattr(instagram, "_fetch_embed_html", lambda u, raw_cookies=None: ("<html><body>Login</body></html>", u))
    monkeypatch.setattr(instagram.ytdlp, "extract", lambda u: (_ for _ in ()).throw(VideoSummaryError("no cookie")))
    monkeypatch.setattr(
        instagram, "fetch_public_browser_html", lambda u, **kw: ('<meta property="og:image" content="https://cdn.ig/wall.jpg">', u)
    )
    with pytest.raises(VideoSummaryError, match="浏览器页面未提供公开帖子内容"):
        instagram.extract("https://www.instagram.com/p/PRIVATE1/")


def test_instagram_falls_back_to_logged_out_post(monkeypatch):
    url = "https://www.instagram.com/p/PUBLIC1/"
    monkeypatch.setattr(instagram, "_fetch_embed_html", lambda u, raw_cookies=None: ("<title>Instagram</title>", u))
    monkeypatch.setattr(instagram.ytdlp, "extract", lambda u: (_ for _ in ()).throw(VideoSummaryError("no video")))
    monkeypatch.setattr(instagram, "_maybe_ocr", lambda *a, **kw: "")
    media = {
        "code": "PUBLIC1",
        "user": {"username": "creator"},
        "caption": {"text": "Public caption"},
        "image_versions2": {"candidates": [{"url": "https://cdn.ig/art.jpg"}]},
    }

    def browser_html(request_url, *, hosts):
        assert request_url == url
        post = {"xig_polaris_media": {"code": "PUBLIC1", "if_not_gated_logged_out": media}}
        return f'<script type="application/json">{json.dumps(post)}</script>', url

    monkeypatch.setattr(instagram, "fetch_public_browser_html", browser_html)
    item = instagram.extract(url)

    assert item.info.author == "creator"
    assert item.transcript[0].text == "Public caption"
    assert item.images == ["https://cdn.ig/art.jpg"]


# ═════════════════════════════════════════════════════════════════════════════
# 7. Additional edge cases, fallbacks & SSRF/size-limit verification
# ═════════════════════════════════════════════════════════════════════════════


def test_reddit_vreddit_and_single_image_and_deleted_author(monkeypatch):
    # v.redd.it succeeds via ytdlp
    monkeypatch.setattr(
        reddit.ytdlp,
        "extract",
        lambda u: ContentItem(
            platform="Reddit",
            info=ContentInfo(title="VReddit", content_type="video"),
            source_url=u,
            media_url=u,
            requires_asr=True,
        ),
    )
    v_item = reddit.extract("https://v.redd.it/clip99")
    assert v_item.platform == "reddit"
    assert v_item.info.content_type == "video"

    # Single image post + deleted author with valid text kept vs [removed] skipped
    payload = [
        {
            "data": {
                "children": [
                    {
                        "data": {
                            "id": "img1",
                            "title": "Architecture Chart",
                            "author": "arch_op",
                            "post_hint": "image",
                            "url": "https://i.redd.it/arch.png",
                            "selftext": "A" * 200,  # long selftext skips OCR
                        }
                    }
                ]
            }
        },
        {
            "data": {
                "children": [
                    {"kind": "t1", "data": {"author": "[deleted]", "score": 90, "body": "Valuable surviving comment"}},
                    {"kind": "t1", "data": {"author": "mod", "score": 5, "body": "[removed]"}},
                ]
            }
        },
    ]
    ocr_called = []
    monkeypatch.setattr(reddit, "_fetch_text_safe", lambda u, h: (json.dumps(payload), u))
    monkeypatch.setattr(reddit, "_maybe_ocr", lambda imgs, referer=None: ocr_called.append(imgs) or "")
    item = reddit.extract("https://old.reddit.com/r/software/comments/img1/chart/")
    assert item.info.content_type == "note"
    assert item.images == ["https://i.redd.it/arch.png"]
    assert ocr_called == []
    assert "Valuable surviving comment" in item.transcript[0].text
    assert "[removed]" not in item.transcript[0].text


def test_github_edge_cases_markdown_blob_binary_and_fallbacks(monkeypatch):
    # Markdown blob rewrites relative links
    md_bytes = b"# Guide\n\n[![Badge](./badge.svg)](https://ci.example)\n\n![Shot](img/s.png)\n"
    monkeypatch.setattr(github_ext, "_fetch_bytes_safe", lambda u, **kw: md_bytes)
    md_item = github_ext.extract("https://github.com/octo/repo/blob/main/docs/guide.md")
    assert md_item.info.content_type == "article"
    assert md_item.images == [
        "https://raw.githubusercontent.com/octo/repo/main/docs/badge.svg",
        "https://raw.githubusercontent.com/octo/repo/main/docs/img/s.png",
    ]

    # Binary blob raises clear error
    monkeypatch.setattr(github_ext, "_fetch_bytes_safe", lambda u, **kw: b"\x00\x01binary")
    with pytest.raises(VideoSummaryError, match="二进制文件"):
        github_ext.extract("https://github.com/octo/repo/blob/main/bin/tool.bin")

    # Gist HTML fallback on rate limit
    monkeypatch.setattr(
        github_ext,
        "_fetch_api_json",
        lambda u: (_ for _ in ()).throw(github_ext._GitHubRateLimitError("403")),
    )
    gist_html = (
        '<meta property="og:title" content="Gist Demo">'
        '<strong class="gist-blob-name">demo.py</strong>'
        '<table class="highlight"><tr><td class="blob-code-inner">print("ok")</td></tr></table>'
    )
    monkeypatch.setattr(github_ext, "_fetch_text_safe", lambda u, **kw: (gist_html, u))
    gist_item = github_ext.extract("https://gist.github.com/deadbeef1234")
    assert gist_item.info.title == "Gist Demo"
    assert 'print("ok")' in gist_item.transcript[0].text


def test_fediverse_audio_reblog_and_threads_video(monkeypatch):
    # Mastodon reblog + audio
    monkeypatch.setattr(
        fediverse,
        "_fetch_json",
        lambda u: {
            "id": "555",
            "content": "",
            "reblog": {
                "id": "444",
                "url": "https://chaos.social/@dj/444",
                "content": "<p>New podcast episode</p>",
                "account": {"acct": "dj", "display_name": "DJ"},
                "media_attachments": [
                    {"type": "audio", "url": "https://cdn.chaos.social/ep.mp3", "preview_url": "https://cdn.chaos.social/ep.jpg"}
                ],
            },
        },
    )
    audio_item = fediverse.extract("https://chaos.social/@reposter/555")
    assert audio_item.platform == "mastodon"
    assert audio_item.info.content_type == "audio"
    assert audio_item.media_url == "https://cdn.chaos.social/ep.mp3"
    assert audio_item.requires_asr is True

    # Non-Mastodon JSON rejected
    monkeypatch.setattr(fediverse, "_fetch_json", lambda u: {"unexpected": True})
    with pytest.raises(VideoSummaryError, match="未返回有效的 Mastodon 状态数据"):
        fediverse.extract("https://example.org/@user/123456")

    # Bluesky video fallback to ytdlp when playlist missing
    monkeypatch.setattr(
        fediverse,
        "_fetch_json",
        lambda u: {
            "thread": {
                "post": {
                    "author": {"handle": "did:plc:u", "displayName": "U"},
                    "record": {"text": "Clip"},
                    "embed": {"$type": "app.bsky.embed.video#view"},
                }
            }
        },
    )
    monkeypatch.setattr(
        fediverse.ytdlp,
        "extract",
        lambda u: ContentItem(
            platform="Bsky",
            info=ContentInfo(title="Clip", content_type="video"),
            source_url=u,
            media_url=u,
            requires_asr=True,
        ),
    )
    bsky_vid = fediverse.extract("https://bsky.app/profile/did:plc:u/post/abc")
    assert bsky_vid.platform == "bluesky"
    assert bsky_vid.info.content_type == "video"

    # Threads video_versions
    threads_html = (
        '<script type="application/json" data-sjs>'
        '{"post":{"user":{"username":"reeluser"},"caption":{"text":"Threads clip"},'
        '"video_versions":[{"url":"https://scontent.cdninstagram.com/v.mp4"}]}}'
        "</script>"
    )
    monkeypatch.setattr(fediverse, "_fetch_text_safe", lambda u, **kw: (threads_html, u))
    th_item = fediverse.extract("https://threads.com/@reeluser/post/XYZ999")
    assert th_item.platform == "threads"
    assert th_item.info.content_type == "video"
    assert th_item.media_url == "https://scontent.cdninstagram.com/v.mp4"
    assert th_item.requires_asr is True


def test_instagram_dom_fallback_and_video_post_ytdlp(monkeypatch):
    dom_html = """
    <html>
      <span class="UsernameText">photo_artist</span>
      <a class="Avatar"><img src="https://cdn.ig/av.jpg"></a>
      <img class="EmbeddedMediaImage" srcset="https://cdn.ig/640.jpg?a=1&amp;b=2 640w, https://cdn.ig/1080.jpg?a=1&amp;b=2 1080w" src="https://cdn.ig/640.jpg">
      <div class="Caption">
        <a class="CaptionUsername">photo_artist</a>
        Golden hour in Kyoto
        <div class="CaptionComments"><div>friend: wow</div></div>
      </div>
    </html>
    """
    monkeypatch.setattr(instagram, "_fetch_embed_html", lambda u, raw_cookies=None: (dom_html, u))
    monkeypatch.setattr(instagram, "_maybe_ocr", lambda imgs, referer=None: "")

    item = instagram.extract("https://instagr.am/p/KYOTO1/")
    assert item.platform == "instagram"
    assert item.info.content_type == "note"
    assert item.info.author == "photo_artist"
    assert item.images == ["https://cdn.ig/1080.jpg?a=1&b=2"]
    assert "Golden hour in Kyoto" in item.transcript[0].text
    assert "friend: wow" not in item.transcript[0].text

    # /p/{code} marked as EmbeddedVideo without direct video_url falls back to ytdlp
    monkeypatch.setattr(
        instagram,
        "_fetch_embed_html",
        lambda u, raw_cookies=None: ('<div class="EmbeddedVideo">video</div>', u),
    )
    monkeypatch.setattr(
        instagram.ytdlp,
        "extract",
        lambda u: ContentItem(
            platform="Instagram",
            info=ContentInfo(title="IG Vid", content_type="video"),
            source_url=u,
            media_url=u,
            requires_asr=True,
        ),
    )
    vid_item = instagram.extract("https://www.instagram.com/p/VID123/")
    assert vid_item.platform == "instagram"
    assert vid_item.info.content_type == "video"


def test_all_extractors_enforce_ssrf_and_size_limit(monkeypatch):
    for mod in (reddit, github_ext, hackernews, fediverse, instagram):
        with pytest.raises(VideoSummaryError):
            mod.extract("http://127.0.0.1/secret")
        with pytest.raises(VideoSummaryError):
            mod.extract("file:///etc/passwd")

    # Size limit check via _FakeOpener returning > MAX_TEXT_FETCH_BYTES
    huge = b"x" * (github_ext.MAX_TEXT_FETCH_BYTES + 10)
    monkeypatch.setattr(
        hackernews.urllib.request,
        "build_opener",
        lambda *h: _FakeOpener(lambda req: _FakeResponse(huge, req.full_url)),
    )
    with pytest.raises(VideoSummaryError, match="大小限制"):
        hackernews._fetch_json("https://hn.algolia.com/api/v1/items/1")


def test_review_fixes_cookie_strip_mixed_gist_threads_shell_and_nested_caption(monkeypatch):
    # 1. Cookie stripped on cross-domain redirects in Reddit and Instagram
    r_handler = reddit._SafeRedirectHandler()
    r_req = urllib.request.Request("https://www.reddit.com/r/a/s/b", headers={"Cookie": "sid=secret"})
    same_req = r_handler.redirect_request(r_req, None, 302, "Found", {}, "https://old.reddit.com/r/a/comments/1")
    assert same_req.get_header("Cookie") == "sid=secret"
    off_req = r_handler.redirect_request(r_req, None, 302, "Found", {}, "https://external.example.com/landing")
    assert off_req.get_header("Cookie") is None

    ig_handler = instagram._SafeRedirectHandler()
    ig_req = urllib.request.Request("https://www.instagram.com/p/abc/", headers={"Cookie": "sessionid=xyz"})
    ig_off = ig_handler.redirect_request(ig_req, None, 302, "Found", {}, "https://attacker.example.com/")
    assert ig_off.get_header("Cookie") is None

    # 2. Private IP image URLs rejected by _upgrade_https
    assert reddit._upgrade_https("https://127.0.0.1/x.jpg") is None
    assert fediverse._upgrade_https("http://169.254.169.254/a.png") is None
    assert instagram._upgrade_https("https://10.0.0.1/b.jpg") is None

    # 3. Gist HTML fallback pairs mixed Markdown + code .file containers cleanly
    monkeypatch.setattr(
        github_ext,
        "_fetch_api_json",
        lambda u: (_ for _ in ()).throw(github_ext._GitHubRateLimitError("403")),
    )
    mixed_gist_html = """
    <div class="file">
      <div class="file-header"><strong class="gist-blob-name">README.md</strong></div>
      <article class="markdown-body"><p>Overview paragraph</p></article>
    </div>
    <div class="file">
      <div class="file-header"><strong class="gist-blob-name">script.py</strong></div>
      <table class="highlight"><tr><td class="blob-code-inner">x = 1</td></tr></table>
    </div>
    """
    monkeypatch.setattr(github_ext, "_fetch_text_safe", lambda u, **kw: (mixed_gist_html, u))
    g_item = github_ext.extract("https://gist.github.com/octo/mixed123")
    assert {"type": "heading", "level": 3, "text": "README.md"} in g_item.blocks
    assert {"type": "heading", "level": 3, "text": "script.py"} in g_item.blocks

    # 4. Mastodon rejects userinfo URLs & Threads rejects empty login shell
    assert fediverse._parse_mastodon("https://user:pass@mastodon.social/@alice/123") is None
    monkeypatch.setattr(
        fediverse,
        "_fetch_text_safe",
        lambda u, **kw: ('<meta property="og:title" content="Threads • Log in">', u),
    )
    monkeypatch.setattr(fediverse, "fetch_public_browser_html", fediverse._fetch_text_safe)
    monkeypatch.setattr(
        fediverse.ytdlp,
        "extract",
        lambda u: (_ for _ in ()).throw(VideoSummaryError("no media")),
    )
    with pytest.raises(VideoSummaryError, match="未能从 Threads 页面提取公开内容"):
        fediverse.extract("https://www.threads.net/@user/post/SHELL1")

    # 5. Instagram nested CaptionComments leaves trailing caption text intact
    nested_cap_html = """
    <div class="Caption">
      <a class="CaptionUsername">artist</a>
      First line
      <div class="CaptionComments"><div>nested reply</div></div>
      Trailing caption
    </div>
    """
    extracted_cap = instagram._extract_dom_caption(nested_cap_html)
    assert "First line" in extracted_cap
    assert "Trailing caption" in extracted_cap
    assert "nested reply" not in extracted_cap


def test_global_social_security_and_empty_ocr_regressions(monkeypatch):
    # 1. Reddit link post with preview.images stays article & keeps external_url
    link_payload = [
        {
            "data": {
                "children": [
                    {
                        "data": {
                            "id": "link1",
                            "title": "Interesting Article",
                            "subreddit_name_prefixed": "r/tech",
                            "author": "alice",
                            "score": 10,
                            "is_self": False,
                            "post_hint": "link",
                            "url_overridden_by_dest": "https://example.com/article",
                            "preview": {"images": [{"source": {"url": "https://external-preview.redd.it/thumb.jpg"}}]},
                            "selftext": "",
                        }
                    }
                ]
            }
        },
        {"data": {"children": []}},
    ]
    monkeypatch.setattr(reddit, "_fetch_text_safe", lambda url, headers=None, **kw: (json.dumps(link_payload), url))
    link_item = reddit.extract("https://www.reddit.com/r/tech/comments/link1/interesting_article/")
    assert link_item.info.content_type == "post"
    assert link_item.info.metadata["external_url"] == "https://example.com/article"

    # 2. Image-only direct i.redd.it and Fediverse posts fall back to title when OCR is empty
    monkeypatch.setattr(reddit, "_maybe_ocr", lambda imgs, **kw: "")
    direct_img_item = reddit.extract("https://i.redd.it/samplepic.jpg")
    assert direct_img_item.transcript is not None
    assert direct_img_item.transcript[0].text == "Reddit Image samplepic.jpg"

    monkeypatch.setattr(fediverse, "_maybe_ocr", lambda imgs, **kw: "")
    monkeypatch.setattr(
        fediverse,
        "_fetch_json",
        lambda u: (
            {}
            if "/context" in u
            else {
                "id": "m1",
                "url": "http://127.0.0.1/admin",
                "content": "",
                "account": {"acct": "bob", "display_name": "Bob"},
                "media_attachments": [{"type": "image", "url": "https://files.mastodon.social/1.png"}],
            }
        ),
    )
    masto_item = fediverse.extract("https://mastodon.social/@bob/12345")
    assert masto_item.source_url == "https://mastodon.social/@bob/12345"
    assert masto_item.transcript is not None
    assert masto_item.transcript[0].text == masto_item.info.title

    # Threads uses usable_og_title instead of login shell title
    monkeypatch.setattr(
        fediverse,
        "_fetch_text_safe",
        lambda u, **kw: (
            '<meta property="og:title" content="Threads • Log in">'
            '<meta property="og:image" content="https://scontent.cdninstagram.com/pic.jpg">',
            u,
        ),
    )
    th_item = fediverse.extract("https://www.threads.net/@carol/post/TH123")
    assert "Log in" not in th_item.info.title
    assert th_item.transcript is not None and th_item.transcript[0].text == th_item.info.title

    # 3. GitHub rejects 1-segment user profile gist URLs and strips unsafe image/avatar URLs
    assert not github_ext.match("https://gist.github.com/octocat")
    md_item = github_ext._build_item(
        title="SSRF Repo",
        content_type="article",
        external_id="o/r",
        source_url="https://github.com/o/r",
        owner_pic="http://127.0.0.1/avatar.png",
        blocks=[
            {"type": "image", "src": "http://127.0.0.1/secret.png"},
            {"type": "image", "src": "https://raw.githubusercontent.com/o/r/main/ok.png"},
            {"type": "text", "text": "body text"},
        ],
    )
    assert md_item.info.owner_pic is None
    assert md_item.images == ["https://raw.githubusercontent.com/o/r/main/ok.png"]
    assert [b for b in md_item.blocks if b.get("type") == "image"] == [
        {"type": "image", "src": "https://raw.githubusercontent.com/o/r/main/ok.png"}
    ]


