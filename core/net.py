"""HTTP fetching, yt-dlp command construction, and media downloads."""

from __future__ import annotations

import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from core.models import VideoSummaryError
from core.textproc import normalize_url

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
PROJECT_DIR = Path(__file__).resolve().parent


def ytdlp_request_args(url: str, user_agent: str = USER_AGENT) -> list[str]:
    args = ["--user-agent", user_agent]
    if "bilibili.com" in url or "b23.tv" in url:
        args.extend(["--add-header", "Referer:https://www.bilibili.com/"])
    # douyinvod.com is the CDN host on signed play_addr URLs; it does not
    # contain the substring "douyin.com", so it needs naming here explicitly or
    # the media download goes out with no Referer at all.
    elif "douyin.com" in url or "douyinvod.com" in url:
        args.extend(["--add-header", "Referer:https://www.douyin.com/"])
    elif "x.com" in url or "twitter.com" in url:
        args.extend(["--add-header", "Referer:https://x.com/"])
    return args


def should_write_danmaku(url: str) -> bool:
    return "bilibili.com" in url or "b23.tv" in url


def build_ytdlp_download_command(
    url: str,
    *,
    output_template: str,
    format_selector: str,
    write_danmaku: bool = False,
) -> list[str]:
    command = [
        *yt_dlp_command(),
        "--no-playlist",
        *ytdlp_request_args(url),
        "-f",
        format_selector,
        "-o",
        output_template,
    ]
    if write_danmaku:
        command.extend(["--write-subs", "--sub-langs", "danmaku"])
    command.append(url)
    return command


def build_ytdlp_metadata_command(url: str, user_agent: str = USER_AGENT) -> list[str]:
    return [
        *yt_dlp_command(),
        "--dump-single-json",
        "--skip-download",
        "--no-playlist",
        *ytdlp_request_args(url, user_agent=user_agent),
        url,
    ]


def yt_dlp_command() -> list[str]:
    try:
        import yt_dlp  # noqa: F401
    except ImportError:
        return [
            require_command(
                "yt-dlp",
                "  ./install_local_deps.sh\n"
                "或手动执行: uv sync",
            )
        ]
    return [sys.executable, "-m", "yt_dlp"]


def require_command(name: str, install_hint: str) -> str:
    path = shutil.which(name)
    if path:
        return path
    # Windows venv: Scripts/ vs bin/
    venv_dir = PROJECT_DIR / ".venv"
    for subdir in ("bin", "Scripts"):
        venv_path = venv_dir / subdir / name
        if venv_path.exists():
            return str(venv_path)
    raise VideoSummaryError(f"缺少命令 `{name}`。\n安装参考:\n{install_hint}")


def fetch_text(url: str, referer: str | None = None, headers: dict[str, str] | None = None) -> str:
    # Reject non-HTTP schemes (e.g. file://) to avoid local file reads / SSRF.
    if not url.startswith(("http://", "https://")):
        raise VideoSummaryError(f"不支持的 URL 协议: {url}")
    all_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/json,text/plain,*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if referer:
        all_headers["Referer"] = referer
    if headers:
        all_headers.update(headers)

    request = urllib.request.Request(url, headers=all_headers)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = response.read()
            charset = response.headers.get_content_charset() or "utf-8"
            return data.decode(charset, errors="replace")
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"请求失败: HTTP {exc.code} {url}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"请求失败: {exc.reason} {url}") from exc


def run_command(command: list[str], error_prefix: str) -> None:
    try:
        subprocess.run(command, check=True)
    except subprocess.CalledProcessError as exc:
        raise VideoSummaryError(f"{error_prefix}，退出码 {exc.returncode}。") from exc


def download_audio(url: str, work_dir: Path) -> Path:
    url = normalize_url(url)
    output_template = str(work_dir / "audio.%(ext)s")
    command = build_ytdlp_download_command(
        url,
        output_template=output_template,
        format_selector="bestaudio/best",
    )
    run_command(command, "下载音频失败")

    candidates = [
        path
        for path in work_dir.glob("audio.*")
        if path.is_file() and path.suffix.lower() not in {".json", ".part", ".ytdl"}
    ]
    if not candidates:
        raise VideoSummaryError("yt-dlp 执行完成，但没有找到下载后的音频文件。")
    return max(candidates, key=lambda path: path.stat().st_size)


def download_video_and_audio(url: str, work_dir: Path) -> tuple[Path, Path]:
    """Download both video and audio for a URL in a single pass."""
    url = normalize_url(url)
    # Use different templates to avoid collisions
    video_template = str(work_dir / "video.%(ext)s")

    command = build_ytdlp_download_command(
        url,
        output_template=video_template,
        format_selector="bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4] / bv*+ba/b",
        write_danmaku=should_write_danmaku(url),
    )
    run_command(command, "下载视频失败")

    video_path = work_dir / "video.mp4"
    if not video_path.exists():
        # Fallback to check what was actually downloaded
        candidates = list(work_dir.glob("video.*"))
        if candidates:
            video_path = max(candidates, key=lambda p: p.stat().st_size)
        else:
            raise VideoSummaryError("未能找到下载的视频文件")

    # Extract audio from video if needed or use video as audio source (Faster-Whisper supports this)
    return video_path, video_path


MAX_IMAGE_DOWNLOAD_BYTES = 20 * 1024 * 1024  # 20MB, generous for a single note/cover image
_DOWNLOAD_CHUNK = 65536


def stream_download(
    url: str,
    dest: Path,
    *,
    headers: dict[str, str] | None = None,
    max_bytes: int = MAX_IMAGE_DOWNLOAD_BYTES,
    timeout: int = 30,
) -> None:
    """Download *url* to *dest* in chunks, raising VideoSummaryError if the
    response exceeds *max_bytes*. A huge or malicious response can't be pulled
    fully into memory/disk before the cap trips."""
    all_headers: dict[str, str] = {"User-Agent": USER_AGENT}
    if headers:
        all_headers.update(headers)
    req = urllib.request.Request(url, headers=all_headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = response.read(_DOWNLOAD_CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise VideoSummaryError(
                        f"下载内容超过 {max_bytes // 1024 // 1024}MB 大小限制: {url}"
                    )
                chunks.append(chunk)
            dest.write_bytes(b"".join(chunks))
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"下载失败: {exc}") from exc


def download_image(url: str, work_dir: Path, filename: str | None = None) -> Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    if filename is None:
        suffix = Path(urllib.parse.urlparse(url).path).suffix or ".jpg"
        filename = f"image_{hash(url) & 0xFFFFFFFFFFFFFFFF}{suffix}"
    dest = work_dir / filename
    stream_download(url, dest, timeout=30)
    return dest
