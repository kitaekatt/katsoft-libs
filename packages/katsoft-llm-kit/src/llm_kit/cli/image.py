"""``llm-kit image``: generate a PNG from a configured image endpoint, an HTTP server or the Codex CLI.

SIGTERM and SIGINT stop ``image generate``: every process that it started ends,
nothing is written to ``--output``, and the exit status is 128 plus the signal
(143, 130). The signals are taken here and not in the library, which must not
change the signals of a program that uses it. A signal that comes as the picture
moves into place is too late and is ignored, so that 143 and 130 always mean
that nothing was written. Windows ends a process without running its handlers:
a caller there ends the whole tree (``taskkill /T /F /PID <id>``).

A Codex run that was refused for safety prints a ``declined`` line on stdout.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
from pathlib import Path
from typing import Callable

from llm_kit.adapters.claude_runner import _end_processes_below
from llm_kit.adapters.codex_image import SERVICE_TIER
from llm_kit.adapters.harness_auth import probe_harness_auth
from llm_kit.adapters.image_generation import ImageGenerationError, generate_image
from llm_kit.registry import consent, cost
from llm_kit.registry.model_endpoints import HARNESS_KIND, EndpointRegistryError, load_endpoint_registry


_STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)


class _Stopped(BaseException):
    """A stop signal arrived. Not an ``Exception``, so no handler of a failure takes it."""

    def __init__(self, number: int) -> None:
        super().__init__(number)
        self.number = number


def _ignore_stops() -> None:
    for number in _STOP_SIGNALS:
        signal.signal(number, signal.SIG_IGN)


def _stop(number: int, _frame: object) -> None:
    _ignore_stops()  # a second signal must not cut the cleanup short
    if os.name != "nt":
        # Here and not only in the runner: the login probe starts processes of its own.
        _end_processes_below(os.getpid())
    raise _Stopped(number)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="llm-kit image")
    commands = parser.add_subparsers(dest="cmd", required=True)
    generate = commands.add_parser("generate", help="Generate one PNG.")
    generate.add_argument("--model", required=True)
    prompts = generate.add_mutually_exclusive_group(required=True)
    prompts.add_argument("--prompt")
    prompts.add_argument("--prompt-file", type=Path)
    generate.add_argument("--output", required=True, type=Path)
    generate.add_argument("--width", type=int, default=1024)
    generate.add_argument("--height", type=int, default=1024)
    generate.add_argument("--seed", type=int, help="HTTP endpoints only.")
    generate.add_argument("--reference", action="append", type=Path, default=[], metavar="FILE",
                          help="A reference picture; repeat it for more (codex entries only, at most 5).")
    generate.add_argument("--service-tier", default=SERVICE_TIER,
                          help="Codex entries only: the service tier, sent when the model lists it; 'none' sends none.")
    generate.add_argument("--timeout", type=float, default=600)
    return parser


def run(argv: list[str] | None = None) -> int:
    """Run image generation; errors go to stderr and return status 1, a stop signal 128 plus its number.

    While it runs in the main thread it takes SIGTERM and SIGINT, and a stop
    ends every process below this one; it gives the signals back before it returns.
    """
    args = _parser().parse_args(argv)
    previous = {}
    if threading.current_thread() is threading.main_thread():  # only there can signals be taken
        previous = {number: signal.signal(number, _stop) for number in _STOP_SIGNALS}
    try:
        return _generate(args, _ignore_stops if previous else lambda: None)
    except _Stopped as stopped:
        name = signal.Signals(stopped.number).name
        print(f"image generate was stopped by {name}; nothing was written", file=sys.stderr)
        return 128 + stopped.number
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def _generate(args: argparse.Namespace, before_write: Callable[[], None]) -> int:
    try:
        registry = load_endpoint_registry()
        entry = registry.entries.get(args.model)
        if entry is None:
            raise ValueError(f"no configured model endpoint named {args.model!r}")
        if entry.output != "image":
            raise ValueError(f"endpoint {args.model!r} is configured for text output, not images")
        # A codex entry is subscription only on a proven ChatGPT login; any other login is metered.
        auth = probe_harness_auth([entry.harness or ""], cwd=Path.cwd()) if entry.kind == HARNESS_KIND else None
        verdict = cost.classify(entry, entries=registry.entries, harness_auth=auth)
        policy = consent.policy()
        if not policy.allows(verdict.cost_class):
            raise ValueError(f"cost consent does not allow {verdict.cost_class} endpoint {args.model!r}: {verdict.reason}")
        prompt = args.prompt if args.prompt is not None else args.prompt_file.read_text(encoding="utf-8")
        result = generate_image(entry, prompt, args.output, width=args.width, height=args.height,
                                seed=args.seed, timeout=args.timeout, references=args.reference,
                                before_write=before_write,
                                service_tier=None if args.service_tier == "none" else args.service_tier)
        print(json.dumps({"protocol": 1, "kind": "image", "status": "completed", "endpoint": entry.id,
                          "name": entry.name, "model": entry.model, **result, "seed": args.seed}, separators=(",", ":")))
        return 0
    except (EndpointRegistryError, OSError, ValueError, RuntimeError) as exc:
        if isinstance(exc, ImageGenerationError) and exc.declined is not None:
            print(json.dumps({"protocol": 1, "kind": "image", "status": "declined", "endpoint": entry.id,
                              "reason": exc.declined}, separators=(",", ":")))
        print(str(exc), file=sys.stderr)
        return 1


__all__ = ["run"]
