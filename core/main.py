#!/usr/bin/env python3
"""Vidsight CLI: summarize a supported link or an existing transcript file.

Orchestration only — the actual work lives in focused modules:
``core.textproc`` (text + extractive summary), ``core.net`` (HTTP / yt-dlp),
``core.asr`` (Whisper), ``core.archive`` (archiving).
"""

from __future__ import annotations

import argparse
import sys
import textwrap

from core.asr import transcribe_video_url
from core.models import VideoSummaryError
from core.textproc import load_transcript_file, render_summary, summarize


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vidsight summarize",
        description="Summarize supported video links using subtitles or local Whisper ASR.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent(
            """\
            Examples:
              vidsight summarize 'https://www.bilibili.com/video/BV...'
              vidsight summarize 'https://v.douyin.com/...'
              vidsight summarize --bullets 8 --output summary.md 'https://www.bilibili.com/video/BV...?p=2'
              vidsight summarize --asr-model small 'https://www.bilibili.com/video/BV...'
              vidsight summarize --transcript-file transcript.txt
            """
        ),
    )
    parser.add_argument("url", nargs="?", help="Supported video URL")
    parser.add_argument("--transcript-file", help="Summarize an existing transcript text file")
    parser.add_argument("--bullets", type=int, default=6, help="Number of summary bullets")
    parser.add_argument("--output", "-o", help="Write summary to a markdown file")
    parser.add_argument("--no-asr", action="store_true", help="Do not fallback to local Whisper when subtitles are missing")
    parser.add_argument("--asr-model", default="base", help="Whisper model for local ASR, e.g. tiny/base/small/medium")
    parser.add_argument("--asr-language", default="Chinese", help="Whisper language name, default: Chinese")
    parser.add_argument("--work-dir", help="Directory for downloaded audio and transcript")
    parser.add_argument("--keep-files", action="store_true", help="Keep temporary ASR files in ./video-summarizer-work")
    return parser


def main(argv: list[str]) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.url and not args.transcript_file:
        parser.error("需要提供 B 站链接或 --transcript-file")

    try:
        info = None
        if args.transcript_file:
            lines = load_transcript_file(args.transcript_file)
            source = args.transcript_file
        else:
            from platforms import resolve_content

            content = resolve_content(args.url)
            info = content.info
            source = content.source_url
            lines = content.transcript
            if content.requires_asr:
                if args.no_asr:
                    raise VideoSummaryError(
                        "该内容没有可直接读取的字幕/文本，且已指定 --no-asr。可去掉 --no-asr 使用本地 Whisper 转写。"
                    )
                print(f"正在分析 {content.platform} 内容: {info.title}", file=sys.stderr)
                print("未找到可直接读取的字幕/文本，开始本地下载音频并使用 Whisper 转写...", file=sys.stderr)
                lines = transcribe_video_url(
                    content.media_url or content.source_url,
                    work_dir=args.work_dir,
                    keep_files=args.keep_files,
                    model=args.asr_model,
                    language=args.asr_language,
                )
            if not lines:
                raise VideoSummaryError("没有可用于总结的文本内容。")

        result = summarize(lines, max(1, args.bullets))
        output = render_summary(info, result, source)
        if args.output:
            with open(args.output, "w", encoding="utf-8") as handle:
                handle.write(output + "\n")
        else:
            print(output)
        return 0
    except VideoSummaryError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已中断。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
