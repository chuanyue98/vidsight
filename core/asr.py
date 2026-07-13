"""Local speech-to-text via faster-whisper / funasr, plus URL/file transcribe flows."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

from core.models import SubtitleLine, VideoSummaryError
from core.net import download_audio

_WHISPER_MODELS: dict[tuple[str, str, str], Any] = {}
_WHISPER_MODELS_LOCK = threading.Lock()
_MAX_CACHED_WHISPER_MODELS = 2

_FUNASR_BACKENDS = {"funasr"}
_FUNASR_PYTHON = os.environ.get("VIDSIGHT_FUNASR_PYTHON", "/home/cy/funasr/.venv/bin/python")
_WHISPER_BACKENDS = {"faster-whisper", "whisper", "openai-whisper"}
_FUNASR_MODEL_ALIASES = {
    "sensevoicesmall": "iic/SenseVoiceSmall",
    "paraformer-zh": "paraformer-zh",
    "paraformer-zh-spk": "paraformer-zh-spk",
}


def normalize_backend(value: str) -> str:
    backend = (value or "").strip().lower()
    if not backend:
        return "faster-whisper"
    if backend in _FUNASR_BACKENDS:
        return "funasr"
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
        return model
    if backend == "funasr":
        return "paraformer-zh"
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
    work_dir: Path,
    model: str,
    language: str,
    progress_callback=None,
    backend: str = "faster-whisper",
) -> list[SubtitleLine]:
    backend = normalize_backend(backend)
    if backend == "funasr":
        return transcribe_with_funasr(audio_path, work_dir, language, progress_callback, model)
    whisper = get_whisper_model(model)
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
        text = segment.text.strip()
        if not text:
            continue
        lines.append(SubtitleLine(start=segment.start, end=segment.end, text=text))
        transcript_parts.append(text)
        if progress_callback is not None and total_duration > 0:
            progress_callback(segment.end, total_duration)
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
            _WHISPER_MODELS.pop(key)
            _WHISPER_MODELS[key] = whisper
            return whisper
        new_whisper = WhisperModel(model, device=device, compute_type=compute_type)
        _WHISPER_MODELS[key] = new_whisper
        if len(_WHISPER_MODELS) > _MAX_CACHED_WHISPER_MODELS:
            oldest_key, oldest_model = next(iter(_WHISPER_MODELS.items()))
            del _WHISPER_MODELS[oldest_key]
            del oldest_model
        return new_whisper


_FUNASR_SCRIPT = '''
import sys, json
from pathlib import Path
from funasr import AutoModel

audio = sys.argv[1]
model_id = sys.argv[2] if len(sys.argv) > 2 else "paraformer-zh"
model = AutoModel(
    model=model_id,
    vad_model="fsmn-vad",
    punc_model="ct-punc",
    spk_model="cam++",
    disable_update=True,
)
res = model.generate(input=audio, batch_size_s=300)
lines = []
for seg in res[0].get("sentence_info", []):
    start = seg.get("start", 0)
    end = seg.get("end", 0)
    text = (seg.get("text") or "").strip()
    spk = seg.get("spk", 0)
    if text:
        lines.append({"start": start / 1000.0, "end": end / 1000.0, "text": text, "speaker": spk})
print(json.dumps(lines, ensure_ascii=False))
'''


def resolve_funasr_model(model: str) -> str:
    key = (model or "").strip().lower()
    return _FUNASR_MODEL_ALIASES.get(key, model)


def transcribe_with_funasr(
    audio_path: Path,
    work_dir: Path,
    language: str,
    progress_callback=None,
    model: str = "paraformer-zh",
) -> list[SubtitleLine]:
    python = _FUNASR_PYTHON
    if not Path(python).is_file():
        raise VideoSummaryError(
            f"缺少 FunASR 环境: {python}。\n请确认 /home/cy/funasr/.venv/bin/python 存在，或设置 VIDSIGHT_FUNASR_PYTHON。"
        )
    script = tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8")
    try:
        script.write(_FUNASR_SCRIPT)
        script.close()
        completed = subprocess.run(
            [python, script.name, str(audio_path), resolve_funasr_model(model)],
            capture_output=True,
            text=True,
            check=True,
        )
        payload = json.loads(completed.stdout)
        lines = [
            SubtitleLine(start=item["start"], end=item["end"], text=item["text"])
            for item in payload
        ]
        transcript = "\n".join(item["text"] for item in payload)
        transcript_path = work_dir / f"{audio_path.stem}.txt"
        transcript_path.write_text(transcript, encoding="utf-8")
        return lines
    except subprocess.CalledProcessError as exc:
        raise VideoSummaryError(f"FunASR 转写失败: {exc.stderr or exc.stdout or exc}") from exc
    except json.JSONDecodeError as exc:
        raise VideoSummaryError(f"FunASR 输出解析失败: {exc}") from exc
    finally:
        try:
            Path(script.name).unlink()
        except FileNotFoundError:
            pass


def normalize_asr_language(language: str) -> str | None:
    value = language.strip().lower()
    if not value or value == "auto":
        return None
    aliases = {"chinese": "zh", "中文": "zh", "zh-cn": "zh", "mandarin": "zh"}
    return aliases.get(value, value)


def transcribe_video_url(
    url: str,
    work_dir: str | None,
    keep_files: bool,
    model: str,
    language: str,
    progress_callback=None,
    backend: str = "faster-whisper",
) -> list[SubtitleLine]:
    if work_dir:
        directory = Path(work_dir)
        directory.mkdir(parents=True, exist_ok=True)
        audio_path = download_audio(url, directory)
        transcript = transcribe_audio(audio_path, directory, model, language, progress_callback, backend)
    else:
        with tempfile.TemporaryDirectory(prefix="video-summarizer-") as temp_dir:
            directory = Path(temp_dir)
            audio_path = download_audio(url, directory)
            transcript = transcribe_audio(audio_path, directory, model, language, progress_callback, backend)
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
    progress_callback=None,
    backend: str = "faster-whisper",
) -> list[SubtitleLine]:
    if not file_path.is_file():
        raise VideoSummaryError(f"文件不存在或不是有效文件: {file_path}")
    return transcribe_audio(file_path, work_dir, model, language, progress_callback, backend)
