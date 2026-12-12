from __future__ import annotations

import pytest

from core import VideoSummaryError
from platforms.extractors import twitter


def test_match_x_status_url():
    assert twitter.match("https://x.com/KyrieCheungYep/status/2055862069636080011")
    assert twitter.match("https://twitter.com/example/status/12345")
    assert not twitter.match("https://x.com/example")


def test_match_statuses_prefix():
    assert twitter.match("https://twitter.com/example/statuses/12345")


def test_match_mobile_host():
    assert twitter.match("https://mobile.twitter.com/user/status/1")
    assert twitter.match("https://www.x.com/user/status/1")


def test_extract_public_text_tweet(monkeypatch):
    monkeypatch.setattr(twitter.ytdlp, "extract", lambda url: (_ for _ in ()).throw(VideoSummaryError("no video")))
    monkeypatch.setattr(
        twitter,
        "fetch_tweet_result",
        lambda status_id: {
            "text": "这是一个测试推文",
            "user": {
                "name": "Kyrie", "screen_name": "KyrieCheungYep",
                "profile_image_url_https": "http://pbs.twimg.com/profile_images/1/pic_normal.jpg",
            },
            "mediaDetails": [
                {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/test.jpg"}
            ],
        },
    )

    item = twitter.extract("https://x.com/KyrieCheungYep/status/2055862069636080011")

    assert item.platform == "twitter"
    assert item.info.content_type == "post"
    assert item.info.external_id == "2055862069636080011"
    assert item.requires_asr is False
    assert item.transcript[0].text == "这是一个测试推文"
    assert item.images == ["https://pbs.twimg.com/media/test.jpg"]
    # "_normal" (48x48) is upgraded to "_400x400", and http to https, like
    # yt-dlp's own twitter thumbnail handling.
    assert item.info.owner_pic == "https://pbs.twimg.com/profile_images/1/pic_400x400.jpg"


def test_extract_public_video_tweet_uses_best_mp4(monkeypatch):
    monkeypatch.setattr(twitter.ytdlp, "extract", lambda url: (_ for _ in ()).throw(VideoSummaryError("no video")))
    monkeypatch.setattr(
        twitter,
        "fetch_tweet_result",
        lambda status_id: {
            "text": "video tweet",
            "user": {"name": "Author", "screen_name": "author"},
            "mediaDetails": [
                {
                    "type": "video",
                    "video_info": {
                        "variants": [
                            {"content_type": "application/x-mpegURL", "url": "https://example.com/playlist.m3u8"},
                            {"content_type": "video/mp4", "bitrate": 256000, "url": "https://example.com/low.mp4"},
                            {"content_type": "video/mp4", "bitrate": 832000, "url": "https://example.com/high.mp4"},
                        ]
                    },
                }
            ],
        },
    )

    item = twitter.extract("https://twitter.com/author/status/12345")

    assert item.info.content_type == "video"
    assert item.media_url == "https://example.com/high.mp4"
    assert item.requires_asr is True


def test_hls_only_video_uses_ytdlp_and_preserves_native_transcript(monkeypatch):
    from core import SubtitleLine
    from platforms.base import ContentInfo, ContentItem

    monkeypatch.setattr(twitter, "fetch_tweet_result", lambda _: {
        "text": "video tweet",
        "mediaDetails": [None, {"type": "video", "video_info": {"variants": [
            {"content_type": "application/x-mpegURL", "url": "https://example.com/video.m3u8"},
        ]}}],
    })
    lines = [SubtitleLine(0, 3, "native subtitles")]
    monkeypatch.setattr(
        twitter.ytdlp,
        "extract",
        lambda url: ContentItem(
            platform="Twitter",
            info=ContentInfo(title="video", external_id="old"),
            source_url=url,
            media_url=url,
            transcript=lines,
            transcript_source="native",
            requires_asr=False,
        ),
    )

    item = twitter.extract("https://x.com/user/status/12345")

    assert item.platform == "twitter"
    assert item.info.external_id == "12345"
    assert item.transcript == lines
    assert item.requires_asr is False


def test_article_url_from_ytdlp_error_uses_article_metadata(monkeypatch):
    monkeypatch.setattr(
        twitter.ytdlp,
        "extract",
        lambda url: (_ for _ in ()).throw(
            VideoSummaryError(
                "ERROR: Unsupported URL: https://x.com/i/article/2055301808881532928"
            )
        ),
    )
    monkeypatch.setattr(twitter, "fetch_tweet_result", lambda status_id: {"user": {"screen_name": "author"}})
    monkeypatch.setattr(twitter, "fetch_fxtwitter_result", lambda url: {})
    monkeypatch.setattr(
        twitter,
        "fetch_article_metadata",
        lambda article_url: {
            "title": "Longform Article Title",
            "description": "Longform Article Body",
        },
    )

    item = twitter.extract("https://x.com/author/status/2055862069636080011")

    assert item.info.content_type == "article"
    assert item.info.title == "Longform Article Title"
    assert item.transcript[0].text == "Longform Article Body"
    assert item.info.metadata["article_url"] == "https://x.com/i/article/2055301808881532928"


def test_article_url_without_public_text_still_returns_document(monkeypatch):
    monkeypatch.setattr(
        twitter.ytdlp,
        "extract",
        lambda url: (_ for _ in ()).throw(
            VideoSummaryError(
                "ERROR: Unsupported URL: https://x.com/i/article/2055301808881532928"
            )
        ),
    )
    monkeypatch.setattr(twitter, "fetch_tweet_result", lambda status_id: {"user": {"screen_name": "author"}})
    monkeypatch.setattr(twitter, "fetch_fxtwitter_result", lambda url: {})
    monkeypatch.setattr(twitter, "fetch_article_metadata", lambda article_url: {})

    item = twitter.extract("https://x.com/author/status/2055862069636080011")

    assert item.info.content_type == "article"
    assert item.requires_asr is False
    assert item.info.metadata["article_url"] == "https://x.com/i/article/2055301808881532928"
    assert item.info.metadata["preview_only"] is True
    assert not item.transcript


def test_empty_tweet_result_uses_fxtwitter_article(monkeypatch):
    monkeypatch.setattr(twitter.ytdlp, "extract", lambda url: (_ for _ in ()).throw(VideoSummaryError("no video")))
    monkeypatch.setattr(twitter, "fetch_tweet_result", lambda status_id: {})
    monkeypatch.setattr(
        twitter,
        "fetch_fxtwitter_result",
        lambda url: {
            "tweet": {
                "url": "https://x.com/KyrieCheungYep/status/2055862069636080011",
                "author": {
                    "name": "Kyrie", "screen_name": "KyrieCheungYep",
                    "avatar_url": "https://pbs.twimg.com/profile_images/1/pic_200x200.jpg",
                },
                "article": {
                    "id": "2055301808881532928",
                    "title": "启动赚钱机器，25岁前赚到100万不是梦",
                    "preview_text": "preview",
                    "cover_media": {
                        "media_info": {
                            "original_img_url": "https://pbs.twimg.com/media/HIXuE9na4AAeRNA.jpg"
                        }
                    },
                    "content": {
                        "blocks": [
                            {"type": "unstyled", "text": "第一段正文"},
                            {"type": "header-two", "text": "一、越早开始"},
                            {"type": "unstyled", "text": "第二段正文"},
                        ]
                    },
                },
            }
        },
    )

    item = twitter.extract("https://x.com/KyrieCheungYep/status/2055862069636080011")

    assert item.info.content_type == "article"
    assert item.info.title == "启动赚钱机器，25岁前赚到100万不是梦"
    assert item.info.pic == "https://pbs.twimg.com/media/HIXuE9na4AAeRNA.jpg"
    assert "第一段正文" in item.transcript[0].text
    assert {"type": "heading", "text": "一、越早开始"} in item.blocks
    assert item.info.metadata["source"] == "fxtwitter"
    assert item.info.owner_pic == "https://pbs.twimg.com/profile_images/1/pic_200x200.jpg"


def test_syndication_failure_uses_fxtwitter_article(monkeypatch):
    monkeypatch.setattr(twitter.ytdlp, "extract", lambda url: (_ for _ in ()).throw(VideoSummaryError("no video")))
    monkeypatch.setattr(twitter, "fetch_tweet_result", lambda status_id: (_ for _ in ()).throw(VideoSummaryError("blocked")))
    monkeypatch.setattr(
        twitter,
        "fetch_fxtwitter_result",
        lambda url: {
            "tweet": {
                "url": "https://x.com/user/status/12345",
                "author": {"screen_name": "user"},
                "article": {
                    "id": "999",
                    "title": "Fallback Article",
                    "content": {"blocks": [{"type": "unstyled", "text": "full body"}]},
                },
            }
        },
    )

    item = twitter.extract("https://x.com/user/status/12345")

    assert item.info.content_type == "article"
    assert item.info.title == "Fallback Article"
    assert "full body" in item.transcript[0].text


def test_fxtwitter_raw_text_non_dict_does_not_crash():
    item = twitter.content_item_from_fxtwitter(
        {
            "tweet": {
                "url": "https://x.com/user/status/12345",
                "author": {"screen_name": "user"},
                "text": "",
                "raw_text": "unexpected",
                "media": {"photos": [{"url": "https://example.com/photo.jpg"}]},
            }
        },
        "12345",
    )

    assert item.images == ["https://example.com/photo.jpg"]


def test_avatar_url_from_syndication_user_upgrades_size_and_scheme():
    assert twitter.avatar_url_from_syndication_user(
        {"profile_image_url_https": "http://pbs.twimg.com/profile_images/1/pic_normal.jpg"}
    ) == "https://pbs.twimg.com/profile_images/1/pic_400x400.jpg"


def test_avatar_url_from_syndication_user_missing_field_returns_none():
    assert twitter.avatar_url_from_syndication_user({}) is None


def test_best_video_url_tolerates_non_numeric_bitrate():
    assert twitter.best_video_url(
        [
            {
                "video_info": {
                    "variants": [
                        {"content_type": "video/mp4", "bitrate": "unknown", "url": "https://example.com/video.mp4"}
                    ]
                }
            }
        ]
    ) == "https://example.com/video.mp4"


def test_tweet_text_reads_note_tweet():
    text = twitter.tweet_text(
        {
            "note_tweet": {
                "note_tweet_results": {
                    "result": {
                        "text": "Long note body",
                    }
                }
            }
        }
    )

    assert text == "Long note body"


# --- New tests for uncovered paths ---

def test_extract_both_methods_fail_raises_combined_error(monkeypatch):
    monkeypatch.setattr(
        twitter.ytdlp, "extract",
        lambda url: (_ for _ in ()).throw(VideoSummaryError("yt-dlp failed")),
    )
    monkeypatch.setattr(
        twitter, "fetch_tweet_result",
        lambda status_id: (_ for _ in ()).throw(VideoSummaryError("syndication failed")),
    )
    monkeypatch.setattr(twitter, "fetch_fxtwitter_result", lambda url: {})

    with pytest.raises(VideoSummaryError) as exc:
        twitter.extract("https://x.com/user/status/12345")
    assert "yt-dlp 错误" in str(exc.value)
    assert "元数据错误" in str(exc.value)


def test_extract_from_public_metadata_no_text_no_images_raises(monkeypatch):
    monkeypatch.setattr(twitter, "try_fetch_tweet_result", lambda sid: {})
    monkeypatch.setattr(twitter, "fetch_fxtwitter_result", lambda url: {})
    monkeypatch.setattr(twitter, "fetch_article_metadata", lambda url: {})

    with pytest.raises(VideoSummaryError, match="公开元数据中没有可总结的文字或媒体"):
        twitter.extract_from_public_metadata("https://x.com/user/status/12345", "12345", None)


def test_extract_from_public_metadata_fxtwitter_fallback(monkeypatch):
    monkeypatch.setattr(twitter, "try_fetch_tweet_result", lambda sid: {})
    monkeypatch.setattr(
        twitter, "fetch_fxtwitter_result",
        lambda url: {
            "tweet": {
                "url": "https://x.com/user/status/12345",
                "author": {"screen_name": "user"},
                "text": "fallback text",
                "media": {},
            }
        },
    )

    item = twitter.extract_from_public_metadata("https://x.com/user/status/12345", "12345", None)
    assert item.info.title == "fallback text"
    assert item.info.content_type == "post"
    assert item.transcript[0].text == "fallback text"


def test_extract_metadata_with_article_url_from_error(monkeypatch):
    monkeypatch.setattr(twitter, "try_fetch_tweet_result", lambda sid: {})
    monkeypatch.setattr(twitter, "fetch_fxtwitter_result", lambda url: {})
    monkeypatch.setattr(
        twitter, "fetch_article_metadata",
        lambda url: {"title": "Fallback Title", "description": "Fallback Desc"},
    )

    item = twitter.extract_from_public_metadata(
        "https://x.com/user/status/12345", "12345",
        article_url="https://x.com/i/article/999",
    )
    assert item.info.title == "Fallback Title"
    assert item.transcript[0].text == "Fallback Desc"


def test_fetch_tweet_result_http_error(monkeypatch):
    import urllib.error

    def fake_open(request, timeout=20):
        raise urllib.error.HTTPError(
            "https://cdn.syndication.twimg.com/tweet-result?id=1",
            404, "Not Found", {}, None,
        )

    monkeypatch.setattr(twitter.urllib.request, "urlopen", fake_open)
    with pytest.raises(VideoSummaryError, match="HTTP 404"):
        twitter.fetch_tweet_result("1")


def test_fetch_tweet_result_url_error(monkeypatch):
    import urllib.error

    def fake_open(request, timeout=20):
        raise urllib.error.URLError("timeout")

    monkeypatch.setattr(twitter.urllib.request, "urlopen", fake_open)
    with pytest.raises(VideoSummaryError, match="timeout"):
        twitter.fetch_tweet_result("1")


def test_try_fetch_tweet_result_returns_empty_on_error(monkeypatch):
    import urllib.error

    def fake_open(request, timeout=20):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(twitter.urllib.request, "urlopen", fake_open)
    result = twitter.try_fetch_tweet_result("invalid")
    assert result == {}


def test_fetch_fxtwitter_result_error(monkeypatch):
    import urllib.error

    def fake_open(request, timeout=20):
        raise urllib.error.URLError("failure")

    monkeypatch.setattr(twitter.urllib.request, "urlopen", fake_open)
    assert twitter.fetch_fxtwitter_result("https://x.com/user/status/1") == {}


def test_content_item_from_fxtwitter_no_tweet():
    assert twitter.content_item_from_fxtwitter({"tweet": {}}, "12345") is None


def test_content_item_from_fxtwitter_plain_text():
    item = twitter.content_item_from_fxtwitter(
        {
            "tweet": {
                "url": "https://x.com/user/status/12345",
                "author": {"screen_name": "user"},
                "text": "hello world",
            }
        },
        "12345",
    )
    assert item is not None
    assert item.info.title == "hello world"
    assert item.transcript[0].text == "hello world"


def test_content_item_from_fxtwitter_no_text_no_images():
    assert twitter.content_item_from_fxtwitter(
        {"tweet": {"url": "https://x.com/user/status/1", "author": {"screen_name": "u"}, "text": ""}},
        "1",
    ) is None


def test_article_item_from_fxtwitter_article_missing_id():
    from platforms.base import ContentItem
    item = twitter.article_item_from_fxtwitter_article(
        {"title": "No ID", "content": {"blocks": [{"type": "unstyled", "text": "body"}]}},
        "12345", "https://x.com/u/status/12345", "u", "u",
    )
    assert isinstance(item, ContentItem)
    assert item.info.metadata["article_url"] is None


def test_article_item_preview_text_fallback():
    item = twitter.article_item_from_fxtwitter_article(
        {"title": "Preview", "preview_text": "preview body"},
        "12345", "https://x.com/u/status/12345", "u", "u",
    )
    assert "preview body" in item.transcript[0].text


def test_fxtwitter_article_blocks_non_dict():
    assert twitter.fxtwitter_article_blocks({"content": {"blocks": ["string", {"type": "unstyled", "text": "valid"}]}}) == [
        {"type": "text", "text": "valid"}
    ]


def test_fxtwitter_article_blocks_empty_text_skipped():
    assert twitter.fxtwitter_article_blocks(
        {"content": {"blocks": [{"type": "unstyled", "text": ""}]}}
    ) == []


def test_fxtwitter_article_blocks_heading_detection():
    blocks = twitter.fxtwitter_article_blocks(
        {"content": {"blocks": [{"type": "header-three", "text": "Sub"}]}}
    )
    assert blocks == [{"type": "heading", "text": "Sub"}]


def test_fxtwitter_article_images_no_cover():
    assert twitter.fxtwitter_article_images({}) == []


def test_fxtwitter_article_images_no_media_info():
    assert twitter.fxtwitter_article_images({"cover_media": {}}) == []


def test_fxtwitter_images_no_photos():
    assert twitter.fxtwitter_images({}) == []


def test_fxtwitter_images_photo_missing_url():
    assert twitter.fxtwitter_images({"photos": [{"no_url": True}]}) == []


def test_fetch_article_metadata_url_error(monkeypatch):
    import urllib.error

    def fake_open(request, timeout=20):
        raise urllib.error.URLError("fail")

    monkeypatch.setattr(twitter.urllib.request, "urlopen", fake_open)
    assert twitter.fetch_article_metadata("https://x.com/i/article/1") == {}


def test_fetch_article_metadata_html_title_fallback(monkeypatch):
    from email.message import EmailMessage

    class FakeResponse:
        def __init__(self):
            msg = EmailMessage()
            msg["content-type"] = "text/html; charset=utf-8"
            self.headers = msg

        def read(self):
            return b"<html><title>Page Title</title><body></body></html>"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(twitter.urllib.request, "urlopen", lambda req, timeout=20: FakeResponse())
    result = twitter.fetch_article_metadata("https://x.com/i/article/1")
    assert result["title"] == "Page Title"
    assert result["description"] == ""


def test_fetch_article_metadata_none_url():
    assert twitter.fetch_article_metadata(None) == {}


def test_fetch_article_metadata_untrusted_domain():
    assert twitter.fetch_article_metadata("https://evil.com/i/article/1") == {}


def test_fetch_article_metadata_non_http_scheme():
    assert twitter.fetch_article_metadata("file:///etc/passwd") == {}


def test_tweet_text_full_text():
    assert twitter.tweet_text({"full_text": "full body"}) == "full body"


def test_tweet_text_empty():
    assert twitter.tweet_text({}) == ""


def test_card_summary_list_binding_values():
    card = {
        "binding_values": [
            {"key": "title", "value": {"string_value": "Card Title"}},
            {"key": "description", "value": {"string_value": "Card Desc"}},
        ]
    }
    text = twitter.tweet_text({"card": card})
    assert "Card Title" in text


def test_binding_value_text_dict_various_keys():
    assert twitter.binding_value_text({"scribe_key": "scribe_value"}) == "scribe_value"


def test_binding_value_text_non_dict_non_string():
    assert twitter.binding_value_text(123) == ""
    assert twitter.binding_value_text(None) == ""


def test_nested_get_non_dict():
    assert twitter.nested_get({"a": {"b": "not_a_dict"}}, ("a", "b", "c")) is None


def test_meta_content_name_attribute():
    html = '<meta name="description" content="hello world">'
    assert twitter.meta_content(html, "description") == "hello world"


def test_html_title():
    assert twitter.html_title("<html><title>My Page</title></html>") == "My Page"


def test_article_url_from_error_match():
    err = VideoSummaryError("https://x.com/i/article/12345")
    assert twitter.article_url_from_error(err) == "https://x.com/i/article/12345"


def test_article_url_from_error_no_match():
    assert twitter.article_url_from_error(VideoSummaryError("no url here")) is None


@pytest.mark.parametrize("field", ["quoted_tweet", "quoted_status", "quoted_status_result", "quotedTweet", "quote"])
def test_quoted_article_does_not_change_target_post(monkeypatch, field):
    quoted = {"__typename": "Article", "title": "Quoted", "text": "https://x.com/i/article/999"}
    data = {field: {"result": quoted}, "text": "My own comment"}
    monkeypatch.setattr(twitter, "try_fetch_tweet_result", lambda sid: data)
    monkeypatch.setattr(twitter, "fetch_fxtwitter_result", lambda url: pytest.fail("unrelated article"))
    monkeypatch.setattr(twitter, "fetch_article_metadata", lambda url: pytest.fail("unrelated article"))
    item = twitter.extract_from_public_metadata("https://x.com/user/status/123", "123")
    assert item.info.content_type == "post" and not item.info.metadata["preview_only"]
    assert item.transcript[0].text == "My own comment"
    assert not twitter.tweet_text({field: quoted})


def test_quoted_article_does_not_hide_target_article_preview(monkeypatch):
    url = "https://x.com/i/article/123"
    data = {
        "quoted_tweet": {"text": "https://x.com/i/article/999"},
        "entities": {"urls": [{"expanded_url": url}]},
        "text": "Preview",
    }
    monkeypatch.setattr(twitter, "try_fetch_tweet_result", lambda sid: data)
    monkeypatch.setattr(twitter, "fetch_fxtwitter_result", lambda url: {})
    monkeypatch.setattr(twitter, "fetch_article_metadata", lambda url: {})
    item = twitter.extract_from_public_metadata("https://x.com/user/status/456", "456")
    assert item.info.metadata["article_url"] == url
    assert item.info.metadata["preview_only"] is True


def test_article_url_from_data_string():
    assert twitter.article_url_from_data("check https://x.com/i/article/999 here") == "https://x.com/i/article/999"


def test_article_url_from_data_nested():
    data = {"nested": {"url": "https://twitter.com/i/article/888"}}
    assert twitter.article_url_from_data(data) == "https://twitter.com/i/article/888"


def test_article_url_from_data_http_upgrade():
    assert twitter.article_url_from_data("http://twitter.com/i/article/777") == "https://twitter.com/i/article/777"


def test_article_url_from_data_none():
    assert twitter.article_url_from_data(None) is None


def test_best_video_url_no_candidates():
    assert twitter.best_video_url([]) is None


def test_safe_int_error():
    assert twitter.safe_int("not_a_number") == 0


def test_parse_status_id_statuses_prefix():
    assert twitter.parse_status_id("https://twitter.com/user/statuses/999") == "999"


def test_canonical_url_with_screen_name():
    assert twitter.canonical_url("12345", "user") == "https://x.com/user/status/12345"


def test_canonical_url_without_screen_name():
    assert twitter.canonical_url("12345") == "https://x.com/i/status/12345"


def test_parse_status_id_no_match():
    assert twitter.parse_status_id("https://x.com/explore") is None


def test_match_invalid_scheme():
    assert not twitter.match("ftp://x.com/user/status/1")


def test_match_invalid_host():
    assert not twitter.match("https://attacker.com/twitter.com/user/status/1")

def test_card_summary_non_dict_values():
    card = {"binding_values": {"title": "plain string", "description": "desc"}}
    text = twitter.card_summary(card)
    assert "plain string" in text

def test_card_summary_article_url_only():
    card = {"binding_values": {"card_url": "https://x.com/i/article/42"}}
    text = twitter.card_summary(card)
    assert "/i/article/" in text

def test_tweet_text_card_summary():
    data = {
        "card": {
            "binding_values": {
                "title": {"string_value": "Card Summary Title"},
            }
        }
    }
    text = twitter.tweet_text(data)
    assert text == "Card Summary Title"

def test_tweet_text_article_summary():
    data = {
        "__typename": "Article",
        "title": "Article Title",
        "body": "Article body text",
    }
    text = twitter.tweet_text(data)
    assert "Article Title" in text
    assert "Article body text" in text

def test_extract_tweet_with_article_url_in_data(monkeypatch):
    monkeypatch.setattr(twitter.ytdlp, "extract", lambda url: (_ for _ in ()).throw(VideoSummaryError("no video")))
    monkeypatch.setattr(
        twitter, "fetch_tweet_result",
        lambda sid: {
            "text": "tweet with embedded article link",
            "user": {"name": "User", "screen_name": "user"},
            "__typename": "Article",
            "article_results": {"result": {"title": "Embedded Article"}},
        },
    )
    item = twitter.extract("https://x.com/user/status/12345")
    assert "Embedded Article" in item.transcript[0].text or "tweet with embedded article" in item.transcript[0].text

def test_article_item_without_body_uses_preview():
    item = twitter.article_item_from_fxtwitter_article(
        {"id": "1", "title": "Title", "preview_text": "preview body"},
        "12345", "https://x.com/u/status/12345", "u", "u", owner_pic="https://e.com/pic.jpg",
    )
    assert item.info.owner_pic == "https://e.com/pic.jpg"
    assert "preview body" in item.transcript[0].text

def test_content_item_from_fxtwitter_owner_pic_http_upgrade():
    item = twitter.content_item_from_fxtwitter(
        {
            "tweet": {
                "url": "https://x.com/u/status/1",
                "author": {
                    "screen_name": "u",
                    "avatar_url": "http://pbs.twimg.com/pic.jpg",
                },
                "text": "hello",
                "media": {"photos": [{"url": "https://e.com/p.jpg"}]},
            }
        },
        "1",
    )
    assert item.info.owner_pic == "https://pbs.twimg.com/pic.jpg"

def test_fxtwitter_images_photo_without_url_string():
    assert twitter.fxtwitter_images({"photos": [{"media_url_https": "https://e.com/p.jpg"}]}) == ["https://e.com/p.jpg"]


def test_fetch_tweet_result_json_error(monkeypatch):
    class FakeResp:
        def read(self):
            return b"not json"
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass

    monkeypatch.setattr(twitter.urllib.request, "urlopen", lambda req, timeout=20: FakeResp())
    with pytest.raises(VideoSummaryError, match="不是有效 JSON"):
        twitter.fetch_tweet_result("1")


def test_match_http_scheme():
    assert twitter.match("http://x.com/user/status/1")


def test_fetch_fxtwitter_result_json_error(monkeypatch):
    class FakeResp:
        def read(self):
            return b"not json"
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass

    monkeypatch.setattr(twitter.urllib.request, "urlopen", lambda req, timeout=20: FakeResp())
    assert twitter.fetch_fxtwitter_result("https://x.com/user/status/1") == {}


def test_card_summary_scalar_values():
    assert twitter.card_summary(123) == ""
    assert twitter.card_summary("string") == ""


def test_card_summary_values_not_dict():
    card = {"binding_values": {"key": 123}}
    assert twitter.card_summary(card) == ""


def test_article_url_from_data_no_match():
    assert twitter.article_url_from_data([1, 2, 3]) is None


def test_collect_article_strings_from_list():
    candidates: list[str] = []
    twitter.collect_article_strings([{"__typename": "Article", "text": "item1"}, {"text": "item2"}], candidates)
    assert candidates


def test_extract_from_public_metadata_no_text_with_fxtwitter_item(monkeypatch):
    monkeypatch.setattr(twitter, "try_fetch_tweet_result", lambda sid: {})
    monkeypatch.setattr(
        twitter, "fetch_fxtwitter_result",
        lambda url: {
            "tweet": {
                "url": "https://x.com/u/status/1",
                "author": {"screen_name": "u"},
                "text": "",
                "media": {"photos": [{"url": "https://e.com/p.jpg"}]},
            }
        },
    )
    monkeypatch.setattr(twitter, "fetch_article_metadata", lambda url: {})
    item = twitter.extract_from_public_metadata("https://x.com/u/status/1", "1", None)
    assert item is not None
    assert item.images == ["https://e.com/p.jpg"]


def test_twitter_redirect_ssrf_and_derived_avatar_filtered(monkeypatch):
    class _RedirectResp:
        headers = {"Content-Type": "text/html"}

        def __init__(self, final_url: str, body: bytes = b"<html><title>T</title></html>"):
            self._url = final_url
            self._body = body

        def geturl(self):
            return self._url

        def read(self, n=-1):
            return self._body

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(
        twitter.urllib.request,
        "urlopen",
        lambda req, timeout=20: _RedirectResp("http://127.0.0.1/internal", b"{}"),
    )
    with pytest.raises(VideoSummaryError, match="禁止访问"):
        twitter.fetch_tweet_result("12345")

    monkeypatch.setattr(
        twitter.urllib.request,
        "urlopen",
        lambda req, timeout=20: _RedirectResp("https://evil.example/phish"),
    )
    assert twitter.fetch_article_metadata("https://x.com/i/article/1") == {}

    assert twitter.avatar_url_from_syndication_user({"profile_image_url_https": "http://127.0.0.1/a_normal.jpg"}) is None
    fx_item = twitter.content_item_from_fxtwitter(
        {
            "tweet": {
                "url": "http://127.0.0.1/evil",
                "author": {"screen_name": "u", "avatar_url": "http://127.0.0.1/av.jpg"},
                "text": "hello",
                "media": {"photos": [{"url": "http://127.0.0.1/p.jpg"}]},
            }
        },
        "99",
    )
    assert fx_item is not None
    assert fx_item.source_url == "https://x.com/u/status/99"
    assert fx_item.info.owner_pic is None
    assert fx_item.images is None


def test_default_extract_prefers_public_metadata_before_ytdlp(monkeypatch):
    from platforms.base import ContentInfo, ContentItem

    called = {"metadata": 0, "ytdlp": 0}

    def fake_meta(url: str, status_id: str, article_url=None):
        called["metadata"] += 1
        return ContentItem(
            platform="twitter",
            info=ContentInfo(title="fast post", content_type="post", external_id=status_id),
            source_url=url,
            media_url=url,
        )

    def fake_ytdlp(url: str):
        called["ytdlp"] += 1
        raise VideoSummaryError("should not run")

    monkeypatch.setattr(twitter, "extract_from_public_metadata", fake_meta)
    monkeypatch.setattr(twitter.ytdlp, "extract", fake_ytdlp)

    item = twitter.extract("https://x.com/portertech/status/2122887379874976134")
    assert item.info.title == "fast post"
    assert called == {"metadata": 1, "ytdlp": 0}


def test_default_extract_falls_back_to_ytdlp_when_public_metadata_fails(monkeypatch):
    from platforms.base import ContentInfo, ContentItem

    def fail_meta(url: str, status_id: str, article_url=None):
        raise VideoSummaryError("no public data")

    def fake_ytdlp(url: str):
        return ContentItem(
            platform="Twitter",
            info=ContentInfo(title="video tweet", external_id="old"),
            source_url=url,
            media_url=url,
            requires_asr=True,
        )

    monkeypatch.setattr(twitter, "extract_from_public_metadata", fail_meta)
    monkeypatch.setattr(twitter.ytdlp, "extract", fake_ytdlp)

    item = twitter.extract("https://x.com/author/status/12345")
    assert item.platform == "twitter"
    assert item.info.content_type == "video"
    assert item.info.external_id == "12345"
