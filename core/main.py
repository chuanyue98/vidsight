#!/usr/bin/env python3
"""Summarize video content from a Bilibili URL.

The tool prefers official subtitle data when available. It intentionally uses
only the Python standard library so it can run in a fresh environment.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import os
import shutil
import re
import subprocess
import sys
import tempfile
import textwrap
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

from core.models import MissingSubtitleError, SubtitleLine, VideoInfo, VideoSummaryError

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
PROJECT_DIR = Path(__file__).resolve().parent

STOPWORDS = {
    "一个",
    "一些",
    "这个",
    "那个",
    "这些",
    "那些",
    "我们",
    "你们",
    "他们",
    "它们",
    "自己",
    "就是",
    "然后",
    "因为",
    "所以",
    "但是",
    "如果",
    "还是",
    "可以",
    "可能",
    "应该",
    "其实",
    "比较",
    "非常",
    "进行",
    "通过",
    "对于",
    "关于",
    "以及",
    "或者",
    "没有",
    "不是",
    "什么",
    "这样",
    "这种",
    "时候",
    "今天",
    "大家",
}

_WHISPER_MODELS: dict[tuple[str, str, str], Any] = {}
_WHISPER_MODELS_LOCK = threading.Lock()


def ytdlp_request_args(url: str, user_agent: str = USER_AGENT) -> list[str]:
    args = ["--user-agent", user_agent]
    if "bilibili.com" in url or "b23.tv" in url:
        args.extend(["--add-header", "Referer:https://www.bilibili.com/"])
    elif "douyin.com" in url:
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


def fetch_text(url: str, referer: str | None = None, headers: dict[str, str] | None = None) -> str:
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


def extract_initial_state(page_html: str) -> dict[str, Any]:
    match = re.search(
        r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*;\s*\(function\(\)",
        page_html,
        flags=re.S,
    )
    if not match:
        raise VideoSummaryError("未能解析 B 站页面信息，页面结构可能已变化。")
    return json.loads(match.group(1))


def choose_page(pages: list[dict[str, Any]], requested_page: int | None) -> dict[str, Any]:
    if not pages:
        raise VideoSummaryError("未找到视频分 P 信息。")
    if requested_page is None:
        return pages[0]
    for page in pages:
        if int(page.get("page", 0)) == requested_page:
            return page
    raise VideoSummaryError(f"未找到第 {requested_page} P。")


def normalize_url(url: str) -> str:
    """Accept URLs copied from shells where query characters were escaped, 
    or raw share text containing a URL."""
    url = url.strip()
    
    # 尝试从复杂的分享文本中提取真正的 URL (以 http 开头，直到空格或中文结束)
    match = re.search(r'https?://[^\s\u4e00-\u9fa5]+', url)
    if match:
        url = match.group(0)

    # 处理从终端复制时可能带有的反斜杠转义
    url = re.sub(r"\\([?&=/#:])", r"\1", url)
    return url


def canonical_bilibili_url(video_id: str, requested_page: int | None) -> str:
    url = f"https://www.bilibili.com/video/{video_id}/"
    if requested_page is not None:
        url += "?" + urllib.parse.urlencode({"p": requested_page})
    return url


def parse_bilibili_url(url: str) -> tuple[str, int | None]:
    url = normalize_url(url)
    parsed = urllib.parse.urlparse(url)
    query = urllib.parse.parse_qs(parsed.query)
    requested_page = None
    if "p" in query and query["p"]:
        try:
            requested_page = int(query["p"][0])
        except ValueError:
            pass

    match = re.search(r"/video/(BV[a-zA-Z0-9]+|av\d+)", parsed.path)
    if not match:
        raise VideoSummaryError("当前只支持形如 https://www.bilibili.com/video/BV... 的链接。")
    return match.group(1), requested_page


def is_douyin_url(url: str) -> bool:
    return "douyin.com" in url


def get_douyin_info(url: str) -> tuple[VideoInfo, str]:
    # Resolve short URL and get video page content
    headers = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 13_2_3 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/13.0.3 Mobile/15E148 Safari/604.1"}
    
    # Resolve short URL if needed
    if "v.douyin.com" in url:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            url = resp.geturl()

    content = fetch_text(url, headers=headers)
    
    # Try to find window._ROUTER_DATA
    start_marker = 'window._ROUTER_DATA = '
    if start_marker not in content:
        raise VideoSummaryError("未能解析抖音页面信息（未找到 _ROUTER_DATA）。")
    
    start_idx = content.find(start_marker) + len(start_marker)
    end_script = content.find('</script>', start_idx)
    if end_script == -1:
        raise VideoSummaryError("未能解析抖音页面信息（未找到结束标签）。")
    
    json_str = content[start_idx:end_script].strip()
    if json_str.endswith(';'):
        json_str = json_str[:-1]
    
    try:
        data = json.loads(json_str)
        loader_data = data.get('loaderData', {})
        for key, val in loader_data.items():
            if 'video' in key and isinstance(val, dict):
                video_info_res = val.get('videoInfoRes', {})
                item_list = video_info_res.get('item_list', [])
                if item_list:
                    item = item_list[0]
                    video_data = item.get('video', {})
                    play_addr = video_data.get('play_addr', {})
                    url_list = play_addr.get('url_list', [])
                    
                    if not url_list:
                        raise VideoSummaryError("未能获取抖音视频播放地址。")
                    
                    play_url = url_list[0]
                    # Convert to no-watermark version if possible (optional)
                    # play_url = play_url.replace("/playwm/", "/play/")
                    
                    cover_url = None
                    cover_data = video_data.get("cover") or video_data.get("origin_cover") or {}
                    cover_url_list = cover_data.get("url_list") or []
                    if cover_url_list:
                        cover_url = cover_url_list[0]

                    duration_ms = video_data.get("duration") or 0
                    duration_sec = duration_ms // 1000 if duration_ms > 0 else None

                    info = VideoInfo(
                        title=html.unescape(item.get('desc') or "抖音视频"),
                        bvid=item.get('aweme_id', 'douyin'),
                        aid=None,
                        cid=0,
                        owner=item.get('author', {}).get('nickname'),
                        description=item.get('desc'),
                        embed_url=play_url,
                        pic=cover_url,
                        duration=duration_sec
                    )
                    return info, play_url
    except Exception as e:
        raise VideoSummaryError(f"解析抖音 JSON 失败: {e}")

    raise VideoSummaryError("未能从抖音页面中提取视频信息。")


def get_bilibili_info(video_id: str, requested_page: int | None) -> VideoInfo:
    params = {"bvid": video_id}
    if video_id.lower().startswith("av"):
        params = {"aid": video_id[2:]}
    api = "https://api.bilibili.com/x/web-interface/view?" + urllib.parse.urlencode(params)
    payload = json.loads(fetch_text(api, referer="https://www.bilibili.com/"))
    if payload.get("code") != 0:
        raise VideoSummaryError(f"视频信息接口返回错误: {payload.get('message') or payload.get('code')}")

    video = payload.get("data") or {}
    pages = video.get("pages") or []
    page = choose_page(pages, requested_page)

    bvid = video.get("bvid") or video_id
    owner = None
    if isinstance(video.get("owner"), dict):
        owner = video["owner"].get("name")

    return VideoInfo(
        title=html.unescape(video.get("title") or "未命名视频"),
        bvid=bvid,
        aid=video.get("aid"),
        cid=int(page["cid"]),
        page_no=int(page.get("page") or 1),
        page_title=html.unescape(page.get("part") or "") or None,
        owner=owner,
        description=html.unescape(video.get("desc") or "") or None,
        pic=video.get("pic"),
        duration=page.get("duration") or video.get("duration")
    )


def get_subtitle_url(info: VideoInfo) -> str:
    api = "https://api.bilibili.com/x/player/v2?" + urllib.parse.urlencode(
        {"bvid": info.bvid, "cid": info.cid}
    )
    payload = json.loads(fetch_text(api, referer=f"https://www.bilibili.com/video/{info.bvid}"))
    if payload.get("code") != 0:
        raise VideoSummaryError(f"字幕接口返回错误: {payload.get('message') or payload.get('code')}")

    subtitles = (((payload.get("data") or {}).get("subtitle") or {}).get("subtitles") or [])
    if not subtitles:
        raise MissingSubtitleError("该视频没有公开字幕。")

    preferred = None
    for subtitle in subtitles:
        lan = str(subtitle.get("lan") or "").lower()
        if lan in {"zh-cn", "zh-hans", "ai-zh"}:
            preferred = subtitle
            break
    preferred = preferred or subtitles[0]
    subtitle_url = preferred.get("subtitle_url")
    if not subtitle_url:
        raise VideoSummaryError("字幕列表存在，但没有可下载的字幕地址。")
    if subtitle_url.startswith("//"):
        subtitle_url = "https:" + subtitle_url
    return subtitle_url


def load_bilibili_subtitles(info: VideoInfo) -> list[SubtitleLine]:
    subtitle_url = get_subtitle_url(info)
    payload = json.loads(fetch_text(subtitle_url, referer=f"https://www.bilibili.com/video/{info.bvid}"))
    lines = []
    for item in payload.get("body") or []:
        text = clean_text(str(item.get("content") or ""))
        if text:
            lines.append(
                SubtitleLine(
                    start=float(item.get("from") or 0),
                    end=float(item.get("to") or 0),
                    text=text,
                )
            )
    if not lines:
        raise VideoSummaryError("字幕文件为空。")
    return lines


def video_embed_url(info: VideoInfo) -> str:
    if info.embed_url:
        return info.embed_url
    query = urllib.parse.urlencode({"bvid": info.bvid, "page": max(1, info.page_no)})
    return f"https://player.bilibili.com/player.html?{query}"


def transcript_lines_to_text(lines: list[SubtitleLine]) -> str:
    return "\n".join(line.text for line in lines).strip()


def transcript_lines_to_timestamped_text(lines: list[SubtitleLine]) -> str:
    rendered = []
    for line in lines:
        if line.start or line.end:
            rendered.append(f"[{format_time(line.start)}-{format_time(line.end)}] {line.text}")
        else:
            rendered.append(line.text)
    return "\n".join(rendered).strip()


def clean_text(value: str) -> str:
    value = html.unescape(value)
    value = re.sub(r"<[^>]+>", "", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def load_transcript_file(path: str) -> list[SubtitleLine]:
    with open(path, "r", encoding="utf-8") as handle:
        text = clean_text(handle.read())
    if not text:
        raise VideoSummaryError("转写文本为空。")
    return [SubtitleLine(start=0, end=0, text=text)]


def require_command(name: str, install_hint: str) -> str:
    path = shutil.which(name)
    if path:
        return path
    venv_path = PROJECT_DIR / ".venv" / "bin" / name
    if venv_path.exists():
        return str(venv_path)
    raise VideoSummaryError(f"缺少命令 `{name}`。\n安装参考:\n{install_hint}")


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


def archive_content(
    url: str,
    platform: str,
    external_id: str,
    images: list[str] | None = None,
    archive_base_dir: Path | None = None,
    existing_video: Path | None = None
) -> dict[str, Any]:
    """Archive original content (video, danmaku, images)."""
    url = normalize_url(url)
    # 安全检查：对 external_id 进行脱敏处理，防止目录穿越
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(external_id))
    if not safe_id:
        safe_id = "unknown"

    if archive_base_dir is None:
        # 默认使用项目根目录下的数据目录；URL 仍保持 /static/archives/...
        project_root = Path(__file__).resolve().parent.parent
        configured_dir = os.environ.get("VIDSIGHT_ARCHIVE_DIR")
        archive_base_dir = Path(configured_dir).expanduser() if configured_dir else project_root / "data" / "archives"
        if not archive_base_dir.is_absolute():
            archive_base_dir = project_root / archive_base_dir

    archive_dir = archive_base_dir / safe_id
    archive_dir.mkdir(parents=True, exist_ok=True)
    results = {"files": [], "platform": platform}

    # 1. 下载视频 (Bilibili/Douyin/etc via yt-dlp)
    should_archive_video = platform in ("bilibili", "douyin", "ytdlp") or (
        platform == "twitter" and existing_video and existing_video.exists()
    )
    if should_archive_video:
        video_out = archive_dir / "video.mp4"
        if not video_out.exists():
            if existing_video and existing_video.exists():
                shutil.copy2(existing_video, video_out)
                # If there are subtitles/danmaku in the existing dir, copy them too
                existing_dir = existing_video.parent
                for subs in existing_dir.glob("*.danmaku.xml"):
                    shutil.copy2(subs, archive_dir / subs.name)
            else:
                command = build_ytdlp_download_command(
                    url,
                    output_template=str(video_out),
                    format_selector="bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4] / bv*+ba/b",
                    write_danmaku=should_write_danmaku(url),
                )
                run_command(command, "归档视频失败")

            if video_out.exists():
                results["files"].append({"type": "video", "path": f"/static/archives/{safe_id}/video.mp4"})
                # 检查弹幕
                danmaku_file = archive_dir / "video.zh-Hans.danmaku.xml"
                if not danmaku_file.exists():
                        danmaku_file = archive_dir / "video.danmaku.xml"
                if danmaku_file.exists():
                    results["files"].append({"type": "danmaku", "path": f"/static/archives/{safe_id}/{danmaku_file.name}"})
        else:
            results["files"].append({"type": "video", "path": f"/static/archives/{safe_id}/video.mp4"})

    # 2. 下载图片 (小红书/知乎 etc)
    # image_map keeps an explicit original-URL -> local-path mapping so callers can
    # rewrite inline references even when some downloads fail (indexes would shift).
    if images:
        results["images"] = []
        results["image_map"] = {}
        for i, img_url in enumerate(images):
            img_ext = Path(urllib.parse.urlparse(img_url).path).suffix or ".jpg"
            img_name = f"image_{i}{img_ext}"
            img_path = archive_dir / img_name
            local_path = f"/static/archives/{safe_id}/{img_name}"
            if not img_path.exists():
                try:
                    headers = {"User-Agent": USER_AGENT, "Referer": url}
                    req = urllib.request.Request(img_url, headers=headers)
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        img_path.write_bytes(resp.read())
                    results["images"].append(local_path)
                    results["image_map"][img_url] = local_path
                except Exception as e:
                    print(f"Archiving image {img_url} failed: {e}", file=sys.stderr)
            else:
                results["images"].append(local_path)
                results["image_map"][img_url] = local_path

    return results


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


def transcribe_audio(audio_path: Path, work_dir: Path, model: str, language: str) -> list[SubtitleLine]:
    whisper = get_whisper_model(model)

    # 使用 condition_on_previous_text=False 来减少 ASR 幻觉循环
    # 启用 vad_filter 防止 Whisper 在无声片段产生长达数分钟的幻觉时间戳
    segments, _ = whisper.transcribe(
        str(audio_path),
        language=normalize_asr_language(language),
        condition_on_previous_text=False,
        vad_filter=True,
    )
    
    lines = []
    transcript_parts = []
    for segment in segments:
        text = segment.text.strip()
        if not text:
            continue
        lines.append(SubtitleLine(start=segment.start, end=segment.end, text=text))
        transcript_parts.append(text)
        
    transcript = "\n".join(transcript_parts).strip()
    transcript_path = work_dir / f"{audio_path.stem}.txt"
    transcript_path.write_text(transcript, encoding="utf-8")
    return lines


def get_whisper_model(model: str) -> Any:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise VideoSummaryError(
            "缺少 Python 包 `faster-whisper`。\n安装参考:\n  ./install_local_deps.sh\n或手动执行: uv sync"
        ) from exc

    device = os.environ.get("VIDSIGHT_ASR_DEVICE", "cpu")
    compute_type = os.environ.get("VIDSIGHT_ASR_COMPUTE_TYPE", "int8")
    key = (model, device, compute_type)
    with _WHISPER_MODELS_LOCK:
        whisper = _WHISPER_MODELS.get(key)
        if whisper is not None:
            return whisper

    new_whisper = WhisperModel(model, device=device, compute_type=compute_type)
    with _WHISPER_MODELS_LOCK:
        whisper = _WHISPER_MODELS.get(key)
        if whisper is None:
            _WHISPER_MODELS[key] = new_whisper
            return new_whisper
        return whisper


def normalize_asr_language(language: str) -> str | None:
    value = language.strip().lower()
    if not value or value == "auto":
        return None
    aliases = {"chinese": "zh", "中文": "zh", "zh-cn": "zh", "mandarin": "zh"}
    return aliases.get(value, value)


def run_command(command: list[str], error_prefix: str) -> None:
    try:
        subprocess.run(command, check=True)
    except subprocess.CalledProcessError as exc:
        raise VideoSummaryError(f"{error_prefix}，退出码 {exc.returncode}。") from exc


def transcribe_video_url(
    url: str,
    work_dir: str | None,
    keep_files: bool,
    model: str,
    language: str,
) -> list[SubtitleLine]:
    if work_dir:
        directory = Path(work_dir)
        directory.mkdir(parents=True, exist_ok=True)
        audio_path = download_audio(url, directory)
        transcript = transcribe_audio(audio_path, directory, model, language)
    else:
        with tempfile.TemporaryDirectory(prefix="video-summarizer-") as temp_dir:
            directory = Path(temp_dir)
            audio_path = download_audio(url, directory)
            transcript = transcribe_audio(audio_path, directory, model, language)
            if keep_files:
                keep_dir = Path("video-summarizer-work")
                keep_dir.mkdir(exist_ok=True)
                for path in directory.iterdir():
                    shutil.copy2(path, keep_dir / path.name)

    if not transcript:
        raise VideoSummaryError("转写结果为空。")
    return transcript


def transcribe_local_file(
    file_path: Path,
    work_dir: Path,
    model: str,
    language: str,
) -> list[SubtitleLine]:
    """Transcribe a local audio/video file directly."""
    if not file_path.is_file():
        raise VideoSummaryError(f"文件不存在或不是有效文件: {file_path}")
    
    # transcribe_audio handles both audio and video files supported by ffmpeg/whisper
    return transcribe_audio(file_path, work_dir, model, language)


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?；;])\s*|\n+", text)
    sentences = [clean_text(part) for part in parts if clean_text(part)]
    if len(sentences) <= 1:
        sentences = [s for s in re.split(r"(?<=[,.，])\s*", text) if clean_text(s)]
    return sentences


def tokenize(text: str) -> list[str]:
    chinese: list[str] = []
    for block in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        chinese.extend(block[idx : idx + 2] for idx in range(0, max(0, len(block) - 1)))
    latin = re.findall(r"[A-Za-z][A-Za-z0-9_+-]{2,}", text.lower())
    tokens = chinese + latin
    return [token for token in tokens if token not in STOPWORDS]


def sentence_scores(sentences: list[str]) -> list[tuple[int, float]]:
    freqs = Counter()
    for sentence in sentences:
        freqs.update(tokenize(sentence))
    if not freqs:
        return [(idx, 1.0) for idx, _ in enumerate(sentences)]

    max_freq = max(freqs.values())
    normalized = {token: count / max_freq for token, count in freqs.items()}
    scored = []
    for idx, sentence in enumerate(sentences):
        tokens = tokenize(sentence)
        if not tokens:
            score = 0.0
        else:
            score = sum(normalized.get(token, 0.0) for token in tokens) / math.sqrt(len(tokens))
        if 18 <= len(sentence) <= 120:
            score *= 1.15
        scored.append((idx, score))
    return scored


def summarize(lines: list[SubtitleLine], bullet_count: int, video_duration: int | None = None) -> dict[str, Any]:
    transcript = "。".join(line.text.rstrip("。！？!?") for line in lines)
    sentences = split_sentences(transcript)
    if not sentences:
        raise VideoSummaryError("没有足够文本可用于摘要。")

    scored = sentence_scores(sentences)
    selected_idx = {
        idx
        for idx, _ in sorted(scored, key=lambda item: item[1], reverse=True)[
            : max(1, min(bullet_count, len(scored)))
        ]
    }
    bullets = [sentences[idx] for idx in sorted(selected_idx)]

    keywords = extract_keywords(transcript)
    outline = build_outline(lines, video_duration=video_duration)
    return {"bullets": bullets, "keywords": keywords, "outline": outline, "chars": len(transcript)}


def extract_keywords(text: str, limit: int = 12) -> list[str]:
    bad_edges = set("的一是在有和与或及就都很也从到把被让对为以会能要个")
    candidates: Counter[str] = Counter()
    for block in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        for size in range(2, min(2, len(block)) + 1):
            for idx in range(0, len(block) - size + 1):
                phrase = block[idx : idx + size]
                if phrase[0] in bad_edges or phrase[-1] in bad_edges:
                    continue
                if phrase in STOPWORDS:
                    continue
                candidates[phrase] += 1
    for word in re.findall(r"[A-Za-z][A-Za-z0-9_+-]{2,}", text):
        candidates[word] += 1

    ranked = sorted(
        candidates.items(),
        key=lambda item: (item[1] * 10 + min(len(item[0]), 4), item[1], len(item[0])),
        reverse=True,
    )
    selected: list[str] = []
    for phrase, count in ranked:
        if count == 1 and len(phrase) > 4:
            continue
        if count == 1 and len(selected) >= 6:
            continue
        if any(phrase in existing or existing in phrase for existing in selected):
            continue
        selected.append(phrase)
        if len(selected) >= limit:
            break
    return selected


def build_outline(lines: list[SubtitleLine], video_duration: int | None = None) -> list[tuple[str, str]]:
    if len(lines) < 8 or lines[-1].end <= 0:
        return []
    duration = float(video_duration) if video_duration else lines[-1].end
    bucket_size = max(60, duration / 6)
    buckets: list[list[SubtitleLine]] = []
    current: list[SubtitleLine] = []
    boundary = bucket_size
    for line in lines:
        if line.start > boundary and current:
            buckets.append(current)
            current = []
            boundary += bucket_size
        current.append(line)
    if current:
        buckets.append(current)

    outline = []
    for bucket in buckets[:8]:
        text = "。".join(line.text for line in bucket)
        sentences = split_sentences(text)
        if not sentences:
            continue
        best_idx = max(sentence_scores(sentences), key=lambda item: item[1])[0]
        outline.append((format_time(bucket[0].start), sentences[best_idx]))
    return outline


def build_document_outline(
    text: str,
    sections: list[dict[str, Any]] | None = None,
    max_sections: int = 8,
) -> list[dict[str, str]]:
    """Build a table-of-contents style outline for text documents (no timeline).

    Prefers explicit headings (``sections`` with a ``title``) and falls back to
    chunking the full text into roughly equal parts when there are no headings.
    Each entry is ``{"title": ..., "summary": ...}``.
    """
    titled = [s for s in (sections or []) if (s.get("title") or "").strip()]
    if len(titled) >= 2:
        outline: list[dict[str, str]] = []
        for section in titled[:max_sections]:
            body = section.get("text") or ""
            sentences = split_sentences(body)
            summary = sentences[0] if sentences else ""
            outline.append({"title": section["title"].strip(), "summary": summary})
        return outline

    # Fallback: no usable headings — chunk the body into even sections.
    sentences = split_sentences(text)
    if len(sentences) < 4:
        return []
    count = min(max_sections, max(2, len(sentences) // 5))
    size = math.ceil(len(sentences) / count)
    outline = []
    for start in range(0, len(sentences), size):
        chunk = sentences[start : start + size]
        if not chunk:
            continue
        best_idx = max(sentence_scores(chunk), key=lambda item: item[1])[0]
        title = chunk[0][:24]
        outline.append({"title": title, "summary": chunk[best_idx]})
    return outline


def format_time(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def render_summary(info: Any | None, result: dict[str, Any], source: str) -> str:
    lines = []
    if info:
        lines.append(f"# {info.title}")
        if info.page_title and info.page_title != info.title:
            lines.append(f"分 P: {info.page_title}")
        author = getattr(info, "author", None) or getattr(info, "owner", None)
        if author:
            lines.append(f"作者: {author}")
        content_type = getattr(info, "content_type", None)
        if content_type:
            lines.append(f"类型: {content_type}")
        lines.append("")
    else:
        lines.append(f"# {os.path.basename(source)}")
        lines.append("")

    lines.append("## 快速总结")
    for bullet in result["bullets"]:
        lines.append(f"- {bullet}")

    if result["keywords"]:
        lines.append("")
        lines.append("## 关键词")
        lines.append("、".join(result["keywords"]))

    if result["outline"]:
        lines.append("")
        lines.append("## 时间线")
        for timestamp, text in result["outline"]:
            lines.append(f"- {timestamp} {text}")

    lines.append("")
    lines.append(f"文本量: {result['chars']} 字符")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vidsight summarize",
        description="Summarize supported video links using subtitles or local Whisper ASR.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent(
            """\
            Examples:
              vidsight summarize 'https://www.bilibili.com/video/BV...'
              vidsight summarize 'https://v.douyin.com/...'
              vidsight summarize --bullets 8 --output summary.md 'https://www.bilibili.com/video/BV...?p=2'
              vidsight summarize --asr-model small 'https://www.bilibili.com/video/BV...'
              vidsight summarize --transcript-file transcript.txt
            """
        ),
    )
    parser.add_argument("url", nargs="?", help="Supported video URL")
    parser.add_argument("--transcript-file", help="Summarize an existing transcript text file")
    parser.add_argument("--bullets", type=int, default=6, help="Number of summary bullets")
    parser.add_argument("--output", "-o", help="Write summary to a markdown file")
    parser.add_argument("--no-asr", action="store_true", help="Do not fallback to local Whisper when subtitles are missing")
    parser.add_argument("--asr-model", default="base", help="Whisper model for local ASR, e.g. tiny/base/small/medium")
    parser.add_argument("--asr-language", default="Chinese", help="Whisper language name, default: Chinese")
    parser.add_argument("--work-dir", help="Directory for downloaded audio and transcript")
    parser.add_argument("--keep-files", action="store_true", help="Keep temporary ASR files in ./video-summarizer-work")
    return parser


def main(argv: list[str]) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.url and not args.transcript_file:
        parser.error("需要提供 B 站链接或 --transcript-file")

    try:
        info = None
        if args.transcript_file:
            lines = load_transcript_file(args.transcript_file)
            source = args.transcript_file
        else:
            from platforms import resolve_content

            content = resolve_content(args.url)
            info = content.info
            source = content.source_url
            lines = content.transcript
            if content.requires_asr:
                if args.no_asr:
                    raise VideoSummaryError(
                        "该内容没有可直接读取的字幕/文本，且已指定 --no-asr。可去掉 --no-asr 使用本地 Whisper 转写。"
                    )
                print(f"正在分析 {content.platform} 内容: {info.title}", file=sys.stderr)
                print("未找到可直接读取的字幕/文本，开始本地下载音频并使用 Whisper 转写...", file=sys.stderr)
                lines = transcribe_video_url(
                    content.media_url or content.source_url,
                    work_dir=args.work_dir,
                    keep_files=args.keep_files,
                    model=args.asr_model,
                    language=args.asr_language,
                )
            if not lines:
                raise VideoSummaryError("没有可用于总结的文本内容。")

        result = summarize(lines, max(1, args.bullets))
        output = render_summary(info, result, source)
        if args.output:
            with open(args.output, "w", encoding="utf-8") as handle:
                handle.write(output + "\n")
        else:
            print(output)
        return 0
    except VideoSummaryError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已中断。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
