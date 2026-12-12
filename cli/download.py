from __future__ import annotations

import argparse
import sys
from pathlib import Path

from core import VideoSummaryError, normalize_url, run_command, yt_dlp_command, ytdlp_request_args
from core.net import check_url_safety
from platforms import resolve_content


def download_content(url: str, output_dir: str = ".") -> None:
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    output_template = str(out_path / "%(title)s.%(ext)s")

    normalized = normalize_url(url)
    try:
        content = resolve_content(normalized)
        content_type = getattr(content.info, "content_type", None)
        if (
            isinstance(content_type, str)
            and content_type != "video"
            and not getattr(content, "media_url", None)
        ):
            raise VideoSummaryError(f"该链接为纯图文/文章内容（{content_type}），无法作为视频下载。")
        print(f"正在解析 {content.platform} 链接: {content.source_url}")
        print(f"发现内容: {content.info.title}")
        target_url = content.media_url or content.source_url
    except VideoSummaryError as exc:
        print(f"\n错误: {exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        print(f"无法识别的链接 ({exc})，尝试直接交给 yt-dlp: {normalized}")
        target_url = normalized

    print("开始下载视频...")
    try:
        check_url_safety(target_url)
        command = [
            *yt_dlp_command(),
            "--no-playlist",
            *ytdlp_request_args(target_url),
            "-f", "bestvideo+bestaudio/best",
            "--merge-output-format", "mp4",
            "-o", output_template,
            "--",
            target_url,
        ]
        run_command(command, "下载视频失败")
        print(f"\n下载完成！文件保存在: {output_dir}")
    except Exception as exc:
        print(f"\n错误: {exc}", file=sys.stderr)
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    from cli.guide import command_parser

    parser = command_parser('download')
    parser.add_argument("url", help="视频链接 (抖音分享链接或 B 站 URL)")
    parser.add_argument("-o", "--output", default=".", help="输出目录 (默认为当前目录)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    download_content(args.url, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
