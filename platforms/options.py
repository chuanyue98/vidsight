"""Platform-level feature flags using context variables.

Allows callers to control whether OCR runs inside platform extractors
without threading raw parameters through every function call.
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterator
from contextlib import contextmanager

_INCLUDE_OCR: contextvars.ContextVar[bool] = contextvars.ContextVar("_INCLUDE_OCR", default=True)


def is_ocr_enabled() -> bool:
    """Return True if OCR is enabled in the current context."""
    return _INCLUDE_OCR.get()


@contextmanager
def ocr_scope(enabled: bool) -> Iterator[None]:
    """Temporarily set the OCR-enabled flag for the current task/thread.

    Uses try/finally to guarantee the token is reset even when an exception
    is raised, ensuring exception-safety and correct async/thread isolation.
    """
    token = _INCLUDE_OCR.set(enabled)
    try:
        yield
    finally:
        _INCLUDE_OCR.reset(token)
