from __future__ import annotations

import sys
import time
from collections.abc import Callable


def _rss_bytes(raw: int, platform: str) -> int:
    """ru_maxrss is reported in bytes on macOS but in kilobytes on Linux."""
    return raw if platform == "darwin" else raw * 1024


def _peak_rss_bytes() -> int | None:
    try:
        import resource  # not available on Windows
    except ImportError:
        return None
    return _rss_bytes(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, sys.platform)


class ResourceMeter:
    """Wall-clock time since creation, this process's CPU time and its peak RAM."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        cpu: Callable[[], float] = time.process_time,
        peak_rss: Callable[[], int | None] = _peak_rss_bytes,
    ):
        self._clock = clock
        self._cpu = cpu
        self._peak_rss = peak_rss
        self._start = clock()

    def footer(self) -> str:
        elapsed = self._clock() - self._start
        rss = self._peak_rss()
        ram = f"{rss / 1_048_576:,.0f} MB" if rss else "bilinmiyor"
        return f"Süre: {elapsed:,.1f} sn, CPU süresi: {self._cpu():,.1f} sn, tepe RAM: {ram}"
