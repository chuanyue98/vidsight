"""Opt in with python -B -m pytest -q -s -p no:cacheprovider tests/benchmark_library.py.

No external inputs. Times are diagnostics, not machine-dependent pass thresholds.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

import pytest

from web import library, migrations, search


def _seed(path, size):
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("""CREATE TABLE analyses (
            id TEXT PRIMARY KEY, title TEXT, owner TEXT, description TEXT, pic TEXT,
            duration INTEGER, source_url TEXT, embed_url TEXT, source TEXT, plain_text TEXT,
            timestamped_text TEXT, lines_json TEXT, summary TEXT, created_at TIMESTAMP
        )""")
        # Tied timestamps exercise stable rowid ordering. Rare pairs appear both
        # at the end of a field and inside a trigram, with a 1% combined hit rate.
        conn.executemany("""INSERT INTO analyses
            (id, title, owner, source_url, source, plain_text, summary, created_at)
            VALUES (?, ?, ?, ?, 'text', ?, '{"overview":"测试摘要"}',
                    datetime('2025-01-01', '+' || ? || ' seconds'))""", (
            (str(i), f'离线条目 {i}', f'作者{i % 20}',
             f'https://www.bilibili.com/video/{i}' if i % 2 else f'https://youtu.be/{i}',
             f'第{i}期，内容检索和中文测试。' + (
                 'needle 星河' if i % 200 == 0 else 'needle 星河笔记' if i % 100 == 0 else '记录正文'
             ), i // 20)
            for i in range(size)
        ))


@pytest.mark.parametrize('size', [10_000, 100_000])
def test_library_scale(tmp_path, size):
    with TemporaryDirectory(dir=tmp_path) as temp:
        path = Path(temp) / 'synthetic.db'
        _seed(path, size)
        timings = {}
        start = perf_counter()
        library.init_db(path)
        timings['upgrade'] = round((perf_counter() - start) * 1000, 2)
        snapshot, = path.parent.glob('*.pre-*.sqlite3')
        with closing(sqlite3.connect(snapshot)) as old:
            assert old.execute('PRAGMA user_version').fetchone() == (0,)
            assert old.execute('SELECT count(*) FROM analyses').fetchone() == (size,)
            assert 'category' not in {r[1] for r in old.execute('PRAGMA table_info(analyses)')}

        def measure(label, fn):
            elapsed = []
            for _ in range(5):
                start = perf_counter()
                result = fn()
                elapsed.append((perf_counter() - start) * 1000)
            timings[label] = round(median(elapsed), 2)
            return result

        with closing(sqlite3.connect(path)) as observer:
            assert observer.execute('PRAGMA quick_check').fetchone() == ('ok',)
            assert observer.execute('PRAGMA user_version').fetchone() == (migrations.SCHEMA_VERSION,)
            version = observer.execute('PRAGMA data_version').fetchone()
            measure('restart', lambda: library.init_db(path))
            assert observer.execute('PRAGMA data_version').fetchone() == version
            assert list(path.parent.glob('*.pre-*.sqlite3')) == [snapshot]
            fts = bool(observer.execute("SELECT 1 FROM sqlite_master WHERE name='analyses_fts'").fetchone())
            if fts:
                assert observer.execute(
                    "SELECT count(*) FROM analyses_fts WHERE analyses_fts MATCH 'needle'"
                ).fetchone() == (size // 100,)
                assert search.bigram_filter(observer, '星河') is not None

        def page(label, expected, offset=0, **filters):
            result = measure(label, lambda: library.list_analyses(path, offset=offset, limit=24, **filters))
            assert result['total'] == len(expected)
            assert [int(row['id']) for row in result['items']] == list(expected[offset:offset + 24])

        newest = range(size - 1, -1, -1)
        rare = range(size - 100, -1, -100)
        page('first', newest)
        page('deep', newest, offset=size - 24)
        page('oldest', range(size), offset=24, sort_order='oldest')
        page('category', range(size - 1, -1, -2), category='B站视频')
        page('rare_fts', rare, q='needle', offset=24, sort_order='newest')
        page('rare_pair', rare, q='星河', offset=24)
        page('common_pair', newest, q='中文')
        page('past_end', rare, q='needle', offset=len(rare))
        print(json.dumps(dict(sqlite=sqlite3.sqlite_version, rows=size, fts=fts, ms=timings,
                              db_bytes=path.stat().st_size, snapshot_bytes=snapshot.stat().st_size)))
