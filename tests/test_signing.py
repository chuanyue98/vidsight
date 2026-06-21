from __future__ import annotations

import pytest

from platforms import signing


@pytest.fixture(autouse=True)
def _clean():
    signing.unregister_signer("douyin")
    yield
    signing.unregister_signer("douyin")


def test_sign_is_noop_without_signer():
    params = {"aweme_id": "123"}
    assert signing.sign("douyin", params) == {"aweme_id": "123"}


def test_registered_signer_is_applied():
    def fake_signer(params, url):
        return {**params, "a_bogus": "SIGNED"}

    signing.register_signer("douyin", fake_signer)
    out = signing.sign("douyin", {"aweme_id": "123"}, "https://api")
    assert out == {"aweme_id": "123", "a_bogus": "SIGNED"}


def test_unregister_restores_noop():
    signing.register_signer("douyin", lambda p, u: {"x": 1})
    signing.unregister_signer("douyin")
    assert signing.sign("douyin", {"y": 2}) == {"y": 2}
