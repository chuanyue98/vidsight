"""Offline tests for the synchronous Playwright boundary (no browser install needed)."""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier, Event, get_ident
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core import VideoSummaryError
from core.platform_errors import PlatformError
from platforms import browser_html as browser

URL = "https://article.example/post/123"
HOSTS = ("article.example",)


class DriverError(Exception):
    pass


@pytest.fixture
def driver(monkeypatch):
    browser.close_browser_pool()
    state = SimpleNamespace(launches=[], contexts=[], stopped=[], wrong_thread=[], idle=Event())

    @contextmanager
    def sync_playwright():
        owner = get_ident()

        def check():
            if get_ident() != owner:
                state.wrong_thread.append(get_ident())

        def launch(*, args):
            check()
            instance = SimpleNamespace(owner=owner, args=args, closed=False, connected=True)
            state.launches.append(instance)

            def close():
                check()
                instance.closed = True

            def new_context(**options):
                check()
                context = SimpleNamespace(options=options, closed=False, owner=owner)
                state.contexts.append(context)

                def close_context():
                    check()
                    context.closed = True

                context.close = close_context
                return context

            instance.new_context = new_context
            instance.is_connected = lambda: instance.connected
            instance.close = close
            return instance

        try:
            yield SimpleNamespace(chromium=SimpleNamespace(launch=launch))
        finally:
            check()
            state.stopped.append(owner)
            state.idle.set()

    api = SimpleNamespace(Error=DriverError, sync_playwright=sync_playwright)
    monkeypatch.setitem(sys.modules, "playwright", SimpleNamespace(sync_api=api))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)

    def read(context, url, hosts, selector):
        assert get_ident() == context.owner
        return "page", url

    monkeypatch.setattr(browser, "_read_html", read)
    try:
        yield state
    finally:
        browser.close_browser_pool()
        assert not state.wrong_thread
        assert all(context.closed for context in state.contexts)
        assert all(instance.closed for instance in state.launches)
        assert len(state.stopped) == len(state.launches)


def test_reuses_process_not_context_across_callers_and_closes(driver):
    fetch = browser.fetch_public_browser_html
    assert fetch(URL, hosts=HOSTS) == ("page", URL)
    with ThreadPoolExecutor(1) as caller:
        assert caller.submit(fetch, URL, hosts=HOSTS, rendered_selector="article").result() == (
            "page",
            URL,
        )
    first, second = driver.contexts
    assert first is not second and first.closed and second.closed
    assert first.options == dict(
        java_script_enabled=False, service_workers="block", accept_downloads=False
    )
    assert second.options == {**first.options, "java_script_enabled": True}
    assert len(driver.launches) == 1
    assert driver.launches[0].owner != get_ident()
    assert not driver.launches[0].closed
    browser.close_browser_pool()
    browser.close_browser_pool()
    assert driver.launches[0].closed and driver.stopped == [first.owner]
    fetch(URL, hosts=HOSTS)
    assert len(driver.launches) == 2


def test_does_not_share_dns_allowlists_or_reuse_dead_browser(driver):
    for host in ("a.example", "b.example", "a.example", "c.example"):
        browser.fetch_public_browser_html(f"https://{host}/", hosts=(host,))
    assert [proc.args for proc in driver.launches] == [
        [f"--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE {h}.example"] for h in "abc"
    ]
    assert driver.launches[0].closed
    driver.launches[-1].connected = False
    browser.fetch_public_browser_html("https://c.example/", hosts=("c.example",))
    assert len(driver.launches) == 4 and driver.launches[-2].closed


def test_pool_caps_concurrency_and_drains(driver, monkeypatch):
    barrier = Barrier(2, timeout=5)

    def read(context, url, hosts, selector):
        barrier.wait()
        return "ok", url

    monkeypatch.setattr(browser, "_read_html", read)
    with ThreadPoolExecutor(6) as callers:
        futures = [
            callers.submit(browser.fetch_public_browser_html, URL, hosts=HOSTS) for _ in range(6)
        ]
        assert all(f.result(timeout=10) == ("ok", URL) for f in futures)
    assert len(driver.contexts) == 6
    assert len({ctx.owner for ctx in driver.contexts}) == len(driver.launches) == 2


def test_idle_reap_and_restart(driver, monkeypatch):
    monkeypatch.setattr(browser, "_IDLE_SECONDS", 0.02)
    browser.fetch_public_browser_html(URL, hosts=HOSTS)
    assert driver.idle.wait(timeout=5) and driver.launches[0].closed
    browser.fetch_public_browser_html(URL, hosts=HOSTS)
    assert len(driver.launches) == 2


def test_error_closes_context_and_broken_driver(driver, monkeypatch):
    def fail(*args):
        raise DriverError("navigation failed")

    monkeypatch.setattr(browser, "_read_html", fail)
    with pytest.raises(VideoSummaryError, match="navigation failed"):
        browser.fetch_public_browser_html(URL, hosts=HOSTS)
    assert driver.contexts[0].closed and driver.launches[0].closed
    monkeypatch.setattr(browser, "_read_html", lambda *args: ("ok", URL))
    assert browser.fetch_public_browser_html(URL, hosts=HOSTS) == ("ok", URL)
    assert len(driver.launches) == 2


def test_validation_failure_discards_context_not_healthy_process(driver, monkeypatch):
    def reject(*args):
        raise PlatformError("response_too_large")

    monkeypatch.setattr(browser, "_read_html", reject)
    with pytest.raises(PlatformError) as caught:
        browser.fetch_public_browser_html(URL, hosts=HOSTS)
    assert caught.value.code == "response_too_large"
    assert driver.contexts[0].closed and not driver.launches[0].closed
    monkeypatch.setattr(browser, "_read_html", lambda *args: ("ok", URL))
    browser.fetch_public_browser_html(URL, hosts=HOSTS)
    assert len(driver.contexts) == 2 and len(driver.launches) == 1


def test_missing_chromium_releases_driver_on_launch_failure(driver, monkeypatch):
    stopped = []

    @contextmanager
    def missing():
        owner = get_ident()

        def launch(*, args):
            raise DriverError("Executable doesn't exist")

        try:
            yield SimpleNamespace(chromium=SimpleNamespace(launch=launch))
        finally:
            stopped.append(get_ident() == owner)

    monkeypatch.setattr(sys.modules["playwright.sync_api"], "sync_playwright", missing)
    with pytest.raises(PlatformError, match="Chromium") as caught:
        browser.fetch_public_browser_html(URL, hosts=HOSTS)
    assert caught.value.code == "dependency_missing" and stopped == [True]


def test_rejects_other_hosts_before_launch_and_reports_missing_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    for url in (
        "http://article.example/",
        "https://article.example.other/",
        "https://u@article.example/",
    ):
        with pytest.raises(PlatformError) as caught:
            browser.fetch_public_browser_html(url, hosts=HOSTS)
        assert caught.value.code == "unsafe_url"
    with pytest.raises(PlatformError, match="playwright install chromium") as caught:
        browser.fetch_public_browser_html(URL, hosts=HOSTS)
    assert caught.value.code == "dependency_missing"


@pytest.mark.parametrize("rendered", [False, True])
def test_navigation_allowlist_csp_and_body_limit(rendered, monkeypatch):
    context = MagicMock()
    page = context.new_page.return_value
    session = context.new_cdp_session.return_value
    session.send.return_value = {"frameTree": {"frame": {"id": "main"}}}
    page.url = URL + "?reload=1"
    page.content.return_value = "正文"
    response = page.goto.return_value
    response.url = URL
    response.headers = {"content-type": "text/html; charset=utf-8"}
    response.body.return_value = b"body"
    selector = "article" if rendered else None
    assert browser._read_html(context, URL, HOSTS, selector) == (
        ("正文", page.url) if rendered else ("body", URL)
    )
    page.goto.assert_called_once_with(URL, wait_until="domcontentloaded", timeout=15_000)
    ws = MagicMock()
    page.route_web_socket.call_args.args[1](ws)
    ws.close.assert_called_once()
    intercept = session.on.call_args.args[1]

    def request(target=URL, method="GET", **changes):
        event = {
            "requestId": "r",
            "frameId": "main",
            "resourceType": "Document",
            "request": {"url": target, "method": method},
        }
        intercept({**event, **changes})
        return session.send.call_args.args[0]

    assert request() == "Fetch.continueRequest"
    assert session.send.call_args.args[1]["interceptResponse"] is rendered
    assert request("https://other.example/", redirectedRequestId="x") == "Fetch.failRequest"
    assert request(method="POST") == "Fetch.failRequest"
    assert request(frameId="sub") == "Fetch.failRequest"
    assert request(resourceType="Script") == "Fetch.failRequest"
    assert request(URL + "/other", redirectedRequestId="x") == (
        "Fetch.failRequest" if rendered else "Fetch.continueRequest"
    )
    if rendered:
        assert request(page.url) == "Fetch.continueRequest"
        assert request(responseStatusCode=200) == "Fetch.continueResponse"
        assert session.send.call_args.args[1]["responseHeaders"] == [
            {"name": "Content-Security-Policy", "value": browser._RENDER_POLICY}
        ]
        page.url = URL + "/unrelated"
        with pytest.raises(VideoSummaryError, match="指定文章"):
            browser._read_html(context, URL, HOSTS, selector)
        page.url = URL
    monkeypatch.setattr(browser, "MAX_TEXT_FETCH_BYTES", 3)
    with pytest.raises(PlatformError, match="体积限制"):
        browser._read_html(context, URL, HOSTS, selector)
    response.headers["content-length"] = "100"
    response.body.return_value = b""
    page.content.return_value = ""
    with pytest.raises(PlatformError, match="体积限制"):
        browser._read_html(context, URL, HOSTS, selector)
