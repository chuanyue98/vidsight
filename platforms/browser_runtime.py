"""Local detection and launch policy for isolated, public Playwright sessions."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from core.platform_errors import PlatformError

INSTALL_HINT = "uv run --group playwright python -m playwright install chromium"
_MISSING = "未找到 Playwright Chromium、Google Chrome 或 Microsoft Edge。"
_NAMES = {"chromium": "Playwright Chromium", "chrome": "Google Chrome", "edge": "Microsoft Edge"}


def _executable(path: Path) -> bool:
    # Never search the current directory, PATH, network shares or browser profiles.
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        return False
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def _system_browsers() -> Iterator[tuple[str, Path]]:
    if sys.platform == "win32":
        roots = dict.fromkeys(
            os.environ.get(key)
            for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
        )
        for engine, binary in (
            ("chrome", "Google/Chrome/Application/chrome.exe"),
            ("edge", "Microsoft/Edge/Application/msedge.exe"),
        ):
            for root in roots:
                if root:
                    yield engine, Path(root) / binary
    elif sys.platform == "darwin":
        for engine, name in (("chrome", "Google Chrome"), ("edge", "Microsoft Edge")):
            yield engine, Path(f"/Applications/{name}.app/Contents/MacOS/{name}")
    elif sys.platform == "linux":
        yield "chrome", Path("/opt/google/chrome/chrome")
        yield "chrome", Path("/usr/bin/google-chrome-stable")
        yield "chrome", Path("/usr/bin/google-chrome")
        yield "edge", Path("/opt/microsoft/msedge/msedge")
        yield "edge", Path("/usr/bin/microsoft-edge-stable")
        yield "edge", Path("/usr/bin/microsoft-edge")


def _browser_cache(package: Path) -> Path:
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured == "0":
        return package / ".local-browsers"
    if configured:
        return Path(os.environ.get("INIT_CWD") or Path.cwd()) / configured
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "ms-playwright"


def _has_headless_shell(package: Path) -> bool:
    # chromium.executable_path refers to the full browser. A default headless
    # launch instead requires the separately versioned shell in browsers.json.
    try:
        manifest = json.loads((package / "browsers.json").read_text(encoding="utf-8"))
        revision = next(
            b["revision"] for b in manifest["browsers"] if b["name"] == "chromium-headless-shell"
        )
        folder = _browser_cache(package) / f"chromium_headless_shell-{revision}"
    except (OSError, ValueError, TypeError, KeyError, StopIteration, RuntimeError):
        return False
    if sys.platform == "win32":
        return _executable(folder / "chrome-headless-shell-win64/chrome-headless-shell.exe")
    arm = os.uname().machine in ("arm64", "aarch64")
    if sys.platform == "darwin":
        arch = "arm64" if arm else "x64"
        return _executable(folder / f"chrome-headless-shell-mac-{arch}/chrome-headless-shell")
    binary = (
        "chrome-linux/headless_shell"
        if arm
        else "chrome-headless-shell-linux64/chrome-headless-shell"
    )
    return _executable(folder / binary)


def browser_status() -> dict[str, bool | str]:
    """Report local files only, without starting Playwright, a driver or a browser."""
    try:
        import playwright.sync_api
    except (ImportError, OSError):
        return {"available": False, "engine": "none", "message": "未安装或无法加载 Playwright。"}

    package = Path(playwright.__file__).parent / "driver/package"
    if _has_headless_shell(package):
        engine = "chromium"
    else:
        engine = next((name for name, path in _system_browsers() if _executable(path)), "none")
    if engine == "none":
        return {"available": False, "engine": engine, "message": _MISSING}
    return {"available": True, "engine": engine, "message": f"已检测到 {_NAMES[engine]}。"}


def launch_chromium(playwright: Any, *, allow_system: bool = True, **options: Any) -> Any:
    """Let Playwright try its own shell first. Only a missing binary permits retry."""
    from playwright import sync_api

    try:
        return playwright.chromium.launch(**options)
    except sync_api.Error as exc:
        reason, _, missing = str(exc).removeprefix("BrowserType.launch: ").partition(" at ")
        if reason != "Executable doesn't exist":
            raise
        # Require Playwright's explicit missing-path diagnostic before switching engines.
        if not allow_system or not missing:
            raise PlatformError(
                "dependency_missing", f"未找到 Playwright Chromium。安装命令：{INSTALL_HINT}"
            ) from exc

    for _, path in _system_browsers():
        if not _executable(path):
            continue
        try:
            return playwright.chromium.launch(executable_path=str(path), **options)
        except sync_api.Error as exc:
            # The file can disappear between the local check and launch.
            message = str(exc).removeprefix("BrowserType.launch: ")
            if not message.startswith(
                "Failed to launch chromium because executable doesn't exist at "
            ):
                raise
    raise PlatformError("dependency_missing", f"{_MISSING}安装命令：{INSTALL_HINT}")
