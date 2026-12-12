"""Fetch public pages in fresh contexts on up to two reusable Chromium workers."""

from __future__ import annotations

import atexit
import logging
from concurrent.futures import Future
from contextlib import ExitStack, closing
from queue import Empty, Queue
from threading import BoundedSemaphore, Lock, Thread
from typing import Any
from urllib.parse import urlsplit

from core import VideoSummaryError
from core.net import MAX_TEXT_FETCH_BYTES, decode_text_bytes
from core.platform_errors import PlatformError

from .browser_runtime import INSTALL_HINT, launch_chromium
from .media_helpers import detect_html_charset

_MAX_BROWSERS = 2
_BROWSER_SLOTS = BoundedSemaphore(_MAX_BROWSERS)
_IDLE_SECONDS = 60
_POOL_LOCK = Lock()
_WORKERS: list[_BrowserWorker] = []
_RENDER_POLICY = (
    "default-src 'none'; script-src 'unsafe-inline'; sandbox allow-scripts allow-same-origin"
)
_LOG = logging.getLogger(__name__)


def _allowed_url(url: str, hosts: tuple[str, ...]) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme == "https" and parsed.netloc in hosts
    except ValueError:
        return False


class _BrowserWorker:
    """Own the sync driver, browser, contexts and their teardown on one thread."""

    def __init__(self) -> None:
        self.busy = False
        self.hosts: tuple[str, ...] = ()
        self.jobs: Queue[tuple[str, tuple[str, ...], str | None, Future] | None] = Queue()
        self.thread = Thread(target=self._run, name="public-html", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        resources = ExitStack()
        browser = None

        def reset() -> None:
            nonlocal browser
            browser = None
            try:
                resources.close()
            except Exception:
                _LOG.warning("Failed to close public HTML browser", exc_info=True)

        try:
            while True:
                try:
                    job = self.jobs.get(timeout=_IDLE_SECONDS if browser is not None else None)
                except Empty:
                    reset()
                    continue
                if job is None:
                    return
                url, hosts, selector, result = job
                try:
                    # Resolver rules are process-wide: never widen or reuse a
                    # different platform's DNS allowlist, even in a new context.
                    if browser is None or hosts != self.hosts or not browser.is_connected():
                        reset()
                        browser = _launch_browser(resources, hosts)
                        self.hosts = hosts
                    with closing(
                        browser.new_context(
                            java_script_enabled=selector is not None,
                            service_workers="block",
                            accept_downloads=False,
                        )
                    ) as context:
                        value = _read_html(context, url, hosts, selector)
                except BaseException as exc:
                    if browser is None or not isinstance(exc, VideoSummaryError):
                        reset()
                    result.set_exception(exc)
                else:
                    result.set_result(value)
                finally:
                    # Don't pin a large document or an exception traceback while idle.
                    del job, result
                    context = value = None
        finally:
            reset()


def _launch_browser(resources: ExitStack, hosts: tuple[str, ...]) -> Any:
    from playwright.sync_api import sync_playwright

    playwright = resources.enter_context(sync_playwright())
    rules = ", ".join(("MAP * ~NOTFOUND", *(f"EXCLUDE {host}" for host in hosts)))
    browser = launch_chromium(playwright, args=[f"--host-resolver-rules={rules}"])
    resources.callback(browser.close)
    return browser


def close_browser_pool() -> None:
    """Drain active work, close browsers on their owner threads and allow later reuse."""
    with _POOL_LOCK:
        for worker in _WORKERS:
            worker.jobs.put(None)
        for worker in _WORKERS:
            worker.thread.join()
        _WORKERS.clear()


atexit.register(close_browser_pool)


def fetch_public_browser_html(
    url: str, *, hosts: tuple[str, ...], rendered_selector: str | None = None
) -> tuple[str, str]:
    """Read the HTML document, optionally allowing same-path navigation while rendering."""
    if not _allowed_url(url, hosts):
        raise PlatformError("unsafe_url", "浏览器只允许访问指定平台的 HTTPS 页面。")
    try:
        from playwright.sync_api import Error
    except ImportError as exc:
        raise PlatformError(
            "dependency_missing", f"浏览器回退需要 Playwright。安装命令：{INSTALL_HINT}"
        ) from exc

    hosts = tuple(sorted(set(hosts)))
    with _BROWSER_SLOTS:
        result: Future[tuple[str, str]] = Future()
        with _POOL_LOCK:
            idle = [worker for worker in _WORKERS if not worker.busy]
            worker = next((w for w in idle if w.hosts == hosts), None)
            if worker is None:
                if len(_WORKERS) < _MAX_BROWSERS:
                    worker = _BrowserWorker()
                    _WORKERS.append(worker)
                else:
                    worker = idle[0]
            worker.busy = True
            worker.jobs.put((url, hosts, rendered_selector, result))
        try:
            return result.result()
        except Error as exc:
            raise VideoSummaryError(f"加载公开页面失败: {exc}") from exc
        finally:
            with _POOL_LOCK:
                worker.busy = False


def _read_html(
    context: Any, url: str, hosts: tuple[str, ...], rendered_selector: str | None
) -> tuple[str, str]:
    page = context.new_page()
    page.route_web_socket("**/*", lambda route: route.close())
    session = context.new_cdp_session(page)
    main_frame = session.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
    path = urlsplit(url).path

    def restrict_request(event: dict[str, Any]) -> None:
        request = event["request"]
        target = request["url"]
        params = {"requestId": event["requestId"]}
        if "responseStatusCode" in event or "responseErrorReason" in event:
            if event.get("responseStatusCode") == 200:
                # Sandbox inline rendering in the document's own origin. It may reload
                # itself but cannot open other targets or start network subrequests.
                session.send(
                    "Fetch.continueResponse",
                    {
                        **params,
                        "responseCode": 200,
                        "responseHeaders": [
                            *event.get("responseHeaders", []),
                            {"name": "Content-Security-Policy", "value": _RENDER_POLICY},
                        ],
                    },
                )
            else:
                session.send("Fetch.continueResponse", params)
            return
        # Unlike Playwright page.route(), CDP checks every redirect hop.
        if (
            event["resourceType"] == "Document"
            and event.get("frameId") == main_frame
            and request["method"] == "GET"
            and _allowed_url(target, hosts)
            and (
                target == url
                or (rendered_selector is None and "redirectedRequestId" in event)
                or (rendered_selector is not None and urlsplit(target).path == path)
            )
        ):
            session.send(
                "Fetch.continueRequest",
                {**params, "interceptResponse": rendered_selector is not None},
            )
        else:
            session.send("Fetch.failRequest", {**params, "errorReason": "BlockedByClient"})

    session.on("Fetch.requestPaused", restrict_request)
    session.send("Fetch.enable")
    response = page.goto(url, wait_until="domcontentloaded", timeout=15_000)
    if response is None or not _allowed_url(response.url, hosts):
        raise VideoSummaryError("浏览器未取得该平台的公开页面。")
    if not response.ok:
        raise VideoSummaryError(f"浏览器请求失败: HTTP {response.status}")
    headers = response.headers
    if "text/html" not in headers.get("content-type", ""):
        raise VideoSummaryError("浏览器收到的响应不是 HTML 页面。")
    declared_size = headers.get("content-length", "")
    if declared_size.isdecimal() and int(declared_size) > MAX_TEXT_FETCH_BYTES:
        raise PlatformError("response_too_large", "浏览器收到的 HTML 响应超过体积限制。")
    if rendered_selector is not None:
        page.locator(rendered_selector).first.wait_for(state="attached", timeout=5_000)
        html = page.content()
        final_url = page.url
        if not _allowed_url(final_url, hosts) or urlsplit(final_url).path != path:
            raise VideoSummaryError("浏览器未取得指定文章页面。")
        if len(html.encode("utf-8")) > MAX_TEXT_FETCH_BYTES:
            raise PlatformError("response_too_large", "浏览器收到的 HTML 响应超过体积限制。")
        return html, final_url
    data = response.body()
    if len(data) > MAX_TEXT_FETCH_BYTES:
        raise PlatformError("response_too_large", "浏览器收到的 HTML 响应超过体积限制。")
    return decode_text_bytes(data, detect_html_charset(data, headers)), response.url
