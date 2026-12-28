"""A Codex login as one string: ``llm-kit login codex`` makes it, ``codex_environment`` reads it.

Every login here is made up, and ``codex`` is a stand-in script.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import textwrap
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import codex_catalog_fixture as fx
from llm_kit import cli
from llm_kit.adapters import codex_catalog, codex_command, codex_image, codex_login
from llm_kit.adapters.claude_env import _claude_child_env
from llm_kit.adapters.codex_backend import CodexCliBackend
from llm_kit.adapters.codex_login import CodexLoginError, codex_environment
from llm_kit.adapters.opencode_backend import OpencodeCliBackend
from llm_kit.adapters.harness_auth import SUBSCRIPTION, UNKNOWN, clear_codex_auth_cache, codex_auth
from llm_kit.completion.types import BackendOptions
from llm_kit.dispatch.reachability import STATUS_REACHABLE, check_harness
from llm_kit.registry.model_endpoints import load_endpoint_registry
from llm_kit.relay import codex_appserver, resume
from llm_kit.relay.codex_appserver import CodexAppServer
from llm_kit.schema import formats
from llm_kit.schema.json_schema import validate

PACKAGE = Path(__file__).resolve().parents[2] / "packages" / "katsoft-llm-kit"
VARIABLE = "LLM_KIT_CODEX_LOGIN"
posix_only = pytest.mark.skipif(os.name != "posix", reason="the stand-in codex is a script with a shebang")


def login_document(**changes) -> dict:
    document = {
        "auth_mode": "chatgpt",
        "OPENAI_API_KEY": None,
        "tokens": {"id_token": "made-up-id", "access_token": "made-up-access", "refresh_token": "made-up-refresh"},
    }
    document.update(changes)
    return document


def credential_of(data: bytes) -> str:
    return "codex-login-1." + base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def made_up_credential(**changes) -> str:
    return credential_of(json.dumps(login_document(**changes)).encode())


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    home = tmp_path / "user"
    (home / ".codex").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv(VARIABLE, raising=False)
    clear_codex_auth_cache()
    yield
    clear_codex_auth_cache()


# ---------------------------------------------------------------------------
# import: the string becomes a Codex home of its own
# ---------------------------------------------------------------------------


def test_without_the_variable_the_environment_is_unchanged(tmp_path):
    env = {"CODEX_HOME": str(tmp_path / "codex"), "PATH": "/bin"}
    assert codex_environment(env) == env
    assert not (tmp_path / "codex").exists()


def test_an_empty_variable_counts_as_unset(tmp_path):
    env = {VARIABLE: "", "CODEX_HOME": str(tmp_path / "codex")}
    assert codex_environment(env) == {"CODEX_HOME": str(tmp_path / "codex")}
    assert not (tmp_path / "codex").exists()


def test_the_login_gets_a_home_of_its_own_and_the_string_goes_no_further(tmp_path):
    credential = made_up_credential()
    env = {VARIABLE: credential, "CODEX_HOME": str(tmp_path / "disk"), "PATH": "/bin"}
    child = codex_environment(env)
    home = tmp_path / "disk" / ("login-" + hashlib.sha256(credential.encode()).hexdigest()[:16])
    assert child == {"CODEX_HOME": str(home), "PATH": "/bin"}
    assert env[VARIABLE] == credential  # the input is not mutated
    assert json.loads((home / "auth.json").read_bytes()) == login_document()
    assert os.listdir(tmp_path / "disk") == [home.name]  # no staging folder stays
    if os.name == "posix":
        assert stat.S_IMODE(home.stat().st_mode) == 0o700
        assert stat.S_IMODE((home / "auth.json").stat().st_mode) == 0o600


def test_a_login_that_codex_renewed_is_kept_and_a_new_string_gets_a_new_home(tmp_path):
    env = {VARIABLE: made_up_credential(), "CODEX_HOME": str(tmp_path / "disk")}
    first = Path(codex_environment(env)["CODEX_HOME"])
    (first / "auth.json").write_text("renewed", encoding="utf-8")
    assert codex_environment(env)["CODEX_HOME"] == str(first)
    assert (first / "auth.json").read_text(encoding="utf-8") == "renewed"
    other = codex_environment({**env, VARIABLE: made_up_credential(note="second")})
    assert other["CODEX_HOME"] != str(first)
    assert (first / "auth.json").read_text(encoding="utf-8") == "renewed"


def test_the_process_that_wins_the_rename_keeps_its_folder(tmp_path, monkeypatch):
    real = os.rename

    def lose(source, target):
        os.makedirs(target)
        Path(target, "auth.json").write_text("the winner's", encoding="utf-8")
        real(source, target)

    monkeypatch.setattr(os, "rename", lose)
    child = codex_environment({VARIABLE: made_up_credential(), "CODEX_HOME": str(tmp_path / "disk")})
    home = Path(child["CODEX_HOME"])
    assert (home / "auth.json").read_text(encoding="utf-8") == "the winner's"
    assert os.listdir(tmp_path / "disk") == [home.name]


@pytest.mark.parametrize("where", ["unset", "codex", "inside", "link", "other-case"])
def test_codex_home_must_be_named_and_apart_from_the_users_own(tmp_path, where):
    own = tmp_path / "user" / ".codex"
    env = {VARIABLE: made_up_credential()}
    if where == "codex":
        env["CODEX_HOME"] = str(own)
    elif where == "inside":
        env["CODEX_HOME"] = str(own / "server")
    elif where == "link":
        if os.name != "posix":
            pytest.skip("a link needs a privilege on Windows")
        (tmp_path / "link").symlink_to(own, target_is_directory=True)
        env["CODEX_HOME"] = str(tmp_path / "link" / "server")
    elif where == "other-case":
        if not (tmp_path / "user" / ".CODEX").exists():
            pytest.skip("this disk tells the two spellings apart")
        env["CODEX_HOME"] = str(tmp_path / "user" / ".CODEX")
    with pytest.raises(CodexLoginError, match="CODEX_HOME") as raised:
        codex_environment(env)
    assert env[VARIABLE] not in str(raised.value)
    assert os.listdir(own) == []


CASES = json.loads((Path(__file__).resolve().parents[1] / "formats" / "codex-login" / "cases.json")
                   .read_text(encoding="ascii"))


SCHEMA = formats.load_schema(formats.CODEX_LOGIN_V1)


def named(cases: list) -> list:
    return [pytest.param(case, id=case["name"]) for case in cases]


@pytest.mark.parametrize("case", named(CASES["accepted"]))
def test_shared_accepted_case(tmp_path, case):
    child = codex_environment({VARIABLE: case["credential"], "CODEX_HOME": str(tmp_path / "disk")})
    assert child == {"CODEX_HOME": str(tmp_path / "disk" / case["home"])}
    assert Path(child["CODEX_HOME"], "auth.json").read_bytes() == case["auth_json"].encode("utf-8")
    assert validate(SCHEMA, json.loads(case["auth_json"])) == ()


@pytest.mark.parametrize("case", named([c for c in CASES["refused"] if c["rule"] in ("api-key", "auth-mode", "refresh-token")]))
def test_the_schema_refuses_what_a_reader_refuses_of_a_document(case):
    body = case["credential"].removeprefix("codex-login-1.")
    assert validate(SCHEMA, json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))) != ()


@pytest.mark.parametrize("case", named(CASES["refused"]))
def test_shared_refused_case_is_refused_before_anything_is_written(tmp_path, case):
    credential = case["credential"]
    with pytest.raises(CodexLoginError, match="subscription.*llm-kit login codex") as raised:
        codex_environment({VARIABLE: credential, "CODEX_HOME": str(tmp_path / "disk")})
    assert not (tmp_path / "disk").exists()
    # Neither the message nor a chained error carries the string or what it holds.
    assert credential not in str(raised.value) and "made-up" not in str(raised.value)
    assert raised.value.__cause__ is None and raised.value.__context__ is None


def test_a_claude_child_never_gets_the_string():
    assert _claude_child_env({VARIABLE: "x", "PATH": "/bin"}) == {"PATH": "/bin"}


# ---------------------------------------------------------------------------
# export: `llm-kit login codex`
# ---------------------------------------------------------------------------

STAND_IN = """\
    import json, os, subprocess, sys, time
    args = sys.argv[1:]
    mode = os.environ.get("FAKE_MODE", "browser")
    home = os.environ["CODEX_HOME"]
    if args[:2] == ["login", "status"]:
        sys.stderr.write("Logged in using " + ("an API key - x\\n" if mode == "api-key" else "ChatGPT\\n"))
    elif args[0] == "doctor":
        print(json.dumps({"schemaVersion": 1, "codexVersion": "0.0.0", "checks": {
            "config.load": {"status": "ok", "details": {"model provider": "openai"}}}}))
    else:
        record = {"argv": args, "home": home, "home_mode": os.stat(home).st_mode & 0o777,
                  "variables": sorted(k for k in os.environ if k in (
                      "LLM_KIT_CODEX_LOGIN", "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN"))}
        print("open this address to sign in", flush=True)
        if mode == "stop":
            record["grandchild"] = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]).pid
        with open(os.environ["FAKE_LOG"] + ".tmp", "w") as out:
            json.dump(record, out)
        os.replace(os.environ["FAKE_LOG"] + ".tmp", os.environ["FAKE_LOG"])
        if mode == "stop":
            time.sleep(60)
        if mode == "fail":
            sys.exit(1)
        # A browser sign-in also stores a key exchanged from the login; a device sign-in stores none.
        key = "made-up-exchanged-key" if mode == "browser" else None
        with open(os.path.join(home, "auth.json"), "w") as out:
            json.dump({"auth_mode": "chatgpt", "OPENAI_API_KEY": key, "tokens": {
                "id_token": "made-up-id", "access_token": "made-up-access", "refresh_token": "made-up-refresh"}}, out)
    """


@pytest.fixture
def stand_in(tmp_path, monkeypatch) -> Path:
    """A ``codex`` script named by ``LLM_KIT_CODEX_EXECUTABLE``; returns where it records its login."""
    script = tmp_path / "codex"
    script.write_text(f"#!{sys.executable}\n" + textwrap.dedent(STAND_IN), encoding="utf-8")
    script.chmod(0o755)
    (tmp_path / "temp").mkdir()
    monkeypatch.setenv("LLM_KIT_CODEX_EXECUTABLE", str(script))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "login.json"))
    monkeypatch.setenv("TMPDIR", str(tmp_path / "temp"))
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "temp"))
    return tmp_path / "login.json"


@posix_only
@pytest.mark.parametrize("device", [False, True], ids=["browser", "device"])
def test_login_prints_a_string_that_import_accepts(stand_in, tmp_path, monkeypatch, capfd, device):
    monkeypatch.setenv("FAKE_MODE", "device" if device else "browser")
    for name in (VARIABLE, "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN"):
        monkeypatch.setenv(name, "made-up-inherited")
    assert cli.main(["login", "codex", *(["--device-auth"] if device else [])]) == 0
    out, err = capfd.readouterr()
    assert "open this address" in err and "made-up" not in err
    record = json.loads(stand_in.read_text())
    assert record["argv"] == ["login", "-c", 'cli_auth_credentials_store="file"',
                              *(["--device-auth"] if device else [])]
    assert record["variables"] == [] and record["home_mode"] == 0o700
    assert Path(record["home"]).parent == tmp_path / "temp"
    assert os.listdir(tmp_path / "temp") == []  # the temporary home is gone
    # The whole of stdout is the string: no newline, no words. The exchanged API key is not in it.
    child = codex_environment({VARIABLE: out, "CODEX_HOME": str(tmp_path / "disk")})
    stored = json.loads(Path(child["CODEX_HOME"], "auth.json").read_bytes())
    assert stored["OPENAI_API_KEY"] is None and stored["tokens"]["refresh_token"] == "made-up-refresh"
    assert validate(SCHEMA, stored) == ()
    # The string holds no API key at all, so the one a browser sign-in got stays on this machine.
    assert b"exchanged-key" not in base64.urlsafe_b64decode(out.removeprefix("codex-login-1.") + "==")


@posix_only
@pytest.mark.parametrize("mode", ["fail", "api-key"])
def test_a_login_that_fails_or_is_no_subscription_prints_nothing(stand_in, tmp_path, monkeypatch, capfd, mode):
    monkeypatch.setenv("FAKE_MODE", mode)
    assert cli.main(["login", "codex"]) != 0
    out, err = capfd.readouterr()
    assert out == "" and "nothing was exported" in err
    assert os.listdir(tmp_path / "temp") == []


@posix_only
def test_login_refuses_a_terminal_before_it_starts_codex(stand_in, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    assert cli.main(["login", "codex"]) != 0
    out, err = capsys.readouterr()
    assert out == "" and "terminal" in err
    assert not stand_in.exists()


@posix_only
def test_a_stop_during_the_removal_does_not_cut_it_short(stand_in, tmp_path, monkeypatch, capfd):
    real = shutil.rmtree

    def stopped(*args, **kwargs):
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(0.05)
        real(*args, **kwargs)

    before = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, lambda *_: None)  # so that a signal the command does not take ends no test
    try:
        monkeypatch.setattr(shutil, "rmtree", stopped)
        assert cli.main(["login", "codex"]) == 0
    finally:
        signal.signal(signal.SIGTERM, before)
    assert capfd.readouterr().out.startswith("codex-login-1.")
    assert os.listdir(tmp_path / "temp") == []


def _gone(pid: int) -> bool:
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return not state or state.startswith("Z")


@posix_only
@pytest.mark.parametrize("name", ["SIGTERM", "SIGINT", "SIGHUP"])
def test_a_stopped_login_ends_codex_and_removes_the_home(stand_in, monkeypatch, name):
    number = getattr(signal, name)
    monkeypatch.setenv("FAKE_MODE", "stop")
    env = {**os.environ, "PYTHONPATH": str(PACKAGE / "src")}
    process = subprocess.Popen([sys.executable, "-m", "llm_kit.cli", "login", "codex"], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        end = time.monotonic() + 60
        while not stand_in.exists():
            assert process.poll() is None and time.monotonic() < end, "the login did not start"
            time.sleep(0.05)
        record = json.loads(stand_in.read_text())
        process.send_signal(number)
        out, _ = process.communicate(timeout=60)
    finally:
        process.kill()
    assert process.returncode == 128 + number and out == b""
    assert not Path(record["home"]).exists()
    assert _gone(record["grandchild"])


def test_the_public_names_are_listed_and_documented():
    surface = json.loads((PACKAGE / "public-surface.json").read_text(encoding="utf-8"))
    listed = {e["name"] for e in surface["entries"] if e["name"].startswith("llm_kit.adapters.codex_login.")}
    assert listed == {f"llm_kit.adapters.codex_login.{name}" for name in codex_login.__all__}
    for name in ("CodexLoginError", "codex_environment", "export_credential"):
        assert (getattr(codex_login, name).__doc__ or "").strip(), name


# ---------------------------------------------------------------------------
# every start of codex: the login's own home, and never the string
# every start of opencode, an agent that can run commands: never the string
# ---------------------------------------------------------------------------

OPENCODE = """\
    import json, os, pathlib, sys
    with open(pathlib.Path(__file__).parent / "opencode.jsonl", "a") as log:
        log.write(json.dumps({"argv": sys.argv[1:], "login": "LLM_KIT_CODEX_LOGIN" in os.environ}) + "\\n")
    if sys.argv[1:] != ["--version"]:
        sys.stdin.read()
    print("1.0.0")
    """

# Answers every codex command llm-kit runs, and records each start.
STARTS = """\
    import json, os, pathlib, sys
    args = sys.argv[1:]
    here = pathlib.Path(__file__).parent
    home = os.environ.get("CODEX_HOME", "")
    with open(here / "starts.jsonl", "a") as log:
        log.write(json.dumps({"argv": args, "home": home, "login": "LLM_KIT_CODEX_LOGIN" in os.environ}) + "\\n")
    if args == ["--version"]:
        print("codex-cli " + json.loads((here / "cache.json").read_text())["client_version"])
    elif args[:2] == ["login", "status"]:
        sys.stderr.write("Logged in using ChatGPT\\n")
    elif args[0] == "doctor":
        print(json.dumps({"schemaVersion": 1, "codexVersion": "0.0.0", "checks": {
            "config.load": {"status": "ok", "details": {"model provider": "openai"}}}}))
    elif args[:2] == ["debug", "models"]:
        (pathlib.Path(home) / "models_cache.json").write_text((here / "cache.json").read_text())
        print((here / "printed.json").read_text())
    elif args[0] == "exec":
        sys.stdin.read()
        thread = "0198f3a2-0000-7000-8000-000000000001"
        print(json.dumps({"type": "thread.started", "thread_id": thread}))
        if "-o" in args:
            pathlib.Path(args[args.index("-o") + 1]).write_text("done")
        folder = pathlib.Path(home, "generated_images", thread)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "exec-1.png").write_bytes(b"made-up picture")
        hook = os.environ.get("LLM_KIT_CODEX_HOOK_DIR")
        if hook:  # a picture run: what the package's hook leaves after the image tool
            pathlib.Path(hook, "exact.json").write_text(json.dumps({"call": "exec-1"}))
        print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "done"}}))
    elif args[0] == "app-server" and any(arg.startswith("hooks.PreToolUse=") for arg in args):
        command = json.loads(next(arg for arg in args if arg.startswith("hooks.PreToolUse=")).split("command=")[1]
                             .split(",timeout=")[0])
        hooks = [{"key": event, "command": command, "source": "sessionFlags", "currentHash": "sha256:0"}
                 for event in ("pre", "post")]
        for line in sys.stdin:
            request = json.loads(line)
            if request.get("method") == "hooks/list":
                print(json.dumps({"id": request["id"], "result": {"data": [{"hooks": hooks}]}}), flush=True)
    else:
        os.execv(sys.executable, [sys.executable, str(here / "app_server.py"), *args])
    """


@posix_only
def test_every_start_of_codex_and_opencode_is_kept_from_the_login_string(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    program = bin_dir / "codex"
    program.write_text(f"#!{sys.executable}\n" + textwrap.dedent(STARTS), encoding="utf-8")
    program.chmod(0o755)
    (bin_dir / "app_server.py").write_text(
        (Path(__file__).parent / "fixtures" / "fake_codex_app_server.py").read_text(encoding="utf-8"),
        encoding="utf-8")
    fresh = fx.cache(fetched_at=datetime.now(timezone.utc))
    (bin_dir / "cache.json").write_text(json.dumps(fresh), encoding="utf-8")
    (bin_dir / "printed.json").write_text(json.dumps(fx.printed()), encoding="utf-8")
    registry = tmp_path / "model-endpoints.yaml"
    registry.write_text(
        "version: 1\nmodels:\n  artist:\n    harness: codex\n    model_family: sol\n    effort: low\n"
        "    output: image\n    tier: 1\n    family: openai\n", encoding="utf-8")
    monkeypatch.setenv("MODEL_ENDPOINTS_REGISTRY", str(registry))
    monkeypatch.setenv("LLM_KIT_CODEX_EXECUTABLE", str(program))
    for name in ("CODEX_API_KEY", "OPENAI_API_KEY", "CODEX_ACCESS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    credential = made_up_credential()
    disk = tmp_path / "disk"
    monkeypatch.setenv("CODEX_HOME", str(disk))
    monkeypatch.setenv(VARIABLE, credential)
    login_home = str(disk / ("login-" + hashlib.sha256(credential.encode()).hexdigest()[:16]))
    log = bin_dir / "starts.jsonl"

    def starts() -> list:
        records = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        log.unlink(missing_ok=True)
        assert records and not any(record["login"] for record in records), records
        return records

    # The availability probe needs no login: it gets neither the string nor a login home.
    assert codex_command._detect_codex_uncached(timeout=60).available
    assert [record["home"] for record in starts()] == [str(disk)] and not disk.exists()

    def check(expected: str) -> None:
        records = starts()
        assert {record["home"] for record in records} == {login_home}, records
        assert any(record["argv"][0] == expected for record in records), records

    # 1. The login check.
    assert codex_auth(cwd=tmp_path).state == SUBSCRIPTION
    check("login")
    # 2. The runner: the catalogue, a completion and a picture.
    codex_catalog.read_codex_catalog(tmp_path)
    check("debug")
    CodexCliBackend().complete("system", "user", model="gpt-6.2-sol", options=BackendOptions(cwd=tmp_path))
    check("exec")
    entry = load_endpoint_registry().entries["artist"]
    picture = codex_image.make_picture(entry, "a kite", width=64, height=64, references=[], timeout=60, cwd=tmp_path)
    assert picture.data == b"made-up picture"
    # The picture route also asks the app server for its hook's hashes, in the login's home.
    assert "app-server" in [record["argv"][0] for record in map(json.loads, log.read_text().splitlines())]
    check("exec")
    # 3. The app server: a new thread's channel (it inherits) and a resumed turn (an environment of its own).
    app = CodexAppServer([str(program), "app-server"], cwd=str(tmp_path))
    app.start()
    app.close()
    check("app-server")

    class Stop(Exception):
        pass

    def spy(argv, *, cwd, env, client_name):
        server = CodexAppServer([str(program), "app-server"], cwd=cwd, env=env)
        server.start()
        server.close()
        raise Stop

    monkeypatch.setattr(codex_appserver, "CodexAppServer", spy)
    active = SimpleNamespace(job=SimpleNamespace(cwd=str(tmp_path), tag="made-up-tag"))
    with pytest.raises(Stop):
        resume.ResumeRunner._run_codex(SimpleNamespace(_codex_prefix=[str(program)]), active, 0.0)
    check("app-server")

    # OpenCode: the version probe and a run.
    opencode = bin_dir / "opencode"
    opencode.write_text(f"#!{sys.executable}\n" + textwrap.dedent(OPENCODE), encoding="utf-8")
    opencode.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    assert check_harness("opencode", timeout=60).status == STATUS_REACHABLE
    OpencodeCliBackend().complete("system", "user", model="made-up/model", options=BackendOptions(cwd=tmp_path))
    records = [json.loads(line) for line in (bin_dir / "opencode.jsonl").read_text().splitlines()]
    assert [record["argv"][0] for record in records] == ["--version", "run"]
    assert not any(record["login"] for record in records), records

    # A new credential is judged anew, in its own home.
    monkeypatch.setenv(VARIABLE, made_up_credential(note="second"))
    assert codex_auth(cwd=tmp_path).state == SUBSCRIPTION
    records = starts()
    assert {record["home"] for record in records} != {login_home} and any(r["argv"][0] == "login" for r in records)


def test_a_login_that_cannot_be_used_makes_the_login_check_say_why(tmp_path):
    verdict = codex_auth({VARIABLE: made_up_credential()}, cwd=tmp_path)
    assert verdict.state == UNKNOWN and "CODEX_HOME" in verdict.reason
