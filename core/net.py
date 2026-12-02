from __future__ import annotations

import contextlib
import http.client
import inspect
import ipaddress
import math
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from core.models import VideoSummaryError
from core.textproc import normalize_url

_ALLOWED_IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif"})
_DIRECT_AUDIO_SUFFIXES = frozenset({".mp3", ".m4a", ".aac", ".wav", ".ogg", ".opus", ".flac"})
_NON_VIDEO_SUFFIXES = frozenset({".xml", ".json", ".part", ".ytdl", ".srt", ".vtt", ".ass", ".jpg", ".jpeg", ".png", ".webp"})
_ORIG_URLOPEN = urllib.request.urlopen

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
PROJECT_DIR = Path(__file__).resolve().parents[1]

MAX_TEXT_FETCH_BYTES = 10 * 1024 * 1024  # 10MB limit for HTML/text fetch
MAX_AUDIO_DOWNLOAD_BYTES = 512 * 1024 * 1024  # 512MB safety cap for direct audio downloads

# Media downloads run in executor threads; before these limits a hung
# yt-dlp (dead CDN, stalled socket) occupied its thread forever. The
# total-time ceiling matches the agent job timeout; the streaming runner
# instead watches output, so a slow-but-progressing download is never
# killed for taking long.
DEFAULT_COMMAND_TIMEOUT_SECONDS = 1800.0
DEFAULT_STALL_TIMEOUT_SECONDS = 900.0

_PLATFORM_REFERERS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("bilibili.com", "b23.tv"), "https://www.bilibili.com/"),
    # douyinvod.com is the CDN host on signed play_addr URLs; it does not
    # contain the substring "douyin.com", so it needs naming here explicitly or
    # the media download goes out with no Referer at all.
    (("douyin.com", "douyinvod.com"), "https://www.douyin.com/"),
    (("x.com", "twitter.com"), "https://x.com/"),
    (("weibo.com", "weibo.cn", "weibocdn.com"), "https://weibo.com/"),
    (("xiaohongshu.com", "xhscdn.com"), "https://www.xiaohongshu.com/"),
    (("xiaoyuzhoufm.com",), "https://www.xiaoyuzhoufm.com/"),
    (("kuaishou.com",), "https://www.kuaishou.com/"),
    (("instagram.com",), "https://www.instagram.com/"),
    (("tiktok.com",), "https://www.tiktok.com/"),
)


def _referer_for_url(url: str) -> str | None:
    for domains, referer in _PLATFORM_REFERERS:
        if url_has_domain(url, *domains):
            return referer
    return None


def ytdlp_request_args(url: str, user_agent: str = USER_AGENT) -> list[str]:
    args = ["--user-agent", user_agent]
    referer = _referer_for_url(url)
    if referer:
        args.extend(["--add-header", f"Referer:{referer}"])
    if shutil.which("node") and not shutil.which("deno"):
        args.extend(["--js-runtimes", "node"])
    return args


def url_has_domain(url: str, *domains: str) -> bool:
    """Match HTTP(S) hostnames at DNS label boundaries, independently of ports."""
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        return parsed.scheme in ("http", "https") and any(
            host == domain or host.endswith("." + domain) for domain in domains
        )
    except ValueError:
        return False


def should_write_danmaku(url: str) -> bool:
    return url_has_domain(url, "bilibili.com", "b23.tv")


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
    # Windows venv: Scripts/ with .exe/.cmd vs POSIX bin/
    venv_dir = PROJECT_DIR / ".venv"
    candidates = (name, f"{name}.exe", f"{name}.cmd") if os.name == "nt" else (name,)
    for subdir in ("bin", "Scripts"):
        for candidate in candidates:
            venv_path = venv_dir / subdir / candidate
            if venv_path.exists():
                return str(venv_path)
    raise VideoSummaryError(f"缺少命令 `{name}`。\n安装参考:\n{install_hint}")


def is_private_or_local_host(hostname: str) -> bool:
    """Check whether a hostname is a loopback, private, or link-local address."""
    if not hostname:
        return True
    hostname = hostname.strip().lower()
    if hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0", "::"):
        return True
    try:
        ip = ipaddress.ip_address(hostname)
        return bool(
            ip.is_loopback
            or ip.is_private
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_unspecified
        )
    except ValueError:
        pass
    return False


def check_url_safety(url: str) -> None:
    # Validate syntax even when private networking is explicitly enabled.
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise VideoSummaryError(f"不支持的 URL 协议: {url}")
    try:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname
        parsed.port  # raises ValueError for malformed or out-of-range ports
    except ValueError as exc:
        raise VideoSummaryError(f"无效的 URL 地址: {url}") from exc
    if not host or any(char.isspace() for char in host):
        raise VideoSummaryError(f"无效的 URL 地址: {url}")
    if os.environ.get("VIDSIGHT_ALLOW_PRIVATE_NETWORK", "").lower() in ("1", "true", "yes"):
        return
    if is_private_or_local_host(host.rstrip(".")):
        raise VideoSummaryError(f"禁止访问本地或私有内网地址: {host}")


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate redirect targets for SSRF before connecting and strip sensitive headers cross-host."""

    def __init__(self, origin_host: str = "", *, cookie_domains: tuple[str, ...] = ()) -> None:
        super().__init__()
        self._origin_host = origin_host.lower()
        self._cookie_domains = tuple(d.lower() for d in cookie_domains if d)

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        target = urllib.parse.urljoin(req.full_url, newurl)
        check_url_safety(target)
        redirected = super().redirect_request(req, fp, code, msg, headers, target)
        if redirected is not None:
            if self._cookie_domains:
                strip_sensitive = not url_has_domain(target, *self._cookie_domains)
            else:
                orig_host = self._origin_host or (urllib.parse.urlparse(req.full_url).hostname or "").lower()
                new_host = (urllib.parse.urlparse(target).hostname or "").lower()
                strip_sensitive = new_host != orig_host
            if strip_sensitive:
                for hdr_dict in (redirected.headers, redirected.unredirected_hdrs):
                    for key in list(hdr_dict.keys()):
                        if key.lower() in ("cookie", "authorization"):
                            hdr_dict.pop(key, None)
        return redirected


def safe_urlopen(
    request: urllib.request.Request,
    timeout: float = 20,
    *,
    cookie_domains: tuple[str, ...] = (),
) -> Any:
    """Open *request* with pre-redirect SSRF validation when urlopen is unpatched."""
    if urllib.request.urlopen is not _ORIG_URLOPEN:
        return urllib.request.urlopen(request, timeout=timeout)
    origin_host = urllib.parse.urlparse(request.full_url).hostname or ""
    opener = urllib.request.build_opener(
        SafeRedirectHandler(origin_host, cookie_domains=cookie_domains)
    )
    return opener.open(request, timeout=timeout)


def decode_text_bytes(data: bytes, charset: str | None = "utf-8") -> str:
    encoding = (charset or "utf-8").strip() or "utf-8"
    try:
        return data.decode(encoding, errors="replace")
    except LookupError:
        # Registered transform codecs are not necessarily text encodings.
        return data.decode("utf-8", errors="replace")


def read_limited_response_bytes(
    response: Any,
    url: str,
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
) -> bytes:
    read_fn = response.read
    try:
        params = [
            p for p in inspect.signature(read_fn).parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        has_varargs = any(
            p.kind == inspect.Parameter.VAR_POSITIONAL
            for p in inspect.signature(read_fn).parameters.values()
        )
        accepts_size = has_varargs or len(params) >= 1
    except (ValueError, TypeError):
        accepts_size = True
    data = read_fn(max_bytes + 1) if accepts_size else read_fn()
    if len(data) > max_bytes:
        raise VideoSummaryError(f"响应内容超过 {max_bytes // 1024 // 1024}MB 大小限制: {url}")
    return data


def sanitize_image_suffix(url: str) -> str:
    """Return a safe lowercase image extension for *url*, stripping CDN params."""
    raw_path = urllib.parse.urlparse(url).path.split("!", 1)[0]
    suffix = Path(raw_path).suffix.lower()
    return suffix if suffix in _ALLOWED_IMAGE_SUFFIXES else ".jpg"


def _decompress_bounded(data: bytes, wbits: int, max_bytes: int, url: str) -> bytes:
    decompressor = zlib.decompressobj(wbits)
    head = decompressor.decompress(data, max_bytes + 1)
    remaining = max(0, max_bytes + 1 - len(head))
    tail = decompressor.flush(remaining) if remaining else b""
    out = head + tail
    if len(out) > max_bytes or decompressor.unconsumed_tail:
        raise VideoSummaryError(f"响应内容超过 {max_bytes // 1024 // 1024}MB 大小限制: {url}")
    return out


def decompress_bytes(
    data: bytes,
    content_encoding: str | None,
    *,
    url: str = "",
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
) -> bytes:
    """Safely decompress gzip/x-gzip/deflate response bodies within *max_bytes*."""
    encoding = (content_encoding or "").lower().strip() if isinstance(content_encoding, str) else ""
    if encoding in ("gzip", "x-gzip"):
        try:
            return _decompress_bounded(data, 16 + zlib.MAX_WBITS, max_bytes, url)
        except zlib.error as exc:
            raise VideoSummaryError(f"响应解压失败: {url}") from exc
    if encoding == "deflate":
        try:
            return _decompress_bounded(data, zlib.MAX_WBITS, max_bytes, url)
        except zlib.error:
            try:
                return _decompress_bounded(data, -zlib.MAX_WBITS, max_bytes, url)
            except zlib.error as exc:
                raise VideoSummaryError(f"响应解压失败: {url}") from exc
    if encoding == "" and data[:2] == b"\x1f\x8b":
        try:
            return _decompress_bounded(data, 16 + zlib.MAX_WBITS, max_bytes, url)
        except zlib.error:
            pass
    return data


def _extract_response_final_url(response: Any, fallback_url: str) -> str:
    geturl = getattr(response, "geturl", None)
    raw_final = geturl() if callable(geturl) else fallback_url
    final_url = raw_final if isinstance(raw_final, str) and raw_final else fallback_url
    check_url_safety(final_url)
    return final_url


def fetch_text(
    url: str,
    referer: str | None = None,
    headers: dict[str, str] | None = None,
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
) -> str:
    check_url_safety(url)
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
        with safe_urlopen(request, timeout=20) as response:
            final_url = _extract_response_final_url(response, url)
            data = read_limited_response_bytes(response, final_url, max_bytes=max_bytes)
            resp_headers = getattr(response, "headers", None)
            get_hdr = getattr(resp_headers, "get", None)
            raw_enc = (get_hdr("Content-Encoding") or get_hdr("content-encoding")) if callable(get_hdr) else None
            data = decompress_bytes(data, raw_enc if isinstance(raw_enc, str) else None, url=final_url, max_bytes=max_bytes)
            get_cs = getattr(resp_headers, "get_content_charset", None)
            cs = get_cs() if callable(get_cs) else None
            charset = cs if isinstance(cs, str) and cs else "utf-8"
            return decode_text_bytes(data, charset)
    except VideoSummaryError:
        raise
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"请求失败: HTTP {exc.code} {url}") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"请求失败: {exc.reason} {url}") from exc
    except (TimeoutError, http.client.HTTPException, OSError) as exc:
        raise VideoSummaryError(f"请求失败: {exc} {url}") from exc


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


def run_command_with_stall_timeout(
    command: list[str],
    error_prefix: str,
    timeout: float = DEFAULT_STALL_TIMEOUT_SECONDS,
) -> None:
    return run_command_with_progress(
        command,
        error_prefix,
        progress_callback=lambda *_: None,
        stall_timeout=timeout,
    )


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
    if len(parts) < 4 or parts[0] != DOWNLOAD_PROGRESS_PREFIX:
        return None

    def number(raw: str) -> float | None:
        try:
            value = float(raw)
        except ValueError:
            return None
        return value if math.isfinite(value) and value >= 0 else None

    downloaded = number(parts[1])
    # total_bytes is exact but absent on streamed formats; fall back to the
    # estimate so the bar still moves.
    total = number(parts[2]) or number(parts[3])
    if downloaded is None or not total:
        return None
    return downloaded, total


def _close_pipe(pipe: Any) -> None:
    close_fn = getattr(pipe, "close", None)
    if callable(close_fn):
        with contextlib.suppress(OSError, ValueError):
            close_fn()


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
            encoding="utf-8",
            errors="replace",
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
    stall_error = f"{error_prefix}，进程超过 {int(stall_timeout)} 秒无输出，已终止。"
    try:
        while True:
            try:
                line = line_q.get(timeout=stall_timeout)
            except queue.Empty:
                raise VideoSummaryError(stall_error) from None
            if line is None:
                # The child can close its output before exiting. Apply the
                # same bound to reaping it rather than waiting indefinitely.
                try:
                    process.wait(timeout=stall_timeout)
                except subprocess.TimeoutExpired:
                    raise VideoSummaryError(stall_error) from None
                break
            parsed = parse_download_progress(line.strip())
            if parsed:
                progress_callback(*parsed)
    except BaseException:
        with contextlib.suppress(OSError):
            process.kill()
        process.wait()
        raise
    finally:
        feeder.join(timeout=1.0)
        # Closing a buffered pipe while another thread is in read() can
        # itself block (e.g. a child process inherited the write end).
        if not feeder.is_alive():
            _close_pipe(process.stdout)
    if process.returncode != 0:
        raise VideoSummaryError(f"{error_prefix}，退出码 {process.returncode}。")


def _try_direct_audio_download(
    url: str,
    work_dir: Path,
    progress_callback: Callable[[float, float], None] | None = None,
) -> Path | None:
    """Fast path for direct audio URLs; returns None to let callers fall back to yt-dlp."""
    suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
    if suffix not in _DIRECT_AUDIO_SUFFIXES:
        return None

    headers: dict[str, str] = {"User-Agent": USER_AGENT}
    referer = _referer_for_url(url)
    if referer:
        headers["Referer"] = referer

    work_dir.mkdir(parents=True, exist_ok=True)
    dest = work_dir / f"audio{suffix}"
    partial: Path | None = None
    req = urllib.request.Request(url, headers=headers)
    try:
        with safe_urlopen(req, timeout=10) as response:
            geturl = getattr(response, "geturl", None)
            raw_final = geturl() if callable(geturl) else url
            final_url = raw_final if isinstance(raw_final, str) and raw_final else url
            # Never pass an SSRF-unsafe redirect target to the yt-dlp fallback.
            check_url_safety(final_url)

            resp_headers = getattr(response, "headers", None)
            content_type = ""
            total_bytes = 0.0
            get_hdr = getattr(resp_headers, "get", None)
            if callable(get_hdr):
                raw_ct = get_hdr("Content-Type") or get_hdr("content-type") or ""
                if isinstance(raw_ct, str):
                    content_type = raw_ct.lower().split(";", 1)[0].strip()
                raw_len = get_hdr("Content-Length") or get_hdr("content-length") or ""
                if isinstance(raw_len, (str, int)):
                    try:
                        total_bytes = float(raw_len)
                    except ValueError:
                        total_bytes = 0.0
            if content_type.startswith("text/") or content_type in (
                "application/json",
                "application/xhtml+xml",
            ):
                return None
            if total_bytes > MAX_AUDIO_DOWNLOAD_BYTES:
                raise VideoSummaryError(
                    f"音频文件超过 {MAX_AUDIO_DOWNLOAD_BYTES // 1024 // 1024}MB 大小限制: {url}"
                )

            with tempfile.NamedTemporaryFile(
                dir=work_dir, prefix=".audio.", suffix=".part", delete=False
            ) as handle:
                partial = Path(handle.name)
                downloaded = 0
                while chunk := response.read(_DOWNLOAD_CHUNK):
                    downloaded += len(chunk)
                    if downloaded > MAX_AUDIO_DOWNLOAD_BYTES:
                        raise VideoSummaryError(
                            f"音频文件超过 {MAX_AUDIO_DOWNLOAD_BYTES // 1024 // 1024}MB 大小限制: {url}"
                        )
                    handle.write(chunk)
                    if progress_callback is not None and total_bytes > 0:
                        progress_callback(float(downloaded), total_bytes)

            if downloaded <= 0:
                return None
            partial.replace(dest)
            return dest
    except VideoSummaryError:
        raise
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError):
        return None
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)


def download_audio(
    url: str,
    work_dir: Path,
    progress_callback: Callable[[float, float], None] | None = None,
) -> Path:
    if not url or not url.strip():
        raise VideoSummaryError("URL 不能为空")
    url = normalize_url(url)
    check_url_safety(url)
    direct = _try_direct_audio_download(url, work_dir, progress_callback=progress_callback)
    if direct is not None:
        return direct
    output_template = str(work_dir / "audio.%(ext)s")
    command = build_ytdlp_download_command(
        url,
        output_template=output_template,
        format_selector="bestaudio/best",
    )
    if progress_callback is None:
        run_command_with_stall_timeout(command, "下载音频失败")
    else:
        # The command ends with ["--", url]; options must go before the "--".
        command = [
            *command[:-2],
            "--newline",
            "--progress-template",
            DOWNLOAD_PROGRESS_TEMPLATE,
            *command[-2:],
        ]
        run_command_with_progress(command, "下载音频失败", progress_callback)

    candidate_paths: set[Path] = set()
    for pattern in (
        "audio.*",
        "*.m4a",
        "*.mp3",
        "*.webm",
        "*.opus",
        "*.wav",
        "*.aac",
        "*.flac",
        "*.ogg",
    ):
        candidate_paths.update(work_dir.glob(pattern))
    candidates = [
        path
        for path in candidate_paths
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
    if not url or not url.strip():
        raise VideoSummaryError("URL 不能为空")
    url = normalize_url(url)
    check_url_safety(url)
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
        # Fallback to check what was actually downloaded, skipping sidecars
        candidates = [
            p for p in work_dir.glob("video.*")
            if p.suffix.lower() not in _NON_VIDEO_SUFFIXES
        ]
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
    check_url_safety(url)
    all_headers: dict[str, str] = {"User-Agent": USER_AGENT}
    if headers:
        all_headers.update(headers)
    req = urllib.request.Request(url, headers=all_headers)
    partial: Path | None = None
    try:
        with safe_urlopen(req, timeout=timeout) as response:
            final_url = _extract_response_final_url(response, url)
            with tempfile.NamedTemporaryFile(
                dir=dest.parent, prefix=f".{dest.name}.", suffix=".part", delete=False
            ) as handle:
                partial = Path(handle.name)
                total = 0
                while chunk := response.read(_DOWNLOAD_CHUNK):
                    total += len(chunk)
                    if total > max_bytes:
                        raise VideoSummaryError(
                            f"下载内容超过 {max_bytes // 1024 // 1024}MB 大小限制: {final_url}"
                        )
                    handle.write(chunk)
            partial.replace(dest)
    except VideoSummaryError:
        raise
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError) as exc:
        raise VideoSummaryError(f"下载失败: {exc}") from exc
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)


def download_image(url: str, work_dir: Path, filename: str | None = None) -> Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    if filename is None:
        suffix = sanitize_image_suffix(url)
        filename = f"image_{hash(url) & 0xFFFFFFFFFFFFFFFF}{suffix}"
    dest = work_dir / filename
    stream_download(url, dest, timeout=30)
    return dest


def download_images_concurrent(
    urls: list[str],
    work_dir: Path,
    max_workers: int = 4,
    referer: str | None = None,
    headers: dict[str, str] | None = None,
    raise_on_error: bool = False,
) -> list[Path]:
    """Download multiple images concurrently into work_dir, preserving URL order."""
    work_dir.mkdir(parents=True, exist_ok=True)
    if not urls:
        return []

    req_headers: dict[str, str] | None = None
    if headers or referer:
        req_headers = dict(headers or {})
        if referer and "Referer" not in req_headers and "referer" not in req_headers:
            req_headers["Referer"] = referer
    dest_map: dict[int, Path] = {}

    def _task(idx: int, img_url: str) -> tuple[int, Path | None]:
        suffix = sanitize_image_suffix(img_url)
        filename = f"image_{idx:03d}_{hash(img_url) & 0xFFFFFFFF}{suffix}"
        dest = work_dir / filename
        try:
            stream_download(img_url, dest, headers=req_headers, timeout=30)
            return idx, dest
        except Exception:
            if raise_on_error:
                raise
            return idx, None

    workers = min(max_workers, len(urls))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_task, i, u) for i, u in enumerate(urls)]
        for fut in as_completed(futures):
            idx, path = fut.result()
            if path is not None:
                dest_map[idx] = path

    return [dest_map[i] for i in sorted(dest_map.keys())]
