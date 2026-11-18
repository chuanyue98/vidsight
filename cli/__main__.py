from __future__ import annotations

import sys
import textwrap

HELP = """\
usage: vidsight <command> [options]

Commands:
  summarize    Summarize a supported video link or transcript
  transcribe   Extract transcript or generate ASR subtitles for video/audio without LLM
  extract      Extract raw platform content (no ASR, no LLM)
  search       Search analyses via FTS5 trigram full-text search in library.db
  list         List stored video and audio analyses from library.db
  export       Export a stored analysis to Markdown, SRT, WebVTT, or Text format
  ask          Ask contextual questions about a stored video/audio analysis
  download     Download a supported video link
  models       Manage the local ASR model store (list/install/remove/verify)

Examples:
  vidsight summarize 'https://www.bilibili.com/video/BV...'
  vidsight summarize local_meeting.mp3
  vidsight extract 'https://www.xiaohongshu.com/explore/abc123' --format json
  vidsight transcribe lecture.mp4 --format srt -o lecture.srt
  vidsight list
  vidsight search "machine learning"
  vidsight export <id> markdown -o note.md
  vidsight ask <id> "What are the main findings?"
  vidsight download 'https://www.bilibili.com/video/BV...' -o downloads
  vidsight models list
  vidsight models install --all
"""


def summarize_main(argv: list[str] | None = None) -> int:
    from cli.summarize import main as _main
    return _main(argv)


def transcribe_main(argv: list[str] | None = None) -> int:
    from cli.transcribe import main as _main
    return _main(argv)


def search_main(argv: list[str] | None = None) -> int:
    from cli.search import main as _main
    return _main(argv)


def list_main(argv: list[str] | None = None) -> int:
    from cli.list_cmd import main as _main
    return _main(argv)


def export_main(argv: list[str] | None = None) -> int:
    from cli.export_cmd import main as _main
    return _main(argv)


def ask_main(argv: list[str] | None = None) -> int:
    from cli.ask import main as _main
    return _main(argv)


def download_main(argv: list[str] | None = None) -> int:
    from cli.download import main as _main
    return _main(argv)


def models_main(argv: list[str] | None = None) -> int:
    from cli.models import main as _main
    return _main(argv)


def extract_main(argv: list[str] | None = None) -> int:
    from cli.extract_cmd import main as _main
    return _main(argv)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help", "help", "--"}:
        print(textwrap.dedent(HELP), end="")
        return 0

    command = args.pop(0)
    dispatch = {
        "summarize": summarize_main,
        "transcribe": transcribe_main,
        "search": search_main,
        "list": list_main,
        "export": export_main,
        "ask": ask_main,
        "download": download_main,
        "models": models_main,
        "extract": extract_main,
    }
    handler = dispatch.get(command)
    if handler is not None:
        try:
            return handler(args)
        except KeyboardInterrupt:
            print("已中断。", file=sys.stderr)
            return 130

    print(f"错误: 未知命令 {command!r}", file=sys.stderr)
    print("运行 `vidsight --help` 查看可用命令。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
