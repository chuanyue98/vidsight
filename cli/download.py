from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

from core import VideoSummaryError, normalize_url
from core.net import DEFAULT_COMMAND_TIMEOUT_SECONDS, build_ytdlp_download_command, check_url_safety
from core.platform_errors import PlatformError
from platforms import extract_raw


def download_content(url: str, output_dir: str = '.') -> Path:
    """Download once, and return the verified path reported by yt-dlp."""
    item = extract_raw(normalize_url(url))
    if item.info.content_type not in ('video', 'audio'):
        raise VideoSummaryError('该链接不是可下载的音视频。')
    target = item.media_url or item.source_url
    check_url_safety(target)
    out = Path(output_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    template = str(out).replace('%', '%%') + '/%(title).160B [%(id)s].%(ext)s'
    command = build_ytdlp_download_command(target, output_template=template,
                                          format_selector='bestvideo+bestaudio/best')
    command[-2:-2] = ['--ignore-config', '--no-simulate', '--print', 'after_move:filepath']
    result = subprocess.run(command, capture_output=True, encoding='utf-8', errors='replace',
                            timeout=DEFAULT_COMMAND_TIMEOUT_SECONDS,
                            env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    if result.returncode:
        raise VideoSummaryError('无法下载媒体，请确认原链接可访问且允许保存。')
    lines = result.stdout.splitlines()
    if len(lines) != 1:
        raise VideoSummaryError('未收到唯一的下载文件路径。')
    path = Path(lines[0]).resolve()
    if not path.is_relative_to(out) or not path.is_file() or not path.stat().st_size:
        raise VideoSummaryError('下载工具没有返回有效的媒体文件。')
    return path


def build_parser() -> argparse.ArgumentParser:
    from cli.guide import command_parser

    parser = command_parser('download')
    parser.add_argument('url', help='可公开访问的音视频链接或分享文字')
    parser.add_argument('-o', '--output', default='.', help='输出目录（默认当前目录）')
    parser.add_argument('--json', action='store_true', help='输出已下载媒体的绝对路径，日志走标准错误')
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        with redirect_stdout(sys.stderr):
            path = download_content(args.url, args.output)
        payload, status = {'ok': True, 'path': str(path)}, 0
    except KeyboardInterrupt:
        payload, status = {'ok': False, 'error': {'code': 'interrupted', 'message': '已中断。'}}, 130
    except PlatformError as exc:
        payload, status = {'ok': False, 'error': {'code': exc.code, 'message': exc.hint}}, 1
    except (VideoSummaryError, OSError, ValueError, subprocess.SubprocessError):
        payload, status = {'ok': False, 'error': {'code': 'download_failed',
            'message': '下载未完成，请检查链接、访问权限、依赖和输出目录。'}}, 1
    if args.json:
        print(json.dumps({'version': 1, **payload}, ensure_ascii=False))
    elif status:
        print('错误：' + payload['error']['message'], file=sys.stderr)
    else:
        print(f'下载完成：{path}')
    return status


if __name__ == '__main__':
    raise SystemExit(main())
