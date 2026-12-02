"""Modern summarize command for Vidsight CLI.

Supports remote video URLs (Bilibili, YouTube, etc.), local audio/video files,
and transcript text files. Invokes real LLMs (DeepSeek/OpenAI), falls back
gracefully to local extractive summarization, and persists analyses to library.db.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import textwrap
from pathlib import Path

import core.asr
import web.library
import web.summarization
from cli.client import (
    delegate_api_call,
    is_explicit_local_path,
    is_server_available,
    resolve_cli_api_key,
)
from core.export import to_markdown
from core.models import VideoSummaryError
from core.textproc import (
    load_transcript_file,
    normalize_url,
    transcript_lines_to_prompt_text,
    transcript_lines_to_text,
    transcript_lines_to_timestamped_text,
)
from platforms.base import ContentInfo
from web.analysis import build_entry_id
from web.schemas import DEFAULT_MODEL, AnalyzeRequest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vidsight summarize",
        description="Summarize video links or local media files with AI and save to library",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent(
            """\
            Examples:
              vidsight summarize 'https://www.bilibili.com/video/BV...'
              vidsight summarize local_meeting.mp3
              vidsight summarize --transcript-file transcript.txt
              vidsight summarize lecture.mp4 -o lecture_summary.md
            """
        ),
    )
    parser.add_argument("url", nargs="?", help="Supported video URL or local media file path")
    parser.add_argument("--transcript-file", help="Summarize an existing transcript text file")
    parser.add_argument("--bullets", type=int, default=6, help="Number of summary bullets")
    parser.add_argument("--output", "-o", help="Write summary to a markdown file")
    parser.add_argument("--no-asr", action="store_true", help="Disable speech recognition when subtitles are missing")
    parser.add_argument("--asr-model", default="base", help="Whisper/ASR model, e.g. tiny/base/small/medium")
    parser.add_argument("--asr-language", default="Chinese", help="Whisper language name, default: Chinese")
    parser.add_argument("--asr-backend", default="", help="ASR backend: faster-whisper, funasr, or cloud")
    parser.add_argument("--asr-api-base", default="", help="Cloud ASR API base URL")
    parser.add_argument("--asr-api-key", default="", help="Cloud ASR API key")
    parser.add_argument("--force", action="store_true", help="Bypass server reuse cache and re-analyze")
    parser.add_argument("--work-dir", help="Directory for downloaded audio and transcript")
    parser.add_argument("--keep-files", action="store_true", help="Keep temporary ASR files")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"LLM model name (default: {DEFAULT_MODEL})")
    parser.add_argument("--api-key", default="", help="LLM API key")
    parser.add_argument("--api-base", default="", help="LLM API base URL")
    parser.add_argument("--format", default="markdown", choices=["markdown", "json"], help="Output format: markdown or json")
    parser.add_argument("--db-path", help="Path to SQLite library database")
    parser.add_argument("--local-only", action="store_true", help="Bypass running server and execute locally")
    parser.add_argument("--no-server", action="store_true", help="Alias for --local-only")
    return parser


def _retained_work_dir() -> Path:
    root = Path("video-summarizer-work")
    root.mkdir(exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix="asr-", dir=root))
    print(f"ASR 中间文件目录: {work_dir}", file=sys.stderr)
    return work_dir


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(args_list)

    if not args.url and not args.transcript_file:
        parser.error("需要提供视频链接、本地文件或 --transcript-file")

    requires_local = any((
        args.local_only, args.no_server, args.db_path, args.transcript_file,
        args.keep_files, args.work_dir,
    ))
    if not requires_local and is_server_available():
        code = delegate_api_call("summarize", args_list)
        if code is not None:
            return code

    try:
        info: ContentInfo
        lines = []
        source = ""
        platform = "local"
        entry_id = ""
        content = None
        used_asr = False

        if args.transcript_file:
            tf_path = Path(args.transcript_file)
            if not tf_path.is_file():
                print(f"错误: 转写文件不存在: {args.transcript_file}", file=sys.stderr)
                return 1
            lines = load_transcript_file(args.transcript_file)
            if not lines:
                print("错误: 转写文件为空或没有可用于总结的文本内容。", file=sys.stderr)
                return 1
            source = args.transcript_file
            title = tf_path.stem
            info = ContentInfo(title=title, author="Local", description="", duration=0)
            entry_id = f"transcript_{hashlib.sha256(tf_path.read_bytes()).hexdigest()}"
        else:
            target = args.url
            tp = Path(target)
            target_is_dir = tp.is_dir()
            target_is_file = tp.is_file()
            target_exists_local = target_is_dir or target_is_file
            normalized_target = target if target_exists_local else normalize_url(target)
            is_url = not target_exists_local and normalized_target.startswith(("http://", "https://"))
            resolve_target = normalized_target if is_url else target
            if target_is_dir:
                print(f"错误: 目标路径是一个目录，不是文件: {target}", file=sys.stderr)
                return 1

            asr_kwargs: dict = {}
            if args.asr_backend:
                asr_kwargs["backend"] = args.asr_backend
            if args.asr_api_base:
                asr_kwargs["api_base"] = args.asr_api_base
            if args.asr_api_key:
                asr_kwargs["api_key"] = args.asr_api_key

            if target_is_file:
                if args.no_asr:
                    print("错误: 本地媒体需要转写，且已指定 --no-asr。可用 --transcript-file 提供现有转写。", file=sys.stderr)
                    return 1
                hasher = hashlib.sha256()
                with open(tp, "rb") as f:
                    while chunk := f.read(65536):
                        hasher.update(chunk)
                file_hash = hasher.hexdigest()
                entry_id = f"local_{file_hash}"
                title = tp.stem
                info = ContentInfo(title=title, author="Local", description="", duration=0)
                source = str(tp)
                platform = "local"
                work_dir_path = Path(args.work_dir) if args.work_dir else None
                if work_dir_path is None and args.keep_files:
                    work_dir_path = _retained_work_dir()
                if work_dir_path is not None:
                    work_dir_path.mkdir(parents=True, exist_ok=True)
                used_asr = True
                lines = core.asr.transcribe_local_file(
                    tp,
                    work_dir=work_dir_path,
                    model=args.asr_model,
                    language=args.asr_language,
                    **asr_kwargs,
                )
            elif not is_url and not tp.exists() and is_explicit_local_path(target):
                print(f"错误: 本地文件不存在 (not found): {target}", file=sys.stderr)
                return 1
            else:
                try:
                    from platforms import resolve_content
                    content = resolve_content(resolve_target)
                except VideoSummaryError as exc:
                    if not is_url:
                        print(f"错误: 目标文件不存在或链接无效: {target}", file=sys.stderr)
                        return 1
                    print(f"错误: {exc}", file=sys.stderr)
                    return 1

                info = content.info
                source = content.source_url
                platform = getattr(content, "platform", "web")
                entry_id = build_entry_id(platform, info, source)
                lines = content.transcript or []
                if content.requires_asr:
                    if args.no_asr:
                        print("错误: 该内容没有可直接读取的字幕/文本，且已指定 --no-asr。", file=sys.stderr)
                        return 1
                    used_asr = True
                    print(f"正在分析 {content.platform} 内容: {info.title}", file=sys.stderr)
                    work_dir = args.work_dir or (_retained_work_dir() if args.keep_files else None)
                    lines = core.asr.transcribe_video_url(
                        content.media_url or content.source_url,
                        work_dir=work_dir,
                        model=args.asr_model,
                        language=args.asr_language,
                        **asr_kwargs,
                    )

        if not lines:
            print("错误: 没有可用于总结的文本内容。", file=sys.stderr)
            return 1

        api_key = resolve_cli_api_key(args.api_key, args.api_base)
        model = args.model or DEFAULT_MODEL
        bullet_count = max(1, args.bullets)

        summary: dict
        if api_key:
            transcript_text = transcript_lines_to_prompt_text(lines)
            cfg_kwargs: dict = {
                "url": source,
                "api_key": api_key,
                "model": model,
                "key_point_count": bullet_count,
            }
            if args.api_base:
                cfg_kwargs["api_base"] = args.api_base
            config = AnalyzeRequest(**cfg_kwargs)
            try:
                summary = web.summarization.summarize_with_llm(info, transcript_text, config)
                summary.setdefault("mode", "llm")
                summary.setdefault("llm_model", model)
            except Exception as exc:
                print(f"LLM 总结调用失败 ({exc})，降级为本地抽取式摘要。", file=sys.stderr)
                summary = web.summarization.summarize_locally(info, lines, bullet_count=bullet_count)
        else:
            summary = web.summarization.summarize_locally(info, lines, bullet_count=bullet_count)

        if used_asr:
            summary.setdefault("asr_model", args.asr_model)
            summary.setdefault("asr_backend", args.asr_backend or os.environ.get("VIDSIGHT_ASR") or "faster-whisper")

        video_title = info.title if info.title else (summary.get("title") or "Untitled")
        plain_text = transcript_lines_to_text(lines)
        timestamped_text = transcript_lines_to_timestamped_text(lines)
        lines_dicts = [
            l.to_dict() if hasattr(l, "to_dict") else {
                "start": getattr(l, "start", 0),
                "end": getattr(l, "end", 0),
                "text": getattr(l, "text", ""),
            }
            for l in lines
        ]
        payload = {
            "video": {
                "id": entry_id,
                "title": video_title,
                "owner": info.author or info.owner or "Unknown",
                "owner_pic": info.owner_pic,
                "description": info.description or "",
                "pic": info.pic,
                "duration": max(info.duration or 0, int(max(line.end for line in lines))),
                "source_url": source,
                "embed_url": (content.embed_url or info.embed_url or "") if content else "",
                "source": (content.transcript_source or "asr") if content else ("text" if args.transcript_file else "asr"),
                "platform": platform,
                "external_id": getattr(info, "external_id", None),
                "media_url": getattr(content, "media_url", None) if content else None,
                "images": (content.images or []) if content else [],
                "content_type": info.content_type,
            },
            "transcript": {
                "plain_text": plain_text,
                "timestamped_text": timestamped_text,
                "lines": lines_dicts,
                "line_count": len(lines_dicts),
                "blocks": content.blocks if content else None,
            },
            "summary": summary,
        }

        # Persist into SQLite library.db
        db_path = Path(args.db_path or os.environ.get("VIDSIGHT_DB_PATH") or "library.db")
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            web.library.init_db(db_path)
            web.library.save_analysis(payload, db_path)
        except Exception as exc:
            print(f"Warning: 无法保存到知识库: {exc}", file=sys.stderr)

        if args.format == "json":
            output_content = json.dumps(summary, ensure_ascii=False, indent=2)
        else:
            output_content = to_markdown(payload)

        if args.output:
            try:
                out_path = Path(args.output)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(output_content + "\n", encoding="utf-8")
            except OSError as exc:
                print(f"错误: 无法写入输出文件: {exc}", file=sys.stderr)
                return 1
        else:
            print(output_content)

        return 0

    except VideoSummaryError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已中断。", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
