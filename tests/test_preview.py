"""Preview and bookmark boundaries: never use the operator's library or network."""
import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from core import SubtitleLine
from platforms.base import ContentInfo, ContentItem
from web import analysis, app, library

URL = 'https://example.org/lesson?p=2'


@pytest.fixture
def session(monkeypatch):
    source = ContentItem('example', ContentInfo(title='课程', external_id='lesson',
                         pic='https://example.org/cover.jpg', duration=15, metadata={'page_no': 2}),
                         URL, transcript=[SubtitleLine(6, 12, '保留原文，不重复转写。')], transcript_source='subtitle')
    resolve = Mock(return_value=source)
    monkeypatch.setattr(app, 'resolve_content', resolve)
    monkeypatch.setattr(analysis, 'archive_cover', lambda *a: pytest.fail('unexpected cover download'))
    monkeypatch.setattr(analysis, 'archive_content', lambda *a, **k: pytest.fail('unexpected archive'))
    with TestClient(app.app) as http:
        yield http, resolve


def count():
    with library._connect(app.DB_PATH) as conn:
        return tuple(conn.execute('SELECT count(*) FROM ' + table).fetchone()[0]
                     for table in ('analyses', 'analysis_jobs'))


def run(http, url=URL):
    result = http.post('/api/preview', json={'url': url, 'use_llm': False, 'allow_archive': True,
                       'sync_on_complete': True, 'keep_files': True, 'notion_api_key': 'never-echo'})
    assert result.status_code == 200
    assert 'never-echo' not in result.text and 'no-store' in result.headers['cache-control']
    events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith('data: ')]
    assert all('saved' not in ev for ev in events)
    assert events[-1]['done']
    return events[-1]['preview']


def test_preview_then_save_exact_result_once(session):
    http, resolve = session
    preview = run(http)
    assert count() == (0, 0)
    assert not list(app.ARCHIVE_DIR.rglob('*'))
    snapshot = json.loads(preview['snapshot'])['payload']
    assert snapshot['transcript']['lines'][0]['start'] == 6
    assert snapshot['summary']['overview']
    tampered = {**preview, 'snapshot': preview['snapshot'].replace('课程', '伪造')}
    assert http.post('/api/preview/save', json=tampered).status_code == 400
    assert count() == (0, 0)
    data = http.post('/api/preview/save', json=preview).json()
    assert data == {'record_id': 'example:lesson:p2', 'reused': False}
    existing = http.get('/api/analyses/example:lesson:p2/detail').json()
    assert existing['transcript']['plain_text'] == snapshot['transcript']['plain_text']
    assert existing['summary'] == snapshot['summary']
    assert http.post('/api/preview/save', json=preview).json()['reused']
    assert resolve.call_count == 1 and count() == (1, 0)
    library.update_analysis_summary(data['record_id'], {'overview': '手工订正'}, app.DB_PATH)
    again = run(http)
    assert http.post('/api/preview/save', json=again).json()['reused']
    assert library.load_analysis_summary(data['record_id'], app.DB_PATH)['overview'] == '手工订正'


def test_link_only_no_fetch_then_promote_and_keep_tags(session):
    http, resolve = session
    short = 'https://example.org/short'
    saved = http.post('/api/bookmarks', json={'url': short}).json()
    assert not saved['reused'] and count() == (1, 0)
    assert http.post('/api/bookmarks', json={'url': short}).json()['reused']
    assert not resolve.called
    marker = saved['record_id']
    assert http.get('/api/analyses/'+marker+'/detail').json()['video']['content_type'] == 'bookmark'
    assert library.find_existing_record_by_url(short, app.DB_PATH) is None
    assert http.post('/api/search/semantic', json={'q':'example'}).json()['items'] == []
    with library._connect(app.DB_PATH) as conn:
        conn.execute('UPDATE analysis_organization SET folder=? WHERE analysis_id=?', ('学习', marker))
    preview = run(http, short)
    assert count() == (1, 0)
    assert http.post('/api/preview/save', json=preview).json()['record_id'] == 'example:lesson:p2'
    assert count() == (1, 0)
    item, = http.get('/api/analyses').json()['items']
    assert item['favorite'] and item['folder'] == '学习'
    assert http.post('/api/bookmarks', json={'url': URL}).json()['reused']
    assert count() == (1, 0)


def test_preview_failure_does_not_leave_retry_data_or_a_job(session, monkeypatch):
    from core import VideoSummaryError
    from web.summary_runtime import SummaryRun
    http, _ = session
    key = b'preview-fixture'
    cache = SummaryRun()
    cache.remember(key, {'overview': 'other job'})
    cache.save_for_retry()

    def failed(*args, **kwargs):
        run = SummaryRun()
        assert run.resume(key) is None
        run.remember(key, {'overview': 'preview fragment'})
        run.save_for_retry()
        raise VideoSummaryError('模型调用失败')

    monkeypatch.setattr(app, 'summarize_with_llm', failed)
    reply = http.post('/api/preview', json={'url': URL, 'api_key': 'not-a-key', 'use_llm': True})
    assert '模型调用失败' in reply.text and 'signature' not in reply.text
    assert cache.resume(key) == {'overview': 'other job'}
    assert count() == (0, 0)


def test_local_preview_cleans_upload_and_does_not_repeat_asr(session, monkeypatch):
    http, resolve = session
    paths = []

    def transcribe(self, path, *args, **kwargs):
        paths.append(path)
        assert path.read_bytes() == b'fake-input'
        return [SubtitleLine(0, 1, '上传样例的转写')]

    monkeypatch.setattr(analysis.AnalysisService, '_run_local_asr', transcribe)
    result = http.post('/api/preview/local', files={'file': ('样例.wav', b'fake-input')},
                       data={'config': json.dumps({'use_llm': False, 'sync_on_complete': True})})
    assert result.status_code == 200
    events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith('data: ')]
    assert not any('saved' in event for event in events)
    assert count() == (0, 0) and not resolve.called and not paths[0].exists()
    saved = http.post('/api/preview/save', json=events[-1]['preview']).json()
    assert count() == (1, 0) and len(paths) == 1
    detail = http.get('/api/analyses/' + saved['record_id'] + '/detail').json()
    assert detail['video']['title'] == '样例.wav' and detail['transcript']['plain_text'] == '上传样例的转写'


@pytest.mark.parametrize('url', ['not a url', 'file:///local', 'https://user:pass@example.org/'])
def test_bad_bookmark(session, url):
    http, resolve = session
    assert http.post('/api/bookmarks', json={'url': url}).status_code == 422
    assert not resolve.called and count() == (0, 0)
