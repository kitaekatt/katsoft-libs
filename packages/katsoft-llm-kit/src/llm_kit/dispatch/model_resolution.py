"""Resolve a harness entry to its concrete model and effort menu, for dispatch.

Discovery (:func:`llm_kit.registry.models.discover_model_entries`) is offline: a
Codex entry that names a ``model_family`` is listed with ``model`` None. A
selection made for dispatch resolves it here, against ONE verified snapshot of
the active Codex CLI's catalogue (:func:`llm_kit.adapters.codex_catalog.read_codex_catalog`):

* a ``model_family`` entry takes the newest listed member of the family;
* an exact id (the entry's ``model``, or an explicit ``model=`` override, which
  is never replaced) must be in the catalogue, and takes that id's menu;
* the model is chosen first, then the effective effort (the caller's override,
  else the entry's default) is checked against that model's menu. Nothing is
  ever lowered: an unsupported effort raises with the exact id and the menu.

The returned :class:`~llm_kit.registry.model_family.ResolvedModel` carries the
snapshot, so validation and dispatch use the same catalogue. Claude and
opencode entries need no catalogue: they resolve to their declared model with
``efforts`` None (their backends keep their own effort validators).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Mapping, Optional, Union

from llm_kit.adapters import codex_catalog
from llm_kit.registry.model_endpoints import HARNESS_KIND, EndpointEntry
from llm_kit.registry.model_family import (
    FAMILY_HARNESS,
    CatalogSnapshot,
    ModelResolutionError,
    ResolvedModel,
    resolve_in_snapshot,
)
from llm_kit.registry.models import EndpointResolveError, discover_model_entries

#: ``reader(cwd, *, env) -> CatalogSnapshot``; the default runs the Codex CLI.
CatalogReader = Callable[..., CatalogSnapshot]


def _entry(entry: Union[EndpointEntry, str], project_root: Optional[str]) -> EndpointEntry:
    if not isinstance(entry, str):
        return entry
    found = discover_model_entries(project_root=project_root).get(entry)
    if found is None:
        raise EndpointResolveError(f"unknown model entry '{entry}'")
    return found


def resolve_model(
    entry: Union[EndpointEntry, str],
    *,
    model: Optional[str] = None,
    project_root: Optional[str] = None,
    cwd: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    reader: Optional[CatalogReader] = None,
) -> ResolvedModel:
    """The concrete model and menu of a harness ``entry``, with no effort check.

    Used by a selection that does not know its effort yet (the caller may still
    override it); :func:`resolve_entry` adds the effort check. ``entry`` is an
    entry or an entry id (looked up with discovery in ``project_root``);
    ``model`` an explicit exact id that replaces the entry's own selector.
    ``cwd`` and ``env`` are the working directory and environment the call will
    run in, where the Codex catalogue is read (default: the current directory,
    where a Codex call that names no directory runs; never ``project_root``,
    since Codex reads its configuration from the directory it runs in);
    ``reader`` replaces the catalogue reader.

    Raises ``EndpointResolveError`` for an unknown id or a non-harness entry and
    :class:`~llm_kit.registry.model_family.ModelResolutionError` when a Codex
    entry cannot be resolved here.
    """
    found = _entry(entry, project_root)
    if found.kind != HARNESS_KIND:
        raise EndpointResolveError(f"entry '{found.id}' is a {found.kind} entry, not a harness entry")
    harness = (found.harness or "").lower()
    if harness != FAMILY_HARNESS:
        selected = model or found.model
        if not selected:
            raise EndpointResolveError(f"entry '{found.id}' has no model")
        return ResolvedModel(entry_id=found.id, harness=harness, model=selected)
    where = Path(cwd) if cwd is not None else Path.cwd()
    snapshot = (reader or codex_catalog.read_codex_catalog)(where, env=env)
    if model is not None:
        return resolve_in_snapshot(snapshot, entry_id=found.id, model=model)
    if found.model_family is not None:
        return resolve_in_snapshot(snapshot, entry_id=found.id, model_family=found.model_family)
    return resolve_in_snapshot(snapshot, entry_id=found.id, model=found.model)


def resolve_entry(
    entry: Union[EndpointEntry, str],
    *,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    project_root: Optional[str] = None,
    cwd: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    reader: Optional[CatalogReader] = None,
) -> ResolvedModel:
    """:func:`resolve_model`, then check the effective effort against the model's menu.

    The effective effort is ``effort`` when given, else the entry's declared
    default; only that one is checked, so a valid override replaces an entry
    default the newest model no longer accepts. The result's ``effort`` is the
    checked value (None when neither is set). Raises as :func:`resolve_model`,
    and ``ModelResolutionError`` (``effort-unsupported``) naming the exact model
    and its menu.
    """
    found = _entry(entry, project_root)
    resolved = resolve_model(
        found, model=model, project_root=project_root, cwd=cwd, env=env, reader=reader
    )
    effective = effort if effort is not None else found.effort
    checked = resolved.check_effort(effective, subject=f"entry {found.id!r}")
    return ResolvedModel(
        entry_id=resolved.entry_id,
        harness=resolved.harness,
        model=resolved.model,
        model_family=resolved.model_family,
        efforts=resolved.efforts,
        default_effort=resolved.default_effort,
        effort=checked,
        snapshot=resolved.snapshot,
    )


__all__ = ["CatalogReader", "ModelResolutionError", "ResolvedModel", "resolve_entry", "resolve_model"]
