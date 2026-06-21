"""Swappable request-signing hook for CN platform extractors.

Douyin / Xiaohongshu gate their web APIs behind generated signature params
(``a_bogus`` / ``x-bogus`` …). Today our extractors don't need one, but the
endpoints flip without notice. This module is the single seam where a real
signer is registered when that happens — so a breakage is a one-line plug-in,
not a rewrite (mirrors MediaCrawlerPro's standalone SignSrv idea).
"""

from __future__ import annotations

from typing import Callable

# platform -> signer. A signer takes (params, url) and returns the params dict
# to actually send (typically the input plus signature fields).
Signer = Callable[[dict, str], dict]

_SIGNERS: dict[str, Signer] = {}


def register_signer(platform: str, signer: Signer) -> None:
    _SIGNERS[platform.lower()] = signer


def unregister_signer(platform: str) -> None:
    _SIGNERS.pop(platform.lower(), None)


def sign(platform: str, params: dict, url: str = "") -> dict:
    """Return the params to send for a request. No-op (returns params unchanged)
    unless a signer is registered for the platform."""
    signer = _SIGNERS.get(platform.lower())
    if signer is None:
        return params
    return signer(params, url)
