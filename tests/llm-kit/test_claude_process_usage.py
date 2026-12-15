"""Claude process usage is refreshed from the selected Claude login.

Run: ``uv run --offline --extra dev pytest tests/llm-kit/test_claude_process_usage.py -q``.

Triggers: process account selection, refresh provenance, throttle-only cache,
window pacing and model-scoped weekly limits. All config and cache files stay
under pytest temporary directories; subprocess calls are stubbed.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from llm_kit.adapters import usage_sources
from llm_kit.registry.conserve import POOL_MODEL_SCOPED, STATUS_NO_DATA, ConserveSpec
from llm_kit.schema import formats
from llm_kit.schema.json_schema import validate


T0 = 1_800_000_000.0


@pytest.fixture(autouse=True)
def process_paths(monkeypatch, tmp_path):
    usage_sources.use_host_claude_usage(None)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("CLAUDE_BOOTSTRAP_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setattr(usage_sources.time, "time", lambda: T0)
    yield
    usage_sources.use_host_claude_usage(None)


def payload(*, weekly=18, five_hour=None, scoped=None, fetched_at=T0):
    windows = {
        "five_hour": five_hour,
        "seven_day": {"utilization": weekly, "resets_at": int(T0 + 5 * 86400)},
    }
    return {
        "cachedUsageUtilization": {
            "fetchedAtMs": int(fetched_at * 1000),
            "accountUuid": "process-account",
            "utilization": windows,
            "limits": ([{
                "kind": "weekly_scoped", "group": "weekly", "percent": scoped,
                "resets_at": int(T0 + 3 * 86400),
                "scope": {"model": {"display_name": "Fable"}}, "is_active": True,
            }] if scoped is not None else []),
        }
    }


def install_run(monkeypatch, tmp_path, result_payload, *, returncode=0, calls=None):
    config = tmp_path / "config" / ".claude.json"
    config.parent.mkdir(parents=True, exist_ok=True)

    def run(argv, *, timeout, env, capture_output, text, check):
        assert argv == ["claude", "--setting-sources", "", "--strict-mcp-config",
                        "--mcp-config", '{"mcpServers":{}}', "-p", "/usage",
                        "--output-format", "json"]
        assert timeout == 60
        assert "CLAUDECODE" not in env
        if calls is not None:
            calls.append(argv)
        if result_payload is not None:
            config.write_text(json.dumps(result_payload), encoding="utf-8")
        return subprocess.CompletedProcess(argv, returncode, stdout='{"local_command":"usage"}', stderr="auth failed" if returncode else "")

    monkeypatch.setattr(usage_sources.subprocess, "run", run)


def test_process_caller_uses_live_login_instead_of_statusline_three_percent(monkeypatch, tmp_path):
    statusline = tmp_path / "statusline.json"
    statusline.write_text('{"rate_limits":{"seven_day":{"utilization":3}}}', encoding="utf-8")
    install_run(monkeypatch, tmp_path, payload())
    original_read_text = Path.read_text

    def guarded_read_text(path, *args, **kwargs):
        assert path != statusline
        return original_read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", guarded_read_text)

    reading = usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=T0)

    assert reading.remaining == pytest.approx(0.82)
    assert reading.pool == "seven_day"


def test_live_five_hour_window_binds_when_its_pace_is_worse(monkeypatch, tmp_path):
    five = {"utilization": 86, "resets_at": int(T0 + 9000)}
    install_run(monkeypatch, tmp_path, payload(five_hour=five))

    reading = usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=T0)

    assert reading.remaining == pytest.approx(0.14)
    assert "five_hour" in reading.detail


def test_failed_refresh_does_not_use_an_older_throttle_cache(monkeypatch, tmp_path):
    install_run(monkeypatch, tmp_path, payload())
    assert usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=T0).remaining == pytest.approx(0.82)
    monkeypatch.setattr(usage_sources.time, "time", lambda: T0 + 121)
    install_run(monkeypatch, tmp_path, None, returncode=1)

    reading = usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=T0 + 121)

    assert reading.status == STATUS_NO_DATA
    assert "auth failed" in reading.detail
    assert reading.remaining is None


def test_cache_provenance_must_be_from_this_run(monkeypatch, tmp_path):
    install_run(monkeypatch, tmp_path, payload(fetched_at=T0 - 1))

    reading = usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=T0)

    assert reading.status == STATUS_NO_DATA
    assert "fetchedAtMs" in reading.detail


def test_second_read_within_throttle_spawns_nothing(monkeypatch, tmp_path):
    calls = []
    install_run(monkeypatch, tmp_path, payload(), calls=calls)
    first = usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=T0)
    monkeypatch.setattr(usage_sources.time, "time", lambda: T0 + 30)
    second = usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=T0 + 30)

    assert len(calls) == 1
    assert first.remaining == second.remaining == pytest.approx(0.82)
    cache = json.loads(usage_sources._claude_process_cache_path().read_text(encoding="utf-8"))
    assert validate(formats.load_schema(formats.CLAUDE_PROCESS_USAGE_CACHE_V1), cache) == ()


def test_cache_for_previous_account_is_not_served(monkeypatch, tmp_path):
    calls = []
    install_run(monkeypatch, tmp_path, payload(), calls=calls)
    usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=T0)

    config = tmp_path / "config" / ".claude.json"
    changed = payload()
    changed["cachedUsageUtilization"]["accountUuid"] = "account-b"
    config.write_text(json.dumps(changed), encoding="utf-8")
    monkeypatch.setattr(usage_sources.time, "time", lambda: T0 + 30)
    install_run(monkeypatch, tmp_path, changed, calls=calls)

    usage_sources.read_claude_pool(ConserveSpec("seven_day"), now=T0 + 30)

    assert len(calls) == 2


def test_model_scoped_fable_limit_is_used(monkeypatch, tmp_path):
    install_run(monkeypatch, tmp_path, payload(scoped=92))

    reading = usage_sources.read_claude_pool(
        ConserveSpec(POOL_MODEL_SCOPED, display_name="Fable"), now=T0
    )

    assert reading.remaining == pytest.approx(0.08)
    assert "Fable" in reading.detail
