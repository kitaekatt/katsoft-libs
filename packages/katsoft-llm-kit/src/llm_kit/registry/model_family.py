"""Model families and the Codex model catalogue: the pure half of latest-model resolution.

A shipped Codex registry entry names a model FAMILY (``model_family: sol``), not a
model id. The concrete id is the newest listed member of that family in the
active Codex CLI's model catalogue, read when a selection is made for dispatch
(:mod:`llm_kit.adapters.codex_catalog` reads it; this module decides). Adding a
newer family member to the catalogue therefore changes the resolved model with
no library release and no configuration change.

This module performs no I/O. It owns:

* the slug grammar (:func:`parse_slug`): ``gpt-<major>[.<minor>]-<family>``,
  matched in full; ``gpt-6`` is version ``(6, 0)``;
* the catalogue record (:class:`CatalogModel`) and its parser (:func:`parse_catalog`);
* snapshot acceptance (:func:`accept_snapshot`): the catalogue the CLI printed is
  accepted only when the CLI's cache proves it is the catalogue fetched from the
  server, recently, by this CLI version;
* family selection (:func:`select_newest`) and concrete resolution
  (:func:`resolve_in_snapshot`), which return a :class:`ResolvedModel` that
  carries the snapshot it came from, so validation and dispatch use one catalogue;
* the error every resolution failure raises (:class:`ModelResolutionError`).

Effort tokens come from the catalogue as written (any token matching
``[a-z][a-z0-9_-]*``, kept in catalogue order, low to high), so a new token such as
``persistent`` is accepted where the catalogue lists it with no library change.

Stdlib only; imports nothing outside ``registry``.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

#: The harness whose entries may name a model family.
FAMILY_HARNESS = "codex"

#: A family name, as a registry entry declares it (``sol``, ``luna``, ``astra``).
FAMILY_RE = re.compile(r"[a-z][a-z0-9]*")
_SLUG_RE = re.compile(r"gpt-(0|[1-9][0-9]*)(?:\.(0|[1-9][0-9]*))?-([a-z][a-z0-9]*)")
_EFFORT_RE = re.compile(r"[a-z][a-z0-9_-]*")
_VERSION_RE = re.compile(r"codex-cli (\S+)")

#: How old the fetched catalogue may be when a selection is made. The Codex CLI
#: refreshes its cache on its own short interval (measured 2026-12-17, codex-cli
#: 0.178.0: no refresh for at least 4 min 22 s without a foreign write, so about
#: 5 minutes), so a catalogue older than this after ``codex debug models`` means
#: the refresh is failing.
DEFAULT_MAX_AGE = timedelta(minutes=15)

#: The catalogue visibility of a model the CLI offers.
VISIBILITY_LISTED = "list"

REASON_HARNESS_UNAVAILABLE = "harness-unavailable"
REASON_CATALOG_UNREADABLE = "catalog-unreadable"
REASON_CATALOG_UNVERIFIED = "catalog-unverified"
REASON_CATALOG_STALE = "catalog-stale"
REASON_FAMILY_UNKNOWN = "family-unknown"
REASON_FAMILY_AMBIGUOUS = "family-ambiguous"
REASON_MODEL_UNLISTED = "model-unlisted"
REASON_EFFORT_UNSUPPORTED = "effort-unsupported"
REASON_UNRESOLVED = "unresolved"
REASONS = (
    REASON_HARNESS_UNAVAILABLE,
    REASON_CATALOG_UNREADABLE,
    REASON_CATALOG_UNVERIFIED,
    REASON_CATALOG_STALE,
    REASON_FAMILY_UNKNOWN,
    REASON_FAMILY_AMBIGUOUS,
    REASON_MODEL_UNLISTED,
    REASON_EFFORT_UNSUPPORTED,
    REASON_UNRESOLVED,
)

_LOGIN_REMEDY = (
    "run `codex login` (or check the network) and retry; `codex debug models` "
    "prints the catalogue the CLI uses"
)


class ModelResolutionError(Exception):
    """A model selection could not be resolved to a concrete model id and menu.

    ``reason`` is one of :data:`REASONS`; the message states the cause and what
    to do about it. Raised by :func:`resolve_in_snapshot`, :func:`accept_snapshot`,
    :func:`parse_catalog` and the catalogue reader. It is deliberately not an
    ``EndpointResolveError``: an entry that exists but cannot be resolved here is
    unavailable, not unknown.

    ``identity_changed`` is True only for the ``catalog-unverified`` refusal of
    a cache whose account identity changed during the read (another Codex
    session rewrote it); the catalogue reader retries that one refusal once.
    """

    def __init__(self, reason: str, message: str, *, identity_changed: bool = False) -> None:
        if reason not in REASONS:
            raise ValueError(f"unknown model resolution reason {reason!r}")
        super().__init__(message)
        self.reason = reason
        self.identity_changed = identity_changed


@dataclass(frozen=True)
class FamilyVersion:
    """A slug's family and version; ``version`` is ``(major, minor)``."""

    family: str
    version: "tuple[int, int]"


def parse_slug(slug: object) -> Optional[FamilyVersion]:
    """The family and version of ``slug``, or None when it is not a family member.

    The grammar is ``gpt-<major>[.<minor>]-<family>``, matched in full, with no
    leading zeros; ``gpt-6-sol`` is ``(6, 0)``. ``gpt-6.1.2-sol``, ``gpt-06-sol``,
    ``gpt-6-sol-mini`` and ``codex-auto-review`` belong to no family.
    """
    if not isinstance(slug, str):
        return None
    match = _SLUG_RE.fullmatch(slug)
    if match is None:
        return None
    major, minor, family = match.groups()
    return FamilyVersion(family, (int(major), int(minor or 0)))


def is_family_name(value: object) -> bool:
    """Whether ``value`` is a valid ``model_family`` value."""
    return isinstance(value, str) and FAMILY_RE.fullmatch(value) is not None


@dataclass(frozen=True)
class CatalogModel:
    """One model of the Codex catalogue, normalized to the fields resolution reads.

    ``efforts`` is the model's effort menu in catalogue order (low to high);
    ``upgrade`` is the catalogue's upgrade notice as canonical JSON (None when
    the model has none; a model with one is being retired). ``raw`` is the
    catalogue record as printed; it does not take part in equality.
    """

    slug: str
    visibility: str
    efforts: "tuple[str, ...]"
    default_effort: Optional[str]
    upgrade: Optional[str]
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @property
    def listed(self) -> bool:
        """Listed for selection: visible and not being retired."""
        return self.visibility == VISIBILITY_LISTED and self.upgrade is None


def _unreadable(where: str, detail: str) -> ModelResolutionError:
    return ModelResolutionError(
        REASON_CATALOG_UNREADABLE, f"the Codex model catalogue ({where}) is unreadable: {detail}"
    )


def _parse_model(item: object, where: str) -> CatalogModel:
    if not isinstance(item, Mapping):
        raise _unreadable(where, f"a model record is a {type(item).__name__}, not an object")
    slug = item.get("slug")
    if not isinstance(slug, str) or not slug:
        raise _unreadable(where, "a model record has no slug")
    visibility = item.get("visibility")
    if not isinstance(visibility, str) or not visibility:
        raise _unreadable(where, f"model {slug!r} has no visibility")
    levels = item.get("supported_reasoning_levels")
    if levels is None:
        levels = []
    if not isinstance(levels, list):
        raise _unreadable(where, f"model {slug!r}: supported_reasoning_levels is not a list")
    efforts = []
    for level in levels:
        effort = level.get("effort") if isinstance(level, Mapping) else None
        if not isinstance(effort, str) or _EFFORT_RE.fullmatch(effort) is None:
            raise _unreadable(where, f"model {slug!r} lists an invalid effort {effort!r}")
        if effort in efforts:
            raise _unreadable(where, f"model {slug!r} lists effort {effort!r} twice")
        efforts.append(effort)
    default = item.get("default_reasoning_level")
    if default is not None and not isinstance(default, str):
        raise _unreadable(where, f"model {slug!r}: default_reasoning_level is not a string")
    upgrade = item.get("upgrade")
    if upgrade is not None and not isinstance(upgrade, Mapping):
        raise _unreadable(where, f"model {slug!r}: upgrade is not an object")
    return CatalogModel(
        slug=slug,
        visibility=visibility,
        efforts=tuple(efforts),
        default_effort=default,
        upgrade=None if upgrade is None else json.dumps(upgrade, sort_keys=True),
        raw=dict(item),
    )


def parse_catalog(document: object, *, where: str = "codex debug models") -> "tuple[CatalogModel, ...]":
    """The normalized models of a catalogue document (``{"models": [...]}``).

    Raises :class:`ModelResolutionError` (``catalog-unreadable``) for a document
    that is not an object with a ``models`` list, a record without a slug or
    visibility, an effort token outside ``[a-z][a-z0-9_-]*``, and a duplicated slug.
    """
    models = document.get("models") if isinstance(document, Mapping) else None
    if not isinstance(models, list):
        raise _unreadable(where, "no `models` list")
    parsed = tuple(_parse_model(item, where) for item in models)
    seen: set = set()
    for model in parsed:
        if model.slug in seen:
            raise _unreadable(where, f"model {model.slug!r} appears twice")
        seen.add(model.slug)
    return parsed


def parse_cli_version(text: str) -> str:
    """The version in ``codex --version`` output (``codex-cli 0.178.0`` -> ``0.178.0``)."""
    match = _VERSION_RE.search(text or "")
    if match is None:
        raise _unreadable("codex --version", f"no `codex-cli <version>` in {text.strip()!r}")
    return match.group(1)


def _parse_time(value: object) -> datetime:
    if not isinstance(value, str):
        raise _unreadable("models_cache.json", f"fetched_at is {value!r}, not a timestamp")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    # Codex writes nanoseconds; datetime keeps microseconds.
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError as exc:
        raise _unreadable("models_cache.json", f"fetched_at {value!r} is not ISO 8601") from exc
    if stamp.tzinfo is None:
        raise _unreadable("models_cache.json", f"fetched_at {value!r} has no time zone")
    return stamp


@dataclass(frozen=True)
class CatalogSnapshot:
    """One accepted Codex catalogue: the models and where they came from.

    ``client_version`` is the Codex CLI version that fetched it, ``fetched_at``
    when, ``identity`` the cache's account identity, ``codex_home`` the Codex
    home whose cache proved it. Resolution reads one snapshot per selection and
    carries it to validation and dispatch.
    """

    models: "tuple[CatalogModel, ...]"
    client_version: str
    fetched_at: datetime
    codex_home: Path
    identity: Optional[str] = None
    harness: str = FAMILY_HARNESS
    #: The directory the catalogue was read in. Codex reads project config from
    #: its working directory, so a snapshot holds for dispatches in that
    #: directory only (None: not recorded).
    cwd: Optional[Path] = None

    def get(self, slug: str) -> Optional[CatalogModel]:
        """The model with ``slug``, or None."""
        return next((model for model in self.models if model.slug == slug), None)

    def menu(self, slug: str) -> "tuple[str, ...]":
        """``slug``'s effort menu; raises ``model-unlisted`` when the catalogue lacks it."""
        model = self.get(slug)
        if model is None:
            raise ModelResolutionError(
                REASON_MODEL_UNLISTED,
                f"the Codex model catalogue (codex-cli {self.client_version}, fetched "
                f"{_iso(self.fetched_at)}) lists no model {slug!r}; listed models: "
                f"{', '.join(m.slug for m in self.models if m.listed) or '<none>'}",
            )
        return model.efforts

    def families(self) -> "tuple[str, ...]":
        """The families with at least one listed member, sorted."""
        found = {parse_slug(m.slug) for m in self.models if m.listed}
        return tuple(sorted({item.family for item in found if item is not None}))

    def provenance(self) -> dict:
        """The JSON provenance a selection reports."""
        return {
            "source": "codex debug models",
            "client_version": self.client_version,
            "fetched_at": _iso(self.fetched_at),
            "codex_home": str(self.codex_home),
            "identity": self.identity,
        }


def _iso(stamp: datetime) -> str:
    return stamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def accept_snapshot(
    printed: object,
    cache: object,
    *,
    cli_version: str,
    now: datetime,
    codex_home: Path,
    identity_before: Optional[str] = None,
    max_age: timedelta = DEFAULT_MAX_AGE,
) -> CatalogSnapshot:
    """Accept the catalogue ``codex debug models`` printed, or raise why not.

    ``printed`` is that command's JSON; ``cache`` the JSON of
    ``<codex_home>/models_cache.json`` read right after it (None when the file is
    absent); ``identity_before`` the cache identity read before the command ran.
    The command silently prints the catalogue bundled with the binary when it
    cannot fetch one, so the printed catalogue alone proves nothing. It is
    accepted only when all of these hold:

    * the cache exists (else ``catalog-unverified``: the CLI could not fetch);
    * the cache was written by the running CLI version, or by that version without
      its pre-release suffix, which is what a pre-release build writes (else
      ``catalog-stale``);
    * its ``fetched_at`` is not in the future (else ``catalog-unverified``) and is
      no older than ``max_age`` (else ``catalog-stale``);
    * the cache identity did not change during the read (else
      ``catalog-unverified``: another Codex account rewrote the cache, even when
      its records happen to match);
    * the printed and cached models are the same normalized records in the same
      order (else ``catalog-unverified``).

    Raises :class:`ModelResolutionError`; returns the snapshot otherwise.
    """
    models = parse_catalog(printed)
    if cache is None:
        raise ModelResolutionError(
            REASON_CATALOG_UNVERIFIED,
            f"Codex printed its bundled model catalogue: no catalogue was fetched "
            f"({codex_home / 'models_cache.json'} does not exist). The CLI is not signed "
            f"in or cannot reach the server; {_LOGIN_REMEDY}",
        )
    if not isinstance(cache, Mapping):
        raise _unreadable("models_cache.json", "the cache is not a JSON object")
    cached_models = parse_catalog(cache, where="models_cache.json")
    cached_version = cache.get("client_version")
    if cached_version not in (cli_version, cli_version.partition("-")[0]):
        raise ModelResolutionError(
            REASON_CATALOG_STALE,
            f"the Codex model catalogue cache was written by codex-cli {cached_version!r}, "
            f"but codex-cli {cli_version} is running, so the running CLI did not refresh it; "
            f"{_LOGIN_REMEDY}",
        )
    fetched_at = _parse_time(cache.get("fetched_at"))
    if fetched_at > now:
        raise ModelResolutionError(
            REASON_CATALOG_UNVERIFIED,
            f"the Codex model catalogue cache says it was fetched at {_iso(fetched_at)}, "
            f"after the current time {_iso(now)}; check the system clock and retry",
        )
    age = now - fetched_at
    if age > max_age:
        raise ModelResolutionError(
            REASON_CATALOG_STALE,
            f"the Codex model catalogue was fetched at {_iso(fetched_at)}, "
            f"{int(age.total_seconds())} s ago (the limit is {int(max_age.total_seconds())} s), "
            f"so the CLI's refresh is failing; {_LOGIN_REMEDY}",
        )
    identity = cache.get("identity")
    identity = identity if isinstance(identity, str) else None
    if identity_before is not None and identity != identity_before:
        raise ModelResolutionError(
            REASON_CATALOG_UNVERIFIED,
            "the Codex model catalogue could not be verified: another Codex account "
            "rewrote the catalogue cache while it was being read; retry",
            identity_changed=True,
        )
    if models != cached_models:
        raise ModelResolutionError(
            REASON_CATALOG_UNVERIFIED,
            "the Codex model catalogue could not be verified: the printed catalogue is "
            f"not the fetched one (Codex printed its bundled catalogue); {_LOGIN_REMEDY}",
        )
    return CatalogSnapshot(
        models=models,
        client_version=cli_version,
        fetched_at=fetched_at,
        codex_home=codex_home,
        identity=identity,
    )


def select_newest(snapshot: CatalogSnapshot, family: str) -> CatalogModel:
    """The newest listed member of ``family`` in ``snapshot``.

    Candidates are listed models (visible, no upgrade notice) whose slug parses
    with :func:`parse_slug` into ``family``. Catalogue priority and upgrade
    suggestions are ignored, so a selection never crosses into another family.
    Raises ``family-unknown`` when there is no candidate and ``family-ambiguous``
    when two candidates share the highest version.
    """
    members = []
    for model in snapshot.models:
        parsed = parse_slug(model.slug)
        if parsed is not None and parsed.family == family and model.listed:
            members.append((parsed.version, model))
    if not members:
        raise ModelResolutionError(
            REASON_FAMILY_UNKNOWN,
            f"the Codex model catalogue (codex-cli {snapshot.client_version}, fetched "
            f"{_iso(snapshot.fetched_at)}) lists no model of family {family!r}; listed "
            f"families: {', '.join(snapshot.families()) or '<none>'}",
        )
    top = max(version for version, _model in members)
    newest = [model for version, model in members if version == top]
    if len(newest) > 1:
        raise ModelResolutionError(
            REASON_FAMILY_AMBIGUOUS,
            f"the Codex model catalogue lists more than one newest {family!r} model: "
            f"{', '.join(model.slug for model in newest)}; name one with `model:`",
        )
    return newest[0]


@dataclass(frozen=True)
class ResolvedModel:
    """A selection's concrete model, its effort menu and the catalogue it came from.

    ``model_family`` is the family the entry named (None for an exact id).
    ``efforts`` is the model's menu from ``snapshot`` (None when the harness has
    no catalogue, such as claude; that harness keeps its own validator).
    ``effort`` is the validated effective effort, or None when none was given.
    ``override`` is True when the model is an exact id the caller named in place
    of the entry's own selector (see :meth:`check_selector`).
    """

    entry_id: str
    harness: str
    model: str
    model_family: Optional[str] = None
    efforts: "Optional[tuple[str, ...]]" = None
    default_effort: Optional[str] = None
    effort: Optional[str] = None
    snapshot: Optional[CatalogSnapshot] = field(default=None, compare=False, repr=False)
    override: bool = False

    def check_selector(self, *, entry_id: str, harness: Optional[str],
                       model: Optional[str], model_family: Optional[str]) -> None:
        """Raise ``ValueError`` unless this is a resolution of that entry's own selector.

        The entry id, harness and selector must match: a family entry's
        resolution names the same family, an exact entry's the same id. A
        resolution with ``override`` (an exact id the caller named) matches any
        selector of the same entry and harness. A same-id resolution made from
        another registry layer (another family, pin or harness) is refused.
        """
        if self.entry_id != entry_id:
            raise ValueError(f"the resolution is another entry's ({self.entry_id!r}, not {entry_id!r})")
        if (harness or "").lower() != self.harness:
            raise ValueError(
                f"the resolution of {entry_id!r} is for another harness ({self.harness!r}, not {harness!r})"
            )
        if self.override:
            return
        if model_family is not None:
            if self.model_family != model_family:
                raise ValueError(
                    f"the resolution of {entry_id!r} names another selector "
                    f"({self.model_family or self.model!r}, not family {model_family!r})"
                )
        elif self.model_family is not None or self.model != model:
            raise ValueError(
                f"the resolution of {entry_id!r} names another selector "
                f"({self.model_family or self.model!r}, not model {model!r})"
            )

    def check_effort(self, effort: Optional[str], *, subject: Optional[str] = None) -> Optional[str]:
        """Return ``effort`` when this model's menu accepts it (None passes).

        Raises ``effort-unsupported`` naming the exact model and its menu. A model
        without a catalogue menu (``efforts`` None) accepts any effort here; its
        harness validates it.
        """
        if effort is None or self.efforts is None:
            return effort
        if effort in self.efforts:
            return effort
        who = subject or f"entry {self.entry_id!r}"
        raise ModelResolutionError(
            REASON_EFFORT_UNSUPPORTED,
            f"{who}: model {self.model!r} does not accept effort {effort!r}; accepted "
            f"efforts: {'|'.join(self.efforts) or '<none>'}. Neither the model nor the "
            "effort is lowered: choose an accepted effort",
        )

    def to_json(self) -> dict:
        """The JSON form ``llm-kit models resolve`` reports."""
        return {
            "entry": self.entry_id,
            "harness": self.harness,
            "model": self.model,
            "model_family": self.model_family,
            "efforts": None if self.efforts is None else list(self.efforts),
            "default_effort": self.default_effort,
            "effort": self.effort,
            "catalog": None if self.snapshot is None else self.snapshot.provenance(),
        }


def resolve_in_snapshot(
    snapshot: CatalogSnapshot,
    *,
    entry_id: str,
    model: Optional[str] = None,
    model_family: Optional[str] = None,
    effort: Optional[str] = None,
) -> ResolvedModel:
    """Resolve an exact ``model`` or a ``model_family`` against one snapshot.

    An exact id must be in the catalogue (any visibility: a hidden id named
    explicitly is honoured); a family resolves with :func:`select_newest`. The
    model is chosen first, then ``effort`` (when given) is checked against that
    model's menu; nothing is ever lowered. Exactly one of ``model`` and
    ``model_family`` must be given.
    """
    if (model is None) == (model_family is None):
        raise ValueError("resolve_in_snapshot needs exactly one of model and model_family")
    if model is not None:
        snapshot.menu(model)  # raises model-unlisted
        chosen = snapshot.get(model)
    else:
        chosen = select_newest(snapshot, model_family)
    assert chosen is not None
    resolved = ResolvedModel(
        entry_id=entry_id,
        harness=snapshot.harness,
        model=chosen.slug,
        model_family=model_family,
        efforts=chosen.efforts,
        default_effort=chosen.default_effort,
        snapshot=snapshot,
    )
    checked = resolved.check_effort(effort)
    if checked is None:
        return resolved
    return replace(resolved, effort=checked)


def unresolved_family(entry_id: str, model_family: str) -> ModelResolutionError:
    """The error for a family entry that reached a step needing a concrete model."""
    return ModelResolutionError(
        REASON_UNRESOLVED,
        f"entry {entry_id!r} names model family {model_family!r}, not a model; resolve it "
        "first (llm_kit.dispatch.model_resolution.resolve_entry, or select it with "
        "llm_kit.dispatch.factory.create_backend)",
    )



__all__ = [
    "DEFAULT_MAX_AGE",
    "FAMILY_HARNESS",
    "REASONS",
    "CatalogModel",
    "CatalogSnapshot",
    "FamilyVersion",
    "ModelResolutionError",
    "ResolvedModel",
    "accept_snapshot",
    "is_family_name",
    "parse_catalog",
    "parse_cli_version",
    "parse_slug",
    "resolve_in_snapshot",
    "select_newest",
    "unresolved_family",
]
