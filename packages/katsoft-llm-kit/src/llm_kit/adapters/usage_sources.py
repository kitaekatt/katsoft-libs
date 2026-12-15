"""Raw Claude and Codex usage readers.

The file-reading half of the legacy ``usage_budget`` module: it reads the two
usage sources written by the host or harness and returns a
:class:`~llm_kit.registry.conserve.Budget` verdict for one pool. Nothing here
authenticates and nothing reads a credential.

- **claude** -- ``claude -p /usage`` refreshes Claude Code's structured usage
  cache for the process caller's login. The desktop host may supply its own
  reading explicitly.
- **codex** -- the newest session rollout under ``~/.codex/sessions/``, whose
  ``token_count`` events carry a ``rate_limits`` object with ``used_percent``,
  ``window_minutes`` and ``resets_at``.

FAIL OPEN: a pool that is missing, malformed, or from a window that has already
reset yields ``STATUS_NO_DATA``. The pacing policy (harness dispatch, session
pinning, verdict-cache writes, observed-halt recording) is NOT here; it lives in
``llm_kit.dispatch.usage_budget`` above this layer, which imports these readers.
Budget, ConserveSpec and the STATUS_*/POOL_* constants are registry values
(``llm_kit.registry.conserve``).
"""
from __future__ import annotations

import json
import hashlib
import math
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Optional, Tuple

from llm_kit.registry.conserve import (
    POOL_MODEL_SCOPED,
    POOL_PRIMARY,
    POOL_SEVEN_DAY,
    STATUS_AVAILABLE,
    STATUS_NO_DATA,
    STATUS_OUT_OF_QUOTA,
    STATUS_UNDER_QUOTA,
    Budget,
    ConserveSpec,
)
from .claude_env import _claude_child_env

_HOUR = 3600
_DAY = 24 * _HOUR


@dataclass(frozen=True)
class HostClaudeUsage:
    """Validated desktop-host Claude usage supplied by the calling agent.

    ``windows`` maps ``five_hour``, ``seven_day`` and model names to
    ``(percent_used, resets_at_epoch)`` pairs. ``plan``, ``status`` and
    ``note`` preserve the host response metadata. Construct values with
    :func:`parse_host_plan_usage`; malformed input raises ``ValueError``.
    """

    windows: Mapping[str, Tuple[float, int]]
    plan: Optional[str]
    status: str
    note: Optional[str]


_HOST_CLAUDE_USAGE: Optional[HostClaudeUsage] = None


def parse_host_plan_usage(plan: Mapping[str, Any]) -> HostClaudeUsage:
    """Validate and normalize a desktop ``get_usage`` plan object.

    Accepts the plan object with ``status``, ``plan`` and optional ``windows``;
    callers may unwrap a whole ``get_usage`` response before calling. Returns
    immutable normalized windows. Raises ``ValueError`` for missing status,
    malformed recognized windows, or unsupported status values. Unknown
    window labels are ignored.
    """
    if not isinstance(plan, Mapping):
        raise ValueError("Claude host plan must be a JSON object")
    status = plan.get("status")
    if not isinstance(status, str) or status not in {"ok", "not_applicable", "unavailable"}:
        raise ValueError("Claude host plan is missing a valid 'status'")
    plan_name = plan.get("plan")
    if plan_name is not None and not isinstance(plan_name, str):
        raise ValueError("Claude host plan 'plan' must be a string or null")
    note = plan.get("note")
    if note is not None and not isinstance(note, str):
        raise ValueError("Claude host plan 'note' must be a string or null")

    windows: dict[str, Tuple[float, int]] = {}
    raw_windows = plan.get("windows", [])
    if status == "ok" and not isinstance(raw_windows, list):
        raise ValueError("Claude host plan 'windows' must be a list")
    if not isinstance(raw_windows, list):
        raw_windows = []
    for index, raw_window in enumerate(raw_windows):
        if not isinstance(raw_window, Mapping):
            raise ValueError(f"Claude host plan window {index} must be an object")
        label = raw_window.get("label")
        if not isinstance(label, str):
            raise ValueError(f"Claude host plan window {index} is missing string 'label'")
        normalized_label = label.strip()
        folded = normalized_label.casefold()
        if not normalized_label:
            raise ValueError(f"Claude host plan window {index} has an empty 'label'")
        key: Optional[str] = None
        if "5-hour" in folded or "5 hour" in folded or "session" in folded:
            key = "five_hour"
        elif folded.startswith("weekly"):
            model = normalized_label[len("Weekly"):].lstrip(" \u00b7:-").strip()
            if model.casefold() == "all models":
                key = "seven_day"
            elif model:
                key = model
        if key is None:
            continue
        used = raw_window.get("percentUsed")
        if isinstance(used, bool) or not isinstance(used, (int, float)):
            raise ValueError(f"Claude host plan window {label!r} is missing numeric 'percentUsed'")
        if not math.isfinite(float(used)) or not 0 <= float(used) <= 100:
            raise ValueError(f"Claude host plan window {label!r} 'percentUsed' must be between 0 and 100")
        resets_at = _epoch(raw_window.get("resetsAt"))
        if resets_at is None:
            raise ValueError(f"Claude host plan window {label!r} is missing parseable 'resetsAt'")
        if any(existing.casefold() == key.casefold() for existing in windows):
            raise ValueError(f"Claude host plan contains duplicate window {key!r}")
        windows[key] = (float(used), resets_at)
    return HostClaudeUsage(MappingProxyType(windows), plan_name, status, note)


def use_host_claude_usage(usage: Optional[HostClaudeUsage]) -> None:
    """Set process-scoped desktop Claude usage, or clear it with ``None``.

    When set, :func:`read_claude_pool` uses this reading and does not start a
    Claude process. Pass a value returned by :func:`parse_host_plan_usage`.
    """
    global _HOST_CLAUDE_USAGE
    if usage is not None and not isinstance(usage, HostClaudeUsage):
        raise TypeError("usage must be HostClaudeUsage or None")
    _HOST_CLAUDE_USAGE = usage


def _read_host_claude_pool(
    usage: HostClaudeUsage, spec: ConserveSpec, *, now: float
) -> Budget:
    if usage.status != "ok":
        note = usage.note or f"host usage status is {usage.status}"
        return Budget(
            status=STATUS_NO_DATA,
            pool=spec.pool,
            detail=f"desktop account ({usage.plan or 'unknown plan'}): {note}",
        )

    return _read_claude_windows(
        usage.windows, spec, now=now, account="desktop account", plan=usage.plan
    )


def _read_claude_windows(
    windows: Mapping[str, Tuple[float, int]], spec: ConserveSpec, *, now: float,
    account: str, plan: Optional[str] = None,
) -> Budget:
    applicable = [key for key in ("five_hour", "seven_day") if key in windows]
    if spec.pool == POOL_MODEL_SCOPED and spec.display_name:
        wanted = spec.display_name.strip().casefold()
        applicable.extend(
            key for key in windows
            if key not in {"five_hour", "seven_day"} and key.casefold() == wanted
        )
    readings: list[tuple[float, Budget, str]] = []
    for key in applicable:
        used, resets_at = windows[key]
        seconds = _CLAUDE_WINDOW_SECONDS.get(key, _CLAUDE_WINDOW_SECONDS[POOL_MODEL_SCOPED])
        result = _verdict(key, used, resets_at, seconds, now=now, reserve=spec.reserve)
        if result.status != STATUS_NO_DATA:
            # Unclamped, so a window the reserve holds back ranks by how far
            # past empty it is; with no reserve an empty window is 0, as before.
            pace = ((result.remaining or 0.0) - spec.reserve / 100.0) / (result.window_remaining or 1.0)
            readings.append((pace, result, key))
    if not readings:
        return Budget(
            status=STATUS_NO_DATA,
            pool=spec.pool,
            detail=(f"{account} ({plan or 'unknown plan'}): no applicable unreset usage windows"
                    if plan is not None else f"{account}: no applicable unreset usage windows"),
        )
    exhausted = [row for row in readings if row[1].status == STATUS_OUT_OF_QUOTA]
    _pace, binding, key = min(exhausted or readings, key=lambda row: row[0])
    account_detail = f"{account} ({plan or 'unknown plan'})" if plan is not None else account
    return Budget(
        status=binding.status,
        pool=spec.pool,
        detail=(
            f"{account_detail}: "
            f"{_remaining_text(binding, key)}, "
            f"{(binding.window_remaining or 0.0) * 100:.0f}% of window left (binding)"
        ),
        remaining=binding.remaining,
        window_remaining=binding.window_remaining,
        resets_at=binding.resets_at,
        reserve=binding.reserve,
    )


def _remaining_text(budget: Budget, name: str) -> str:
    """One phrase for a window's remaining share, naming a reserve when one applies."""
    left = f"{(budget.remaining or 0.0) * 100:.0f}%"
    if budget.held_by_reserve:
        return f"reserved: {budget.reserve:g}% held, {left} left of {name}"
    if budget.reserve:
        return f"{left} of {name} remaining ({budget.reserve:g}% reserved)"
    return f"{left} of {name} remaining"

# Window lengths for the claude pools, which -- unlike codex -- state the
# window only in the key name. `model_scoped` entries are rendered by Claude
# Code itself as "Current week (<model>)", so they are seven-day windows.
_CLAUDE_WINDOW_SECONDS = {
    "five_hour": 5 * _HOUR,
    "seven_day": 7 * _DAY,
    "seven_day_opus": 7 * _DAY,
    "seven_day_sonnet": 7 * _DAY,
    "seven_day_oauth_apps": 7 * _DAY,
    "seven_day_overage_included": 7 * _DAY,
    POOL_MODEL_SCOPED: 7 * _DAY,
}

CLAUDE_PROCESS_USAGE_THROTTLE_SECONDS = 120
"""Maximum age for a successful process usage read before refreshing it."""

_CLAUDE_PROCESS_USAGE_CACHE = "claude-process-usage.json"
_CLAUDE_USAGE_ARGV = (
    "claude", "--setting-sources", "", "--strict-mcp-config", "--mcp-config",
    '{"mcpServers":{}}', "-p", "/usage", "--output-format", "json",
)

CODEX_SESSIONS_DIR = Path.home() / ".codex" / "sessions"
"""Root of codex's session rollouts, whose newest file carries the latest
``rate_limits`` event."""

_PACE_EPSILON = 1e-9
"""Tolerance on the pacing comparison, so exactly-on-pace reads as available.

The rule is "remaining is AT LEAST the window fraction", and both sides are
computed by division, so an exact boundary does not survive binary floating
point: 80% used leaves ``1 - 80/100 == 0.19999999999999996``, which is less
than a window fraction of exactly ``0.2`` and would conserve a model that is
precisely on pace. The epsilon is far below any real difference in a
percentage reported to whole numbers."""

_CODEX_TAIL_BYTES = 512 * 1024
"""How much of a codex rollout's tail to scan for the last ``rate_limits``.
A rollout grows without bound and the newest reading is at the end, so the
whole file is never read. Generous enough to span many events."""

_CODEX_EXHAUSTION_LATCH_SECONDS = 5 * _HOUR
"""How long an exhausted reading with no parseable reset time is trusted.

Codex's own principal window (`primary`) is five hours, so this is not an
arbitrary guess: it is the longest a real exhaustion could plausibly persist
without codex itself emitting a fresh, informative rate_limits event.
Exhaustion dropping a codex seat from routing means no new codex session gets
launched from here, so without a bound a stale exhausted reading -- one whose
`usage_limit_exceeded` text was missing or unparseable -- would latch the seat
out of selection forever, past any real reset. See the `usage_limit_exceeded`
reset-text parse in `read_codex_pool`, which this bound only backstops."""

_RESET_TEXT_RE = re.compile(
    r"try again at\s+([A-Za-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?,\s*(\d{4})\s+"
    r"(\d{1,2}):(\d{2})\s*(AM|PM)",
    re.IGNORECASE,
)
"""Matches the `usage_limit_exceeded` error text's reset clause, e.g.
``"...or try again at Sep 19th, 2026 3:34 PM."`` codex's own local time,
un-zoned -- see :func:`_parse_reset_text`."""


def _epoch(value: object) -> Optional[int]:
    """Read a reset timestamp in either shape the payloads use.

    Claude usage payloads carry either an integer epoch or an ISO 8601 string.
    Both are the same fact, and a reader that handles only one silently loses
    the pool that uses the other.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.isdigit():
            return int(text)
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        return int(parsed.timestamp())
    return None


def _used_percentage(window: Mapping[str, Any]) -> Optional[float]:
    """Read percent-used under either name the two payload shapes use.

    Claude and codex usage payloads say ``utilization`` / ``used_percent``;
    older Claude payloads may say ``used_percentage``. All three are a
    percentage on the same 0-100 scale.
    """
    for key in ("used_percentage", "utilization", "used_percent"):
        value = window.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            return float(value)
    return None


def _verdict(
    pool: str, used_pct: float, resets_at: int, window_seconds: float, *, now: float,
    reserve: float = 0.0,
) -> Budget:
    """Apply the pacing rule to one read window.

    ``reserve`` is percent points the user holds back: the share the rule
    weighs is ``remaining - reserve / 100``. ``Budget.remaining`` stays the
    actual share, so a caller can show both numbers.
    """
    remaining = max(0.0, min(1.0, 1.0 - used_pct / 100.0))
    held = reserve / 100.0
    seconds_left = resets_at - now
    if seconds_left <= 0:
        return Budget(
            status=STATUS_NO_DATA, pool=pool,
            detail=f"window '{pool}' already reset at {int(resets_at)}; reading is from a dead window",
        )
    window_remaining = max(0.0, min(1.0, seconds_left / window_seconds))
    if remaining <= 0.0 or remaining - held <= 0.0:
        # Checked BEFORE the pacing test: an empty pool is behind pace by
        # definition, and reporting it as merely under-quota would leave a
        # model in selection that cannot answer a call. A pool the reserve
        # alone empties is held the same way.
        status = STATUS_OUT_OF_QUOTA
    elif remaining - held + _PACE_EPSILON < window_remaining:
        status = STATUS_UNDER_QUOTA
    else:
        status = STATUS_AVAILABLE
    budget = Budget(
        status=status,
        pool=pool,
        detail="",
        remaining=remaining,
        window_remaining=window_remaining,
        resets_at=int(resets_at),
        reserve=reserve,
    )
    return replace(
        budget,
        detail=(
            f"{_remaining_text(budget, repr(pool))} with "
            f"{window_remaining * 100:.0f}% of the window left"
        ),
    )


def _load_json(path: Path) -> Optional[Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _claude_config_path() -> Path:
    """Return the config file whose login supplies this process's usage."""
    config_dir = Path(os.environ["CLAUDE_CONFIG_DIR"]) if os.environ.get("CLAUDE_CONFIG_DIR") else Path.home()
    return config_dir / ".claude.json"


def _claude_process_cache_path(config_path: Optional[Path] = None, account_uuid: Optional[str] = None) -> Path:
    """Return a throttle-cache path isolated to one Claude config and account."""
    root = os.environ.get("CLAUDE_BOOTSTRAP_DATA_ROOT")
    base = Path(root) if root else Path(os.path.expanduser("~")) / ".claude" / "plugins" / "data"
    config_path = config_path or _claude_config_path()
    if account_uuid is None:
        config = _load_json(config_path)
        usage = config.get("cachedUsageUtilization") if isinstance(config, Mapping) else None
        candidate = usage.get("accountUuid") if isinstance(usage, Mapping) else None
        account_uuid = candidate if isinstance(candidate, str) and candidate else None
    identity = f"{config_path.resolve()}\0{account_uuid or ''}"
    key = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return base / "plugins-kit" / "llm-scripting-kit" / key / _CLAUDE_PROCESS_USAGE_CACHE


def _parse_claude_utilization(payload: Any, *, fetched_after: float) -> Mapping[str, Tuple[float, int]]:
    if not isinstance(payload, Mapping):
        raise ValueError("Claude config must be a JSON object")
    cached = payload.get("cachedUsageUtilization")
    if not isinstance(cached, Mapping):
        raise ValueError("Claude config has no 'cachedUsageUtilization'")
    fetched_at = cached.get("fetchedAtMs")
    if isinstance(fetched_at, bool) or not isinstance(fetched_at, (int, float)):
        raise ValueError("Claude cachedUsageUtilization has invalid 'fetchedAtMs'")
    if fetched_at < fetched_after * 1000:
        raise ValueError("Claude cachedUsageUtilization 'fetchedAtMs' predates this /usage run")
    utilization = cached.get("utilization")
    if not isinstance(utilization, Mapping):
        raise ValueError("Claude cachedUsageUtilization has no 'utilization' object")
    windows: dict[str, Tuple[float, int]] = {}
    for key in ("five_hour", "seven_day"):
        raw = utilization.get(key)
        if raw is None:
            continue
        if not isinstance(raw, Mapping):
            raise ValueError(f"Claude utilization window '{key}' must be an object or null")
        used = _used_percentage(raw)
        reset = _epoch(raw.get("resets_at"))
        if used is None or not math.isfinite(used) or not 0 <= used <= 100 or reset is None:
            raise ValueError(f"Claude utilization window '{key}' has invalid utilization or resets_at")
        windows[key] = (used, reset)
    limits = cached.get("limits", [])
    if not isinstance(limits, list):
        raise ValueError("Claude cachedUsageUtilization 'limits' must be a list")
    for index, item in enumerate(limits):
        if not isinstance(item, Mapping):
            raise ValueError(f"Claude usage limit {index} must be an object")
        kind, group, scope = item.get("kind"), item.get("group"), item.get("scope")
        key = None
        if isinstance(scope, Mapping):
            model = scope.get("model")
            if isinstance(model, Mapping) and isinstance(model.get("display_name"), str):
                key = model["display_name"].strip()
        if key is None and isinstance(kind, str) and isinstance(group, str):
            kind_group = f"{kind} {group}".casefold()
            if "five_hour" in kind_group or "session" in kind_group:
                key = "five_hour"
            elif "weekly_all" in kind_group:
                key = "seven_day"
        if not key:
            continue
        used = item.get("percent_precise", item.get("percent"))
        reset = _epoch(item.get("resets_at"))
        if isinstance(used, bool) or not isinstance(used, (int, float)) or not math.isfinite(float(used)) or not 0 <= float(used) <= 100 or reset is None:
            raise ValueError(f"Claude usage limit {index} has invalid percent or resets_at")
        windows[key] = (float(used), reset)
    return MappingProxyType(windows)


def _write_claude_process_cache(path: Path, windows: Mapping[str, Tuple[float, int]], captured_at: float,
                                config_path: Path, account_uuid: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"captured_at": captured_at, "config_path": str(config_path.resolve()),
                "account_uuid": account_uuid, "windows": {
                key: {"percent_used": value[0], "resets_at": value[1]}
                for key, value in windows.items()
            }}, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _read_claude_process_windows() -> Tuple[Optional[Mapping[str, Tuple[float, int]]], Optional[str]]:
    config_path = _claude_config_path()
    current_config = _load_json(config_path)
    current_usage = current_config.get("cachedUsageUtilization") if isinstance(current_config, Mapping) else None
    account_uuid = current_usage.get("accountUuid") if isinstance(current_usage, Mapping) else None
    account_uuid = account_uuid if isinstance(account_uuid, str) and account_uuid else None
    path = _claude_process_cache_path(config_path, account_uuid)
    now = time.time()
    cached = _load_json(path)
    if isinstance(cached, Mapping):
        captured_at, raw_windows = cached.get("captured_at"), cached.get("windows")
        if (cached.get("config_path") == str(config_path.resolve())
                and account_uuid is not None and cached.get("account_uuid") == account_uuid
                and isinstance(captured_at, (int, float)) and not isinstance(captured_at, bool)
                and 0 <= now - captured_at < CLAUDE_PROCESS_USAGE_THROTTLE_SECONDS
                and isinstance(raw_windows, Mapping)):
            try:
                windows = {key: (float(value["percent_used"]), int(value["resets_at"]))
                           for key, value in raw_windows.items() if isinstance(key, str)
                           and isinstance(value, Mapping)}
                if len(windows) == len(raw_windows):
                    return MappingProxyType(windows), None
            except (TypeError, ValueError, OverflowError):
                pass
    started_at = time.time()
    env = _claude_child_env()
    try:
        completed = subprocess.run(list(_CLAUDE_USAGE_ARGV), timeout=60, env=env,
                                   capture_output=True, text=True, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"Claude /usage command failed: {exc}"
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or f"exit status {completed.returncode}").strip()
        return None, f"Claude /usage command exited {completed.returncode}: {detail}"
    try:
        result = json.loads(completed.stdout)
    except (TypeError, ValueError) as exc:
        return None, f"Claude /usage command returned malformed JSON: {exc}"
    if not isinstance(result, Mapping) or result.get("local_command") != "usage":
        return None, "Claude /usage command result is missing local_command 'usage'"
    try:
        config_payload = json.loads(config_path.read_text(encoding="utf-8"))
        windows = _parse_claude_utilization(config_payload, fetched_after=started_at)
    except (OSError, ValueError) as exc:
        return None, f"Could not read Claude's refreshed usage cache: {exc}"
    usage = config_payload.get("cachedUsageUtilization")
    refreshed_account = usage.get("accountUuid") if isinstance(usage, Mapping) else None
    if not isinstance(refreshed_account, str) or not refreshed_account:
        return None, "Claude refreshed usage cache has no accountUuid"
    try:
        _write_claude_process_cache(_claude_process_cache_path(config_path, refreshed_account), windows,
                                    time.time(), config_path, refreshed_account)
    except OSError as exc:
        return None, f"Could not cache Claude process usage: {exc}"
    return windows, None


def read_claude_pool(
    spec: ConserveSpec, *, now: Optional[float] = None
) -> Budget:
    """Verdict for host supplied usage or the process caller's live Claude login."""
    moment = time.time() if now is None else now
    if _HOST_CLAUDE_USAGE is not None:
        return _read_host_claude_pool(_HOST_CLAUDE_USAGE, spec, now=moment)
    windows, error = _read_claude_process_windows()
    if windows is None:
        return Budget(status=STATUS_NO_DATA, pool=spec.pool, detail=error or "Claude process usage unavailable")
    return _read_claude_windows(windows, spec, now=moment, account="process account")


def _newest_codex_rollout(sessions_dir: Path) -> Optional[Path]:
    try:
        rollouts = [p for p in sessions_dir.rglob("*.jsonl") if p.is_file()]
    except OSError:
        return None
    if not rollouts:
        return None
    return max(rollouts, key=lambda p: p.stat().st_mtime)


@dataclass(frozen=True)
class _CodexRateLimitReading:
    """The most recent ``rate_limits`` event in a rollout's tail, plus any
    ``usage_limit_exceeded`` error text that followed it (before any LATER
    ``rate_limits`` event superseded it), and the reading event's own
    timestamp -- used only when that error text carries no parseable reset
    time, to bound how long the reading is trusted (see
    :data:`_CODEX_EXHAUSTION_LATCH_SECONDS`)."""

    limits: Mapping[str, Any]
    event_epoch: Optional[int]
    reset_message: Optional[str]


def _last_codex_rate_limits(path: Path) -> Optional[_CodexRateLimitReading]:
    """Scan a rollout's tail for the most recent ``rate_limits`` object.

    Events are read strictly in file order, so a ``usage_limit_exceeded``
    error is attributed to the reading it follows only while no later
    ``rate_limits`` event has superseded that reading in the meantime.
    """
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - _CODEX_TAIL_BYTES))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    found: Optional[Tuple[Mapping[str, Any], Optional[int]]] = None
    reset_message: Optional[str] = None
    for line in tail.splitlines():
        if '"rate_limits"' not in line and "usage_limit_exceeded" not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        limits = _find_rate_limits(event)
        if limits is not None:
            found = (limits, _epoch(event.get("timestamp")))
            reset_message = None
            continue
        if found is not None:
            message = _find_usage_limit_message(event)
            if message is not None:
                reset_message = message
    if found is None:
        return None
    return _CodexRateLimitReading(
        limits=found[0], event_epoch=found[1], reset_message=reset_message
    )


def _find_rate_limits(node: Any, depth: int = 0) -> Optional[Mapping[str, Any]]:
    """Locate the ``rate_limits`` object wherever the event nests it.

    Codex's event envelope has changed shape across releases, so the key is
    searched for rather than addressed by a fixed path -- a path that is right
    for one codex version and silently wrong for the next is the failure this
    avoids.
    """
    if depth > 6 or not isinstance(node, Mapping):
        return None
    limits = node.get("rate_limits")
    if isinstance(limits, Mapping):
        return limits
    for value in node.values():
        if isinstance(value, Mapping):
            found = _find_rate_limits(value, depth + 1)
            if found is not None:
                return found
    return None


def _find_usage_limit_message(node: Any, depth: int = 0) -> Optional[str]:
    """Locate a ``codex_error_info: "usage_limit_exceeded"`` error's message.

    Searched the same defensively-nested way as :func:`_find_rate_limits`,
    including through lists -- the ``task_complete`` event nests its ``error``
    one level under ``payload``, and a future codex release is free to nest it
    differently or wrap it in a list.
    """
    if depth > 6:
        return None
    if isinstance(node, Mapping):
        if node.get("codex_error_info") == "usage_limit_exceeded":
            message = node.get("message")
            return message if isinstance(message, str) else ""
        for value in node.values():
            found = _find_usage_limit_message(value, depth + 1)
            if found is not None:
                return found
        return None
    if isinstance(node, list):
        for item in node:
            found = _find_usage_limit_message(item, depth + 1)
            if found is not None:
                return found
    return None


def _parse_reset_text(message: str) -> Optional[int]:
    """Parse a ``usage_limit_exceeded`` message's ``"try again at ..."``
    clause into an epoch, interpreted as codex's LOCAL time (the message
    carries no timezone, so this reads it the same way a human would: as the
    machine's own local clock).
    """
    if not isinstance(message, str):
        return None
    match = _RESET_TEXT_RE.search(message)
    if not match:
        return None
    month_name, day, year, hour, minute, ampm = match.groups()
    try:
        month_num = time.strptime(month_name[:3], "%b").tm_mon
    except ValueError:
        return None
    hour_i = int(hour) % 12
    if ampm.upper() == "PM":
        hour_i += 12
    try:
        moment = datetime(int(year), month_num, int(day), hour_i, int(minute))
    except ValueError:
        return None
    return int(time.mktime(moment.timetuple()))


def read_codex_pool(
    spec: ConserveSpec, *, now: Optional[float] = None, sessions_dir: Optional[Path] = None
) -> Budget:
    """Verdict for a codex entry, read from the newest session rollout.

    Codex states its window length in the data (``window_minutes``), so unlike
    claude no window length has to be inferred from the pool's name.
    """
    moment = time.time() if now is None else now
    root = CODEX_SESSIONS_DIR if sessions_dir is None else sessions_dir
    rollout = _newest_codex_rollout(root)
    if rollout is None:
        return Budget(
            status=STATUS_NO_DATA, pool=spec.pool,
            detail=f"no codex session rollout under {root}",
        )
    reading = _last_codex_rate_limits(rollout)
    if reading is None:
        return Budget(
            status=STATUS_NO_DATA, pool=spec.pool,
            detail=f"no 'rate_limits' event in the tail of {rollout.name}",
        )
    limits = reading.limits
    # A recognised exhaustion shape: BOTH windows are null (no `primary` and
    # no `secondary` mapping -- a payload carrying a `primary` window is never
    # treated as exhausted here, whatever `credits` says) AND the account's
    # own `credits` block reports none left. `credits.has_credits: false`
    # ALONE is not exhaustion -- it also appears on every HEALTHY reading from
    # this same plan (39 of 60 sampled rollouts, 2026-09-13..09-15, `primary`
    # present, `has_credits: false`): that field describes purchased EXTRA
    # credits, which this plan never has whether or not it is spent. Checked
    # BEFORE the window lookup below, because a genuinely exhausted account
    # reports no window at all -- the ordinary lookup would read that as
    # no-data forever, never as spent. Fails CLOSED: only an explicit
    # `has_credits: false` paired with `unlimited` not True, on a reading with
    # no window at all, is treated as exhaustion.
    credits = limits.get("credits")
    primary_present = isinstance(limits.get("primary"), Mapping)
    secondary_present = isinstance(limits.get("secondary"), Mapping)
    if not primary_present and not secondary_present and isinstance(credits, Mapping):
        has_credits = credits.get("has_credits")
        unlimited = credits.get("unlimited")
        if has_credits is False and unlimited is not True:
            reset_at = _parse_reset_text(reading.reset_message)
            if reset_at is not None:
                if moment >= reset_at:
                    return Budget(
                        status=STATUS_NO_DATA, pool=spec.pool,
                        detail=(
                            f"codex usage-limit window already reset at {reset_at} "
                            "(parsed from the 'try again at' error text)"
                        ),
                    )
                return Budget(
                    status=STATUS_OUT_OF_QUOTA, pool=spec.pool,
                    detail=(
                        "codex account reports no credits remaining; resets at "
                        f"{reset_at} (parsed from the 'try again at' error text)"
                    ),
                    remaining=0.0,
                    resets_at=reset_at,
                )
            # No parseable reset time -- latch out-of-quota only while the
            # exhausted reading is recent (see
            # _CODEX_EXHAUSTION_LATCH_SECONDS), falling back to the rollout
            # file's mtime when the event itself carries no usable timestamp.
            event_epoch = reading.event_epoch
            if event_epoch is None:
                try:
                    event_epoch = int(rollout.stat().st_mtime)
                except OSError:
                    event_epoch = None
            if event_epoch is not None and moment - event_epoch < _CODEX_EXHAUSTION_LATCH_SECONDS:
                return Budget(
                    status=STATUS_OUT_OF_QUOTA, pool=spec.pool,
                    detail=(
                        "codex account reports no credits remaining; no parseable "
                        "reset time, latched out-of-quota while the reading is "
                        f"under {_CODEX_EXHAUSTION_LATCH_SECONDS // _HOUR}h old"
                    ),
                    remaining=0.0,
                    # The latch end is the reset a pinned session honours;
                    # without it the verdict would hold for the whole session.
                    resets_at=int(event_epoch + _CODEX_EXHAUSTION_LATCH_SECONDS),
                )
            return Budget(
                status=STATUS_NO_DATA, pool=spec.pool,
                detail=(
                    "codex exhaustion reading carries no parseable reset time and "
                    f"is older than the {_CODEX_EXHAUSTION_LATCH_SECONDS // _HOUR}h "
                    "latch; treating as stale rather than assuming it still holds"
                ),
            )
    # Codex names its windows `primary` and `secondary`; `seven_day` is this
    # module's harness-neutral default, so it resolves to the principal window
    # rather than failing on a name codex has never emitted.
    key = POOL_PRIMARY if spec.pool == POOL_SEVEN_DAY else spec.pool
    window = limits.get(key)
    if not isinstance(window, Mapping):
        known = ", ".join(sorted(k for k, v in limits.items() if isinstance(v, Mapping))) or "<none>"
        return Budget(
            status=STATUS_NO_DATA, pool=spec.pool,
            detail=f"no '{key}' window in the codex rate_limits (present: {known})",
        )
    used = _used_percentage(window)
    resets_at = _epoch(window.get("resets_at"))
    minutes = window.get("window_minutes")
    if used is None or resets_at is None:
        return Budget(
            status=STATUS_NO_DATA, pool=spec.pool,
            detail=f"codex window '{key}' is missing a usage percentage or a reset time",
        )
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes <= 0:
        return Budget(
            status=STATUS_NO_DATA, pool=spec.pool,
            detail=f"codex window '{key}' has no usable 'window_minutes'",
        )
    return _verdict(
        spec.pool, used, resets_at, float(minutes) * 60.0, now=moment, reserve=spec.reserve
    )


__all__ = [
    "CLAUDE_PROCESS_USAGE_THROTTLE_SECONDS",
    "CODEX_SESSIONS_DIR",
    "HostClaudeUsage",
    "parse_host_plan_usage",
    "read_claude_pool",
    "read_codex_pool",
    "use_host_claude_usage",
]
