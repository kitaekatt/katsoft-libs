"""Measured exact-model effort menus and their enforcement.

The menu is a property of one model reached over one route. Claude and
OpenRouter menus are shipped, measured data (``llm_kit.registry.model_profiles``)
held by one validator, ``check_effort``. A Codex model's menu is the one its
Codex catalogue lists (``llm_kit.registry.model_family``): no Codex menu ships,
and both Codex paths (``CodexAdapter``, ``CodexCliBackend``) check the model's
catalogue menu. A profile is shipped data: nothing reads a user cache at
runtime (``test_model_catalog.py`` blocks the cache and the home directory).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import codex_catalog_fixture as fx
from llm_kit.adapters import codex_backend, codex_catalog, harness_adapters
from llm_kit.completion.types import BackendOptions
from llm_kit.registry import model_profiles as mp
from llm_kit.registry import project_models as pm
from llm_kit.registry.effort import CLAUDE_EFFORT_ORDER, HarnessAdapterError
from llm_kit.registry.model_endpoints import HARNESS_KIND, EndpointEntry
from llm_kit.registry.model_family import resolve_in_snapshot
from llm_kit.registry.models import DEFAULT_MODEL_CONFIG
from test_cli_harness import home, write  # noqa: F401 -- home is a fixture

LOW_TO_MAX = ("low", "medium", "high", "xhigh", "max")


# --- the shipped data -----------------------------------------------------------


def test_every_profile_cites_its_source_and_day():
    assert mp.PROFILES
    for profile in mp.PROFILES:
        assert profile.source in (mp.SOURCE_CLAUDE, mp.SOURCE_OPENROUTER, mp.SOURCE_OPENROUTER_LIVE), profile
        expected_day = "2026-10-24" if profile.source == mp.SOURCE_OPENROUTER_LIVE else "2026-10-23"
        assert profile.measured_on == expected_day, profile
        assert profile.route in mp.ROUTES
        scale = [mp.EFFORT_SCALE.index(e) for e in profile.efforts]
        assert scale == sorted(set(scale)), profile


@pytest.mark.parametrize(
    "route,model,menu",
    [
        ("claude", "claude-sonnet-5-5", LOW_TO_MAX),
        ("claude", "claude-opus-5-5", LOW_TO_MAX),
        ("claude", "claude-fable-5-1", LOW_TO_MAX),
        ("claude", "claude-opus-4-6", ("low", "medium", "high", "max")),
        ("openrouter", "deepseek/deepseek-v4.1-flash", ("none", "low", "high", "max")),
        ("openrouter", "google/gemini-3.8-flash", ("low", "medium", "high")),
        ("openrouter", "z-ai/glm-5.3", ("low", "high", "max")),
    ],
)
def test_the_measured_menus(route, model, menu):
    assert mp.exact_effort_menu(route, model) == menu


def test_no_codex_menu_ships():
    """A Codex menu is its catalogue's: shipping one would pin a model's menu in a release."""
    assert not [p for p in mp.PROFILES if p.route == "codex"]
    assert mp.exact_effort_menu("codex", "gpt-6.1-sol") is None
    with pytest.raises(ValueError, match="route 'codex' has no shipped profiles"):
        mp.ModelProfile("codex", "gpt-6.1-sol", ("low",), mp.SOURCE_CLAUDE, "2026-10-23")


def test_none_without_a_required_style_is_listed_only_where_the_vendor_lists_it():
    with_none = [(p.route, p.model) for p in mp.PROFILES if "none" in mp.exact_effort_menu(p.route, p.model)]
    assert with_none == [("openrouter", "deepseek/deepseek-v4.1-flash")]


@pytest.mark.parametrize("style", [None, "top-level", "ninfer", "chat_template_kwargs", "reasoning-object"])
def test_an_unrestricted_profile_keeps_its_menu_with_any_style(style: str | None) -> None:
    assert mp.exact_effort_menu("openrouter", "deepseek/deepseek-v4.1-flash", effort_style=style) == (
        "none", "low", "high", "max"
    )


@pytest.mark.parametrize("style", ["typo", "unsupported", "", False])
def test_a_profile_cannot_require_an_invalid_or_undeliverable_style(style: object) -> None:
    with pytest.raises(ValueError, match="required_effort_style must be a delivering style"):
        mp.ModelProfile("openrouter", "a/b", ("none",), mp.SOURCE_OPENROUTER_LIVE,
                        "2026-10-24", required_effort_style=style)


def test_an_unmeasured_model_has_no_exact_menu():
    assert mp.exact_effort_menu("claude", "claude-imaginary-9") is None
    assert mp.exact_effort_menu("claude", "opus") is None  # an alias tracks upgrades; no exact model
    assert mp.exact_effort_menu("openrouter", "deepseek/deepseek-v9") is None
    assert mp.exact_effort_menu(None, "claude-opus-5-5") is None
    # the route is part of the key: a claude id says nothing about an openrouter route
    assert mp.exact_effort_menu("openrouter", "claude-opus-5-5") is None


def test_shipped_codex_defaults_name_a_family_not_a_version():
    """User ruling: defaults use the latest model, so a shipped Codex default pins no version."""
    endpoints = DEFAULT_MODEL_CONFIG["endpoints"]
    codex = {name: entry for name, entry in endpoints.items() if entry.get("harness") == "codex"}
    assert codex, "the shipped config has Codex entries"
    for name, entry in codex.items():
        assert "model" not in entry, f"shipped {name} pins model {entry.get('model')!r}"
        assert entry["model_family"] == name, name


def test_a_profile_with_an_off_scale_or_unordered_effort_fails_loudly():
    with pytest.raises(ValueError, match="effort scale"):
        mp.ModelProfile("claude", "m", ("low", "bogus"), mp.SOURCE_CLAUDE, "2026-10-23")
    with pytest.raises(ValueError, match="low to high"):
        mp.ModelProfile("claude", "m", ("high", "low"), mp.SOURCE_CLAUDE, "2026-10-23")


# --- the one validator -----------------------------------------------------------


def test_check_effort_semantics():
    ok = dict(route="claude", model="claude-opus-4-6", fallback=CLAUDE_EFFORT_ORDER, subject="claude")
    mp.check_effort(None, **ok)  # null omits
    mp.check_effort("max", **ok)
    with pytest.raises(HarnessAdapterError, match="claude-opus-4-6.*claude-code-model-table.*accepted efforts: low\\|medium"):
        mp.check_effort("xhigh", **ok)
    with pytest.raises(HarnessAdapterError, match="omit the effort"):
        mp.check_effort("none", **ok)
    mp.check_effort("xhigh", **{**ok, "model": "claude-opus-5-5"})
    # no profile: the harness-wide fallback
    with pytest.raises(HarnessAdapterError) as caught:
        mp.check_effort("ultra", **{**ok, "model": "claude-x"})
    assert str(caught.value) == "claude does not accept effort 'ultra'; accepted efforts: high|low|max|medium|xhigh"
    mp.check_effort("anything", **{**ok, "model": "claude-x", "fallback": None})  # provider-defined menu


def test_explicit_none_passes_only_where_the_menu_lists_it():
    mp.check_effort("none", route="openrouter", model="deepseek/deepseek-v4.1-flash", fallback=None, subject="x")
    with pytest.raises(HarnessAdapterError, match="does not accept effort 'none'"):
        mp.check_effort("none", route="claude", model="claude-opus-5-5", fallback=None, subject="x")


# --- both Codex paths enforce the catalogue menu of the resolved model ------------


def _entry(model=None, *, family=None, **kw):
    return EndpointEntry(id="h", base_url=None, model=model, kind=HARNESS_KIND, harness="codex",
                         model_family=family, **kw)


def _resolved(entry):
    if entry.model_family is not None:
        return resolve_in_snapshot(fx.snapshot(), entry_id=entry.id, model_family=entry.model_family)
    return resolve_in_snapshot(fx.snapshot(), entry_id=entry.id, model=entry.model)


@pytest.mark.parametrize("model,effort", [("gpt-6-luna", "ultra"), ("gpt-6-luna", "none"), ("gpt-6.1-sol", "none")])
def test_codex_adapter_refuses_an_effort_outside_the_catalogue_menu(tmp_path, model, effort):
    adapter = harness_adapters.CodexAdapter(argv_prefix=("codex",))
    entry = _entry(model)
    with pytest.raises(HarnessAdapterError, match="does not accept effort"):
        adapter.build_argv(entry, tmp_path, prompt="p", effort=effort, resolved=_resolved(entry))
    # the registry entry's own default is held to the same menu
    entry = _entry(model, effort=effort)
    with pytest.raises(HarnessAdapterError, match="does not accept effort"):
        adapter.build_argv(entry, tmp_path, prompt="p", resolved=_resolved(entry))


def test_codex_adapter_sends_an_effort_the_catalogue_menu_lists(tmp_path):
    adapter = harness_adapters.CodexAdapter(argv_prefix=("codex",))
    sol, luna = _entry("gpt-6.1-sol"), _entry("gpt-6-luna")
    argv = adapter.build_argv(sol, tmp_path, prompt="p", effort="ultra", resolved=_resolved(sol))
    assert "model_reasoning_effort=ultra" in argv
    argv = adapter.build_argv(luna, tmp_path, prompt="p", effort="max", resolved=_resolved(luna))
    assert "model_reasoning_effort=max" in argv
    # null omits
    argv = adapter.build_argv(luna, tmp_path, prompt="p", resolved=_resolved(luna))
    assert not any("model_reasoning_effort" in part for part in argv)


def test_codex_adapter_resolves_a_family_entry_to_its_newest_member(tmp_path, monkeypatch):
    """Without a selection's resolution the adapter reads one catalogue in cwd and takes the newest listed sol."""
    reads = []

    def read(cwd, **kwargs):
        reads.append(cwd)
        return fx.snapshot()

    monkeypatch.setattr(codex_catalog, "read_codex_catalog", read)
    adapter = harness_adapters.CodexAdapter(argv_prefix=("codex",))
    argv = adapter.build_argv(_entry(family="sol", effort="ultra"), tmp_path, prompt="p")
    assert argv[argv.index("-m") + 1] == "gpt-6.2-sol"
    assert "model_reasoning_effort=ultra" in argv
    assert reads == [tmp_path]


def test_codex_adapter_refuses_an_unresolvable_family(tmp_path, monkeypatch):
    monkeypatch.setattr(codex_catalog, "read_codex_catalog", lambda cwd, **kw: fx.snapshot())
    adapter = harness_adapters.CodexAdapter(argv_prefix=("codex",))
    with pytest.raises(HarnessAdapterError, match="family-unknown"):
        adapter.build_argv(_entry(family="nova"), tmp_path, prompt="p")


class _Runner:
    """A stub codex runner: records calls and writes the ``-o`` file."""

    def __init__(self):
        self.calls = []

    def __call__(self, cmd, request, cwd, **kwargs):
        self.calls.append(list(cmd))
        Path(cmd[cmd.index("-o") + 1]).write_text("answer", encoding="utf-8")
        return "", "", 0


def _backend(runner):
    return codex_backend.CodexCliBackend(argv_prefix=("codex",), runner=runner, catalog=fx.snapshot())


@pytest.mark.parametrize("model,effort", [("gpt-6-luna", "ultra"), ("gpt-6-luna", "none"), ("gpt-6.1-sol", "none")])
def test_codex_backend_refuses_an_effort_outside_the_catalogue_menu(tmp_path, model, effort):
    runner = _Runner()
    with pytest.raises(HarnessAdapterError, match="does not accept effort"):
        _backend(runner).complete("s", "u", model=model, options=BackendOptions(effort=effort, cwd=tmp_path))
    assert runner.calls == []  # refused before any argv, temp file or spawn


def test_codex_backend_sends_an_effort_the_catalogue_menu_lists(tmp_path):
    runner = _Runner()
    _backend(runner).complete("s", "u", model="gpt-6.1-sol", options=BackendOptions(effort="ultra", cwd=tmp_path))
    assert "model_reasoning_effort=ultra" in runner.calls[0]
    runner = _Runner()
    _backend(runner).complete("s", "u", model="gpt-6-luna", options=BackendOptions(cwd=tmp_path))
    assert not any("model_reasoning_effort" in part for part in runner.calls[0])  # null omits


def test_codex_backend_refuses_a_model_its_catalogue_does_not_list(tmp_path):
    runner = _Runner()
    for model in ("", "gpt-7-imaginary"):
        with pytest.raises(HarnessAdapterError):
            _backend(runner).complete("s", "u", model=model, options=BackendOptions(effort="high", cwd=tmp_path))
    assert runner.calls == []


# --- catalogue writes and selections use the same menu ----------------------------

_REGISTRY = """\
default: or-deepseek
models:
  or-deepseek: {base_url: https://openrouter.ai/api/v1, model: deepseek/deepseek-v4.1-flash, effort_style: top-level, key_env: OPENROUTER_API_KEY}
  or-other: {base_url: https://openrouter.ai/api/v1, model: deepseek/not-measured, effort_style: top-level, key_env: OPENROUTER_API_KEY}
  astra: {harness: codex, model: gpt-6.3-astra, tier: 4, family: openai}
"""


@pytest.fixture()
def project(home, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("MODEL_ENDPOINTS_REGISTRY", str(write(tmp_path / "registry.yaml", _REGISTRY)))
    root = tmp_path / "proj"
    root.mkdir()
    return root


def _doc():
    return {
        "version": 1,
        "catalog": [
            {"id": "luna", "label": "Luna", "endpoint": "luna", "model": "gpt-6-luna"},
            {"id": "sol", "label": "Sol", "endpoint": "sol", "model": "gpt-6.1-sol",
             "efforts": ["low", "high", "ultra"]},
            {"id": "flash", "label": "DeepSeek Flash", "endpoint": "or-deepseek",
             "model": "deepseek/deepseek-v4.1-flash", "efforts": ["none", "low", "high"]},
        ],
        "selections": {
            "a": {"model": "luna", "effort": "max"},
            "b": {"model": "sol", "effort": "ultra"},
            "c": {"model": "flash", "effort": "none"},
            "d": {"model": "flash", "effort": None},
        },
    }


def test_a_project_menu_is_a_subset_of_the_exact_model_menu(project):
    result = pm.write_project_models(_doc(), project_root=str(project))
    assert result.catalog_rows == 3
    stored = pm.read_project_models(project_root=str(project)).document
    assert stored["catalog"][1]["efforts"] == ["low", "high", "ultra"]


@pytest.mark.parametrize(
    "edit,message",
    [
        (lambda d: d["catalog"][1].update(efforts=["low", "low"]), "'low' repeats"),
        (lambda d: d["catalog"][2].update(efforts=["low", "medium"]), "'medium' is not in the library menu"),
        (lambda d: d["catalog"][2].update(efforts=["high", "low"]), "library order"),
        (lambda d: d["selections"]["b"].update(effort="none"), "'none' is not accepted for 'sol'"),
        (lambda d: d["selections"]["c"].update(effort="max"), "'max' is not accepted for 'flash'"),
    ],
)
def test_widening_a_menu_is_refused_before_anything_is_written(project, edit, message):
    document = copy.deepcopy(_doc())
    edit(document)
    with pytest.raises(pm.ProjectModelsError, match=message):
        pm.write_project_models(document, project_root=str(project))
    assert not (project / ".llm-kit").exists()


def test_explicit_none_is_accepted_only_for_the_model_whose_menu_has_it(project):
    pm.validate_project_models(_doc(), project_root=str(project))
    bad = _doc()
    bad["catalog"][2]["efforts"] = ["low", "high"]
    bad["selections"]["c"]["effort"] = "none"
    with pytest.raises(pm.ProjectModelsError, match="'none' is not accepted for 'flash'"):
        pm.validate_project_models(bad, project_root=str(project))
    # the consumer word `off` is never translated into none
    bad["selections"]["c"]["effort"] = "off"
    with pytest.raises(pm.ProjectModelsError, match="'off' is not accepted"):
        pm.validate_project_models(bad, project_root=str(project))


def test_a_codex_row_keeps_its_declared_subset_and_defers_the_menu(project):
    """Offline, a Codex row's menu is unknown (its catalogue's): any effort shape passes, a declared subset binds."""
    document = _doc()
    document["catalog"][0]["efforts"] = ["low", "persistent"]  # a token only some catalogue may list
    document["selections"]["a"]["effort"] = "persistent"
    pm.validate_project_models(document, project_root=str(project))
    document["selections"]["a"]["effort"] = "ultra"  # outside the declared subset
    with pytest.raises(pm.ProjectModelsError, match="'ultra' is not accepted for 'luna'"):
        pm.validate_project_models(document, project_root=str(project))
    # with no declared subset, the selection's effort waits for the catalogue at dispatch
    del document["catalog"][0]["efforts"]
    pm.validate_project_models(document, project_root=str(project))


def test_null_effort_omits_and_needs_no_menu(project):
    document = {
        "version": 1,
        "catalog": [{"id": "x", "label": "X", "endpoint": "or-other", "model": "deepseek/not-measured"}],
        "selections": {"k": {"model": "x", "effort": None}},
    }
    pm.validate_project_models(document, project_root=str(project))


def test_an_openrouter_row_can_now_declare_efforts(project):
    """The interim limitation is lifted: an openrouter.ai model with a measured menu declares efforts."""
    document = {
        "version": 1,
        "catalog": [{"id": "f", "label": "F", "endpoint": "or-deepseek",
                     "model": "deepseek/deepseek-v4.1-flash", "efforts": ["none", "low", "high", "max"]}],
        "selections": {"k": {"model": "f", "effort": "none"}},
    }
    pm.validate_project_models(document, project_root=str(project))
    # an openrouter model nobody measured still cannot invent a menu
    unmeasured = copy.deepcopy(document)
    unmeasured["catalog"][0].update(endpoint="or-other", model="deepseek/not-measured")
    # (or-other resolves a top-level style, so the style menu applies: low|medium|high, and the
    # explicit none a row may declare first, which no selection of a row that omits it can name)
    unmeasured["catalog"][0]["efforts"] = ["none", "max"]
    with pytest.raises(pm.ProjectModelsError, match="'max' is not in the library menu"):
        pm.validate_project_models(unmeasured, project_root=str(project))


def test_an_unmeasured_harness_model_declares_no_efforts(project):
    document = {
        "version": 1,
        "catalog": [{"id": "x", "label": "X", "endpoint": "opus", "model": "claude-imaginary-9", "efforts": ["low"]}],
    }
    with pytest.raises(pm.ProjectModelsError, match="no effort menu for endpoint 'opus' model 'claude-imaginary-9'"):
        pm.validate_project_models(document, project_root=str(project))


def test_cli_write_refuses_a_widened_menu_and_leaves_the_file(project, capsys, monkeypatch):
    import llm_kit.cli as cli
    from test_cli_harness import run

    pm.write_project_models(_doc(), project_root=str(project))
    stored = (project / ".llm-kit" / "models.yaml").read_bytes()
    bad = _doc()
    bad["catalog"][2]["efforts"] = ["low", "medium"]
    out = run(
        cli.main,
        ["models", "project", "write", "--project-root", str(project), "--input", "-"],
        capsys, stdin=json.dumps(bad), monkeypatch=monkeypatch,
    )
    assert out.code == 2
    assert "'medium' is not in the library menu" in json.loads(out.err)["error"]["message"]
    assert (project / ".llm-kit" / "models.yaml").read_bytes() == stored
