"""CPU rule for test runs: a job takes its maximum on a free machine and its minimum when busy."""
from __future__ import annotations

import os

MAX_WORKERS = 4
MIN_WORKERS = 2


def load_1min() -> float:
    """Return the 1-minute load average, or 0.0 (a free machine) where the system has none.

    Windows has no load average (``os.getloadavg`` does not exist there).
    """
    getloadavg = getattr(os, "getloadavg", None)
    return 0.0 if getloadavg is None else getloadavg()[0]


def grant_workers(load1: float, cores: int, requested: int | None) -> int:
    """Return the worker count a test run may start.

    The grant is MAX_WORKERS when the 1-minute load average is at most the core
    count and MIN_WORKERS when it is over. A request above the grant is lowered
    to it; a request at or below the grant is kept; no request takes the grant.
    """
    grant = MAX_WORKERS if load1 <= cores else MIN_WORKERS
    return grant if requested is None else min(requested, grant)
