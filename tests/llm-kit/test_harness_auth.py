"""U1b: harness authentication probes (checks C7, C8a-C8g, C9 of the cost-class plan).

Every probe test injects a runner; no real claude or codex process runs here, except
two tests that put fake executables on a private PATH to prove the default
``subprocess.run`` call wiring.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from llm_kit.adapters import harness_auth
from llm_kit.adapters.harness_auth import (
    CODEX_AUTH_ENV,
    claude_auth,
    clear_codex_auth_cache,
    codex_auth,
    probe_harness_auth,
)
from llm_kit.registry.cost import BILLING_DIVERTING_VARS, METERED, SUBSCRIPTION, UNKNOWN

TOKEN = "sk-FIXTURE-TOKEN-0123456789abcdef"


_REAL_RESOLVE_CLI = harness_auth.resolve_cli


@pytest.fixture(autouse=True)
def _fresh_cache():
    clear_codex_auth_cache()
    yield
    clear_codex_auth_cache()


@pytest.fixture(autouse=True)
def _fake_resolver(monkeypatch):
    """Probe tests inject a runner, so no codex needs to be installed to resolve one."""
    monkeypatch.delenv("LLM_KIT_CODEX_EXECUTABLE", raising=False)
    monkeypatch.setattr(harness_auth, "resolve_cli", lambda name, path=None: (name,))


class Spy:
    """A runner that records every call and answers with a fixed result or raises."""

    def __init__(self, *, stdout="", returncode=0, raises=None, text="", text_rc=0):
        self.stdout, self.returncode, self.raises = stdout, returncode, raises
        self.text, self.text_rc = text, text_rc
        self.calls: list = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.raises is not None:
            raise self.raises
        if "--text" in argv:
            return subprocess.CompletedProcess(argv, self.text_rc, stdout=self.text, stderr="")
        return subprocess.CompletedProcess(argv, self.returncode, stdout=self.stdout, stderr="")


def claude_status(**fields) -> str:
    doc = {
        "loggedIn": True,
        "authMethod": "claude.ai",
        "apiProvider": "firstParty",
        "email": "someone@example.invalid",
        "orgId": "org-fixture-id",
        "subscriptionType": "max",
    }
    doc.update(fields)
    return json.dumps(doc)


def doctor(*, provider="openai", cl_status="ok", schema=1, version="0.174.0", extra=None) -> str:
    """A ``codex doctor --json --network-only`` report: config and network checks, no auth check."""
    cl_details = {"model provider": provider, "cwd": "/somewhere", "CODEX_HOME": "/home/x/.codex"}
    if provider is None:
        del cl_details["model provider"]
    doc = {
        "schemaVersion": schema,
        "codexVersion": version,
        "overallStatus": "ok",
        "checks": {
            "config.load": {"id": "config.load", "status": cl_status, "details": cl_details},
            "network.websocket_reachability": {"status": "ok", "details": {"auth mode": "chatgpt"}},
        },
    }
    if extra:
        doc["checks"]["config.load"]["details"].update(extra)
    return json.dumps(doc)


CHATGPT_LOGIN = "Logged in using ChatGPT\n"
API_KEY_LOGIN = f"Logged in using an API key - {TOKEN[:8]}***{TOKEN[-5:]}\n"


class Codex:
    """A runner that answers like codex 0.174: ``login status`` writes its one line to stderr,
    ``doctor --json --network-only`` answers in about a second, and the full ``doctor --json``
    times out (its state and rollout checks take 5-30 s or more on a long history)."""

    def __init__(self, *, login=CHATGPT_LOGIN, login_rc=0, login_stream="stderr", report=None,
                 doctor_rc=0, raises=None, doctor_raises=None):
        self.login, self.login_rc, self.login_stream = login, login_rc, login_stream
        self.report = doctor() if report is None else report
        self.doctor_rc, self.raises, self.doctor_raises = doctor_rc, raises, doctor_raises
        self.calls: list = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        if self.raises is not None:
            raise self.raises
        if "login" in argv:
            out = {"stdout": "", "stderr": ""}
            out[self.login_stream] = self.login
            return subprocess.CompletedProcess(argv, self.login_rc, **out)
        assert "doctor" in argv, argv
        if "--network-only" not in argv:
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))
        if self.doctor_raises is not None:
            raise self.doctor_raises
        return subprocess.CompletedProcess(argv, self.doctor_rc, stdout=self.report, stderr="")


# ---------------------------------------------------------------------------
# C7: claude_auth
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", BILLING_DIVERTING_VARS)
def test_claude_divert_var(name):
    spy = Spy(stdout=claude_status())
    auth = claude_auth({name: "x"}, runner=spy)
    assert auth.state == METERED
    assert name in auth.reason
    assert spy.calls == []


def test_claude_empty_var_ignored():
    spy = Spy(stdout=claude_status())
    auth = claude_auth({name: "" for name in BILLING_DIVERTING_VARS}, runner=spy)
    assert auth.state == SUBSCRIPTION
    assert len(spy.calls) == 2


def test_claude_status_subscription_and_call_shape():
    spy = Spy(stdout=claude_status())
    env = {"PATH": "/bin", "HOME": "/h"}
    auth = claude_auth(env, runner=spy, timeout_s=7)
    assert auth.state == SUBSCRIPTION
    argv, kwargs = spy.calls[0]
    assert argv == ["claude", "auth", "status"]
    assert kwargs["env"] == env and kwargs["timeout"] == 7


def test_claude_env_defaults_to_os_environ(monkeypatch):
    for name in BILLING_DIVERTING_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://proxy.invalid")
    spy = Spy(stdout=claude_status())
    assert claude_auth(runner=spy).state == METERED
    assert spy.calls == []


@pytest.mark.parametrize(
    "fields",
    [
        {"authMethod": "console"},
        {"authMethod": "api_key", "apiProvider": "firstParty"},
        {"apiProvider": "bedrock"},
        {"apiProvider": None},
    ],
)
def test_claude_status_console_is_metered(fields):
    auth = claude_auth({}, runner=Spy(stdout=claude_status(**fields)))
    assert auth.state == METERED


@pytest.mark.parametrize(
    "spy",
    [
        Spy(raises=FileNotFoundError("claude")),
        Spy(raises=subprocess.TimeoutExpired(["claude"], 10)),
        Spy(raises=PermissionError("nope")),
        Spy(stdout=claude_status(), returncode=1),
        Spy(stdout="not json"),
        Spy(stdout="[]"),
        Spy(stdout=json.dumps({"loggedIn": False})),
        Spy(stdout=json.dumps({"authMethod": 7})),
    ],
    ids=["missing", "timeout", "oserror", "exit1", "nonjson", "list", "no-authMethod", "bad-authMethod"],
)
def test_claude_status_failure_unknown(spy):
    assert claude_auth({}, runner=spy).state == UNKNOWN


@pytest.mark.parametrize(
    "url",
    ["https://api.anthropic.com", "https://api.anthropic.com/", "HTTPS://API.ANTHROPIC.COM/"],
    ids=["plain", "slash", "upper"],
)
def test_claude_first_party_base_url_is_subscription(url):
    # The first-party API URL routes nowhere else: claude.ai auth still bills the subscription.
    spy = Spy(stdout=claude_status(), text=f"{LOGIN_LINE}Anthropic base URL: {url}\n")
    auth = claude_auth({"ANTHROPIC_BASE_URL": url}, runner=spy)
    assert auth.state == SUBSCRIPTION
    assert len(spy.calls) == 2


@pytest.mark.parametrize(
    "url",
    [
        "https://proxy.invalid",
        "http://api.anthropic.com",
        "https://api.anthropic.com.proxy.invalid",
        "https://api.anthropic.com/v1/proxy",
        "https://user@api.anthropic.com",
        "https://api.anthropic.com:8443",
    ],
)
def test_claude_proxy_base_url_is_metered(url):
    spy = Spy(stdout=claude_status())
    auth = claude_auth({"ANTHROPIC_BASE_URL": url}, runner=spy)
    assert auth.state == METERED and "ANTHROPIC_BASE_URL" in auth.reason
    assert spy.calls == []


def test_claude_api_key_with_first_party_url_is_metered():
    spy = Spy(stdout=claude_status())
    env = {"ANTHROPIC_BASE_URL": "https://api.anthropic.com", "ANTHROPIC_API_KEY": "x"}
    auth = claude_auth(env, runner=spy)
    assert auth.state == METERED and "ANTHROPIC_API_KEY" in auth.reason
    assert spy.calls == []


@pytest.mark.parametrize(
    ("env", "hits"),
    [
        ({"ANTHROPIC_BASE_URL": "https://api.anthropic.com/"}, []),
        ({"ANTHROPIC_BASE_URL": "https://proxy.invalid"}, ["ANTHROPIC_BASE_URL"]),
        ({"ANTHROPIC_BASE_URL": "https://api.anthropic.com", "ANTHROPIC_API_KEY": "x"}, ["ANTHROPIC_API_KEY"]),
    ],
    ids=["first-party", "proxy", "key"],
)
def test_bg_preflight_uses_the_same_rule(env, hits):
    # Preflight step 3 refuses exactly when these hits are non-empty; the public
    # rule (used by orchestrate for native entries) gives the same hits.
    from llm_kit.pipeline.execution.drivers import claude_bg
    from llm_kit.registry.cost import billing_diverting_hits

    assert claude_bg._billing_diverting_hits(env) == hits
    assert billing_diverting_hits(env) == hits


# A base URL that a settings file sets is not in the environment, and the JSON form
# still says claude.ai; only the text form shows it (Claude Code 2.1.354).
LOGIN_LINE = "Login method: Claude Max account\n"


def test_claude_login_behind_a_settings_proxy_is_metered():
    text = f"{LOGIN_LINE}Anthropic base URL: https://{TOKEN}@proxy.invalid\n"
    auth = claude_auth({}, runner=Spy(stdout=claude_status(), text=text))
    assert auth.state == METERED
    assert "base URL" in auth.reason and TOKEN not in auth.reason


def test_claude_login_keeps_account_lines_it_has_not_seen():
    text = f"{LOGIN_LINE}Organization: Example\nEmail: someone@example.invalid\n"
    assert claude_auth({}, runner=Spy(stdout=claude_status(), text=text)).state == SUBSCRIPTION


def test_claude_login_without_the_text_form_is_unknown():
    assert claude_auth({}, runner=Spy(stdout=claude_status(), text_rc=1)).state == UNKNOWN


# ---------------------------------------------------------------------------
# A long-lived token (`claude setup-token`) in CLAUDE_CODE_OAUTH_TOKEN
# ---------------------------------------------------------------------------

TOKEN_VAR = "CLAUDE_CODE_OAUTH_TOKEN"
TOKEN_LINE = f"Auth token: {TOKEN_VAR}\n"


def token_status(**fields) -> str:
    return json.dumps({"loggedIn": True, "authMethod": "oauth_token", "apiProvider": "firstParty", **fields})


@pytest.mark.parametrize(
    ("text", "source"),
    [
        (TOKEN_LINE, TOKEN_VAR),
        (f"Auth token: {TOKEN_VAR}_FILE_DESCRIPTOR\n", f"{TOKEN_VAR}_FILE_DESCRIPTOR"),
        (TOKEN_LINE + "Proxy: http://proxy.invalid:3128\nAdditional CA cert(s): /etc/ca.pem\n", TOKEN_VAR),
    ],
    ids=["variable", "descriptor", "network-proxy"],
)
def test_claude_long_lived_token_is_subscription(text, source):
    env = {TOKEN_VAR: TOKEN}
    spy = Spy(stdout=token_status(), text=text)
    auth = claude_auth(env, runner=spy)
    assert auth.state == SUBSCRIPTION
    assert source in auth.reason and TOKEN not in auth.reason
    assert [argv for argv, _ in spy.calls] == [
        ["claude", "auth", "status"], ["claude", "auth", "status", "--text"],
    ]
    assert spy.calls[1][1]["env"] == env


@pytest.mark.parametrize(
    ("text", "seen"),
    [
        ("Auth token: ANTHROPIC_AUTH_TOKEN\n", "ANTHROPIC_AUTH_TOKEN"),
        (f"Auth token: {TOKEN_VAR} \u00b7 not in use\nAPI key: ANTHROPIC_API_KEY\n", "auth token source"),
        ("Profile: env-quad \u00b7 org example\n", "auth token source"),
        (TOKEN_LINE + f"Anthropic base URL: https://{TOKEN}@proxy.invalid\n", "base URL"),
        (TOKEN_LINE + "Anthropic base URL: https://api.anthropic.com\n", "base URL"),
        (TOKEN_LINE + f"Gateway: {TOKEN}\n", "Gateway"),
        (TOKEN_LINE + f"{TOKEN}\n", "<unrecognized>"),
        (f"Auth token: {TOKEN}\n", "<unrecognized>"),
        ("", "auth token source"),
    ],
    ids=["auth-token", "not-in-use", "federation", "proxy-url", "first-party-url-line",
         "unknown-line", "unknown-bare-line", "odd-source", "empty"],
)
def test_claude_other_token_sources_are_metered(text, seen):
    auth = claude_auth({}, runner=Spy(stdout=token_status(), text=text))
    assert auth.state == METERED
    assert seen in auth.reason and TOKEN not in auth.reason


@pytest.mark.parametrize(
    "spy",
    [Spy(stdout=token_status(), text=TOKEN_LINE, text_rc=1),
     Spy(stdout=token_status(apiProvider="bedrock"), text=TOKEN_LINE)],
    ids=["no-text-form", "other-provider"],
)
def test_claude_token_that_cannot_be_checked_is_metered(spy):
    assert claude_auth({TOKEN_VAR: "x"}, runner=spy).state == METERED


# Claude Code 2.1.354 shows neither variable in the text form, so llm-kit reads them.
@pytest.mark.parametrize("name", ["ANTHROPIC_UNIX_SOCKET", "CLAUDE_CODE_USE_GATEWAY"])
def test_claude_token_with_a_rerouting_variable_is_metered(name):
    auth = claude_auth({TOKEN_VAR: "x", name: "1"}, runner=Spy(stdout=token_status(), text=TOKEN_LINE))
    assert auth.state == METERED and name in auth.reason


# ---------------------------------------------------------------------------
# C8: codex_auth through `codex login status` and `codex doctor --json --network-only`
# ---------------------------------------------------------------------------

LOGIN = ["codex", "login", "status"]
NETWORK_DOCTOR = ["codex", "doctor", "--json", "--network-only"]


def codex_home(tmp_path: Path, *, config: str = 'model_provider = "openai"\n') -> dict:
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "config.toml").write_text(config)
    (home / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "OPENAI_API_KEY": None,
                                                "tokens": {"access_token": TOKEN}}))
    return {"CODEX_HOME": str(home), "PATH": "/bin"}


@pytest.mark.parametrize("name", ["CODEX_API_KEY", "OPENAI_API_KEY"])
def test_codex_env_key_metered_without_running(tmp_path, name):
    runner = Codex()
    auth = codex_auth({**codex_home(tmp_path), name: "x"}, cwd=tmp_path, runner=runner)
    assert auth.state == METERED and name in auth.reason
    assert runner.calls == []


def test_codex_env_access_token_unknown_without_running(tmp_path):
    runner = Codex()
    auth = codex_auth({"CODEX_ACCESS_TOKEN": "x"}, cwd=tmp_path, runner=runner)
    assert auth.state == UNKNOWN and "CODEX_ACCESS_TOKEN" in auth.reason
    assert runner.calls == []


def test_codex_env_empty_values_fall_through_to_the_probe(tmp_path):
    runner = Codex()
    auth = codex_auth({name: "" for name in CODEX_AUTH_ENV}, cwd=tmp_path, runner=runner)
    assert auth.state == SUBSCRIPTION
    assert [argv for argv, _ in runner.calls] == [LOGIN, NETWORK_DOCTOR]


def test_codex_chatgpt_login_is_subscription_when_full_doctor_is_slow(tmp_path):
    # The Codex runner times out on the full `codex doctor --json`; the probe never runs it.
    runner = Codex()
    auth = codex_auth(codex_home(tmp_path), cwd=tmp_path, runner=runner)
    assert auth.state == SUBSCRIPTION
    assert "0.174.0" in auth.reason
    assert [argv for argv, _ in runner.calls] == [LOGIN, NETWORK_DOCTOR]


def test_codex_login_line_on_stdout_also_counts(tmp_path):
    auth = codex_auth({}, cwd=tmp_path, runner=Codex(login_stream="stdout"))
    assert auth.state == SUBSCRIPTION


def test_codex_api_key_login_is_metered_without_doctor(tmp_path):
    runner = Codex(login=API_KEY_LOGIN)
    auth = codex_auth({}, cwd=tmp_path, runner=runner)
    assert auth.state == METERED and "API key" in auth.reason
    assert [argv for argv, _ in runner.calls] == [LOGIN]


def test_codex_managed_provider_metered(tmp_path):
    # User files say openai + chatgpt; a managed/system/cloud layer made the effective provider azure.
    env = codex_home(tmp_path)
    assert 'model_provider = "openai"' in (Path(env["CODEX_HOME"]) / "config.toml").read_text()
    auth = codex_auth(env, cwd=tmp_path, runner=Codex(report=doctor(provider="azure")))
    assert auth.state == METERED
    assert "azure" in auth.reason


@pytest.mark.parametrize(
    "runner",
    [
        Codex(raises=FileNotFoundError("codex")),
        Codex(raises=subprocess.TimeoutExpired(["codex"], 60)),
        Codex(login="Not logged in\n", login_rc=1),
        Codex(login="Not logged in\n"),
        Codex(login="Logged in using something new\n"),
        Codex(login=""),
        Codex(doctor_raises=subprocess.TimeoutExpired(["codex"], 60)),
        Codex(doctor_rc=1),
        Codex(report="not json"),
        Codex(report="[]"),
        Codex(report=doctor(schema=2)),
        Codex(report=doctor(schema=True)),
        Codex(report=doctor(provider=None)),
        Codex(report=doctor(cl_status="warn")),
        Codex(report=json.dumps({"schemaVersion": 1, "checks": {}})),
    ],
    ids=["missing", "timeout", "not-logged-in-exit1", "not-logged-in", "new-login-kind", "no-output",
         "doctor-timeout", "doctor-exit1", "nonjson", "list", "schema2", "schema-bool", "no-provider",
         "config-warn", "no-checks"],
)
def test_codex_probe_failure_unknown(tmp_path, runner):
    assert codex_auth({}, cwd=tmp_path, runner=runner).state == UNKNOWN


def test_codex_launches_the_resolved_prefix(tmp_path, monkeypatch):
    # An npm or scoop install is a Windows batch shim; resolve_cli wraps it in cmd /c.
    seen = []

    def resolve(name, path=None):
        seen.append((name, path))
        return ("cmd", "/c", "C:/bin/codex.cmd")

    monkeypatch.setattr(harness_auth, "resolve_cli", resolve)
    runner = Codex()
    assert codex_auth({"PATH": "/p"}, cwd=tmp_path, runner=runner).state == SUBSCRIPTION
    shim = ["cmd", "/c", "C:/bin/codex.cmd"]
    assert [argv for argv, _ in runner.calls] == [shim + LOGIN[1:], shim + NETWORK_DOCTOR[1:]]
    assert seen == [("codex", "/p")]


def test_codex_not_on_path_is_unknown_without_running(tmp_path, monkeypatch):
    monkeypatch.setattr(harness_auth, "resolve_cli", lambda name, path=None: None)
    runner = Codex()
    auth = codex_auth({}, cwd=tmp_path, runner=runner)
    assert auth.state == UNKNOWN
    assert auth.reason == "codex is not on PATH"
    assert runner.calls == []


@pytest.mark.parametrize("value", ["", "relative/codex"], ids=["empty", "relative"])
def test_codex_unusable_executable_variable_is_unknown_and_named(tmp_path, monkeypatch, value):
    monkeypatch.setenv("LLM_KIT_CODEX_EXECUTABLE", value)
    runner = Codex()
    auth = codex_auth({}, cwd=tmp_path, runner=runner)
    assert auth.state == UNKNOWN
    assert "LLM_KIT_CODEX_EXECUTABLE" in auth.reason
    assert runner.calls == []


def test_codex_executable_variable_naming_a_missing_command_is_unknown_and_named(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_KIT_CODEX_EXECUTABLE", "no-such-codex")
    monkeypatch.setattr(harness_auth, "resolve_cli", lambda name, path=None: None)
    auth = codex_auth({}, cwd=tmp_path, runner=Codex())
    assert auth.state == UNKNOWN
    assert "LLM_KIT_CODEX_EXECUTABLE" in auth.reason


def test_codex_unknown_is_not_cached(tmp_path):
    failing = Codex(doctor_raises=subprocess.TimeoutExpired(["codex"], 60))
    assert codex_auth({}, cwd=tmp_path, runner=failing).state == UNKNOWN
    assert codex_auth({}, cwd=tmp_path, runner=Codex()).state == SUBSCRIPTION


def test_codex_probe_uses_run_cwd_and_env(tmp_path):
    runner = Codex()
    workspace = tmp_path / "ws"
    workspace.mkdir()
    env = {"PATH": "/bin", "HOME": "/h", "CODEX_HOME": "/c"}
    codex_auth(env, cwd=workspace, runner=runner, timeout_s=12)
    assert len(runner.calls) == 2
    for _, kwargs in runner.calls:
        assert kwargs["cwd"] == str(workspace)
        assert kwargs["env"] == env
        assert kwargs["timeout"] == 12


def test_codex_default_timeout_outlasts_the_websocket_check(tmp_path):
    # The network-only doctor waits up to 15 s for its WebSocket connect.
    runner = Codex()
    codex_auth({}, cwd=tmp_path, runner=runner)
    assert all(kwargs["timeout"] > 15 for _, kwargs in runner.calls)


def test_probe_passes_cwd_and_env_through(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(harness_auth, "codex_auth",
                        lambda env=None, *, cwd, **kw: seen.setdefault("codex", (env, cwd)) and None
                        or harness_auth.HarnessAuth(SUBSCRIPTION, "c"))
    monkeypatch.setattr(harness_auth, "claude_auth",
                        lambda env=None, **kw: seen.setdefault("claude", env) and None
                        or harness_auth.HarnessAuth(SUBSCRIPTION, "k"))
    env = {"A": "1"}
    result = probe_harness_auth(["Codex", "CLAUDE", "opencode", "codex"], env, cwd=tmp_path)
    assert set(result) == {"claude", "codex"}
    assert seen["codex"] == (env, tmp_path)
    assert seen["claude"] == env
    assert probe_harness_auth(["opencode"], env, cwd=tmp_path) == {}
    assert probe_harness_auth([], env, cwd=tmp_path) == {}


def test_codex_cache_key_includes_cwd(tmp_path):
    runner = Codex()
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    env = {"CODEX_HOME": "/c"}
    codex_auth(env, cwd=a, runner=runner)
    codex_auth(env, cwd=a, runner=runner)
    assert len(runner.calls) == 2
    codex_auth(env, cwd=b, runner=runner)
    assert len(runner.calls) == 4


def test_codex_cache_key_includes_codex_home(tmp_path):
    runner = Codex()
    codex_auth({"CODEX_HOME": "/one"}, cwd=tmp_path, runner=runner)
    codex_auth({"CODEX_HOME": "/two"}, cwd=tmp_path, runner=runner)
    assert len(runner.calls) == 4


# ---------------------------------------------------------------------------
# C9: no secret value in any reason
# ---------------------------------------------------------------------------


def test_reasons_hold_no_secret(tmp_path):
    def fresh_codex(*args, **kwargs):
        # Same key every time: without a clear, the first definitive result would answer all.
        clear_codex_auth_cache()
        return codex_auth(*args, **kwargs)

    env = codex_home(tmp_path)
    leaky = {"auth file": TOKEN, "access_token": TOKEN, "model provider detail": TOKEN}
    reasons = [
        claude_auth({"ANTHROPIC_API_KEY": TOKEN}, runner=Spy()).reason,
        claude_auth({"ANTHROPIC_BASE_URL": f"https://{TOKEN}@proxy.invalid"}, runner=Spy()).reason,
        claude_auth({}, runner=Spy(stdout=claude_status(authMethod="console", orgId=TOKEN,
                                                         email=TOKEN))).reason,
        claude_auth({}, runner=Spy(stdout=claude_status(email=TOKEN, orgId=TOKEN))).reason,
        claude_auth({}, runner=Spy(stdout=claude_status(authMethod=TOKEN))).reason,
        claude_auth({}, runner=Spy(stdout=TOKEN, returncode=0)).reason,
        fresh_codex({**env, "OPENAI_API_KEY": TOKEN}, cwd=tmp_path, runner=Codex()).reason,
        fresh_codex({**env, "CODEX_API_KEY": TOKEN}, cwd=tmp_path, runner=Codex()).reason,
        fresh_codex({**env, "CODEX_ACCESS_TOKEN": TOKEN}, cwd=tmp_path, runner=Codex()).reason,
        fresh_codex(env, cwd=tmp_path, runner=Codex(login=f"Logged in using an API key - {TOKEN}\n")).reason,
        fresh_codex(env, cwd=tmp_path, runner=Codex(login=API_KEY_LOGIN)).reason,
        fresh_codex(env, cwd=tmp_path, runner=Codex(login=TOKEN)).reason,
        fresh_codex(env, cwd=tmp_path, runner=Codex(login=TOKEN, login_rc=1)).reason,
        fresh_codex(env, cwd=tmp_path, runner=Codex(report=doctor(extra=leaky))).reason,
        fresh_codex(env, cwd=tmp_path, runner=Codex(report=doctor(provider=TOKEN, extra=leaky))).reason,
        fresh_codex(env, cwd=tmp_path, runner=Codex(report=doctor(version=TOKEN, extra=leaky))).reason,
        fresh_codex(env, cwd=tmp_path, runner=Codex(report=TOKEN)).reason,
        fresh_codex(env, cwd=tmp_path, runner=Codex(raises=OSError(TOKEN))).reason,
    ]
    assert all(reasons)
    assert not [r for r in reasons if TOKEN in r or API_KEY_LOGIN.strip() in r]


# ---------------------------------------------------------------------------
# Real subprocess wiring: fake executables on a private PATH
# ---------------------------------------------------------------------------

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="shell-script fakes")


def _fake(bin_dir: Path, name: str, stdout: str, record: Path) -> None:
    script = bin_dir / name
    script.write_text(f"#!/bin/sh\npwd > '{record}'\nprintf '%s' '{stdout}'\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)


@posix_only
def test_real_subprocess_claude(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake(bin_dir, "claude", claude_status(), tmp_path / "rec")
    env = {"PATH": f"{bin_dir}{os.pathsep}/bin{os.pathsep}/usr/bin"}
    assert claude_auth(env).state == SUBSCRIPTION


@posix_only
def test_real_subprocess_codex_runs_in_cwd(tmp_path, monkeypatch):
    monkeypatch.setattr(harness_auth, "resolve_cli", _REAL_RESOLVE_CLI)
    bin_dir, ws = tmp_path / "bin", tmp_path / "ws"
    bin_dir.mkdir(), ws.mkdir()
    record = tmp_path / "rec"
    script = bin_dir / "codex"
    # Like codex 0.174: `login status` prints to stderr; only the network-only doctor answers.
    script.write_text(
        "#!/bin/sh\n"
        f"pwd >> '{record}'\n"
        'if [ "$1" = login ]; then echo "Logged in using ChatGPT" >&2; exit 0; fi\n'
        'if [ "$3" = --network-only ]; then printf \'%s\' \'' + doctor() + "'; exit 0; fi\n"
        "exit 9\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    env = {"PATH": f"{bin_dir}{os.pathsep}/bin{os.pathsep}/usr/bin"}
    assert codex_auth(env, cwd=ws).state == SUBSCRIPTION
    assert {Path(line).resolve() for line in record.read_text().split()} == {ws.resolve()}
