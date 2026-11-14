from __future__ import annotations

import sys
import textwrap

from cli.ask import main as ask_main
from cli.download import main as download_main
from cli.export_cmd import main as export_main
from cli.list_cmd import main as list_main
from cli.models import main as models_main
from cli.search import main as search_main
from cli.summarize import main as summarize_main
from cli.transcribe import main as transcribe_main

HELP = """\
usage: vidsight <command> [options]

Commands:
  summarize    Summarize a supported video link or transcript
  transcribe   Extract transcript or generate ASR subtitles for video/audio without LLM
  search       Search analyses via FTS5 trigram full-text search in library.db
  list         List stored video and audio analyses from library.db
  export       Export a stored analysis to Markdown, SRT, WebVTT, or Text format
  ask          Ask contextual questions about a stored video/audio analysis
  download     Download a supported video link
  models       Manage the local ASR model store (list/install/remove/verify)

Examples:
  vidsight summarize 'https://www.bilibili.com/video/BV...'
  vidsight summarize local_meeting.mp3
  vidsight transcribe lecture.mp4 --format srt -o lecture.srt
  vidsight list
  vidsight search "machine learning"
  vidsight export <id> markdown -o note.md
  vidsight ask <id> "What are the main findings?"
  vidsight download 'https://www.bilibili.com/video/BV...' -o downloads
  vidsight models list
  vidsight models install --all
"""


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help", "help", "--"}:
        print(textwrap.dedent(HELP), end="")
        return 0

    command = args.pop(0)
    if command == "summarize":
        return summarize_main(args)
    if command == "transcribe":
        return transcribe_main(args)
    if command == "search":
        return search_main(args)
    if command == "list":
        return list_main(args)
    if command == "export":
        return export_main(args)
    if command == "ask":
        return ask_main(args)
    if command == "download":
        return download_main(args)
    if command == "models":
        return models_main(args)

    print(f"错误: 未知命令 {command!r}", file=sys.stderr)
    print("运行 `vidsight --help` 查看可用命令。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
