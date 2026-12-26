"""Read the active Codex CLI's model catalogue: one verified snapshot.

``codex debug models`` prints the catalogue the CLI itself uses, refreshing its
cache from the server when the cache is stale. When it cannot fetch (not signed
in, offline) it prints the catalogue bundled with the binary instead, with no
sign of which one it printed. :func:`read_codex_catalog` therefore also reads the
CLI's cache, ``<CODEX_HOME>/models_cache.json``, and accepts the printed
catalogue only when the cache proves it is the fetched one
(:func:`llm_kit.registry.model_family.accept_snapshot`).

The reader runs the CLI the way a dispatch would: the executable
``LLM_KIT_CODEX_EXECUTABLE`` names (else ``codex`` on PATH), in the dispatch's
working directory and environment, so ``CODEX_HOME`` and the user's Codex
configuration select the same catalogue the dispatched ``codex exec`` will use.
Measured on codex-cli 0.178.0 (2026-12-17): about 0.1 s from cache, about 1 s
when it refreshes.
"""
from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

from llm_kit.adapters import codex_command
from llm_kit.adapters.claude_runner import run_cli_streaming
from llm_kit.adapters.codex_login import codex_environment
from llm_kit.completion.halt import AgentTimeoutError
from llm_kit.registry.model_family import (
    DEFAULT_MAX_AGE,
    REASON_CATALOG_UNREADABLE,
    REASON_HARNESS_UNAVAILABLE,
    CatalogSnapshot,
    ModelResolutionError,
    accept_snapshot,
    parse_cli_version,
)

#: Bound on each catalogue subprocess, in seconds.
CATALOG_TIMEOUT_S = 60.0
CACHE_FILENAME = "models_cache.json"


def codex_home(env: Optional[Mapping[str, str]] = None) -> Path:
    """The Codex home the CLI uses: ``CODEX_HOME`` from ``env`` (default: this process), else ``~/.codex``."""
    source = os.environ if env is None else env
    value = source.get("CODEX_HOME")
    return Path(value) if value else Path.home() / ".codex"


def _read_cache(path: Path) -> Optional[dict]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:  # permission, a directory in its place, an I/O error
        raise ModelResolutionError(
            REASON_CATALOG_UNREADABLE, f"the Codex catalogue cache {path} cannot be read: {exc}"
        ) from exc
    except UnicodeDecodeError as exc:
        raise ModelResolutionError(
            REASON_CATALOG_UNREADABLE, f"the Codex catalogue cache {path} is not UTF-8: {exc}"
        ) from exc
    try:
        document = json.loads(text)
    except ValueError as exc:
        raise ModelResolutionError(
            REASON_CATALOG_UNREADABLE, f"the Codex catalogue cache {path} is not JSON: {exc}"
        ) from exc
    if not isinstance(document, dict):
        raise ModelResolutionError(REASON_CATALOG_UNREADABLE, f"the Codex catalogue cache {path} is not an object")
    return document


def _identity(document: Optional[dict]) -> Optional[str]:
    value = document.get("identity") if document is not None else None
    return value if isinstance(value, str) else None


def read_codex_catalog(
    cwd: Path,
    *,
    argv_prefix: Optional[Sequence[str]] = None,
    runner: Callable[..., "tuple[str, str, int]"] = run_cli_streaming,
    env: Optional[Mapping[str, str]] = None,
    now: Optional[datetime] = None,
    max_age: timedelta = DEFAULT_MAX_AGE,
    timeout_s: float = CATALOG_TIMEOUT_S,
    log_prefix: str = "",
) -> CatalogSnapshot:
    """Run ``codex --version`` and ``codex debug models`` in ``cwd`` and return the verified snapshot.

    ``argv_prefix`` is the codex launch prefix (default:
    :func:`llm_kit.adapters.codex_command.resolve_codex_cli`, which honours
    ``LLM_KIT_CODEX_EXECUTABLE``); ``env`` the child environment (default: this
    process's), as :func:`llm_kit.adapters.codex_login.codex_environment` passes it
    on, and the source of ``CODEX_HOME``; ``now`` the acceptance time
    (default: the current UTC time, taken after the reads); ``max_age`` the
    freshness limit. ``runner`` is the subprocess seam.

    Raises :class:`~llm_kit.registry.model_family.ModelResolutionError`:
    ``harness-unavailable`` when no codex executable is found,
    ``catalog-unreadable`` for a failed command or unparseable output, and the
    acceptance reasons of :func:`~llm_kit.registry.model_family.accept_snapshot`.
    When the only refusal is that the cache identity changed during the read
    (``identity_changed``: another Codex session rewrote the cache), the whole
    read runs once more and its own result stands; no other refusal is retried.
    """
    prefix = argv_prefix
    if prefix is None:
        try:
            prefix = codex_command.resolve_codex_cli(env)
            name = codex_command.configured_codex_executable(env)
        except codex_command.CodexExecutableError as exc:
            raise ModelResolutionError(REASON_HARNESS_UNAVAILABLE, str(exc)) from exc
        if prefix is None:
            raise ModelResolutionError(
                REASON_HARNESS_UNAVAILABLE,
                f"`{name}` is not on PATH, so the Codex "
                "model catalogue cannot be read; install the Codex CLI or set "
                f"{codex_command.CODEX_EXECUTABLE_ENV} to its absolute path",
            )
    prefix = [str(part) for part in prefix]
    child_env = codex_environment(os.environ if env is None else env)
    home = codex_home(child_env)
    cache_path = home / CACHE_FILENAME

    def attempt() -> CatalogSnapshot:
        before = _identity(_read_cache(cache_path))

        def run(*args: str) -> str:
            try:
                stdout, stderr, returncode = runner(
                    [*prefix, *args], "", cwd, log_prefix=log_prefix, timeout_s=timeout_s,
                    label=f"codex {' '.join(args)}", hard_stop_markers=(), env=child_env,
                )
            except (AgentTimeoutError, OSError) as exc:  # a hung or unlaunchable CLI
                raise ModelResolutionError(
                    REASON_CATALOG_UNREADABLE, f"`codex {' '.join(args)}` did not complete: {exc}"
                ) from exc
            if returncode != 0:
                raise ModelResolutionError(
                    REASON_CATALOG_UNREADABLE,
                    f"`codex {' '.join(args)}` failed (exit {returncode}): {stderr.strip() or stdout.strip()}",
                )
            return stdout

        version = parse_cli_version(run("--version"))
        output = run("debug", "models")
        try:
            printed = json.loads(output)
        except ValueError as exc:
            raise ModelResolutionError(
                REASON_CATALOG_UNREADABLE, f"`codex debug models` printed no JSON catalogue: {exc}"
            ) from exc
        cache = _read_cache(cache_path)
        return accept_snapshot(
            printed,
            cache,
            cli_version=version,
            now=now if now is not None else datetime.now(timezone.utc),
            codex_home=home,
            identity_before=before,
            max_age=max_age,
        )

    try:
        snapshot = attempt()
    except ModelResolutionError as exc:
        if not exc.identity_changed:
            raise
        # Another Codex session rewrote the cache mid-read: read once more.
        snapshot = attempt()
    return replace(snapshot, cwd=Path(cwd))


__all__ = ["CACHE_FILENAME", "CATALOG_TIMEOUT_S", "codex_home", "read_codex_catalog"]
