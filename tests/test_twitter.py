from __future__ import annotations

import pytest

from core import VideoSummaryError
from platforms.extractors import twitter


def test_match_x_status_url():
    assert twitter.match("https://x.com/KyrieCheungYep/status/2055862069636080011")
    assert twitter.match("https://twitter.com/example/status/12345")
    assert not twitter.match("https://x.com/example")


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


def test_ytdlp_success_is_normalized_to_twitter(monkeypatch):
    from platforms.base import ContentInfo, ContentItem

    monkeypatch.setattr(
        twitter.ytdlp,
        "extract",
        lambda url: ContentItem(
            platform="Twitter",
            info=ContentInfo(title="video", external_id="old"),
            source_url=url,
            media_url=url,
            requires_asr=True,
        ),
    )

    item = twitter.extract("https://x.com/user/status/12345")

    assert item.platform == "twitter"
    assert item.info.external_id == "12345"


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
    monkeypatch.setattr(twitter, "fetch_article_metadata", lambda article_url: {})

    item = twitter.extract("https://x.com/author/status/2055862069636080011")

    assert item.info.content_type == "article"
    assert item.requires_asr is False
    assert "https://x.com/i/article/2055301808881532928" in item.transcript[0].text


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
