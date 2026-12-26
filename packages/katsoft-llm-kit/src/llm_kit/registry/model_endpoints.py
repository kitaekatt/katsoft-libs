"""Registry of OpenAI-compatible model endpoints declared in the user profile.

A *model endpoint* is any OpenAI-compatible server a harness or a script can
drive -- typically a locally hosted, keyless one (llama.cpp, ollama, vllm, LM
Studio), but a keyed vendor endpoint is expressible too. The endpoints
themselves are machine-specific facts (host names, ports, model ids), so this
module ships only the READER: the declarations live in a file the user owns.

Location, in order:

1. ``$MODEL_ENDPOINTS_REGISTRY`` when set -- an explicit path (``~`` expanded).
2. otherwise ``$XDG_CONFIG_HOME/llm-kit/model-endpoints.yaml`` (fallback
   ``$HOME/.config/llm-kit/model-endpoints.yaml``) -- the neutral convention.
   The expression is home-relative, so it is the same on every machine and
   names none.
3. otherwise ``~/.claude/config/model-endpoints.yaml``, READ ONLY and only when
   the neutral file does not exist -- the location an earlier release used.
   Nothing here ever writes it.

Absence semantics differ by how the path was chosen, deliberately:

- CONVENTION path, file missing -> an EMPTY registry. The convention is probed
  on every machine, so absence is the normal not-opted-in state, never an
  error.
- OVERRIDE set, file missing -> :class:`EndpointRegistryError`. An explicit
  pointer that dangles is a misconfiguration and must be loud.
- EITHER path, file EXISTS but is unparseable or schema-invalid ->
  :class:`EndpointRegistryError` naming the path and the defect. Individual
  entries that cannot be classified or validated are skipped with notes, but a
  present registry that cannot be read must never read as a silent empty.

File schema (``version:`` exists for a true break; unknown keys are ignored so
the schema can grow additively)::

    version: 1
    default: <entry id>        # the entry used when a caller names none
    models:
      <entry id>:
        base_url: http://<host>:<port>/v1   # required, OpenAI-compatible base
        model: <model id>                   # required, what the server serves
        name: <human label>                 # optional
        context_window: <tokens>            # optional
        reasoning_effort: <effort>          # optional per-entry default
        effort_style: <style>               # optional; how THIS server takes an effort:
                                            #   top-level | ninfer | chat_template_kwargs | reasoning-object
                                            #   | unsupported (see "Effort delivery")
        key_env: <ENV VAR>                  # optional; omitted = keyless
        key_file: <path>                    # optional bare-value credential file
        output: text | image                # optional output kind; omitted = text
        seed_style: top-level | sd_cpp      # optional image seed wire style; omitted = top-level
        frontdoor: true                     # optional; base_url IS an llm-scripting-kit
                                            #   front door and `model` is the NAME sent to it
        frontdoor_group: <group>            # optional, frontdoor entries only; the routing
                                            #   group `model` stands for. Omitted = `model` IS
                                            #   the group. A sized name (qwen3.8-240k) maps to
                                            #   its group here and its context_window is the
                                            #   size the front door routes on.
        billing:                            # optional; transport entries only
          mode: unmetered                   # unmetered | provider-reported
          owner: self                       # optional; the user owns the hardware (see below)
        routing:                            # optional; transport entries only
          group: <front-door model name>
          order: 1                          # lower tiers fill first
          max_parallel: <int>               # omitted = uncapped
          size_only: <bool>                 # omitted = false; true = a tier the door uses only
                                            #   for a request no ordinary tier can hold (never
                                            #   as busy-spill; for a tier that costs a swap)
          effort_style: top-level           # top-level | ninfer | chat_template_kwargs | reasoning-object
                                            #   | unsupported; omitted = top-level
      <harness entry id>:
        harness: <harness name>             # required instead of base_url
        model: <model id>                   # required, what the harness drives
        effort: <effort>                    # optional harness setting
        endpoint: <transport entry id>      # optional; the endpoint this harness runs on
        name: <human label>                 # optional
        conserve_usage: <bool | mapping>    # optional; see conserve.py
        output: text | image                # optional; image = codex only, the model calls the
                                            #   image tool of Codex (`llm-kit image generate`)

Cost-class metadata. ``billing.mode: unmetered`` states marginal cost (USD 0),
not who owns the hardware: a provider free tier is unmetered too. The cost class
``local`` therefore also needs ``billing.owner: self``, the user's own statement
that the endpoint runs on hardware they own; an unmetered entry without it is
classified ``metered`` (billing unverified). A harness entry whose model string
is opaque (opencode) names the transport entry it runs on with ``endpoint:``
and takes that entry's cost class; the reference is the user's assertion that
the harness's own provider configuration really points there.

Entry ids are the endpoint names: ``llm_kit.registry.models.resolve_endpoint``
injects each entry as a named endpoint, so ``resolve_endpoint("<entry id>")``
resolves it. The DEFAULT entry has no magic endpoint name -- it is reached
through this module's API, ``resolve_registry_entry(None)``.

Effort delivery (vocabulary: :mod:`llm_kit.registry.effort`). A DIRECT call to
a transport entry resolves its effort style in this order
(:func:`resolve_effort_style`): the entry's own ``effort_style``; else
``top-level`` when ``frontdoor: true`` (the front door accepts top-level); else
a ``routing.effort_style`` the entry DECLARED; else none, and the effort is not
sent. A declared-but-invalid style resolves to none and does not fall through:
a typo never picks a wire format. The front door, forwarding to a deployment,
uses the entry's ``effort_style`` when declared and otherwise
``routing.effort_style``, whose omission still means ``top-level``
(:func:`deployment_effort_style`). ``load_endpoint_registry`` rejects a
transport entry whose ``reasoning_effort`` has no deliverable style, and notes
an entry whose two declared styles disagree. ``reasoning-object`` is opt-in
only: no default or fall-through selects it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, Mapping, Optional, Sequence

from .effort import (
    EFFORT_STYLES,
    SOURCE_ENDPOINT,
    SOURCE_FRONTDOOR,
    SOURCE_NONE,
    SOURCE_ROUTING,
    TOP_LEVEL,
    EffortDelivery,
)
from .conserve import (
    _CONSERVE_USAGE_OMITTED,
    ConserveConfigError,
    ConserveSpec,
    parse_conserve_usage,
)
from .user_paths import neutral_registry_file

#: Environment variable overriding the registry path.
REGISTRY_ENV = "MODEL_ENDPOINTS_REGISTRY"

#: The LEGACY location, relative to the user's home directory. The neutral
#: convention is :func:`llm_kit.registry.user_paths.neutral_registry_file`.
REGISTRY_RELATIVE_PATH = Path(".claude") / "config" / "model-endpoints.yaml"

# Entry kinds are deliberately strings: the registry is a YAML seam shared by
# consumers that do not need to import an enum just to decide which adapter can
# honour an entry.
TRANSPORT_KIND = "transport"
HARNESS_KIND = "harness"

#: Harnesses whose cost class follows their authentication state (see
#: ``llm_kit.registry.cost``); a declared ``endpoint`` does not apply to them.
AUTH_CLASSIFIED_HARNESSES = ("claude", "codex")


def legacy_registry_path() -> Path:
    """The legacy registry path: ``~/.claude/config/model-endpoints.yaml`` (read-only fallback)."""
    return Path.home() / REGISTRY_RELATIVE_PATH


def default_registry_path() -> Path:
    """The conventional registry path for the current user.

    The neutral file when anything exists at that path, else the legacy file
    when it exists, else the neutral path (absent). Resolved per call rather
    than bound at import time: the home directory is a runtime fact (and tests
    redirect it), so a module constant would freeze whichever home happened to
    exist when the module was first imported. Touches nothing.
    """
    return _convention_registry_path(None)


def _convention_registry_path(environ: Optional[Mapping[str, str]]) -> Path:
    """:func:`default_registry_path` against an explicit environment (``None``: the process's)."""
    neutral = neutral_registry_file(environ)
    if os.path.lexists(neutral):
        return neutral
    legacy = legacy_registry_path()
    if os.path.lexists(legacy):
        return legacy
    return neutral


class EndpointRegistryError(Exception):
    """The registry exists but could not be read, or a requested entry is absent."""


class EndpointMetadataError(EndpointRegistryError):
    """An entry has invalid frontier classification metadata."""


@dataclass(frozen=True)
class EndpointEntry:
    """One declared model entry. ``key_env`` None means keyless.

    ``key_file`` retains its configured, unexpanded path; credential lookup
    expands it only when every higher-precedence source misses.

    The first fields retain the original transport-entry order so callers that
    construct an ``EndpointEntry`` positionally keep working.  A harness entry
    has ``base_url`` set to None and carries its harness-specific fields.

    ``effort_style`` is the entry-level effort style; None with
    ``effort_style_declared`` True means the key was present but invalid.

    ``billing_owner`` is the declared ``billing.owner`` (``self`` or None) of a
    transport entry. ``endpoint`` is the id of the transport entry a harness
    entry runs on (None: not declared); both feed ``llm_kit.registry.cost``.

    ``model_family`` names a Codex model family (``sol``) instead of a model id:
    such an entry has ``model`` None, and the concrete id is the newest listed
    member of the family in the Codex catalogue at selection time
    (:mod:`llm_kit.dispatch.model_resolution`). Every other entry has a ``model``.

    ``output`` is ``text`` (default) or ``image``. Image entries are excluded
    from text backend creation. ``seed_style`` is the image seed wire style:
    ``top-level`` (default) or ``sd_cpp``.
    """

    id: str
    base_url: Optional[str]
    model: Optional[str]
    name: Optional[str] = None
    context_window: Optional[int] = None
    reasoning_effort: Optional[str] = None
    key_env: Optional[str] = None
    kind: str = TRANSPORT_KIND
    harness: Optional[str] = None
    effort: Optional[str] = None
    tier: Optional[int] = None
    family: Optional[str] = None
    conserve_usage: Optional[ConserveSpec] = None
    conserve_usage_omitted: bool = False
    routing: Optional["RoutingConfig"] = None
    key_file: Optional[str] = None
    frontdoor: bool = False
    billing_mode: Optional[str] = None
    effort_style: Optional[str] = None
    effort_style_declared: bool = False
    billing_owner: Optional[str] = None
    endpoint: Optional[str] = None
    frontdoor_group: Optional[str] = None
    model_family: Optional[str] = None
    output: str = "text"
    seed_style: str = "top-level"


@dataclass(frozen=True)
class RoutingConfig:
    """Optional front-door routing metadata for a transport entry.

    ``effort_style`` keeps its ``top-level`` default when the key is omitted
    (``effort_style_declared`` False) -- the front door's long-standing
    behavior. A declared-but-invalid value is None: no wire format is guessed.
    """

    group: str
    order: int = 1
    max_parallel: Optional[int] = None
    # top-level | ninfer (top-level, high->xhigh) | chat_template_kwargs | reasoning-object | unsupported
    effort_style: Optional[str] = TOP_LEVEL
    effort_style_declared: bool = False
    # A tier the front door uses only when no ordinary tier of the group can
    # hold the request's size -- never as a busy-spill (see tiers_for_size).
    size_only: bool = False


@dataclass(frozen=True)
class EndpointRegistry:
    """The parsed registry. ``entries`` is empty when no registry exists.

    ``path`` is the file the entries came from, or None for the empty
    not-opted-in registry -- carried so a consumer can name the file in its own
    diagnostics.
    """

    default_id: Optional[str] = None
    entries: Dict[str, EndpointEntry] = field(default_factory=dict)
    path: Optional[Path] = None
    notes: list[str] = field(default_factory=list)


def harness_entry_message(entry_id: str, harness: Optional[str]) -> str:
    """The one wording for "this entry cannot serve as an HTTP endpoint".

    Both stores refuse a harness entry at their own boundary, and a reader who
    hits the refusal from either side must not have to recognize two sentences
    as the same fact. Defined here because ``models`` imports this module and
    not the reverse.
    """
    return (
        f"endpoint '{entry_id}' is a harness entry (harness: {harness or '<unknown>'}) "
        "and has no transport base_url; it cannot be used as an "
        "OpenAI-compatible endpoint"
    )


def _require_str(
    value: object,
    *,
    source: str,
    entry_id: str,
    key: str,
    error: type = EndpointRegistryError,
) -> str:
    """Require ``value`` to be a non-empty string, or raise ``error``.

    ``source`` is the caller-specific prefix naming what's being validated
    (e.g. ``f"model-endpoints registry '{path}'"`` or
    ``f"endpoint '{ep_name}' is a {kind} entry"``) -- shared here so the
    string-validation LOGIC has one home while each caller keeps its own
    wording and exception class. Used by both the model-endpoints registry
    loader and ``models._config_required_str``.
    """
    if not isinstance(value, str) or not value.strip():
        raise error(f"{source} has no '{key}' (a non-empty string is required)")
    return value.strip()


def _optional_int(value: object, *, path: Path, entry_id: str, key: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise EndpointRegistryError(
            f"model-endpoints registry '{path}': entry '{entry_id}' has a "
            f"non-integer '{key}' ({value!r})"
        )
    try:
        return int(value)
    except ValueError as exc:
        raise EndpointRegistryError(
            f"model-endpoints registry '{path}': entry '{entry_id}' has a "
            f"non-integer '{key}' ({value!r})"
        ) from exc


def _optional_str(
    value: object,
    *,
    source: str,
    entry_id: str,
    key: str,
    error: type = EndpointRegistryError,
) -> Optional[str]:
    """Allow ``None``, else require a non-empty string, or raise ``error``.

    See :func:`_require_str` for the ``source`` / ``error`` sharing rationale.
    """
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise error(f"{source} has a non-string '{key}' ({value!r})")
    return value.strip()


def _conserve_spec(
    raw: Mapping[str, object], *, source: str, entry_id: str
) -> Optional[ConserveSpec]:
    """Parse ``conserve_usage``, reporting a bad one as invalid metadata.

    Raised loudly rather than noted-and-skipped: a declaration this reader
    cannot understand would otherwise leave the entry opted in and never
    conserving, which looks identical to a working opt-in. Re-raised as
    :class:`EndpointMetadataError` so a caller already handling registry
    errors does not meet a bare ``ValueError`` from a helper module. Shared by
    the model-endpoints registry loader and ``models._config_conserve``.
    """
    try:
        return parse_conserve_usage(
            raw.get("conserve_usage", _CONSERVE_USAGE_OMITTED),
            source=source, entry_id=entry_id
        )
    except ConserveConfigError as exc:
        raise EndpointMetadataError(str(exc)) from exc


def _conserve_fields(
    raw: Mapping[str, object], *, source: str, entry_id: str
) -> tuple[Optional[ConserveSpec], bool]:
    """Return the explicit conserve spec and whether its key was omitted."""
    spec = _conserve_spec(raw, source=source, entry_id=entry_id)
    if spec is not None and spec.implicit:
        return None, True
    return spec, False


def parse_classification_fields(
    raw: Mapping[str, object], *, source: str, entry_id: str
) -> "tuple[Optional[int], Optional[str]]":
    """Validate and return the optional frontier classification fields."""
    tier: Optional[int] = None
    if "tier" in raw:
        value = raw["tier"]
        if isinstance(value, bool) or not isinstance(value, int) or value not in range(1, 5):
            raise EndpointMetadataError(
                f"{source}: entry '{entry_id}' has invalid 'tier' ({value!r}); "
                "expected an integer from 1 to 4"
            )
        tier = value

    family: Optional[str] = None
    if "family" in raw:
        value = raw["family"]
        if not isinstance(value, str) or not value.strip():
            raise EndpointMetadataError(
                f"{source}: entry '{entry_id}' has invalid 'family' ({value!r}); "
                "expected a non-empty string"
            )
        family = value.strip()
    return tier, family


def parse_routing(
    raw: Mapping[str, object], *, source: str, entry_id: str, notes: list[str]
) -> Optional[RoutingConfig]:
    """Parse optional front-door metadata, noting defects without skipping entry."""
    value = raw.get("routing")
    if value is None:
        return None
    if not isinstance(value, dict):
        notes.append(f"{source}: entry '{entry_id}' has invalid 'routing'; ignored")
        return None
    known = {"group", "order", "max_parallel", "effort_style", "size_only"}
    for key in value:
        if key not in known:
            notes.append(f"{source}: entry '{entry_id}' routing key '{key}' ignored")
    group = value.get("group")
    if not isinstance(group, str) or not group.strip():
        notes.append(f"{source}: entry '{entry_id}' routing has invalid 'group'; ignored")
        return None
    order = value.get("order", 1)
    if isinstance(order, bool) or not isinstance(order, int) or order < 1:
        notes.append(f"{source}: entry '{entry_id}' routing has invalid 'order'; defaulted to 1")
        order = 1
    max_parallel = value.get("max_parallel")
    if max_parallel is not None and (
        isinstance(max_parallel, bool) or not isinstance(max_parallel, int) or max_parallel < 1
    ):
        notes.append(
            f"{source}: entry '{entry_id}' routing has invalid 'max_parallel'; treated as uncapped"
        )
        max_parallel = None
    size_only = value.get("size_only", False)
    if not isinstance(size_only, bool):
        notes.append(
            f"{source}: entry '{entry_id}' routing has invalid 'size_only' ({size_only!r}); "
            "expected true or false; treated as false"
        )
        size_only = False
    declared = "effort_style" in value
    effort_style: Optional[str] = value.get("effort_style", TOP_LEVEL)
    if effort_style not in EFFORT_STYLES:
        notes.append(
            f"{source}: entry '{entry_id}' routing has invalid 'effort_style' "
            f"({effort_style!r}); expected one of {', '.join(EFFORT_STYLES)}; "
            "no effort is sent through this deployment"
        )
        effort_style = None
    return RoutingConfig(
        group=group.strip(),
        order=order,
        max_parallel=max_parallel,
        effort_style=effort_style,
        effort_style_declared=declared,
        size_only=size_only,
    )


def parse_frontdoor_group(
    raw: Mapping[str, object], *, frontdoor: bool, source: str, entry_id: str, notes: list[str]
) -> Optional[str]:
    """Parse the optional ``frontdoor_group`` of a front-door entry.

    The key names the routing group the entry's ``model`` (the name sent to the
    front door) stands for. An invalid value, or the key on an entry that is not
    a front door, is noted and ignored; the entry is retained.
    """
    if "frontdoor_group" not in raw:
        return None
    value = raw["frontdoor_group"]
    if not frontdoor:
        notes.append(
            f"{source}: entry '{entry_id}' frontdoor_group ignored; only a "
            "'frontdoor: true' entry maps a name to a group"
        )
        return None
    if not isinstance(value, str) or not value.strip():
        notes.append(
            f"{source}: entry '{entry_id}' has invalid 'frontdoor_group' ({value!r}); "
            "expected a non-empty string; ignored"
        )
        return None
    return value.strip()


def parse_effort_style(
    raw: Mapping[str, object], *, source: str, entry_id: str, notes: list[str]
) -> "tuple[Optional[str], bool]":
    """Parse the entry-level ``effort_style``; return ``(style, declared)``.

    Omitted is ``(None, False)``. An invalid value is noted and returned as
    ``(None, True)`` -- declared, and deliberately resolving to no style.
    """
    if "effort_style" not in raw:
        return None, False
    value = raw["effort_style"]
    if value not in EFFORT_STYLES:
        notes.append(
            f"{source}: entry '{entry_id}' has invalid 'effort_style' ({value!r}); "
            f"expected one of {', '.join(EFFORT_STYLES)}; no effort is sent to it"
        )
        return None, True
    return str(value), True


def effort_delivery(
    *,
    effort_style: Optional[str],
    effort_style_declared: bool,
    frontdoor: bool,
    routing: Optional[RoutingConfig],
) -> EffortDelivery:
    """The effort style a DIRECT call uses, from an entry's raw fields.

    Order: entry ``effort_style`` (a declared-invalid one resolves to None and
    stops here) > ``frontdoor: true`` as top-level > a DECLARED
    ``routing.effort_style`` > none. An omitted routing style is the front
    door's default, not a statement about the server, so it is not used here.
    """
    if effort_style_declared or effort_style is not None:
        return EffortDelivery(effort_style, SOURCE_ENDPOINT)
    if frontdoor:
        return EffortDelivery(TOP_LEVEL, SOURCE_FRONTDOOR)
    if routing is not None and routing.effort_style_declared:
        return EffortDelivery(routing.effort_style, SOURCE_ROUTING)
    return EffortDelivery(None, SOURCE_NONE)


def resolve_effort_style(entry: EndpointEntry) -> EffortDelivery:
    """How a direct call to ``entry`` delivers an effort. See :func:`effort_delivery`.

    A harness entry has no wire of its own here and resolves to none.
    """
    if entry.kind != TRANSPORT_KIND:
        return EffortDelivery(None, SOURCE_NONE)
    return effort_delivery(
        effort_style=entry.effort_style,
        effort_style_declared=entry.effort_style_declared,
        frontdoor=entry.frontdoor,
        routing=entry.routing,
    )


def deployment_effort_style(entry: EndpointEntry) -> Optional[str]:
    """The style the FRONT DOOR uses when forwarding to ``entry`` as a deployment.

    The entry's own ``effort_style`` when declared (None if invalid), else
    ``routing.effort_style`` -- ``top-level`` when routing omits it, None when
    routing declares an invalid one -- else None.
    """
    if entry.effort_style_declared or entry.effort_style is not None:
        return entry.effort_style
    if entry.routing is not None:
        return entry.routing.effort_style
    return None


def effort_notes(entry: EndpointEntry, *, source: str) -> list[str]:
    """Validate strict effort declarations and return remaining registry notes."""
    notes: list[str] = []
    if entry.kind != TRANSPORT_KIND:
        return notes
    if entry.reasoning_effort is not None and not resolve_effort_style(entry).deliverable:
        raise EndpointRegistryError(
            f"{source}: entry '{entry.id}' declares reasoning_effort "
            f"'{entry.reasoning_effort}' but resolves no deliverable effort style; "
            "declare an effort_style (top-level | ninfer | chat_template_kwargs | reasoning-object), "
            "or remove reasoning_effort (or set effort_style: unsupported and "
            "remove reasoning_effort)"
        )
    routing = entry.routing
    if (
        entry.effort_style is not None
        and routing is not None
        and routing.effort_style_declared
        and routing.effort_style is not None
        and routing.effort_style != entry.effort_style
    ):
        notes.append(
            f"{source}: entry '{entry.id}' effort_style '{entry.effort_style}' "
            f"overrides its routing effort_style '{routing.effort_style}'"
        )
    return notes


#: Accepted ``billing.mode`` values. ``unmetered`` is an explicit marginal USD
#: zero; ``provider-reported`` declares that the endpoint's native
#: ``usage.cost`` carries USD semantics. Omission declares neither.
BILLING_MODES = ("unmetered", "provider-reported")

#: Accepted ``billing.owner`` values. ``self`` is the user's statement that the
#: endpoint runs on hardware they own. ``billing.mode`` cannot say this: it
#: declares marginal cost, and an unmetered remote endpoint (a provider free
#: tier) has none either. A URL, LAN address or model name proves nothing.
BILLING_OWNERS = ("self",)


def parse_frontdoor(
    raw: Mapping[str, object], *, source: str, entry_id: str, notes: list[str]
) -> bool:
    """Parse the strict-boolean ``frontdoor`` marker.

    Omitted is False. An invalid value is noted and treated as False; the entry
    is retained so a typo cannot make a registry (or its default) unusable. The
    marker is never inferred from routing, ids, hosts, or ports.
    """
    if "frontdoor" not in raw:
        return False
    value = raw["frontdoor"]
    if isinstance(value, bool):
        return value
    notes.append(
        f"{source}: entry '{entry_id}' has invalid 'frontdoor' ({value!r}); "
        "expected true or false; treated as false"
    )
    return False


def parse_billing_mode(
    raw: Mapping[str, object], *, source: str, entry_id: str, notes: list[str]
) -> Optional[str]:
    """Parse optional ``billing.mode``; invalid metadata is noted and ignored."""
    if "billing" not in raw or raw["billing"] is None:
        return None
    value = raw["billing"]
    if not isinstance(value, dict):
        notes.append(f"{source}: entry '{entry_id}' has invalid 'billing'; ignored")
        return None
    for key in value:
        if key not in ("mode", "owner"):
            notes.append(f"{source}: entry '{entry_id}' billing key '{key}' ignored")
    if "mode" not in value:
        notes.append(f"{source}: entry '{entry_id}' billing declares no 'mode'; ignored")
        return None
    mode = value["mode"]
    if not isinstance(mode, str) or mode not in BILLING_MODES:
        notes.append(
            f"{source}: entry '{entry_id}' billing has invalid 'mode' ({mode!r}); ignored"
        )
        return None
    return mode


def parse_billing_owner(
    raw: Mapping[str, object], *, source: str, entry_id: str, notes: list[str]
) -> Optional[str]:
    """Parse optional ``billing.owner``; invalid metadata is noted and ignored.

    Ignoring is the safe direction: an entry without a valid ownership mark is
    classified ``metered`` (billing unverified), never ``local``. Malformed
    ``billing`` and unknown keys are reported by :func:`parse_billing_mode`.
    """
    billing = raw.get("billing")
    if not isinstance(billing, dict) or "owner" not in billing:
        return None
    owner = billing["owner"]
    if not isinstance(owner, str) or owner not in BILLING_OWNERS:
        notes.append(
            f"{source}: entry '{entry_id}' billing has invalid 'owner' ({owner!r}); "
            f"expected one of {', '.join(BILLING_OWNERS)}; ignored"
        )
        return None
    return owner


def parse_harness_model(
    raw: Mapping[str, object],
    *,
    source: str,
    entry_id: str,
    harness: str,
    error: type = EndpointRegistryError,
) -> "tuple[Optional[str], Optional[str]]":
    """A harness entry's ``(model, model_family)``: exactly one is set.

    ``model`` is an exact model id or CLI alias. ``model_family`` names a Codex
    model family (``[a-z][a-z0-9]*``) and only a ``codex`` harness entry may
    declare it. Declaring both, or neither, raises ``error``.
    """
    from .model_family import FAMILY_HARNESS, is_family_name  # noqa: PLC0415

    has_model = raw.get("model") is not None
    has_family = raw.get("model_family") is not None
    if has_model and has_family:
        raise error(
            f"{source}: entry '{entry_id}' declares both 'model' and 'model_family'; "
            "declare one (an exact id, or the family whose newest model is used)"
        )
    if not has_family:
        return _require_str(raw.get("model"), source=source, entry_id=entry_id, key="model", error=error), None
    family = raw.get("model_family")
    if not is_family_name(family):
        raise error(
            f"{source}: entry '{entry_id}' has an invalid 'model_family' ({family!r}); "
            "a family is lower-case letters and digits, such as 'sol'"
        )
    if harness != FAMILY_HARNESS:
        raise error(
            f"{source}: entry '{entry_id}' declares 'model_family', which only a "
            f"'{FAMILY_HARNESS}' harness entry may declare (this entry's harness is "
            f"'{harness}'); name its model with 'model'"
        )
    return None, family


def parse_harness_endpoint(
    raw: Mapping[str, object],
    *,
    source: str,
    entry_id: str,
    harness: str,
    notes: list[str],
) -> Optional[str]:
    """Parse a harness entry's optional ``endpoint`` (a transport entry id).

    A present but non-string or empty value is invalid metadata and raises
    :class:`EndpointMetadataError`, like ``tier`` and ``family``: ignoring it
    would silently downgrade the entry's cost class. Whether the id names a
    transport entry is decided at classification time, against the merged
    entries. ``claude`` and ``codex`` harnesses are classified by their
    authentication, so a declared ``endpoint`` is noted and ignored there.
    """
    if "endpoint" not in raw:
        return None
    value = raw["endpoint"]
    if not isinstance(value, str) or not value.strip():
        raise EndpointMetadataError(
            f"{source}: entry '{entry_id}' has invalid 'endpoint' ({value!r}); "
            "expected the id of a transport entry"
        )
    if harness.lower() in AUTH_CLASSIFIED_HARNESSES:
        notes.append(
            f"{source}: entry '{entry_id}' endpoint '{value.strip()}' ignored; the cost "
            f"class of a {harness.lower()} harness follows its authentication"
        )
        return None
    return value.strip()


def _resolve_registry_path(env: Mapping[str, str]) -> "tuple[Path, bool]":
    """Return (path, explicit) -- ``explicit`` when the override chose it."""
    override = (env.get(REGISTRY_ENV) or "").strip()
    if override:
        return Path(os.path.expanduser(override)), True
    return _convention_registry_path(env), False


def load_endpoint_registry(
    environ: Optional[Mapping[str, str]] = None,
) -> EndpointRegistry:
    """Read the model-endpoints registry. See the module docstring for the
    path resolution and the absence semantics.

    Raises:
        EndpointRegistryError: a dangling override path, an unparseable file,
            or a file whose top-level schema/default is invalid. Individual
            entry defects are recorded in ``EndpointRegistry.notes``, except a
            declared effort with no deliverable style, which is an error.
    """
    env = os.environ if environ is None else environ
    path, explicit = _resolve_registry_path(env)

    if not path.is_file():
        if explicit:
            raise EndpointRegistryError(
                f"{REGISTRY_ENV} names '{path}', which is not a readable file"
            )
        return EndpointRegistry()

    try:
        import yaml  # noqa: PLC0415 -- optional at import time, required here
    except ImportError as exc:  # pragma: no cover - pyyaml is a declared dep
        raise EndpointRegistryError(
            f"cannot read model-endpoints registry '{path}': PyYAML is not "
            "installed in this interpreter"
        ) from exc

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 -- any read/parse defect is one error
        raise EndpointRegistryError(
            f"cannot read model-endpoints registry '{path}': {exc}"
        ) from exc

    if not isinstance(data, dict):
        raise EndpointRegistryError(
            f"model-endpoints registry '{path}' is not a YAML mapping"
        )

    raw_models = data.get("models")
    if not isinstance(raw_models, dict):
        raise EndpointRegistryError(
            f"model-endpoints registry '{path}' has no 'models' map"
        )

    entries: Dict[str, EndpointEntry] = {}
    notes: list[str] = []
    for entry_id, raw in raw_models.items():
        key = str(entry_id)
        if not isinstance(raw, dict):
            notes.append(
                f"model-endpoints registry '{path}': entry '{key}' skipped; "
                "it is not a mapping"
            )
            continue
        has_base_url = "base_url" in raw
        has_harness = "harness" in raw
        if has_base_url and has_harness:
            notes.append(
                f"model-endpoints registry '{path}': entry '{key}' skipped; "
                "both 'base_url' and 'harness' are present (contradictory kinds)"
            )
            continue
        if not has_base_url and not has_harness:
            notes.append(
                f"model-endpoints registry '{path}': entry '{key}' skipped; "
                "unknown kind (neither 'base_url' nor 'harness' is present)"
            )
            continue

        entry_source = f"model-endpoints registry '{path}': entry '{key}'"

        if has_harness:
            try:
                tier, family = parse_classification_fields(
                    raw, source=f"model-endpoints registry '{path}'", entry_id=key
                )
                conserve_spec, conserve_omitted = _conserve_fields(
                    raw, source=f"model-endpoints registry '{path}'", entry_id=key
                )
                harness_name = _require_str(
                    raw.get("harness"), source=entry_source, entry_id=key, key="harness"
                )
                output = raw.get("output", "text")
                if output not in ("text", "image"):
                    raise EndpointRegistryError(f"{entry_source} has invalid 'output' ({output!r}); expected text or image")
                if output == "image" and harness_name.lower() != "codex":
                    raise EndpointRegistryError(
                        f"{entry_source} declares 'output: image' for harness {harness_name!r}; only codex makes pictures")
                model, model_family = parse_harness_model(
                    raw, source=f"model-endpoints registry '{path}'", entry_id=key,
                    harness=harness_name,
                )
                entries[key] = EndpointEntry(
                    id=key,
                    base_url=None,
                    model=model,
                    model_family=model_family,
                    name=_optional_str(
                        raw.get("name"), source=entry_source, entry_id=key, key="name"
                    ),
                    kind=HARNESS_KIND,
                    harness=_require_str(
                        raw.get("harness"), source=entry_source, entry_id=key, key="harness"
                    ),
                    effort=_optional_str(
                        raw.get("effort"), source=entry_source, entry_id=key, key="effort"
                    ),
                    tier=tier,
                    family=family,
                    conserve_usage=conserve_spec,
                    conserve_usage_omitted=conserve_omitted,
                    endpoint=parse_harness_endpoint(
                        raw,
                        source=f"model-endpoints registry '{path}'",
                        entry_id=key,
                        harness=str(raw.get("harness")),
                        notes=notes,
                    ),
                    output=output,
                )
            except EndpointMetadataError:
                raise
            except EndpointRegistryError as exc:
                notes.append(f"{exc}; entry skipped")
            continue

        try:
            tier, family = parse_classification_fields(
                raw, source=f"model-endpoints registry '{path}'", entry_id=key
            )
            effort_style, effort_style_declared = parse_effort_style(
                raw, source=f"model-endpoints registry '{path}'", entry_id=key, notes=notes
            )
            output = raw.get("output", "text")
            if output not in ("text", "image"):
                notes.append(f"{entry_source} has invalid 'output' ({output!r}); expected text or image; entry skipped")
                continue
            seed_style = raw.get("seed_style", "top-level")
            if seed_style not in ("top-level", "sd_cpp"):
                notes.append(f"{entry_source} has invalid 'seed_style' ({seed_style!r}); expected top-level or sd_cpp; entry skipped")
                continue
            frontdoor = parse_frontdoor(
                raw, source=f"model-endpoints registry '{path}'", entry_id=key, notes=notes
            )
            routing = parse_routing(
                raw, source=f"model-endpoints registry '{path}'", entry_id=key, notes=notes
            )
            if output == "image" and routing is not None:
                notes.append(
                    f"{entry_source} declares 'routing' for image output; image endpoints cannot be routed; entry skipped"
                )
                continue
            conserve_spec, conserve_omitted = _conserve_fields(
                raw, source=f"model-endpoints registry '{path}'", entry_id=key
            )
            entries[key] = EndpointEntry(
                id=key,
                base_url=_require_str(
                    raw.get("base_url"), source=entry_source, entry_id=key, key="base_url"
                ),
                model=_require_str(
                    raw.get("model"), source=entry_source, entry_id=key, key="model"
                ),
                name=_optional_str(
                    raw.get("name"), source=entry_source, entry_id=key, key="name"
                ),
                context_window=_optional_int(
                    raw.get("context_window"), path=path, entry_id=key, key="context_window"
                ),
                reasoning_effort=_optional_str(
                    raw.get("reasoning_effort"),
                    source=entry_source,
                    entry_id=key,
                    key="reasoning_effort",
                ),
                key_env=_optional_str(
                    raw.get("key_env"), source=entry_source, entry_id=key, key="key_env"
                ),
                key_file=_optional_str(
                    raw.get("key_file"), source=entry_source, entry_id=key, key="key_file"
                ),
                kind=TRANSPORT_KIND,
                tier=tier,
                family=family,
                conserve_usage=conserve_spec,
                conserve_usage_omitted=conserve_omitted,
                routing=routing,
                frontdoor=frontdoor,
                frontdoor_group=parse_frontdoor_group(
                    raw,
                    frontdoor=frontdoor,
                    source=f"model-endpoints registry '{path}'",
                    entry_id=key,
                    notes=notes,
                ),
                output=str(output),
                seed_style=str(seed_style),
                billing_mode=parse_billing_mode(
                    raw, source=f"model-endpoints registry '{path}'", entry_id=key, notes=notes
                ),
                effort_style=effort_style,
                effort_style_declared=effort_style_declared,
                billing_owner=parse_billing_owner(
                    raw, source=f"model-endpoints registry '{path}'", entry_id=key, notes=notes
                ),
            )
        except EndpointMetadataError:
            raise
        except EndpointRegistryError as exc:
            notes.append(f"{exc}; entry skipped")
            continue
        if "endpoint" in raw:
            notes.append(
                f"model-endpoints registry '{path}': entry '{key}' endpoint ignored; "
                "only a harness entry runs on an endpoint"
            )
        notes.extend(
            effort_notes(entries[key], source=f"model-endpoints registry '{path}'")
        )

    default_id = data.get("default")
    if default_id is not None:
        default_id = str(default_id)
        if default_id not in entries:
            # Two different failures reach here and they need different words.
            # The id may name no entry at all (a typo in `default:`), or it may
            # name an entry that IS in the file and was skipped by the loop
            # above. Saying "names no entry" for the second is false, and it
            # points the reader at the wrong line -- the notes list holds the
            # real defect but rides on a registry object this raise never
            # returns, so the diagnostic has to be carried into the message.
            skipped_note = next(
                (n for n in notes if f"entry '{default_id}'" in n or f"'{default_id}'" in n),
                None,
            )
            if default_id in {str(k) for k in raw_models}:
                detail = skipped_note or "the entry was skipped"
                raise EndpointRegistryError(
                    f"model-endpoints registry '{path}': default '{default_id}' "
                    f"names an entry that could not be loaded -- {detail}"
                )
            known = ", ".join(sorted(entries)) or "<none>"
            raise EndpointRegistryError(
                f"model-endpoints registry '{path}': default '{default_id}' "
                f"names no entry (known: {known})"
            )

    return EndpointRegistry(default_id=default_id, entries=entries, path=path, notes=notes)


def frontdoor_group_of(entry: object) -> Optional[str]:
    """The routing group a ``frontdoor: true`` entry stands for.

    The entry's ``frontdoor_group`` when declared, else its ``model`` (a plain
    group name). None for an entry that is not a front-door transport.
    """
    if not getattr(entry, "frontdoor", False) or getattr(entry, "kind", None) != TRANSPORT_KIND:
        return None
    declared = getattr(entry, "frontdoor_group", None)
    return declared if declared else getattr(entry, "model", None)


def tiers_for_size(tiers: Sequence[EndpointEntry], size: Optional[int]) -> list[EndpointEntry]:
    """The tiers of one group that may serve a request of ``size`` tokens.

    A tier whose ``context_window`` is below ``size`` is dropped (an unknown
    window, or no ``size``, never drops a tier). A ``routing.size_only`` tier is
    kept only when no ordinary tier remains, so a tier that costs a model swap is
    chosen because the request is big, never because the others are busy.
    Input order is preserved.
    """
    fitting = [
        tier for tier in tiers
        if size is None or tier.context_window is None or tier.context_window >= size
    ]
    ordinary = [tier for tier in fitting if tier.routing is None or not tier.routing.size_only]
    return ordinary or fitting


def frontdoor_group_members(entry: object, entries: Mapping[str, object]) -> list[str]:
    """The ids of the deployments a ``frontdoor: true`` entry routes to, in walk order.

    A front-door entry stands for a routing group (:func:`frontdoor_group_of`).
    Its members are the transport entries in ``entries`` whose ``routing.group``
    is that group, ordered by ``(routing.order, id)`` -- the order the front door
    walks them -- and limited to the tiers the front door would use for the
    entry's own ``context_window`` (:func:`tiers_for_size`). A front-door entry is
    never a member (no nested expansion), so an entry that is not a front door,
    or a group with no members, yields an empty list.

    A ``model`` that is a comma-separated preference list (``"a,b"``, which the
    front door serves from any listed name) has the members of each listed name
    in list order, each id once: a name another ``frontdoor: true`` entry
    declares as its ``model`` has that entry's members; any other name is a
    group with no size filter, as the front door reads it.
    """
    group = frontdoor_group_of(entry)
    if group is None:
        return []
    if "," in group:
        result: list[str] = []
        for ids in preference_list_members(entry, entries).values():
            result.extend(member for member in ids if member not in result)
        return result
    own_id = getattr(entry, "id", None)
    members = []
    for candidate in entries.values():
        routing = getattr(candidate, "routing", None)
        if (
            routing is None
            or routing.group != group
            or getattr(candidate, "kind", None) != TRANSPORT_KIND
            or getattr(candidate, "frontdoor", False)
            or candidate.id == own_id
        ):
            continue
        members.append(candidate)
    members.sort(key=lambda member: (member.routing.order, member.id))
    members = tiers_for_size(members, getattr(entry, "context_window", None))
    return [member.id for member in members]


def preference_list_members(entry: object, entries: Mapping[str, object]) -> dict[str, list[str]]:
    """Each listed name of a preference-list front-door entry, with its members.

    For a ``frontdoor: true`` entry whose ``model`` is a comma-separated list,
    maps each listed name, in list order, to the deployment ids that name
    reaches (:func:`frontdoor_group_members` states the rule): the members of
    another front-door entry that declares the name as its ``model``, else the
    members of the group of that name with no size filter. A name that reaches
    no deployment maps to an empty list. Any other entry yields an empty dict.
    """
    group = frontdoor_group_of(entry)
    if group is None or "," not in group:
        return {}
    result: dict[str, list[str]] = {}
    for name in (item.strip() for item in group.split(",")):
        doors = [
            other for other in entries.values()
            if getattr(other, "model", None) == name and frontdoor_group_of(other) is not None
        ]
        if doors:
            result[name] = frontdoor_group_members(doors[0], entries)
        else:
            result[name] = frontdoor_group_members(
                replace(entry, model=name, frontdoor_group=None, context_window=None), entries
            )
    return result


def resolve_registry_entry(
    name: Optional[str] = None,
    *,
    registry: Optional[EndpointRegistry] = None,
) -> EndpointEntry:
    """Return one entry. ``name`` None means the registry's ``default`` entry.

    Pass ``registry`` to resolve against an already-loaded registry (skips the
    file read).

    Raises:
        EndpointRegistryError: no default declared, or an unknown id.
    """
    reg = registry if registry is not None else load_endpoint_registry()
    if name is None:
        if not reg.default_id:
            known = ", ".join(sorted(reg.entries)) or "<none>"
            raise EndpointRegistryError(
                "the model-endpoints registry declares no 'default' entry "
                f"(known entries: {known})"
            )
        entry = reg.entries[reg.default_id]
        if entry.kind == HARNESS_KIND:
            raise EndpointRegistryError(harness_entry_message(entry.id, entry.harness))
        return entry
    entry = reg.entries.get(name)
    if entry is None:
        known = ", ".join(sorted(reg.entries)) or "<none>"
        raise EndpointRegistryError(
            f"unknown model-endpoint entry '{name}' (known: {known})"
        )
    return entry


__all__ = [
    "REGISTRY_ENV",
    "ConserveConfigError",
    "ConserveSpec",
    "harness_entry_message",
    "REGISTRY_RELATIVE_PATH",
    "TRANSPORT_KIND",
    "HARNESS_KIND",
    "default_registry_path",
    "legacy_registry_path",
    "EndpointEntry",
    "EndpointRegistry",
    "EndpointRegistryError",
    "EndpointMetadataError",
    "RoutingConfig",
    "parse_classification_fields",
    "parse_routing",
    "parse_frontdoor",
    "parse_billing_mode",
    "parse_billing_owner",
    "parse_harness_endpoint",
    "parse_harness_model",
    "AUTH_CLASSIFIED_HARNESSES",
    "BILLING_OWNERS",
    "parse_effort_style",
    "effort_delivery",
    "resolve_effort_style",
    "deployment_effort_style",
    "effort_notes",
    "BILLING_MODES",
    "load_endpoint_registry",
    "frontdoor_group_members",
    "frontdoor_group_of",
    "parse_frontdoor_group",
    "tiers_for_size",
    "resolve_registry_entry",
]
