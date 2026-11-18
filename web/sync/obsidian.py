from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


def sanitize_filename(name: str) -> str:
    name = re.sub(r'[\\/*?:"<>|]', "_", name).strip()
    if len(name.encode("utf-8")) > 200:
        while len(name.encode("utf-8")) > 200:
            name = name[:-1]
    return name.strip("_. ") or "summary"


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
    if not filename:
        filename = "summary"

    from core.export import to_markdown
    md_content = to_markdown(data)

    file_path = path / f"{filename}.md"
    if file_path.exists():
        ts = datetime.now().strftime("%Y%m%d%H%M%S")
        candidate = path / f"{filename}_{ts}.md"
        counter = 1
        while candidate.exists():
            candidate = path / f"{filename}_{ts}_{counter}.md"
            counter += 1
        file_path = candidate

    with open(file_path, "w", encoding="utf-8") as f:
        f.write(md_content)

    return str(file_path)
