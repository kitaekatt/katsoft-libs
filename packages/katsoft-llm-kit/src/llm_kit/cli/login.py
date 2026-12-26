"""``llm-kit login codex``: a Codex subscription login as one string for a server.

stdout carries the string and nothing else, once, and never on a terminal. All
other words, codex's own included, go to stderr. A login that fails or is
stopped writes nothing to stdout and exits non-zero (128 plus the signal for a
stop).
"""
from __future__ import annotations

import argparse
import signal
import sys

from llm_kit.adapters.codex_login import CODEX_LOGIN_ENV, _Stopped, export_credential
from llm_kit.cli._common import EXIT_FAILURE, EXIT_OK, EXIT_USAGE


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="llm-kit login")
    commands = parser.add_subparsers(dest="harness", required=True)
    codex = commands.add_parser(
        "codex", help="Sign in to a new Codex login and print it.",
        description=f"Sign in to a new Codex login and write it to stdout as the value of {CODEX_LOGIN_ENV}. "
                    "Send stdout into your secret store or a file that only you can read.")
    codex.add_argument("--device-auth", action="store_true",
                       help="Sign in with a code in a browser on another device.")
    return parser


def run(argv: list[str] | None = None) -> int:
    """Run ``llm-kit login``; returns the exit status."""
    args = _parser().parse_args(argv)
    if sys.stdout.isatty():
        print("stdout is a terminal, and the output is a login: send it into a secret store or a file, "
              "for example `(umask 077; llm-kit login codex > codex-login.txt)`", file=sys.stderr)
        return EXIT_USAGE
    try:
        credential = export_credential(device_auth=args.device_auth)
    except _Stopped as stopped:
        print(f"login was stopped by {signal.Signals(stopped.number).name}; nothing was exported", file=sys.stderr)
        return 128 + stopped.number
    except (OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_FAILURE
    sys.stdout.write(credential)
    sys.stdout.flush()
    return EXIT_OK


__all__ = ["run"]
