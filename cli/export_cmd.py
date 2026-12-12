"""Export command for Vidsight CLI."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cli.client import delegate_api_call, is_server_available
from core.export import EXPORT_FORMATS, render_export
from web.library import AnalysisNotFound, init_db, load_analysis_detail

VALID_FORMATS = {*EXPORT_FORMATS, "md", "txt"}


def build_parser() -> argparse.ArgumentParser:
    from cli.guide import add_library_options, command_parser

    parser = command_parser('export')
    parser.add_argument('id', help='内容库记录 ID')
    parser.add_argument('format', help='导出格式，可用 markdown (md)、srt、vtt、text (txt)')
    parser.add_argument('--output', '-o', help='写入文件，省略时输出到终端')
    add_library_options(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(args_list)

    fmt = args.format.lower()
    if fmt not in VALID_FORMATS:
        print(f"错误: 不支持的导出格式 (format) {args.format!r}。可用格式: markdown, srt, vtt, text", file=sys.stderr)
        return 1

    if not (args.local_only or args.no_server or args.db_path) and is_server_available():
        code = delegate_api_call("export", args_list)
        if code is not None:
            return code

    from core.runtime import database_path
    db_path = database_path(args.db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(db_path)

    try:
        data = load_analysis_detail(args.id, db_path)
    except AnalysisNotFound:
        print(f"错误: 未找到该分析记录 (not found): {args.id!r}", file=sys.stderr)
        return 1

    fmt = {'md': 'markdown', 'txt': 'text'}.get(fmt, fmt)
    content = render_export(data, fmt)
    if fmt == 'markdown':
        summary_title = (data.get("summary") or {}).get("title")
        if summary_title and summary_title not in content:
            vid_title = (data.get("video") or {}).get("title") or "Video Summary"
            content = content.replace(f"# {vid_title}", f"# {vid_title}\n\n### {summary_title}")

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
