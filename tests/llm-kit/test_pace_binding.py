"""Binding pace ranking for every caller. Run: uv run --extra dev pytest tests/llm-kit/test_pace_binding.py.

Triggers: changes to caller declaration ranking, the usage reserve, or implicit
subscription usage pools.
"""
from __future__ import annotations

import json

import pytest

from llm_kit.adapters.harness_auth import HarnessAuth, SUBSCRIPTION
from llm_kit.dispatch import declaration as d
from llm_kit.dispatch.reachability import Reachability
from llm_kit.registry.conserve import Budget, ConserveSpec, parse_conserve_usage
from llm_kit.registry.cost import METERED
from llm_kit.registry.model_endpoints import EndpointEntry


def harness(name: str, name_harness: str, spec=None) -> EndpointEntry:
    return EndpointEntry(
        id=name, base_url=None, model=f"{name}-model", kind="harness",
        harness=name_harness, conserve_usage=spec,
    )


def local(name: str) -> EndpointEntry:
    return EndpointEntry(
        id=name, base_url="http://localhost", model=f"{name}-model",
        billing_mode="unmetered", billing_owner="self",
    )


def reading(name: str, remaining: float, window: float) -> Budget:
    return Budget("available", "seven_day", "test reading", remaining, window)


def install_readings(monkeypatch, values):
    monkeypatch.setattr(d, "pinned_evaluate", lambda name, spec, harness: values[name])
    monkeypatch.setattr(d, "_fresh_reading", lambda name, spec, harness: values[name])


def describe(names, entries, *, auth=None, caller="session", **kwargs):
    reach = {name: Reachability("reachable", "test", "reachable") for name in entries}
    return d.describe(
        names, entries=entries, caller=caller, reachability_cache=reach,
        dispatchable=("transport",), harness_auth=auth or {
            "claude": HarnessAuth(SUBSCRIPTION, "test subscription"),
            "codex": HarnessAuth(SUBSCRIPTION, "test subscription"),
        }, **kwargs,
    )


def test_process_caller_uses_implicit_subscription_pool_for_pace_ranking(monkeypatch):
    entries = {
        "sonnet": EndpointEntry(
            id="sonnet", base_url=None, model="sonnet-model", kind="harness",
            harness="claude", conserve_usage_omitted=True,
        ),
        "luna": harness("luna", "codex", ConserveSpec("seven_day")),
    }
    install_readings(monkeypatch, {
        "sonnet": reading("sonnet", .2, .5),
        "luna": reading("luna", .81, .5),
    })
    ranking = describe(["sonnet", "luna"], entries, caller="process")

    assert ranking.default.id == "luna"
    assert [row.id for row in ranking.rendered_entries] == ["luna", "sonnet"]
    assert ranking.rendered_entries[1].pool == "seven_day"


def test_subscription_without_pace_loses_to_paced_subscription_and_local_stays_unpaced(monkeypatch):
    entries = {
        "sonnet": harness("sonnet", "claude"),
        "luna": harness("luna", "codex", ConserveSpec("seven_day")),
        "cheap-local": local("cheap-local"),
    }
    install_readings(monkeypatch, {"luna": reading("luna", .81, .5)})
    ranking = describe(["sonnet", "luna", "cheap-local"], entries)

    assert ranking.default.id == "luna"
    assert [row.id for row in ranking.rendered_entries] == ["luna", "sonnet", "cheap-local"]
    assert "[default]" in ranking.render().splitlines()[1]
    assert "[default]" not in ranking.render().splitlines()[2]
    assert "Rule: dispatch to the [default] entry" in ranking.rule
    for forbidden in ("may be chosen", "no preference", "your own clause", "higher pace"):
        assert forbidden not in ranking.rule


def test_unpaced_local_keeps_its_declared_position_ahead_of_paced_entry(monkeypatch):
    entries = {"local": local("local"), "paced": harness("paced", "codex", ConserveSpec("seven_day"))}
    install_readings(monkeypatch, {"paced": reading("paced", .9, .5)})
    ranking = describe(["local", "paced"], entries)

    assert ranking.default.id == "local"
    assert [row.id for row in ranking.rendered_entries] == ["local", "paced"]


def test_about_to_reset_subscription_ranks_above_unpaced_subscription(monkeypatch):
    entries = {
        "imminent": harness("imminent", "claude", ConserveSpec("seven_day")),
        "unpaced": harness("unpaced", "codex"),
    }
    install_readings(monkeypatch, {"imminent": reading("imminent", .2, .001)})
    ranking = describe(["unpaced", "imminent"], entries)

    assert ranking.default.id == "imminent"
    assert ranking.rendered_entries[0].pace is None
    assert ranking.rendered_entries[0].pace_note == "about to reset"
    assert "about to reset" in ranking.render()


def test_omitted_conserve_defaults_for_subscription_but_explicit_false_does_not(monkeypatch):
    from llm_kit.registry.model_endpoints import _conserve_fields, _conserve_spec

    implicit = _conserve_spec({}, source="test", entry_id="omitted")
    assert implicit is not None and implicit.implicit is True
    assert _conserve_spec({"conserve_usage": False}, source="test", entry_id="false") is None
    assert _conserve_fields({}, source="test", entry_id="omitted") == (None, True)
    assert _conserve_fields(
        {"conserve_usage": False}, source="test", entry_id="false"
    ) == (None, False)

    entries = {
        "omitted": EndpointEntry(
            id="omitted", base_url=None, model="omitted-model", kind="harness",
            harness="claude", conserve_usage_omitted=True,
        ),
        "opted-out": harness("opted-out", "codex"),
    }
    install_readings(monkeypatch, {"omitted": reading("omitted", .8, .4)})
    ranking = describe(["opted-out", "omitted"], entries)

    assert ranking.default.id == "omitted"
    assert ranking.rendered_entries[0].pool == "seven_day"
    assert ranking.rendered_entries[0].pace == pytest.approx(2.0)
    assert ranking.rendered_entries[1].pace is None


def test_implicit_subscription_pool_halt_propagates_to_omitted_sibling(tmp_path):
    from llm_kit.dispatch import usage_budget

    entries = {
        "explicit": harness("explicit", "claude", ConserveSpec("seven_day")),
        "omitted": EndpointEntry(
            id="omitted", base_url=None, model="omitted-model", kind="harness",
            harness="claude", conserve_usage_omitted=True,
        ),
        "opted-out": harness("opted-out", "claude"),
    }
    cache = tmp_path / "verdicts.json"
    usage_budget.record_observed_halt(
        "explicit", ConserveSpec("seven_day"), entries=entries,
        cache_path=cache, environ={"CLAUDE_CODE_SESSION_ID": "pace-test"},
    )
    payload = json.loads(cache.read_text(encoding="utf-8"))
    verdicts = payload["verdicts"]

    assert verdicts["explicit"]["budget"]["observed_halt"] is True
    assert verdicts["omitted"]["budget"]["observed_halt"] is True
    assert "opted-out" not in verdicts


def test_record_halt_cli_records_omitted_claude_entry_and_explicit_sibling(
    monkeypatch, tmp_path, capsys
):
    from llm_kit.cli import models as models_cli
    from llm_kit.registry import models as registry_models
    from llm_kit.dispatch import usage_budget

    entries = {
        "sonnet": EndpointEntry(
            id="sonnet", base_url=None, model="sonnet-model", kind="harness",
            harness="claude", conserve_usage_omitted=True,
        ),
        "opus": harness("opus", "claude", ConserveSpec("seven_day")),
    }
    cache = tmp_path / "verdicts.json"
    monkeypatch.setattr(registry_models, "discover_model_entries", lambda **_kw: entries)
    monkeypatch.setattr(usage_budget, "VERDICT_CACHE", cache)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "pace-binding-cli")

    assert models_cli.run(["record-halt", "sonnet", "--resets-at", "2000000000"]) == 0
    result = json.loads(capsys.readouterr().out)
    verdicts = json.loads(cache.read_text(encoding="utf-8"))["verdicts"]

    assert result["recorded"] is True
    assert verdicts["sonnet"]["budget"]["observed_halt"] is True
    assert verdicts["opus"]["budget"]["observed_halt"] is True


def test_run_records_quota_halt_for_omitted_claude_entry(monkeypatch, tmp_path):
    from llm_kit.dispatch import usage_budget
    from llm_kit.dispatch.factory import BackendSelection

    class QuotaHalt(Exception):
        pass

    class Backend:
        def complete(self, *_args, **_kwargs):
            raise QuotaHalt("usage limit reached")

        def classify_halt(self, _exc):
            return d.HALT_QUOTA

    entry = EndpointEntry(
        id="sonnet", base_url=None, model="sonnet-model", kind="harness",
        harness="claude", conserve_usage_omitted=True,
    )
    cache = tmp_path / "verdicts.json"
    monkeypatch.setattr(usage_budget, "VERDICT_CACHE", cache)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "pace-binding-run")

    def factory(name, **_kwargs):
        return BackendSelection(
            endpoint=name, kind="harness", backend=Backend(), model="sonnet-model", effort=None
        )

    d.run(
        ["sonnet"], d.RunRequest(system="system", prompt="prompt"), entries={"sonnet": entry},
        backend_factory=factory,
        reachability_cache={"sonnet": Reachability("reachable", "test", "reachable")},
    )

    verdicts = json.loads(cache.read_text(encoding="utf-8"))["verdicts"]
    assert verdicts["sonnet"]["budget"]["observed_halt"] is True


def test_a_reserve_leaves_the_session_rule_unchanged(monkeypatch):
    entries = {
        "reserved": harness("reserved", "claude", ConserveSpec("seven_day")),
        "other": harness("other", "codex", ConserveSpec("seven_day")),
    }
    install_readings(monkeypatch, {name: reading(name, .8, .5) for name in entries})

    class Overrides:
        def resolve(self, name, harness=None):
            from llm_kit.registry.model_overrides import ModelOverride

            return ModelOverride(disabled=False, reserve=40 if name == "reserved" else 0)

    monkeypatch.setattr("llm_kit.registry.model_overrides.load_model_overrides", lambda: Overrides())
    ranking = describe(["reserved", "other"], entries)

    assert "Rule: dispatch to the [default] entry" in ranking.rule
    assert "reset entry" not in ranking.rule
    assert "independence" in ranking.rule
    assert "row constraint" in ranking.rule
    assert "default's dispatch failed" in ranking.rule
