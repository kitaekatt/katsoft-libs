"""A Codex ChatGPT login carried to a server as one string, ``LLM_KIT_CODEX_LOGIN``.

``llm-kit login codex`` runs on a person's machine, signs in to a login of its
own and prints the string (:func:`export_credential`). On the server the variable
holds the string and ``CODEX_HOME`` names a folder on a disk that lasts.
:func:`codex_environment` gives that login a home of its own below the folder and
returns the environment that codex is to run in, without the string.

The string is ``codex-login-1.`` followed by the unpadded base64url form of the
bytes of an ``auth.json``. No message, log or record of this module holds it or
any part of it.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Mapping, Optional

from llm_kit.adapters.claude_env import CODEX_LOGIN_ENV
from llm_kit.adapters.claude_runner import _end_child
from llm_kit.adapters.codex_command import resolve_codex_cli

__all__ = ["CODEX_LOGIN_ENV", "CodexLoginError", "codex_environment", "export_credential"]

_PREFIX = "codex-login-1."
_BASE64URL = re.compile(r"[A-Za-z0-9_-]+")


class CodexLoginError(RuntimeError):
    """A Codex login string cannot be used, or an export did not produce one."""


def _credential(data: bytes) -> str:
    return _PREFIX + base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _document(data: bytes) -> Optional[dict]:
    """``data`` as a JSON object, else None."""
    try:
        value = json.loads(data.decode("utf-8"))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _refused(why: str) -> CodexLoginError:
    return CodexLoginError(
        f"{CODEX_LOGIN_ENV} holds no ChatGPT subscription login: {why}. Make it with `llm-kit login codex`.")


def _login_bytes(credential: str) -> bytes:
    """The ``auth.json`` bytes in ``credential``, when they are a ChatGPT subscription login."""
    body = credential[len(_PREFIX):]
    if not credential.startswith(_PREFIX) or not _BASE64URL.fullmatch(body):
        raise _refused("it is not a codex-login-1 string")
    try:
        data = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except binascii.Error:
        data = b""
    document = _document(data)
    # The errors are raised outside the handlers: a chained error would carry the decoded bytes.
    if document is None:
        raise _refused("it does not hold a JSON object")
    if document.get("OPENAI_API_KEY") is not None:
        raise _refused("it holds an API key")
    if document.get("auth_mode") not in (None, "chatgpt"):  # without a mode, codex reads the tokens
        raise _refused("its auth_mode is not chatgpt")
    tokens = document.get("tokens")
    refresh = tokens.get("refresh_token") if isinstance(tokens, dict) else None
    if not isinstance(refresh, str) or not refresh:
        raise _refused("it holds no ChatGPT tokens")
    return data


def _inside(path: Path, folder: Path) -> bool:
    """Whether ``path`` is ``folder`` or lies below it, however it is spelled."""
    resolved, root = Path(os.path.realpath(path)), Path(os.path.realpath(folder))
    candidates = (resolved, *resolved.parents)
    if root in candidates:
        return True
    # A disk that ignores case names one folder two ways; ask the file system, not the text.
    return root.exists() and any(part.exists() and part.samefile(root) for part in candidates)


def _login_home(root: Path, credential: str, data: bytes) -> Path:
    """``<root>/login-<hash>``, written complete before it takes its name. An existing one is left as it is."""
    home = root / ("login-" + hashlib.sha256(credential.encode("utf-8")).hexdigest()[:16])
    if home.is_dir():
        return home
    root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".login-", dir=root))  # mode 0700
    try:
        descriptor = os.open(staging / "auth.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as out:
            out.write(data)
        try:
            os.rename(staging, home)
        except OSError:
            if not (home / "auth.json").is_file():
                raise
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return home


def codex_environment(env: Mapping[str, str]) -> dict[str, str]:
    """``env`` as codex is to run with it; ``env`` itself is not changed.

    Without ``LLM_KIT_CODEX_LOGIN``, or with it empty, the result is ``env``
    without that variable. With it,
    ``CODEX_HOME`` must be named and lie outside ``~/.codex``. The result names
    ``<CODEX_HOME>/login-<first 16 hex digits of the sha256 of the string>`` as
    ``CODEX_HOME`` and no longer holds the string. That folder is created from
    the string when it is missing, and used as it is when it exists, because
    codex renews a login in place. Raises :class:`CodexLoginError` when the
    string is no subscription login or ``CODEX_HOME`` cannot be used; nothing
    is written then. Raises :class:`OSError` when the folder cannot be written.
    """
    child = dict(env)
    credential = child.pop(CODEX_LOGIN_ENV, None)
    if not credential:
        return child
    data = _login_bytes(credential)
    named = child.get("CODEX_HOME")
    if not named:
        raise CodexLoginError(f"{CODEX_LOGIN_ENV} needs CODEX_HOME: name a folder on a disk that lasts.")
    root = Path(named).resolve()
    if _inside(root, Path.home() / ".codex"):
        raise CodexLoginError(
            f"with {CODEX_LOGIN_ENV}, CODEX_HOME must not be ~/.codex or a folder inside it: "
            "name a folder of this login's own.")
    child["CODEX_HOME"] = str(_login_home(root, credential, data))
    return child


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------


class _Stopped(BaseException):
    """A stop signal arrived. Not an ``Exception``, so no handler of a failure takes it."""

    def __init__(self, number: int) -> None:
        super().__init__(number)
        self.number = number


_STOP_SIGNALS = tuple(getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name))


def _ignore_stops() -> None:
    for number in _STOP_SIGNALS:
        signal.signal(number, signal.SIG_IGN)


def _stop(number: int, _frame: object) -> None:
    _ignore_stops()  # a second signal must not cut the cleanup short
    raise _Stopped(number)


def _sign_in(home: Path, env: dict[str, str], device_auth: bool) -> str:
    """Run ``codex login`` in ``home``, check the result and return its string."""
    from llm_kit.adapters.harness_auth import SUBSCRIPTION, codex_auth  # noqa: PLC0415 -- it imports this module
    command = resolve_codex_cli()
    if command is None:
        raise CodexLoginError("codex is not on PATH")
    # A file, so that the login is in the home and not in the system keyring.
    argv = [*command, "login", "-c", 'cli_auth_credentials_store="file"']
    if device_auth:
        argv.append("--device-auth")
    # Codex's words go to stderr: stdout carries the string and nothing else.
    process = subprocess.Popen(argv, env=env, stdout=sys.stderr.fileno())
    try:
        status = process.wait()
    finally:
        _end_child(process)
    if status != 0:
        raise CodexLoginError(f"codex login failed with status {status}; nothing was exported")
    verdict = codex_auth(env=env, cwd=home)
    if verdict.state != SUBSCRIPTION:
        raise CodexLoginError(
            f"the login is not a ChatGPT subscription ({verdict.reason}); nothing was exported")
    document = _document((home / "auth.json").read_bytes())
    if document is None:
        raise CodexLoginError("codex login wrote no auth.json object; nothing was exported")
    # A browser sign-in also stores an API key that codex exchanged for the login. In ChatGPT
    # mode codex does not read it, and it is not the subscription: it stays on this machine.
    if document.get("OPENAI_API_KEY") is not None:
        document["OPENAI_API_KEY"] = None
    return _credential(json.dumps(document, separators=(",", ":")).encode("utf-8"))


def export_credential(*, device_auth: bool = False) -> str:
    """Sign in to a Codex login of its own and return it as a string.

    ``codex login`` (``--device-auth`` when asked) runs in a new private
    temporary ``CODEX_HOME``, so the result is never a copy of ``~/.codex``. Its
    output goes to stderr. The temporary home is removed in every case; while
    this runs in the main thread it takes SIGINT, SIGTERM and SIGHUP, ends codex
    on one and raises. Raises :class:`CodexLoginError` when codex fails or the
    login is not a ChatGPT subscription.
    """
    from llm_kit.adapters.harness_auth import CODEX_AUTH_ENV  # noqa: PLC0415 -- it imports this module

    env = {name: value for name, value in os.environ.items()
           if name not in CODEX_AUTH_ENV and name != CODEX_LOGIN_ENV}
    previous = {}
    if threading.current_thread() is threading.main_thread():  # only there can signals be taken
        previous = {number: signal.signal(number, _stop) for number in _STOP_SIGNALS}
    folder = None
    try:
        folder = tempfile.mkdtemp(prefix="llm-kit-codex-login-")  # mode 0700
        env["CODEX_HOME"] = folder
        return _sign_in(Path(folder), env, device_auth)
    finally:
        if previous:
            _ignore_stops()  # a stop must not cut the removal of the login short
        try:
            if folder is not None:
                shutil.rmtree(folder)
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)
