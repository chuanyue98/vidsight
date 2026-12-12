"""Portable library backups. Only local SQLite databases are ever opened.

V1 is a stored ZIP with a manifest, JSON lines and optional record-owned media.
The package contains data, never a copy of SQLite's free pages, jobs, credentials,
FTS tables or remote sync state. Previews retain no uploaded files on the server.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import shutil
import sqlite3
import stat
import struct
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import anyio
from fastapi import APIRouter, Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse

from core.archive import _AUDIO_ARCHIVE_SUFFIXES, _VIDEO_ARCHIVE_SUFFIXES, safe_archive_id
from core.net import _ALLOWED_IMAGE_SUFFIXES
from web.migrations import UnsupportedDatabaseVersion, checked_version

_MIB = 1024 * 1024
_MAX_PACKAGE = 1024 * _MIB
_MAX_DATA = 256 * _MIB
_MAX_LINE = 8 * _MIB
_MAX_RECORDS = 100_000
_MAX_MEDIA = 8192
_MAX_MANIFEST = 2 * _MIB
_TOKEN_LIFE = 15 * 60
_FORMAT = "vidsight-library-v1"
_DATA = "records.jsonl"
_MANIFEST = "manifest.json"
_COLUMNS = (
    "id",
    "title",
    "owner",
    "owner_pic",
    "description",
    "pic",
    "duration",
    "source_url",
    "embed_url",
    "source",
    "platform",
    "media_url",
    "images_json",
    "plain_text",
    "timestamped_text",
    "lines_json",
    "summary",
    "archive_json",
    "blocks_json",
    "content_type",
    "external_id",
    "category",
    "created_at",
)
_ORG_COLUMNS = ("favorite", "pinned", "folder", "tags_json")
_JSON_TYPES = {
    "summary": dict,
    "archive_json": dict,
    "blocks_json": list,
    "lines_json": list,
    "images_json": list,
}


def _require(condition: bool, detail: str = "备份格式不正确或文件已损坏") -> None:
    if not condition:
        raise HTTPException(400, detail)


def _limit(condition: bool) -> None:
    if not condition:
        raise HTTPException(
            413,
            "备份超出限制（整包 1 GiB，记录共 256 MiB，单条 8 MiB，最多 10 万条、8192 个归档文件）。请尝试不包含归档。",
        )


def _json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _unique_object(pairs: list) -> dict:
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _embedded_json(value: str) -> Any:
    # Also check the separately serialized JSON fields. Python otherwise accepts
    # non-finite floats and lone surrogates, breaking later API serialization.
    data = json.loads(value, object_pairs_hook=_unique_object)
    _json(data)
    return data


def _validate_record(row: dict) -> tuple[bytes, dict]:
    fields = {}
    _require(isinstance(row, dict) and row.keys() == {*_COLUMNS, "organization", "history"})
    for col in _COLUMNS:
        value = row[col]
        if value is None:
            continue
        if col == "duration":
            _require(type(value) in (int, float) and math.isfinite(value) and abs(value) < 2**63)
            continue
        _require(isinstance(value, str) and "\0" not in value)
        if col in _JSON_TYPES:
            data = _embedded_json(value)
            _require(isinstance(data, _JSON_TYPES[col]), "记录中的 JSON 类型不正确")
            if col in ("archive_json", "blocks_json", "images_json"):
                fields[col] = data
            if col == "archive_json":
                images = data.get("images", [])
                _require(isinstance(images, list) and all(isinstance(x, str) for x in images))
                _require(isinstance(data.get("cover") or "", str))
            elif col == "lines_json":
                _require(all(isinstance(item, dict) for item in data))
            elif col == "images_json":
                _require(all(isinstance(image, str) for image in data))
            elif col == "blocks_json":
                _require(
                    all(
                        isinstance(block, dict) and isinstance(block.get("src", ""), str)
                        for block in data
                    )
                )
    _require(bool(row["id"]) and len(row["id"]) <= 1024)
    history = row["history"]
    _require(isinstance(history, list) and len(history) <= 20)
    for item in history:
        _require(
            isinstance(item, list) and len(item) == 2 and all(isinstance(x, str) for x in item)
        )
        _require(isinstance(_embedded_json(item[0]), dict))
    org = row["organization"]
    if org is not None:
        _require(isinstance(org, dict) and org.keys() == set(_ORG_COLUMNS))
        for key in ("favorite", "pinned"):
            _require(type(org[key]) is int and org[key] in (0, 1))
        _require(isinstance(org["tags_json"], str))
        tags = _embedded_json(org["tags_json"])
        _require(isinstance(tags, list) and len(tags) <= 32)
        for field in [org["folder"], *tags]:
            _require(
                isinstance(field, str)
                and field.strip() == field
                and not re.search(r"[\x00-\x1f\x7f]", field)
            )
        _require(
            len(org["folder"]) <= 80
            and len(set(tags)) == len(tags)
            and all(1 <= len(tag) <= 40 for tag in tags)
        )
    # Reject unpaired surrogates before any inserts or file writes.
    return _json(row), fields


def _media_name(name: str) -> bool:
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,95}", name) or ".." in name:
        return False
    stem, suffix = Path(name).stem, Path(name).suffix.lower()
    return bool(
        (stem == "video" and suffix in _VIDEO_ARCHIVE_SUFFIXES)
        or (stem == "audio" and suffix in _AUDIO_ARCHIVE_SUFFIXES)
        or (re.fullmatch(r"cover|image_[0-9]+", stem) and suffix in _ALLOWED_IMAGE_SUFFIXES)
        or (
            suffix == ".xml"
            and (stem == "video" or stem.endswith(".danmaku"))
            and not re.match(r"(?i)(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])\.", name)
        )
    )


def _regular_path(path: Path, *, directory: bool) -> os.stat_result | None:
    """Do not follow symlinks, Windows junctions or hard-linked files on export."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    _require(
        not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        and (
            stat.S_ISDIR(info.st_mode)
            if directory
            else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        ),
        "归档包含不安全的文件或链接",
    )
    return info


def _records(snapshot: sqlite3.Connection) -> Iterator[dict]:
    snapshot.row_factory = sqlite3.Row
    tables = {r[0] for r in snapshot.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for item in snapshot.execute(f"SELECT {','.join(_COLUMNS)} FROM analyses"):
        row = dict(item)
        row.update(organization=None, history=[])
        if "analysis_organization" in tables:
            org = snapshot.execute(
                "SELECT favorite,pinned,folder,tags_json FROM analysis_organization "
                "WHERE analysis_id=?",
                (row["id"],),
            ).fetchone()
            if org:
                row["organization"] = dict(org)
        if "summary_history" in tables:
            row["history"] = [
                list(r)
                for r in snapshot.execute(
                    "SELECT summary,saved_at FROM summary_history WHERE analysis_id=? "
                    "ORDER BY version_id LIMIT 21",
                    (row["id"],),
                )
            ]
        yield row


_ARCHIVE_PREFIX = "/static/archives/"


def _media_slots(row: dict, archive: dict, images: list, blocks: list) -> Iterator[tuple]:
    # Only these fields store media links. Never search arbitrary text, summaries,
    # image_map keys (the original URLs) or other record metadata for filenames.
    for field in ("pic", "owner_pic", "media_url", "embed_url"):
        yield row, field
    if "cover" in archive:
        yield archive, "cover"
    files = archive.get("files")
    if isinstance(files, list):
        for item in files:
            if isinstance(item, dict) and "path" in item:
                yield item, "path"
    image_map = archive.get("image_map")
    if isinstance(image_map, dict):
        for key in image_map:
            yield image_map, key
    for group in (images, archive.get("images", [])):
        for index in range(len(group)):
            yield group, index
    for block in blocks:
        if block.get("type", "image") == "image" and "src" in block:
            yield block, "src"


def _local_links(row: dict, fields: dict) -> dict[str, list]:
    links = {}
    for obj, key in _media_slots(
        row,
        fields.get("archive_json", {}),
        fields.get("images_json", []),
        fields.get("blocks_json", []),
    ):
        url = obj[key]
        if isinstance(url, str) and url.startswith(_ARCHIVE_PREFIX):
            links.setdefault(url, []).append((obj, key))
    return links


def _legacy_folders(row: dict) -> set[str]:
    # Historical names stripped punctuation. They can collide, so membership
    # alone is never grounds to list a directory or export all its contents.
    ids = [row["id"]]
    external = row["external_id"]
    if external and row["id"].partition(":")[2] == external:
        ids.append(external)
    return {re.sub(r"[^a-zA-Z0-9_-]", "", value) or "unknown" for value in ids}


def _plan_media(row: dict, fields: dict, root: Path, media: dict[str, Path]) -> int:
    """Rewrite only the snapshot row. Count distinct unresolved URLs per record."""
    owner = safe_archive_id(row["id"])
    directory = root / owner
    names = set()
    if _regular_path(directory, directory=True):
        for path in directory.iterdir():
            if not _media_name(path.name):
                continue
            _require(
                _regular_path(path, directory=False) is not None and path.name.lower() not in names
            )
            names.add(path.name.lower())
            _limit(len(media) < _MAX_MEDIA)
            media[f"archives/{owner}/{path.name}"] = path

    links = _local_links(row, fields)
    if not links:
        return 0
    # Reserve even missing current URLs. A legacy file with the same basename
    # must not silently become the content behind a different saved reference.
    owner_prefix = f"{_ARCHIVE_PREFIX}{owner}/"
    names.update(url[len(owner_prefix) :].lower() for url in links if url.startswith(owner_prefix))
    legacy = _legacy_folders(row)
    candidates = {}
    omitted = len(links)
    for url in links:
        folder, _, name = url[len(_ARCHIVE_PREFIX) :].partition("/")
        if folder == owner and f"archives/{owner}/{name}" in media:
            omitted -= 1
            continue
        if (
            folder not in legacy
            or len(folder) > 255
            or re.fullmatch(r"(?i)CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", folder)
            or not _media_name(name)
            or name.lower() in names
        ):
            continue
        # A legacy and a current file, or two legacy paths, can have the same
        # destination. Never silently substitute one for the other.
        candidates.setdefault(name.lower(), []).append((url, root / folder / name))

    changed = False
    for sources in candidates.values():
        if len(sources) != 1:
            continue
        url, path = sources[0]
        if not _regular_path(path.parent, directory=True) or not _regular_path(
            path, directory=False
        ):
            continue
        _limit(len(media) < _MAX_MEDIA)
        media[f"archives/{owner}/{path.name}"] = path
        for obj, key in links[url]:
            obj[key] = f"{_ARCHIVE_PREFIX}{owner}/{path.name}"
        changed = True
        omitted -= 1
    if changed:
        for col, value in fields.items():
            row[col] = _json(value).decode()
    return omitted


def _write_backup(work: Path, database: Path, archives: Path, include: bool) -> int:
    # The online backup includes committed WAL pages. Release the live DB before
    # serializing rows or reading any media; this copy never leaves the temp dir.
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(sqlite3.connect(work / "snapshot.sqlite")) as snapshot:
        with closing(
            sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)
        ) as source:
            page_size = source.execute("PRAGMA page_size").fetchone()[0]
            source.backup(
                snapshot,
                pages=256,
                progress=lambda _, remaining, pages: _limit(pages * page_size <= 4 * _MAX_PACKAGE),
            )
        checked_version(snapshot)
        digests = {}
        media = {}
        records = omitted = 0
        if include:
            _regular_path(archives, directory=True)
        with zipfile.ZipFile(work / "backup.zip", "w", allowZip64=False) as package:
            digest = hashlib.sha256()
            total = 0
            with package.open(_DATA, "w") as output:
                for row in _records(snapshot):
                    records += 1
                    line, fields = _validate_record(row)
                    _limit(len(line) < _MAX_LINE and records <= _MAX_RECORDS)
                    if include:
                        omitted += _plan_media(row, fields, archives, media)
                        line = _json(row)
                    line += b"\n"
                    total += len(line)
                    _limit(len(line) <= _MAX_LINE and total <= _MAX_DATA)
                    output.write(line)
                    digest.update(line)
            digests[_DATA] = digest.hexdigest()
            for key, path in media.items():
                digest = hashlib.sha256()
                _require(
                    _regular_path(archives, directory=True) is not None
                    and _regular_path(path.parent, directory=True) is not None
                )
                expected = _regular_path(path, directory=False)
                if expected is None:
                    raise HTTPException(409, "归档正在变化，请在归档完成后重试")
                with path.open("rb") as src, package.open(key, "w") as dst:
                    before = os.fstat(src.fileno())
                    _require(os.path.samestat(before, expected) and before.st_nlink == 1)
                    _limit(total + before.st_size <= _MAX_PACKAGE)
                    while chunk := src.read(_MIB):
                        total += len(chunk)
                        _limit(total <= _MAX_PACKAGE)
                        digest.update(chunk)
                        dst.write(chunk)
                    after = os.fstat(src.fileno())
                    _require(
                        (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns),
                        "归档正在变化，请在归档完成后重试",
                    )
                digests[key] = digest.hexdigest()
            manifest = _json(
                dict(
                    format=_FORMAT,
                    created_at=created,
                    include_archives=include,
                    records=records,
                    omitted_files=omitted,
                    sha256=digests,
                )
            )
            _limit(len(manifest) <= _MAX_MANIFEST)
            package.writestr(_MANIFEST, manifest)
        _limit((work / "backup.zip").stat().st_size <= _MAX_PACKAGE)
    (work / "snapshot.sqlite").unlink()
    return omitted


def _check_directory(path: Path) -> None:
    # ZipFile eagerly allocates the whole central directory, before infolist().
    # V1 never uses trailing comments, ZIP64, multi-disk or compressed members.
    size = path.stat().st_size
    _require(size >= 42)
    with path.open("rb") as stream:
        stream.seek(-42, os.SEEK_END)
        _require(stream.read(20)[:4] != b"PK\x06\x07")
        magic, disk, start, n, count, length, offset, comment = struct.unpack(
            "<4s4H2LH", stream.read()
        )
    _require(
        magic == b"PK\x05\x06"
        and not (disk or start or comment)
        and n == count
        and offset + length + 22 == size
    )
    _limit(count <= _MAX_MEDIA + 2 and length <= 2 * _MIB)


def _read_rows(package: zipfile.ZipFile) -> Iterator[dict]:
    with package.open(_DATA) as src:
        while line := src.readline(_MAX_LINE + 1):
            _limit(len(line) <= _MAX_LINE)
            yield json.loads(line.decode(), object_pairs_hook=_unique_object)


def _inspect(package: zipfile.ZipFile) -> tuple[dict, set[str], list[str]]:
    members = package.infolist()
    _limit(len(members) <= _MAX_MEDIA + 2 and sum(m.file_size for m in members) <= _MAX_PACKAGE)
    names = {m.filename.lower() for m in members}
    _require(len(names) == len(members) and {_DATA, _MANIFEST} <= names)
    for m in members:
        _require(
            m.filename == m.orig_filename
            and not m.is_dir()
            and not m.flag_bits
            and m.compress_type == zipfile.ZIP_STORED
            and m.file_size == m.compress_size
            and not (
                m.external_attr
                & (stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT)
            )
            and stat.S_IFMT(m.external_attr >> 16) in (0, stat.S_IFREG),
            "不支持的 ZIP 条目或压缩方式",
        )
    _limit(
        package.getinfo(_MANIFEST).file_size <= _MAX_MANIFEST
        and package.getinfo(_DATA).file_size <= _MAX_DATA
    )
    manifest = json.loads(package.read(_MANIFEST).decode(), object_pairs_hook=_unique_object)
    _require(
        isinstance(manifest, dict) and manifest.get("format") == _FORMAT,
        "请选择本应用生成的 v1 备份",
    )
    _require(
        isinstance(manifest.get("created_at"), str)
        and type(manifest.get("records")) is int
        and type(manifest.get("include_archives")) is bool
        and isinstance(manifest.get("sha256"), dict)
    )
    datetime.fromisoformat(manifest["created_at"])
    _require(set(manifest["sha256"]) == set(package.namelist()) - {_MANIFEST})
    owners = set()
    # Recompute for older v1 packages, which could omit referenced media
    # without recording a warning in the manifest.
    omitted = 0
    for row in _read_rows(package):
        _limit(len(owners) < _MAX_RECORDS)
        _, fields = _validate_record(row)
        folder = safe_archive_id(row["id"])
        if manifest["include_archives"]:
            omitted += sum(
                not url.startswith(f"{_ARCHIVE_PREFIX}{folder}/")
                or url.removeprefix("/static/") not in manifest["sha256"]
                for url in _local_links(row, fields)
            )
        _require(folder not in owners, "备份含有重复记录")
        owners.add(folder)
    manifest["omitted_files"] = omitted
    _require(len(owners) == manifest["records"])
    files = []
    for key, expected in manifest["sha256"].items():
        if key != _DATA:
            parts = key.split("/")
            _require(
                manifest["include_archives"]
                and len(parts) == 3
                and parts[0] == "archives"
                and parts[1] in owners
                and _media_name(parts[2]),
                "归档路径无效或不属于备份记录",
            )
            files.append(key)
        digest = hashlib.sha256()
        with package.open(key) as src:
            while chunk := src.read(_MIB):
                digest.update(chunk)
        _require(digest.hexdigest() == expected, "备份校验失败，请重新选择原始文件")
    return manifest, owners, files


def _insert(conn: sqlite3.Connection, row: dict) -> None:
    conn.execute(
        f"INSERT INTO analyses ({','.join(_COLUMNS)}) VALUES ({','.join('?' for _ in _COLUMNS)})",
        tuple(row[col] for col in _COLUMNS),
    )
    org = row["organization"]
    if org is not None:
        conn.execute(
            "INSERT INTO analysis_organization (analysis_id,favorite,pinned,folder,tags_json) "
            "VALUES (?,?,?,?,?)",
            (row["id"], *(org[col] for col in _ORG_COLUMNS)),
        )
    if row["history"]:
        conn.executemany(
            "INSERT INTO summary_history (analysis_id,summary,saved_at) VALUES (?,?,?)",
            [(row["id"], *version) for version in row["history"]],
        )


def _undo(path: Path, created: os.stat_result) -> None:
    # Do not remove another writer's replacement or recursively delete its files.
    with suppress(OSError):
        if os.path.samestat(path.lstat(), created):
            if stat.S_ISDIR(created.st_mode):
                path.rmdir()
            else:
                path.unlink()


def _merge(
    path: Path, database: Path, archives: Path, secret: bytes, checksum: str, token: str | None
) -> dict:
    _check_directory(path)
    with zipfile.ZipFile(path) as package, ExitStack() as rollback:
        manifest, owners, files = _inspect(package)
        mode = "rw" if token is not None else "ro"
        with (
            closing(
                sqlite3.connect(database.absolute().as_uri() + "?mode=" + mode, uri=True)
            ) as conn,
            conn,
        ):
            conn.execute("BEGIN IMMEDIATE" if token is not None else "BEGIN")
            checked_version(conn)
            existing = owners.intersection(
                safe_archive_id(r[0]) for r in conn.execute("SELECT id FROM analyses")
            )
            pending = owners - existing
            media = []
            if files:
                _regular_path(archives, directory=True)
                for key in files:
                    _, folder, name = key.split("/")
                    if folder not in pending:
                        continue
                    directory = archives / folder
                    if _regular_path(directory, directory=True) and os.path.lexists(
                        directory / name
                    ):
                        continue
                    media.append((key, directory / name))
            result = dict(
                created_at=manifest["created_at"],
                include_archives=manifest["include_archives"],
                records=len(owners),
                added=len(pending),
                skipped=len(existing),
                files=len(media),
                skipped_files=len(files) - len(media),
                omitted_files=manifest["omitted_files"],
            )
            # Bind confirmation to both exact bytes and the *identities* that would
            # be added. Releasing a conflict after preview must not silently add it.
            now = int(time.time())
            issued = now
            if token is not None:
                _require(
                    bool(re.fullmatch(r"\d{1,12}\.[0-9a-f]{64}", token, re.ASCII)), "请先预览备份"
                )
                issued = int(token.split(".")[0])
            plan = _json([issued, checksum, sorted(pending), [key for key, _ in media]])
            expected = f"{issued}." + hmac.new(secret, plan, hashlib.sha256).hexdigest()
            if token is None:
                return {**result, "token": expected}
            if not 0 <= now - issued <= _TOKEN_LIFE or not hmac.compare_digest(token, expected):
                raise HTTPException(409, "备份或本地冲突已变化，或预览已过期。请重新预览。")
            for row in _read_rows(package):
                if safe_archive_id(row["id"]) in pending:
                    _insert(conn, row)
            for key, dest in media:
                if not _regular_path(archives, directory=True):
                    archives.mkdir(parents=True)
                    rollback.callback(_undo, archives, archives.lstat())
                if not _regular_path(dest.parent, directory=True):
                    dest.parent.mkdir()
                    rollback.callback(_undo, dest.parent, dest.parent.lstat())
                with package.open(key) as src, dest.open("xb") as dst:
                    rollback.callback(_undo, dest, os.fstat(dst.fileno()))
                    shutil.copyfileobj(src, dst, length=_MIB)
        # SQLite committed; until this point even a commit failure removes only
        # files created by this attempt. Neither REPLACE nor extractall is used.
        rollback.pop_all()
        return result


@contextmanager
def _errors():
    try:
        yield
    except (
        ValueError,
        KeyError,
        TypeError,
        OverflowError,
        RecursionError,
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        NotImplementedError,
        EOFError,
        struct.error,
    ) as exc:
        raise HTTPException(400, "备份格式不正确或文件已损坏") from exc
    except UnsupportedDatabaseVersion as exc:
        raise HTTPException(409, str(exc)) from exc
    except (sqlite3.Error, OSError) as exc:
        raise HTTPException(
            409, "无法读写本地内容库或归档，请检查权限、空间和数据库版本后重试"
        ) from exc


class _Download(FileResponse):
    def __init__(self, work: tempfile.TemporaryDirectory):
        self.work = work
        super().__init__(
            Path(work.name) / "backup.zip",
            media_type="application/zip",
            filename=f"vidsight-{datetime.now():%Y%m%d-%H%M%S}.zip",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.work.cleanup()


def create_backup_router(
    database: Callable[[], Path], archive_dir: Callable[[], Path]
) -> APIRouter:
    router = APIRouter(prefix="/api/backup", tags=["backup"])
    secret = secrets.token_bytes(32)

    @router.get("/download")
    def download(include_archives: bool = False):
        with _errors():
            work = tempfile.TemporaryDirectory(prefix="vidsight-export-")
            try:
                omitted = _write_backup(
                    Path(work.name), database(), archive_dir(), include_archives
                )
                response = _Download(work)
                response.headers["X-Backup-Omitted-Files"] = str(omitted)
                return response
            except BaseException:
                work.cleanup()
                raise

    async def upload(request: Request, token: str | None = None) -> dict:
        with _errors(), tempfile.TemporaryDirectory(prefix="vidsight-import-") as work:
            path = Path(work) / "upload.zip"
            _limit(int(request.headers.get("content-length", 0)) <= _MAX_PACKAGE)
            size = 0
            digest = hashlib.sha256()
            async with await anyio.open_file(path, "xb") as output:
                async for chunk in request.stream():
                    size += len(chunk)
                    _limit(size <= _MAX_PACKAGE)
                    digest.update(chunk)
                    await output.write(chunk)
            return await run_in_threadpool(
                _merge, path, database(), archive_dir(), secret, digest.hexdigest(), token
            )

    @router.post("/preview")
    async def preview(request: Request):
        return await upload(request)

    @router.post("/restore")
    async def restore(request: Request, confirm: bool = False, x_backup_token: str = Header("")):
        _require(confirm and bool(x_backup_token), "请先预览并确认合并")
        return await upload(request, x_backup_token)

    return router
