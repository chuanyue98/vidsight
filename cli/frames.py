"""Local, timestamped screenshots for callers that cannot ingest video."""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from core.models import VideoSummaryError

_INPUT = ['-protocol_whitelist', 'file', '-format_whitelist', 'mov,matroska,webm,avi,mpegts,mpeg,flv,ogg']


def build_parser() -> argparse.ArgumentParser:
    from cli.guide import command_parser

    parser = command_parser('frames')
    parser.add_argument('file', help='已下载或用户提供的本地视频文件')
    parser.add_argument('-o', '--output', required=True, help='输出目录；每次执行写入独立子目录')
    parser.add_argument('--count', type=int, default=12, help='均匀抽取的画面数量（1 到 48）')
    parser.add_argument('--ocr', action='store_true', help='用本地 OCR 读取画面文字，不识别口播')
    return parser


def _sample(source: Path, output: Path, count: int, ocr: bool) -> dict:
    ffmpeg, ffprobe = shutil.which('ffmpeg'), shutil.which('ffprobe')
    if not ffmpeg or not ffprobe:
        raise VideoSummaryError('请先安装 FFmpeg 和 ffprobe。')
    probe = subprocess.run([ffprobe, '-v', 'error', *_INPUT, '-select_streams', 'V:0',
                            '-show_entries', 'stream=index,duration:format=duration', '-of', 'json', str(source)],
                           capture_output=True, check=True, timeout=20)
    meta = json.loads(probe.stdout)
    if not meta.get('streams'):
        raise VideoSummaryError('该文件没有可读取的视频轨。音频请用 transcribe。')
    stream_duration = meta['streams'][0].get('duration')
    duration = float(stream_duration if stream_duration not in (None, 'N/A') else meta.get('format', {}).get('duration', 0))
    if not math.isfinite(duration) or duration <= 0:
        raise VideoSummaryError('无法确定视频时长。')
    output.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='clip-', dir=output))
    frames = []
    try:
        for i in range(count):
            seconds = duration * (i + 0.5) / count
            path = folder / f'frame-{i + 1:03d}.jpg'
            proc = subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-ss', f'{seconds:.6f}',
                                   *_INPUT, '-i', str(source), '-map', '0:V:0', '-frames:v', '1',
                                   '-vf', "scale='min(1280,iw)':-2", '-q:v', '3', str(path)],
                                  capture_output=True, timeout=30)
            if proc.returncode or not path.is_file() or not path.stat().st_size:
                continue
            frame = {'path': str(path), 'time_seconds': round(seconds, 4)}
            if ocr:
                from core.ocr import ocr_image

                try:
                    frame['ocr_text'] = ocr_image(path)
                except (VideoSummaryError, OSError, RuntimeError):
                    frame['ocr_error'] = '画面 OCR 失败，仍可使用截图。'
            frames.append(frame)
        if not frames:
            raise VideoSummaryError('未取得任何截图，请检查视频格式和文件完整性。')
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return {'video_path': str(source), 'duration_seconds': duration, 'requested_frames': count,
            'partial': len(frames) != count, 'frames': frames}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        source = Path(args.file).expanduser().resolve()
        if not source.is_file() or not 1 <= args.count <= 48:
            payload = {'ok': False, 'error': {'code': 'invalid_input', 'message': '请传入本地视频，抽帧数量须为 1 到 48。'}}
            status = 2
        else:
            with redirect_stdout(sys.stderr):
                payload = {'ok': True, **_sample(source, Path(args.output).expanduser().resolve(), args.count, args.ocr)}
            status = 0
    except (VideoSummaryError, OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        status = 130 if isinstance(exc, KeyboardInterrupt) else 1
        message = str(exc) if isinstance(exc, VideoSummaryError) else (
            '已中断。' if status == 130 else '无法读取或写入视频帧，请检查文件、依赖和输出目录。'
        )
        payload = {'ok': False, 'error': {'code': 'interrupted' if status == 130 else 'frames_failed', 'message': message}}
    print(json.dumps({'version': 1, **payload}, ensure_ascii=False, allow_nan=False))
    return status
