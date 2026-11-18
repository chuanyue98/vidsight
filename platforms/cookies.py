"""Unified cookie source for the platform extractors.

Resolves "what cookies do I have for platform X" from one place, in priority
order, so extractors (douyin / xiaohongshu / zhihu …) stop each rolling their
own ad-hoc handling. The runtime store (`set_cookies`) is the seam a future
browser-extension sync ("CookieBridge"-style) can push live login state into,
without touching any extractor.
"""

from __future__ import annotations

import os
import threading

# platform -> flat "name=value; ..." header, injected at runtime (e.g. by a
# cookie-sync endpoint). Checked before on-disk env files.
_RUNTIME: dict[str, str] = {}
_RUNTIME_LOCK = threading.Lock()

GENERIC_ENV = "VIDSIGHT_COOKIE_FILE"


def set_cookies(platform: str, raw_cookies: str) -> None:
    """Inject cookies for a platform at runtime (overrides env files)."""
    header = parse_cookie_header(raw_cookies)
    key = platform.lower()
    with _RUNTIME_LOCK:
        if header:
            _RUNTIME[key] = header
        else:
            _RUNTIME.pop(key, None)


def clear_cookies(platform: str | None = None) -> None:
    with _RUNTIME_LOCK:
        if platform is None:
            _RUNTIME.clear()
        else:
            _RUNTIME.pop(platform.lower(), None)


def platform_env(platform: str) -> str:
    """Env var holding a per-platform cookie file path, e.g.
    ``VIDSIGHT_DOUYIN_COOKIE_FILE``."""
    return f"VIDSIGHT_{platform.upper()}_COOKIE_FILE"


def cookie_header(platform: str, raw_cookies: str | None = None) -> str:
    """Return a flat ``name=value; ...`` Cookie header for the platform, or "".

    Priority: explicit ``raw_cookies`` arg > runtime store > per-platform env
    file > generic env file."""
    key = platform.lower()

    if raw_cookies:
        header = parse_cookie_header(raw_cookies)
        if header:
            return header

    with _RUNTIME_LOCK:
        if key in _RUNTIME:
            return _RUNTIME[key]

    for env in (platform_env(platform), GENERIC_ENV):
        path = os.environ.get(env, "").strip()
        if path and os.path.exists(path):
            header = parse_cookie_header(_read_file(path))
            if header:
                return header

    return ""


def _read_file(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            return handle.read()
    except OSError:
        return ""


def parse_cookie_header(raw_cookies: str) -> str:
    """Build a "name=value; ..." Cookie header from a Netscape cookie file or
    an already-flat cookie string."""
    pairs: dict[str, str] = {}
    for raw_line in raw_cookies.splitlines():
        line = raw_line.rstrip("\r\n").lstrip()
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        if not line or line.startswith("#"):
            continue
        if "\t" in line:
            parts = line.split("\t", 6)
            if len(parts) >= 7:
                parts[5] = parts[5].strip()
                parts[6] = parts[6].strip()
        else:
            line = line.strip()
            parts = line.split()
        # Netscape format: domain, flag, path, secure, expires, name, value.
        # Columns 2 (include-subdomains) and 4 (secure) are always TRUE/FALSE —
        # check them so a spaced flat cookie string isn't misread as Netscape.
        if len(parts) >= 7 and parts[1].upper() in ("TRUE", "FALSE") and parts[3].upper() in ("TRUE", "FALSE"):
            name, value = parts[5], parts[6]
            if name:
                pairs[name] = value
            continue
        # Fall back to flat "name=value; name2=value2" form on this line
        for chunk in line.split(";"):
            chunk = chunk.strip()
            if "=" in chunk:
                name, _, value = chunk.partition("=")
                name = name.strip()
                if name:
                    pairs[name] = value.strip()
    return "; ".join(f"{name}={value}" for name, value in pairs.items())
