"""Known preview material must stop before transcription or persistence."""

import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from core.platform_errors import PlatformError
from platforms import extract_raw, resolver
from platforms.extractors import global_publishing, twitter, webpage, ytdlp
from web import app, library


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for module in (resolver, twitter):
        monkeypatch.setattr(module, 'check_url_safety', lambda url: None)
    monkeypatch.setattr(twitter, 'try_fetch_tweet_result', lambda sid: {})
    monkeypatch.setattr(twitter, 'fetch_article_metadata', lambda url: {})
    monkeypatch.setattr(twitter, 'fetch_fxtwitter_result', lambda url: {})
    monkeypatch.setattr(ytdlp, 'extract', lambda url: pytest.fail('attempted media fallback'))


def test_browser_state_route(monkeypatch):
    status = {'available': False, 'engine': 'none', 'message': '未找到浏览器。'}
    monkeypatch.setattr(app, 'browser_status', lambda: status)
    with closing(TestClient(app.app)) as client:
        assert client.get('/api/platforms/browser').json() == status


def test_long_post_preference_and_short_post(monkeypatch):
    data = {'text': '短', 'full_text': '普通全文'}
    monkeypatch.setattr(twitter, 'try_fetch_tweet_result', lambda sid: data)
    assert twitter.tweet_text(data) == '普通全文'
    data['note_tweet'] = {'note_tweet_results': {'result': {'text': '长文的完整正文'}}}
    assert extract_raw('https://x.com/name/status/12345').transcript[0].text == '长文的完整正文'
    data.clear()
    data['text'] = '好'
    assert extract_raw('https://x.com/name/status/12345').transcript[0].text == '好'


@pytest.mark.parametrize('path', ['/api/extract', '/api/agent/extract'])
def test_preview_fails_without_saving(path, tmp_path, monkeypatch):
    db = tmp_path / 'library.db'
    monkeypatch.setattr(app, 'DB_PATH', db)
    monkeypatch.delenv('VIDSIGHT_AGENT_TOKEN', raising=False)
    library.init_db(db)
    article = {'title': 'Title', 'preview_text': 'Preview' * 100, 'id': '123'}
    monkeypatch.setattr(twitter, 'fetch_fxtwitter_result', lambda url: {'tweet': {'article': article}})
    with closing(TestClient(app.app)) as client:
        response = client.post(path, json={'url': 'https://x.com/user/status/12345'})
        assert response.status_code == 400
        assert response.json() == {'error_code': 'preview_only', 'detail': PlatformError('preview_only').hint}
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute('SELECT count(*) FROM analyses').fetchone()[0] == 0


def test_x_wrong_post_never_supplies_article():
    tweet = {'url': 'https://x.com/name/status/999', 'article': {'title': 'Other'}}
    assert twitter.content_item_from_fxtwitter({'tweet': tweet}, '123') is None


def test_x_article_matches_target_and_requires_body(monkeypatch):
    url = 'https://x.com/user/status/12345'
    data = {'text': 'https://x.com/i/article/123'}
    monkeypatch.setattr(twitter, 'try_fetch_tweet_result', lambda sid: data)
    article = {'id': '456', 'content': {'blocks': [{'text': '正文'}]}}
    monkeypatch.setattr(twitter, 'fetch_fxtwitter_result', lambda url: {'tweet': {'article': article}})
    with pytest.raises(PlatformError) as error:
        extract_raw(url)
    assert error.value.code == 'preview_only'
    article['id'] = '123'
    assert '正文' in extract_raw(url).transcript[0].text


def test_member_only_preview_and_public_mention(monkeypatch):
    url = 'https://medium.com/@writer/essay-123'
    body = '<article><p>Why the phrase Member-only story appears in some places.</p></article>'
    marker = '<script type="application/ld+json">{"@type":"NewsArticle","isAccessibleForFree":false}</script>'
    monkeypatch.setattr(global_publishing, 'fetch_html_page', lambda url, **kw: (marker + body, url))
    with pytest.raises(PlatformError) as error:
        extract_raw(url)
    assert error.value.code == 'preview_only'
    marker = ''
    assert extract_raw(url).platform == 'medium'


@pytest.mark.parametrize('extra', [{}, {'podcast_url': 'https://example.com/preview.mp3'}])
def test_paid_substack_does_not_retry_as_public_html(monkeypatch, extra):
    post = {'audience': 'only_paid', 'title': 'Paid', 'body_html': '<p>Preview</p>', **extra}
    monkeypatch.setattr(global_publishing, 'fetch_json_api', lambda *a, **kw: post)
    monkeypatch.setattr(global_publishing, 'fetch_html_page', lambda *a, **kw: pytest.fail('fallback'))
    with pytest.raises(PlatformError) as error:
        extract_raw('https://demo.substack.com/p/paid-only')
    assert error.value.code == 'preview_only'


@pytest.mark.parametrize('code', ['preview_only', 'verification_required'])
def test_custom_domain_does_not_retry_as_media(monkeypatch, code):
    def blocked(url, **kwargs):
        raise PlatformError(code)

    monkeypatch.setattr(ytdlp, 'match', lambda url: True)
    monkeypatch.setattr(ytdlp, 'has_specific_extractor', lambda url: False)
    monkeypatch.setattr(webpage, 'extract', blocked)
    with pytest.raises(PlatformError) as error:
        extract_raw('https://example.org/p/story')
    assert error.value.code == code
