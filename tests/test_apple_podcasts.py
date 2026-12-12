"""Offline regression tests for public Apple Podcasts episode resolution."""

from urllib.parse import parse_qs, urlsplit

import pytest

from core import VideoSummaryError
from platforms.extractors import podcasts_rss as podcasts

SHOW_URL = "https://podcasts.apple.com/us/podcast/example/id123"
EPISODE_URL = SHOW_URL + "?i=456"
FEED = "https://example.org/feed.xml"
AUDIO = "https://example.org/old.mp3"
SHOW = {"kind": "podcast", "collectionId": 123, "collectionName": "Show", "feedUrl": FEED}
OLD = {"kind": "podcast-episode", "collectionId": 123, "trackId": 456, "trackName": "News"}
NEW = {**OLD, "trackId": 789, "episodeUrl": "https://example.org/new.mp3"}


def _mock_apple(monkeypatch, direct=(), *, recent=(SHOW, NEW), expanded=None, rss=None):
    calls = []

    def lookup(url):
        parts = urlsplit(url)
        assert (parts.scheme, parts.netloc, parts.path) == ("https", "itunes.apple.com", "/lookup")
        query = parse_qs(parts.query)
        assert query["entity"] == ["podcastEpisode"]
        calls.append(query["id"][0])
        if query["id"] == ["123"]:
            if query["limit"] == ["200"]:
                assert expanded is not None
                if isinstance(expanded, Exception):
                    raise expanded
                return {"results": list(expanded)}
            assert query["limit"] == ["50"]
            return {"results": list(recent)}
        assert query["id"] == ["456"]
        if isinstance(direct, Exception):
            raise direct
        return {"results": list(direct)}

    def fetch(url, **kwargs):
        assert url == FEED and rss is not None
        assert not kwargs.get("cookies")
        xml = f"<rss version='2.0'><channel><title>Show</title>{rss}</channel></rss>"
        return xml.encode(), url, "application/rss+xml", {}

    monkeypatch.setattr(podcasts, "fetch_json_api", lookup)
    monkeypatch.setattr(podcasts, "fetch_response", fetch)
    return calls


def _entry(guid, link="", audio=AUDIO):
    enclosure = f'<enclosure type="audio/mpeg" url="{audio}"/>' if audio else ""
    return (
        f'<item><guid isPermaLink="false">{guid}</guid><title>News</title><link>{link}</link>'
        f"<description>Show notes</description>{enclosure}</item>"
    )


def _assert_old_episode(item):
    assert item.platform == "apple_podcasts"
    assert item.media_url == AUDIO and item.requires_asr
    assert item.info.content_type == "audio"
    assert item.info.external_id == item.info.metadata["episode_id"] == "456"
    assert item.info.metadata["podcast_id"] == "123"
    assert item.source_url == item.embed_url == item.info.embed_url == (
        "https://podcasts.apple.com/podcast/id123?i=456"
    )


def test_old_episode_direct_lookup_uses_both_ids(monkeypatch):
    target = {**OLD, "episodeUrl": AUDIO, "trackTimeMillis": 62000}
    calls = _mock_apple(monkeypatch, [NEW, SHOW, target])
    item = podcasts.extract(EPISODE_URL)
    _assert_old_episode(item)
    assert item.info.duration == 62 and item.info.owner == "Show"
    assert calls == ["123", "456"]


def test_full_recent_list_and_empty_direct_lookup_expand_only_for_target(monkeypatch):
    recent = [SHOW] + [{**NEW, "trackId": i} for i in range(500, 550)]
    expanded = [*recent, {**OLD, "episodeUrl": AUDIO}]
    calls = _mock_apple(monkeypatch, recent=recent, expanded=expanded)
    _assert_old_episode(podcasts.extract(EPISODE_URL))
    assert calls == ["123", "456", "123"]
    assert len(podcasts.extract_collection(SHOW_URL)) == 50
    assert calls == ["123", "456", "123", "123"]


def test_recent_episode_needs_no_extra_lookup(monkeypatch):
    calls = _mock_apple(monkeypatch, recent=[SHOW, NEW, {**OLD, "episodeUrl": AUDIO}])
    _assert_old_episode(podcasts.extract(EPISODE_URL))
    assert calls == ["123"]


@pytest.mark.parametrize("pid", [999, None])
def test_direct_lookup_must_establish_ownership(monkeypatch, pid):
    _mock_apple(monkeypatch, [{**OLD, "collectionId": pid, "episodeUrl": AUDIO}])
    with pytest.raises(VideoSummaryError, match="节目 ID"):
        podcasts.extract(EPISODE_URL)


def test_foreign_show_and_episode_cannot_supply_feed_or_audio(monkeypatch):
    foreign = {**OLD, "collectionId": 999, "episodeUrl": AUDIO}
    _mock_apple(monkeypatch, [NEW], recent=[{**SHOW, "collectionId": 999}, foreign])
    with pytest.raises(VideoSummaryError, match="未找到指定单集"):
        podcasts.extract(EPISODE_URL)


def test_exact_guid_beats_newer_episode_with_same_title(monkeypatch):
    rss = _entry("new", audio=NEW["episodeUrl"]) + _entry("opaque-guid")
    _mock_apple(monkeypatch, [{**OLD, "episodeGuid": "opaque-guid"}], rss=rss)
    _assert_old_episode(podcasts.extract(EPISODE_URL))


def test_empty_lookup_can_still_match_apple_permalink(monkeypatch):
    _mock_apple(monkeypatch, rss=_entry("opaque", EPISODE_URL))
    _assert_old_episode(podcasts.extract(EPISODE_URL))


@pytest.mark.parametrize(
    "rss",
    [
        _entry("opaque"),
        _entry("other", "https://example.org/?i=456"),
        _entry("456", "https://podcasts.apple.com/podcast/id999?i=456"),
        _entry("ep-456", SHOW_URL + "?i=789"),
        _entry("456") + _entry("ep-456"),
    ],
)
def test_no_title_only_conflicting_or_ambiguous_rss_match(monkeypatch, rss):
    _mock_apple(monkeypatch, [OLD], rss=rss)
    with pytest.raises(VideoSummaryError, match="单集"):
        podcasts.extract(EPISODE_URL)


def test_no_match_reports_scope_without_claiming_a_paywall(monkeypatch):
    _mock_apple(monkeypatch, [NEW], rss=_entry("789"))
    with pytest.raises(VideoSummaryError, match="50.*RSS.*未找到指定单集 456") as error:
        podcasts.extract(EPISODE_URL)
    assert "付费" not in str(error.value)


def test_episode_url_can_also_appear_as_preview_url(monkeypatch):
    # Apple's public catalog can repeat the full episode URL in both fields.
    _mock_apple(monkeypatch, [{**OLD, "episodeUrl": AUDIO, "previewUrl": AUDIO}])
    _assert_old_episode(podcasts.extract(EPISODE_URL))


def test_rss_cannot_relabel_preview_as_full_audio(monkeypatch):
    _mock_apple(monkeypatch, [{**OLD, "previewUrl": AUDIO}], rss=_entry("ep-456"))
    with pytest.raises(VideoSummaryError, match="预览"):
        podcasts.extract(EPISODE_URL)


def test_no_article_fallback_for_notes_without_audio(monkeypatch):
    _mock_apple(monkeypatch, rss=_entry("ep-456", audio=None))
    with pytest.raises(VideoSummaryError, match="未提供公开音频"):
        podcasts.extract(EPISODE_URL)


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"isSubscriptionOnly": True, "episodeUrl": AUDIO}, "付费"),
        ({"trackPrice": 1.99, "previewUrl": AUDIO}, "付费"),
        ({"previewUrl": AUDIO}, "预览"),
        ({"episodeUrl": AUDIO, "isPreview": True}, "预览"),
        ({"episodeUrl": "http://127.0.0.1/audio.mp3"}, "内网"),
    ],
)
def test_reject_restricted_preview_and_unsafe_media(monkeypatch, fields, reason):
    _mock_apple(monkeypatch, [{**OLD, **fields}], recent=[NEW])
    with pytest.raises(VideoSummaryError, match=reason):
        podcasts.extract(EPISODE_URL)


@pytest.mark.parametrize("query", ["?i=", "?i", "?i=456&i=789", "?i=456abc"])
def test_invalid_episode_never_becomes_latest_or_collection(monkeypatch, query):
    calls = _mock_apple(monkeypatch)
    url = SHOW_URL + query
    assert not podcasts.match_collection(url)
    with pytest.raises(VideoSummaryError, match="单集 ID"):
        podcasts.extract(url)
    assert not calls


def test_direct_timeout_keeps_recent_guid_for_strict_rss_match(monkeypatch):
    recent = [SHOW, NEW, {**OLD, "episodeGuid": "opaque"}]
    rss = _entry("456", audio=NEW["episodeUrl"]) + _entry("opaque")
    calls = _mock_apple(monkeypatch, TimeoutError(), recent=recent, rss=rss)
    _assert_old_episode(podcasts.extract(EPISODE_URL))
    assert calls == ["123", "456"]


def test_expanded_lookup_network_error_can_use_unique_rss_permalink(monkeypatch):
    recent = [SHOW] + [{**NEW, "trackId": i} for i in range(500, 550)]
    calls = _mock_apple(
        monkeypatch, recent=recent, expanded=VideoSummaryError("HTTP 503"), rss=_entry("opaque", EPISODE_URL)
    )
    _assert_old_episode(podcasts.extract(EPISODE_URL))
    assert calls == ["123", "456", "123"]


@pytest.mark.parametrize(
    ("rss", "reason"),
    [(_entry("789"), "timed out"), (_entry("456") + _entry("ep-456"), "多个匹配"), (_entry("456"), "预览")],
)
def test_lookup_timeout_cannot_bypass_rss_checks(monkeypatch, rss, reason):
    recent = [SHOW, {**OLD, "previewUrl": AUDIO}] if reason == "预览" else [SHOW, NEW]
    _mock_apple(monkeypatch, VideoSummaryError("timed out"), recent=recent, rss=rss)
    with pytest.raises(VideoSummaryError, match=reason):
        podcasts.extract(EPISODE_URL)


def test_lookup_timeout_without_feed_preserves_original_error(monkeypatch):
    failure = VideoSummaryError("HTTP 503")
    _mock_apple(monkeypatch, failure, recent=[NEW])
    with pytest.raises(VideoSummaryError) as caught:
        podcasts.extract(EPISODE_URL)
    assert caught.value is failure


def test_lookup_failure_is_not_reported_as_missing_episode(monkeypatch):
    _mock_apple(monkeypatch, VideoSummaryError("HTTP 429"))
    with pytest.raises(VideoSummaryError, match="HTTP 429"):
        podcasts.extract(EPISODE_URL)
