"""One input, one JSON result. No web server discovery, interactive prompts or HTTP retries."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from core.runtime import RuntimeConfig, database_path, load_project_env


class Failure(Exception):
    def __init__(self, code: str, message: str, status: int = 1):
        super().__init__(message)
        self.code = code
        self.status = status


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse may echo arbitrary input, including a secret passed as the wrong option.
        raise Failure("invalid_arguments", "参数不正确，请运行 vidsight agent --help 查看用法。", 2)


class BulletCount(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        namespace.bullets = values
        namespace.bullets_explicit = True


def build_parser() -> argparse.ArgumentParser:
    from cli.guide import command_parser, db_path_arg

    p = command_parser("agent", Parser)
    p.allow_abbrev = False
    p.usage = "%(prog)s (INPUT | --transcript-file PATH) [options]"
    source = p.add_argument_group("输入（二选一）").add_mutually_exclusive_group(required=True)
    source.add_argument("source", metavar="INPUT", nargs="?", help="链接、分享文本、本地文件或 -")
    source.add_argument(
        "--transcript-file", type=Path, metavar="PATH", help="按 UTF-8 文本或字幕读取文件"
    )
    output = p.add_argument_group("返回内容与保存位置")
    output.add_argument(
        "--include-transcript", action="store_true", help="额外返回原文或带时间的转写文本"
    )
    storage = output.add_mutually_exclusive_group()
    storage.add_argument(
        "--no-save", action="store_true", help="使用一次性内容库，跳过已有记录，与 --db-path 互斥"
    )
    storage.add_argument(
        "--db-path",
        type=db_path_arg,
        metavar="PATH",
        help="独立数据库路径，不能为空，相对路径从当前目录算起",
    )
    output.add_argument("--force", action="store_true", help="重新分析，跳过已有结果")
    summary = p.add_argument_group("摘要")
    mode = summary.add_mutually_exclusive_group()
    mode.add_argument(
        "--no-llm", action="store_true", help="不调用摘要模型，复用已有摘要或本地抽取"
    )
    mode.add_argument(
        "--require-llm", action="store_true", help="必须获得模型摘要，缺少密钥时返回错误"
    )
    summary.add_argument("--prompt", metavar="TEXT", help="指定要求并重新生成摘要")
    summary.add_argument("--model", metavar="NAME", help="指定摘要模型")
    summary.add_argument("--api-base", metavar="URL", help="摘要 API 地址，密钥通过环境变量提供")
    summary.add_argument(
        "--bullets",
        type=int,
        action=BulletCount,
        default=6,
        metavar="N",
        help="摘要要点数量，1 到 50，默认 6。显式指定时只复用匹配的结果",
    )
    asr = p.add_argument_group("语音转写（与摘要模型独立）")
    asr.add_argument("--no-asr", action="store_true", help="关闭语音转写")
    asr.add_argument("--asr-model", default="base", metavar="NAME", help="转写模型，默认 base")
    asr.add_argument(
        "--asr-language", default="Chinese", metavar="LANG", help="转写语言，默认 Chinese"
    )
    asr.add_argument(
        "--asr-backend",
        choices=("faster-whisper", "funasr", "cloud"),
        help="默认读取 VIDSIGHT_ASR，未配置时使用 faster-whisper。cloud 会向云端发送音频。",
    )
    return p


def _input(args) -> tuple[str, Path | None, bool]:
    from core.textproc import normalize_url

    if args.transcript_file is not None:
        path = args.transcript_file.expanduser()
        transcript = True
    else:
        raw = args.source
        if raw == "-":
            if sys.stdin.isatty():
                raise Failure("invalid_input", "请通过管道提供链接。", 2)
            stream = getattr(sys.stdin, "buffer", sys.stdin)
            raw = stream.read(65537)
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8-sig", errors="replace")
            if len(raw) > 65536:
                raise Failure("invalid_input", "分享文本过长，请直接传入链接。", 2)
        url = normalize_url(raw)
        if url.startswith(("http://", "https://")):
            return url, None, False
        if args.source == "-" or not raw.strip() or "://" in raw:
            raise Failure("invalid_input", "请提供一条公开 HTTP(S) 链接或本地文件。", 2)
        path = Path(raw).expanduser()
        transcript = path.suffix.lower() in {".srt", ".vtt", ".txt"}
    if not path.is_file():
        raise Failure("file_not_found", "找不到本地文件，请检查路径。", 2)
    return path.name, path, transcript


def _request(args, target):
    from cli.client import resolve_cli_api_key
    from web.schemas import DEFAULT_API_BASE, DEFAULT_MODEL, AnalyzeRequest

    base = args.api_base or DEFAULT_API_BASE
    if not 1 <= args.bullets <= 50:
        raise Failure("invalid_arguments", "要点数量应为 1 到 50。", 2)
    if args.no_llm and (args.model or args.prompt):
        raise Failure("invalid_arguments", "--model 和 --prompt 不能与 --no-llm 同用。", 2)
    config = AnalyzeRequest(
        url=target,
        api_base=base,
        model=args.model or DEFAULT_MODEL,
        use_llm=not args.no_llm,
        api_key="" if args.no_llm else resolve_cli_api_key("", base),
        key_point_count=args.bullets,
        custom_prompt=args.prompt or "",
        allow_asr=not args.no_asr,
        asr_model=args.asr_model,
        asr_language=args.asr_language,
        asr_backend=args.asr_backend or os.getenv("VIDSIGHT_ASR") or "faster-whisper",
        force=bool(args.force or args.prompt),
    )
    if (args.require_llm or args.model or args.prompt) and not config.effective_api_key().strip():
        raise Failure("llm_unavailable", "请配置匹配的模型密钥，或使用 --no-llm 获取本地摘要。", 2)
    return config


def _event_failure(event: dict) -> Failure:
    from core.platform_errors import PlatformError

    code = event.get("error_code") or "analysis_failed"
    try:
        return Failure(code, PlatformError(code).hint)
    except KeyError:
        pass
    hints = {
        "asr_disabled": "没有可用字幕，请允许语音转写或提供字幕文件。",
        "media_failed": "无法处理媒体，请检查音视频格式和模型的媒体支持。",
        "asr_failed": "转写失败，请检查转写模型和音视频格式。",
        "summary_failed": "摘要生成失败，请检查模型配置和服务状态。",
        "storage_error": "写入内容库失败，请检查数据库权限与磁盘空间。",
    }
    if code in hints:
        return Failure(code, hints[code])
    return Failure("analysis_failed", "分析失败，请检查输入、转写模型和摘要服务。")


async def _analyze(service, path, transcript, config, args):
    from fastapi import BackgroundTasks

    from core.textproc import load_transcript_file
    from platforms.base import ContentInfo
    from web import library

    if path:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        entry_id = ("transcript_" if transcript else "local_") + digest.hexdigest()

    def compatible(record):
        from web.summary_schema import is_valid_summary

        summary = record.get("summary") or {}
        if not is_valid_summary(summary) or not summary.get("overview"):
            return False
        if args.require_llm and summary.get("mode") != "llm":
            return False
        if args.model and summary.get("llm_model") != args.model:
            return False
        if getattr(args, "bullets_explicit", False):
            count = summary.get("key_point_count", len(summary.get("key_points") or []))
            return count == args.bullets
        return True

    if path and not config.force:
        existing = library.find_reusable_local_analysis(entry_id, service.db_path)
        if existing:
            record = library.load_analysis_detail(
                existing["id"], service.db_path, service.archive_dir
            )
            if compatible(record):
                return record, True
        # Do not let the legacy local-file cache override the stricter check above.
        config.force = True
    if transcript:
        lines = load_transcript_file(str(path))
        payload = await service.summarize_and_save(
            info=ContentInfo(
                title=path.stem,
                owner="Local",
                content_type="article" if path.suffix.lower() == ".txt" else "video",
            ),
            lines=lines,
            source="text",
            config=config,
            video_extra={
                "id": entry_id,
                "platform": "local",
                "source_url": path.name,
                "embed_url": "",
            },
            transcript_extra={},
        )
        return payload, False
    tasks = BackgroundTasks()
    events = (
        service.analyze_local_file(
            file_path=path, filename=path.name, config=config, digest=digest, background_tasks=tasks
        )
        if path
        else service.analyze_url(config, tasks, reuse_check=compatible)
    )
    result = None
    reused = False
    async for event in events:
        if event.get("reused"):
            reused = True
        if event.get("error"):
            raise _event_failure(event)
        if event.get("done"):
            result = event["payload"]
    if result is None:
        raise Failure("analysis_failed", "未收到完整分析结果。")
    await tasks()
    return result, reused


def _run(args) -> dict[str, Any]:
    from web import library
    from web.services import create_analysis_service
    from web.summary_schema import LOCAL_OVERVIEW_NOTICE, normalize_summary

    target, path, transcript = _input(args)
    config = _request(args, target)
    runtime = RuntimeConfig.current()
    with ExitStack() as stack:
        if args.no_save:
            root = Path(stack.enter_context(TemporaryDirectory(prefix="vidsight-once-")))
            db, archives = root / "library.db", root / "archives"
        elif args.db_path is not None:
            db = database_path(args.db_path)
            archives = db.with_name(db.name + ".archives")
        else:
            db, archives = runtime.database, runtime.archives
        library.init_db(db)
        service = create_analysis_service(db, archives, bullet_count=args.bullets)
        payload, reused = asyncio.run(_analyze(service, path, transcript, config, args))
        video = payload["video"]
        summary = normalize_summary(payload["summary"], strict=True)
        result = {
            "ok": True,
            "saved": not args.no_save,
            "reused": reused,
            "record_id": None if args.no_save else video["id"],
            "title": video.get("title"),
            "platform": video.get("platform"),
            "source": video.get("source"),
            "duration": video.get("duration"),
            "summary": {
                key: summary[key]
                for key in (
                    "mode",
                    "llm_model",
                    "overview",
                    "key_points",
                    "chapter_outline",
                    "keywords",
                    "action_items",
                )
                if key in summary
            },
        }
        result["summary"]["truncated_input"] = summary.get("truncated_input")
        if summary.get("overview") == LOCAL_OVERVIEW_NOTICE and summary.get("key_points"):
            # The UI stores a configuration notice in overview for local summaries.
            # A CLI consumer needs the first extracted statements instead.
            result["summary"]["overview"] = " ".join(summary["key_points"][:2])
        if args.include_transcript:
            text = payload.get("transcript") or {}
            result["transcript"] = text.get("timestamped_text") or text.get("plain_text") or ""
        return result


def _json_line(result: dict[str, Any]) -> str:
    return json.dumps({"version": 1, **result}, ensure_ascii=False, allow_nan=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    from pydantic import ValidationError

    from core.models import VideoSummaryError
    from web.migrations import UnsupportedDatabaseVersion

    try:
        args = build_parser().parse_args(argv)
        # Libraries and model loaders sometimes print progress. Keep stdout machine readable.
        with redirect_stdout(sys.stderr):
            load_project_env(cli=True, agent=True)
            line = _json_line(_run(args))
        status = 0
    except (Exception, KeyboardInterrupt) as exc:
        if isinstance(exc, Failure):
            failure = exc
        elif isinstance(exc, KeyboardInterrupt):
            failure = Failure("interrupted", "操作已中断。", 130)
        elif isinstance(exc, ValidationError):
            failure = Failure("invalid_arguments", "模型或服务地址配置无效。", 2)
        elif isinstance(exc, UnsupportedDatabaseVersion):
            failure = Failure("incompatible_database", "内容库版本不兼容，请升级程序后再打开。")
        elif isinstance(exc, (sqlite3.Error, OSError)):
            failure = Failure("storage_error", "无法读写文件或内容库，请检查路径与权限。")
        elif isinstance(exc, VideoSummaryError):
            failure = Failure("summary_failed", "无法生成有效摘要，请检查文本内容和模型配置。")
        else:
            failure = Failure("analysis_failed", "分析失败，请检查输入和运行环境。")
        status = failure.status
        line = _json_line({"ok": False, "error": {"code": failure.code, "message": str(failure)}})
    if hasattr(sys.stdout, "buffer"):
        sys.stdout.buffer.write(line.encode("utf-8", errors="replace"))
    else:
        sys.stdout.write(line)
    return status
