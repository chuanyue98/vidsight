"""HTTP downloads and batch ZIP creation, independent of the application singleton."""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Callable
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from core.export import EXPORT_FORMATS, render_export
from web.library import AnalysisNotFound
from web.schemas import BatchExportRequest


def _title(value: str | None, fallback: str = "export") -> str:
    return re.sub(r"[^a-zA-Z0-9_一-鿿-]", "_", (value or fallback)[:30]).strip("_") or "export"


def create_export_router(load: Callable[[str], dict]) -> APIRouter:
    router = APIRouter(prefix="/api/analyses", tags=["export"])

    def single(fmt: str):
        def download(id: str):
            data = load(id)
            if not data or (fmt != "markdown" and not data.get("transcript")):
                raise HTTPException(
                    404, "未找到字幕记录" if fmt in ("srt", "vtt") else "未找到记录"
                )
            ext, media_type = EXPORT_FORMATS[fmt]
            filename = quote(f"{_title(data['video'].get('title'))}.{ext}")
            content = render_export(data, fmt).encode("utf-8")
            return StreamingResponse(
                iter([content]),
                media_type=media_type,
                headers={
                    "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
                },
            )

        return download

    for fmt in EXPORT_FORMATS:
        router.add_api_route(
            "/{id:path}/export/" + fmt, single(fmt), methods=["GET"], name=f"export_{fmt}"
        )

    @router.post("/export/batch")
    def export_batch(body: BatchExportRequest):
        if not body.ids:
            raise HTTPException(400, "请选择要导出的记录")
        if len(body.ids) > 200:
            raise HTTPException(400, "最多支持导出 200 条记录")
        if body.format not in EXPORT_FORMATS:
            raise HTTPException(400, f"不支持的格式: {body.format}")
        ext, _ = EXPORT_FORMATS[body.format]
        buffer = io.BytesIO()
        used = set()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for record_id in body.ids:
                try:
                    data = load(record_id)
                except AnalysisNotFound:
                    continue
                except HTTPException as exc:
                    if exc.status_code != 404:
                        raise
                    continue
                if not data:
                    continue
                base = _title((data.get("video") or {}).get("title"), f"record_{record_id}")
                name = f"{base}.{ext}"
                suffix = 2
                while name in used:
                    name = f"{base}_{suffix}.{ext}"
                    suffix += 1
                used.add(name)
                archive.writestr(name, render_export(data, body.format))
        buffer.seek(0)
        return StreamingResponse(
            buffer,
            media_type="application/zip",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''vidsight_batch_export.zip",
            },
        )

    return router
