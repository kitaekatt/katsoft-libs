"""An ended process that psutil still lists is not alive, for any of our liveness checks."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from typing import Any, Callable

import psutil
import pytest

from llm_kit.completion import _process_exit
from llm_kit.adapters import claude_session
from llm_kit.completion.session_types import ProcessIdentity as SessionIdentity
from llm_kit.jobs import _supervisor_process
from llm_kit.relay import discovery


SLEEP = [sys.executable, "-c", "import time; time.sleep(120)"]


class StillListed:
    """What psutil answers on Windows for a process that exited but is still listed."""

    def __init__(self, pid: int, created: float) -> None:
        self.pid, self._created = pid, created

    def create_time(self) -> float:
        return self._created

    def status(self) -> str:
        return psutil.STATUS_RUNNING


def _supervisor_calls_it_alive(pid: int, created: float) -> bool:
    return _supervisor_process.live(_supervisor_process.ProcessIdentity(pid, created)) is not None


def _relay_calls_it_alive(pid: int, created: float) -> bool:
    return discovery.PsutilProbe().start_time(pid) is not None


def _agent_session_calls_it_alive(pid: int, created: float) -> bool:
    run = SimpleNamespace(psutil=psutil)
    return claude_session._SessionRun._bound(run, SessionIdentity(pid=pid, create_time=created)) is not None


@pytest.mark.parametrize("calls_it_alive", [
    _supervisor_calls_it_alive, _relay_calls_it_alive, _agent_session_calls_it_alive,
], ids=["supervisor", "relay", "agent-session"])
def test_a_process_that_ended_but_is_still_listed_is_not_alive(
        monkeypatch: pytest.MonkeyPatch, calls_it_alive: Callable[[int, float], bool]) -> None:
    victim = subprocess.Popen(SLEEP)
    try:
        created = psutil.Process(victim.pid).create_time()
        assert calls_it_alive(victim.pid, created)
        victim.kill()
        victim.wait()
        real = psutil.Process

        def process(pid: Any = None) -> Any:
            return StillListed(pid, created) if pid == victim.pid else real(pid)

        monkeypatch.setattr(psutil, "Process", process)
        if os.name != "nt":
            # Windows answers this itself below; elsewhere say what it would.
            monkeypatch.setattr(_process_exit, "has_ended", lambda pid: pid == victim.pid)
        assert not calls_it_alive(victim.pid, created)
    finally:
        victim.kill()
        victim.wait()


@pytest.mark.skipif(os.name != "nt", reason="the question is only asked of Windows")
def test_windows_says_which_process_has_ended() -> None:
    victim = subprocess.Popen(SLEEP)
    try:
        assert not _process_exit.has_ended(os.getpid())
        assert not _process_exit.has_ended(victim.pid)
        victim.kill()
        victim.wait()
        assert _process_exit.has_ended(victim.pid)
    finally:
        victim.kill()
        victim.wait()
