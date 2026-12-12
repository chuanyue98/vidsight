"""User-managed library metadata, independent of re-analysis and generated keywords."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator


def init_organization(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS analysis_organization (
            analysis_id TEXT PRIMARY KEY NOT NULL,
            favorite INTEGER NOT NULL DEFAULT 0 CHECK (favorite IN (0, 1)),
            pinned INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
            folder TEXT NOT NULL DEFAULT '',
            tags_json TEXT NOT NULL DEFAULT '[]'
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_organization_folder ON analysis_organization(folder)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_organization_pinned
        ON analysis_organization(pinned) WHERE pinned = 1
    """)
    # Deletions also come from connections without PRAGMA foreign_keys enabled.
    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS analysis_organization_ad AFTER DELETE ON analyses BEGIN
            DELETE FROM analysis_organization WHERE analysis_id = old.id;
        END
    """)


_MAX_TAGS = 32
_NAME_PATTERN = r"^[^\x00-\x1f\x7f]*$"
Folder = Annotated[str, StringConstraints(strip_whitespace=True, max_length=80, pattern=_NAME_PATTERN)]
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40, pattern=_NAME_PATTERN)]
Tags = Annotated[list[Tag], Field(max_length=_MAX_TAGS)]


class OrganizationPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1, max_length=5000)
    favorite: StrictBool | None = None
    pinned: StrictBool | None = None
    folder: Folder | None = None
    tags: Tags | None = None
    add_tags: Tags | None = None
    remove_tags: Tags | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> OrganizationPatch:
        if not self.model_fields_set - {"ids"} or any(
            getattr(self, name) is None for name in self.model_fields_set
        ):
            raise ValueError("请指定要修改的收藏、置顶、文件夹或标签")
        if self.tags is not None and (self.add_tags is not None or self.remove_tags is not None):
            raise ValueError("替换标签不能与添加或移除标签同时使用")
        if set(self.add_tags or []).intersection(self.remove_tags or []):
            raise ValueError("不能同时添加和移除同一个标签")
        return self


def list_organization(db_path: Path) -> dict[str, list[str]]:
    from web.library import _connect

    with _connect(db_path) as conn:
        folders = conn.execute("""
            SELECT DISTINCT folder FROM analysis_organization WHERE folder <> '' ORDER BY folder
        """).fetchall()
        tags = conn.execute("""
            SELECT DISTINCT value FROM analysis_organization, json_each(tags_json) ORDER BY value
        """).fetchall()
    return {"folders": [row[0] for row in folders], "tags": [row[0] for row in tags]}


def update_organization(db_path: Path, patch: OrganizationPatch) -> dict[str, int]:
    from web.library import _connect

    ids = list(dict.fromkeys(patch.ids))
    removed = set(patch.remove_tags or [])
    with _connect(db_path) as conn:
        # Lock before reading: concurrent edits to unrelated fields must not overwrite each other.
        conn.execute("BEGIN IMMEDIATE")
        for analysis_id in ids:
            row = conn.execute("""
                SELECT o.favorite, o.pinned, o.folder, o.tags_json
                FROM analyses a LEFT JOIN analysis_organization o ON o.analysis_id = a.id
                WHERE a.id = ?
            """, (analysis_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "部分记录已不存在，请刷新后重新选择")
            favorite, pinned, folder, tags_json = row
            tags = patch.tags if patch.tags is not None else json.loads(tags_json or "[]")
            tags = list(dict.fromkeys(t for t in [*tags, *(patch.add_tags or [])] if t not in removed))
            if len(tags) > _MAX_TAGS:
                raise HTTPException(422, f"每条记录最多可添加 {_MAX_TAGS} 个标签")
            conn.execute("""
                INSERT INTO analysis_organization (analysis_id, favorite, pinned, folder, tags_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(analysis_id) DO UPDATE SET
                    favorite=excluded.favorite, pinned=excluded.pinned,
                    folder=excluded.folder, tags_json=excluded.tags_json
            """, (
                analysis_id,
                patch.favorite if patch.favorite is not None else favorite or 0,
                patch.pinned if patch.pinned is not None else pinned or 0,
                patch.folder if patch.folder is not None else folder or "",
                json.dumps(tags, ensure_ascii=False),
            ))
    return {"updated": len(ids)}


def create_router(get_db_path: Callable[[], Path]) -> APIRouter:
    router = APIRouter(prefix="/api/organization")

    @router.get("")
    def options() -> dict[str, list[str]]:
        return list_organization(get_db_path())

    @router.patch("")
    def update(patch: OrganizationPatch) -> dict[str, int]:
        return update_organization(get_db_path(), patch)

    return router
