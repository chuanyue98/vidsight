"""Transcribe command for Vidsight CLI."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import core.asr
from cli.client import delegate_api_call, is_server_available
from core.export import to_srt, to_vtt
from core.models import VideoSummaryError
from core.textproc import transcript_lines_to_text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vidsight transcribe",
        description="Extract transcript or generate ASR subtitles for video/audio without LLM",
    )
    parser.add_argument("target", help="Supported video URL or local media file path")
    parser.add_argument("--format", default="text", choices=["text", "srt", "vtt", "json"], help="Output format: text, srt, vtt, or json")
    parser.add_argument("--output", "-o", help="Write transcript to file instead of stdout")
    parser.add_argument("--asr-model", default="base", help="Whisper model, e.g. tiny, base, small, medium")
    parser.add_argument("--asr-language", default="Chinese", help="ASR language, default: Chinese")
    parser.add_argument("--work-dir", help="Directory for temporary audio files")
    parser.add_argument("--local-only", action="store_true", help="Bypass running server and execute locally")
    parser.add_argument("--no-server", action="store_true", help="Alias for --local-only")
    return parser


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(args_list)

    is_local = args.local_only or args.no_server or "--local-only" in args_list or "--no-server" in args_list
    if not is_local and is_server_available():
        code = delegate_api_call("transcribe", args_list)
        if code is not None:
            return code

    target = args.target
    target_path = Path(target)
    is_url = target.startswith(("http://", "https://"))

    try:
        if not is_url and target_path.is_dir():
            print(f"错误: 目标路径是一个目录，不是文件: {target}", file=sys.stderr)
            return 1
        elif not is_url and target_path.is_file():
            work_dir_path = Path(args.work_dir) if args.work_dir else None
            if work_dir_path is not None:
                work_dir_path.mkdir(parents=True, exist_ok=True)
            lines = core.asr.transcribe_local_file(
                target_path,
                work_dir=work_dir_path,
                model=args.asr_model,
                language=args.asr_language,
            )
        elif not is_url and not target_path.exists() and (
            target.startswith("/") or target.startswith("./") or target.startswith("../")
            or any(target.lower().endswith(ext) for ext in [".mp3", ".mp4", ".wav", ".m4a", ".flac", ".ogg", ".webm", ".mkv", ".aac"])
        ):
            print(f"错误: 本地文件不存在: {target}", file=sys.stderr)
            return 1
        else:
            from platforms import resolve_content
            content = resolve_content(target)
            if content.transcript and not content.requires_asr:
                lines = content.transcript
            else:
                lines = core.asr.transcribe_video_url(
                    content.media_url or content.source_url,
                    work_dir=args.work_dir,
                    model=args.asr_model,
                    language=args.asr_language,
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
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
