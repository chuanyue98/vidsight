"""Temporary storage for manual smoke tests and pytest collection, not a second build."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


@contextmanager
def isolated_data() -> Iterator[Path]:
    """Choose storage before importing the application; restore the caller's environment."""
    with TemporaryDirectory(prefix="vidsight-test-") as folder:
        root = Path(folder).resolve()
        overrides = {
            "VIDSIGHT_SANDBOX_DIR": str(root),
            "VIDSIGHT_DB_PATH": str(root / "library.db"),
            "VIDSIGHT_ARCHIVE_DIR": str(root / "archives"),
            "VIDSIGHT_MODELS_DIR": str(root / "models"),
            "HF_HOME": str(root / "huggingface"),
            "HF_HUB_CACHE": str(root / "huggingface" / "hub"),
            "HUGGINGFACE_HUB_CACHE": str(root / "huggingface" / "hub"),
            "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
            "HF_TOKEN_PATH": str(root / "huggingface" / "token"),
            "MODELSCOPE_CACHE": str(root / "modelscope"),
        }
        unset = {
            key
            for key in os.environ
            if (
                key.upper().startswith(
                    ("VIDSIGHT_", "DEEPSEEK_", "DEEPSEEK-", "OPENAI_", "ASR_API_", "YTDLP_")
                )
                or key.upper() in {"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "MODELSCOPE_API_TOKEN"}
            )
            and key != "VIDSIGHT_LIVE_PLATFORM_SMOKE"
        }
        previous = {key: os.environ.get(key) for key in unset | overrides.keys()}
        try:
            for key in unset:
                os.environ.pop(key, None)
            os.environ.update(overrides)
            yield root
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def main() -> None:
    import uvicorn

    if "web.app" in sys.modules:
        raise RuntimeError("请在独立进程中运行 python -m web.sandbox")
    with isolated_data():
        # A fresh loopback port keeps browser storage separate from daily use.
        uvicorn.run("web.app:app", host="127.0.0.1", port=0)


if __name__ == "__main__":
    main()
