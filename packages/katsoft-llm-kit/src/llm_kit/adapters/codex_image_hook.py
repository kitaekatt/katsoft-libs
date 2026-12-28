"""The script codex runs around its image tool in a picture run (:mod:`llm_kit.adapters.codex_image`).

Before the call it puts the run's exact prompt in the place of the word the model
wrote; after it, it records which call ran and whether it ran with that prompt.
It reads its stdin and the run's folder, which the environment names, and writes
only there. The prompt is never on a command line.

It is started by its path with ``python -I``, so it imports only the standard
library.
"""
import json
import os
import sys
from pathlib import Path


def main() -> None:
    """Answer one hook call read from stdin; errors propagate, and a failed first hook blocks the tool."""
    folder = Path(os.environ["LLM_KIT_CODEX_HOOK_DIR"])
    call = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    prompt = (folder / "prompt.txt").read_bytes().decode("utf-8")
    event = call["hook_event_name"]
    if event == "PreToolUse":
        answer = {"hookEventName": event, "permissionDecision": "allow",
                  "updatedInput": {**call["tool_input"], "prompt": prompt}}
        sys.stdout.write(json.dumps({"hookSpecificOutput": answer}))
    elif event == "PostToolUse":
        # Codex runs this after the tool has saved its picture, with the input the tool really had. Written whole, then
        # renamed: the run is watched for it.
        part = folder / f"part-{os.getpid()}"
        part.write_text(json.dumps({"call": call["tool_use_id"]}), encoding="utf-8")
        part.replace(folder / ("exact.json" if call["tool_input"].get("prompt") == prompt else "changed.json"))
    else:
        raise ValueError(f"unknown hook event {event!r}")


if __name__ == "__main__":
    main()
