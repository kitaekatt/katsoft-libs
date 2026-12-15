"""Keep each test run independent of ambient user state and old bytecode."""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile

import pytest

from cpu_grant import grant_workers


@pytest.fixture(autouse=True)
def _isolated_model_overrides(monkeypatch, tmp_path):
    """Selection tests never read the real user's usage policy."""
    monkeypatch.setenv("LLM_KIT_MODEL_OVERRIDES_FILE", str(tmp_path / "model-overrides.yaml"))

if sys.pycache_prefix is None:
    _cache = tempfile.mkdtemp(prefix="katsoft-libs-pycache-")
    sys.pycache_prefix = _cache
    atexit.register(shutil.rmtree, _cache)


def pytest_xdist_auto_num_workers(config: pytest.Config) -> int:
    """`-n auto` starts the CPU grant, not one worker per core."""
    return grant_workers(os.getloadavg()[0], os.cpu_count() or 1, None)


# xdist's own tryfirst pytest_cmdline_main copies numprocesses into
# config.option.tx; pytest_configure runs after that, so lowering there leaves
# the original worker count running. Lower it here, before xdist reads it.
# Workers never run pytest_cmdline_main, so only the controller prints this.
@pytest.hookimpl(tryfirst=True)
def pytest_cmdline_main(config: pytest.Config) -> None:
    """Lower an explicit `-n N` above the CPU grant; `-n 0` and "auto" pass through."""
    requested = config.option.numprocesses
    if not isinstance(requested, int) or requested < 1:
        return
    load1, cores = os.getloadavg()[0], os.cpu_count() or 1
    granted = grant_workers(load1, cores, requested)
    if granted < requested:
        reason = f"1-min load {load1:.1f} > {cores} cores" if load1 > cores else f"maximum is {granted}"
        print(f"CPU rule: lowered -n {requested} to {granted} ({reason})")
        config.option.numprocesses = granted
