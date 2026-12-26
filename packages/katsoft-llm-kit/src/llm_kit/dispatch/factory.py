"""Construct completion backends from the shared endpoint configuration.

The selection-style factory: an endpoint name (or the configured default) in,
a :class:`BackendSelection` out. The spec-style construction builder that
the pipeline wrappers use is :mod:`llm_kit.dispatch.pipeline_backends`.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from llm_kit.adapters.backends import ClaudeCliBackend, OpenAICompatBackend
from llm_kit.adapters.capabilities import CLAUDE_AGENT_CAPABILITIES, OPENAI_COMPAT_CAPABILITIES
from llm_kit.adapters.claude_session import ClaudeAgentSession
from llm_kit.adapters.codex_backend import CodexCliBackend
from llm_kit.adapters.endpoint_profile import endpoint_capabilities, profile_from_resolved
from llm_kit.adapters.opencode_backend import OpencodeCliBackend
from llm_kit.completion.capabilities import Capabilities
from llm_kit.completion.session_types import AgentSessionBackend
from llm_kit.completion.types import LLMBackend
from llm_kit.registry.model_endpoints import HARNESS_KIND, EndpointEntry
from llm_kit.registry.model_family import ResolvedModel
from llm_kit.registry.models import (
    EndpointResolveError,
    ModelResolveError,
    _config_entry_kind,
    _config_model_entry,
    default_endpoint_name,
    discover_model_entries,
    load_model_config,
    resolve_endpoint,
    resolve_model,
)


@dataclass(frozen=True)
class BackendSelection:
    """A configured backend plus the model and defaults it should receive.

    ``effort`` is the entry's DECLARED default (a harness ``effort`` or a
    transport ``reasoning_effort``); whether a transport delivers it is in
    ``capabilities``, which is the adapter record specialized to this endpoint
    (the family record for a harness, or for a transport that delivers no
    effort). None only for a selection built without the factory.

    ``resolved`` is the harness entry's resolution (concrete model, effort menu
    and, for codex, the catalogue snapshot the backend is bound to); None for a
    transport. Validation and dispatch read the menu from it, so a selection
    uses one catalogue from start to finish.
    """

    endpoint: str
    kind: str
    backend: LLMBackend
    model: str
    effort: Optional[str] = None
    capabilities: Optional[Capabilities] = None
    resolved: Optional[ResolvedModel] = None


def _harness_entry(
    name: str, *, config: dict, project_root: Optional[str]
) -> Optional[EndpointEntry]:
    """The entry ``name`` names: a config-declared harness entry parsed exactly as
    discovery parses it (so the two paths cannot disagree), None for a config
    entry that is not a harness, else the discovered entry."""
    raw = (config.get("endpoints") or {}).get(name)
    if isinstance(raw, dict):
        if _config_entry_kind(name, raw) != HARNESS_KIND:
            return None
        return _config_model_entry(name, raw)
    return discover_model_entries(config=config, project_root=project_root).get(name)


def harness_selection(
    name: str,
    entry: EndpointEntry,
    *,
    model: Optional[str],
    project_root: Optional[str],
    build: "Callable[[str, Optional[ResolvedModel]], LLMBackend]",
    cwd: Optional[str | Path] = None,
) -> BackendSelection:
    """The selection for harness ``entry``: its model resolved once, its backend bound to it.

    ``model`` is an explicit exact id that replaces the entry's own selector;
    ``cwd`` the directory the selection's calls run in, where a Codex catalogue
    is read (default: the current directory).
    ``build(harness, resolved)`` constructs the backend (a codex backend is bound
    to ``resolved.snapshot``). Shared by :func:`create_backend` and
    :class:`~llm_kit.dispatch.endpoint_resolver.EndpointResolver`. Raises
    ``EndpointResolveError`` for an unsupported harness or an image entry and
    ``ModelResolutionError`` when the model cannot be resolved here.
    """
    from llm_kit.dispatch.model_resolution import resolve_model as resolve_harness_model  # noqa: PLC0415

    if entry.output == "image":
        raise EndpointResolveError(f"endpoint '{name}' is configured for image output; use `llm-kit image generate`")
    harness = (entry.harness or "").lower()
    if harness not in ("claude", "codex", "opencode"):
        raise EndpointResolveError(
            f"endpoint '{name}' uses unsupported harness '{entry.harness}'"
        )
    resolved = resolve_harness_model(
        entry, model=model, project_root=project_root, cwd=Path(cwd) if cwd is not None else None
    )
    backend = build(harness, resolved)
    return BackendSelection(
        endpoint=name,
        kind=HARNESS_KIND,
        backend=backend,
        model=resolved.model,
        effort=entry.effort,
        capabilities=getattr(backend, "capabilities", None),
        resolved=resolved,
    )


def _default_harness_backend(harness: str, resolved: Optional[ResolvedModel]) -> LLMBackend:
    if harness == "claude":
        return ClaudeCliBackend()
    if harness == "codex":
        return CodexCliBackend(catalog=resolved.snapshot if resolved is not None else None)
    return OpencodeCliBackend()


def create_backend(
    endpoint: Optional[str] = None,
    *,
    model: Optional[str] = None,
    cheap: bool = False,
    project_root: Optional[str | Path] = None,
    connection: Optional[Mapping[str, Any]] = None,
    cwd: Optional[str | Path] = None,
) -> BackendSelection:
    """Create the backend selected by a configured transport or harness entry.

    ``resolve_endpoint`` deliberately rejects harnesses because it is the HTTP
    resolver.  This factory classifies discovery entries before crossing that
    boundary, preserving that invariant while providing one host-neutral
    dispatch API.

    ``connection`` (a :func:`llm_kit.registry.models.connection_endpoint`
    result, such as a connection a project model file declares for an endpoint
    this machine does not know) selects an OpenAI-compatible transport on that
    connection instead of looking ``endpoint`` up: ``model`` is required and is
    sent as given. Raises ``EndpointResolveError`` when ``model`` is missing.

    ``cwd`` is the directory the selection's calls will run in: a Codex entry's
    model is resolved against the catalogue read there (default: the current
    directory), and its backend refuses a call in another directory.
    """
    root = str(project_root) if project_root is not None else None
    if connection is not None:
        if not model:
            raise EndpointResolveError(f"endpoint '{endpoint}' is a connection: name the model to call")
        backend = OpenAICompatBackend(endpoint=endpoint, project_root=Path(root) if root else None,
                                      connection=dict(connection))
        return BackendSelection(
            endpoint=endpoint or connection["name"],
            kind="transport",
            backend=backend,
            model=model,
            effort=None,
            capabilities=endpoint_capabilities(OPENAI_COMPAT_CAPABILITIES, backend.endpoint_profile()),
        )
    config = load_model_config(project_root=root)
    name = endpoint or default_endpoint_name(config)
    entry = _harness_entry(name, config=config, project_root=root)
    if entry is not None and getattr(entry, "output", "text") == "image":
        raise EndpointResolveError(f"endpoint '{name}' is configured for image output; use `llm-kit image generate`")
    if entry is not None and entry.kind == HARNESS_KIND:
        return harness_selection(
            name, entry, model=model, project_root=root, build=_default_harness_backend, cwd=cwd
        )

    resolved = resolve_endpoint(name, config=config, project_root=root)
    selected_model = resolve_model(
        model, cheap=cheap, config=config, endpoint=name, project_root=root
    )
    return BackendSelection(
        endpoint=name,
        kind="transport",
        backend=OpenAICompatBackend(endpoint=name, project_root=Path(root) if root else None),
        model=selected_model,
        effort=(resolved.get("request_defaults") or {}).get("reasoning_effort"),
        capabilities=endpoint_capabilities(
            OPENAI_COMPAT_CAPABILITIES, profile_from_resolved(resolved, endpoint=name)
        ),
    )


def create_transport_backend(
    endpoint: Optional[str] = None,
    *,
    model: Optional[str] = None,
    cheap: bool = False,
    project_root: Optional[str | Path] = None,
) -> BackendSelection:
    """``create_backend`` for a caller that dispatches TRANSPORT entries only.

    A harness entry is refused with ``EndpointResolveError``, which
    ``declaration.describe`` reads as "unroutable here" and skips silently. A
    model alias that does not resolve is reported the same way, so a bad
    per-entry override lands in the floor's itemised list instead of escaping
    as a crash. ``model`` and ``cheap`` are the per-entry override: they pick
    within the entry's own model map and selectors.
    """
    root = str(project_root) if project_root is not None else None
    config = load_model_config(project_root=root)
    name = endpoint or default_endpoint_name(config)
    entry = _harness_entry(name, config=config, project_root=root)
    if entry is not None and getattr(entry, "output", "text") == "image":
        raise EndpointResolveError(f"endpoint '{name}' is configured for image output; use `llm-kit image generate`")
    if entry is not None and entry.kind == HARNESS_KIND:
        raise EndpointResolveError(
            f"entry '{name}' is a {entry.harness} harness entry; this caller "
            "dispatches transport entries only"
        )
    try:
        return create_backend(name, model=model, cheap=cheap, project_root=project_root)
    except ModelResolveError as exc:
        raise EndpointResolveError(str(exc)) from exc


class AgentSessionUnsupportedError(ValueError):
    """A selected backend cannot run as an agent session.

    Raised by :func:`create_agent_session` for a selection whose backend is not
    the Claude CLI completion backend, or is that backend in text-only mode
    (an agent session always has tools).
    """


def agent_session_capabilities() -> Capabilities:
    """The advertisement an agent-session job is selected and armed against.

    The record of :class:`~llm_kit.adapters.claude_session.ClaudeAgentSession`
    (adapter ``claude-cli``): no ``no-session-persistence``, no text-only mode,
    ``permission-bypass`` fixed. ``llm_kit.jobs`` reaches the adapter tables
    only through ``dispatch``, so it asks here.
    """
    return CLAUDE_AGENT_CAPABILITIES


def create_agent_session(selection: BackendSelection) -> AgentSessionBackend:
    """The agent-session backend for a selected Claude CLI entry.

    ``selection.backend`` must be a :class:`ClaudeCliBackend` that is not in
    text-only mode; its ``executable`` carries over, so a test or caller that
    names a Claude build for the completion backend gets the same build for the
    session. Returns a :class:`~llm_kit.adapters.claude_session
    .ClaudeAgentSession`. Raises :class:`AgentSessionUnsupportedError`
    otherwise; nothing is started.
    """
    backend = selection.backend
    if not isinstance(backend, ClaudeCliBackend):
        raise AgentSessionUnsupportedError(
            f"entry {selection.endpoint!r} ({getattr(backend, 'name', type(backend).__name__)}) "
            "is not the Claude CLI; only a Claude harness entry can run an agent session"
        )
    if backend.text_only:
        raise AgentSessionUnsupportedError(
            f"entry {selection.endpoint!r} was armed text-only; an agent session cannot run without tools"
        )
    return ClaudeAgentSession(executable=backend.executable)


__all__ = [
    "AgentSessionUnsupportedError",
    "BackendSelection",
    "agent_session_capabilities",
    "create_agent_session",
    "create_backend",
    "create_transport_backend",
    "harness_selection",
]
