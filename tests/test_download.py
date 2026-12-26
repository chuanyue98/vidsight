import json
import subprocess

import pytest

from cli import download
from core.platform_errors import PlatformError
from platforms.base import ContentInfo, ContentItem


@pytest.mark.parametrize('media_url', [None, 'https://cdn.example.com/clip.mp4'])
def test_modes_share_the_same_downloader(tmp_path, monkeypatch, capsys, media_url):
    url = 'https://example.com/video/123'
    target = media_url or url
    path = tmp_path / '片段.mp4'
    calls = []
    monkeypatch.setattr(download, 'extract_raw', lambda value: ContentItem('example', ContentInfo('视频'), value, media_url))
    monkeypatch.setattr(download, 'check_url_safety', lambda value: value == target or pytest.fail(value))

    def run(command, **kwargs):
        calls.append(command)
        assert command[-2:] == ['--', target]
        assert '--no-playlist' in command
        path.write_bytes(b'media')
        return subprocess.CompletedProcess(command, 0, stdout=str(path) + '\n')

    monkeypatch.setattr(download.subprocess, 'run', run)
    assert download.main([url, '-o', str(tmp_path)]) == 0
    assert str(path) in capsys.readouterr().out
    assert download.main([url, '-o', str(tmp_path), '--json']) == 0
    assert json.loads(capsys.readouterr().out)['path'] == str(path)
    assert len(calls) == 2 and calls[0] == calls[1]


@pytest.mark.parametrize('machine', [False, True])
def test_unavailable_source_stops_in_both_modes(tmp_path, monkeypatch, capsys, machine):
    def blocked(_):
        raise PlatformError('verification_required')

    monkeypatch.setattr(download, 'extract_raw', blocked)
    monkeypatch.setattr(download.subprocess, 'run', lambda *a, **kw: pytest.fail('must not try another downloader'))
    args = ['https://example.com/video/123', '-o', str(tmp_path)]
    assert download.main(args + (['--json'] if machine else [])) == 1
    output = capsys.readouterr()
    if machine:
        assert json.loads(output.out)['error']['code'] == 'verification_required'
    else:
        assert not output.out and '验证' in output.err
    assert not list(tmp_path.iterdir())


def test_missing_url_exits_with_error():
    with pytest.raises(SystemExit) as stopped:
        download.main([])
    assert stopped.value.code == 2
