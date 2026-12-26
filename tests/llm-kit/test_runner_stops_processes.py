"""No path out of ``run_cli_streaming`` leaves its child, or a process below it, alive.

The stand-in program starts a child of its own, as ``codex`` does, and then sleeps.

Run: ``uv run --extra dev pytest tests/llm-kit/test_runner_stops_processes.py``.
"""
from __future__ import annotations

import _thread
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from llm_kit.adapters.claude_runner import AgentTimeoutError, run_cli_streaming

#: Starts a child, records both ids in ``held.json``, and sleeps. The child inherits the pipes.
HOLD = '''
import json, os, pathlib, subprocess, sys, time
def hold(folder, complaint=""):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    part = pathlib.Path(folder, "held.part")
    part.write_text(json.dumps([os.getpid(), child.pid]))
    part.replace(pathlib.Path(folder, "held.json"))
    sys.stderr.write(complaint)
    sys.stderr.flush()
    time.sleep(60)
'''

STAND_IN = HOLD + '''
hold(pathlib.Path(__file__).parent, "".join(line + "\\n" for line in sys.argv[1:]))
'''


def running(pid: int) -> bool:
    """True while the process runs. A dead process that nobody has waited for is not running."""
    if os.name == "nt":  # os.kill(pid, 0) ends a process on Windows
        found = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in found.stdout.split()
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def held(folder: Path, seconds: float = 30) -> list[int]:
    """The ids of the stand-in and of its child, once both run."""
    record = folder / "held.json"
    until = time.monotonic() + seconds
    while not record.exists():
        assert time.monotonic() < until, "the stand-in never started"
        time.sleep(0.02)
    return json.loads(record.read_text())


def assert_ended(pids: list[int], seconds: float = 5) -> None:
    until = time.monotonic() + seconds
    while alive := [pid for pid in pids if running(pid)]:
        assert time.monotonic() < until, f"still running: {alive}"
        time.sleep(0.05)


def end_leftovers(folder: Path) -> None:
    """End the stand-in processes that a failed test left."""
    record = folder / "held.json"
    for pid in json.loads(record.read_text()) if record.exists() else []:
        if running(pid):
            os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))


@pytest.fixture
def stand_in(tmp_path):
    script = tmp_path / "stand_in.py"
    script.write_text(STAND_IN, encoding="utf-8")
    yield [sys.executable, str(script)]
    end_leftovers(tmp_path)


def run(argv: list[str], folder: Path, timeout_s: float) -> None:
    run_cli_streaming(argv, "a request", folder, log_prefix="[test]", timeout_s=timeout_s)


def test_a_timeout_ends_the_child_and_its_children(stand_in, tmp_path):
    with pytest.raises(AgentTimeoutError):
        run(stand_in, tmp_path, timeout_s=5)
    assert_ended(held(tmp_path))


def test_a_hard_stop_ends_the_child_and_its_children(stand_in, tmp_path):
    with pytest.raises(RuntimeError, match="hard-stop"):
        run([*stand_in, "you have hit your limit"], tmp_path, timeout_s=20)
    assert_ended(held(tmp_path))


@pytest.fixture
def interruptible():
    """A test run started in the background can ignore SIGINT, and then ``interrupt_main`` does nothing."""
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, previous)


def test_an_exception_that_leaves_the_runner_ends_the_child_and_its_children(stand_in, tmp_path, interruptible):
    def interrupt() -> None:
        held(tmp_path)
        _thread.interrupt_main()

    threading.Thread(target=interrupt, daemon=True).start()
    with pytest.raises(KeyboardInterrupt):
        run(stand_in, tmp_path, timeout_s=20)
    assert_ended(held(tmp_path))
