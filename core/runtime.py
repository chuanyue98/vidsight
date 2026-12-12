"""Resolve storage once per entry point. Importing this module does no I/O."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_PATH_KEYS = {"VIDSIGHT_DB_PATH", "VIDSIGHT_ARCHIVE_DIR", "VIDSIGHT_MODELS_DIR"}
_AGENT_KEYS = _PATH_KEYS | {
    "DEEPSEEK_API_KEY",
    "DeepSeek-API_KEY",
    "OPENAI_API_KEY",
    "ASR_API_KEY",
    "VIDSIGHT_ALLOWED_API_BASES",
    "VIDSIGHT_ASR",
    "VIDSIGHT_ASR_DEVICE",
    "VIDSIGHT_ASR_COMPUTE_TYPE",
}


def load_project_env(*, cli: bool = False, agent: bool = False) -> None:
    """Never load a caller's working-directory .env or replace explicit settings."""
    if os.environ.get("VIDSIGHT_SANDBOX_DIR"):
        return
    env_file = PROJECT_ROOT / ".env"
    if not env_file.is_file():
        return
    with env_file.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = (part.strip() for part in line.removeprefix("export ").split("=", 1))
            if not key or (cli and key not in (_AGENT_KEYS if agent else _PATH_KEYS)):
                continue
            if len(value) >= 2 and value[0] in "'\"" and value[0] == value[-1]:
                value = value[1:-1]
            os.environ.setdefault(key, value)


def project_path_from_env(value: str | None, default: Path) -> Path:
    path = Path(value).expanduser() if value and value.strip() else default
    return path if path.is_absolute() else PROJECT_ROOT / path


def database_path(explicit: str | None = None) -> Path:
    # --db-path is a user-supplied file argument, relative to the caller like -o.
    if explicit is not None:
        if not str(explicit).strip():
            raise ValueError("--db-path 不能为空")
        return Path(explicit).expanduser().absolute()
    return project_path_from_env(os.getenv("VIDSIGHT_DB_PATH"), PROJECT_ROOT / "library.db")


def archive_path() -> Path:
    return project_path_from_env(
        os.getenv("VIDSIGHT_ARCHIVE_DIR"), PROJECT_ROOT / "data" / "archives"
    )


def models_path() -> Path:
    return project_path_from_env(os.getenv("VIDSIGHT_MODELS_DIR"), PROJECT_ROOT / "models")


def allow_service_discovery() -> bool:
    # The HTTP service may own a different library, even on the same machine.
    return not (os.getenv("VIDSIGHT_SANDBOX_DIR") or os.getenv("VIDSIGHT_DB_PATH"))


@dataclass(frozen=True)
class RuntimeConfig:
    database: Path
    archives: Path
    models: Path
    sandbox: Path | None

    @classmethod
    def current(cls) -> RuntimeConfig:
        value = os.getenv("VIDSIGHT_SANDBOX_DIR")
        root = Path(value).resolve() if value else None
        config = cls(database_path(), archive_path(), models_path(), root)
        if root and any(
            path.resolve() != root / name
            for path, name in (
                (config.database, "library.db"),
                (config.archives, "archives"),
                (config.models, "models"),
            )
        ):
            raise RuntimeError("临时测试库路径不匹配，已停止启动。请使用 python -m web.sandbox。")
        return config
