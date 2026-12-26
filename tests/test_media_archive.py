"""Exercise the workbench API with real temporary storage and offline media fixtures."""
from __future__ import annotations

import threading
import time
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core import SubtitleLine, archive
from core.archive import safe_archive_id
from platforms.base import ContentInfo, ContentItem
from web import app, library


@pytest.fixture
def client(monkeypatch):
    def resolve(url, *args, **kwargs):
        return ContentItem('podcast', ContentInfo(title='原题', external_id='1', content_type='audio'),
                           url, media_url='https://example.org/fresh.wav',
                           transcript=[SubtitleLine(0, 1, '需要保留的原文')], transcript_source='subtitle')
    monkeypatch.setattr(app, 'resolve_content', resolve)
    with TestClient(app.app) as http:
        result = http.post('/api/extract', json={'url': 'https://example.org/1', 'save_to_library': True})
        assert result.json()['saved_id'] == 'podcast:1'
        yield http


URL = '/api/media-archive/podcast:1'
DETAIL = '/api/analyses/podcast:1/detail'


def audio(url, folder):
    assert url == 'https://example.org/fresh.wav'
    path = Path(folder) / 'audio.wav'
    with wave.open(str(path), 'wb') as file:
        file.setparams((1, 2, 8000, 0, 'NONE', 'NONE'))
        file.writeframes(bytes(16000))
    return path


def finished(client):
    for _ in range(200):
        state = client.get(URL).json()
        if state['status'] != 'pending':
            return state
        time.sleep(0.02)
    pytest.fail('archive worker did not finish')


def test_save_once_missing_repair_remove_keeps_knowledge(client, monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls = []

    def download(url, folder):
        calls.append(url)
        started.set()
        assert release.wait(5)
        return audio(url, folder)

    monkeypatch.setattr(archive, 'download_audio', download)
    before = client.get(DETAIL).json()
    assert before['media_archive']['status'] == 'idle'
    try:
        assert client.post(URL).json()['status'] == 'pending'
        assert started.wait(3)
        assert client.post(URL).json()['status'] == 'pending'
        assert client.delete(URL).status_code == 409
    finally:
        release.set()
    state = finished(client)
    assert state['status'] == 'saved' and state['size_bytes'] > 0 and state['can_remove']
    assert client.post(URL).json()['status'] == 'saved' and len(calls) == 1
    folder = app.ARCHIVE_DIR / safe_archive_id('podcast:1')
    local = folder / 'audio.wav'
    (folder / 'cover.jpg').write_bytes(b'keep')
    local.rename(folder / 'moved.wav')
    assert client.get(DETAIL).json()['media_archive']['status'] == 'missing'
    assert client.post(URL).is_success
    assert finished(client)['status'] == 'saved' and len(calls) == 2
    assert client.delete(URL).json()['status'] == 'idle'
    after = client.get(DETAIL).json()
    for key in ('video', 'transcript', 'summary'):
        assert before[key] == after[key]
    assert not local.exists() and (folder / 'cover.jpg').read_bytes() == b'keep'
    assert (folder / 'moved.wav').exists()


def test_background_failure_and_retry(client, monkeypatch):
    def fail(*args):
        raise OSError('private diagnostic')
    monkeypatch.setattr(archive, 'download_audio', fail)
    res = client.post('/api/extract', json={'url': 'https://example.org/1', 'save_to_library': True,
                                            'allow_archive': True, 'force': True})
    assert res.is_success
    state = finished(client)
    assert state['status'] == 'failed' and 'private' not in str(state)
    assert client.get(DETAIL).json()['transcript']['plain_text']
    monkeypatch.setattr(archive, 'download_audio', audio)
    client.post(URL)
    assert finished(client)['status'] == 'saved'


def test_video_from_existing_summary_keeps_analysis_and_no_repeat_download(client, monkeypatch):
    import shutil
    import subprocess

    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('uses ffmpeg and ffprobe for a real local MP4 container')
    calls = []

    def resolve(url, *args, **kwargs):
        return ContentItem('demo', ContentInfo(title='示例', external_id='v'), url,
                           media_url='https://example.org/v.mp4', transcript=[SubtitleLine(0, 1, '固定字幕')],
                           transcript_source='subtitle')

    def download(command, *args, **kwargs):
        calls.append(command[-1])
        target = next(Path(x).parent for x in command if 'video.%' in x) / 'video.mp4'
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=size=64x64:duration=1',
                        '-c:v', 'mpeg4', str(target)], check=True, timeout=15)

    monkeypatch.setattr(app, 'resolve_content', resolve)
    monkeypatch.setattr(archive, 'run_command', download)
    req = {'url': 'https://example.org/v', 'use_llm': False}
    assert client.post('/api/analyze', json=req).is_success
    path = '/api/media-archive/demo:v'
    original = client.get('/api/analyses/demo:v/detail').json()
    assert original['media_archive']['status'] == 'idle'
    assert client.post('/api/agent/analyze', json={**req, 'allow_archive': True}).json()['reused']
    assert calls == []
    assert client.post(path).is_success
    for _ in range(200):
        if client.get(path).json()['status'] != 'pending':
            break
        time.sleep(0.02)
    assert client.post(path).json()['status'] == 'saved'
    assert calls == ['https://example.org/v.mp4']
    result = client.get('/api/analyses/demo:v/detail').json()
    assert result['transcript'] == original['transcript'] and result['summary'] == original['summary']
    assert client.get(result['archive']['files'][0]['path']).is_success


def test_dont_remove_unowned_media(client):
    shared = app.ARCHIVE_DIR / 'legacy'
    shared.mkdir(parents=True)
    (shared / 'audio.wav').write_bytes(b'keep')
    library.update_archive('podcast:1', {'files': [{'type': 'audio', 'path': '/static/archives/legacy/audio.wav'}]}, app.DB_PATH)
    assert not client.get(URL).json()['can_remove']
    assert client.delete(URL).status_code == 409
    assert (shared / 'audio.wav').read_bytes() == b'keep'


def test_restart_does_not_invalidate_old_generations(client):
    from web import media_archive
    for token, expected in [('old-token', 'idle'), ('media:interrupted', 'failed')]:
        with library._connect(app.DB_PATH) as conn:
            conn.execute('UPDATE analyses SET archive_generation=?', (token,))
        media_archive.recover(app.DB_PATH)
        assert client.get(URL).json()['status'] == expected


@pytest.mark.parametrize('payload', [b'', b'<html>not an audio file</html>'])
def test_empty_media_is_not_published(client, monkeypatch, payload):
    def bad_file(url, folder):
        path = Path(folder) / 'audio.wav'
        path.write_bytes(payload)
        return path
    monkeypatch.setattr(archive, 'download_audio', bad_file)
    client.post(URL)
    assert finished(client)['status'] == 'failed'
    assert not client.get(DETAIL).json()['archive']


def test_job_shows_current_media_state_even_on_reuse(client, monkeypatch):
    query = {'url': 'https://example.org/1', 'extract_only': True, 'allow_archive': True}
    job = client.post('/api/agent/analyze', json=query).json()
    path = '/api/agent/jobs/' + job['job_id']
    assert job['reused'] and client.get(path).json()['media_status'] == 'idle'
    monkeypatch.setattr(archive, 'download_audio', audio)
    client.post(URL)
    assert finished(client)['status'] == 'saved'
    assert client.get(path).json()['media_status'] == 'saved'
    jobs = client.get('/api/agent/jobs').json()['items']
    assert next(j for j in jobs if j['id'] == job['job_id'])['media_status'] == 'saved'


def test_reject_mismatched_source(client, monkeypatch):
    monkeypatch.setattr(app, 'resolve_content', lambda url, *a, **kw: ContentItem(
        'podcast', ContentInfo(title='另一集', external_id='2', content_type='audio'), url))
    monkeypatch.setattr(archive, 'download_audio', audio)
    client.post(URL)
    assert finished(client)['status'] == 'failed'
    assert not list(app.ARCHIVE_DIR.rglob('*.wav'))
