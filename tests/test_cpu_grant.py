"""The CPU rule: full grant on a free machine, the minimum when the load is over the core count."""
from __future__ import annotations

import os

import pytest

from cpu_grant import grant_workers, load_1min


@pytest.mark.parametrize(
    ("load1", "cores", "requested", "expected"),
    [
        (3.0, 18, None, 4),  # free machine, no request: the maximum
        (18.0, 18, None, 4),  # load equal to cores is still free
        (21.3, 18, None, 2),  # load over cores: the minimum
        (3.0, 18, 8, 4),  # explicit request above the maximum is lowered
        (21.3, 18, 8, 2),  # explicit request above the minimum is lowered
        (3.0, 18, 1, 1),  # a request below the grant is kept
        (21.3, 18, 2, 2),
    ],
)
def test_grant_workers(load1: float, cores: int, requested: int | None, expected: int) -> None:
    assert grant_workers(load1, cores, requested) == expected


def test_load_is_the_systems_one_minute_average(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "getloadavg", lambda: (7.5, 3.0, 1.0), raising=False)
    assert load_1min() == 7.5


def test_a_system_without_a_load_average_counts_as_free(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(os, "getloadavg", raising=False)  # Windows has none
    assert load_1min() == 0.0
