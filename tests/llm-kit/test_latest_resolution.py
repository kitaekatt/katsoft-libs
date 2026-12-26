"""Shipped Codex defaults run the newest listed member of their family.

User rulings: defaults always use the latest model, never a pinned version, and
"latest" never moves an entry from one model line to another. A shipped Codex
entry names a ``model_family`` (``sol``); each selection for dispatch reads ONE
Codex catalogue snapshot, resolves the family to its newest listed member, and
binds the backend to that snapshot, so the model and the effort menu it is
checked against come from the same catalogue. Listing and session ``describe``
read no catalogue.

Run: ``uv run --extra dev pytest tests/llm-kit/test_latest_resolution.py``.
"""

from __future__ import annotations

import copy
import dataclasses
from pathlib import Path

import pytest

import codex_catalog_fixture as fx
from llm_kit.dispatch import declaration
from llm_kit.dispatch.endpoint_resolver import EndpointResolver
from llm_kit.dispatch.factory import create_backend
from llm_kit.dispatch.model_resolution import resolve_entry
from llm_kit.dispatch.pipeline_backends import ConfiguredBackendFactory
from llm_kit.completion.types import BackendOptions
from llm_kit.pipeline.runtime import backends as pipeline_backends
from llm_kit.registry import models
from llm_kit.registry.model_endpoints import HARNESS_KIND, EndpointEntry
from llm_kit.registry.model_family import ModelResolutionError
from test_config_layer_connections import world  # noqa: F401 -- fixture


class _Runner:
    """A stub `codex exec` runner: records each argv and writes the `-o` answer."""

    def __init__(self) -> None:
        self.calls: list = []

    def __call__(self, argv, request, cwd, **kwargs):
        self.calls.append([str(a) for a in argv])
        Path(argv[argv.index("-o") + 1]).write_text("answer", encoding="utf-8")
        return "", "", 0


def _model_of(argv: list) -> str:
    return argv[argv.index("-m") + 1]


# --- a family default follows the catalogue ---------------------------------------------


def test_a_family_default_runs_the_newest_listed_member(monkeypatch):
    reads = fx.stub_catalog(monkeypatch)
    selection = create_backend("sol")
    assert selection.model == "gpt-6.2-sol"  # not the hidden gpt-5.6-sol, not gpt-6.1-sol
    assert selection.resolved.model_family == "sol"
    assert selection.backend.catalog is selection.resolved.snapshot
    assert len(reads) == 1


def test_a_new_release_changes_the_model_and_not_the_shipped_config(monkeypatch):
    shipped = copy.deepcopy(models.DEFAULT_MODEL_CONFIG)
    fx.stub_catalog(monkeypatch)
    assert create_backend("sol").model == "gpt-6.2-sol"
    fx.stub_catalog(monkeypatch, "gpt-6.4-sol")
    assert create_backend("sol").model == "gpt-6.4-sol"
    assert create_backend("luna").model == "gpt-6-luna"  # latest never crosses families
    assert models.DEFAULT_MODEL_CONFIG == shipped


def test_one_selection_reads_one_catalogue_and_dispatches_on_it(monkeypatch, tmp_path):
    reads = fx.stub_catalog(monkeypatch)
    selection = create_backend("sol", cwd=tmp_path)
    runner = _Runner()
    backend = dataclasses.replace(selection.backend, runner=runner, argv_prefix=("codex",))
    backend.complete("s", "u", model=selection.model, options=BackendOptions(effort="ultra", cwd=tmp_path))
    assert _model_of(runner.calls[0]) == "gpt-6.2-sol"
    assert "model_reasoning_effort=ultra" in runner.calls[0]
    assert len(reads) == 1  # the bound snapshot served the dispatch


def test_create_backend_and_the_endpoint_resolver_agree(monkeypatch):
    fx.stub_catalog(monkeypatch)
    direct = create_backend("astra")
    resolved = EndpointResolver(ConfiguredBackendFactory())("astra")
    assert (resolved.model, resolved.effort, resolved.resolved.efforts) == (
        direct.model, direct.effort, direct.resolved.efforts
    )
    assert resolved.backend.catalog is resolved.resolved.snapshot


def test_an_unreadable_catalogue_fails_the_selection_loudly(monkeypatch):
    from llm_kit.adapters import codex_catalog

    def unreadable(cwd, **kwargs):
        raise ModelResolutionError("catalog-unverified", "the Codex CLI printed its bundled catalogue")

    monkeypatch.setattr(codex_catalog, "read_codex_catalog", unreadable)
    with pytest.raises(ModelResolutionError) as caught:
        create_backend("sol")
    assert caught.value.reason == "catalog-unverified"


# --- layers: a selector replaces the other ----------------------------------------------


def test_a_user_layer_pin_replaces_the_shipped_family(world, monkeypatch):  # noqa: F811
    fx.stub_catalog(monkeypatch)
    world.user({"endpoints": {"sol": {"model": "gpt-6.1-sol"}}})
    endpoint = models.load_model_config(project_root=str(world.project))["endpoints"]["sol"]
    assert endpoint["model"] == "gpt-6.1-sol" and "model_family" not in endpoint
    assert create_backend("sol", project_root=str(world.project)).model == "gpt-6.1-sol"
    # a higher layer that names the family again replaces the pin
    world.project_canonical({"endpoints": {"sol": {"model_family": "sol"}}})
    endpoint = models.load_model_config(project_root=str(world.project))["endpoints"]["sol"]
    assert endpoint["model_family"] == "sol" and "model" not in endpoint
    assert create_backend("sol", project_root=str(world.project)).model == "gpt-6.2-sol"


# --- effort: newest model first, then its menu --------------------------------------------


def _luna(effort):
    return EndpointEntry(id="l", base_url=None, model=None, kind=HARNESS_KIND, harness="codex",
                         model_family="luna", effort=effort)


def test_an_effort_override_replaces_a_default_the_model_does_not_list():
    reader = lambda cwd, env=None: fx.snapshot()  # noqa: E731
    with pytest.raises(ModelResolutionError) as caught:
        resolve_entry(_luna("ultra"), reader=reader)
    assert caught.value.reason == "effort-unsupported" and "gpt-6-luna" in str(caught.value)
    resolved = resolve_entry(_luna("ultra"), effort="max", reader=reader)
    assert (resolved.model, resolved.effort) == ("gpt-6-luna", "max")


# --- describe: rankings, self, and no catalogue for a session -----------------------------


def test_a_session_describe_reads_no_catalogue(monkeypatch):
    reads = fx.stub_catalog(monkeypatch)
    ranking = declaration.describe(["sol", "luna", "astra"], caller="session")
    assert reads == []
    assert {s.id: (s.model_family, s.model) for s in ranking.rendered_entries} == {
        "sol": ("sol", None), "luna": ("luna", None), "astra": ("astra", None)
    }


def test_a_codex_session_is_matched_to_its_family_entry(monkeypatch):
    reads = fx.stub_catalog(monkeypatch)
    ranking = declaration.describe(["luna", "sol"], caller="session", self_ref="gpt-6.2-sol")
    assert {s.id: s.is_self for s in ranking.rendered_entries} == {"luna": False, "sol": True}
    assert reads == []


def test_an_unresolvable_entry_is_unavailable_and_the_next_is_chosen(monkeypatch, tmp_path):
    registry = tmp_path / "registry.yaml"
    registry.write_text(
        "models:\n"
        "  nova: {harness: codex, model_family: nova}\n"
        "  sol: {harness: codex, model_family: sol}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MODEL_ENDPOINTS_REGISTRY", str(registry))
    reads = fx.stub_catalog(monkeypatch)
    ranking = declaration.describe(["nova", "sol"], caller="process", backend_factory=create_backend)
    nova = [d for d in ranking.dispositions if d.id == "nova"][0]
    assert nova.disposition == declaration.DISPOSITION_UNAVAILABLE
    assert "family-unknown" in nova.detail
    assert ranking.default.id == "sol" and ranking.default.model == "gpt-6.2-sol"
    assert ranking.default.selection.resolved.model == "gpt-6.2-sol"
    assert len(reads) == 2  # one per ranked entry; dispatch reuses the selection


# --- the pipeline route resolves once ------------------------------------------------------


def test_a_pipeline_route_resolves_its_codex_entry_once(monkeypatch, tmp_path):
    reads = fx.stub_catalog(monkeypatch)
    pipeline_backends.reset_declared_entry_cache()
    try:
        backend = pipeline_backends.route(models=["sol"], project_root=str(tmp_path))
        model = pipeline_backends.routed_model("requested", models=["sol"], backend=backend)
    finally:
        pipeline_backends.reset_declared_entry_cache()
    assert model == "gpt-6.2-sol"
    assert backend.catalog is not None
    assert len(reads) == 1


def test_a_codex_session_id_finds_its_family_seat_without_a_catalogue(monkeypatch):
    """``models seats --self gpt-6.2-sol``: the self seat is the family entry, matched by grammar."""
    from llm_kit.dispatch import seats
    from llm_kit.registry.models import discover_model_entries

    reads = fx.stub_catalog(monkeypatch)
    entries = discover_model_entries()
    self_entry = seats._resolve_self("gpt-6.2-sol", entries)  # noqa: SLF001 -- the matching rule itself
    assert self_entry.id == "sol"
    record = seats._self_record(self_entry)  # noqa: SLF001
    assert record.to_json()["model_family"] == "sol" and record.model is None
    assert reads == []


# --- the effective effort is validated where it is reported and honoured where it is sent --


def _registry(monkeypatch, tmp_path, body):
    registry = tmp_path / "registry.yaml"
    registry.write_text("models:\n" + body, encoding="utf-8")
    monkeypatch.setenv("MODEL_ENDPOINTS_REGISTRY", str(registry))


def test_models_resolve_refuses_a_default_effort_the_resolved_model_lacks(monkeypatch, tmp_path, capsys):
    from llm_kit.cli import models as cli_models

    _registry(monkeypatch, tmp_path, "  l: {harness: codex, model_family: luna, effort: ultra}\n")
    fx.stub_catalog(monkeypatch)
    with pytest.raises(ModelResolutionError) as caught:
        cli_models._cmd_resolve(["l"], None, False, None)
    assert caught.value.reason == "effort-unsupported" and "gpt-6-luna" in str(caught.value)
    assert capsys.readouterr().out == ""  # nothing reported as deliverable


def test_build_argv_sends_the_resolved_effort_and_refuses_another_entrys_resolution(tmp_path):
    from llm_kit.adapters.harness_adapters import CodexAdapter
    from llm_kit.registry.effort import HarnessAdapterError

    adapter = CodexAdapter(argv_prefix=("codex",))
    reader = lambda cwd, env=None: fx.snapshot()  # noqa: E731
    luna = _luna("ultra")  # a default the newest luna does not list
    resolved = resolve_entry(luna, effort="max", reader=reader)  # the validated override
    argv = adapter.build_argv(luna, tmp_path, prompt="p", resolved=resolved)
    assert "model_reasoning_effort=max" in argv and _model_of(argv) == "gpt-6-luna"
    sol = EndpointEntry(id="s", base_url=None, model=None, kind=HARNESS_KIND, harness="codex",
                        model_family="sol")
    with pytest.raises(HarnessAdapterError, match="another entry"):
        adapter.build_argv(sol, tmp_path, prompt="p", resolved=resolved)


# --- the catalogue is read where the call runs ---------------------------------------------


def test_a_selection_reads_the_catalogue_in_the_call_directory_not_the_project_root(monkeypatch, tmp_path):
    reads = fx.stub_catalog(monkeypatch)
    project, work = tmp_path / "project", tmp_path / "work"
    project.mkdir()
    work.mkdir()
    create_backend("sol", project_root=str(project))
    assert reads == [Path.cwd()]  # where a call that names no directory runs
    create_backend("sol", project_root=str(project), cwd=work)
    declaration.describe(["sol"], project_root=str(project), caller="process",
                         backend_factory=create_backend, cwd=work)
    assert reads[1:] == [work, work]


def test_a_codex_backend_refuses_a_selection_made_for_another_directory(monkeypatch, tmp_path):
    fx.stub_catalog(monkeypatch)
    here, there = tmp_path / "here", tmp_path / "there"
    here.mkdir()
    there.mkdir()
    selection = create_backend("sol", cwd=here)
    runner = _Runner()
    backend = dataclasses.replace(selection.backend, runner=runner, argv_prefix=("codex",))
    with pytest.raises(ModelResolutionError, match="this call runs in") as caught:
        backend.complete("s", "u", model=selection.model, options=BackendOptions(cwd=there))
    assert caught.value.reason == "catalog-unverified" and runner.calls == []


# --- the pipeline: one selection per route() call, through complete() ---------------------


def _pipeline_runner(monkeypatch):
    """Route every pipeline Codex wrapper through a stub `codex exec` runner."""
    runner = _Runner()
    real = pipeline_backends._backend_for_entry

    def with_runner(entry, *args, **kwargs):
        backend = real(entry, *args, **kwargs)
        if isinstance(backend, pipeline_backends.CodexCliBackend):
            backend = dataclasses.replace(backend, runner=runner, argv_prefix=("codex",))
        return backend

    monkeypatch.setattr(pipeline_backends, "_backend_for_entry", with_runner)
    return runner


def test_a_pipeline_run_reads_once_through_complete_and_the_next_run_sees_a_new_release(monkeypatch):
    from llm_kit.pipeline.runtime.platform import BackendOptions as PipelineOptions

    runner = _pipeline_runner(monkeypatch)
    reads = fx.stub_catalog(monkeypatch)
    pipeline_backends.reset_declared_entry_cache()
    try:
        backend = pipeline_backends.route(models=["sol"])
        model = pipeline_backends.routed_model("", models=["sol"], backend=backend)
        backend.complete("s", "u", model=model, options=PipelineOptions())
        assert pipeline_backends.declared_backend_and_model(["sol"], backend=backend) == ("codex-cli", "gpt-6.2-sol")
        assert _model_of(runner.calls[-1]) == "gpt-6.2-sol"
        assert len(reads) == 1  # ranking, routed model, run record and dispatch share one read
        # a newer sol is released between runs: the next run selects it
        reads = fx.stub_catalog(monkeypatch, "gpt-6.4-sol")
        backend = pipeline_backends.route(models=["sol"])
        model = pipeline_backends.routed_model("", models=["sol"], backend=backend)
        backend.complete("s", "u", model=model, options=PipelineOptions())
        assert model == "gpt-6.4-sol" and _model_of(runner.calls[-1]) == "gpt-6.4-sol"
        assert len(reads) == 1
    finally:
        pipeline_backends.reset_declared_entry_cache()


def test_a_pipeline_ranking_skips_a_codex_entry_it_cannot_resolve(monkeypatch, tmp_path):
    _declared_order(monkeypatch)
    _registry(monkeypatch, tmp_path, "  nova: {harness: codex, model_family: nova}\n"
                                     "  sol: {harness: codex, model_family: sol}\n")
    fx.stub_catalog(monkeypatch)
    pipeline_backends.reset_declared_entry_cache()
    try:
        with pytest.raises(declaration.NoUsableRoutingTarget) as caught:
            pipeline_backends.resolve_declaration(["nova"])
        assert caught.value.dispositions[0].disposition == declaration.DISPOSITION_UNAVAILABLE
        with pytest.raises(declaration.NoUsableRoutingTarget):
            pipeline_backends.route(models=["nova"])
        backend = pipeline_backends.route(models=["nova", "sol"])
        assert backend.entry.id == "sol"
        assert pipeline_backends.routed_model("", models=["nova", "sol"], backend=backend) == "gpt-6.2-sol"
    finally:
        pipeline_backends.reset_declared_entry_cache()


def test_models_resolve_applies_a_model_override_in_its_one_selection(monkeypatch, capsys):
    import json

    from llm_kit.cli import models as cli_models

    reads = fx.stub_catalog(monkeypatch)
    cli_models._cmd_resolve(["sol"], "gpt-6.1-sol", False, None)
    assert json.loads(capsys.readouterr().out)["model"] == "gpt-6.1-sol"
    assert len(reads) == 1


# --- second correction round ----------------------------------------------------------------


def test_overlapping_routes_on_one_key_each_report_their_own_selection(monkeypatch):
    from llm_kit.pipeline.runtime.platform import BackendOptions as PipelineOptions

    runner = _pipeline_runner(monkeypatch)
    fx.stub_catalog(monkeypatch)
    pipeline_backends.reset_declared_entry_cache()
    try:
        first = pipeline_backends.route(models=["sol"])
        fx.stub_catalog(monkeypatch, "gpt-6.4-sol")
        second = pipeline_backends.route(models=["sol"])
        first_model = pipeline_backends.routed_model("", models=["sol"], backend=first)
        second_model = pipeline_backends.routed_model("", models=["sol"], backend=second)
        assert (first_model, second_model) == ("gpt-6.2-sol", "gpt-6.4-sol")
        assert pipeline_backends.declared_backend_and_model(["sol"], backend=first) == ("codex-cli", "gpt-6.2-sol")
        first.complete("s", "u", model=first_model, options=PipelineOptions())
        assert _model_of(runner.calls[-1]) == "gpt-6.2-sol"
    finally:
        pipeline_backends.reset_declared_entry_cache()


def _declared_order(monkeypatch):
    """Rank in declared order: no live quota reading orders these entries."""
    monkeypatch.setattr(declaration, "_pace", lambda fresh: (None, ""))


def test_a_preferred_family_released_between_routes_is_selected_by_the_next_route(monkeypatch, tmp_path):
    _declared_order(monkeypatch)
    _registry(monkeypatch, tmp_path, "  nova: {harness: codex, model_family: nova}\n"
                                     "  sol: {harness: codex, model_family: sol}\n")
    fx.stub_catalog(monkeypatch)
    pipeline_backends.reset_declared_entry_cache()
    try:
        assert pipeline_backends.route(models=["nova", "sol"]).entry.id == "sol"
        fx.stub_catalog(monkeypatch, "gpt-7-nova")
        backend = pipeline_backends.route(models=["nova", "sol"])
        assert backend.entry.id == "nova"
        assert pipeline_backends.routed_model("", models=["nova", "sol"], backend=backend) == "gpt-7-nova"
    finally:
        pipeline_backends.reset_declared_entry_cache()


def test_a_fall_through_dispatches_the_model_its_re_ranking_resolved(monkeypatch):
    from llm_kit.dispatch import declaration as declaration_module
    from llm_kit.pipeline.runtime.platform import BackendOptions as PipelineOptions

    class Busy(RuntimeError):
        pass

    _declared_order(monkeypatch)
    runner = _Runner()
    sent: list = []

    def busy_for_sol(argv, request, cwd, **kwargs):
        sent.append(_model_of([str(a) for a in argv]))
        if sent[-1].endswith("-sol"):
            raise Busy("sol is busy")
        return runner(argv, request, cwd, **kwargs)

    real = pipeline_backends._backend_for_entry

    def with_runner(entry, *args, **kwargs):
        backend = real(entry, *args, **kwargs)
        if isinstance(backend, pipeline_backends.CodexCliBackend):
            backend = dataclasses.replace(backend, runner=busy_for_sol, argv_prefix=("codex",))
        return backend

    monkeypatch.setattr(pipeline_backends, "_backend_for_entry", with_runner)
    real_reason = declaration_module.fallthrough_reason
    monkeypatch.setattr(
        declaration_module, "fallthrough_reason",
        lambda exc, **kw: declaration_module.FALLTHROUGH_BUSY if isinstance(exc, Busy) else real_reason(exc, **kw),
    )
    fx.stub_catalog(monkeypatch)
    pipeline_backends.reset_declared_entry_cache()
    try:
        backend = pipeline_backends.route(models=["sol", "luna"])
        model = pipeline_backends.routed_model("", models=["sol", "luna"], backend=backend)
        fx.stub_catalog(monkeypatch, "gpt-6.5-luna")  # released before the fall-through re-ranks
        backend.complete("s", "u", model=model, options=PipelineOptions())
    finally:
        pipeline_backends.reset_declared_entry_cache()
    assert sent == ["gpt-6.2-sol", "gpt-6.5-luna"]


def test_build_argv_refuses_a_same_id_resolution_of_another_selector(tmp_path):
    from llm_kit.adapters.harness_adapters import CodexAdapter
    from llm_kit.dispatch.model_resolution import resolve_model
    from llm_kit.registry.effort import HarnessAdapterError

    adapter = CodexAdapter(argv_prefix=("codex",))
    reader = lambda cwd, env=None: fx.snapshot()  # noqa: E731
    sol = EndpointEntry(id="x", base_url=None, model=None, kind=HARNESS_KIND, harness="codex", model_family="sol")
    luna_layer = dataclasses.replace(sol, model_family="luna")  # the same id from another layer
    pinned_layer = dataclasses.replace(sol, model_family=None, model="gpt-6-luna")
    for other in (luna_layer, pinned_layer):
        with pytest.raises(HarnessAdapterError, match="another"):
            adapter.build_argv(sol, tmp_path, prompt="p", resolved=resolve_model(other, reader=reader))
    claude_layer = dataclasses.replace(resolve_model(sol, reader=reader), harness="claude")
    with pytest.raises(HarnessAdapterError, match="another"):
        adapter.build_argv(sol, tmp_path, prompt="p", resolved=claude_layer)
    # an intentional exact override still runs
    override = resolve_model(sol, model="gpt-6-luna", reader=reader)
    assert _model_of(adapter.build_argv(sol, tmp_path, prompt="p", resolved=override)) == "gpt-6-luna"


def test_a_pipeline_route_selects_in_its_call_directory(monkeypatch, tmp_path):
    from llm_kit.pipeline.runtime.platform import BackendOptions as PipelineOptions

    runner = _pipeline_runner(monkeypatch)
    reads = fx.stub_catalog(monkeypatch)
    pipeline_backends.reset_declared_entry_cache()
    try:
        backend = pipeline_backends.route(models=["sol"], cwd=tmp_path)
        model = pipeline_backends.routed_model("", models=["sol"], backend=backend)
        backend.complete("s", "u", model=model, options=PipelineOptions(cwd=tmp_path))
    finally:
        pipeline_backends.reset_declared_entry_cache()
    assert reads == [tmp_path] and _model_of(runner.calls[-1]) == "gpt-6.2-sol"


def test_a_protocol_request_selects_in_its_cwd(monkeypatch, tmp_path):
    import argparse

    from llm_kit.cli import completion

    seen: dict = {}

    def capture(endpoint=None, **kwargs):
        seen.update(kwargs)
        return create_backend(endpoint, **kwargs)

    fx.stub_catalog(monkeypatch)
    monkeypatch.setattr(completion, "create_backend", capture)
    args = argparse.Namespace(project_root=None)
    payload = {"protocol": 1, "endpoint": "sol", "prompt": "u", "options": {"cwd": str(tmp_path)}}
    _system, _user, selection, _options, _source = completion._request_from_protocol(args, payload)
    assert Path(seen["cwd"]) == tmp_path and selection.resolved.snapshot.cwd == tmp_path


def test_concurrent_fall_throughs_each_dispatch_their_own_re_ranked_model(monkeypatch):
    """Two workers share one DeclarationBackend and both fall through to luna.

    A's re-ranking resolves gpt-6-luna, B's gpt-6.5-luna. B re-ranks first; A
    starts only then. Where a re-ranking is recorded in state the two calls
    share (the defect this test pins), B stops right after recording its own
    until A has recorded A's, then fetches its backend and model. Each call must
    still dispatch the model of its own re-ranking.
    """
    import threading

    from llm_kit.adapters import codex_catalog
    from llm_kit.dispatch import declaration as declaration_module
    from llm_kit.pipeline.runtime.platform import BackendOptions as PipelineOptions

    _declared_order(monkeypatch)

    class Busy(RuntimeError):
        pass

    def read(cwd, **kwargs):
        models = fx.extra_models("gpt-6.5-luna") if threading.current_thread().name == "B" else None
        return dataclasses.replace(fx.snapshot(models), cwd=Path(cwd))

    fx.stub_installed_codex(monkeypatch)
    monkeypatch.setattr(codex_catalog, "read_codex_catalog", read)
    sent: dict = {}

    def runner(argv, request, cwd, **kwargs):
        model = _model_of([str(a) for a in argv])
        if model.endswith("-sol"):
            raise Busy("sol is busy")
        sent[threading.current_thread().name] = model
        Path(argv[argv.index("-o") + 1]).write_text("answer", encoding="utf-8")
        return "", "", 0

    b_reranked, a_reranked = threading.Event(), threading.Event()
    real = pipeline_backends._backend_for_entry
    shared_adopt = getattr(pipeline_backends._Selection, "adopt", None)
    if shared_adopt is not None:
        def adopt(self, entry):
            shared_adopt(self, entry)
            if threading.current_thread().name == "A":
                a_reranked.set()
            elif threading.current_thread().name == "B":
                b_reranked.set()
                assert a_reranked.wait(10), "A never recorded its re-ranking"

        monkeypatch.setattr(pipeline_backends._Selection, "adopt", adopt)

    def build(entry, *args, **kwargs):
        backend = real(entry, *args, **kwargs)
        if entry.id == "luna" and threading.current_thread().name == "B":
            b_reranked.set()  # B's re-ranking is held locally: A may start
        if isinstance(backend, pipeline_backends.CodexCliBackend):
            backend = dataclasses.replace(backend, runner=runner, argv_prefix=("codex",))
        return backend

    monkeypatch.setattr(pipeline_backends, "_backend_for_entry", build)
    real_reason = declaration_module.fallthrough_reason
    monkeypatch.setattr(
        declaration_module, "fallthrough_reason",
        lambda exc, **kw: declaration_module.FALLTHROUGH_BUSY if isinstance(exc, Busy) else real_reason(exc, **kw),
    )
    pipeline_backends.reset_declared_entry_cache()
    errors: list = []
    try:
        shared = pipeline_backends.route(models=["sol", "luna"])
        model = pipeline_backends.routed_model("", models=["sol", "luna"], backend=shared)

        def work():
            try:
                shared.complete("s", "u", model=model, options=PipelineOptions())
            except BaseException as exc:  # noqa: BLE001 -- reported by the assertion below
                errors.append(exc)

        b = threading.Thread(target=work, name="B")
        b.start()
        assert b_reranked.wait(10), "B never re-ranked"
        a = threading.Thread(target=work, name="A")
        a.start()
        a.join(20)
        b.join(20)
    finally:
        pipeline_backends.reset_declared_entry_cache()
    assert errors == []
    assert sent == {"A": "gpt-6-luna", "B": "gpt-6.5-luna"}


def test_a_new_resolution_is_never_served_a_backend_built_for_an_older_one(monkeypatch):
    """A collected resolution's id can be reused; simulate that by giving every resolution one id."""
    _declared_order(monkeypatch)
    fx.stub_catalog(monkeypatch)
    pipeline_backends.reset_declared_entry_cache()
    try:
        backend = pipeline_backends.route(models=["sol", "luna"])
        luna = backend._state.reselector.select(skip=["sol"])
        monkeypatch.setattr(pipeline_backends, "id", lambda obj: 1, raising=False)
        older = pipeline_backends._ranked_resolution(luna)
        first = backend._backend_for(luna, older)
        newer = dataclasses.replace(older, snapshot=dataclasses.replace(older.snapshot))
        second = backend._backend_for(luna, newer)
    finally:
        pipeline_backends.reset_declared_entry_cache()
    assert first.catalog is older.snapshot
    assert second.catalog is newer.snapshot
