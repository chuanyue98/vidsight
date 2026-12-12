"""Hybrid Client-Server Architecture support for Vidsight CLI.

Probes the local Vidsight web server (port 8527 by default) and delegates
CLI commands to HTTP/SSE API endpoints when available.
"""

from __future__ import annotations

import errno
import http.client
import json
import os
import socket
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_SERVER_URL = "http://127.0.0.1:8527"
_LOCAL_MEDIA_SUFFIXES = (
    ".mp3", ".mp4", ".wav", ".m4a", ".flac", ".ogg",
    ".webm", ".mkv", ".aac", ".mov", ".avi", ".m4v", ".opus",
)


def get_server_url(server_url: str | None = None) -> str:
    """Resolve active server base URL."""
    if server_url:
        return server_url.rstrip("/")
    env_url = os.environ.get("VIDSIGHT_SERVER_URL") or os.environ.get("VIDSIGHT_BASE_URL")
    if env_url:
        return env_url.strip().rstrip("/")
    return DEFAULT_SERVER_URL


def resolve_cli_api_key(explicit_key: str = "", api_base: str = "") -> str:
    """Use provider environment keys only for their official HTTPS endpoints."""
    key = (explicit_key or "").strip()
    if key:
        return key
    base = ((api_base or "").strip() or "https://api.deepseek.com/v1").rstrip("/")
    base = base.removesuffix("/chat/completions")
    if base in ("https://api.deepseek.com", "https://api.deepseek.com/v1"):
        return os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("DeepSeek-API_KEY") or ""
    if base in ("https://api.openai.com", "https://api.openai.com/v1"):
        return os.environ.get("OPENAI_API_KEY", "")
    return ""


def is_explicit_local_path(target: str) -> bool:
    """True when *target* looks like an explicit filesystem path rather than a URL/share text."""
    if not target or target.startswith(("http://", "https://")):
        return False
    return (
        target.startswith(("/", "./", "../", "~", "\\"))
        or Path(target).is_absolute()
        or target.lower().endswith(_LOCAL_MEDIA_SUFFIXES)
    )


def is_server_available(server_url: str | None = None, timeout: float = 0.5) -> bool:
    """Probe /api/config with a strict timeout to check server health.

    Returns True only when the endpoint returns 200 OK and valid JSON containing
    the 'asr_hardware' key.
    """
    from core.runtime import allow_service_discovery

    if server_url is None and not allow_service_discovery():
        return False
    base = get_server_url(server_url)
    endpoint = f"{base}/api/config"
    try:
        parsed = urllib.parse.urlparse(base)
        host = parsed.netloc or "127.0.0.1:8527"
        req = urllib.request.Request(
            endpoint,
            headers={"User-Agent": "vidsight-cli", "Host": host},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None)
            if status is None:
                status = getattr(resp, "getcode", lambda: 200)()
            if status != 200:
                return False
            raw = resp.read()
            data = json.loads(raw.decode("utf-8"))
            return isinstance(data, dict) and "asr_hardware" in data
    except Exception:
        return False


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad_display(text: str, width: int) -> str:
    if _display_width(text) > width:
        out: list[str] = []
        used = 0
        for ch in text:
            w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
            if used + w > max(0, width - 3):
                break
            out.append(ch)
            used += w
        text = "".join(out) + "..."
    return text + " " * max(0, width - _display_width(text))


def _render_analyses_table(items: list[dict[str, Any]]) -> str:
    """Render a clean tabular view for list and search results."""
    if not items:
        return "没有找到记录。"
    header = f"{'ID':<20} {'Title':<40} {'Source':<10} {'Duration':<10} {'Created At'}"
    out = [header, "-" * len(header)]
    for item in items:
        item_id = str(item.get("id") or "")
        title = str(item.get("title") or "Untitled")
        source = str(item.get("platform") or item.get("source") or "unknown")
        dur = item.get("duration") or 0
        try:
            m, s = divmod(int(float(dur)), 60)
            h, m = divmod(m, 60)
            dur_str = f"{h:02}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"
        except (ValueError, TypeError, OverflowError):
            dur_str = "00:00"
        created_at = str(item.get("created_at") or "")[:19]
        id_col = item_id + " " * max(0, 20 - _display_width(item_id))
        out.append(
            f"{id_col} {_pad_display(title, 40)} "
            f"{_pad_display(source, 10)} {dur_str:<10} {created_at}"
        )
    return "\n".join(out)


def delegate_api_call(
    command: str,
    argv: list[str] | None = None,
    server_url: str | None = None,
) -> int | None:
    """Delegate CLI command execution to the running web server."""
    base = get_server_url(server_url)
    args = list(argv or [])

    try:
        if command == "list":
            import argparse
            parser = argparse.ArgumentParser(prog="vidsight list")
            parser.add_argument("--limit", type=int, default=24)
            parser.add_argument("--offset", type=int, default=0)
            parser.add_argument("--source", default="")
            parser.add_argument("--json", action="store_true")
            parser.add_argument("--local-only", action="store_true")
            parser.add_argument("--no-server", action="store_true")
            parsed, _ = parser.parse_known_args(args)
            if parsed.limit < 1 or parsed.limit > 500 or parsed.offset < 0:
                return None

            query_params = urllib.parse.urlencode({
                "limit": parsed.limit,
                "offset": parsed.offset,
                "source": parsed.source,
            })
            url = f"{base}/api/analyses?{query_params}"
            req = urllib.request.Request(url, headers={"Host": urllib.parse.urlparse(base).netloc or "127.0.0.1:8527"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if parsed.json:
                    print(json.dumps(data, ensure_ascii=False, indent=2))
                else:
                    items = data.get("items", [])
                    print(_render_analyses_table(items))
            return 0

        elif command == "search":
            import argparse
            parser = argparse.ArgumentParser(prog="vidsight search")
            parser.add_argument("query", nargs="?", default="")
            parser.add_argument("--limit", type=int, default=24)
            parser.add_argument("--offset", type=int, default=0)
            parser.add_argument("--json", action="store_true")
            parser.add_argument("--local-only", action="store_true")
            parser.add_argument("--no-server", action="store_true")
            parsed, _ = parser.parse_known_args(args)
            if parsed.limit < 1 or parsed.limit > 500 or parsed.offset < 0:
                return None

            query_params = urllib.parse.urlencode({
                "q": parsed.query,
                "limit": parsed.limit,
                "offset": parsed.offset,
            })
            url = f"{base}/api/analyses?{query_params}"
            req = urllib.request.Request(url, headers={"Host": urllib.parse.urlparse(base).netloc or "127.0.0.1:8527"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if parsed.json:
                    print(json.dumps(data, ensure_ascii=False, indent=2))
                else:
                    items = data.get("items", [])
                    print(_render_analyses_table(items))
            return 0

        elif command == "export":
            import argparse
            parser = argparse.ArgumentParser(prog="vidsight export")
            parser.add_argument("id")
            parser.add_argument("format")
            parser.add_argument("--output", "-o", default="")
            parser.add_argument("--local-only", action="store_true")
            parser.add_argument("--no-server", action="store_true")
            parsed, _ = parser.parse_known_args(args)

            fmt = parsed.format.lower()
            if fmt == "md":
                fmt = "markdown"
            elif fmt == "txt":
                fmt = "text"

            url = f"{base}/api/analyses/{urllib.parse.quote(parsed.id, safe='')}/export/{fmt}"
            req = urllib.request.Request(url, headers={"Host": urllib.parse.urlparse(base).netloc or "127.0.0.1:8527"})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    content = resp.read().decode("utf-8")
                    if parsed.output:
                        out_p = Path(parsed.output)
                        try:
                            out_p.parent.mkdir(parents=True, exist_ok=True)
                            out_p.write_text(content, encoding="utf-8")
                        except OSError as exc:
                            print(f"错误: 写入文件失败: {exc}", file=sys.stderr)
                            return 1
                    else:
                        print(content)
                return 0
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    print(f"错误: 未找到分析记录 {parsed.id!r}", file=sys.stderr)
                else:
                    print(f"错误: 导出失败 (HTTP {exc.code})", file=sys.stderr)
                return 1

        elif command == "ask":
            import argparse
            parser = argparse.ArgumentParser(prog="vidsight ask")
            parser.add_argument("id")
            parser.add_argument("question")
            parser.add_argument("--model", default="deepseek-chat")
            parser.add_argument("--api-key", default="")
            parser.add_argument("--api-base", default="")
            parser.add_argument("--local-only", action="store_true")
            parser.add_argument("--no-server", action="store_true")
            parsed, _ = parser.parse_known_args(args)

            url = f"{base}/api/analyses/{urllib.parse.quote(parsed.id, safe='')}/ask"
            body: dict[str, Any] = {
                "question": parsed.question,
                "model": parsed.model,
                "api_key": resolve_cli_api_key(parsed.api_key, parsed.api_base),
            }
            if parsed.api_base:
                body["api_base"] = parsed.api_base

            req_data = json.dumps(body).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=req_data,
                headers={
                    "Content-Type": "application/json",
                    "Host": urllib.parse.urlparse(base).netloc or "127.0.0.1:8527",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    res_json = json.loads(resp.read().decode("utf-8"))
                    if res_json.get("truncated"):
                        print("提示: 视频转写内容较长，问答仅基于前段截断内容。", file=sys.stderr)
                    print(res_json.get("answer", ""))
                return 0
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    with exc:
                        if exc.code != 404:
                            detail = exc.read(2048).decode("utf-8", errors="replace").strip()
                except (OSError, ValueError, http.client.HTTPException):
                    pass  # Preserve the HTTP failure even when its body can't be read.
                if exc.code == 404:
                    print(f"错误: 未找到分析记录 {parsed.id!r}", file=sys.stderr)
                else:
                    suffix = f": {detail}" if detail else ""
                    print(f"错误: 问答失败 (HTTP {exc.code}){suffix}", file=sys.stderr)
                return 1
            except Exception as exc:
                reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
                could_not_connect = isinstance(reason, (ConnectionRefusedError, socket.gaierror)) or (
                    isinstance(reason, OSError)
                    and reason.errno in (errno.ECONNREFUSED, errno.ENETUNREACH, errno.EHOSTUNREACH)
                )
                if could_not_connect:
                    print(f"服务端连接失败 ({exc})，将降级为本地直接处理...", file=sys.stderr)
                    return None
                # An incomplete response does not mean the server didn't run the LLM.
                print(f"错误: 服务端问答失败: {exc}", file=sys.stderr)
                return 1

        elif command == "summarize":
            import httpx

            from cli.summarize import build_parser
            from core.export import to_markdown
            from core.textproc import normalize_url

            parsed = build_parser().parse_args(args)
            # Transcript files, --keep-files, and --work-dir require local filesystem access.
            if parsed.transcript_file or parsed.keep_files or parsed.work_dir:
                return None
            target = parsed.url
            if not target:
                return None
            normalized_target = normalize_url(target)
            if normalized_target.startswith(("http://", "https://")):
                target_path = None
                target = normalized_target
            else:
                target_path = Path(target)
                if not target_path.is_file():
                    return None

            payload: dict[str, Any] = {
                "model": parsed.model,
                "api_key": resolve_cli_api_key(parsed.api_key, parsed.api_base),
                "key_point_count": max(1, parsed.bullets),
                "allow_asr": not parsed.no_asr,
                "asr_model": parsed.asr_model,
                "asr_language": parsed.asr_language,
                "force": bool(getattr(parsed, "force", False)),
            }
            if getattr(parsed, "asr_backend", ""):
                payload["asr_backend"] = parsed.asr_backend
            if getattr(parsed, "asr_api_base", ""):
                payload["asr_api_base"] = parsed.asr_api_base
            if getattr(parsed, "asr_api_key", ""):
                payload["asr_api_key"] = parsed.asr_api_key
            if parsed.api_base:
                payload["api_base"] = parsed.api_base

            headers = {"Host": urllib.parse.urlparse(base).netloc or "127.0.0.1:8527"}
            result = None

            def consume(response):
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        event = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    if event.get("error"):
                        raise RuntimeError(event["error"])
                    if event.get("msg"):
                        print(event["msg"], file=sys.stderr)
                    if event.get("done") and isinstance(event.get("payload"), dict):
                        return event["payload"]
                raise RuntimeError("服务端未返回有效总结内容（分析流未完成）")

            # Once a request has begun, report failure without repeating the
            # analysis locally: the server may already have spent tokens/saved.
            try:
                with httpx.Client(timeout=httpx.Timeout(1800, connect=10)) as client:
                    if target_path is not None:
                        with target_path.open("rb") as handle:
                            files = {"file": (target_path.name, handle, "application/octet-stream")}
                            data = {key: str(value).lower() if isinstance(value, bool) else str(value) for key, value in payload.items()}
                            with client.stream("POST", f"{base}/api/analyze/local", files=files, data=data, headers=headers) as response:
                                result = consume(response)
                    else:
                        with client.stream("POST", f"{base}/api/analyze", json={"url": target, **payload}, headers=headers) as response:
                            result = consume(response)
                rendered = (
                    json.dumps(result["summary"], ensure_ascii=False, indent=2)
                    if parsed.format == "json" else to_markdown(result)
                )
                if parsed.output:
                    output = Path(parsed.output)
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_text(rendered + "\n", encoding="utf-8")
                else:
                    print(rendered)
                return 0
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                print(f"服务端连接失败 ({exc})，将降级为本地直接处理...", file=sys.stderr)
                return None
            except httpx.HTTPStatusError as exc:
                print(f"错误: 服务端请求失败 (HTTP {exc.response.status_code})", file=sys.stderr)
                return 1
            except Exception as exc:
                print(f"错误: 服务端总结失败: {exc}", file=sys.stderr)
                return 1

    except Exception as exc:
        print(f"服务端调用异常 ({exc})，将降级为本地直接处理...", file=sys.stderr)
        return None

    return 0
