"""Check independent CLI media steps without an external account or real video URL."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cli import download
from cli.extract_cmd import main as extract_main
from core.models import SubtitleLine
from platforms.base import ContentInfo, ContentItem


def test_download_json_reports_real_output_path(tmp_path, monkeypatch, capsys):
    out = tmp_path / '10% 媒体'
    file = out / '公开视频.mp4'
    url = 'https://example.org/clip.mp4'
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        assert command[-2:] == ['--', url]
        assert command[command.index('--print') + 1] == 'after_move:filepath'
        assert '10%% 媒体' in command[command.index('-o') + 1]
        file.write_bytes(b'media fixture')
        return subprocess.CompletedProcess(command, 0, stdout=str(file) + '\n')

    monkeypatch.setattr(download, 'extract_raw', lambda value: ContentItem('example', ContentInfo('视频'), value, url))
    monkeypatch.setattr(download, 'check_url_safety', lambda _: None)
    monkeypatch.setattr(download.subprocess, 'run', run)
    assert download.main([url, '--json', '-o', str(out)]) == 0
    result = capsys.readouterr()
    assert json.loads(result.out) == {'version': 1, 'ok': True, 'path': str(file)}
    assert len(calls) == 1


def test_download_json_never_claims_unavailable_media_was_saved(tmp_path, monkeypatch, capsys):
    from core.platform_errors import PlatformError

    def blocked(*_):
        raise PlatformError('login_required')

    monkeypatch.setattr(download, 'extract_raw', blocked)
    assert download.main(['https://example.org/post', '--json', '-o', str(tmp_path)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result['error']['code'] == 'login_required' and 'path' not in result
    assert not list(tmp_path.iterdir())


def test_extract_explicit_save_failure_retains_output(tmp_path, monkeypatch, capsys):
    url = 'https://example.org/article'
    item = ContentItem('example', ContentInfo('文章', content_type='article'), url,
                       transcript=[SubtitleLine(0, 0, '仍可读取原文。')])
    monkeypatch.setattr('platforms.extract_raw', lambda *a, **kw: item)
    assert extract_main([url, '--save', '--db-path', str(tmp_path)]) == 1
    out, err = capsys.readouterr()
    assert '仍可读取原文' in out and '无法保存到知识库' in err


def test_windows_redirected_errors_are_utf8_even_with_gbk_environment(tmp_path):
    result = subprocess.run([sys.executable, '-m', 'cli', 'transcribe', str(tmp_path / '不存在.mp4')],
                            env={**os.environ, 'PYTHONIOENCODING': 'gbk'}, capture_output=True, timeout=15)
    assert result.returncode == 1
    assert not result.stdout and '本地文件不存在' in result.stderr.decode('utf-8')


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='requires FFmpeg')
def test_frames_subprocess_on_synthetic_silent_video(tmp_path):
    clip = tmp_path / '本地样本.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=blue:s=160x96:r=12:d=4',
                    '-c:v', 'mpeg4', str(clip)], check=True, timeout=20)
    out = tmp_path / '抽帧目录'
    phase = subprocess.run([sys.executable, '-m', 'cli', 'frames', str(clip), '-o', str(out), '--count', '3'],
                           capture_output=True, check=True, timeout=30)
    data = json.loads(phase.stdout)
    assert data['ok'] and not data['partial'] and len(phase.stdout.splitlines()) == 1
    assert [f['time_seconds'] for f in data['frames']] == [0.6667, 2.0, 3.3333]
    for frame in data['frames']:
        file = Path(frame['path'])
        assert file.is_relative_to(out) and file.read_bytes().startswith(b'\xff\xd8')
    assert not (tmp_path / 'library.db').exists()
