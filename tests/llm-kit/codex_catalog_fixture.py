"""Synthetic Codex model catalogues for the latest-model resolution tests.

The shape follows the catalogue codex-cli 0.178.0 printed on 2026-12-17
(``codex debug models`` and ``models_cache.json``); the slugs and menus are
test data, not a statement about any real catalogue.
"""
from __future__ import annotations

import copy
import dataclasses
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

CLI_VERSION = "0.178.0"
NOW = datetime(2026, 12, 17, 20, 0, 0, tzinfo=timezone.utc)
THROUGH_MAX = ["low", "medium", "high", "xhigh", "max"]
THROUGH_ULTRA = THROUGH_MAX + ["ultra"]


def model(slug: str, efforts=THROUGH_ULTRA, *, visibility: str = "list", default: str = "medium",
          upgrade: Optional[dict] = None, priority: int = 1, **extra: Any) -> dict:
    """One catalogue record in the CLI's shape."""
    record = {
        "slug": slug,
        "display_name": slug,
        "visibility": visibility,
        "priority": priority,
        "default_reasoning_level": default,
        "supported_reasoning_levels": [{"effort": e, "description": e} for e in efforts],
        "upgrade": upgrade,
        "base_instructions": "printed form",
    }
    record.update(extra)
    return record


def remote_models() -> list:
    """A remote-shaped catalogue: three sol, two luna, astra with `persistent`, retiring and hidden ids."""
    return [
        model("gpt-6.3-astra", THROUGH_ULTRA + ["persistent"], priority=1),
        model("gpt-6.2-astra", priority=2),
        model("gpt-6.2-sol", priority=3, default="low"),
        model("gpt-reserve", THROUGH_MAX, visibility="hide", priority=4),
        model("gpt-6.1-sol", priority=6),
        model("gpt-6-sol", priority=8),
        model("gpt-6-luna", THROUGH_MAX, priority=9),
        model("gpt-5.6-sol", visibility="hide", priority=10, upgrade={
            "model": "gpt-6.2-sol", "migration_markdown": "retires", "retirement_at": "2026-12-23T20:00:00Z",
        }),
        model("gpt-5.6-luna", THROUGH_MAX, priority=12),
        model("codex-auto-review", THROUGH_MAX, visibility="hide", priority=13),
    ]


def printed(models: Optional[list] = None) -> dict:
    """What `codex debug models` prints: the models and nothing else."""
    return {"models": copy.deepcopy(remote_models() if models is None else models)}


def cache(models: Optional[list] = None, *, fetched_at: Optional[datetime] = None,
          client_version: str = CLI_VERSION, identity: str = "id-a") -> dict:
    """`models_cache.json`: the header plus the models (the cache form of base_instructions differs)."""
    records = copy.deepcopy(remote_models() if models is None else models)
    for record in records:
        record["base_instructions"] = "cached form"
    stamp = fetched_at if fetched_at is not None else NOW - timedelta(minutes=2)
    return {
        "fetched_at": stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "123Z",
        "etag": 'W/"test"',
        "client_version": client_version,
        "identity": identity,
        "models": records,
    }


def write_cache(codex_home: Path, document: dict) -> Path:
    codex_home.mkdir(parents=True, exist_ok=True)
    path = codex_home / "models_cache.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


class FakeCodex:
    """A runner for `codex --version` and `codex debug models`; records every call.

    ``catalogues`` is a list of printed documents served in turn (the last one
    repeats); ``on_models`` runs after each `debug models` call (a test uses it
    to rewrite the cache, as the real CLI does).
    """

    def __init__(self, catalogues: Optional[list] = None, *, version: str = CLI_VERSION,
                 returncode: int = 0, stdout: Optional[str] = None, on_models=None) -> None:
        self.catalogues = catalogues or [printed()]
        self.version = version
        self.returncode = returncode
        self.stdout = stdout
        self.on_models = on_models
        self.calls: list = []

    def __call__(self, argv, request, cwd, **kwargs):
        self.calls.append({"argv": [str(a) for a in argv], "cwd": Path(cwd), "env": kwargs.get("env")})
        if argv[-1] == "--version":
            return f"codex-cli {self.version}\n", "", 0
        index = min(sum(1 for c in self.calls if c["argv"][-1] == "models") - 1, len(self.catalogues) - 1)
        if self.on_models is not None:
            self.on_models(index)
        out = self.stdout if self.stdout is not None else json.dumps(self.catalogues[index])
        return out, "warn" if self.returncode else "", self.returncode

    @property
    def model_reads(self) -> int:
        return sum(1 for c in self.calls if c["argv"][-1] == "models")


def snapshot(models: Optional[list] = None, *, codex_home: Path = Path("codex-home")) -> Any:
    """An accepted snapshot of ``models`` (default: :func:`remote_models`), taken at :data:`NOW`."""
    from llm_kit.registry.model_family import accept_snapshot

    return accept_snapshot(
        printed(models), cache(models), cli_version=CLI_VERSION, now=NOW, codex_home=codex_home
    )


def extra_models(*slugs: str) -> list:
    """:func:`remote_models` plus a listed record for each of ``slugs`` (ids a test names)."""
    known = {record["slug"] for record in remote_models()}
    return remote_models() + [model(slug) for slug in slugs if slug not in known]


def stub_installed_codex(monkeypatch: Any) -> None:
    """Report an installed Codex CLI, so selection does not look for a real program.

    Patches :func:`llm_kit.adapters.codex_command.detect_codex`, the one
    detector the reachability check and the harness adapter call.
    """
    from llm_kit.adapters import codex_command

    detection = codex_command.CodexDetection(
        available=True,
        reason=f"codex-cli {CLI_VERSION}",
        version=codex_command.parse_codex_version(CLI_VERSION),
        argv_prefix=("codex",),
    )
    monkeypatch.setattr(codex_command, "detect_codex", lambda **kwargs: detection)


def stub_catalog(monkeypatch: Any, *slugs: str) -> list:
    """Serve :func:`snapshot` (plus ``slugs``) from every catalogue read; returns the read cwds.

    Patches :func:`llm_kit.adapters.codex_catalog.read_codex_catalog`, the one
    reader the backend, the adapter and model resolution call. Each snapshot
    records the directory it was read in, as the real reader's does. Also
    reports Codex as installed (:func:`stub_installed_codex`).
    """
    from llm_kit.adapters import codex_catalog

    stub_installed_codex(monkeypatch)

    reads: list = []

    def read(cwd: Any, **kwargs: Any) -> Any:
        reads.append(Path(cwd))
        return dataclasses.replace(snapshot(extra_models(*slugs)), cwd=Path(cwd))

    monkeypatch.setattr(codex_catalog, "read_codex_catalog", read)
    return reads
