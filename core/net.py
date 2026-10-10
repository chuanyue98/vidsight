"""HTTP fetching, yt-dlp command construction, and media downloads."""

from __future__ import annotations

import queue
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from core.models import VideoSummaryError
from core.textproc import normalize_url

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
PROJECT_DIR = Path(__file__).resolve().parent

# Media downloads run in executor threads; before these limits a hung
# yt-dlp (dead CDN, stalled socket) occupied its thread forever. The
# total-time ceiling matches the agent job timeout; the streaming runner
# instead watches output, so a slow-but-progressing download is never
# killed for taking long.
DEFAULT_COMMAND_TIMEOUT_SECONDS = 1800.0
DEFAULT_STALL_TIMEOUT_SECONDS = 900.0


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
    # "--" ends option parsing so a URL starting with "-" can't be read as a flag.
    command.extend(["--", url])
    return command


def build_ytdlp_metadata_command(url: str, user_agent: str = USER_AGENT) -> list[str]:
    return [
        *yt_dlp_command(),
        "--dump-single-json",
        "--skip-download",
        "--no-playlist",
        *ytdlp_request_args(url, user_agent=user_agent),
        "--",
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


def run_command(
    command: list[str],
    error_prefix: str,
    timeout: float = DEFAULT_COMMAND_TIMEOUT_SECONDS,
) -> None:
    try:
        subprocess.run(command, check=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise VideoSummaryError(f"{error_prefix}，超时（{int(timeout)} 秒）已终止进程。") from None
    except subprocess.CalledProcessError as exc:
        raise VideoSummaryError(f"{error_prefix}，退出码 {exc.returncode}。") from exc


# yt-dlp's own progress lines are meant for a terminal (carriage returns, human
# units). `--progress-template` makes it emit one machine-readable line per
# update instead, which is what lets the UI show a real download percentage
# rather than sitting silent for the whole transfer.
DOWNLOAD_PROGRESS_PREFIX = "VSDLPROGRESS"
DOWNLOAD_PROGRESS_TEMPLATE = (
    f"{DOWNLOAD_PROGRESS_PREFIX} %(progress.downloaded_bytes)s "
    "%(progress.total_bytes)s %(progress.total_bytes_estimate)s"
)


def parse_download_progress(line: str) -> tuple[float, float] | None:
    """Parse one templated yt-dlp progress line into ``(downloaded, total)``.

    Returns None for any other output, and for updates with no known total
    (yt-dlp writes "NA" before the size is known) since a bar needs a total.
    """
    if not line.startswith(DOWNLOAD_PROGRESS_PREFIX):
        return None
    parts = line.split()
    if len(parts) < 4:
        return None

    def number(raw: str) -> float:
        try:
            return float(raw)
        except ValueError:
            return 0.0

    downloaded = number(parts[1])
    # total_bytes is exact but absent on streamed formats; fall back to the
    # estimate so the bar still moves.
    total = number(parts[2]) or number(parts[3])
    if total <= 0:
        return None
    return downloaded, total


def run_command_with_progress(
    command: list[str],
    error_prefix: str,
    progress_callback: Callable[[float, float], None],
    stall_timeout: float = DEFAULT_STALL_TIMEOUT_SECONDS,
) -> None:
    """Run *command*, feeding parsed download progress to *progress_callback*.

    The child is killed when it has produced no output for *stall_timeout*
    seconds (hung transfer); total runtime is unbounded while lines keep
    coming, so slow-but-active downloads are never interrupted.
    """
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
    except OSError as exc:
        raise VideoSummaryError(f"{error_prefix}: {exc}") from exc

    line_q: queue.Queue = queue.Queue()

    def _feed() -> None:
        try:
            for line in process.stdout or ():
                line_q.put(line)
        except Exception:
            pass
        finally:
            line_q.put(None)

    feeder = threading.Thread(target=_feed, name="run-command-progress", daemon=True)
    feeder.start()

    # No `with process:` here on purpose: Popen.__exit__ waits for the child,
    # so an exception escaping the loop (raising callback) would block on a
    # still-downloading child before reaching our handler. We kill explicitly
    # on every non-happy path instead.
    stalled = False
    try:
        while True:
            try:
                line = line_q.get(timeout=stall_timeout)
            except queue.Empty:
                stalled = True
                break
            if line is None:
                break
            parsed = parse_download_progress(line.strip())
            if parsed:
                progress_callback(*parsed)
    except BaseException:
        try:
            process.kill()
        except OSError:
            pass
        raise
    if stalled:
        try:
            process.kill()
        except OSError:
            pass
        raise VideoSummaryError(
            f"{error_prefix}，进程超过 {int(stall_timeout)} 秒无输出，已终止。"
        )
    # Normal completion: reap the child for its exit status (no `with`
    # statement anymore, see above).
    process.wait()
    if process.returncode != 0:
        raise VideoSummaryError(f"{error_prefix}，退出码 {process.returncode}。")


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


def download_video_and_audio(
    url: str,
    work_dir: Path,
    progress_callback: Callable[[float, float], None] | None = None,
) -> tuple[Path, Path]:
    """Download both video and audio for a URL in a single pass.

    Passing *progress_callback* switches to the streaming runner so the caller
    can report transfer progress; without it the download stays silent and
    behaves exactly as before.
    """
    url = normalize_url(url)
    # Use different templates to avoid collisions
    video_template = str(work_dir / "video.%(ext)s")

    command = build_ytdlp_download_command(
        url,
        output_template=video_template,
        format_selector="bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4] / bv*+ba/b",
        write_danmaku=should_write_danmaku(url),
    )
    if progress_callback is None:
        run_command(command, "下载视频失败")
    else:
        # The command ends with ["--", url]; options must go before the "--".
        command = [
            *command[:-2],
            "--newline",
            "--progress-template",
            DOWNLOAD_PROGRESS_TEMPLATE,
            *command[-2:],
        ]
        run_command_with_progress(command, "下载视频失败", progress_callback)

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
