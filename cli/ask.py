"""Ask command for Vidsight CLI."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from cli.client import delegate_api_call, is_server_available
from core.models import VideoSummaryError
from web.library import AnalysisNotFound, init_db, load_analysis_detail
from web.schemas import DEFAULT_MODEL, AskRequest
from web.summarization import answer_question


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vidsight ask",
        description="Ask contextual questions about a stored video/audio analysis",
    )
    parser.add_argument("id", help="Analysis ID from library.db")
    parser.add_argument("question", help="Question to ask about the video transcript")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"LLM model name (default: {DEFAULT_MODEL})")
    parser.add_argument("--api-key", default="", help="LLM API key")
    parser.add_argument("--api-base", default="", help="LLM API base URL")
    parser.add_argument("--db-path", help="Path to SQLite library database")
    parser.add_argument("--local-only", action="store_true", help="Bypass running server and execute locally")
    parser.add_argument("--no-server", action="store_true", help="Alias for --local-only")
    return parser


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(args_list)

    is_local = args.local_only or args.no_server or "--local-only" in args_list or "--no-server" in args_list
    if not is_local and not args.db_path and is_server_available():
        code = delegate_api_call("ask", args_list)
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

    context = (data.get("transcript") or {}).get("plain_text") or ""
    if not context.strip():
        print(f"错误: 分析记录 {args.id!r} 没有可用于问答的文本内容。", file=sys.stderr)
        return 1

    title = (data.get("video") or {}).get("title") or ""
    api_key = (
        args.api_key
        or os.environ.get("DEEPSEEK_API_KEY")
        or os.environ.get("DeepSeek-API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or ""
    )

    req_kwargs: dict = {
        "question": args.question,
        "model": args.model or DEFAULT_MODEL,
        "api_key": api_key,
    }
    if args.api_base:
        req_kwargs["api_base"] = args.api_base
    config = AskRequest(**req_kwargs)

    try:
        answer, _ = answer_question(title, context, args.question, [], config)
        print(answer)
        return 0
    except VideoSummaryError as exc:
        print(f"错误: 问答失败: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
