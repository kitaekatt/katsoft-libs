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

The run reads no user configuration and no project document, has no shell tool
and works in a read-only sandbox that no approval can lift. The prompt goes in on stdin, never in the argv.
The run's picture folder is removed however the run ends, an exception included,
and the run is ephemeral: Codex saves no session of it.

A run with no picture is a decline when its errors or the model's answers hold
the words of a safety refusal (:data:`_DECLINE`). The prompt and stderr, which
can repeat it, are never searched.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
from pathlib import Path
from typing import Any, NamedTuple, Optional, Sequence

from llm_kit.adapters import codex_catalog, codex_command
from llm_kit.adapters.claude_runner import run_cli_streaming
from llm_kit.adapters.codex_login import codex_environment
from llm_kit.completion.halt import AgentTimeoutError
from llm_kit.registry.model_endpoints import EndpointEntry
from llm_kit.registry.model_family import resolve_in_snapshot

#: Codex's image tool refuses a call with more reference pictures.
MOST_REFERENCES = 5

_CONFIG = (
    "features.shell_tool=false",
    "project_doc_max_bytes=0",
    'instructions="You only relay one request to the image tool."',
)
_PLAIN_ID = re.compile(r"[0-9a-f-]{36}", re.IGNORECASE)
_PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
#: Words with which Codex, its model or the image model refuses a request for safety.
_DECLINE = re.compile(
    r"safety system|safety_violations|moderation_blocked|content policy"
    r"|(?:can['\u2019]t|cannot|unable to) (?:help|assist) with",
    re.IGNORECASE,
)


class CodexImageError(RuntimeError):
    """The run made no picture; the message holds what Codex said about it.

    ``declined`` is what Codex said when the request was refused for safety, else ``None``.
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
    """Run ``codex exec`` once in ``cwd`` and return the picture that it made.

    ``references`` are absolute paths, sent in their order. Raises
    :class:`CodexImageError` when there is no picture (a decline, a spent quota,
    a failed run, the time limit), ``ModelResolutionError`` when the entry's
    model or effort is not in the Codex catalogue, and ``CodexExecutableError``
    for a wrong ``LLM_KIT_CODEX_EXECUTABLE``.
    """
    env = codex_environment(os.environ)
    home = codex_catalog.codex_home(env)
    resolved = resolve_in_snapshot(
        codex_catalog.read_codex_catalog(cwd, env=env), entry_id=entry.id,
        **({"model_family": entry.model_family} if entry.model_family else {"model": entry.model}),
    )
    argv = codex_command.build_codex_exec_argv(
        root=cwd, model=resolved.model,
        effort=resolved.check_effort(entry.effort, subject=f"entry {entry.id!r}"),
        sandbox="read-only", network=False, ignore_user_config=True, json_events=True,
        codex_config={"approval_policy": "never"}, extra_config=_CONFIG, image_paths=references, ephemeral=True,
    )
    lines: list[str] = []
    try:
        try:
            _, stderr, returncode = run_cli_streaming(
                argv, _request(prompt, width, height, len(references)), cwd, log_prefix="[codex image]",
                timeout_s=timeout, label="codex exec", hard_stop_markers=(), stdout_lines=lines, env=env,
            )
        except AgentTimeoutError as exc:
            raise CodexImageError(f"codex made no picture in {timeout:g} seconds") from exc
        events = _events("".join(lines))
        data = _first_picture(_thread_folder(events, home))
    finally:
        # The caller writes the one copy that stays; a run that was stopped keeps none.
        _remove(_thread_folder(_events("".join(lines)), home))
    if data is None:
        said = _words(events)
        words = said[:600] or stderr.strip()[-300:] or "it gave no reason"
        raise CodexImageError(f"codex made no picture (exit {returncode}): {words}",
                              declined=words if _DECLINE.search(said) else None)
    return CodexPicture(data, resolved.model)


def _request(prompt: str, width: int, height: int, references: int) -> str:
    """The words for the Codex model. The image model sees only what is in ``<prompt>`` and the pictures."""
    divisor = math.gcd(width, height)
    shape = "Square" if width == height else "Tall portrait" if width < height else "Wide landscape"
    attached = (
        ", with the attached pictures as its reference pictures, all of them and in their order," if references else ""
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


def _words(events: list[dict[str, Any]]) -> str:
    """What the run said: its errors first, then the answers of the model."""
    faults, said = [], []
    for event in events:
        if event.get("type") == "error":
            faults.append(event.get("message"))
        elif event.get("type") == "turn.failed":
            faults.append((event.get("error") or {}).get("message"))
        elif (event.get("item") or {}).get("type") == "agent_message":
            said.append(event["item"].get("text"))
    return " ".join(" ".join(str(part) for part in (*faults, *said) if part).split())


__all__ = ["MOST_REFERENCES", "CodexImageError", "CodexPicture", "make_picture"]
