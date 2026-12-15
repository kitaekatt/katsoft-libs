"""Desktop-host Claude usage takes precedence when explicitly supplied.

Run: ``uv run --offline --extra dev pytest tests/llm-kit/test_claude_host_usage.py -q``.

Triggers: host usage parsing, window selection, host precedence, and the
``models describe --claude-usage`` input contract.
"""
from __future__ import annotations

import json

import pytest

from llm_kit.adapters import usage_sources
from llm_kit.adapters.harness_auth import HarnessAuth, SUBSCRIPTION
from llm_kit.cli import models as models_cli
from llm_kit.dispatch import declaration
from llm_kit.registry.conserve import (
    POOL_MODEL_SCOPED,
    STATUS_NO_DATA,
    ConserveSpec,
)
from llm_kit.registry.model_endpoints import EndpointEntry
from llm_kit.dispatch.reachability import Reachability
from llm_kit.schema import formats
from llm_kit.schema.json_schema import validate


NOW = 1_797_000_000


@pytest.fixture(autouse=True)
def clear_host_usage():
    usage_sources.use_host_claude_usage(None)
    yield
    usage_sources.use_host_claude_usage(None)


def host_plan(*windows: dict, status: str = "ok", note: str | None = None) -> dict:
    return {"status": status, "plan": "Ultra", "windows": list(windows), "note": note}


def weekly(percent: float = 18, *, label: str = "Weekly \u00b7 all models", resets: int = NOW + 5 * 86400) -> dict:
    return {"label": label, "percentUsed": percent, "resetsAt": resets}


def test_host_plan_returns_desktop_weekly_reading():
    usage = usage_sources.parse_host_plan_usage(host_plan(weekly()))
    usage_sources.use_host_claude_usage(usage)

    reading = usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=NOW)

    assert reading.remaining == pytest.approx(0.82)
    assert "desktop account" in reading.detail
    assert "seven_day" in reading.detail


def test_unknown_label_is_ignored_even_when_its_window_shape_is_unknown():
    usage = usage_sources.parse_host_plan_usage(host_plan({"label": "Future window type"}))

    assert dict(usage.windows) == {}


def test_five_hour_window_binds_when_its_pace_is_worse(monkeypatch):
    usage = usage_sources.parse_host_plan_usage(host_plan(
        weekly(),
        {"label": "5-hour window", "percentUsed": 86, "resetsAt": NOW + 9000},
    ))
    usage_sources.use_host_claude_usage(usage)

    reading = usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=NOW)

    assert reading.pool == "seven_day"
    assert "five_hour" in reading.detail
    assert reading.remaining == pytest.approx(0.14)


def test_model_scoped_spec_also_considers_matching_model_weekly_window():
    usage = usage_sources.parse_host_plan_usage(host_plan(
        weekly(),
        weekly(92, label="Weekly \u00b7 Fable", resets=NOW + 3 * 86400),
    ))
    usage_sources.use_host_claude_usage(usage)

    reading = usage_sources.read_claude_pool(
        ConserveSpec(POOL_MODEL_SCOPED, display_name="Fable"), now=NOW
    )

    assert "Fable" in reading.detail
    assert reading.remaining == pytest.approx(0.08)


@pytest.mark.parametrize("window", [
    {"label": "Weekly \u00b7 all models", "resetsAt": NOW + 1},
    {"label": "Weekly \u00b7 all models", "percentUsed": 20},
])
def test_unavailable_status_preserves_note_and_malformed_recognized_window_raises(window):
    unavailable = usage_sources.parse_host_plan_usage(
        {"status": "unavailable", "plan": "Ultra", "note": "session disconnected"}
    )
    usage_sources.use_host_claude_usage(unavailable)
    reading = usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=NOW)
    assert reading.status == STATUS_NO_DATA
    assert "session disconnected" in reading.detail

    with pytest.raises(ValueError):
        usage_sources.parse_host_plan_usage(host_plan(window))


def test_missing_status_is_a_value_error():
    with pytest.raises(ValueError, match="status"):
        usage_sources.parse_host_plan_usage({"plan": "Ultra", "windows": []})


@pytest.mark.parametrize("whole_result", [False, True])
def test_describe_cli_accepts_plan_or_get_usage_result(monkeypatch, tmp_path, capsys, whole_result):
    plan = host_plan(weekly())
    payload = {"plan": plan} if whole_result else plan
    assert validate(formats.load_schema(formats.CLAUDE_HOST_USAGE_V1), payload) == ()
    usage_file = tmp_path / "usage.json"
    usage_file.write_text(json.dumps(payload), encoding="utf-8")

    class Ranking:
        def render(self):
            return "ranking"

    def fake_describe(*_args, **_kwargs):
        reading = usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=NOW)
        assert reading.remaining == pytest.approx(0.82)
        return Ranking()

    monkeypatch.setattr(models_cli, "describe", fake_describe)
    assert models_cli.run(["describe", "sonnet", "--claude-usage", str(usage_file)]) == 0
    assert capsys.readouterr().out == "ranking\n"


def test_describe_cli_rejects_bad_usage_file(tmp_path, capsys):
    usage_file = tmp_path / "bad.json"
    usage_file.write_text(
        '{"status":"ok","plan":"Ultra","windows":[{"label":"Weekly \\u00b7 all models"}]}',
        encoding="utf-8",
    )

    assert models_cli.run(["describe", "sonnet", "--claude-usage", str(usage_file)]) != 0
    assert "percentUsed" in capsys.readouterr().err


def test_describe_ranking_pace_uses_host_remaining_fraction(monkeypatch):
    usage_sources.use_host_claude_usage(
        usage_sources.parse_host_plan_usage(host_plan(weekly()))
    )
    entry = EndpointEntry(
        id="sonnet", base_url=None, model="sonnet", kind="harness", harness="claude",
        conserve_usage=ConserveSpec("seven_day"),
    )
    host_reading = usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=NOW)
    monkeypatch.setattr(declaration, "pinned_evaluate", lambda *_args: host_reading)
    monkeypatch.setattr(declaration, "_fresh_reading", lambda *_args: usage_sources.read_claude_pool(
        ConserveSpec("seven_day"), now=NOW
    ))
    ranking = declaration.describe(
        ["sonnet"], entries={"sonnet": entry}, caller="process",
        reachability_cache={"sonnet": Reachability("reachable", "test", "reachable")},
        harness_auth={"claude": HarnessAuth(SUBSCRIPTION, "desktop account")},
    )

    assert ranking.rendered_entries[0].pace == pytest.approx(0.82 / (5 / 7))
    assert "82% left" in ranking.render()
    assert "3% left" not in ranking.render()

