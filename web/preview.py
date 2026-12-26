"""One-off link or file analysis. Only the open browser holds the result until save."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from collections.abc import Callable
from contextlib import aclosing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError, field_validator

from web import library
from web.agent import UploadTooLargeError, max_upload_bytes, stream_upload_to_tempfile
from web.analysis import AnalysisService, sse_message
from web.media_workers import cleanup_upload
from web.schemas import AnalyzeRequest
from web.summary_runtime import private_summary


class Link(BaseModel):
    url: str = Field(min_length=1, max_length=8192)

    @field_validator('url')
    @classmethod
    def validate_link(cls, value: str) -> str:
        # Syntax only: adding a bookmark must not contact even a DNS resolver.
        url = value.strip()
        parts = urlsplit(url)
        if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None
                or '\\' in url or any(c.isspace() or ord(c) < 32 for c in url)):
            raise ValueError('请使用不含账号密码的 HTTP 或 HTTPS 链接')
        _ = parts.port  # reject malformed ports
        return url


class Snapshot(BaseModel):
    snapshot: str
    signature: str = Field(pattern=r'^[a-f0-9]{64}$')


def create_preview_router(service_factory: Callable[[], AnalysisService], database: Callable[[], Path]):
    router = APIRouter(prefix='/api')
    # Do not retain previews or trust arbitrary library rows sent back by a client.
    # A restart invalidates open snapshots; the deployment is a single local process.
    key = secrets.token_bytes(32)

    def sign(text: str) -> str:
        return hmac.new(key, text.encode('utf-8'), hashlib.sha256).hexdigest()

    @router.post('/bookmarks')
    def bookmark(link: Link):
        return library.save_bookmark(link.url, database())

    def response(config: AnalyzeRequest, request: Request, file: UploadFile | None = None):
        async def stream():
            # Even a cached media lookup must not see a personal library file.
            with TemporaryDirectory(prefix='vidsight-preview-') as folder:
                root = Path(folder)
                service = AnalysisService(db_path=root / 'library.db', archive_dir=root / 'archives',
                                          dependencies=service_factory().deps)
                upload = None
                token = private_summary.set(True)
                try:
                    if file is None:
                        events = service.analyze_url(config, request=request, preview=True)
                    else:
                        try:
                            upload, digest = await stream_upload_to_tempfile(file, max_upload_bytes(), Path(config.url).suffix)
                        except UploadTooLargeError as exc:
                            yield sse_message({'error': str(exc)})
                            return
                        if not upload.stat().st_size:
                            yield sse_message({'error': '上传文件不能为空'})
                            return
                        events = service.analyze_local_file(file_path=upload, filename=config.url,
                            config=config, digest=digest, background_tasks=None, request=request, preview=True)
                    async with aclosing(events):
                        async for event in events:
                            if event.get('done'):
                                text = json.dumps({'url': config.url, 'payload': event['payload']},
                                                  ensure_ascii=False, separators=(',', ':'))
                                event = {'done': True, 'preview': {'snapshot': text, 'signature': sign(text)}}
                            yield sse_message(event)
                finally:
                    private_summary.reset(token)
                    if upload is not None:
                        cleanup_upload(upload)
                    if file is not None:
                        await file.close()
        return StreamingResponse(stream(), media_type='text/event-stream', headers={'Cache-Control': 'no-store'})

    @router.post('/preview')
    async def preview(config: AnalyzeRequest, request: Request):
        return response(config, request)

    @router.post('/preview/local')
    async def local(request: Request, file: UploadFile = File(...), config: str = Form('{}')):
        if file.size is not None and file.size > max_upload_bytes():
            raise HTTPException(413, '上传文件超过大小限制')
        try:
            values = json.loads(config)
            if not isinstance(values, dict):
                raise ValueError
            values['url'] = Path(file.filename or 'local_file').name
            options = AnalyzeRequest.model_validate(values)
        except (ValueError, ValidationError):
            raise HTTPException(422, '速览配置无效，请检查模型设置')
        return response(options, request, file)

    @router.post('/preview/save')
    def save(result: Snapshot):
        if not hmac.compare_digest(sign(result.snapshot), result.signature):
            raise HTTPException(400, '速览结果已失效或发生变化，请重新速览')
        snapshot = json.loads(result.snapshot)
        payload = snapshot['payload']
        inserted = library.save_analysis(payload, database(), insert_only=True, original_url=snapshot['url'])
        return {'record_id': payload['video']['id'], 'reused': not inserted}

    return router
