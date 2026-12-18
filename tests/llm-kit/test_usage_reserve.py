"""Usage reserve preference across every window. Run: uv run --extra dev pytest tests/llm-kit/test_usage_reserve.py.

Triggers: changes to the ``reserve`` override, window pacing, declaration ranking,
seat discovery, or the pinned verdict cache.
Every reading comes from a real host or rollout payload, so the reserve is
applied by the readers and pacing code under test, never by a patched seam.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from llm_kit.adapters import usage_sources
from llm_kit.adapters.harness_auth import SUBSCRIPTION, HarnessAuth
from llm_kit.cli import models as cli
from llm_kit.dispatch import declaration as d, seats as s, usage_budget as ub
from llm_kit.dispatch.reachability import Reachability
from llm_kit.registry.conserve import (
    STATUS_AVAILABLE,
    STATUS_OUT_OF_QUOTA,
    STATUS_UNDER_QUOTA,
    Budget,
    ConserveSpec,
)
from llm_kit.registry.model_endpoints import EndpointEntry
from llm_kit.schema import formats
from llm_kit.schema.json_schema import validate

NOW = 1_797_000_000
HOUR, DAY = 3600, 86400
SPEC = ConserveSpec("seven_day")


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """No ambient session pin, host reading, codex rollout or verdict cache."""
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.delenv("LLM_SCRIPTING_KIT_USAGE_SESSION", raising=False)
    monkeypatch.setattr(ub, "VERDICT_CACHE", tmp_path / "verdicts.json")
    monkeypatch.setattr(usage_sources, "CODEX_SESSIONS_DIR", tmp_path / "codex-sessions")
    usage_sources.use_host_claude_usage(None)
    yield
    usage_sources.use_host_claude_usage(None)


@pytest.fixture
def policy(tmp_path, monkeypatch):
    path = tmp_path / "policy.yaml"
    monkeypatch.setenv("LLM_KIT_MODEL_OVERRIDES_FILE", str(path))

    def write(**scopes):
        path.write_text(yaml.safe_dump({"schema_version": 1, **scopes}), encoding="utf-8")

    return write


def window(label: str, used: float, window_left: float, length: float, base: float) -> dict:
    return {"label": label, "percentUsed": used, "resetsAt": int(base + window_left * length)}


def host(*windows: dict) -> None:
    usage_sources.use_host_claude_usage(usage_sources.parse_host_plan_usage(
        {"status": "ok", "plan": "Max", "windows": list(windows), "note": None}))


def weekly(used: float, window_left: float, base: float = NOW) -> dict:
    return window("Weekly · all models", used, window_left, 7 * DAY, base)


def five_hour(used: float, window_left: float, base: float = NOW) -> dict:
    return window("Current session (5-hour)", used, window_left, 5 * HOUR, base)


def write_codex(tmp_path: Path, used: float, window_left: float, base: float) -> None:
    root = tmp_path / "codex-sessions"
    root.mkdir(exist_ok=True)
    event = {"timestamp": int(base), "payload": {"rate_limits": {"primary": {
        "used_percent": used, "window_minutes": 10080,
        "resets_at": int(base + window_left * 7 * DAY)}}}}
    (root / "rollout.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")


def spec_with(reserve: float) -> ConserveSpec:
    return ConserveSpec("seven_day", reserve=reserve)


# --- readers: every window loses the reserve before pace and usability ----------

def test_reserve_zero_reads_exactly_as_before():
    host(weekly(20, .65))
    reading = usage_sources.read_claude_pool(SPEC, now=NOW)
    assert reading.remaining == pytest.approx(.8) and reading.reserve == 0
    assert reading.status == STATUS_AVAILABLE and "reserve" not in reading.to_json()


def test_effective_left_decides_status_and_keeps_actual_remaining():
    host(weekly(20, .65))
    reading = usage_sources.read_claude_pool(spec_with(40), now=NOW)
    assert reading.remaining == pytest.approx(.8) and reading.window_remaining == pytest.approx(.65)
    assert reading.reserve == 40 and reading.effective_remaining == pytest.approx(.4)
    assert reading.status == STATUS_UNDER_QUOTA  # 40% effective < 65% of window
    assert not reading.held_by_reserve and reading.to_json()["reserve"] == 40


def test_reserve_holding_all_remaining_quota_stays_usable_and_says_so():
    host(weekly(65, .5))
    reading = usage_sources.read_claude_pool(spec_with(40), now=NOW)
    assert reading.status == STATUS_UNDER_QUOTA and reading.usable and reading.held_by_reserve
    assert reading.remaining == pytest.approx(.35) and reading.effective_remaining == 0
    assert "below 40% reserve: preferred last" in reading.detail


def test_exact_reserve_boundary_is_held_in_reading_and_routing(tmp_path, policy):
    now = time.time()
    host(weekly(70, 100 / (7 * DAY), now))  # Exactly 30% left at a 30% reserve.
    policy(harnesses={"claude": {"reserve": 30}})

    reading = usage_sources.read_claude_pool(spec_with(30), now=now)
    assert reading.remaining == pytest.approx(.3)
    assert reading.usable and reading.held_by_reserve

    row = rank(["claude-e"]).rendered_entries[0]
    assert row.usable and row.held_by_reserve
    assert "below 30% reserve: preferred last" in row.status_text


def test_a_truly_empty_pool_is_not_called_held_by_the_reserve():
    host(weekly(100, .5))
    reading = usage_sources.read_claude_pool(spec_with(40), now=NOW)
    assert reading.status == STATUS_OUT_OF_QUOTA and not reading.held_by_reserve


def test_reserve_100_holds_everything():
    host(weekly(0, 1.0), five_hour(0, 1.0))
    reading = usage_sources.read_claude_pool(spec_with(100), now=NOW)
    assert reading.status == STATUS_UNDER_QUOTA and reading.usable and reading.held_by_reserve


def test_the_binding_window_is_the_one_closest_to_running_out_after_the_reserve():
    # Five-hour: 50% left at 50% of window (pace 1.0). Weekly: 60% left at 90% (pace .67).
    host(five_hour(50, .5), weekly(40, .9))
    plain = usage_sources.read_claude_pool(SPEC, now=NOW)
    assert plain.window_remaining == pytest.approx(.9)  # weekly binds
    reserved = usage_sources.read_claude_pool(spec_with(40), now=NOW)
    # After 40 points: five-hour 10/50 = .20, weekly 20/90 = .22, so five-hour binds.
    assert reserved.window_remaining == pytest.approx(.5)
    assert reserved.remaining == pytest.approx(.5) and "five_hour" in reserved.detail


def test_one_window_held_by_the_reserve_keeps_the_entry_usable():
    host(five_hour(10, .9), weekly(70, .5))  # weekly 30% left; reserve 40 holds it
    reading = usage_sources.read_claude_pool(spec_with(40), now=NOW)
    assert reading.status == STATUS_UNDER_QUOTA and reading.usable and reading.held_by_reserve
    assert "seven_day" in reading.detail


def test_the_reserve_applies_to_a_per_model_window():
    host(window("Weekly · Fable", 70, .5, 7 * DAY, NOW), weekly(0, .5))
    spec = ConserveSpec("model_scoped", display_name="Fable", reserve=40)
    reading = usage_sources.read_claude_pool(spec, now=NOW)
    assert reading.held_by_reserve and reading.remaining == pytest.approx(.3)


def test_codex_window_loses_the_reserve_too(tmp_path):
    write_codex(tmp_path, 20, .65, NOW)
    reading = usage_sources.read_codex_pool(spec_with(40), now=NOW)
    assert reading.remaining == pytest.approx(.8) and reading.status == STATUS_UNDER_QUOTA
    write_codex(tmp_path, 65, .5, NOW)
    held = usage_sources.read_codex_pool(spec_with(40), now=NOW)
    assert held.held_by_reserve and "below 40% reserve: preferred last" in held.detail


# --- declaration ranking ----------------------------------------------------------

def entries():
    return {
        "claude-e": EndpointEntry(id="claude-e", base_url=None, model="c", kind="harness",
                                  harness="claude", conserve_usage=SPEC),
        "codex-e": EndpointEntry(id="codex-e", base_url=None, model="x", kind="harness",
                                 harness="codex", conserve_usage=SPEC),
        "plain": EndpointEntry(id="plain", base_url=None, model="p", kind="harness", harness="claude"),
    }


def rank(names, caller="process", **kwargs):
    rows = entries()
    return d.describe(
        names, entries=rows, caller=caller,
        reachability_cache={n: Reachability("reachable", "test", "") for n in rows},
        harness_auth={"claude": HarnessAuth(SUBSCRIPTION, "t"), "codex": HarnessAuth(SUBSCRIPTION, "t")},
        **kwargs,
    )


def fresh_windows(tmp_path):
    """Both subscriptions fully reset: 100% left at 100% of the window.

    The reset sits a minute past a full window, which the reader clamps to
    exactly 100%, so the two paces tie without clock jitter."""
    now = time.time() + 60
    host(weekly(0, 1.0, now))
    write_codex(tmp_path, 0, 1.0, now)


@pytest.mark.parametrize("caller", ["process", "session"])
def test_worked_example_codex_ranks_first_when_claude_reserves_forty(tmp_path, policy, caller):
    fresh_windows(tmp_path)
    policy(harnesses={"claude": {"reserve": 40}})
    ranking = rank(["claude-e", "codex-e"], caller=caller)
    claude = next(r for r in ranking.rendered_entries if r.id == "claude-e")
    codex = next(r for r in ranking.rendered_entries if r.id == "codex-e")
    assert [r.id for r in ranking.rendered_entries] == ["codex-e", "claude-e"]
    assert ranking.default.id == "codex-e"
    assert claude.pace == pytest.approx(.6, abs=.01) and codex.pace == pytest.approx(1.0, abs=.01)
    assert claude.usable and claude.remaining == pytest.approx(1.0)
    assert "100% left (40% reserved), 100% of window   pace 60%" in claude.status_text


def test_without_a_reserve_the_same_fleet_keeps_declaration_order(tmp_path):
    fresh_windows(tmp_path)
    ranking = rank(["claude-e", "codex-e"])
    assert [r.id for r in ranking.rendered_entries] == ["claude-e", "codex-e"]
    assert "reserved" not in ranking.render()


def test_status_shows_both_numbers_and_pace_on_the_effective_share(tmp_path, policy):
    now = time.time()
    host(weekly(20, .65, now))
    write_codex(tmp_path, 0, 1.0, now)
    policy(models={"claude-e": {"reserve": 40}})
    row = next(r for r in rank(["claude-e", "codex-e"]).rendered_entries if r.id == "claude-e")
    assert "80% left (40% reserved), 65% of window   pace 62%" in row.status_text


def test_a_window_about_to_reset_still_frees_quota_the_reserve_does_not_hold(tmp_path, policy):
    now = time.time()
    host(weekly(20, .001, now))  # 80% left, window nearly over; 40 reserved leaves 40
    write_codex(tmp_path, 0, 1.0, now)
    policy(harnesses={"claude": {"reserve": 40}})
    ranking = rank(["claude-e", "codex-e"])
    claude = next(r for r in ranking.rendered_entries if r.id == "claude-e")
    assert claude.usable and claude.pace is None and claude.pace_note == "about to reset"
    assert ranking.default.id == "claude-e"


def test_reserved_entry_ranks_after_an_unreserved_usable_entry(tmp_path, policy):
    now = time.time()
    host(weekly(80, .65, now))  # 20% left, below Claude's 40% reserve
    write_codex(tmp_path, 0, 1.0, now)
    policy(harnesses={"claude": {"reserve": 40}})
    ranking = rank(["claude-e", "codex-e"])

    assert [row.id for row in ranking.rendered_entries] == ["codex-e", "claude-e"]
    assert ranking.default.id == "codex-e"
    claude = next(row for row in ranking.rendered_entries if row.id == "claude-e")
    assert claude.usable and claude.held_by_reserve
    assert "20% left, below 40% reserve: preferred last" in claude.status_text


def test_reserved_entry_is_the_usable_default_when_codex_is_out_of_quota(tmp_path, policy):
    now = time.time()
    host(weekly(80, .65, now))
    write_codex(tmp_path, 100, .5, now)
    policy(harnesses={"claude": {"reserve": 40}})
    ranking = rank(["claude-e", "codex-e"])

    assert ranking.default.id == "claude-e"
    claude = next(row for row in ranking.rendered_entries if row.id == "claude-e")
    assert claude.usable and claude.default and claude.held_by_reserve
    with pytest.raises(d.NoUsableRoutingTarget):
        rank(["codex-e"])


def test_zero_actual_quota_remains_unusable_with_a_reserve(tmp_path, policy):
    now = time.time()
    host(weekly(100, .5, now))  # Actual remaining is 0%, independent of the reserve.
    write_codex(tmp_path, 100, .5, now)
    policy(harnesses={"claude": {"reserve": 40}})
    with pytest.raises(d.NoUsableRoutingTarget) as caught:
        rank(["claude-e"])
    assert "out-of-quota" in str(caught.value)


def test_held_entry_renders_as_usable_and_preferred_last(tmp_path, policy):
    now = time.time()
    host(weekly(65, .5, now))
    write_codex(tmp_path, 0, 1.0, now)
    policy(harnesses={"claude": {"reserve": 40}})
    ranking = rank(["claude-e", "codex-e"])
    held = next(r for r in ranking.rendered_entries if r.id == "claude-e")
    assert held.usable and held.held_by_reserve
    assert "35% left, below 40% reserve: preferred last" in held.status_text
    assert ranking.default.id == "codex-e"
    row = held.to_json()
    assert row["reserve"] == 40 and row["remaining"] == pytest.approx(.35) and row["usable"] is True


def test_unpaced_entries_ignore_the_reserve(tmp_path, policy):
    fresh_windows(tmp_path)
    policy(harnesses={"claude": {"reserve": 100}})
    ranking = rank(["plain"])
    assert ranking.default.id == "plain" and ranking.default.pace is None
    assert "n/a (unpaced)" in ranking.default.status_text and "reserved" not in ranking.default.status_text


def test_model_reserve_replaces_harness_reserve(tmp_path, policy):
    fresh_windows(tmp_path)
    policy(harnesses={"claude": {"reserve": 100}}, models={"claude-e": {"reserve": 0}})
    ranking = rank(["claude-e", "codex-e"])
    assert [r.id for r in ranking.rendered_entries] == ["claude-e", "codex-e"]


def test_reset_mode_and_reset_text_are_gone(tmp_path, policy):
    fresh_windows(tmp_path)
    policy(harnesses={"claude": {"reserve": 40}})
    ranking = rank(["claude-e", "codex-e"])
    text = ranking.render() + json.dumps(ranking.to_json())
    for gone in ("reset available", "reset_mode", "reset_ids", "Reset:", "reset entry"):
        assert gone not in text
    assert not hasattr(ranking, "reset_ids")
    assert "reserve" in ranking.to_json()["rendered_entries"][0]


# --- pinned verdict ----------------------------------------------------------------

def test_a_pin_is_recomputed_when_the_reserve_changes(monkeypatch):
    monkeypatch.setenv("LLM_SCRIPTING_KIT_USAGE_SESSION", "reserve-test")
    now = time.time()
    host(weekly(65, .5, now))
    open_reading = ub.pinned_evaluate("e", SPEC, "claude")
    assert open_reading.status == STATUS_UNDER_QUOTA  # 35% left, 50% of window
    held = ub.pinned_evaluate("e", spec_with(40), "claude")
    assert held.status == STATUS_UNDER_QUOTA and held.usable and held.held_by_reserve
    again = ub.pinned_evaluate("e", spec_with(40), "claude")
    assert again.held_by_reserve and again.reserve == 40
    assert not validate(formats.load_schema(formats.USAGE_VERDICTS_V1),
                        json.loads(ub.VERDICT_CACHE.read_text()))


def test_legacy_reserve_exhaustion_pin_does_not_block_routing_or_consult(
    tmp_path, policy, monkeypatch,
):
    """A 2.0.1 reserve-only block is stale even with the same session and reserve."""
    session = "upgrade-session"
    monkeypatch.setenv("LLM_SCRIPTING_KIT_USAGE_SESSION", session)
    now = time.time()
    host(weekly(65, .5, now))  # 35% actual quota remains under a 40% reserve.
    policy(harnesses={"claude": {"reserve": 40}})

    def write_legacy_pin():
        ub.VERDICT_CACHE.write_text(json.dumps({
            "session_key": session,
            "verdicts": {
                "claude-e": {
                    "spec": {"pool": "seven_day", "reserve": 40},
                    "budget": {
                        "status": STATUS_OUT_OF_QUOTA,
                        "pool": "seven_day",
                        "detail": "seven_day: 40% held, 35% left",
                        "remaining": .35,
                        "window_remaining": .5,
                        "resets_at": now + 6 * DAY,
                        "reserve": 40,
                    },
                },
            },
        }), encoding="utf-8")

    write_legacy_pin()
    ranked = rank(["claude-e"])
    claude = ranked.rendered_entries[0]
    assert claude.usable and ranked.default.id == "claude-e"
    assert claude.remaining == pytest.approx(.35) and claude.held_by_reserve

    # Reintroduce the old record so the consult path must independently reject it.
    write_legacy_pin()
    rows = {
        "self": EndpointEntry(id="self", base_url=None, model="s", kind="harness", harness="codex",
                              tier=2, family="gpt", conserve_usage=None),
        "claude-e": EndpointEntry(id="claude-e", base_url=None, model="c", kind="harness",
                                  harness="claude", tier=4, family="claude",
                                  conserve_usage=SPEC),
    }
    monkeypatch.setattr(s, "load_model_config", lambda **kw: {})
    monkeypatch.setattr(s, "discover_model_entries", lambda **kw: SimpleNamespace(entries=rows))
    monkeypatch.setattr(s, "check_many", lambda items, **kw: {
        name: Reachability("reachable", "t", "") for name in items
    })
    consulted = s.discover_seats("self")
    assert not consulted.out_of_quota
    assert [seat.endpoint for seat in consulted.seats] == ["claude-e"]


def test_an_observed_halt_still_blocks_an_entry_that_has_a_reserve(monkeypatch):
    monkeypatch.setenv("LLM_SCRIPTING_KIT_USAGE_SESSION", "reserve-test")
    host(weekly(0, 1.0, time.time()))
    ub.record_observed_halt("e", SPEC, resets_at=int(time.time()) + 1000)
    blocked = ub.pinned_evaluate("e", spec_with(40), "claude")
    assert blocked.observed_halt and blocked.status == STATUS_OUT_OF_QUOTA


# --- seats and CLI ------------------------------------------------------------------

def test_seats_keep_a_reserved_seat_and_rank_it_last(tmp_path, policy, monkeypatch, capsys):
    now = time.time()
    host(weekly(65, .5, now))
    write_codex(tmp_path, 0, 1.0, now)
    policy(harnesses={"claude": {"reserve": 40}})
    rows = {
        "self": EndpointEntry(id="self", base_url=None, model="s", kind="harness", harness="codex",
                              tier=2, family="gpt", conserve_usage=None),
        "top": EndpointEntry(id="top", base_url=None, model="t", kind="harness", harness="claude",
                             tier=4, family="claude", conserve_usage=SPEC),
        "peer": EndpointEntry(id="peer", base_url=None, model="p", kind="harness", harness="codex",
                              tier=4, family="gpt", conserve_usage=SPEC),
    }
    monkeypatch.setattr(s, "load_model_config", lambda **kw: {})
    monkeypatch.setattr(s, "discover_model_entries", lambda **kw: SimpleNamespace(entries=rows))
    monkeypatch.setattr(cli, "discover_model_entries", lambda **kw: SimpleNamespace(entries=rows))
    monkeypatch.setattr(s, "check_many", lambda items, **kw: {n: Reachability("reachable", "t", "") for n in items})
    result = s.discover_seats("self")
    assert [row.endpoint for row in result.seats] == ["peer", "top"]
    assert not result.out_of_quota
    held = result.seats[-1]
    assert held.reserve == 40 and held.budget.held_by_reserve
    assert "below 40% reserve: preferred last" in held.budget.detail
    assert cli.run(["seats", "--self", "self"]) == 0
    text = capsys.readouterr().out
    assert "top" in text and "below 40% reserve: preferred last" in text and "reset available" not in text
