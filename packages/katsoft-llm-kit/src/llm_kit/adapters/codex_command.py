"""Codex CLI detection and command construction -- the single source of truth.

This module owns every way a ``codex exec`` command line is made: CLI
resolution (including Windows batch launchers), availability detection, the
argv builder, the absolute-path checks and the cmd.exe metacharacter refusal
(the character set itself is shared, see :mod:`llm_kit.adapters._cmd_shell`).
It is standard library only and imports nothing from any plugin, bootstrap
layer or AI harness, so a plain ``pip install katsoft-llm-kit`` user reaches the
same builder as every plugin does. The completion backend
(:mod:`llm_kit.adapters.codex_backend`), the harness adapter
(:mod:`llm_kit.adapters.harness_adapters`) and reachability
(:mod:`llm_kit.dispatch.reachability`) import it directly; so do plugins that
launch Codex.

Three empirical findings are encoded as hard behaviour rather than advice:

* A CLI installed by npm or scoop is ``codex.cmd`` on Windows, which
  CreateProcess cannot find from the bare name -- ``shutil.which`` is the whole
  fix -- and a batch launcher additionally has to be run through ``cmd /c``.
* ``-s workspace-write`` silently degrades to read-only on Windows unless
  ``-c windows.sandbox="unelevated"`` is passed. That config key was the single
  deciding variable; nothing in the CLI output announces the degradation.
* A RELATIVE ``-C`` combined with ``--add-dir`` silently voids the entire
  writable-root set: every write then fails while the process still exits 0.
  Hence every path this module emits must be absolute, enforced by raising.
"""

from __future__ import annotations

import ntpath
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Iterable, Mapping, Optional, Sequence, Tuple, Union

from llm_kit.adapters._cmd_shell import check_cmd_argv
from llm_kit.adapters.claude_env import CODEX_LOGIN_ENV

CODEX_EXECUTABLE = "codex"

#: Names the Codex CLI to run instead of ``codex`` on PATH: a bare command name
#: (looked up on PATH) or an ABSOLUTE path to an executable file. Read by
#: :func:`detect_codex`, :func:`build_codex_exec_argv` and the completion
#: backend alike, so a verdict and a dispatch always name the same binary. Set
#: it when more than one Codex build is installed and the one on PATH is not the
#: one to use (for example the CLI bundled inside a desktop app).
CODEX_EXECUTABLE_ENV = "LLM_KIT_CODEX_EXECUTABLE"

#: Probe values for `-c` keys whose type is not a plain enum-ish string.
_VERSION_RE = re.compile(
    r"^(?:codex(?:-cli)?\s+)?v?(\d+)\.(\d+)\.(\d+)",
    re.IGNORECASE,
)

PathLike = Union[str, "os.PathLike[str]"]


@dataclass(frozen=True)
class CodexDetection:
    """The outcome of looking for a usable Codex CLI.

    ``reason`` is the CLI's version line on success and a specific,
    human-readable failure reason otherwise. ``version`` may be None even when
    ``available`` is True: availability is decided by the CLI running at all,
    never by this module's ability to parse its version banner.
    """

    available: bool
    reason: str
    version: Optional[Tuple[int, int, int]] = None
    argv_prefix: Optional[Tuple[str, ...]] = None


# Detection spawns a subprocess; every orchestration render used to pay for a
# fresh one. Cached for the process lifetime.
_CACHE: Optional[CodexDetection] = None
# The LLM_KIT_CODEX_EXECUTABLE value the cached result was made for, so a
# changed variable is detected afresh rather than answered from a stale probe.
_CACHE_KEY: Optional[str] = None


def reset_detection_cache() -> None:
    """Drop the cached detection result (tests; a re-check after an install)."""
    global _CACHE, _CACHE_KEY
    _CACHE = None
    _CACHE_KEY = None


def resolve_cli(name: str, path: Optional[str] = None) -> Optional[Tuple[str, ...]]:
    """Resolve ``name`` to a launchable argv prefix, or None if not on PATH.

    ``path`` is a PATH string to search instead of the process's own, for a
    caller that will spawn the CLI with a different environment.

    The ``shutil.which`` step is what makes this work on Windows at all: an
    npm/scoop-installed CLI is ``name.cmd``, and CreateProcess does not consult
    PATHEXT the way a shell does. A resolved ``.cmd``/``.bat`` is additionally
    wrapped in ``cmd /c``, because a batch file is not an executable image.
    """
    resolved = shutil.which(name) if path is None else shutil.which(name, path=path)
    if resolved is None:
        return None
    if os.name == "nt" and resolved.lower().endswith((".cmd", ".bat")):
        return ("cmd", "/c", resolved)
    return (resolved,)


class CodexExecutableError(RuntimeError):
    """``LLM_KIT_CODEX_EXECUTABLE`` is set to something that cannot be run.

    Raised instead of falling back to ``codex`` on PATH: a user who named a
    specific build must never be served a different one in silence.
    """


def configured_codex_executable(env: Optional[Mapping[str, str]] = None) -> str:
    """The Codex executable to resolve: the variable's value, else ``codex``.

    ``env`` is the environment the CLI will run with (default: this process's).

    Raises :class:`CodexExecutableError` when ``LLM_KIT_CODEX_EXECUTABLE`` is
    set but empty, or holds a relative path (a name with a directory part that
    is not absolute): the launcher runs with the working directory set to the
    task root, so a relative path would resolve against a different directory
    than the one the user typed it in. A bare command name stays valid.
    """
    raw = (os.environ if env is None else env).get(CODEX_EXECUTABLE_ENV)
    if raw is None:
        return CODEX_EXECUTABLE
    value = raw.strip()
    if not value:
        raise CodexExecutableError(
            "%s is set but empty; unset it to use `%s` from PATH, or set it to "
            "a command name or an absolute path to the Codex executable"
            % (CODEX_EXECUTABLE_ENV, CODEX_EXECUTABLE)
        )
    has_dir = os.sep in value or (os.altsep is not None and os.altsep in value)
    if has_dir and not os.path.isabs(value):
        raise CodexExecutableError(
            "%s=%r is a relative path; use an absolute path or a bare command "
            "name (the Codex launcher runs from a different working directory)"
            % (CODEX_EXECUTABLE_ENV, value)
        )
    return value


def resolve_codex_cli(env: Optional[Mapping[str, str]] = None) -> Optional[Tuple[str, ...]]:
    """Resolve the configured Codex launcher to an argv prefix.

    ``env`` is the environment the CLI will run with (default: this
    process's): its ``LLM_KIT_CODEX_EXECUTABLE`` and its ``PATH`` decide.

    With ``LLM_KIT_CODEX_EXECUTABLE`` unset this is ``resolve_cli("codex")``:
    None when ``codex`` is not on PATH. With it set, an unresolvable value
    raises :class:`CodexExecutableError` naming the variable rather than
    returning None, so a misconfiguration cannot read as "Codex is not
    installed".
    """
    source = os.environ if env is None else env
    name = configured_codex_executable(env)
    prefix = resolve_cli(name) if env is None else resolve_cli(name, path=env.get("PATH", ""))
    if prefix is None and CODEX_EXECUTABLE_ENV in source:
        raise CodexExecutableError(
            "%s=%r is not an executable file and not a command on PATH"
            % (CODEX_EXECUTABLE_ENV, name)
        )
    return prefix


def parse_codex_version(text: str) -> Optional[Tuple[int, int, int]]:
    """Parse a Codex version banner, e.g. ``codex-cli 0.146.0`` -> (0, 146, 0).

    Tolerates a leading ``codex`` / ``codex-cli``, a ``v`` prefix, trailing
    text, and pre-release suffixes. Returns None on anything unparseable and
    never raises -- a banner this cannot read must not make Codex unavailable.
    """
    if not text:
        return None
    try:
        first = str(text).strip().splitlines()[0].strip()
    except Exception:  # pragma: no cover - defensive
        return None
    if not first:
        return None
    match = _VERSION_RE.match(first)
    if match is None:
        return None
    try:
        return (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:  # pragma: no cover - regex already guarantees digits
        return None


def detect_codex(*, timeout: float = 10.0) -> CodexDetection:
    """Is a usable Codex CLI present? Cached for the process lifetime.

    Probes the executable named by ``LLM_KIT_CODEX_EXECUTABLE`` when it is set,
    else ``codex`` on PATH.

    Fails CLOSED on everything -- not on PATH, OSError, any SubprocessError
    (TimeoutExpired included), a nonzero exit. An undetectable backend that
    reports itself available is worse than one that disappears: callers render
    mechanics for, or dispatch to, a tool that is not there. The one exception
    is a misconfigured ``LLM_KIT_CODEX_EXECUTABLE`` (empty, relative, or
    naming nothing runnable): that raises :class:`CodexExecutableError` naming
    the variable, because reporting it as "Codex is absent" would hide the
    cause. A raise is not cached.
    """
    global _CACHE, _CACHE_KEY
    key = os.environ.get(CODEX_EXECUTABLE_ENV)
    if _CACHE is not None and _CACHE_KEY == key:
        return _CACHE
    result = _detect_codex_uncached(timeout=timeout)
    _CACHE, _CACHE_KEY = result, key
    return _CACHE


def _detect_codex_uncached(*, timeout: float) -> CodexDetection:
    name = configured_codex_executable()
    prefix = resolve_codex_cli()
    if prefix is None:
        return CodexDetection(
            available=False,
            reason="`%s` not found on PATH" % name,
        )
    argv = [*prefix, "--version"]
    shown = "%s --version" % name
    try:
        proc = subprocess.run(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            env={name: value for name, value in os.environ.items() if name != CODEX_LOGIN_ENV},
        )
    except subprocess.TimeoutExpired:
        return CodexDetection(
            available=False,
            reason="`%s` timed out after %gs" % (shown, timeout),
            argv_prefix=prefix,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return CodexDetection(
            available=False,
            reason="`%s` did not run (%s)" % (shown, type(exc).__name__),
            argv_prefix=prefix,
        )
    output = _decode(proc.stdout)
    if proc.returncode != 0:
        return CodexDetection(
            available=False,
            reason="`%s` exited %s" % (shown, proc.returncode),
            argv_prefix=prefix,
        )
    lines = [line.strip() for line in output.strip().splitlines() if line.strip()]
    banner = lines[0] if lines else "detected"
    return CodexDetection(
        available=True,
        reason=banner,
        version=parse_codex_version(banner),
        argv_prefix=prefix,
    )


def _decode(raw) -> str:
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", "replace")
    return str(raw)


#: The advice that ends a refusal. The refused characters and the check are the
#: single definition in :mod:`llm_kit.adapters._cmd_shell`, shared with the
#: Claude launcher guard. VERIFIED on Python 3.12.9 / Windows 11:
#: `subprocess.list2cmdline` quotes only for spaces, tabs and quotes -- per the
#: MSVC argv convention, which cmd.exe does not follow -- so an element carrying
#: ``&`` WITHOUT a space reaches cmd.exe unquoted and is executed as a separate
#: command (reproduced end to end: `hello&echo>INJECTED.txt` created that file).
#: Running the `.cmd` directly instead of through `cmd /c` does NOT help; it is
#: still re-parsed.
_CMD_ADVICE = (
    "subprocess quotes only for spaces, so cmd re-parses the value. Move the "
    "path off a directory containing shell metacharacters, or install Codex so "
    "it resolves to a real executable rather than a .cmd launcher."
)


def _reject_cmd_metacharacters(argv: Sequence[str]) -> None:
    """Refuse an argv that cmd.exe would re-parse or expand.

    Only reachable when a batch launcher put ``cmd`` in front (Windows,
    npm/scoop install). Refusing is deliberate: the alternative is silently
    executing caller-supplied text as a command, changing a ``%VAR%`` value or
    cutting the argument at a line break, and every value here is a path, a
    model id, or a config pair, none of which legitimately needs shell syntax.
    A directory genuinely containing ``&`` is legal on Windows, so this raises a
    NAMED error rather than mangling the value. The refused characters are
    :data:`llm_kit.adapters._cmd_shell.REFUSED_CHARACTERS`.
    """
    check_cmd_argv(argv, advice=_CMD_ADVICE)


def _is_cmd_launcher(value: str) -> bool:
    """Return whether ``value`` names cmd.exe, including a Windows path."""
    stem, _suffix = ntpath.splitext(ntpath.basename(value))
    return stem.casefold() == "cmd"


def _absolute(value: PathLike, param: str) -> str:
    """Return ``value`` as a str, refusing a relative path.

    A relative path here is not a style problem. VERIFIED: a relative ``-C``
    combined with ``--add-dir`` silently voids the ENTIRE writable-root set --
    every write inside the session fails while the process still exits 0, so
    the failure looks like the model declining to write.
    """
    text = str(value)
    # os.path.isabs, not Path.is_absolute: os.path is bound to this platform's
    # flavour at import, so the check cannot be perturbed by anything that
    # rebinds os.name later (the emitted argv still is, deliberately -- see the
    # Windows sandbox key).
    if not os.path.isabs(text):
        raise ValueError(
            "%s must be an absolute path (got %r): a relative -C combined with "
            "--add-dir silently voids the entire writable-root set, so every "
            "write fails while codex still exits 0" % (param, text)
        )
    return text


def build_codex_exec_argv(
    *,
    root: PathLike,
    scratch_dir: Optional[PathLike] = None,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    output_file: Optional[PathLike] = None,
    add_dirs: Sequence[PathLike] = (),
    sandbox: Optional[str] = "workspace-write",
    network: bool = True,
    native_subagents: Optional[str] = None,
    output_schema: Optional[PathLike] = None,
    json_events: bool = False,
    extra_config: Iterable[str] = (),
    argv_prefix: Optional[Sequence[str]] = None,
    ignore_user_config: bool = False,
    ignore_rules: bool = False,
    codex_config: Optional[dict[str, str]] = None,
    image_paths: Sequence[PathLike] = (),
    ephemeral: bool = False,
) -> list:
    """Build the ONE sanctioned ``codex exec`` invocation.

    Emitted shape (stdin ``-`` is ALWAYS last, so the prompt rides stdin and
    never argv)::

        <prefix> exec [--ignore-user-config] [--ignore-rules] [--ephemeral] [-s <sandbox>]
            -c windows.sandbox="unelevated"                 # Windows only
            -c sandbox_workspace_write.network_access=true|false
                                      # -s workspace-write: always; true/false
                                      # per network. Other -s modes: true only
                                      # when network, nothing when false.
            [-c agents.enabled=false -c features.multi_agent=false -c features.multi_agent_v2=false]
            [-c shell_environment_policy.inherit="none|core"]
            [-c approval_policy="never"]                 # protocol 2 allowlist
            [-m MODEL] [-c model_reasoning_effort=EFFORT] [-c EXTRA]...
            -C <root> [--add-dir D]... [-o FILE] [--output-schema F] [-i IMAGE]... [--json]
            --skip-git-repo-check --color never -

    ``root``, every ``add_dirs`` entry, ``scratch_dir``, ``output_file`` and
    ``output_schema`` MUST be absolute; a relative one raises ValueError naming
    the parameter. See ``_absolute`` -- a relative ``-C`` alongside ``--add-dir``
    silently voids the whole writable-root set while the process still exits 0.

    ``windows.sandbox="unelevated"`` is emitted unconditionally on Windows:
    without it ``-s workspace-write`` silently degrades to read-only (VERIFIED
    as the single deciding variable).

    ``scratch_dir`` is appended to the add-dirs. The session scratchpad lives
    under TEMP, which is otherwise denied because ``exclude_tmpdir_env_var`` is
    commonly true.

    ``add_dirs``, ``scratch_dir`` and ``network=True`` widen the sandbox. This
    builder takes them from its caller as given; the tracked project model file
    may not supply them (``llm_kit.registry.project_models`` refuses them when it
    binds the file), so no file in a repository adds a writable root.

    ``extra_config`` is an iterable of raw ``key=value`` strings, each appended
    as a further ``-c`` pair after the ones this function derives.

    ``sandbox=None`` emits no ``-s``, for a run whose permission profile (in
    ``extra_config``) says what it may do; pass ``network=False`` with it.

    ``ignore_user_config`` emits ``--ignore-user-config``: codex then loads no
    ``$CODEX_HOME/config.toml`` (so no user MCP server, plugin or provider
    entry), while auth still comes from ``CODEX_HOME``.

    ``ignore_rules`` emits ``--ignore-rules``: codex then loads no execpolicy
    ``.rules`` file of the user or the project.

    ``ephemeral`` emits ``--ephemeral``: codex saves no session files of the run.

    ``argv_prefix=None`` resolves the launcher via :func:`resolve_codex_cli`
    (``LLM_KIT_CODEX_EXECUTABLE`` when set, else ``codex`` on PATH) and raises
    RuntimeError when Codex is not on PATH; a misconfigured variable raises
    :class:`CodexExecutableError` (a RuntimeError) naming it. An explicit
    ``argv_prefix`` is used as given and the variable is not consulted.
    """
    if argv_prefix is None:
        resolved = resolve_codex_cli()
        if resolved is None:
            raise RuntimeError(
                "`%s` is not on PATH, so no Codex command can be built "
                "(install the Codex CLI, set %s, or pass argv_prefix=)"
                % (configured_codex_executable(), CODEX_EXECUTABLE_ENV)
            )
        argv_prefix = resolved

    root_str = _absolute(root, "root")
    dirs = [_absolute(d, "add_dirs[%d]" % i) for i, d in enumerate(add_dirs)]
    images = [_absolute(d, "image_paths[%d]" % i) for i, d in enumerate(image_paths)]
    if scratch_dir is not None:
        dirs.append(_absolute(scratch_dir, "scratch_dir"))

    argv = [str(part) for part in argv_prefix]
    argv.append("exec")
    if ignore_user_config:
        argv.append("--ignore-user-config")
    if ignore_rules:
        argv.append("--ignore-rules")
    if ephemeral:
        argv.append("--ephemeral")
    if sandbox is not None:
        argv += ["-s", str(sandbox)]
    if os.name == "nt":
        argv += ["-c", 'windows.sandbox="unelevated"']
    if not isinstance(network, bool):
        raise ValueError("network must be a boolean; nothing was dispatched")
    if native_subagents is not None and native_subagents != "deny":
        raise ValueError("native_subagents supports only 'deny'; nothing was dispatched")
    extra_config = tuple(extra_config)
    required = {}
    if sandbox == "workspace-write" or network:
        required["sandbox_workspace_write.network_access"] = str(network).lower()
    if native_subagents == "deny":
        required.update({"agents.enabled": "false", "features.multi_agent": "false", "features.multi_agent_v2": "false"})
    for item in extra_config:
        key, separator, value = str(item).partition("=")
        key, value = key.strip(), value.strip()
        if separator and (key in required and value != required[key] or
                          key in {name.partition(".")[0] for name in required}):
            raise ValueError(f"extra_config conflicts with requested control {key!r}; nothing was dispatched")
    if sandbox == "workspace-write":
        # Always explicit: with no pair, codex falls back to the user's
        # config.toml, so a user's network_access=true would re-enable network
        # for a request that asked for it off. Other sandbox modes never read
        # this key (it lives in the workspace-write table), so a false is not sent.
        argv += [
            "-c",
            "sandbox_workspace_write.network_access=%s" % ("true" if network else "false"),
        ]
    elif network:
        # Historical behaviour for network=True under any other mode.
        argv += ["-c", "sandbox_workspace_write.network_access=true"]
    if native_subagents == "deny":
        argv += ["-c", "agents.enabled=false", "-c", "features.multi_agent=false", "-c", "features.multi_agent_v2=false"]
    config_values = {
        "shell_environment_policy.inherit": {"none", "core"},
        "approval_policy": {"never"},
    }
    for key, value in (codex_config or {}).items():
        if (
            not isinstance(key, str)
            or key not in config_values
            or not isinstance(value, str)
            or value not in config_values[key]
        ):
            raise ValueError(f"unsupported Codex config value for {key!r}; nothing was dispatched")
        argv += ["-c", f'{key}="{value}"']
    if model:
        argv += ["-m", str(model)]
    if effort:
        argv += ["-c", "model_reasoning_effort=%s" % effort]
    for item in extra_config:
        argv += ["-c", str(item)]
    argv += ["-C", root_str]
    for directory in dirs:
        argv += ["--add-dir", directory]
    if output_file is not None:
        argv += ["-o", _absolute(output_file, "output_file")]
    if output_schema is not None:
        argv += ["--output-schema", _absolute(output_schema, "output_schema")]
    for path in images:
        argv += ["-i", path]
    if json_events:
        argv.append("--json")
    argv += ["--skip-git-repo-check", "--color", "never", "-"]
    # Only when a batch launcher forced a cmd.exe hop -- a real executable is
    # handed straight to CreateProcess and never re-parsed.
    if any(_is_cmd_launcher(part) for part in argv_prefix):
        _reject_cmd_metacharacters(argv)
    return argv



def _config_text(value: object, param: str) -> str:
    text = str(value)
    if '"' in text or "\n" in text or "\r" in text:
        raise ValueError("%s must not contain a quote or newline (got %r)" % (param, text))
    return text


def build_codex_app_server_argv(
    *,
    root: PathLike,
    sandbox: str = "workspace-write",
    network: bool = False,
    approval_policy: str = "never",
    hooks: bool = False,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    argv_prefix: Optional[Sequence[str]] = None,
) -> list:
    """Build the ``codex app-server --listen stdio://`` argv.

    Returns an argv list, never a shell string (an unquoted ``notify=[]`` is a
    zsh glob error). Always emitted: ``approval_policy``, ``sandbox_mode``,
    explicit ``sandbox_workspace_write.network_access``, ``notify=[]``, and
    ``features.hooks=false`` unless ``hooks=True``. Model and effort ride the
    server because per-turn overrides are sticky. ``root`` is validated absolute
    but not emitted (the working directory is a thread parameter).

    There is no listen parameter and no extra_config; the listener is always
    stdio. Refuses (ValueError naming the parameter) a sandbox outside
    {read-only, workspace-write}, an approval_policy other than ``never``, a
    relative root, and a model or effort holding a quote or newline.
    """
    _absolute(root, "root")
    if sandbox not in ("read-only", "workspace-write"):
        raise ValueError("sandbox must be 'read-only' or 'workspace-write' (got %r)" % (sandbox,))
    if approval_policy != "never":
        raise ValueError("approval_policy must be 'never' (got %r)" % (approval_policy,))
    if not isinstance(network, bool):
        raise ValueError("network must be a boolean")
    if not isinstance(hooks, bool):
        raise ValueError("hooks must be a boolean")
    if model is not None:
        model = _config_text(model, "model")
    if effort is not None:
        effort = _config_text(effort, "effort")
    if argv_prefix is None:
        resolved = resolve_codex_cli()
        if resolved is None:
            raise RuntimeError(
                "`%s` is not on PATH, so no Codex command can be built "
                "(install the Codex CLI, set %s, or pass argv_prefix=)"
                % (configured_codex_executable(), CODEX_EXECUTABLE_ENV)
            )
        argv_prefix = resolved
    argv = [str(part) for part in argv_prefix]
    argv += ["app-server", "--listen", "stdio://"]
    argv += ["-c", 'approval_policy="never"']
    argv += ["-c", 'sandbox_mode="%s"' % sandbox]
    argv += ["-c", "sandbox_workspace_write.network_access=%s" % ("true" if network else "false")]
    if not hooks:
        argv += ["-c", "features.hooks=false"]
    argv += ["-c", "notify=[]"]
    if os.name == "nt":
        argv += ["-c", 'windows.sandbox="unelevated"']
    if model:
        argv += ["-c", 'model="%s"' % model]
    if effort:
        argv += ["-c", 'model_reasoning_effort="%s"' % effort]
    if any(_is_cmd_launcher(part) for part in argv_prefix):
        _reject_cmd_metacharacters(argv)
    return argv
