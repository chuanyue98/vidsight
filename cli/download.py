#!/usr/bin/env python3
import argparse
import sys
from pathlib import Path

from core import (
    run_command,
    yt_dlp_command,
)
from platforms import resolve_content


def download_content(url: str, output_dir: str = "."):
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    
    # Template for output filename
    output_template = str(out_path / "%(title)s.%(ext)s")
    
    try:
        content = resolve_content(url)
        print(f"正在解析 {content.platform} 链接: {content.source_url}")
        print(f"发现内容: {content.info.title}")
        target_url = content.media_url or content.source_url
    except Exception as e:
        print(f"无法识别的链接 ({e})，尝试直接交给 yt-dlp: {url}")
        target_url = url

    print("开始下载视频...")
    # -f "bestvideo+bestaudio/best" downloads the best quality available
    command = [
        *yt_dlp_command(),
        "--no-playlist",
        "-f", "bestvideo+bestaudio/best",
        "--merge-output-format", "mp4",
        "-o", output_template,
        "--",
        target_url,
    ]
    
    try:
        run_command(command, "下载视频失败")
        print(f"\n下载完成！文件保存在: {output_dir}")
    except Exception as e:
        print(f"\n错误: {e}")
        sys.exit(1)

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vidsight download", description="独立视频下载工具 (支持抖音/B站)")
    parser.add_argument("url", help="视频链接 (抖音分享链接或 B 站 URL)")
    parser.add_argument("-o", "--output", default=".", help="输出目录 (默认为当前目录)")

    args = parser.parse_args(argv)
    download_content(args.url, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
