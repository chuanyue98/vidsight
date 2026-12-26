from __future__ import annotations

import sys

from cli.guide import show_help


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


def frames_main(argv: list[str] | None = None) -> int:
    from cli.frames import main as _main
    return _main(argv)


def models_main(argv: list[str] | None = None) -> int:
    from cli.models import main as _main
    return _main(argv)


def extract_main(argv: list[str] | None = None) -> int:
    from cli.extract_cmd import main as _main
    return _main(argv)


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        # Agent processes on Windows decode both redirected streams as UTF-8.
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, 'reconfigure') and not stream.isatty():
                stream.reconfigure(encoding='utf-8', errors='replace')
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] == '--':
        return show_help([])
    if args[0] in {'-h', '--help', 'help'}:
        return show_help(args[1:])
    if args[:2] == ['models', 'help'] or args == ['models']:
        return show_help(['models', *args[2:]])
    if '--' not in args and '--json' in args and ('--help' in args or '-h' in args):
        return show_help(args)

    command = args.pop(0)
    if command == 'agent':
        from cli.agent import main as agent_main
        return agent_main(args)
    dispatch = {
        "summarize": summarize_main,
        "transcribe": transcribe_main,
        "search": search_main,
        "list": list_main,
        "export": export_main,
        "ask": ask_main,
        "download": download_main,
        "frames": frames_main,
        "models": models_main,
        "extract": extract_main,
    }
    handler = dispatch.get(command)
    if handler is not None:
        try:
            if not any(arg in {'-h', '--help'} for arg in args):
                from core.runtime import RuntimeConfig, load_project_env
                load_project_env(cli=True)
                RuntimeConfig.current()
            return handler(args)
        except (RuntimeError, OSError) as exc:
            print(f'运行失败：{exc}', file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            print("已中断。", file=sys.stderr)
            return 130

    print(f"错误: 未知命令 {command!r}", file=sys.stderr)
    print("运行 `vidsight --help` 查看可用命令。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
