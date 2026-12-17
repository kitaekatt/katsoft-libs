"""Resolve a Codex model family to its newest listed model, with no Codex install.

Install katsoft-llm-kit, then run this file with plain Python. It writes a
stand-in ``codex`` executable and a ``CODEX_HOME`` in a temporary directory; it
reads and writes no user configuration and starts no model.

The shipped ``sol`` entry names the family ``sol``, never a version: each
selection reads the Codex catalogue once and takes the newest listed member.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from llm_kit.dispatch.model_resolution import resolve_entry
from llm_kit.registry.model_endpoints import HARNESS_KIND, EndpointEntry

_FAKE_CODEX = '''import json, os, sys
from pathlib import Path
if sys.argv[1:] == ["--version"]:
    print("codex-cli 9.9.9")
    raise SystemExit(0)
assert sys.argv[1:] == ["debug", "models"], sys.argv
levels = lambda *names: [{"effort": name} for name in names]
models = [
    {"slug": "gpt-6.1-sol", "visibility": "list", "upgrade": None,
     "default_reasoning_level": "medium", "supported_reasoning_levels": levels("low", "medium", "high")},
    {"slug": "gpt-6.2-sol", "visibility": "list", "upgrade": None,
     "default_reasoning_level": "medium", "supported_reasoning_levels": levels("low", "medium", "high", "ultra")},
    {"slug": "gpt-6.9-sol", "visibility": "hide", "upgrade": None,
     "default_reasoning_level": "medium", "supported_reasoning_levels": levels("low")},
]
home = Path(os.environ["CODEX_HOME"])
home.mkdir(parents=True, exist_ok=True)
(home / "models_cache.json").write_text(json.dumps(
    {"fetched_at": os.environ["FAKE_FETCHED_AT"], "client_version": "9.9.9", "models": models}))
print(json.dumps({"models": models}))
'''


def main() -> None:
    """Resolve the ``sol`` family at effort ``ultra``; errors propagate."""
    saved = {name: os.environ.get(name) for name in ("CODEX_HOME", "LLM_KIT_CODEX_EXECUTABLE", "FAKE_FETCHED_AT")}
    try:
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            script = root / "fake_codex.py"
            script.write_text(_FAKE_CODEX, encoding="utf-8")
            if os.name == "nt":
                launcher = root / "codex.cmd"
                launcher.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
            else:
                launcher = root / "codex"
                launcher.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{script}' \"$@\"\n", encoding="utf-8")
                launcher.chmod(0o755)
            os.environ["LLM_KIT_CODEX_EXECUTABLE"] = str(launcher)
            os.environ["CODEX_HOME"] = str(root / "codex-home")
            os.environ["FAKE_FETCHED_AT"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            entry = EndpointEntry(id="sol", base_url=None, model=None, kind=HARNESS_KIND,
                                  harness="codex", model_family="sol", effort="high")
            resolved = resolve_entry(entry, effort="ultra", cwd=root)
            print(json.dumps({key: value for key, value in resolved.to_json().items() if key != "catalog"}))
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


if __name__ == "__main__":
    main()
