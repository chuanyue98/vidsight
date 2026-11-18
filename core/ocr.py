"""Lightweight OCR via rapidocr-onnxruntime."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from core.models import VideoSummaryError

_ocr: Any = None
_ocr_lock = threading.Lock()


def _get_ocr() -> Any:
    global _ocr
    if _ocr is not None:
        return _ocr
    with _ocr_lock:
        if _ocr is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError as exc:
                raise VideoSummaryError(
                    "缺少 Python 包 `rapidocr-onnxruntime`。\n安装参考:\n  uv sync"
                ) from exc
            _ocr = RapidOCR()
    return _ocr


def ocr_image(image_path: Path) -> str:
    if not image_path.is_file():
        return ""
    ocr = _get_ocr()
    try:
        result, _ = ocr(str(image_path))
        if not result:
            return ""
        texts = []
        for line in result:
            if len(line) >= 2 and isinstance(line[1], str):
                texts.append(line[1].strip())
        return "\n".join(texts).strip()
    except Exception as exc:
        raise VideoSummaryError(f"OCR 失败: {exc}") from exc


def ocr_images(image_paths: list[Path]) -> str:
    parts: list[str] = []
    for path in image_paths:
        text = ocr_image(path)
        if text:
            parts.append(text)
    return "\n\n".join(parts).strip()
