"""Stable platform failure codes and public hints for resolver and task callers."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from ssl import SSLEOFError
from urllib.error import HTTPError, URLError

from .models import VideoSummaryError

_HINTS = {
    "invalid_url": "链接格式不正确，请复制完整的 HTTP 或 HTTPS 链接。",
    "unsafe_url": "该地址不在允许访问的范围内，请使用平台的公开链接。",
    "unsupported_url": "暂不支持该链接，请改用单条公开内容的链接。",
    "verification_required": "平台要求安全验证，请在浏览器中确认页面可以正常访问后再试。",
    "login_required": "链接可能已失效或需要登录，请重新复制公开链接，或检查该平台的登录状态。",
    "session_required": "平台要求有效的会话 Cookie，未明确要求登录。当前匿名请求无法取得内容。",
    "access_denied": "平台拒绝了本次访问，请确认内容允许公开访问。",
    "rate_limited": "平台限制了请求频率，请稍后重试。",
    "not_found": "未找到指定内容，请检查链接或确认内容是否已下架。",
    "timeout": "请求平台超时，请稍后重试。",
    "network_error": "连接平台失败或连接意外中断，请检查网络后重试。",
    "dependency_missing": "缺少提取所需的本地组件，请检查平台依赖是否已安装。",
    "response_too_large": "平台返回的数据超过大小限制，请改用较小的内容。",
    "preview_only": "只取得预览或简介，无法确认内容完整。请换用可公开阅读全文或播放完整音视频的链接。",
    "empty_content": "未提取到公开正文或媒体，请检查原页面是否有可读取的内容。",
    "extraction_failed": "平台内容解析失败，请检查链接或稍后重试。",
}


class PlatformError(VideoSummaryError):
    """Publish code and hint only. str(error) preserves the original diagnostic."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        self.hint = _HINTS[code]
        super().__init__(message or self.hint)

    @property
    def error_code(self) -> str:
        return self.code


# Legacy extractors and external tools report prose. Prefer a specific failure
# over generic fallback text (e.g. a final yt-dlp "Unsupported URL").
_RULES = (
    ("unsafe_url", r"禁止访问本地或私有内网|只允许访问指定平台"),
    ("invalid_url", r"无效的 URL|不支持的 URL 协议|URL 不能为空|invalid url"),
    ("rate_limited", r"http(?: error)? 429\b|too many requests|rate limit|请求过于频繁|限流"),
    ("verification_required", r"安全验证|访问验证|访客系统验证|验证码|captcha|bot check|not a bot"),
    (
        "dependency_missing",
        r"未安装|缺少命令|浏览器回退需要|playwright install|executable doesn't exist",
    ),
    ("response_too_large", r"超过[^。\n]{0,20}(?:体积|大小)限制"),
    ("timeout", r"超时|timed?[ -]?out|http(?: error)? (?:408|504)\b"),
    ("not_found", r"http(?: error)? (?:404|410)\b|已下架|稿件不可见|未找到指定|video unavailable"),
    ("session_required", r"cookies?\s*\(not necessarily logged[ -]in\)\s*(?:are|is) needed"),
    (
        "login_required",
        r"需要?登录|请先登录|登录后|需要?\s*cookie|http(?: error)? 401\b|sign in|log[ -]?in required|"
        r"requires? authentication|only works when logged[ -]in\b",
    ),
    ("access_denied", r"http(?: error)? (?:403|451)\b|forbidden|access denied|会员专享|付费订阅"),
    (
        "network_error",
        r"网络错误|连接失败|connection (?:reset|refused)|name resolution|net::err_|http(?: error)? 5\d\d\b|"
        r"ssleoferror|unexpected_eof_while_reading|eof occurred in violation of protocol|"
        r"\b(?:ssl|tls)\b[^\n]{0,80}\beof\b",
    ),
    (
        "empty_content",
        r"正文为空|没有可提取|未提供公开帖子|未能从[^。\n]{0,60}提取|无法从该网页提取",
    ),
    ("unsupported_url", r"暂不支持|未能识别的|unsupported url"),
)


def classify_platform_error(exc: BaseException | str) -> PlatformError:
    """Normalize typed errors, legacy VideoSummaryError and tool diagnostics."""
    if isinstance(exc, PlatformError):
        return exc
    message = str(exc)
    cause = exc.__cause__ if isinstance(exc, BaseException) else None
    if isinstance(cause, PlatformError):
        return PlatformError(cause.code, message)
    source = cause or exc
    if isinstance(source, TimeoutError):
        return PlatformError("timeout", message)
    # Do not infer a failure from user-controlled URL paths such as /captcha.
    detail = re.sub(r"https?://[^\s；。]+", "", message, flags=re.IGNORECASE)
    if isinstance(source, HTTPError):
        detail = f"{detail} HTTP {source.code}"
    for code, pattern in _RULES:
        if re.search(pattern, detail, re.IGNORECASE):
            return PlatformError(code, message)
    if isinstance(source, (ConnectionError, SSLEOFError, URLError)):
        return PlatformError("network_error", message)
    return PlatformError("extraction_failed", message)


@contextmanager
def platform_error_scope() -> Iterator[None]:
    """Normalize expected failures at public boundaries, not programming bugs."""
    try:
        yield
    except PlatformError:
        raise
    except (VideoSummaryError, TimeoutError, ConnectionError, SSLEOFError, URLError) as exc:
        raise classify_platform_error(exc) from exc
