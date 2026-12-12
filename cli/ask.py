"""Ask command for Vidsight CLI."""

from __future__ import annotations

import argparse
import sys

from cli.client import delegate_api_call, is_server_available, resolve_cli_api_key
from core.models import VideoSummaryError
from web.library import AnalysisNotFound, init_db, load_analysis_detail
from web.schemas import DEFAULT_MODEL, AskRequest
from web.summarization import answer_question


def build_parser() -> argparse.ArgumentParser:
    from cli.guide import add_library_options, command_parser

    parser = command_parser('ask')
    parser.add_argument('id', help='内容库记录 ID')
    parser.add_argument('question', help='基于原文回答的问题，整句作为一个参数传入')
    parser.add_argument('--model', default=DEFAULT_MODEL, help=f'问答模型，默认 {DEFAULT_MODEL}')
    parser.add_argument('--api-key', default='', help='模型密钥，建议改用对应服务的环境变量')
    parser.add_argument('--api-base', default='', help='模型 API 地址')
    add_library_options(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(args_list)

    question = args.question.strip()
    if not question:
        parser.error("问题不能为空")

    if not (args.local_only or args.no_server or args.db_path) and is_server_available():
        code = delegate_api_call("ask", args_list)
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

    context = (data.get("transcript") or {}).get("plain_text") or ""
    if not context.strip():
        print(f"错误: 分析记录 {args.id!r} 没有可用于问答的文本内容。", file=sys.stderr)
        return 1

    title = (data.get("video") or {}).get("title") or ""
    api_key = resolve_cli_api_key(args.api_key, args.api_base)

    try:
        req_kwargs: dict = {
            "question": question,
            "model": args.model or DEFAULT_MODEL,
            "api_key": api_key,
        }
        if args.api_base:
            req_kwargs["api_base"] = args.api_base
        config = AskRequest(**req_kwargs)
        if not config.effective_api_key():
            print("错误: 未配置 API Key，请传入 --api-key 或设置对应的官方服务环境变量。", file=sys.stderr)
            return 1

        answer, truncated = answer_question(title, context, question, [], config)
        if truncated:
            print("提示: 视频转写内容较长，问答仅基于前段截断内容。", file=sys.stderr)
        print(answer)
        return 0
    except VideoSummaryError as exc:
        print(f"错误: 问答失败: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已中断。", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
