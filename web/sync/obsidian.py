from __future__ import annotations

import ntpath
import re
import sys
from datetime import datetime
from itertools import count
from pathlib import Path, PureWindowsPath
from typing import Any


def sanitize_filename(name: str) -> str:
    name = re.sub(r'[\\/*?:"<>|\x00-\x1f]', "_", name)
    name = name.encode("utf-8")[:200].decode("utf-8", errors="ignore").strip("_. ") or "summary"
    filename = f"{name}.md"
    is_reserved = getattr(ntpath, "isreserved", None)
    reserved = is_reserved(filename) if is_reserved else PureWindowsPath(filename).is_reserved()
    return f"_{name}" if reserved else name


def sync_to_obsidian(data: dict[str, Any], vault_path: str) -> str:
    vault_path = vault_path.strip()
    if not vault_path:
        raise ValueError("Obsidian vault path missing")

    if sys.platform.startswith("linux") and re.match(r'^[a-zA-Z]:[\\/]', vault_path):
        drive = vault_path[0].lower()
        rest = vault_path[3:].replace("\\", "/")
        vault_path = f"/mnt/{drive}/{rest}"

    path = Path(vault_path).expanduser().resolve()

    home = Path.home().resolve()
    is_safe = False

    if path.is_relative_to(home):
        is_safe = True
    elif path.is_relative_to(Path("/mnt")):
        if path == Path("/mnt") or (len(path.parts) == 3 and path.parts[1] == "mnt"):
            raise ValueError("不允许直接写入挂载根目录或驱动器根目录")
        is_safe = True

    if not is_safe:
        raise ValueError("Obsidian 仓库路径必须位于用户主目录下或 WSL 挂载目录 (/mnt/) 下，且不能是敏感系统/配置目录")

    sensitive_dirs = {".ssh", ".gnupg", ".config", ".gemini"}
    if any(part.lower() in sensitive_dirs for part in path.parts):
        raise ValueError("Obsidian 仓库路径包含敏感配置目录")

    if not path.exists():
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise Exception(f"Unable to create Obsidian vault path: {exc}") from exc

    video = data.get("video") or {}
    title = video.get("title") or "Video Summary"
    filename = sanitize_filename(title)

    from core.export import to_markdown
    md_content = to_markdown(data)
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")

    for index in count():
        suffix = "" if index == 0 else f"_{timestamp}" if index == 1 else f"_{timestamp}_{index - 1}"
        file_path = path / f"{filename}{suffix}.md"
        try:
            handle = file_path.open("x", encoding="utf-8")
        except FileExistsError:
            continue
        with handle:
            handle.write(md_content)
        return str(file_path)
