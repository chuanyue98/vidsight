"""Search command for Vidsight CLI."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from cli.client import _render_analyses_table, delegate_api_call, is_server_available
from web.library import init_db, list_analyses


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vidsight search",
        description="Search analyses via FTS5 trigram full-text search in library.db",
    )
    parser.add_argument("query", nargs="?", default="", help="Keywords to search across transcripts, titles and summaries")
    parser.add_argument("--limit", type=int, default=24, help="Maximum number of items to display")
    parser.add_argument("--offset", type=int, default=0, help="Pagination offset")
    parser.add_argument("--db-path", help="Path to SQLite library database")
    parser.add_argument("--json", action="store_true", help="Output raw JSON instead of table")
    parser.add_argument("--local-only", action="store_true", help="Bypass running server and execute locally")
    parser.add_argument("--no-server", action="store_true", help="Alias for --local-only")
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

    db_path = Path(args.db_path or os.environ.get("VIDSIGHT_DB_PATH") or "library.db")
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
