from __future__ import annotations

import pytest

from platforms import cookies


@pytest.fixture(autouse=True)
def _clean_runtime():
    cookies.clear_cookies()
    yield
    cookies.clear_cookies()


def test_parse_flat_cookie_string():
    assert cookies.parse_cookie_header("a=1; b=2") == "a=1; b=2"


def test_parse_netscape_cookie_file():
    raw = "\n".join(
        [
            "# Netscape HTTP Cookie File",
            ".douyin.com\tTRUE\t/\tFALSE\t0\tsessionid\tABC",
            ".douyin.com\tTRUE\t/\tTRUE\t0\tttwid\tXYZ",
        ]
    )
    assert cookies.parse_cookie_header(raw) == "sessionid=ABC; ttwid=XYZ"


def test_explicit_arg_takes_priority():
    cookies.set_cookies("douyin", "x=runtime")
    assert cookies.cookie_header("douyin", "x=explicit") == "x=explicit"


def test_runtime_store_used_when_no_arg():
    cookies.set_cookies("douyin", "sessionid=ABC")
    assert cookies.cookie_header("douyin") == "sessionid=ABC"
    # platform key is case-insensitive
    assert cookies.cookie_header("Douyin") == "sessionid=ABC"


def test_set_empty_clears_platform():
    cookies.set_cookies("douyin", "a=1")
    cookies.set_cookies("douyin", "")
    assert cookies.cookie_header("douyin") == ""


def test_per_platform_env_file(tmp_path, monkeypatch):
    cookie_file = tmp_path / "dy.txt"
    cookie_file.write_text("sessionid=FROMFILE", encoding="utf-8")
    monkeypatch.setenv("VIDSIGHT_DOUYIN_COOKIE_FILE", str(cookie_file))
    assert cookies.cookie_header("douyin") == "sessionid=FROMFILE"


def test_generic_env_file_fallback(tmp_path, monkeypatch):
    cookie_file = tmp_path / "all.txt"
    cookie_file.write_text("g=1", encoding="utf-8")
    monkeypatch.delenv("VIDSIGHT_ZHIHU_COOKIE_FILE", raising=False)
    monkeypatch.setenv("VIDSIGHT_COOKIE_FILE", str(cookie_file))
    assert cookies.cookie_header("zhihu") == "g=1"


def test_no_cookies_returns_empty(monkeypatch):
    monkeypatch.delenv("VIDSIGHT_DOUYIN_COOKIE_FILE", raising=False)
    monkeypatch.delenv("VIDSIGHT_COOKIE_FILE", raising=False)
    assert cookies.cookie_header("douyin") == ""
