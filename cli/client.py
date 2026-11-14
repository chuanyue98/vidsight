"""Hybrid Client-Server Architecture support for Vidsight CLI.

Probes the local Vidsight web server (port 8527 by default) and delegates
CLI commands to HTTP/SSE API endpoints when available.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_SERVER_URL = "http://127.0.0.1:8527"


def get_server_url(server_url: str | None = None) -> str:
    """Resolve active server base URL."""
    if server_url:
        return server_url.rstrip("/")
    env_url = os.environ.get("VIDSIGHT_SERVER_URL")
    if env_url:
        return env_url.rstrip("/")
    return DEFAULT_SERVER_URL


def is_server_available(server_url: str | None = None, timeout: float = 0.5) -> bool:
    """Probe /api/config with a strict timeout to check server health.

    Returns True only when the endpoint returns 200 OK and valid JSON containing
    the 'asr_hardware' key.
    """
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


def _parse_sse_events(response_fp):
    """Yield parsed JSON data payloads from an SSE event stream."""
    for line_bytes in response_fp:
        line = line_bytes.decode("utf-8", errors="replace")
        if line.startswith("data:"):
            data_str = line[5:].strip()
            if data_str:
                try:
                    yield json.loads(data_str)
                except json.JSONDecodeError:
                    yield {"raw": data_str}


def _render_analyses_table(items: list[dict[str, Any]]) -> str:
    """Render a clean tabular view for list and search results."""
    if not items:
        return "没有找到记录。"
    header = f"{'ID':<20} {'Title':<40} {'Source':<10} {'Duration':<10} {'Created At'}"
    out = [header, "-" * len(header)]
    for item in items:
        item_id = str(item.get("id") or "")
        title = str(item.get("title") or "Untitled")
        if len(title) > 38:
            title = title[:35] + "..."
        source = str(item.get("platform") or item.get("source") or "unknown")
        dur = item.get("duration") or 0
        try:
            m, s = divmod(int(float(dur)), 60)
            h, m = divmod(m, 60)
            dur_str = f"{h:02}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"
        except (ValueError, TypeError):
            dur_str = "00:00"
        created_at = str(item.get("created_at") or "")[:19]
        out.append(f"{item_id:<20} {title:<40} {source:<10} {dur_str:<10} {created_at}")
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
            from pathlib import Path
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

            url = f"{base}/api/analyses/{urllib.parse.quote(parsed.id)}/export/{fmt}"
            req = urllib.request.Request(url, headers={"Host": urllib.parse.urlparse(base).netloc or "127.0.0.1:8527"})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    content = resp.read().decode("utf-8")
                    if parsed.output:
                        out_p = Path(parsed.output)
                        out_p.parent.mkdir(parents=True, exist_ok=True)
                        out_p.write_text(content, encoding="utf-8")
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

            url = f"{base}/api/analyses/{urllib.parse.quote(parsed.id)}/ask"
            body: dict[str, Any] = {
                "question": parsed.question,
                "model": parsed.model,
                "api_key": parsed.api_key or os.environ.get("DEEPSEEK_API_KEY", ""),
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
                with urllib.request.urlopen(req, timeout=60) as resp:
                    res_json = json.loads(resp.read().decode("utf-8"))
                    print(res_json.get("answer", ""))
                return 0
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    print(f"错误: 未找到分析记录 {parsed.id!r}", file=sys.stderr)
                else:
                    err_msg = exc.read().decode("utf-8", errors="replace")
                    print(f"错误: 问答失败 (HTTP {exc.code}): {err_msg}", file=sys.stderr)
                return 1

        elif command == "summarize":
            from pathlib import Path

            import httpx

            from cli.summarize import build_parser
            from core.export import to_markdown

            parsed = build_parser().parse_args(args)
            # Transcript files already contain text; the media-upload endpoint
            # runs ASR, so keep this input on the local text workflow.
            if parsed.transcript_file:
                return None
            target = parsed.url
            if not target:
                return None
            target_path = None if target.startswith(("http://", "https://")) else Path(target)
            if target_path is not None and not target_path.is_file():
                return None

            payload = {
                "model": parsed.model,
                "api_key": parsed.api_key or os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("DeepSeek-API_KEY") or os.environ.get("OPENAI_API_KEY") or "",
                "key_point_count": max(1, parsed.bullets),
                "allow_asr": not parsed.no_asr,
                "asr_model": parsed.asr_model,
                "asr_language": parsed.asr_language,
                "keep_files": parsed.keep_files,
            }
            if parsed.api_base:
                payload["api_base"] = parsed.api_base
            if parsed.work_dir:
                payload["work_dir"] = parsed.work_dir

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

        elif command == "transcribe":
            from cli.transcribe import main as local_transcribe_main
            # Execute locally directly with --local-only to prevent recursion
            return local_transcribe_main(args + ["--local-only"])

    except Exception as exc:
        print(f"服务端调用异常 ({exc})，将降级为本地直接处理...", file=sys.stderr)
        return None

    return 0
