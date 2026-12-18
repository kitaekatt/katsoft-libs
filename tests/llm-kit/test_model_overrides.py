"""User usage policy contracts. Run: uv run --extra dev pytest tests/llm-kit/test_model_overrides.py.

Triggers: policy parsing, selection, seat discovery, or models CLI changes.
All files, usage readings, probes and session pins are private to each test.
"""
from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from llm_kit.cli import models as cli
from llm_kit.dispatch import declaration as d, seats as s, usage_budget as ub
from llm_kit.dispatch.reachability import Reachability
from llm_kit.adapters import usage_sources
from llm_kit.registry.conserve import Budget, ConserveSpec
from llm_kit.registry.model_endpoints import EndpointEntry
from llm_kit.schema import formats
from llm_kit.schema.json_schema import validate

SPEC = ConserveSpec(pool="seven_day")
CASES = json.loads((Path(__file__).resolve().parents[1] / "formats/model-overrides/cases.json").read_text())


@pytest.fixture
def policy_file(tmp_path, monkeypatch):
    path = tmp_path / "policy" / "overrides.yaml"
    monkeypatch.setenv("LLM_KIT_MODEL_OVERRIDES_FILE", str(path))

    def write(**scopes):
        document = {"schema_version": 1, **scopes}
        path.parent.mkdir(exist_ok=True)
        path.write_text(yaml.safe_dump(document), encoding="utf-8")
        return document

    return path, write


def policy_module():
    return importlib.import_module("llm_kit.registry.model_overrides")


def entry(name, harness="codex", tier=3, family="gpt", spec=SPEC):
    return EndpointEntry(id=name, base_url=None, model=name + "-model", kind="harness",
                         harness=harness, tier=tier, family=family, conserve_usage=spec)


#: Raw readings as (remaining, window_remaining); the fixture turns each into a
#: verdict with the real pacing rule, so a reserve changes the outcome.
RAW = {"a": (.9, .5), "b": (0., .5), "c": (.2, .5)}
RESETS_AT = 2_000_000_000
WEEK = 7 * 86400


def verdict(raw, reserve=0):
    remaining, window = raw
    return usage_sources._verdict(
        "seven_day", (1 - remaining) * 100, RESETS_AT, WEEK, now=RESETS_AT - window * WEEK, reserve=reserve)


@pytest.fixture
def fleet(monkeypatch, tmp_path):
    entries = {"a": entry("a", "claude", family="other"), "b": entry("b"), "c": entry("c")}
    raw = dict(RAW)
    probes = []
    down = set()

    def check(items, **kwargs):
        probes.extend(items)
        return {name: Reachability("unreachable" if name in down else "reachable", "test", "")
                for name in items}

    def read(name, spec, *a):
        return verdict(raw[name], spec.reserve)

    monkeypatch.setattr(d, "check_many", check)
    monkeypatch.setattr(d, "pinned_evaluate", read)
    monkeypatch.setattr(d, "_fresh_reading", read)
    monkeypatch.setattr(s, "check_many", check)
    monkeypatch.setattr(s, "pinned_evaluate", read)
    monkeypatch.setattr(ub, "evaluate", lambda spec, harness, **kw: verdict(raw["a" if harness == "claude" else "b"], spec.reserve))
    monkeypatch.setattr(s, "load_model_config", lambda **kw: {})
    monkeypatch.setattr(s, "discover_model_entries", lambda **kw: SimpleNamespace(entries=entries))
    monkeypatch.setattr(ub, "VERDICT_CACHE", tmp_path / "verdicts.json")
    return SimpleNamespace(entries=entries, raw=raw, probes=probes, down=down)


def test_paths_missing_file_and_reads_create_nothing(policy_file, monkeypatch, tmp_path):
    module = policy_module()
    path, _ = policy_file
    policy = module.load_model_overrides()
    assert policy.path == path
    assert policy.resolve("b", "codex").to_json() == {"disabled": False, "reserve": 0}
    assert not path.parent.exists()
    from llm_kit.registry import user_paths
    monkeypatch.delenv("LLM_KIT_MODEL_OVERRIDES_FILE")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert user_paths.model_overrides_file() == tmp_path / ".config/llm-kit/model-overrides.yaml"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert module.load_model_overrides().path == tmp_path / "xdg/llm-kit/model-overrides.yaml"
    assert not (tmp_path / "xdg").exists()


def test_field_precedence_model_replaces_harness_field_by_field(policy_file):
    path, write = policy_file
    document = write(harnesses={"codex": {"reserve": 40, "disabled": True}},
                     models={"b": {"disabled": False}, "c": {"reserve": 12.5}})
    module = policy_module()
    assert not validate(formats.load_schema(formats.MODEL_OVERRIDES_V1), document)
    policy = module.load_model_overrides()
    assert policy.resolve("b", "codex").to_json() == {"disabled": False, "reserve": 40}
    assert policy.resolve("c", "codex").to_json() == {"disabled": True, "reserve": 12.5}
    assert policy.resolve("other", "codex").to_json() == {"disabled": True, "reserve": 40}
    assert policy.resolve("other", "claude").to_json() == {"disabled": False, "reserve": 0}
    assert policy.to_json({"b": entry("b")})["models"]["b"]["reserve"] == 40
    assert policy.to_json({})["path"] == str(path)


@pytest.mark.parametrize("value", [0, 40, 100, 0.5, 99.99])
def test_reserve_accepts_numbers_from_zero_to_one_hundred(policy_file, value):
    document = policy_file[1](models={"b": {"reserve": value}})
    assert not validate(formats.load_schema(formats.MODEL_OVERRIDES_V1), document)
    assert policy_module().load_model_overrides().resolve("b").reserve == value


@pytest.mark.parametrize("value", [-1, 100.5, 101, float("nan"), float("inf")])
def test_reserve_out_of_range_names_the_file_and_field(policy_file, value):
    path, write = policy_file
    write(models={"b": {"reserve": value}})
    with pytest.raises(ValueError, match=f"{path.name}.*models.b.reserve"):
        policy_module().load_model_overrides()


@pytest.mark.parametrize("document,needle", [(case["document"], case["error"]) for case in CASES["cases"]])
def test_invalid_policy_is_loud_and_matches_schema(policy_file, document, needle):
    path, _ = policy_file
    path.parent.mkdir()
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    module = policy_module()
    with pytest.raises(ValueError, match=needle):
        module.load_model_overrides()
    assert validate(formats.load_schema(formats.MODEL_OVERRIDES_V1), document)


@pytest.mark.parametrize("text", CASES["yaml_cases"])
def test_bad_yaml_is_loud(policy_file, text):
    path, _ = policy_file
    path.parent.mkdir()
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="model.overrides|schema_version"):
        policy_module().load_model_overrides()


def test_reset_mode_is_an_unknown_key_with_no_shim(policy_file):
    path, write = policy_file
    write(harnesses={"codex": {"reset_mode": True}})
    with pytest.raises(ValueError, match=r"harnesses.codex.*unknown keys.*reset_mode"):
        policy_module().load_model_overrides()


@pytest.mark.parametrize("caller", ["session", "process"])
def test_reserve_orders_by_effective_pace_and_text_shows_both_numbers(policy_file, fleet, caller):
    policy_file[1](harnesses={"codex": {"reserve": 10}})
    ranking = d.describe(["a", "b", "c"], entries=fleet.entries, caller=caller)
    assert [row.id for row in ranking.rendered_entries] == ["a", "c", "b"]
    assert ranking.default.id == "a"
    row = next(row for row in ranking.rendered_entries if row.id == "c")
    assert row.usable and row.pace == pytest.approx(.2)  # (20% - 10) / 50%
    assert "20% left (10% reserved), 50% of window   pace 20%" in row.status_text
    text = ranking.render()
    assert "Reset:" not in text and "reset available" not in text
    data = ranking.to_json()
    assert "reset_ids" not in data
    assert row.to_json()["reserve"] == 10 and row.to_json()["remaining"] == pytest.approx(.2)
    assert next(r for r in data["rendered_entries"] if r["id"] == "a")["reserve"] == 0


@pytest.mark.parametrize("caller", ["session", "process"])
def test_reserve_keeps_a_pool_usable_and_says_it_ranks_last(policy_file, fleet, caller):
    policy_file[1](harnesses={"codex": {"reserve": 40}})
    ranking = d.describe(["a", "b", "c"], entries=fleet.entries, caller=caller)
    assert ranking.default.id == "a"
    held = next(row for row in ranking.rendered_entries if row.id == "c")
    assert held.usable and held.held_by_reserve
    assert "20% left, below 40% reserve: preferred last" in held.status_text
    spent = next(row for row in ranking.rendered_entries if row.id == "b")
    assert not spent.usable and "reserved" not in spent.status_text  # truly empty, not held
    assert "20% left, below 40% reserve: preferred last" in ranking.render()


def test_model_reserve_replaces_harness_reserve_and_reselector_reloads(policy_file, fleet):
    write = policy_file[1]
    write(harnesses={"codex": {"reserve": 100}}, models={"c": {"reserve": 0}})
    selector = d.Reselector(["a", "b", "c"], caller="process", entries=fleet.entries)
    assert [row.id for row in selector.ranking().rendered_entries] == ["a", "c", "b"]
    assert selector.select().id == "a"
    write(harnesses={"claude": {"reserve": 100}})
    assert selector.select().id == "c"
    write(harnesses={"codex": {"disabled": True}, "claude": {"reserve": 100}})
    fallback = selector.select()
    assert fallback.id == "a" and fallback.held_by_reserve and fallback.usable


def test_disabled_is_never_probed_or_default_and_harness_floor(policy_file, fleet):
    policy_file[1](harnesses={"codex": {"disabled": True, "reserve": 40}})
    ranking = d.describe(["b", "a", "c"], entries=fleet.entries, caller="process")
    assert fleet.probes == ["a"] and ranking.default.id == "a"
    assert [row.id for row in ranking.rendered_entries] == ["a"]
    assert [row["id"] for row in ranking.to_json()["disabled"]] == ["b", "c"]
    assert all(row["disabled"] for row in ranking.to_json()["disabled"])
    with pytest.raises(d.NoUsableRoutingTarget) as caught:
        d.describe(["b", "c"], entries=fleet.entries, caller="process")
    assert [row.id for row in caught.value.dispositions] == ["b", "c"]
    assert "disabled by config" in str(caught.value)
    assert all(row["disabled"] for row in caught.value.to_json()["dispositions"])


def test_observed_halt_holds_pool_siblings_that_have_a_reserve_then_expires(policy_file, fleet, monkeypatch):
    policy_file[1](harnesses={"codex": {"reserve": 40}})
    monkeypatch.setenv("LLM_SCRIPTING_KIT_USAGE_SESSION", "override-test")
    monkeypatch.setattr(d, "pinned_evaluate", ub.pinned_evaluate)
    monkeypatch.setattr(s, "pinned_evaluate", ub.pinned_evaluate)
    ub.record_observed_halt("b", SPEC, entries=fleet.entries, now=100., resets_at=2_000_000_000)
    assert not validate(formats.load_schema(formats.USAGE_VERDICTS_V1), json.loads(ub.VERDICT_CACHE.read_text()))
    ranking = d.describe(["a", "b", "c"], entries=fleet.entries, caller="process")
    assert ranking.default.id == "a"
    halted = {row.id: row for row in ranking.rendered_entries if row.observed_halt}
    assert set(halted) == {"b", "c"} and all(not row.usable for row in halted.values())
    assert "out of quota until" in halted["c"].status_text and "reserved" not in halted["c"].status_text
    assert "b" not in fleet.probes and "c" not in fleet.probes
    fleet.entries["self"] = entry("self", tier=2)
    result = s.discover_seats("self")
    assert [row.endpoint for row in result.out_of_quota] == ["b", "c"]
    with pytest.raises(d.NoUsableRoutingTarget):
        d.describe(["b", "c"], entries=fleet.entries, caller="process")
    monkeypatch.setattr(ub.time, "time", lambda: 2_000_000_001.)
    fleet.raw["b"] = (.9, .5)
    assert d.describe(["b", "c"], entries=fleet.entries, caller="process").default.id == "b"


@pytest.mark.parametrize("disable_c", [True, False])
def test_seat_override_parity_relation_quota_tier_reserve(policy_file, fleet, disable_c):
    vector = json.loads((Path(__file__).resolve().parents[1] / "formats/model-overrides/seats-parity.json").read_text())
    fleet.entries.clear()
    fleet.entries["self"] = entry("self", tier=2)
    for row in vector["seats"]:
        fleet.entries[row["endpoint"]] = entry(
            row["endpoint"], row["harness"], row["tier"], "other" if row["relation"] == "BESIDE" else "gpt")
        fleet.raw[row["endpoint"]] = (row["remaining"], row["window_remaining"])
    policy = vector["policy"]
    if not disable_c:
        policy.pop("models")
    policy_file[1](**policy)
    result = s.discover_seats("self")
    assert {
        "seats": [row.endpoint for row in result.seats],
        "disabled": [row.endpoint for row in result.disabled],
        "out_of_quota": [row.endpoint for row in result.out_of_quota],
    } == vector["expected" if disable_c else "all_expected"]
    assert ("c" not in fleet.probes) == disable_c
    data = result.to_json()
    assert all(row["disabled"] for row in data["disabled"])
    peer = next(row for row in data["seats"] if row["endpoint"] == "peer")
    assert peer["reserve"] == 10 and peer["budget"]["remaining"] == pytest.approx(.2)
    assert peer["budget"]["reserve"] == 10


def test_seat_parity_a_larger_reserve_keeps_seats_usable_and_ranks_them_last(policy_file, fleet):
    vector = json.loads((Path(__file__).resolve().parents[1] / "formats/model-overrides/seats-parity.json").read_text())
    fleet.entries.clear()
    fleet.entries["self"] = entry("self", tier=2)
    for row in vector["seats"]:
        fleet.entries[row["endpoint"]] = entry(
            row["endpoint"], row["harness"], row["tier"], "other" if row["relation"] == "BESIDE" else "gpt")
        fleet.raw[row["endpoint"]] = (row["remaining"], row["window_remaining"])
    policy_file[1](harnesses={"codex": {"reserve": vector["held"]["reserve"]}})
    result = s.discover_seats("self")
    assert {
        "seats": [row.endpoint for row in result.seats],
        "out_of_quota": [row.endpoint for row in result.out_of_quota],
    } == vector["held"]["expected"]


def test_cli_overrides_describe_and_seats_show_policy(policy_file, fleet, monkeypatch, capsys):
    path, write = policy_file
    write(harnesses={"codex": {"reserve": 40}}, models={"c": {"disabled": True}})
    fleet.entries["self"] = entry("self", tier=2)
    monkeypatch.setattr(cli, "discover_model_entries", lambda **kw: SimpleNamespace(entries=fleet.entries))
    monkeypatch.setattr(cli, "describe", lambda ids, **kw: d.describe(ids, caller="session", entries=fleet.entries))
    assert cli.run(["overrides"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["path"] == str(path) and data["models"]["b"]["reserve"] == 40
    assert data["models"]["c"]["disabled"] and data["models"]["a"]["reserve"] == 0
    assert cli.run(["describe", "a", "b", "--caller", "session", "--json"]) == 0
    rows = {row["id"]: row for row in json.loads(capsys.readouterr().out)["rendered_entries"]}
    assert rows["b"]["reserve"] == 40 and rows["a"]["reserve"] == 0
    assert cli.run(["seats", "--self", "self"]) == 0
    text = capsys.readouterr().out
    assert "out of quota" in text and "b" in text and "reset available" not in text
    assert "c" in text and "disabled by config" in text


def test_public_surface_documents_new_api(policy_file):
    module = policy_module()
    package = Path(__file__).resolve().parents[2] / "packages/katsoft-llm-kit"
    surface = json.loads((package / "public-surface.json").read_text())
    names = {row["name"] for row in surface["entries"] if row["status"] == "public"}
    assert module.__name__ in surface["covers"]
    assert {f"{module.__name__}.{name}" for name in module.__all__} == {
        name for name in names if name.startswith(module.__name__ + ".")}
    for name in module.__all__:
        assert getattr(module, name).__doc__


def test_a_legacy_observed_halt_pin_still_holds_with_a_reserve(policy_file, fleet, monkeypatch):
    policy_file[1](harnesses={"codex": {"reserve": 40}})
    monkeypatch.setenv("LLM_SCRIPTING_KIT_USAGE_SESSION", "override-test")
    ub.record_observed_halt("b", SPEC, entries=fleet.entries, resets_at=2_000_000_000)
    path = ub.VERDICT_CACHE
    data = json.loads(path.read_text())
    for value in data["verdicts"].values():
        value["budget"].pop("observed_halt", None)
    assert not validate(formats.load_schema(formats.USAGE_VERDICTS_V1), data)
    path.write_text(json.dumps(data))
    monkeypatch.setattr(d, "pinned_evaluate", ub.pinned_evaluate)
    fleet.raw["b"] = (.9, .5)  # the live reading is fine; only the halt blocks it
    assert d.describe(["a", "b", "c"], entries=fleet.entries, caller="process").default.id == "a"
