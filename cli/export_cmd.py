"""Export command for Vidsight CLI."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from cli.client import delegate_api_call, is_server_available
from core.export import to_markdown, to_srt, to_text, to_vtt
from web.library import AnalysisNotFound, init_db, load_analysis_detail

VALID_FORMATS = {"markdown", "md", "srt", "vtt", "text", "txt"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vidsight export",
        description="Export a stored analysis to Markdown, SRT, WebVTT, or Text format",
    )
    parser.add_argument("id", help="Analysis ID from library.db")
    parser.add_argument("format", help="Export format: markdown (md), srt, vtt, or text (txt)")
    parser.add_argument("--output", "-o", help="Write export content to file instead of stdout")
    parser.add_argument("--db-path", help="Path to SQLite library database")
    parser.add_argument("--local-only", action="store_true", help="Bypass running server and execute locally")
    parser.add_argument("--no-server", action="store_true", help="Alias for --local-only")
    return parser


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(args_list)

    fmt = args.format.lower()
    if fmt not in VALID_FORMATS:
        print(f"错误: 不支持的导出格式 (format) {args.format!r}。可用格式: markdown, srt, vtt, text", file=sys.stderr)
        return 1

    is_local = args.local_only or args.no_server or "--local-only" in args_list or "--no-server" in args_list
    if not is_local and not args.db_path and is_server_available():
        code = delegate_api_call("export", args_list)
        if code is not None:
            return code

    db_path = Path(args.db_path or os.environ.get("VIDSIGHT_DB_PATH") or "library.db")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(db_path)

    try:
        data = load_analysis_detail(args.id, db_path)
    except AnalysisNotFound:
        print(f"错误: 未找到该分析记录 (not found): {args.id!r}", file=sys.stderr)
        return 1

    if fmt in ("markdown", "md"):
        content = to_markdown(data)
        summary_title = (data.get("summary") or {}).get("title")
        if summary_title and summary_title not in content:
            vid_title = (data.get("video") or {}).get("title") or "Video Summary"
            content = content.replace(f"# {vid_title}", f"# {vid_title}\n\n### {summary_title}")
    elif fmt == "srt":
        lines = (data.get("transcript") or {}).get("lines") or []
        content = to_srt(lines)
    elif fmt == "vtt":
        lines = (data.get("transcript") or {}).get("lines") or []
        content = to_vtt(lines)
    elif fmt in ("text", "txt"):
        content = to_text(data)
    else:
        content = ""

    if args.output:
        try:
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(content, encoding="utf-8")
        except OSError as exc:
            print(f"错误: 写入文件失败: {exc}", file=sys.stderr)
            return 1
    else:
        print(content)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
