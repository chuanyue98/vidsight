"""Cross-route tests with isolated records and no external requests."""

import json
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from core.platform_errors import PlatformError
from web import app, library


@pytest.fixture
def store(tmp_path, monkeypatch):
    db = tmp_path / 'library.db'
    monkeypatch.setattr(app, 'DB_PATH', db)
    monkeypatch.setattr(app, 'ARCHIVE_DIR', tmp_path / 'archives')
    monkeypatch.delenv('VIDSIGHT_AGENT_TOKEN', raising=False)
    library.init_db(db)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executemany('''INSERT INTO analyses(id, title, plain_text, summary, source_url)
            VALUES (?, 'Title', 'original transcript', ?, 'https://example.org/a')''',
            [('a', json.dumps({'overview': 'original'})), ('b', json.dumps({'overview': ['bad']}))])
    with closing(TestClient(app.app)) as client:
        yield db, client


def test_restore_is_scoped_reversible_and_bounded(store):
    db, client = store
    url = '/api/analyses/a/versions'
    for i in range(22):
        library.update_analysis_summary('a', {'overview': str(i)}, db)
    versions = client.get(url).json()['items']
    assert [v['summary']['overview'] for v in versions] == [str(i) for i in range(20, 0, -1)]
    restore = f"/{versions[-1]['id']}/restore"
    assert client.post('/api/analyses/b/versions' + restore).status_code == 404
    assert client.post(url + restore).status_code == 200
    detail = library.load_analysis_detail('a', db)
    assert detail['summary']['overview'] == '1'
    assert detail['transcript']['plain_text'] == 'original transcript'
    assert client.get(url).json()['items'][0]['summary']['overview'] == '21'
    library.delete_analysis('a', db)
    assert client.get(url).status_code == 404
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM summary_history').fetchone()[0] == 0


def test_legacy_shapes_and_version_preview_match_restore(store):
    db, client = store
    assert client.get('/api/analyses').json()['total'] == 2
    assert library.load_analysis_detail('b', db)['summary']['overview'] == ''
    library.update_analysis_summary('b', {'overview': 'legacy', 'chapter_outline': [['01:23', 'Intro']]}, db)
    library.update_analysis_summary('b', {'overview': 'new'}, db)
    url = '/api/analyses/b/versions'
    version, = client.get(url).json()['items']
    assert version['summary']['chapter_outline'][0]['title'] == 'Intro'
    assert client.post(f"{url}/{version['id']}/restore").is_success
    assert library.load_analysis_detail('b', db)['summary'] == version['summary']


@pytest.mark.parametrize('output', [{'raw': 'bad'}, {'overview': ['wrong type']}, {}])
def test_invalid_resummary_does_not_write_history_or_current(store, monkeypatch, output):
    db, client = store
    monkeypatch.setattr(app, 'summarize_with_llm', lambda *args, **kwargs: output)
    response = client.post('/api/analyses/a/resummarize', json={'api_key': 'test', 'model_modality': 'text'})
    assert response.status_code == 502, response.text
    assert library.load_analysis_detail('a', db)['summary'] == {'overview': 'original'}
    assert client.get('/api/analyses/a/versions').json()['items'] == []


def test_sync_response_cannot_overwrite_edits(store):
    db, _ = store
    assert library.update_analysis_sync_status('a', 'syncing', None, None, db)
    library.update_analysis_summary('a', {'overview': 'original'}, db)
    assert library.update_analysis_sync_status('a', 'success', None, 'notion', db)
    assert library.update_analysis_sync_status('a', 'syncing', None, None, db)
    library.update_analysis_transcript('a', 'edited', '', [], db)
    assert not library.update_analysis_sync_status('a', 'success', None, 'notion', db)
    assert library.load_analysis_detail('a', db)['video']['sync_status'] == 'stale'


def test_restart_distinguishes_saved_record_from_unfinished_jobs(store):
    db, _ = store
    for key, status in [('a', 'running'), ('missing', 'running'), ('waiting', 'paused')]:
        library.save_job(dict(id=key, record_id=key, status=status, message='', created_at=1), db)
    library.mark_incomplete_jobs_interrupted(db, 10)
    assert library.load_job('a', db)['status'] == 'done'
    for key in ('missing', 'waiting'):
        job = library.load_job(key, db)
        assert (job['status'], job['error_code'], job['completed_at']) == ('error', 'interrupted', 10)


@pytest.mark.parametrize('path', ['/api/extract', '/api/agent/extract'])
def test_platform_failure_exposes_only_safe_code_and_hint(store, monkeypatch, path):
    _, client = store
    error = PlatformError('login_required', 'private diagnostic')

    def reject(*args, **kwargs):
        raise error

    monkeypatch.setattr(app, 'resolve_content', reject)
    response = client.post(path, json={'url': 'https://example.org/a'})
    assert response.status_code == 400
    assert response.json() == {'detail': error.hint, 'error_code': error.code}
