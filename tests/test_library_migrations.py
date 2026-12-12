"""Migration tests use synthetic databases only, including real WAL and lock handling."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from web import library, migrations


def _legacy(conn):
    conn.execute("""CREATE TABLE analyses (
        id TEXT PRIMARY KEY, title TEXT, owner TEXT, description TEXT, pic TEXT,
        duration INTEGER, source_url TEXT, embed_url TEXT, source TEXT, plain_text TEXT,
        timestamped_text TEXT, lines_json TEXT, summary TEXT, created_at TIMESTAMP
    )""")
    conn.execute("""CREATE TABLE analysis_jobs (
        id TEXT PRIMARY KEY, status TEXT, message TEXT, step INTEGER, video_json TEXT,
        record_id TEXT, error TEXT, created_at REAL, completed_at REAL
    )""")
    conn.execute("INSERT INTO analysis_jobs (id, status, record_id) VALUES ('job', 'done', 'one')")
    conn.execute("""INSERT INTO analyses (id, title, source_url, summary)
                    VALUES ('one', '旧库记录', 'https://www.bilibili.com/video/foo', '{}')""")
    conn.commit()


def _snapshots(db):
    return list(db.parent.glob(f"{db.name}.pre-*.sqlite3"))


def _assert_legacy(path, count=1):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
        assert conn.execute('PRAGMA quick_check').fetchone() == ('ok',)
        assert conn.execute('PRAGMA user_version').fetchone() == (0,)
        assert conn.execute('SELECT count(*) FROM analyses').fetchone() == (count,)
        assert conn.execute('SELECT title FROM analyses WHERE id="one"').fetchone() == ('旧库记录',)
        assert 'category' not in {r[1] for r in conn.execute('PRAGMA table_info(analyses)')}
        assert 'label' not in {r[1] for r in conn.execute('PRAGMA table_info(analysis_jobs)')}
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='summary_history'").fetchone()


def test_new_empty_and_complete_unversioned_db_need_no_snapshot(tmp_path, monkeypatch):
    db = tmp_path / 'new' / 'library.db'
    library.init_db(db)
    empty = tmp_path / 'empty.db'
    empty.touch()
    library.init_db(empty)
    assert not _snapshots(empty)
    with closing(sqlite3.connect(db)) as conn, conn:
        assert conn.execute('PRAGMA user_version').fetchone() == (migrations.SCHEMA_VERSION,)
        assert conn.execute('PRAGMA journal_mode').fetchone() == ('wal',)
        conn.execute('PRAGMA user_version=0')
        conn.execute("INSERT INTO analyses(id, source) VALUES ('older-cli', 'asr')")
        schema = conn.execute('PRAGMA schema_version').fetchone()

    monkeypatch.setattr(library, '_init_fts', lambda *_: pytest.fail('unexpected index setup'))
    library.init_db(db)
    library.init_db(db)
    assert not _snapshots(db)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute('PRAGMA user_version').fetchone() == (migrations.SCHEMA_VERSION,)
        assert conn.execute('PRAGMA schema_version').fetchone() == schema
        assert conn.execute('SELECT category FROM analyses').fetchone() == ('本地视频',)


def test_upgrade_preserves_committed_wal_and_jobs(tmp_path):
    db = tmp_path / '旧库 #1.db'
    with closing(sqlite3.connect(db)) as conn:
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA wal_autocheckpoint=0')
        _legacy(conn)
        assert db.with_name(db.name + '-wal').stat().st_size > 0
        library.init_db(db)
        assert conn.execute('PRAGMA user_version').fetchone() == (migrations.SCHEMA_VERSION,)
        assert conn.execute('PRAGMA quick_check').fetchone() == ('ok',)
    library.init_db(db)
    snapshot, = _snapshots(db)
    _assert_legacy(snapshot)
    job = library.load_job('job', db)
    assert job['record_id'] == 'one' and job['label'] is None and not job['extract_only']
    assert library.list_analyses(db, q='旧库记录', category='B站视频')['total'] == 1


def test_backup_error_aborts_before_any_change(tmp_path, monkeypatch):
    db = tmp_path / 'legacy.db'
    with closing(sqlite3.connect(db)) as conn:
        _legacy(conn)
    before = db.read_bytes()
    connect = sqlite3.connect

    class FailingBackup(sqlite3.Connection):
        def backup(self, target):
            target.execute('CREATE TABLE incomplete (id)')
            raise sqlite3.OperationalError('backup failed')

    monkeypatch.setattr(sqlite3, 'connect', lambda *a, **kw: connect(*a, **kw, factory=FailingBackup))
    with pytest.raises(sqlite3.OperationalError, match='backup failed'):
        library.init_db(db)
    assert db.read_bytes() == before
    assert not _snapshots(db) and not list(tmp_path.glob('*.partial'))


def test_failure_rolls_back_schema_data_and_version_then_retry(tmp_path, monkeypatch):
    db = tmp_path / 'legacy.db'
    with closing(sqlite3.connect(db)) as conn:
        _legacy(conn)

    def fail(conn):
        assert conn.execute('SELECT category FROM analyses').fetchone() == ('B站视频',)
        assert conn.execute('SELECT label FROM analysis_jobs').fetchone() == (None,)
        conn.execute("UPDATE analyses SET title = 'rolled back'")
        raise sqlite3.OperationalError('injected failure')

    with monkeypatch.context() as patch:
        patch.setattr(library, '_init_sync_links', fail)
        with pytest.raises(sqlite3.OperationalError, match='injected failure'):
            library.init_db(db)
    _assert_legacy(db)
    first, = _snapshots(db)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("INSERT INTO analyses(id) VALUES ('two')")
    library.init_db(db)
    library.init_db(db)
    second, = set(_snapshots(db)) - {first}
    _assert_legacy(first)
    _assert_legacy(second, count=2)
    assert library.list_analyses(db)['total'] == 2


def test_future_version_blocks_startup_and_direct_repository_writes(tmp_path):
    db = tmp_path / 'future.db'
    future = migrations.SCHEMA_VERSION + 1
    with closing(sqlite3.connect(db)) as conn:
        _legacy(conn)
        conn.execute(f'PRAGMA user_version={future}')
    before = db.read_bytes()
    with pytest.raises(RuntimeError, match=str(future)):
        library.init_db(db)
    with pytest.raises(RuntimeError, match=str(future)):
        library.update_analysis_pic('one', 'changed', db)
    assert db.read_bytes() == before
    assert not _snapshots(db)


def test_future_version_after_startup_blocks_restore_and_sync_checkpoints():
    from fastapi.testclient import TestClient

    from web import app
    from web.sync.progress import load_progress

    db = app.DB_PATH
    library.init_db(db)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("INSERT INTO analyses(id, summary) VALUES ('one', ?)", ('{"overview":"旧摘要"}',))
        conn.execute("UPDATE analyses SET summary=?", ('{"overview":"现有摘要"}',))
    progress = load_progress('one', 'note', 'dest', 'hash', db)
    progress.checkpoint(1)
    client = TestClient(app.app)
    url = '/api/analyses/one/versions'
    version = client.get(url).json()['items'][0]['id']
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(f'PRAGMA user_version={migrations.SCHEMA_VERSION + 1}')
    assert client.get(url).status_code == 409
    assert client.post(f'{url}/{version}/restore').status_code == 409
    with pytest.raises(migrations.UnsupportedDatabaseVersion):
        progress.checkpoint(2)
    with pytest.raises(migrations.UnsupportedDatabaseVersion):
        load_progress('one', 'note', 'dest', 'hash', db)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute('SELECT written FROM analysis_sync_progress').fetchone() == (1,)
        assert conn.execute('SELECT summary FROM analyses').fetchone() == ('{"overview":"现有摘要"}',)


@pytest.mark.parametrize('legacy', [False, True])
def test_concurrent_startup_serializes_schema_and_snapshot(tmp_path, legacy):
    db = tmp_path / 'parallel.db'
    if legacy:
        with closing(sqlite3.connect(db)) as conn:
            _legacy(conn)
    barrier = Barrier(6)

    def start(_):
        barrier.wait(timeout=10)
        library.init_db(db)

    with ThreadPoolExecutor(max_workers=barrier.parties) as pool:
        list(pool.map(start, range(barrier.parties)))
    assert len(_snapshots(db)) == int(legacy)
    assert library.list_analyses(db)['total'] == int(legacy)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute('PRAGMA user_version').fetchone() == (migrations.SCHEMA_VERSION,)
        assert conn.execute('PRAGMA integrity_check').fetchone() == ('ok',)


def test_missing_fts_trigger_repairs_stale_postings_once(tmp_path):
    db = tmp_path / 'repair.db'
    library.init_db(db)
    with closing(sqlite3.connect(db)) as conn, conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='analyses_fts'").fetchone():
            pytest.skip('SQLite lacks trigram')
        conn.execute('DROP TRIGGER analyses_fts_ai')
        conn.execute("INSERT INTO analyses(id, title) VALUES ('one', 'missed posting')")
    library.init_db(db)
    library.init_db(db)
    assert len(_snapshots(db)) == 1
    assert library.list_analyses(db, q='missed posting')['total'] == 1
