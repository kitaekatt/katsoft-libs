"""One picture from ``codex exec``, on the login of the Codex CLI.

Codex has an image tool of its own. This module asks a Codex model to call that
tool once, then takes the picture from the folder where Codex keeps it
(``$CODEX_HOME/generated_images/<thread id>/``). On a ChatGPT login the picture
uses the subscription and has no API cost. The caller decides whether the login
may be used (:mod:`llm_kit.registry.cost`); ``llm-kit image generate`` does.

What the image tool decides, not the request:

* It takes no size. The wanted shape is the first line of the prompt, and the
  caller gets the size that was made.
* It takes no seed and no quality setting.
* It takes at most :data:`MOST_REFERENCES` reference pictures.

The run reads no user configuration, no rules and no project document, and has
no tool but the image tool: a prompt can hold a stranger's words, so neither the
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
import shutil
import tempfile
from pathlib import Path
from typing import Any, NamedTuple, Optional, Sequence

from llm_kit.adapters import codex_catalog, codex_command
from llm_kit.adapters.claude_runner import run_cli_streaming
from llm_kit.adapters.codex_login import CODEX_LOGIN_ENV, codex_environment
from llm_kit.completion.halt import AgentTimeoutError
from llm_kit.registry.model_endpoints import EndpointEntry
from llm_kit.registry.model_family import resolve_in_snapshot

#: Codex's image tool refuses a call with more reference pictures.
MOST_REFERENCES = 5
#: The first codex that was checked to hold the image tool's file reads to the run's permission profile.
OLDEST = (0, 174, 0)

#: Beside these, the run denies sub-agents (``native_subagents``).
_CONFIG = (
    'model_provider="openai"',
    'web_search="disabled"',
    "features.shell_tool=false",
    "features.apps=false",
    "features.plugins=false",
    "features.remote_plugin=false",
    "features.hooks=false",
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
    references: Sequence[Path], timeout: float, cwd: Path,
) -> CodexPicture:
    """Run ``codex exec`` once and return the picture that it made.

    The model catalogue is read in ``cwd``; the run works in a folder of its
    own. ``references`` are absolute paths, sent in their order. Raises
    :class:`CodexImageError` when there is no picture (a decline, a spent quota,
    a failed run, the time limit) or codex is older than :data:`OLDEST`,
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
    with tempfile.TemporaryDirectory(prefix="llm-kit-codex-") as made:
        folder = Path(made).resolve()  # the real path, which is what the system's sandbox compares
        work = folder / "cwd"
        work.mkdir()
        attached = [shutil.copyfile(path, folder / f"picture-{number}{path.suffix.lower()}")
                    for number, path in enumerate(references, 1)]
        readable = f'{{":minimal"="read", {json.dumps(str(folder), ensure_ascii=False)}="read"}}'
        argv = codex_command.build_codex_exec_argv(
            root=work, model=resolved.model, effort=effort, sandbox=None, network=False, ignore_user_config=True,
            ignore_rules=True, native_subagents="deny", json_events=True, codex_config={"approval_policy": "never"},
            extra_config=(*_CONFIG, f"permissions.llm_kit.filesystem={readable}"), image_paths=attached, ephemeral=True,
        )
        lines: list[str] = []
        try:
            try:
                _, stderr, returncode = run_cli_streaming(
                    argv, _request(prompt, width, height, len(attached)), work, log_prefix="[codex image]",
                    timeout_s=timeout, label="codex exec", hard_stop_markers=(), stdout_lines=lines,
                    env={**env, "RUST_LOG": _TOOL_LOG},
                )
            except AgentTimeoutError as exc:
                raise CodexImageError(f"codex made no picture within {timeout:g} seconds") from exc
            events = _events("".join(lines))
            data = _first_picture(_thread_folder(events, home))
        finally:
            # The caller writes the one copy that stays; a run that was stopped keeps none.
            _remove(_thread_folder(_events("".join(lines)), home))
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


def _request(prompt: str, width: int, height: int, references: int) -> str:
    """The words for the Codex model. The image model sees only what is in ``<prompt>`` and the pictures."""
    divisor = math.gcd(width, height)
    shape = "Square" if width == height else "Tall portrait" if width < height else "Wide landscape"
    # The attached pictures are in the conversation, so the tool needs no file: its reads are limited, and where codex's
    # sandbox cannot start it can read none.
    attached = (
        ", with the attached pictures as its reference pictures, all of them and in their order "
        f"(num_last_images_to_include {references}, no file paths)," if references else ""
    )
    return (
        f"Call the image generation tool once{attached} and this exact prompt, word for word. "
        'Then answer "done". If the tool gives an error, answer with the exact words of the error.\n'
        f"<prompt>{shape} picture, {width // divisor}:{height // divisor} ({width}x{height}).\n{prompt}</prompt>"
    )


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


def _first_picture(folder: Optional[Path]) -> Optional[bytes]:
    """The run's first picture."""
    if folder is None or not folder.is_dir():
        return None
    pictures = sorted(path for path in folder.iterdir() if path.suffix.lower() in _PICTURE_SUFFIXES)
    return pictures[0].read_bytes() if pictures else None


def _remove(folder: Optional[Path]) -> None:
    if folder is not None and folder.is_dir():
        shutil.rmtree(folder)


def _failure(prompt: str, events: list[dict[str, Any]], log: str, returncode: int, home: Path) -> CodexImageError:
    """Why the run made no picture: from codex's log of its failed tool first, then from what codex said.

    The model can lose a tool's error (it has answered ``undefined``), so codex's
    log has it, one line for each failed call. ``image generation ...`` is what
    the image service answered, its body quoted on that line. Other words of a
    tool can hold a path the model took from the prompt, printed raw, with line
    breaks and text that reads as more of the log. codex writes its own words
    before a path, so once any failed call is not the service's, the answer is a
    refusal, which only declines the request that forged it, or what failed:
    never a spent limit, too many requests or a lost login. The words of the
    prompt decide nothing either.
    """
    # The failed turn comes first: the message is cut, and an earlier error is of a try that codex made again.
    faults = [(event.get("error") or {}).get("message") for event in events if event.get("type") == "turn.failed"]
    faults += [event.get("message") for event in events if event.get("type") == "error"]
    said = [item.get("text") for item in (event.get("item") or {} for event in events)
            if item.get("type") == "agent_message" and not _NO_REASON.match(str(item.get("text")))]
    failed = [error.strip() for error in _TOOL_ERROR.findall(log)]
    service = [error for error in failed if error.startswith("image generation ")]
    doubted = len(service) < len(failed)
    told = service + faults if doubted else service or faults + said
    words = " ".join(str(part) for part in told if part)
    # An answer can quote the prompt. Only a prompt that holds such words is taken out: a short one is also a part of
    # other words.
    if any(pattern.search(prompt) for pattern in (_DECLINED, _SPENT, _BUSY, _SIGNED_OUT)):
        words = words.replace(prompt, " ")
    words = " ".join(words.split())
    shown = (" ".join(" ".join(failed).split()) if doubted else words)[:600]
    if _DECLINED.search(words):
        refusal = re.search("your request was rejected by the safety system", words, re.IGNORECASE)
        message = (words[refusal.start():] if refusal else f"Your request was rejected by the safety system. {words}")[:600]
        return CodexImageError(message, declined=message)
    if not doubted:
        if _SPENT.search(words):
            return CodexImageError(f"the Codex subscription limit is used up: {shown}")
        if _BUSY.search(words):
            return CodexImageError(f"too many requests on the Codex subscription: {shown}")
        if _SIGNED_OUT.search(words):
            return CodexImageError(
                f"codex is not signed in with a ChatGPT subscription. Sign in on this machine (CODEX_HOME={home} "
                "codex login --device-auth), or import a new credential (run llm-kit login codex, then give its string "
                f"as {CODEX_LOGIN_ENV}). {shown}")
    reason = shown or " ".join(log.split())[-300:] or "codex gave no reason"
    return CodexImageError(f"codex made no picture (exit {returncode}): {reason}")


__all__ = ["MOST_REFERENCES", "CodexImageError", "CodexPicture", "make_picture"]
