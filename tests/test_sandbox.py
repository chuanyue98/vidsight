"""Exercise disposable storage with synthetic data, never the running service."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cli.client import is_server_available
from core import models_store
from core.archive import _resolve_archive_base_dir
from web import app, library
from web.sandbox import isolated_data


def test_sandbox_replaces_inherited_settings_and_cleans_on_error(tmp_path, monkeypatch):
    original = tmp_path / 'keep.db'
    original.write_bytes(b'untouched')
    monkeypatch.setenv('VIDSIGHT_DB_PATH', str(original))
    monkeypatch.setenv('VIDSIGHT_SERVER_URL', 'http://127.0.0.1:8527')
    monkeypatch.setenv('VIDSIGHT_COOKIE_FILE', 'private')
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'dummy')
    monkeypatch.setenv('DeepSeek-API_KEY', 'dummy-legacy')
    with pytest.raises(RuntimeError, match='stop'):
        with isolated_data() as root:
            assert Path(os.environ['VIDSIGHT_DB_PATH']) == root / 'library.db'
            assert _resolve_archive_base_dir(None) == root / 'archives'
            assert models_store.models_dir() == root / 'models'
            assert models_store._hf_cache_root() == root / 'huggingface' / 'hub'
            assert Path(os.environ['HF_HUB_CACHE']) == models_store._hf_cache_root()
            assert Path(os.environ['MODELSCOPE_CACHE']).is_relative_to(root)
            assert 'VIDSIGHT_SERVER_URL' not in os.environ
            monkeypatch.setattr('urllib.request.urlopen', lambda *a, **kw: pytest.fail('HTTP probe'))
            assert not is_server_available()
            assert 'VIDSIGHT_COOKIE_FILE' not in os.environ
            assert 'DEEPSEEK_API_KEY' not in os.environ
            assert 'DeepSeek-API_KEY' not in os.environ
            library.init_db(root / 'library.db')
            raise RuntimeError('stop')
    assert not root.exists()
    assert original.read_bytes() == b'untouched'
    assert os.environ['VIDSIGHT_DB_PATH'] == str(original)
    assert os.environ['DEEPSEEK_API_KEY'] == 'dummy'


def test_clear_test_library_cannot_touch_sibling_storage(tmp_path, monkeypatch):
    keep = tmp_path / 'keep'
    keep.mkdir()
    db = keep / 'library.db'
    media = keep / 'archives' / 'example' / 'cover.jpg'
    media.parent.mkdir(parents=True)
    media.write_bytes(b'keep')
    library.init_db(db)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("INSERT INTO analyses (id,title) VALUES ('saved','Keep')")

    assert app.DB_PATH == Path(os.environ['VIDSIGHT_DB_PATH'])
    assert app.ARCHIVE_DIR == _resolve_archive_base_dir(None)
    assert all(p.is_relative_to(tmp_path) and not p.is_relative_to(keep) for p in (
        app.DB_PATH, app.ARCHIVE_DIR, app.LEGACY_ARCHIVE_DIR, models_store.models_dir(),
    ))
    monkeypatch.setattr(app, 'detect_asr_hardware', lambda: {})
    monkeypatch.setattr(app, 'sweep_stale_asr_temp_dirs', lambda: pytest.fail('global cleanup'))
    with TestClient(app.app) as client:
        assert client.get('/api/config').json()['sandbox'] is True
        assert client.get('/api/analyses').json()['total'] == 0
        assert app.job_manager._db_path == app.DB_PATH
        with closing(sqlite3.connect(app.DB_PATH)) as conn, conn:
            conn.execute("INSERT INTO analyses (id,title) VALUES ('test','Temporary')")
        test_media = app.ARCHIVE_DIR / 'example' / 'cover.jpg'
        test_media.parent.mkdir()
        test_media.write_bytes(b'test')
        assert client.get('/static/archives/example/cover.jpg').content == b'test'
        assert client.delete('/api/analyses/all/clear').json()['deleted'] == 1
        assert not test_media.exists()
    assert media.read_bytes() == b'keep'
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute('SELECT id FROM analyses').fetchall() == [('saved',)]
