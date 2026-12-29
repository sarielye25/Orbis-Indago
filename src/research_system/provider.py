"""Provider-neutral retry and error handling for specialist calls."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


TRANSIENT_MARKERS = ("429", "500", "502", "503", "504", "timeout", "timed out", "connection")


def run_with_retry(call: Callable[[], T], *, attempts: int = 3, delays: tuple[float, ...] = (0.1, 0.2)) -> T:
    """Retry transient failures while immediately surfacing permanent failures."""
    if attempts < 1:
        raise ValueError("attempts must be at least one")
    last_error: Exception | None = None
    for index in range(attempts):
        try:
            return call()
        except Exception as exc:
            last_error = exc
            transient = any(marker in str(exc).lower() for marker in TRANSIENT_MARKERS)
            if not transient or index == attempts - 1:
                raise
            time.sleep(delays[min(index, len(delays) - 1)] if delays else 0)
    raise last_error  # pragma: no cover
