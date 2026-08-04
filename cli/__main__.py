from __future__ import annotations

import sys
import textwrap

from cli.download import main as download_main
from cli.models import main as models_main
from cli.summarize import main as summarize_main

HELP = """\
usage: vidsight <command> [options]

Commands:
  summarize    Summarize a supported video link or transcript
  download     Download a supported video link
  models       Manage the local ASR model store (list/install/remove/verify)

Examples:
  vidsight summarize 'https://www.bilibili.com/video/BV...'
  vidsight summarize --transcript-file transcript.txt
  vidsight download 'https://www.bilibili.com/video/BV...' -o downloads
  vidsight models list
  vidsight models install --all
"""


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help", "help"}:
        print(textwrap.dedent(HELP), end="")
        return 0

    command = args.pop(0)
    if command == "summarize":
        return summarize_main(args)
    if command == "download":
        return download_main(args)
    if command == "models":
        return models_main(args)

    print(f"错误: 未知命令 {command!r}", file=sys.stderr)
    print("运行 `vidsight --help` 查看可用命令。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
