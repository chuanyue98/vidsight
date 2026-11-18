"""Speech-to-text via faster-whisper / funasr (local) or an OpenAI-compatible
cloud ASR endpoint, plus URL/file transcribe flows."""

from __future__ import annotations

import atexit
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from collections import deque
from pathlib import Path
from typing import Any

import httpx

from core.models import SubtitleLine, VideoSummaryError
from core.models_store import (
    ensure as _ensure_model,
)
from core.models_store import (
    funasr_cache_dir,
    resolve_funasr_model_id,
    resolve_whisper_model_id,
)
from core.net import download_audio

_WHISPER_MODELS: dict[tuple[str, str, str], Any] = {}
_WHISPER_MODELS_LOCK = threading.Lock()
_MAX_CACHED_WHISPER_MODELS = 2

_FUNASR_BACKENDS = {"funasr"}
_FUNASR_PYTHON_ENV = "VIDSIGHT_FUNASR_PYTHON"
_WHISPER_BACKENDS = {"faster-whisper", "whisper", "openai-whisper"}
_WHISPER_BARE_MODELS = frozenset({
    "tiny",
    "base",
    "small",
    "medium",
    "large",
    "large-v2",
    "large-v3",
    "large-v3-turbo",
    "turbo",
})
_CLOUD_BACKENDS = {"cloud", "openai", "openai-asr"}
_DEFAULT_CLOUD_ASR_MODEL = "whisper-1"
_FUNASR_MODEL_ALIASES = {
    "sensevoicesmall": "iic/SenseVoiceSmall",
    "sense-voice": "iic/SenseVoiceSmall",
    "paraformer-zh": "paraformer-zh",
    "paraformer-zh-spk": "paraformer-zh-spk",
}
_FUNASR_FALLBACK_MODEL = "paraformer-zh"
# Aligned with the agent job timeout (30 min): a hung worker is dropped (and
# killed) at the same ceiling at which the job layer gives up anyway.
_FUNASR_READ_TIMEOUT = 1800
_FUNASR_STDERR_MAX_LINES = 200

# The whisper-family tokenizer only has Traditional Chinese glyphs, so any
# whisper backend outputs 繁体 regardless of the spoken script. Normalise to
# Simplified at the exit of every ASR backend so the UI/CLI always see 简体.
_T2S_CONVERTER: Any | None = None
_T2S_LOCK = threading.Lock()


def _convert_to_simplified(text: str) -> str:
    global _T2S_CONVERTER
    if not text:
        return text
    with _T2S_LOCK:
        if _T2S_CONVERTER is None:
            try:
                from opencc import OpenCC

                _T2S_CONVERTER = OpenCC("t2s")
            except Exception:
                _T2S_CONVERTER = False
        converter = _T2S_CONVERTER
    if not converter:
        return text
    try:
        return converter.convert(text)
    except Exception:
        return text


_FUNASR_INSTALL_HINT = (
    "请用 `VIDSIGHT_ASR=funasr ./serve` 启动（会自动装上 funasr 依赖组），"
    f"或把 {_FUNASR_PYTHON_ENV} 指向一个已安装 funasr 的 Python 解释器。"
)


def _resolve_funasr_python() -> str:
    """Locate a Python interpreter with funasr importable.

    Raises VideoSummaryError with an actionable message when there is none.
    Callers must invoke this lazily: funasr is an optional backend, so probing
    (and failing) at import time would penalise/break the faster-whisper path.
    """
    env_path = os.environ.get(_FUNASR_PYTHON_ENV)
    if env_path:
        if not _check_funasr_available(env_path):
            raise VideoSummaryError(
                f"{_FUNASR_PYTHON_ENV}={env_path} 指向的解释器无法 import funasr。"
                "请确认路径正确且该环境已安装 funasr。"
            )
        return env_path
    # sys.executable first: when funasr is installed into this project's .venv
    # (the VIDSIGHT_ASR=funasr path) the running interpreter is the one that
    # has it. PATH lookups only agree by luck -- `uv run` happens to prepend
    # .venv/bin, but a direct `.venv/bin/python` call does not, and there
    # `which python3` finds a system Python with no funasr.
    for candidate in (sys.executable, shutil.which("python3"), shutil.which("python")):
        if candidate and _check_funasr_available(candidate):
            return candidate
    raise VideoSummaryError(f"未找到已安装 funasr 的 Python 解释器。{_FUNASR_INSTALL_HINT}")


def _check_funasr_available(python: str) -> bool:
    try:
        result = subprocess.run(
            [python, "-c", "import funasr"],
            capture_output=True,
            timeout=5,
        )
        return result.returncode == 0
    except Exception:
        return False


class _FunASRWorker:
    def __init__(self, python: str | None = None) -> None:
        self._python = python
        # RLock: transcribe() holds it for the whole request/response round
        # trip and internally calls _ensure_alive(), which re-acquires it.
        # Plain Lock would self-deadlock on that re-entry.
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        # stderr drain: avoid pipe-buffer-full deadlock. Bounded so a chatty
        # subprocess can't grow the parent's memory forever.
        self._stderr_lines: deque[str] = deque(maxlen=_FUNASR_STDERR_MAX_LINES)
        self._stderr_thread: threading.Thread | None = None

    def _ensure_alive(self) -> None:
        with self._lock:
            if self._proc and self._proc.poll() is not None:
                self._proc = None
            if self._proc is None:
                script = '''
import sys, json, os, re

# stdout is the request/response protocol channel: one JSON line per result.
# funasr prints a "funasr version: x.y.z" banner to stdout on import, and its
# deps are free to print too -- any of it would be read as a malformed
# response. Hand the real stdout to us alone and point sys.stdout at stderr,
# which the parent already drains.
_protocol_out = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
sys.stdout = sys.stderr

from pathlib import Path
from funasr import AutoModel
try:
    from funasr.utils.postprocess_utils import rich_transcription_postprocess
except Exception:
    rich_transcription_postprocess = None

_TAG_RE = re.compile(r"<\\|[^|>]+\\|>")
model_cache = {}
model = None

def get_model(model_id):
    global model
    if model_id not in model_cache:
        model_cache[model_id] = AutoModel(
            model=model_id,
            vad_model="fsmn-vad",
            punc_model="ct-punc",
            spk_model="cam++",
            disable_update=True,
        )
    model = model_cache[model_id]
    return model

def _clean_text_fallback(text):
    if rich_transcription_postprocess is not None:
        try:
            return str(rich_transcription_postprocess(text)).strip()
        except Exception:
            pass
    return _TAG_RE.sub("", text).strip()

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
    except json.JSONDecodeError:
        continue
    if req.get("quit"):
        break
    audio = req["audio"]
    model_id = req.get("model", "paraformer-zh")
    try:
        get_model(model_id)
        res = model.generate(input=audio, batch_size_s=300)
    except Exception as exc:
        _protocol_out.write(json.dumps({"error": str(exc)}, ensure_ascii=False) + "\\n")
        _protocol_out.flush()
        continue
    out = []
    if res and isinstance(res[0], dict):
        segs = res[0].get("sentence_info") or []
        for seg in segs:
            txt = (seg.get("text") or "").strip()
            if txt:
                out.append({
                    "start": seg.get("start", 0) / 1000.0,
                    "end": seg.get("end", 0) / 1000.0,
                    "text": txt,
                    "speaker": seg.get("spk", 0),
                })
        if not out and res[0].get("text"):
            cleaned = _clean_text_fallback(str(res[0].get("text") or ""))
            if cleaned:
                out.append({"start": 0.0, "end": 0.0, "text": cleaned, "speaker": 0})
    _protocol_out.write(json.dumps(out, ensure_ascii=False) + "\\n")
    _protocol_out.flush()
'''
                if self._python is None:
                    # Resolved on first use, not at import: raises a clear
                    # error instead of launching a doomed subprocess whose
                    # ModuleNotFoundError surfaces as "FunASR 输出为空".
                    self._python = _resolve_funasr_python()
                self._proc = subprocess.Popen(
                    [self._python, "-c", script],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env={
                        **os.environ,
                        "MODELSCOPE_CACHE": str(funasr_cache_dir()),
                        "PYTHONUTF8": "1",
                        "PYTHONIOENCODING": "utf-8",
                    },
                )
                self._start_stderr_drain()

    def _start_stderr_drain(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        self._stderr_lines = deque(maxlen=_FUNASR_STDERR_MAX_LINES)
        stderr = proc.stderr

        def _drain() -> None:
            try:
                for line in iter(stderr.readline, ""):
                    self._stderr_lines.append(line)
            except Exception:
                pass

        thread = threading.Thread(target=_drain, name="funasr-stderr-drain", daemon=True)
        self._stderr_thread = thread
        thread.start()

    def _read_stdout_line(self, timeout: float) -> str:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return ""
        stdout = proc.stdout
        result_q: queue.Queue = queue.Queue()

        def _reader() -> None:
            try:
                result_q.put(stdout.readline())
            except Exception as exc:
                result_q.put(exc)

        reader = threading.Thread(target=_reader, name="funasr-stdout-reader", daemon=True)
        reader.start()
        try:
            result = result_q.get(timeout=timeout)
        except queue.Empty:
            return ""
        if isinstance(result, Exception):
            return ""
        return result

    def _drop_proc(self) -> None:
        """Discard the subprocess reference, killing it first so a worker
        abandoned mid-request (timeout, broken pipe) doesn't linger as an
        orphan holding the multi-GB funasr model in memory."""
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                proc.kill()
                proc.wait(timeout=3)
            except Exception:
                pass

    def transcribe(self, audio_path: Path, model_id: str) -> list[dict[str, Any]]:
        # Hold the lock for the whole write-request/read-response round trip:
        # the protocol is single-line-in/single-line-out with no request ids,
        # so two interleaved callers would read each other's responses (and
        # silently swap transcription results between videos).
        with self._lock:
            self._ensure_alive()
            proc = self._proc
            assert proc is not None
            assert proc.stdin is not None
            assert proc.stdout is not None
            payload = json.dumps({"audio": str(audio_path), "model": model_id}) + "\n"
            try:
                proc.stdin.write(payload)
                proc.stdin.flush()
            except (OSError, BrokenPipeError):
                self._drop_proc()
                raise VideoSummaryError("FunASR 子进程已终止，请重试。") from None
            # timeout-protected readline: avoid caller blocking forever
            line = self._read_stdout_line(timeout=_FUNASR_READ_TIMEOUT)
            if not line:
                stderr = "".join(self._stderr_lines)
                self._drop_proc()
                raise VideoSummaryError(f"FunASR 输出为空。{stderr[-500:]}")
            try:
                data = json.loads(line)
                if isinstance(data, dict) and "error" in data:
                    raise VideoSummaryError(f"FunASR 转写失败: {data['error']}")
                if not isinstance(data, list):
                    raise ValueError("expected list")
                return data
            except (json.JSONDecodeError, ValueError) as exc:
                raise VideoSummaryError(f"FunASR 输出解析失败: {exc}") from exc

    def close(self) -> None:
        # transcribe() holds the lock for the whole round trip (up to the
        # read timeout), and atexit calls this — queueing behind an in-flight
        # transcription could hang process exit for the transcription's
        # duration. Wait briefly for a graceful quit, else force-kill.
        if not self._lock.acquire(timeout=5):
            proc = self._proc
            if proc is not None:
                try:
                    proc.kill()
                except Exception:
                    pass
            self._proc = None
            return
        try:
            if self._proc and self._proc.poll() is None:
                try:
                    self._proc.stdin.write(json.dumps({"quit": True}) + "\n")
                    self._proc.stdin.flush()
                    self._proc.wait(timeout=5)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
            self._proc = None
        finally:
            self._lock.release()


_FUNASR_WORKER = _FunASRWorker()


def _get_funasr_worker() -> _FunASRWorker:
    return _FUNASR_WORKER


def close_funasr_worker() -> None:
    _FUNASR_WORKER.close()


atexit.register(close_funasr_worker)


def normalize_backend(value: str) -> str:
    backend = (value or "").strip().lower()
    if not backend:
        return "faster-whisper"
    if backend in _FUNASR_BACKENDS:
        return "funasr"
    if backend in _CLOUD_BACKENDS:
        return "cloud"
    if backend in _WHISPER_BACKENDS:
        return "faster-whisper"
    return "faster-whisper"


def select_asr_model(
    duration: float | None,
    language: str,
    backend: str = "faster-whisper",
    model: str | None = None,
) -> str:
    if model:
        if backend == "funasr" and model in _WHISPER_BARE_MODELS:
            return _FUNASR_FALLBACK_MODEL
        if backend == "cloud" and model in _WHISPER_BARE_MODELS:
            return _DEFAULT_CLOUD_ASR_MODEL
        return model
    if backend == "funasr":
        return "paraformer-zh"
    if backend == "cloud":
        return _DEFAULT_CLOUD_ASR_MODEL
    if duration is None:
        return "base"
    if duration < 120:
        return "tiny"
    if duration < 600:
        return "base"
    if duration < 1800:
        return "small"
    if duration < 3600:
        return "medium"
    return "large-v3-turbo"


def transcribe_audio(
    audio_path: Path,
    work_dir: Path | str | None,
    model: str,
    language: str,
    progress_callback=None,
    backend: str = "",
    api_base: str = "",
    api_key: str = "",
) -> list[SubtitleLine]:
    if work_dir is None:
        with tempfile.TemporaryDirectory(prefix="vidsight-transcribe-") as temp_dir:
            return transcribe_audio(audio_path, Path(temp_dir), model, language, progress_callback, backend, api_base, api_key)
    work_dir_path = Path(work_dir)
    work_dir_path.mkdir(parents=True, exist_ok=True)

    backend = normalize_backend(backend or os.environ.get("VIDSIGHT_ASR") or "faster-whisper")
    if backend == "funasr":
        return transcribe_with_funasr(audio_path, work_dir_path, language, progress_callback, model)
    if backend == "cloud":
        cloud_model = _DEFAULT_CLOUD_ASR_MODEL if (model or "").strip().lower() in _WHISPER_BARE_MODELS else model
        return transcribe_with_cloud_asr(
            audio_path, work_dir_path, language, progress_callback, cloud_model, api_base, api_key
        )
    whisper = get_whisper_model(model, progress_callback)
    segments, info = whisper.transcribe(
        str(audio_path),
        language=normalize_asr_language(language),
        condition_on_previous_text=False,
        vad_filter=True,
    )
    total_duration = float(getattr(info, "duration", 0) or 0)
    lines = []
    transcript_parts = []
    for segment in segments:
        text = _convert_to_simplified(segment.text.strip())
        if not text:
            continue
        lines.append(SubtitleLine(start=segment.start, end=segment.end, text=text))
        transcript_parts.append(text)
        if progress_callback is not None and total_duration > 0:
            progress_callback(segment.end, total_duration)
    transcript = "\n".join(transcript_parts).strip()
    transcript_path = work_dir_path / f"{audio_path.stem}.txt"
    transcript_path.write_text(transcript, encoding="utf-8")
    return lines


def detect_asr_hardware() -> dict[str, Any]:
    """Detect available hardware for local ASR acceleration."""
    cuda_available = False
    cuda_devices = []
    try:
        from ctranslate2 import get_cuda_device_count
        count = get_cuda_device_count()
        if count > 0:
            cuda_available = True
    except Exception:
        pass
    if cuda_available:
        try:
            import torch
            for i in range(torch.cuda.device_count()):
                cuda_devices.append(torch.cuda.get_device_name(i))
        except Exception:
            cuda_devices.append("NVIDIA GPU")
    return {
        "cuda_available": cuda_available,
        "cuda_devices": cuda_devices,
        "recommended_device": "cuda" if cuda_available else "cpu",
        "recommended_compute_type": "float16" if cuda_available else "int8",
    }


def get_whisper_model(model: str, progress_callback=None) -> Any:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise VideoSummaryError(
            "缺少 Python 包 `faster-whisper`。\n安装参考:\n  ./install_local_deps.sh\n或手动执行: uv sync"
        ) from exc
    device_env = (os.environ.get("VIDSIGHT_ASR_DEVICE") or "auto").strip().lower()
    compute_env = (os.environ.get("VIDSIGHT_ASR_COMPUTE_TYPE") or "").strip().lower()
    if device_env == "auto":
        hw = detect_asr_hardware()
        device = hw["recommended_device"]
        compute_type = hw["recommended_compute_type"] if compute_env in ("", "auto") else compute_env
    else:
        device = device_env or "cpu"
        if compute_env in ("", "auto"):
            compute_type = "float16" if device == "cuda" else "int8"
        else:
            compute_type = compute_env

    key = (model, device, compute_type)
    with _WHISPER_MODELS_LOCK:
        whisper = _WHISPER_MODELS.get(key)
        if whisper is not None:
            _WHISPER_MODELS.pop(key)
            _WHISPER_MODELS[key] = whisper
            return whisper
    model_path = _ensure_model(
        resolve_whisper_model_id(model),
        progress_cb=progress_callback,
    )
    with _WHISPER_MODELS_LOCK:
        whisper = _WHISPER_MODELS.get(key)
        if whisper is not None:
            _WHISPER_MODELS.pop(key)
            _WHISPER_MODELS[key] = whisper
            return whisper
        new_whisper = WhisperModel(str(model_path), device=device, compute_type=compute_type)
        _WHISPER_MODELS[key] = new_whisper
        if len(_WHISPER_MODELS) > _MAX_CACHED_WHISPER_MODELS:
            oldest_key = next(iter(_WHISPER_MODELS))
            del _WHISPER_MODELS[oldest_key]
        return new_whisper


def resolve_funasr_model(model: str) -> str:
    key = (model or "").strip().lower()
    if key in _WHISPER_BARE_MODELS:
        return _FUNASR_FALLBACK_MODEL
    return _FUNASR_MODEL_ALIASES.get(key, model)


def transcribe_with_funasr(
    audio_path: Path,
    work_dir: Path | str | None,
    language: str,
    progress_callback=None,
    model: str = "paraformer-zh",
) -> list[SubtitleLine]:
    if work_dir is None:
        with tempfile.TemporaryDirectory(prefix="vidsight-funasr-") as temp_dir:
            return transcribe_with_funasr(audio_path, Path(temp_dir), language, progress_callback, model)
    work_dir_path = Path(work_dir)
    work_dir_path.mkdir(parents=True, exist_ok=True)

    worker = _get_funasr_worker()
    model_id = resolve_funasr_model(model)
    manifest_id = resolve_funasr_model_id(model_id)
    model_path = _ensure_model(manifest_id, progress_cb=progress_callback)
    try:
        payload = worker.transcribe(audio_path, str(model_path))
    except VideoSummaryError:
        raise
    except Exception as exc:
        raise VideoSummaryError(f"FunASR 转写失败: {exc}") from exc
    lines = [
        SubtitleLine(start=item["start"], end=item["end"], text=_convert_to_simplified(item["text"]))
        for item in payload
        if item.get("text")
    ]
    transcript = "\n".join(line.text for line in lines)
    transcript_path = work_dir_path / f"{audio_path.stem}.txt"
    transcript_path.write_text(transcript, encoding="utf-8")
    return lines


def normalize_asr_api_base(api_base: str) -> str:
    value = api_base.strip().rstrip("/")
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme not in ("http", "https"):
        raise VideoSummaryError(
            f"不支持的 ASR 接口地址协议: {parsed.scheme or '(空)'}，仅支持 http/https"
        )
    # Only append /v1 when the URL has no path of its own, so custom endpoints
    # (e.g. a proxy at https://host/v2 or https://host/custom/path) are left intact.
    if not parsed.path or parsed.path == "/":
        value = value + "/v1"
    return value


def transcribe_with_cloud_asr(
    audio_path: Path,
    work_dir: Path | str | None,
    language: str,
    progress_callback=None,
    model: str = _DEFAULT_CLOUD_ASR_MODEL,
    api_base: str = "",
    api_key: str = "",
) -> list[SubtitleLine]:
    """Transcribe via any OpenAI-compatible `/audio/transcriptions` endpoint."""
    if not api_base.strip():
        raise VideoSummaryError("未配置云端 ASR 接口地址 (asr_api_base)。")
    if work_dir is None:
        with tempfile.TemporaryDirectory(prefix="vidsight-cloud-asr-") as temp_dir:
            return transcribe_with_cloud_asr(audio_path, Path(temp_dir), language, progress_callback, model, api_base, api_key)
    work_dir_path = Path(work_dir)
    work_dir_path.mkdir(parents=True, exist_ok=True)

    url = f"{normalize_asr_api_base(api_base)}/audio/transcriptions"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    data: dict[str, str] = {"model": model or _DEFAULT_CLOUD_ASR_MODEL, "response_format": "verbose_json"}
    lang = normalize_asr_language(language)
    if lang:
        data["language"] = lang

    # Split connect vs. read timeout so an unreachable server fails fast instead of
    # tying up a thread-pool worker for the full read timeout.
    timeout = httpx.Timeout(600.0, connect=15.0)
    try:
        with audio_path.open("rb") as handle:
            files = {"file": (audio_path.name, handle, "application/octet-stream")}
            with httpx.Client(timeout=timeout) as client:
                response = client.post(url, headers=headers, data=data, files=files)
        response.raise_for_status()
        payload = response.json()
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text[:200] if exc.response is not None else ""
        raise VideoSummaryError(f"云端 ASR 请求失败: HTTP {exc.response.status_code} {detail}") from exc
    except httpx.HTTPError as exc:
        raise VideoSummaryError(f"云端 ASR 请求失败: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise VideoSummaryError("云端 ASR 返回了无法解析的 JSON") from exc

    if not isinstance(payload, dict):
        raise VideoSummaryError("云端 ASR 返回了无效的 JSON 格式（期望是一个 JSON 对象）")

    segments = payload.get("segments")
    if not isinstance(segments, list):
        segments = []
    lines = [
        SubtitleLine(start=float(seg.get("start", 0) or 0), end=float(seg.get("end", 0) or 0), text=_convert_to_simplified(text))
        for seg in segments
        if isinstance(seg, dict) and (text := (seg.get("text") or "").strip())
    ]
    if not lines:
        text = (payload.get("text") or "").strip()
        if text:
            duration = float(payload.get("duration") or 0)
            lines = [SubtitleLine(start=0.0, end=duration, text=_convert_to_simplified(text))]

    if progress_callback is not None and lines:
        total = max(line.end for line in lines)
        if total > 0:
            progress_callback(total, total)

    transcript = "\n".join(line.text for line in lines)
    transcript_path = work_dir_path / f"{audio_path.stem}.txt"
    transcript_path.write_text(transcript, encoding="utf-8")
    return lines


def normalize_asr_language(language: str) -> str | None:
    value = language.strip().lower()
    if not value or value == "auto":
        return None
    aliases = {"chinese": "zh", "中文": "zh", "zh-cn": "zh", "mandarin": "zh"}
    return aliases.get(value, value)


def transcribe_video_url(
    url: str,
    work_dir: str | Path | None = None,
    keep_files: bool = False,
    model: str = "base",
    language: str = "Chinese",
    progress_callback=None,
    backend: str = "",
    api_base: str = "",
    api_key: str = "",
) -> list[SubtitleLine]:
    if work_dir:
        directory = Path(work_dir)
        directory.mkdir(parents=True, exist_ok=True)
        audio_path = download_audio(url, directory)
        transcript = transcribe_audio(
            audio_path, directory, model, language, progress_callback, backend, api_base, api_key
        )
    else:
        with tempfile.TemporaryDirectory(prefix="video-summarizer-") as temp_dir:
            directory = Path(temp_dir)
            audio_path = download_audio(url, directory)
            transcript = transcribe_audio(
                audio_path, directory, model, language, progress_callback, backend, api_base, api_key
            )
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
    work_dir: Path | str | None = None,
    model: str = "base",
    language: str = "Chinese",
    progress_callback=None,
    backend: str = "",
    api_base: str = "",
    api_key: str = "",
) -> list[SubtitleLine]:
    if not file_path.is_file():
        raise VideoSummaryError(f"文件不存在或不是有效文件: {file_path}")
    if work_dir is None:
        with tempfile.TemporaryDirectory(prefix="vidsight-transcribe-") as temp_dir:
            return transcribe_audio(
                file_path, Path(temp_dir), model, language, progress_callback, backend, api_base, api_key
            )
    return transcribe_audio(
        file_path, Path(work_dir), model, language, progress_callback, backend, api_base, api_key
    )
