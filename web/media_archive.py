"""Media-only operations. Never write a transcript, a summary or an analysis job."""
from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import subprocess
import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from core.archive import _AUDIO_ARCHIVE_SUFFIXES, _VIDEO_ARCHIVE_SUFFIXES, safe_archive_id
from core.perception import _resolve_archive_file
from web.media_workers import media_workers
from web.migrations import connect

logger = logging.getLogger(__name__)
# Plain hex generations belong to older releases, not unfinished downloads.
PENDING = 'media:'
FAILED = 'media-failed'
_COLUMNS = 'id, platform, source_url, content_type, archive_generation, archive_json'


def media_kind(row) -> str | None:
    if (row['platform'] == 'local' or (row['platform'] == 'netease' and row['content_type'] != 'audio')
            or not (row['source_url'] or '').startswith(('http://', 'https://'))):
        return None
    return row['content_type'] if row['content_type'] in ('video', 'audio') else None


def _files(archive, kind):
    files = archive.get('files') if isinstance(archive, dict) else None
    return [f for f in files if isinstance(f, dict) and f.get('type') == kind] if isinstance(files, list) else []


def _owned(root: Path, rid: str, kind: str, url: str) -> Path | None:
    # Old directories can have multiple owners. Never derive a deletion target
    # from an arbitrary path in a restored backup, even inside the archive root.
    folder = safe_archive_id(rid)
    suffixes = _AUDIO_ARCHIVE_SUFFIXES if kind == 'audio' else _VIDEO_ARCHIVE_SUFFIXES
    if not isinstance(url, str) or url not in {f'/static/archives/{folder}/{kind}{s}' for s in suffixes}:
        return None
    path = root.resolve() / folder / url.rsplit('/', 1)[1]
    try:
        if path.parent.is_symlink() or path.is_symlink() or path.resolve() != path:
            return None
        if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
            return None
    except (OSError, RuntimeError):
        return None
    return path


def _archive(row):
    try:
        return json.loads(row['archive_json'] or '{}')
    except (ValueError, TypeError):
        return None


def status(row, root: Path) -> dict[str, Any] | None:
    kind = media_kind(row)
    if not kind:
        return None
    generation = row['archive_generation'] or ''
    files = _files(_archive(row), kind)
    url = files[0].get('path') if files else None
    path = _resolve_archive_file(url, root) if isinstance(url, str) else None
    try:
        size = path.stat().st_size if path else 0
    except OSError:
        size = 0
    if generation.startswith(PENDING):
        state = 'pending'
    elif size:
        state = 'saved'
    elif generation == FAILED:
        state = 'failed'
    else:
        state = 'missing' if files else 'idle'
    return {'status': state, 'size_bytes': size, 'kind': kind,
            'can_remove': state == 'saved' and len(files) == 1 and _owned(root, row['id'], kind, url) is not None}


def _row(conn, rid):
    conn.row_factory = sqlite3.Row
    row = conn.execute(f'SELECT {_COLUMNS} FROM analyses WHERE id=?', (rid,)).fetchone()
    if row is None:
        raise HTTPException(404, '未找到该分析记录')
    if not media_kind(row):
        raise HTTPException(409, '该记录不支持从原链接保存音视频')
    return row


def read_state(db, root, rid):
    with connect(db) as conn:
        return status(_row(conn, rid), root)


def annotate_jobs(db, root, jobs):
    ids = {j['record_id'] for j in jobs if j.get('record_id')}
    if not ids or not db.is_file():
        return
    with connect(db) as conn:
        conn.row_factory = sqlite3.Row
        marks = ','.join('?' for _ in ids)
        states = {r['id']: status(r, root) for r in conn.execute(
            f'SELECT {_COLUMNS} FROM analyses WHERE id IN ({marks})', tuple(ids))}
    for job in jobs:
        if state := states.get(job.get('record_id')):
            job['media_status'] = state['status']


def recover(db):
    if not db.is_file():
        return
    with connect(db) as conn:
        conn.execute('UPDATE analyses SET archive_generation=? WHERE archive_generation GLOB ?', (FAILED, PENDING + '*'))


def fail(db, rid, generation):
    # An abandoned response can outlive its temporary database. Do not recreate
    # the database, or mask the worker's original error during finalization.
    if not generation or not generation.startswith(PENDING) or not db.is_file():
        return
    try:
        with connect(db) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='analyses'").fetchone():
                return
            conn.execute('UPDATE analyses SET archive_generation=? WHERE id=? AND archive_generation=?',
                         (FAILED, rid, generation))
    except sqlite3.Error:
        logger.warning('Could not record failed media archive', exc_info=True)


def verify_file(path: Path, kind: str):
    if not path.is_file() or not path.stat().st_size:
        raise ValueError('Missing or empty media')
    # A nonempty file can still be an HTML error response. Probe only a local
    # container, without allowing ffprobe to follow external playlists.
    probe = shutil.which('ffprobe')
    if not probe:
        if kind == 'audio' and path.suffix.lower() == '.wav':
            import wave
            with wave.open(str(path), 'rb') as stream:
                if stream.readframes(1):
                    return
        raise RuntimeError('ffprobe unavailable')
    result = subprocess.run([probe, '-v', 'error', '-protocol_whitelist', 'file',
                             '-select_streams', 'V' if kind == 'video' else 'a',
                             '-show_entries', 'stream=codec_type', '-of', 'json', str(path)],
                            capture_output=True, timeout=20, check=True)
    if not any(s.get('codec_type') == kind for s in json.loads(result.stdout).get('streams', [])):
        raise ValueError('Missing expected media stream')


def verify_result(data, kind, rid, stage, root):
    files = _files(data, kind)
    if not files:
        raise ValueError('No media produced')
    url = files[0].get('path')
    local = _owned(root, rid, kind, url)
    staged = _owned(stage, rid, kind, url)
    if not local or not staged:
        raise ValueError('Unowned media output')
    verify_file(local if local.exists() else staged, kind)


def start(service, rid):
    db, root = service.db_path, service.archive_dir
    generation = PENDING + uuid.uuid4().hex
    with connect(db, immediate=True) as conn:
        row = _row(conn, rid)
        current = status(row, root)
        if current['status'] in ('pending', 'saved'):
            return current
        conn.execute('UPDATE analyses SET archive_generation=? WHERE id=?', (generation, rid))

    def download():
        from web.analysis import build_entry_id
        from web.library import archive_is_current
        try:
            if not archive_is_current(rid, generation, db):
                return
            # Refresh temporary CDN links from the original page. Never send a
            # different episode, part or redirected record to the old record ID.
            item = service.deps.resolve_content(row['source_url'], None, include_ocr=False)
            resolved = build_entry_id(item.platform, item.info, item.source_url or row['source_url'])
            if (item.info.content_type != current['kind'] or item.platform != row['platform'] or
                    rid not in (resolved, item.info.external_id)):
                raise ValueError('Source no longer matches this record')
            service.archive_task(item.source_url, item.platform, rid, None, rid, cleanup_temp=False,
                                 content_type=current['kind'], media_url=item.media_url, generation=generation)
        except Exception as exc:
            logger.warning('Cannot refresh archive source (%s)', type(exc).__name__)
            fail(db, rid, generation)

    try:
        future = media_workers.submit('archive', download)
        future.add_done_callback(lambda f: fail(db, rid, generation) if f.cancelled() else None)
    except Exception:
        fail(db, rid, generation)
        raise HTTPException(503, '暂时无法提交归档，请稍后重试')
    return {**current, 'status': 'pending'}


def remove(db, root, rid):
    # Move aside first so a failed database commit can restore the original.
    moved = None
    try:
        with connect(db, immediate=True) as conn:
            row = _row(conn, rid)
            current = status(row, root)
            if not current['can_remove']:
                raise HTTPException(409, '副本未就绪或无法确认独占归属，未移除文件')
            archive = _archive(row)
            item, = _files(archive, current['kind'])
            target = _owned(root, rid, current['kind'], item['path'])
            if target is None:
                raise HTTPException(409, '无法确认副本归属')
            if conn.execute('SELECT 1 FROM analyses WHERE id<>? AND instr(archive_json, ?) > 0 LIMIT 1',
                            (rid, safe_archive_id(rid))).fetchone():
                raise HTTPException(409, '其他记录也引用了该目录，未移除文件')
            archive['files'].remove(item)
            conn.execute('UPDATE analyses SET archive_json=?, archive_generation=NULL WHERE id=?',
                         (json.dumps(archive, ensure_ascii=False), rid))
            moved = target.rename(target.with_name(f'.remove-{uuid.uuid4().hex}'))
    except Exception:
        if moved and not target.exists():
            moved.rename(target)
        raise
    moved.unlink(missing_ok=True)
    return read_state(db, root, rid)
