"""Search command for Vidsight CLI."""

from __future__ import annotations

import argparse
import json
import sys

from cli.client import _render_analyses_table, delegate_api_call, is_server_available
from web.library import init_db, list_analyses


def build_parser() -> argparse.ArgumentParser:
    from cli.guide import add_library_options, command_parser

    parser = command_parser('search')
    parser.add_argument('query', nargs='?', default='', help='搜索关键词，含空格时作为一个参数传入')
    add_library_options(parser, paginate=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(args_list)
    if not 1 <= args.limit <= 500:
        parser.error("--limit 必须介于 1 和 500 之间")
    if args.offset < 0:
        parser.error("--offset 不能为负数")

    if not (args.local_only or args.no_server or args.db_path) and is_server_available():
        code = delegate_api_call("search", args_list)
        if code is not None:
            return code

    from core.runtime import database_path
    db_path = database_path(args.db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(db_path)

    data = list_analyses(
        db_path=db_path,
        q=args.query,
        limit=args.limit,
        offset=args.offset,
    )

    items = data.get("items", [])
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(_render_analyses_table(items))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
