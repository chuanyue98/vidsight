"""Offline checks for the local browser probe and public launch policy."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import pytest

from core.platform_errors import PlatformError
from platforms import browser_html
from platforms import browser_runtime as runtime
from platforms.extractors import douyin


class DriverError(Exception):
    pass


def missing_shell():
    return DriverError(
        "BrowserType.launch: Executable doesn't exist at /private/missing-shell\n..."
    )


@pytest.fixture
def driver(tmp_path, monkeypatch):
    driver = MagicMock()
    api = SimpleNamespace(Error=DriverError, sync_playwright=Mock(return_value=nullcontext(driver)))
    package = SimpleNamespace(__file__=str(tmp_path / "__init__.py"), sync_api=api)
    monkeypatch.setitem(sys.modules, "playwright", package)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    monkeypatch.setattr(runtime, "_system_browsers", lambda: iter(()))
    return driver


def binary(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    path.chmod(0o755)
    return path


@pytest.fixture
def browsers(tmp_path, monkeypatch, driver):
    chrome = binary(tmp_path / "private" / "chrome.exe")
    edge = binary(tmp_path / "private" / "msedge.exe")
    monkeypatch.setattr(
        runtime, "_system_browsers", lambda: iter([("chrome", chrome), ("edge", edge)])
    )
    return chrome, edge


def test_status_is_local_and_requires_matching_shell(tmp_path, monkeypatch, browsers):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network access, driver or process launch")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(sys.modules["playwright.sync_api"], "sync_playwright", forbidden)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "0")
    package = tmp_path / "driver/package"
    cache = package / ".local-browsers"
    shell = "chrome-headless-shell-win64/chrome-headless-shell.exe"
    binary(cache / "chromium_headless_shell-1233" / shell)
    binary(cache / "chromium-1234/chrome-win64/chrome.exe")
    manifest = {"browsers": [{"name": "chromium-headless-shell", "revision": "1234"}]}
    (package / "browsers.json").write_text(json.dumps(manifest), encoding="utf-8")

    def check(engine):
        result = runtime.browser_status()
        assert set(result) == {"available", "engine", "message"}
        assert result["available"] is (engine != "none")
        assert result["engine"] == engine
        assert isinstance(result["message"], str) and result["message"]
        assert not any(s in result["message"] for s in ("private", str(tmp_path), ".exe", "1234"))

    check("chrome")
    binary(cache / "chromium_headless_shell-1234" / shell)
    check("chromium")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "empty"))
    check("chrome")
    browsers[0].unlink()
    check("edge")
    browsers[1].unlink()
    check("none")
    binary(browsers[0])
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    check("none")


def test_windows_install_roots_prefer_chrome_even_when_edge_in_first_root(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("ProgramW6432", raising=False)
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "Program Files"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "Program Files (x86)"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    edge = binary(tmp_path / "Program Files (x86)/Microsoft/Edge/Application/msedge.exe")
    chrome = binary(tmp_path / "Local/Google/Chrome/Application/chrome.exe")
    found = [(name, path) for name, path in runtime._system_browsers() if runtime._executable(path)]
    assert found == [("chrome", chrome), ("edge", edge)]


def test_bundled_success_never_searches_system(driver, monkeypatch):
    monkeypatch.setattr(runtime, "_system_browsers", lambda: pytest.fail("unexpected fallback"))
    assert runtime.launch_chromium(driver) is driver.chromium.launch.return_value
    driver.chromium.launch.assert_called_once_with()


@pytest.mark.parametrize(
    "message", ["Timeout 30000ms", "Access denied", "crash: playwright install"]
)
def test_other_launch_errors_never_retry(driver, browsers, message):
    driver.chromium.launch.side_effect = DriverError(message)
    with pytest.raises(DriverError, match=message):
        runtime.launch_chromium(driver)
    driver.chromium.launch.assert_called_once_with()


def test_missing_all_is_a_dependency_error_without_local_path(driver):
    driver.chromium.launch.side_effect = missing_shell()
    with pytest.raises(PlatformError, match="Chromium") as caught:
        runtime.launch_chromium(driver)
    assert caught.value.code == "dependency_missing"
    assert "private" not in str(caught.value)


def test_failed_system_launch_does_not_retry_on_edge(driver, browsers):
    driver.chromium.launch.side_effect = [missing_shell(), DriverError("sandbox failure")]
    with pytest.raises(DriverError, match="sandbox failure"):
        runtime.launch_chromium(driver)
    assert driver.chromium.launch.call_count == 2


def test_disappearing_chrome_continues_to_edge(driver, browsers):
    chrome, edge = browsers
    missing = DriverError(
        f"BrowserType.launch: Failed to launch chromium because executable doesn't exist at {chrome}"
    )
    browser = MagicMock()
    driver.chromium.launch.side_effect = [missing_shell(), missing, browser]
    assert runtime.launch_chromium(driver) is browser
    assert driver.chromium.launch.call_args_list == [
        call(),
        call(executable_path=str(chrome)),
        call(executable_path=str(edge)),
    ]


def test_html_fallback_keeps_resolver_rules_and_cleanup(driver, browsers):
    chrome, edge = browsers
    chrome.unlink()
    browser = MagicMock()
    driver.chromium.launch.side_effect = [missing_shell(), browser]
    with ExitStack() as resources:
        assert browser_html._launch_browser(resources, ("article.example",)) is browser
    args = ["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE article.example"]
    assert driver.chromium.launch.call_args_list == [
        call(args=args),
        call(args=args, executable_path=str(edge)),
    ]
    browser.close.assert_called_once_with()


@pytest.mark.parametrize("collection", [False, True])
def test_douyin_public_fallback_is_anonymous_and_keeps_native_defaults(
    driver, browsers, monkeypatch, collection
):
    def forbidden(*args):
        pytest.fail("public browsing must not access stored credentials")

    monkeypatch.setattr(douyin, "cookie_header", forbidden)
    monkeypatch.setattr(douyin, "_browser_cookies", forbidden)
    monkeypatch.setattr(douyin, "_USER_POSTS_CACHE", {})
    browser = MagicMock()
    driver.chromium.launch.side_effect = [missing_shell(), browser]
    context = browser.new_context.return_value
    page = context.new_page.return_value
    if collection:
        page.evaluate.return_value = [{"aweme_id": "42"}]
        assert douyin.fetch_user_posts("public")[0]["external_id"] == "42"
    else:
        response = SimpleNamespace(
            url=douyin.DETAIL_API + "?aweme_id=42",
            body=lambda: b'{"aweme_detail":{"desc":"public"}}',
        )
        page.on.side_effect = lambda event, callback: callback(response)
        assert douyin.fetch_detail_from_browser("42") == {"desc": "public"}
        page.evaluate.assert_not_called()
    assert driver.chromium.launch.call_args_list == [
        call(headless=True),
        call(headless=True, executable_path=str(browsers[0])),
    ]
    browser.new_context.assert_called_once_with(service_workers="block", accept_downloads=False)
    context.add_cookies.assert_not_called()
    browser.close.assert_called_once_with()


def test_explicit_collection_session_never_falls_back(driver, browsers, monkeypatch):
    monkeypatch.setattr(douyin, "_USER_POSTS_CACHE", {})
    driver.chromium.launch.side_effect = missing_shell()
    with pytest.raises(PlatformError, match="Chromium"):
        douyin.fetch_user_posts("explicit", raw_cookies="test=fake")
    driver.chromium.launch.assert_called_once_with(headless=True)
