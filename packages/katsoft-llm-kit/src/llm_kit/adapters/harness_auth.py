"""Harness authentication probes (adapters layer; performs I/O; never raises).

Answers one question per harness: is it running on a subscription session pool
(SUBSCRIPTION), on metered billing (METERED), or is that unknown (UNKNOWN, which
callers treat as spend). Reasons name fields and variables, never secret values.

* ``claude_auth``: any diverting variable set and non-empty -> METERED naming the
  variable (``ANTHROPIC_BASE_URL`` set to the first-party ``https://api.anthropic.com``
  does not divert: :func:`llm_kit.registry.cost.billing_diverting_hits`). Otherwise
  ``claude auth status`` JSON; launch failure, timeout or parse failure -> UNKNOWN.
  Only ``apiProvider == "firstParty"`` with one of two methods can be SUBSCRIPTION,
  and each is then asked again with ``--text``, the form that also shows the token
  source and a base URL that a settings file set. Any other value -> METERED.

  - ``authMethod == "claude.ai"`` (a stored sign-in): SUBSCRIPTION unless the text
    shows an ``Anthropic base URL`` line with another URL than the first-party one
    (METERED). Other lines are account details and are ignored. A failed ``--text``
    run -> UNKNOWN.
  - ``authMethod == "oauth_token"``: SUBSCRIPTION only for a long-lived token
    (``claude setup-token``). The text must name ``CLAUDE_CODE_OAUTH_TOKEN`` or
    ``CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR`` as the ``Auth token``, show no
    ``Anthropic base URL`` line at all, and show no line other than ``Proxy`` and
    ``Additional CA cert(s)``. ``ANTHROPIC_UNIX_SOCKET`` and
    ``CLAUDE_CODE_USE_GATEWAY`` must be unset, because the text does not show them.
    Everything else, a failed ``--text`` run included, -> METERED. The same JSON
    comes from ``ANTHROPIC_AUTH_TOKEN`` in a settings file and from federation
    variables, so the JSON alone proves nothing.

  The verdict is for a ``claude`` process that this process starts. It does not
  cover ``claude --bg``: a background session signs in with the environment of
  the background service, which the first launch that started the service set.
* ``codex_auth``: asks Codex itself, in the run's working directory and environment,
  launched through ``resolve_cli`` (so a Windows ``codex.cmd`` shim runs). An auth
  environment variable gives METERED (or UNKNOWN for ``CODEX_ACCESS_TOKEN`` alone)
  before anything runs. With ``LLM_KIT_CODEX_LOGIN`` set, the commands run on that
  login's own home (:func:`llm_kit.adapters.codex_login.codex_environment`); a string
  or ``CODEX_HOME`` that cannot be used is UNKNOWN, with the reason. Then two fast
  commands:

  1. ``codex login status`` (codex writes its one line to stderr; both streams are
     read). "Logged in using ChatGPT" continues; "Logged in using an API key" is
     METERED (the masked key in that line is never quoted); anything else, or a
     non-zero exit, is UNKNOWN.
  2. ``codex doctor --json --network-only`` for the effective model provider
     (``config.load`` details, after managed, system and cloud layers). Provider
     ``openai`` is SUBSCRIPTION; another provider is METERED; an unknown schema, a
     missing field or a check status other than ok is UNKNOWN.

  The full ``codex doctor --json`` is never run: its state and rollout checks take
  5-30 s or more on a long history. A launch failure or timeout is UNKNOWN. No
  file-reading fallback.
  Definitive results (SUBSCRIPTION, METERED) are cached per process, keyed by
  ``(cwd, CODEX_AUTH_ENV values, CODEX_HOME)``; UNKNOWN is never cached, so a timeout
  does not stick.
  If the backend ever adds a ``-c`` key starting with ``model_provider``,
  ``model_providers`` or ``profile``, it must be forwarded to doctor too.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple

from llm_kit.adapters.claude_env import _claude_child_env
from llm_kit.adapters.codex_login import CodexLoginError, codex_environment
from llm_kit.adapters.claude_command import (
    CLAUDE_EXECUTABLE_ENV,
    ClaudeExecutableError,
    resolve_claude_executable,
)
from llm_kit.adapters.codex_command import (
    CODEX_EXECUTABLE_ENV,
    CodexExecutableError,
    configured_codex_executable,
    resolve_cli,
)
from llm_kit.registry.cost import (
    METERED,
    SUBSCRIPTION,
    UNKNOWN,
    HarnessAuth,
    billing_diverting_hits,
)

CODEX_AUTH_ENV = ("CODEX_API_KEY", "OPENAI_API_KEY", "CODEX_ACCESS_TOKEN")
DOCTOR_SCHEMA = 1

# A value quoted in a reason is a configuration identifier (provider name, auth
# mode, version, claude authMethod): short and identifier-shaped. Anything else
# (a long or odd-looking string, which is what a credential looks like) is
# replaced by a placeholder, so a malformed field cannot carry a secret into a reason.
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9._:+-]{1,32}$")
# The same idea for the two other things a reason quotes from the text form of
# `claude auth status`: the name of an environment variable and a line's label.
_SAFE_VARIABLE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_SAFE_LABEL = re.compile(r"^[A-Za-z][A-Za-z ()]{0,31}$")

# The text form of `claude auth status` (Claude Code 2.1.354).
_SOURCE_LABEL = "Auth token"
_BASE_URL_LABEL = "Anthropic base URL"
# Network transport lines: they do not change who is billed.
_NETWORK_LABELS = ("Proxy", "Additional CA cert(s)")
_LONG_LIVED_TOKEN_SOURCES = (
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR",
)
# Variables that can send requests elsewhere and that the text form does not show.
_TOKEN_REROUTING_VARS = ("ANTHROPIC_UNIX_SOCKET", "CLAUDE_CODE_USE_GATEWAY")

# (cwd, hashed CODEX_AUTH_ENV values, CODEX_HOME) -> definitive HarnessAuth.
# UNKNOWN is never cached: a timeout or missing binary must not stick for the
# lifetime of the process.
_CODEX_CACHE: Dict[Tuple[str, str, str], HarnessAuth] = {}


def clear_codex_auth_cache() -> None:
    """Drop every cached ``codex_auth`` result (tests, and callers that changed codex state)."""
    _CODEX_CACHE.clear()


def _quote(value: object) -> str:
    """A field value that is safe to put in a reason, or a placeholder."""
    if isinstance(value, str) and _SAFE_VALUE.match(value):
        return value
    return "<unrecognized>"


def _run(
    argv: list,
    *,
    what: str,
    env: Mapping[str, str],
    cwd: Optional[Path],
    runner: Callable[..., subprocess.CompletedProcess],
    timeout_s: float,
    encoding: Optional[str] = None,
) -> Tuple[Optional[subprocess.CompletedProcess], Optional[str]]:
    """Run ``argv``: ``(finished process with exit 0, None)`` or ``(None, failure reason)``.

    ``encoding`` is the output's encoding; ``None`` uses the locale's.
    """
    try:
        done = runner(
            argv,
            cwd=None if cwd is None else str(cwd),
            env=dict(env),
            capture_output=True,
            text=True,
            encoding=encoding,
            timeout=timeout_s,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, f"{what} timed out after {timeout_s:g}s"
    except Exception as exc:  # contract: never raises; the type names the cause, the message is dropped
        return None, f"{what} could not run ({type(exc).__name__})"
    if done.returncode != 0:
        return None, f"{what} exited {done.returncode}"
    return done, None


def _run_json(argv: list, *, what: str, **kwargs: Any) -> Tuple[Optional[Any], Optional[str]]:
    """Run ``argv`` and parse its stdout as JSON: ``(document, None)`` or ``(None, failure reason)``."""
    done, failure = _run(argv, what=what, **kwargs)
    if done is None:
        return None, failure
    try:
        return json.loads(done.stdout), None
    except (TypeError, ValueError):
        return None, f"{what} output is not JSON"


def _status_lines(text: str) -> list:
    """``claude auth status --text`` as ``(label, value)`` pairs, one per non-blank line."""
    pairs = []
    for line in text.splitlines():
        if line.strip():
            label, _, value = line.partition(":")
            pairs.append((label.strip(), value.strip()))
    return pairs


def _claude_stored_login(lines: list) -> HarnessAuth:
    """The verdict for a ``claude.ai`` sign-in, from the text form."""
    for label, value in lines:
        if label == _BASE_URL_LABEL and billing_diverting_hits({"ANTHROPIC_BASE_URL": value}):
            return HarnessAuth(
                METERED, "claude auth status --text: the Anthropic base URL is not the first-party one",
            )
    return HarnessAuth(SUBSCRIPTION, "claude auth status: authMethod claude.ai, apiProvider firstParty")


def _claude_long_lived_token(lines: list) -> HarnessAuth:
    """The verdict for an ``oauth_token`` sign-in, from the text form."""
    seen = "claude auth status --text:"
    sources = [value for label, value in lines if label == _SOURCE_LABEL]
    if len(sources) != 1 or sources[0] not in _LONG_LIVED_TOKEN_SOURCES:
        named = ", ".join(
            value if _SAFE_VARIABLE.match(value) else "<unrecognized>" for value in sources
        ) or "not shown"
        return HarnessAuth(METERED, f"{seen} auth token source {named}")
    for label, _ in lines:
        if label == _BASE_URL_LABEL:
            return HarnessAuth(METERED, f"{seen} an Anthropic base URL is set")
        if label != _SOURCE_LABEL and label not in _NETWORK_LABELS:
            named = label if _SAFE_LABEL.match(label) else "<unrecognized>"
            return HarnessAuth(METERED, f"{seen} a line llm-kit does not know ({named})")
    return HarnessAuth(SUBSCRIPTION, f"{seen} auth token {sources[0]}, no Anthropic base URL")


def claude_auth(
    env: Optional[Mapping[str, str]] = None,
    *,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    timeout_s: float = 10,
) -> HarnessAuth:
    """Claude authentication state; ``env`` defaults to ``os.environ``.

    ``claude auth status`` runs with the Claude child environment built from
    ``env`` (:func:`llm_kit.adapters.claude_env._claude_child_env`: no
    ``CLAUDECODE``); ``runner`` receives it as ``env=``. ``timeout_s`` applies to
    each command.
    """
    env = os.environ if env is None else env
    hits = billing_diverting_hits(env)
    if hits:
        return HarnessAuth(METERED, f"{hits[0]} is set")
    try:
        # Unset: the bare name, as always. Set: validated and resolved, so a
        # bad value is named here rather than surfacing as a FileNotFoundError.
        executable = (
            resolve_claude_executable(env) if CLAUDE_EXECUTABLE_ENV in env else "claude"
        )
    except ClaudeExecutableError:
        # Never raises (this probe's contract); the reason names the variable so
        # the misconfiguration is visible, and the dispatch itself raises.
        return HarnessAuth(UNKNOWN, f"{CLAUDE_EXECUTABLE_ENV} is set to an unusable value")
    argv = [executable, "auth", "status"]
    run = {"env": _claude_child_env(env), "cwd": None, "runner": runner, "timeout_s": timeout_s}
    doc, failure = _run_json(argv, what="claude auth status", **run)
    if failure is not None:
        return HarnessAuth(UNKNOWN, failure)
    if not isinstance(doc, dict) or not isinstance(doc.get("authMethod"), str):
        return HarnessAuth(UNKNOWN, "claude auth status has no authMethod field")
    method, provider = doc["authMethod"], doc.get("apiProvider")
    if method not in ("claude.ai", "oauth_token") or provider != "firstParty":
        return HarnessAuth(
            METERED,
            f"claude auth status: authMethod {_quote(method)}, apiProvider {_quote(provider)}",
        )
    token = method == "oauth_token"
    if token:
        for name in _TOKEN_REROUTING_VARS:
            if env.get(name):
                return HarnessAuth(METERED, f"{name} is set")
    done, failure = _run([*argv, "--text"], what="claude auth status --text", encoding="utf-8", **run)
    if done is None:
        return HarnessAuth(METERED if token else UNKNOWN, failure)
    lines = _status_lines(done.stdout)
    return _claude_long_lived_token(lines) if token else _claude_stored_login(lines)


def _doctor_check(doc: Mapping[str, Any], name: str) -> Optional[Mapping[str, Any]]:
    """``doc["checks"][name]`` when it is a mapping with status ``ok`` and mapping details, else None."""
    checks = doc.get("checks")
    check = checks.get(name) if isinstance(checks, dict) else None
    if not isinstance(check, dict) or check.get("status") != "ok":
        return None
    return check if isinstance(check.get("details"), dict) else None


def _codex_from_login(done: subprocess.CompletedProcess) -> Optional[HarnessAuth]:
    """Interpret ``codex login status``: None for a ChatGPT login, else the verdict."""
    text = f"{done.stdout or ''}\n{done.stderr or ''}"
    if "Logged in using ChatGPT" in text:
        return None
    if "Logged in using an API key" in text:
        return HarnessAuth(METERED, "codex login status: API key login")
    return HarnessAuth(UNKNOWN, "codex login status: not a ChatGPT or API key login")


def _codex_from_doctor(doc: Any) -> HarnessAuth:
    """Interpret one ``codex doctor --json --network-only`` report after a ChatGPT login."""
    if not isinstance(doc, dict):
        return HarnessAuth(UNKNOWN, "codex doctor report is not an object")
    schema = doc.get("schemaVersion")
    if isinstance(schema, bool) or schema != DOCTOR_SCHEMA:
        return HarnessAuth(UNKNOWN, f"codex doctor schemaVersion is not {DOCTOR_SCHEMA}")
    cl = _doctor_check(doc, "config.load")
    if cl is None:
        return HarnessAuth(UNKNOWN, "codex doctor config.load is missing or not ok")
    provider = cl["details"].get("model provider")
    if not isinstance(provider, str):
        return HarnessAuth(UNKNOWN, "codex doctor lacks the model provider")
    if provider != "openai":
        return HarnessAuth(METERED, f"codex doctor: effective provider {_quote(provider)}")
    return HarnessAuth(
        SUBSCRIPTION,
        f"codex: ChatGPT login, provider openai (codex {_quote(doc.get('codexVersion'))})",
    )


def codex_auth(
    env: Optional[Mapping[str, str]] = None,
    *,
    cwd: Path,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    timeout_s: float = 60.0,
) -> HarnessAuth:
    """Codex authentication state via ``codex login status`` and
    ``codex doctor --json --network-only``, run in ``cwd`` with ``env`` (module docstring).

    ``timeout_s`` applies to each command; the network-only doctor waits up to 15 s
    for its WebSocket check.
    """
    env = os.environ if env is None else env
    for name in CODEX_AUTH_ENV[:2]:
        if env.get(name):
            return HarnessAuth(METERED, f"{name} is set")
    if env.get(CODEX_AUTH_ENV[2]):
        return HarnessAuth(UNKNOWN, f"{CODEX_AUTH_ENV[2]} is set: not proven subscription")
    try:
        # A login string gets its own CODEX_HOME, so a new string is a new cache key.
        env = codex_environment(env)
    except CodexLoginError as exc:  # never raises; the message holds no part of the string
        return HarnessAuth(UNKNOWN, str(exc))
    except OSError as exc:
        return HarnessAuth(UNKNOWN, f"the Codex login home could not be written ({type(exc).__name__})")
    secrets = "\0".join(env.get(name) or "" for name in CODEX_AUTH_ENV)
    key = (
        str(cwd),
        hashlib.sha256(secrets.encode("utf-8", "surrogateescape")).hexdigest(),
        env.get("CODEX_HOME") or "",
    )
    cached = _CODEX_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        name = configured_codex_executable()
    except CodexExecutableError:
        # Never raises (this probe's contract); the reason names the variable so
        # the misconfiguration is visible, and the dispatch itself raises.
        return HarnessAuth(UNKNOWN, f"{CODEX_EXECUTABLE_ENV} is set to an unusable value")
    # Resolve the launcher the way dispatch does: an npm or scoop install is
    # codex.cmd on Windows, which CreateProcess cannot start from the bare name.
    prefix = resolve_cli(name, path=env.get("PATH"))
    if prefix is None:
        if CODEX_EXECUTABLE_ENV in os.environ:
            return HarnessAuth(UNKNOWN, f"{CODEX_EXECUTABLE_ENV} names a command that is not on PATH")
        return HarnessAuth(UNKNOWN, "codex is not on PATH")
    run = {"env": env, "cwd": cwd, "runner": runner, "timeout_s": timeout_s}
    done, failure = _run([*prefix, "login", "status"], what="codex login status", **run)
    auth = HarnessAuth(UNKNOWN, failure) if done is None else _codex_from_login(done)
    if auth is None:
        doc, failure = _run_json(
            [*prefix, "doctor", "--json", "--network-only"], what="codex doctor", **run,
        )
        auth = HarnessAuth(UNKNOWN, failure) if failure is not None else _codex_from_doctor(doc)
    if auth.state != UNKNOWN:
        _CODEX_CACHE[key] = auth
    return auth


def probe_harness_auth(
    harnesses: Iterable[str],
    env: Optional[Mapping[str, str]] = None,
    *,
    cwd: Path,
) -> Dict[str, HarnessAuth]:
    """Probe only the claude/codex harnesses named (case-insensitive); keyed by lower-case name."""
    wanted = {h.lower() for h in harnesses if isinstance(h, str)}
    result: Dict[str, HarnessAuth] = {}
    if "claude" in wanted:
        result["claude"] = claude_auth(env)
    if "codex" in wanted:
        result["codex"] = codex_auth(env, cwd=cwd)
    return result
