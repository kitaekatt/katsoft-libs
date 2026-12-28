"""One picture from ``codex exec``, on the login of the Codex CLI.

Codex has an image tool of its own. This module asks a Codex model to call that
tool once and takes the picture from the folder where Codex keeps it
(``$CODEX_HOME/generated_images/<thread id>/``). The model reads the whole prompt
but writes one word as the tool's prompt: a hook of this package
(:mod:`llm_kit.adapters.codex_image_hook`) puts the exact prompt in, and a
picture is returned only when the hook saw the tool run with that prompt. The run
is ended as soon as the picture is saved, because the model's last word adds
nothing. On a ChatGPT login the picture uses the subscription and has no API cost. The caller decides whether the login
may be used (:mod:`llm_kit.registry.cost`); ``llm-kit image generate`` does.

What the image tool decides, not the request:

* It takes no size. The wanted shape is the first line of the prompt, and the
  caller gets the size that was made.
* It takes no seed and no quality setting.
* It takes at most :data:`MOST_REFERENCES` reference pictures.

The run reads no user configuration, no rules and no project document, runs no
hook of the user or of a project, and has no tool but the image tool: a prompt can hold a stranger's words, so neither the
signed-in person's connected apps nor a web search is in its reach. The prompt
goes in on stdin, never in the argv. The run is ephemeral: Codex saves no
session of it.

The image tool takes file paths, and a prompt can hold the words of an
application's users. So the run works in a folder of its own under a Codex
permission profile: codex's tools read that folder and the system files codex
needs, write nothing and use no network, and no approval can lift this. No
``-s`` is given: a sandbox mode reads the whole disk. A codex older than
:data:`OLDEST` is not run. Copies of the references are attached to the
conversation, and the model is told to hand them to the tool from there.

The run's folder and its picture folder are removed however the run ends, an
exception included. Why there is no picture: :func:`_failure`.
"""
from __future__ import annotations

import json
import math
import os
import re
import shlex
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, NamedTuple, Optional, Sequence

from llm_kit.adapters import codex_catalog, codex_command
from llm_kit.adapters._cmd_shell import REFUSED_CHARACTERS
from llm_kit.adapters.claude_runner import run_cli_streaming
from llm_kit.adapters.codex_login import CODEX_LOGIN_ENV, codex_environment
from llm_kit.completion.halt import AgentTimeoutError
from llm_kit.registry.model_endpoints import EndpointEntry
from llm_kit.registry.model_family import resolve_in_snapshot

#: Codex's image tool refuses a call with more reference pictures.
MOST_REFERENCES = 5
#: The first codex that was checked to hold the image tool's file reads to the run's permission profile.
OLDEST = (0, 174, 0)
#: The service tier of a picture run, when the model lists it.
SERVICE_TIER = "ultrafast"
#: The variable that names the run's hook folder to the hook script.
_HOOK_FOLDER = "LLM_KIT_CODEX_HOOK_DIR"
_HOOK_SCRIPT = Path(__file__).resolve().with_name("codex_image_hook.py")
#: The trust of the package's hook, asked once for each program, Codex version, command and home in this process.
_TRUSTS: dict[tuple, str] = {}

#: Beside these, the run denies sub-agents (``native_subagents``).
_CONFIG = (
    'model_provider="openai"',
    'web_search="disabled"',
    "features.shell_tool=false",
    "features.apps=false",
    "features.plugins=false",
    "features.remote_plugin=false",
    "features.browser_use=false",
    "features.computer_use=false",
    "features.goals=false",
    "features.view_image=false",  # codex's other tool that reads a file the model names
    "features.shell_snapshot=false",
    "skills.include_instructions=false",
    "skills.bundled.enabled=false",
    "project_doc_max_bytes=0",
    'instructions="You only relay one request to the image tool."',
    'default_permissions="llm_kit"',
)
_PLAIN_ID = re.compile(r"[0-9a-f-]{36}", re.IGNORECASE)
_PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
#: Codex's words for a refusal for safety, a spent subscription limit, too many requests and a login it does not take.
_DECLINED = re.compile(
    r"safety system|safety_violations|moderation_blocked|content[ _]policy"
    r"|(?:can['\u2019]t|cannot|unable to) (?:help|assist) with",
    re.IGNORECASE,
)
_SPENT = re.compile(r"usage[ _]limit|quota[ _]exceeded|insufficient_quota", re.IGNORECASE)
_BUSY = re.compile(r"\b429\b|too many requests|rate[ _]limit", re.IGNORECASE)
_SIGNED_OUT = re.compile(r"\b401\b|unauthorized|sign in again", re.IGNORECASE)
#: An answer of the model that gives no reason: the word it was asked for, or what it prints for a lost error.
_NO_REASON = re.compile(r"\W*(?:done|undefined)\W*$", re.IGNORECASE)
#: The log filter of a run: nothing but what codex's tool router writes when a tool call fails. That holds the tool's own
#: words (for the image service, its status and body), no header and no login.
_TOOL_LOG = "off,codex_core::tools::router=error"
#: The words of one failed tool call: the image service's error body is printed as a quoted string, on the same line.
_TOOL_ERROR = re.compile(r" ERROR codex_core::tools::router: error=(.*)")
#: A failed image call: the HTTP status, then the service's error body, if any, as Rust quotes a string.
_SERVICE_ANSWER = re.compile(
    r"image generation failed: (?:http|unexpected status) (\d{3})\b[^:]*"
    r'(?::\s*(?:Some\()?"([^"\\]*(?:\\.[^"\\]*)*)")?')
#: One escape of a string that Rust quoted: a code point, or one letter.
_RUST_ESCAPE = re.compile(r"\\(?:u\{([0-9a-fA-F]{1,5}|10[0-9a-fA-F]{4})\}|(.))")
_LETTERS = {"n": "\n", "r": "\r", "t": "\t", "0": "\0"}


class CodexImageError(RuntimeError):
    """The run made no picture; the message says why, in Codex's words where it gave any.

    ``declined`` is the message when the request was refused for safety, else ``None``.
    """

    def __init__(self, message: str, *, declined: Optional[str] = None) -> None:
        super().__init__(message)
        self.declined = declined


class CodexPicture(NamedTuple):
    """The picture's bytes and the Codex model that asked the image tool for it."""

    data: bytes
    model: str


def make_picture(
    entry: EndpointEntry, prompt: str, *, width: int, height: int,
    references: Sequence[Path], timeout: float, cwd: Path, service_tier: Optional[str] = SERVICE_TIER,
) -> CodexPicture:
    """Run ``codex exec`` once and return the picture that it made.

    The model catalogue is read in ``cwd``; the run works in a folder of its
    own. ``references`` are absolute paths, sent in their order.
    ``service_tier`` is sent when the model lists it; ``None`` sends none. Raises
    :class:`CodexImageError` when there is no picture (a decline, a spent quota,
    a failed run, the time limit, a run the hook did not see with the exact
    prompt) or codex is older than :data:`OLDEST`,
    ``ModelResolutionError`` when the entry's model or effort is not in the Codex
    catalogue, and ``CodexExecutableError`` for a wrong
    ``LLM_KIT_CODEX_EXECUTABLE``.
    """
    env = codex_environment(os.environ)
    home = codex_catalog.codex_home(env)
    resolved = resolve_in_snapshot(
        codex_catalog.read_codex_catalog(cwd, env=env, runner=_checked_run), entry_id=entry.id,
        **({"model_family": entry.model_family} if entry.model_family else {"model": entry.model}),
    )
    effort = resolved.check_effort(entry.effort, subject=f"entry {entry.id!r}")
    offered = resolved.snapshot.get(resolved.model)
    tiers = [tier.get("id") for tier in (offered.raw.get("service_tiers") or [])] if offered else []
    with tempfile.TemporaryDirectory(prefix="llm-kit-codex-") as scratch:
        folder = Path(scratch).resolve()  # the real path, which is what the system's sandbox compares
        work = folder / "cwd"
        work.mkdir()
        attached = [shutil.copyfile(path, folder / f"picture-{number}{path.suffix.lower()}")
                    for number, path in enumerate(references, 1)]
        readable = f'{{":minimal"="read", {json.dumps(str(folder), ensure_ascii=False)}="read"}}'
        hook = folder / "hook"
        hook.mkdir()
        exact = _tool_prompt(prompt, width, height)
        (hook / "prompt.txt").write_bytes(exact.encode("utf-8"))
        command = _hook_command()
        trust = _hook_trust(home, resolved.snapshot.client_version, work, env, command, timeout)
        tier = (f"service_tier={_toml(service_tier)}",) if service_tier in tiers else ()
        argv = codex_command.build_codex_exec_argv(
            root=work, model=resolved.model, effort=effort, sandbox=None, network=False, ignore_user_config=True,
            ignore_rules=True, native_subagents="deny", json_events=True, codex_config={"approval_policy": "never"},
            extra_config=(*_CONFIG, f"permissions.llm_kit.filesystem={readable}", *_hook_settings(command), trust, *tier),
            image_paths=attached, ephemeral=True,
        )
        lines: list[str] = []

        def ready() -> bool:
            # codex saves the picture before the tool ends; where it could not save, the run goes on to say so.
            proof = _proof(hook)
            return proof == "changed" or (
                proof is not None and _picture_of(_thread_folder(_events("".join(lines)), home), proof) is not None)

        try:
            try:
                _, stderr, returncode = run_cli_streaming(
                    argv, _request(exact, len(attached)), work, log_prefix="[codex image]",
                    timeout_s=timeout, label="codex exec", hard_stop_markers=(), stdout_lines=lines,
                    env={**env, "RUST_LOG": _TOOL_LOG, _HOOK_FOLDER: str(hook)}, stop_when=ready, exact_stdin=True,
                )
            except AgentTimeoutError as exc:
                raise CodexImageError(f"codex made no picture within {timeout:g} seconds") from exc
            events = _events("".join(lines))
            proof = _proof(hook)
            thread = _thread_folder(events, home)
            picture = None if proof in (None, "changed") else _picture_of(thread, proof)
            # Without the hook's word no picture is returned: the tool may have drawn the placeholder.
            unproven = picture is None and (proof == "changed" or (proof is None and bool(_pictures(thread))))
            data = None if picture is None else picture.read_bytes()
        finally:
            # The caller writes the one copy that stays; a run that was stopped keeps none.
            _remove(_thread_folder(_events("".join(lines)), home))
    if unproven:
        raise CodexImageError("codex ran the image tool without this package's hook putting the exact prompt in, "
                              "so its picture is not used")
    if data is None:
        raise _failure(prompt, events, stderr, returncode, home)
    return CodexPicture(data, resolved.model)


def _checked_run(argv: list[str], request: str, cwd: Path, **kwargs: Any) -> tuple[str, str, int]:
    """The runner of the catalogue read, which refuses a codex too old for a picture at its ``--version`` answer."""
    stdout, stderr, returncode = run_cli_streaming(argv, request, cwd, **kwargs)
    if argv[-1] == "--version" and returncode == 0:
        found = re.search(r"(\d+)\.(\d+)\.(\d+)", stdout)
        if found is None or tuple(int(part) for part in found.groups()) < OLDEST:
            oldest = ".".join(str(part) for part in OLDEST)
            raise CodexImageError(
                f'codex --version said "{stdout.strip()[-100:]}". This package needs codex {oldest} or newer, because '
                "an older one may read any file of this user when a prompt names it: update codex "
                "(npm install -g @openai/codex@latest).")
    return stdout, stderr, returncode


def _tool_prompt(prompt: str, width: int, height: int) -> str:
    """The prompt the image tool gets: the wanted shape, then the caller's own words."""
    divisor = math.gcd(width, height)
    shape = "Square" if width == height else "Tall portrait" if width < height else "Wide landscape"
    return f"{shape} picture, {width // divisor}:{height // divisor} ({width}x{height}).\n{prompt}"


def _request(prompt: str, references: int) -> str:
    """The words for the Codex model.

    It reads the prompt and the pictures, so it calls the tool as it should, but
    writes one word as the tool's prompt: the hook puts the exact prompt there.
    """
    # The attached pictures are in the conversation, so the tool needs no file: its reads are limited, and where codex's
    # sandbox cannot start it can read none.
    attached = (
        ", with the attached pictures as its reference pictures, all of them and in their order "
        f"(num_last_images_to_include {references}, no file paths)," if references else ""
    )
    return (
        f"Call the image generation tool once{attached}. The prompt is the text between the prompt tags. Do not write it "
        "again: give the one word PROMPT as the tool's prompt, and the application puts that exact text in its place "
        'before the tool runs. Then answer "done". If the tool gives an error, answer with the exact words of the '
        f"error.\n<prompt>{prompt}</prompt>"
    )


def _toml(text: str) -> str:
    """``text`` as a TOML basic string with no character that a Windows batch launcher refuses."""
    quoted = json.dumps(text)
    for character in REFUSED_CHARACTERS:
        quoted = quoted.replace(character, f"\\u{ord(character):04x}")
    return quoted


def _hook_command(python: str = sys.executable, script: Path = _HOOK_SCRIPT, windows: bool = os.name == "nt") -> str:
    """The hook's command as codex gives it to a shell.

    On Windows codex runs a hook with PowerShell (``-NoProfile -Command``), where
    ``&`` runs a quoted path; elsewhere with the account's shell (``zsh -c``,
    ``bash -c``). It is the same for every run, so codex's hash of the hook is
    asked once; the run's folder goes in the environment.
    """
    if windows:
        # PowerShell takes a single-quoted word as it is, and ends it at any of these marks unless the mark is doubled.
        def word(text: str) -> str:
            return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", text) + "'"

        return f"& {word(python)} -I {word(str(script))}"
    return f"{shlex.quote(python)} -I {shlex.quote(str(script))}"


def _hook_settings(command: str) -> tuple[str, ...]:
    """The settings that add the hook around the image tool. A hook that fails before the call blocks the call."""
    def hook(more: str) -> str:
        return f'[{{matcher="image_gen.*",hooks=[{{type="command",command={_toml(command)},timeout=60{more}}}]}}]'

    return ("features.hooks=true", f"hooks.PreToolUse={hook(',onFailure=' + json.dumps('block'))}",
            f"hooks.PostToolUse={hook('')}")


def _hook_trust(home: Path, version: str, cwd: Path, env: dict[str, str], command: str, timeout: float) -> str:
    """The ``-c`` setting that trusts this package's hook and no other, from the hashes codex itself lists.

    ``codex app-server`` (``hooks/list``) starts no thread, so no hook, model or
    tool runs.
    """
    prefix = [str(part) for part in codex_command.resolve_codex_cli(env)]
    key = (tuple(prefix), version, command, str(home))
    if key in _TRUSTS:
        return _TRUSTS[key]
    argv = [*prefix, "app-server"]
    for setting in (*_hook_settings(command), 'model_provider="openai"', "features.plugins=false",
                    "features.remote_plugin=false", "features.apps=false"):
        argv += ["-c", setting]
    requests = [{"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "llm-kit", "version": "1"}}},
                {"method": "initialized"}, {"id": 2, "method": "hooks/list", "params": {"cwds": [str(cwd)]}}]
    lines: list[str] = []

    def answered() -> Optional[dict[str, Any]]:
        return next((event for event in _events("".join(lines)) if event.get("id") == 2 and "method" not in event), None)

    try:
        _, stderr, returncode = run_cli_streaming(
            argv, "".join(json.dumps(request) + "\n" for request in requests), cwd, log_prefix="[codex image]",
            timeout_s=timeout, label="codex app-server", hard_stop_markers=(), env=env, stdout_lines=lines,
            keep_stdin=True, stop_when=lambda: answered() is not None,
        )
    except AgentTimeoutError as exc:
        raise CodexImageError(f"codex listed no hooks within {timeout:g} seconds") from exc
    answer = answered()
    if answer is None or "error" in answer:
        words = answer["error"].get("message") if answer else " ".join(stderr.split())[-300:]
        raise CodexImageError(f"codex app-server did not list its hooks (exit {returncode}): {words}")
    ours = [hook for folder in answer["result"]["data"] for hook in folder["hooks"]
            if hook.get("source") == "sessionFlags" and hook.get("command") == command]
    if len(ours) != 2:
        raise CodexImageError(
            "codex does not list this package's hook (a managed requirement may forbid hooks), so no picture can be made")
    trust = ",".join(f"{_toml(hook['key'])}={{trusted_hash={_toml(hook['currentHash'])}}}" for hook in ours)
    _TRUSTS[key] = f"hooks.state={{{trust}}}"
    return _TRUSTS[key]


def _proof(folder: Path) -> Optional[str]:
    """What the hook saw after the tool: the id of the call that ran with the exact prompt, ``changed`` for another, or None.

    The id is the text of the file. An empty id names no call.
    """
    if (folder / "changed").exists():
        return "changed"
    exact = folder / "exact"
    return (exact.read_text(encoding="utf-8") or None) if exact.exists() else None


def _events(stdout: str) -> list[dict[str, Any]]:
    """The JSON events of the stream; a line that is not a JSON object is progress text."""
    events = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def _thread_folder(events: list[dict[str, Any]], home: Path) -> Optional[Path]:
    """Where Codex keeps the pictures of this run.

    The folder is read and removed, so the id from the stream must be a plain
    id: a path would lead to a folder that is not this run's.
    """
    thread = next((event.get("thread_id") for event in events if event.get("type") == "thread.started"), None)
    if not isinstance(thread, str) or not _PLAIN_ID.fullmatch(thread):
        return None
    return home / "generated_images" / thread


def _pictures(folder: Optional[Path]) -> list[Path]:
    """The pictures of a run's folder."""
    if folder is None or not folder.is_dir():
        return []
    return sorted(path for path in folder.iterdir() if path.suffix.lower() in _PICTURE_SUFFIXES)


def _picture_of(folder: Optional[Path], call: str) -> Optional[Path]:
    """The picture of one image tool call, which codex names by the call's id with other marks as ``_``."""
    stem = re.sub(r"[^A-Za-z0-9_-]", "_", call)
    return next((path for path in _pictures(folder) if path.stem == stem), None)


def _remove(folder: Optional[Path]) -> None:
    if folder is not None and folder.is_dir():
        shutil.rmtree(folder)


def _strings(value: Any) -> list[str]:
    """Every string in a value of JSON."""
    found, open_ = [], [value]
    while open_:
        item = open_.pop()
        if isinstance(item, str):
            found.append(item)
        elif isinstance(item, (dict, list)):
            open_.extend(reversed(list(item.values() if isinstance(item, dict) else item)))
    return found


def _service_answer(line: str) -> tuple[str, str, list[str]]:
    """What the image service answered in one failed call: status, codes and free text.

    The HTTP status and the ``code`` and ``type`` of the JSON body are the
    service's own, and no prompt changes them; the body's strings can quote the
    prompt. A body that is not JSON has no code or type, and the whole line is
    its free text.
    """
    match = _SERVICE_ANSWER.match(line)
    status, quoted = match.groups() if match else ("", None)
    body = None
    if quoted is not None:
        plain = _RUST_ESCAPE.sub(
            lambda escape: chr(int(escape[1], 16)) if escape[1] else _LETTERS.get(escape[2], escape[2]), quoted)
        try:
            body = json.loads(plain)
        except (ValueError, RecursionError):
            body = None
    if not isinstance(body, (dict, list)):
        return status, "", [line]
    error = body.get("error") if isinstance(body, dict) else None
    error = error if isinstance(error, dict) else body if isinstance(body, dict) else {}
    codes = " ".join(value for value in (error.get("code"), error.get("type")) if isinstance(value, str))
    return status, codes, _strings(body)


def _failure(prompt: str, events: list[dict[str, Any]], log: str, returncode: int, home: Path) -> CodexImageError:
    """Why the run made no picture: from codex's log of its failed tool first, then from what codex said.

    The model can lose a tool's error (it has answered ``undefined``), so codex's
    log has it, one line for each failed call. ``image generation ...`` is what
    the image service answered, its body quoted on that line. Other words of a
    tool can hold a path the model took from the prompt, printed raw, with line
    breaks and text that reads as more of the log. codex writes its own words
    before a path, so once any failed call is not the service's, the answer is a
    refusal, which only declines the request that forged it, or what failed:
    never a spent limit, too many requests or a lost login.

    The service's HTTP status and its body's ``code`` and ``type`` decide first,
    and no prompt changes them; a refusal anywhere comes before them. The prompt
    is taken out of free text only.
    """
    # The failed turn comes first: the message is cut, and an earlier error is of a try that codex made again.
    faults = [(event.get("error") or {}).get("message") for event in events if event.get("type") == "turn.failed"]
    faults += [event.get("message") for event in events if event.get("type") == "error"]
    said = [item.get("text") for item in (event.get("item") or {} for event in events)
            if item.get("type") == "agent_message" and not _NO_REASON.match(str(item.get("text")))]
    failed = [error.strip() for error in _TOOL_ERROR.findall(log)]
    service = [error for error in failed if error.startswith("image generation ")]
    answers = [_service_answer(error) for error in service]
    doubted = len(service) < len(failed)
    told = service + faults if doubted else service or faults + said
    words = " ".join(" ".join(str(part) for part in told if part).split())
    shown = (" ".join(" ".join(failed).split()) if doubted else words)[:600]
    # Free text can quote the prompt. Only a prompt that holds such words is taken out: a short one is also a part of
    # other words.
    answered = [text for _, _, texts in answers for text in texts]
    parts = [str(part) for part in (answered + faults if doubted else answered if service else faults + said) if part]
    if any(pattern.search(prompt) for pattern in (_DECLINED, _SPENT, _BUSY, _SIGNED_OUT)):
        parts = [part.replace(prompt, " ") for part in parts]
    free = " ".join(" ".join(parts).split())
    codes = " ".join(code for _, code, _ in answers)
    statuses = [status for status, _, _ in answers]
    if _DECLINED.search(codes) or _DECLINED.search(free):
        refusal = re.search("your request was rejected by the safety system", words, re.IGNORECASE)
        message = (words[refusal.start():] if refusal else f"Your request was rejected by the safety system. {words}")[:600]
        return CodexImageError(message, declined=message)
    if not doubted:
        # The service's status and fields decide first, then the free text.
        for evidence, answered_with in ((codes, statuses), (free, [])):
            if _SPENT.search(evidence):
                return CodexImageError(f"the Codex subscription limit is used up: {shown}")
            if "429" in answered_with or _BUSY.search(evidence):
                return CodexImageError(f"too many requests on the Codex subscription: {shown}")
            if "401" in answered_with or _SIGNED_OUT.search(evidence):
                return CodexImageError(
                    f"codex is not signed in with a ChatGPT subscription. Sign in on this machine (CODEX_HOME={home} "
                    "codex login --device-auth), or import a new credential (run llm-kit login codex, then give its "
                    f"string as {CODEX_LOGIN_ENV}). {shown}")
    reason = shown or " ".join(log.split())[-300:] or "codex gave no reason"
    return CodexImageError(f"codex made no picture (exit {returncode}): {reason}")


__all__ = ["MOST_REFERENCES", "SERVICE_TIER", "CodexImageError", "CodexPicture", "make_picture"]
