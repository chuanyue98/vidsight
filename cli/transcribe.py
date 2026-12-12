"""Transcribe command for Vidsight CLI."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import core.asr
from cli.client import is_explicit_local_path
from core.export import to_srt, to_vtt
from core.models import VideoSummaryError
from core.textproc import normalize_url, transcript_lines_to_text


def build_parser() -> argparse.ArgumentParser:
    from cli.guide import add_asr_options, command_parser

    parser = command_parser('transcribe')
    parser.add_argument('target', help='公开链接或本地音视频路径')
    parser.add_argument('--format', default='text', choices=['text', 'srt', 'vtt', 'json'], help='输出格式，默认纯文本')
    parser.add_argument('--output', '-o', help='写入文件，省略时输出到终端')
    add_asr_options(parser)
    parser.add_argument(
        "--local-only", "--no-server", action="store_true",
        help="不委托给 Web 服务。使用 cloud 后端时仍会调用云端转写。",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(args_list)

    target = args.target
    target_path = Path(target)
    target_is_dir = target_path.is_dir()
    target_is_file = target_path.is_file()
    target_exists_local = target_is_dir or target_is_file
    normalized_target = target if target_exists_local else normalize_url(target)
    is_url = not target_exists_local and normalized_target.startswith(("http://", "https://"))
    resolve_target = normalized_target if is_url else target
    asr_kwargs: dict = {}
    if args.asr_backend:
        asr_kwargs["backend"] = args.asr_backend
    if args.asr_api_base:
        asr_kwargs["api_base"] = args.asr_api_base
    if args.asr_api_key:
        asr_kwargs["api_key"] = args.asr_api_key

    try:
        if target_is_dir:
            print(f"错误: 目标路径是一个目录，不是文件: {target}", file=sys.stderr)
            return 1
        elif target_is_file:
            work_dir_path = Path(args.work_dir) if args.work_dir else None
            if work_dir_path is not None:
                work_dir_path.mkdir(parents=True, exist_ok=True)
            lines = core.asr.transcribe_local_file(
                target_path,
                work_dir=work_dir_path,
                model=args.asr_model,
                language=args.asr_language,
                **asr_kwargs,
            )
        elif not is_url and not target_path.exists() and is_explicit_local_path(target):
            print(f"错误: 本地文件不存在: {target}", file=sys.stderr)
            return 1
        else:
            from platforms import resolve_content
            content = resolve_content(resolve_target)
            if not content.requires_asr:
                lines = content.transcript or []
            else:
                lines = core.asr.transcribe_video_url(
                    content.media_url or content.source_url,
                    work_dir=args.work_dir,
                    model=args.asr_model,
                    language=args.asr_language,
                    **asr_kwargs,
                )

        if not lines:
            print("错误: 未提取到有效的转写或字幕文本。", file=sys.stderr)
            return 1

        lines_dicts = [
            l.to_dict() if hasattr(l, "to_dict") else {
                "start": getattr(l, "start", 0),
                "end": getattr(l, "end", 0),
                "text": getattr(l, "text", ""),
            }
            for l in lines
        ]

        fmt = args.format.lower()
        if fmt == "srt":
            output_content = to_srt(lines_dicts)
        elif fmt == "vtt":
            output_content = to_vtt(lines_dicts)
        elif fmt == "json":
            output_content = json.dumps(lines_dicts, ensure_ascii=False, indent=2)
        else:
            output_content = transcript_lines_to_text(lines)

        if args.output:
            out_p = Path(args.output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(output_content, encoding="utf-8")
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
