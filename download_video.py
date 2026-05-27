#!/usr/bin/env python3
import argparse
import os
import sys
from pathlib import Path
from summarize_video import (
    is_douyin_url, 
    get_douyin_info, 
    parse_bilibili_url, 
    canonical_bilibili_url, 
    require_command, 
    run_command
)

def download_video(url: str, output_dir: str = "."):
    yt_dlp = require_command(
        "yt-dlp",
        "  ./install_local_deps.sh\n"
        "或手动执行: uv sync",
    )
    
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    
    # Template for output filename
    output_template = str(out_path / "%(title)s.%(ext)s")
    
    if is_douyin_url(url):
        print(f"正在解析抖音链接: {url}")
        info, play_url = get_douyin_info(url)
        print(f"发现视频: {info.title}")
        target_url = play_url
    else:
        try:
            video_id, requested_page = parse_bilibili_url(url)
            target_url = canonical_bilibili_url(video_id, requested_page)
            print(f"正在解析 B 站链接: {target_url}")
        except Exception:
            print(f"无法识别的链接，尝试直接交给 yt-dlp: {url}")
            target_url = url

    print("开始下载视频...")
    # -f "bestvideo+bestaudio/best" downloads the best quality available
    command = [
        yt_dlp,
        "--no-playlist",
        "-f", "bestvideo+bestaudio/best",
        "--merge-output-format", "mp4",
        "-o", output_template,
        target_url,
    ]
    
    try:
        run_command(command, "下载视频失败")
        print(f"\n下载完成！文件保存在: {output_dir}")
    except Exception as e:
        print(f"\n错误: {e}")
        sys.exit(1)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="独立视频下载工具 (支持抖音/B站)")
    parser.add_argument("url", help="视频链接 (抖音分享链接或 B 站 URL)")
    parser.add_argument("-o", "--output", default=".", help="输出目录 (默认为当前目录)")
    
    args = parser.parse_args()
    download_video(args.url, args.output)
