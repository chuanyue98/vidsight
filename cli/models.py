from __future__ import annotations

import argparse
import sys

from core import models_store
from core.models import VideoSummaryError

STATUS_LABELS = {
    "installed": "已安装",
    "not_installed": "未安装",
    "installing": "安装中",
    "corrupt": "已损坏",
    "version_mismatch": "版本不符",
    "error": "安装失败",
}

HELP = """\
usage: vidsight models <command> [options]

Commands:
  list                 列出所有模型及其状态
  install <id...|--all> 安装模型（实时字节进度）
  remove <id>          删除模型
  verify [id]          对照清单校验模型完整性

Examples:
  vidsight models list
  vidsight models install whisper-base
  vidsight models install --all
  vidsight models remove whisper-base
  vidsight models verify
"""


def _fmt_bytes(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(n)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def _print_progress(current: int, total: int) -> None:
    pct = (current / total * 100) if total else 0.0
    sys.stdout.write(f"\r  下载中... {pct:5.1f}% ({_fmt_bytes(current)} / {_fmt_bytes(total)})")
    sys.stdout.flush()


def cmd_list(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="vidsight models list")
    parser.parse_args(argv)
    rows = models_store.list_installed()
    print(f"{'模型':<28} {'后端':<15} {'状态':<10} 已装大小")
    total = 0
    for r in rows:
        total += r["installed_bytes"]
        error = f"  {r['error']}" if r.get("error") else ""
        print(
            f"{r['id']:<28} {r['backend']:<15} "
            f"{STATUS_LABELS.get(r['status'], r['status']):<10} "
            f"{_fmt_bytes(r['installed_bytes'])}{error}"
        )
    root = models_store.models_dir()
    cache_root = root / "funasr" / "_cache"
    if cache_root.is_dir():
        total += models_store._dir_size(cache_root)
    print(f"\n合计: {_fmt_bytes(total)}   模型目录: {root}")
    return 0


def cmd_install(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="vidsight models install")
    parser.add_argument("ids", nargs="*", help="要安装的模型 id")
    parser.add_argument("--all", action="store_true", help="安装清单中的所有模型")
    args = parser.parse_args(argv)
    if args.all:
        manifest = models_store.load_manifest()
        ids = models_store._ordered_manifest_ids(manifest)
    elif args.ids:
        ids = args.ids
    else:
        parser.print_help()
        return 2
    ok = True
    for model_id in ids:
        print(f"安装 {model_id} ...")
        try:
            models_store.install(model_id, _print_progress)
            sys.stdout.write("\n")
            print(f"完成: {model_id}")
        except VideoSummaryError as exc:
            sys.stdout.write("\n")
            print(f"错误: {exc}", file=sys.stderr)
            ok = False
    return 0 if ok else 1


def cmd_remove(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="vidsight models remove")
    parser.add_argument("model_id", help="要删除的模型 id")
    args = parser.parse_args(argv)
    try:
        models_store.remove(args.model_id)
    except VideoSummaryError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    print(f"已删除: {args.model_id}")
    return 0


def cmd_verify(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="vidsight models verify")
    parser.add_argument("model_id", nargs="?", help="只校验指定的模型")
    args = parser.parse_args(argv)
    try:
        rows = models_store.verify(args.model_id)
    except VideoSummaryError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    bad = 0
    for r in rows:
        label = STATUS_LABELS.get(r["status"], r["status"])
        print(f"{r['id']:<28} {label:<10} {_fmt_bytes(r['installed_bytes'])}")
        if r["status"] not in ("installed", "not_installed"):
            bad += 1
    return 0 if bad == 0 else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help", "help"}:
        print(HELP, end="")
        return 0
    command = args.pop(0)
    if command == "list":
        return cmd_list(args)
    if command == "install":
        return cmd_install(args)
    if command == "remove":
        return cmd_remove(args)
    if command == "verify":
        return cmd_verify(args)
    print(f"错误: 未知子命令 {command!r}", file=sys.stderr)
    print("运行 `vidsight models --help` 查看可用命令。", file=sys.stderr)
    return 2
