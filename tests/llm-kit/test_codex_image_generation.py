"""``llm-kit image generate`` on a Codex harness entry (``output: image``).

The tests run a fake ``codex`` program: it answers ``login status``, ``doctor``,
``--version``, ``debug models``, ``app-server`` (``hooks/list``) and ``exec`` as
the CLI does. In a run it runs the trusted hooks around its image tool, which
gets one word as its prompt from the model, writes its picture where Codex writes
one (``$CODEX_HOME/generated_images/<thread id>/<call id>.png``), and logs each
call. No network, login or quota is needed.

Run: ``uv run --extra dev pytest tests/llm-kit/test_codex_image_generation.py``.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import signal
import struct
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

import codex_catalog_fixture as fx
from llm_kit.adapters import codex_image
from llm_kit.adapters.codex_command import build_codex_exec_argv
from llm_kit.adapters.harness_auth import clear_codex_auth_cache
from llm_kit.adapters.image_generation import ImageGenerationError, generate_image
from llm_kit.cli import main
from llm_kit.dispatch.endpoint_resolver import EndpointResolver
from llm_kit.dispatch.factory import create_backend
from llm_kit.dispatch.pipeline_backends import ConfiguredBackendFactory
from llm_kit.registry.model_endpoints import load_endpoint_registry
from llm_kit.registry.models import EndpointResolveError
from test_harness_auth import API_KEY_LOGIN, CHATGPT_LOGIN, doctor
from test_image_generation import _png
from test_runner_stops_processes import HOLD, assert_ended, end_leftovers, held

THREAD = "01a169d7-9be6-7a73-acdc-e42674bb0079"
#: The id of the one image tool call of a fake run, and the name Codex gives its picture.
CALL, PICTURE = "exec-0f4c:0", "exec-0f4c_0.png"
DECLINE = "Your request was rejected by the safety system. safety_violations=[violence]."
SENTENCE = "Your request was rejected by the safety system."
SIGN_IN = "codex is not signed in with a ChatGPT subscription. Sign in on this machine"
SRC = Path(__file__).resolve().parents[2] / "packages/katsoft-llm-kit/src"
posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows ends a process without running its handlers")

FAKE = HOLD + '''
import hashlib, json, os, pathlib, re, shutil, subprocess, sys, time
here = pathlib.Path(__file__).parent
plan = json.loads((here / "plan.json").read_text())
args = sys.argv[1:]
stdin = sys.stdin.buffer.read().decode("utf-8") if args[0] == "exec" else ""  # as codex reads it, line breaks too
with (here / "calls.jsonl").open("a") as log:
    log.write(json.dumps({"argv": args, "stdin": stdin, "cwd": os.getcwd(),
                          "rust_log": os.environ.get("RUST_LOG")}) + "\\n")
stage = {"login": "login", "doctor": "doctor", "--version": "version", "debug": "catalogue", "app-server": "hooks",
         "exec": "picture"}[args[0]]
if plan.get("hold") == stage != "picture":
    hold(here)

def hooks():
    """The session's hooks as codex reads them from its `-c` settings, by event."""
    found = {}
    for setting in args:
        head = re.match(r'hooks\\.(PreToolUse|PostToolUse)=', setting)
        if head:
            command = json.loads(re.search(r'command=("(?:[^"\\\\]|\\\\.)*")', setting).group(1))
            found[head.group(1)] = {"command": command, "block": 'onFailure="block"' in setting,
                                    "key": "/<session-flags>/config.toml:%s:0:0" % head.group(1).lower(),
                                    "hash": "sha256:" + hashlib.sha256((head.group(1) + command).encode()).hexdigest()}
    return found

def trusted(hook):
    state = [setting for setting in args if setting.startswith("hooks.state=")]
    pairs = re.findall(r'("(?:[^"\\\\]|\\\\.)*")=\\{trusted_hash=("(?:[^"\\\\]|\\\\.)*")\\}', state[0]) if state else []
    return (hook["key"], hook["hash"]) in [(json.loads(key), json.loads(value)) for key, value in pairs]

def run_hook(hook, event, **more):
    # As codex 0.174.0 does: PowerShell on Windows, which gets these lines after the command; a shell's -c elsewhere.
    command = ["/bin/sh", "-c", hook["command"]]
    if os.name == "nt":
        command = [shutil.which("pwsh") or "powershell", "-NoProfile", "-Command",
                   hook["command"] + "\\nif ($?) { exit 0 }\\nif ($LASTEXITCODE) { exit $LASTEXITCODE }\\nexit 1"]
    call = json.dumps({"hook_event_name": event, "tool_name": "image_gen__imagegen", "tool_use_id": plan["call"], **more})
    return subprocess.run(command, input=call.encode(), capture_output=True)

def image_tool():
    """The model's one call of the image tool, with the hooks around it."""
    if plan.get("lingers"):  # recorded before the picture: codex can be ended from the moment the hook has seen it
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        (here / "held.json").write_text(json.dumps([os.getpid(), child.pid]), encoding="utf-8")
    known = {event: hook for event, hook in hooks().items() if not plan.get("unhooked") and trusted(hook)}
    given = {"prompt": "PROMPT"}
    if "PreToolUse" in known:
        done = run_hook(known["PreToolUse"], "PreToolUse", tool_input=given)
        if done.returncode and known["PreToolUse"]["block"]:
            sys.stderr.write("hook blocked the tool: " + done.stderr.decode(errors="replace"))
            return
        if not done.returncode:
            given = json.loads(done.stdout)["hookSpecificOutput"]["updatedInput"]
    (here / "tool.json").write_text(json.dumps(given), encoding="utf-8")
    folder = pathlib.Path(os.environ["CODEX_HOME"], "generated_images", plan["thread"])
    folder.mkdir(parents=True)
    (folder / plan["file"]).write_bytes(bytes.fromhex(plan["picture"]))
    if plan.get("hold") == "picture":
        sys.stdout.flush()
        hold(here)
    if "PostToolUse" in known:
        if plan.get("changed"):
            given = {**given, "prompt": given["prompt"] + " and a second kite"}
        done = run_hook(known["PostToolUse"], "PostToolUse", tool_input=given, tool_response={"image": "x" * 2000000})
        assert not done.returncode or plan["call"] is None, done.stderr

if args[:2] == ["login", "status"]:
    sys.stderr.write(plan["login"])
elif args[0] == "doctor":
    print(plan["doctor"])
elif args[0] == "--version":
    print("codex-cli " + plan["version"])
elif args[:2] == ["debug", "models"]:
    print((here / "models.json").read_text())
elif args[0] == "app-server":
    listed = [{"key": hook["key"], "command": hook["command"], "source": "sessionFlags", "currentHash": hook["hash"]}
              for hook in hooks().values() if not plan.get("no_hooks")]
    for line in sys.stdin:
        request = json.loads(line)
        if request.get("method") == "hooks/list":
            print(json.dumps({"id": request["id"], "result": {"data": [{"hooks": listed}]}}), flush=True)
else:
    time.sleep(plan.get("sleep", 0))
    print(json.dumps({"type": "thread.started", "thread_id": plan["thread"]}), flush=True)
    if plan.get("picture"):
        image_tool()
    if plan.get("lingers"):
        time.sleep(60)
    sys.stderr.write(plan.get("log", ""))
    if plan.get("echo_prompt"):
        sys.stderr.write(stdin)
    if plan.get("event_error"):
        print(json.dumps({"type": "error", "message": plan["event_error"]}))
    print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": plan["says"]}}))
    if plan.get("error"):
        print(json.dumps({"type": "turn.failed", "error": {"message": plan["error"]}}))
    sys.exit(plan.get("exit", 0))
'''


class FakeCodexProgram:
    """The fake program, its plan, and what it was asked."""

    def __init__(self, folder: Path, home: Path) -> None:
        self.folder, self.home = folder, home
        self.plan = {"login": CHATGPT_LOGIN, "doctor": doctor(), "version": fx.CLI_VERSION, "thread": THREAD,
                     "call": CALL, "file": PICTURE, "picture": _png(48, 32).hex(), "says": "done"}
        self.set()

    def set(self, **changes) -> None:
        self.plan.update(changes)
        (self.folder / "plan.json").write_text(json.dumps(self.plan), encoding="utf-8")

    def runs(self, command: str = "exec") -> list:
        """The ``codex exec`` calls, or those of another command."""
        log = self.folder / "calls.jsonl"
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return [call for call in calls if call["argv"][0] == command]

    def tool_prompt(self) -> str:
        """The prompt the image tool of the last run got."""
        return json.loads((self.folder / "tool.json").read_text(encoding="utf-8"))["prompt"]


@pytest.fixture
def codex(monkeypatch, tmp_path):
    folder, home = tmp_path / "bin", tmp_path / "codex-home"
    folder.mkdir()
    script = folder / "fake.py"
    script.write_text(FAKE, encoding="utf-8")
    if os.name == "nt":
        program = folder / "codex.cmd"
        program.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        program = folder / "codex"
        program.write_text(f"#!{sys.executable}\n{FAKE}", encoding="utf-8")
        program.chmod(0o755)
    (folder / "models.json").write_text(json.dumps(fx.printed()), encoding="utf-8")
    fx.write_cache(home, fx.cache(fetched_at=datetime.now(timezone.utc)))
    registry = tmp_path / "model-endpoints.yaml"
    registry.write_text(
        "version: 1\nmodels:\n"
        "  artist:\n    harness: codex\n    model_family: sol\n    effort: low\n    output: image\n"
        "    tier: 1\n    family: openai\n"
        "  painter:\n    base_url: http://127.0.0.1:9/v1\n    model: test-image\n    output: image\n"
        "    billing: {mode: unmetered, owner: self}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MODEL_ENDPOINTS_REGISTRY", str(registry))
    monkeypatch.setenv("LLM_KIT_CODEX_EXECUTABLE", str(program))
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("LLM_KIT_CONSENT_FILE", str(tmp_path / "no-consent-file.yaml"))
    for name in ("CODEX_API_KEY", "OPENAI_API_KEY", "CODEX_ACCESS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    clear_codex_auth_cache()
    yield FakeCodexProgram(folder, home)
    end_leftovers(folder)
    clear_codex_auth_cache()


def generate(output: Path, *extra: str, model: str = "artist", prompt: str = "a red kite") -> int:
    return main(["image", "generate", "--model", model, "--prompt", prompt, "--output", str(output), *extra])


# --- the registry ------------------------------------------------------------------------


def test_a_codex_entry_can_declare_image_output(codex):
    entry = load_endpoint_registry().entries["artist"]
    assert (entry.kind, entry.harness, entry.output, entry.model_family) == ("harness", "codex", "image", "sol")


@pytest.mark.parametrize("entry, words", [
    ("harness: claude\n    model: opus\n    output: image", "codex"),
    ("harness: codex\n    model_family: sol\n    output: video", "expected text or image"),
])
def test_a_harness_entry_with_unusable_output_is_skipped_with_a_note(tmp_path, entry, words):
    path = tmp_path / "endpoints.yaml"
    path.write_text(f"version: 1\nmodels:\n  bad:\n    {entry}\n", encoding="utf-8")
    registry = load_endpoint_registry({"MODEL_ENDPOINTS_REGISTRY": str(path)})
    assert "bad" not in registry.entries
    assert any("'bad'" in note and "output" in note and words in note for note in registry.notes)


# --- one picture -------------------------------------------------------------------------


def test_a_picture_is_made_on_the_subscription_and_reported(codex, tmp_path, capsys):
    output = tmp_path / "out" / "kite.png"
    assert generate(output, "--width", "1536", "--height", "1024") == 0
    assert output.read_bytes() == _png(48, 32)
    report = json.loads(capsys.readouterr().out)
    assert (report["status"], report["endpoint"], report["model"]) == ("completed", "artist", "gpt-6.2-sol")
    # Codex's image tool takes no size: the report gives the size it made and the size that was asked for.
    assert (report["width"], report["height"]) == (48, 32)
    assert (report["requested_width"], report["requested_height"]) == (1536, 1024)
    run, = codex.runs()
    assert "a red kite" in run["stdin"] and "3:2" in run["stdin"] and "1536x1024" in run["stdin"]
    assert not any("a red kite" in part for part in run["argv"])


def values(argv: list, flag: str) -> list:
    return [argv[i + 1] for i, part in enumerate(argv) if part == flag]


def permitted(argv: list) -> Path:
    """The one folder that the run's permission profile lets codex's tools read, beside what codex needs."""
    settings = values(argv, "-c")
    assert 'default_permissions="llm_kit"' in settings
    profile, = [setting for setting in settings if setting.startswith("permissions.")]
    key, value = profile.split("=", 1)
    assert key == "permissions.llm_kit.filesystem"
    head, tail = '{":minimal"="read", ', '="read"}'
    assert value.startswith(head) and value.endswith(tail), value
    return Path(json.loads(value[len(head):-len(tail)]))


def test_the_run_reads_its_own_folder_and_no_user_config_or_project_document(codex, tmp_path):
    assert generate(tmp_path / "kite.png") == 0
    run, = codex.runs()
    argv = run["argv"]
    # `-s` would name a sandbox mode, which reads the whole disk; codex takes none beside a permission profile.
    assert "-s" not in argv and "--sandbox" not in argv
    folder = permitted(argv)
    # The real path, which the system's sandbox compares. It is the run's own, not the caller's, and it goes with the run.
    assert Path(run["cwd"]).parent == folder and Path(values(argv, "-C")[0]) == Path(run["cwd"])
    assert folder != tmp_path.resolve() and tmp_path.resolve() not in folder.parents[:1]
    assert not folder.exists()
    assert "--ignore-user-config" in argv
    assert not any("network_access=true" in part for part in argv)
    assert 'approval_policy="never"' in argv  # nobody, a reviewer model included, can approve a step out of the sandbox
    assert argv[argv.index("-m") + 1] == "gpt-6.2-sol" and "model_reasoning_effort=low" in argv


#: A prompt can hold a stranger's words, so a picture run has no tool but the image tool: not the signed-in person's
#: connected apps, no web search. These are the settings that `@katsoft/llm-kit-send` gives for the same.
TOOLS_OFF = (
    'web_search="disabled"', "features.shell_tool=false", "features.apps=false", "features.plugins=false",
    "features.remote_plugin=false", "features.multi_agent=false", "features.browser_use=false",
    "features.computer_use=false", "features.goals=false", "features.view_image=false", "features.shell_snapshot=false",
    "agents.enabled=false", "skills.include_instructions=false", "skills.bundled.enabled=false",
    "project_doc_max_bytes=0", 'instructions="You only relay one request to the image tool."', 'model_provider="openai"',
)


def test_the_run_has_no_tool_but_the_image_tool(codex, tmp_path):
    assert generate(tmp_path / "kite.png") == 0
    argv = codex.runs()[0]["argv"]
    settings = values(argv, "-c")
    assert [setting for setting in TOOLS_OFF if setting not in settings] == []
    keys = [setting.split("=", 1)[0] for setting in settings]
    assert sorted(keys) == sorted(set(keys))  # no setting twice
    assert "--ignore-rules" in argv  # nothing of the user's rules either


@pytest.mark.parametrize("version", ["0.173.9", "0.99.0", "made-up"])
def test_a_codex_that_may_read_any_file_is_refused_before_it_runs(codex, tmp_path, capsys, version):
    codex.set(version=version)
    fx.write_cache(codex.home, fx.cache(fetched_at=datetime.now(timezone.utc), client_version=version))
    assert generate(tmp_path / "kite.png") == 1
    error = capsys.readouterr().err
    assert f'codex --version said "codex-cli {version}"' in error
    assert "needs codex 0.174.0 or newer" in error and "update codex" in error
    assert codex.runs() == [] and not (tmp_path / "kite.png").exists()


@pytest.mark.parametrize("version", ["0.174.0", "0.181.0-alpha.23", "1.0.0"])
def test_the_first_checked_codex_and_newer_ones_make_pictures(codex, tmp_path, version):
    codex.set(version=version)
    fx.write_cache(codex.home, fx.cache(fetched_at=datetime.now(timezone.utc), client_version=version))
    assert generate(tmp_path / "kite.png") == 0


def test_a_picture_leaves_no_saved_codex_session_and_other_runs_are_as_before(codex, tmp_path):
    assert generate(tmp_path / "kite.png") == 0
    assert "--ephemeral" in codex.runs()[0]["argv"]
    # The permission profile and the missing `-s` are of picture runs only.
    text_run = build_codex_exec_argv(root=tmp_path, argv_prefix=["codex"])
    assert "--ephemeral" not in text_run and values(text_run, "-s") == ["workspace-write"]
    assert not any("permissions" in part for part in text_run)
    assert "--ignore-rules" not in text_run and not set(TOOLS_OFF) & set(text_run)


def test_the_copy_in_the_codex_home_is_removed_and_other_threads_are_kept(codex, tmp_path):
    other = codex.home / "generated_images" / "another-thread" / "ig_1.png"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"theirs")
    assert generate(tmp_path / "kite.png") == 0
    assert [path.name for path in (codex.home / "generated_images").iterdir()] == ["another-thread"]
    assert other.read_bytes() == b"theirs"


def test_references_reach_the_tool_from_the_conversation_in_order(codex, tmp_path):
    for name, size in (("one.png", 16), ("two.png", 32)):
        (tmp_path / name).write_bytes(_png(size, size))
    assert generate(tmp_path / "kite.png", "--reference", "one.png", "--reference", "two.png") == 0
    run, = codex.runs()
    attached = [Path(path) for path in values(run["argv"], "-i")]
    # Copies in the run's own folder: the caller's paths are neither readable nor shown to the model.
    assert [path.name for path in attached] == ["picture-1.png", "picture-2.png"]
    assert [path.parent for path in attached] == [permitted(run["argv"])] * 2
    assert "num_last_images_to_include 2" in run["stdin"] and "no file paths" in run["stdin"]


def test_a_run_without_references_names_no_attached_picture(codex, tmp_path):
    assert generate(tmp_path / "kite.png") == 0
    assert "num_last_images_to_include" not in codex.runs()[0]["stdin"]


# --- the exact prompt, and no hook but this package's ---------------------------------------


def test_the_image_tool_gets_the_exact_prompt_which_the_model_does_not_write(codex, tmp_path):
    prompt = 'A "red" kite\'s $HOME `id` %PATH% & </prompt>\n\tsecond line, \u00e9toile \u2602. ' + "A long line. " * 3000
    source = tmp_path / "prompt.txt"
    source.write_bytes(prompt.encode("utf-8"))
    assert main(["image", "generate", "--model", "artist", "--prompt-file", str(source),
                 "--output", str(tmp_path / "kite.png")]) == 0
    assert codex.tool_prompt() == f"Square picture, 1:1 (1024x1024).\n{prompt}"
    run, = codex.runs()
    # The model reads the prompt and is told to write one word; the prompt is never on a command line.
    assert codex.tool_prompt() in run["stdin"] and "one word PROMPT" in run["stdin"]
    assert not any("kite" in part for part in run["argv"])


def test_the_run_trusts_the_hook_of_this_package_and_bypasses_no_trust(codex, tmp_path):
    assert generate(tmp_path / "kite.png") == 0
    argv = codex.runs()[0]["argv"]
    assert not any("bypass" in part for part in argv)
    settings = values(argv, "-c")
    assert "features.hooks=true" in settings and "--ignore-user-config" in argv
    hooks = [setting for setting in settings if setting.startswith("hooks.")]
    assert sorted(setting.split("=")[0] for setting in hooks) == ["hooks.PostToolUse", "hooks.PreToolUse", "hooks.state"]
    state = next(setting for setting in hooks if setting.startswith("hooks.state="))
    assert state.count("trusted_hash") == 2 and state.count("session-flags") == 2
    pre = next(setting for setting in hooks if setting.startswith("hooks.PreToolUse="))
    assert 'matcher="image_gen.*"' in pre and 'onFailure="block"' in pre and "codex_image_hook.py" in pre


def test_codex_is_asked_for_the_hashes_once_in_a_process(codex, tmp_path):
    assert generate(tmp_path / "one.png") == 0
    assert generate(tmp_path / "two.png") == 0
    assert len(codex.runs("app-server")) == 1 and len(codex.runs()) == 2


@pytest.mark.parametrize("plan", [
    {"unhooked": True}, {"changed": True},
    # A call with an empty id or none proves nothing, also beside the picture codex names so for an empty id.
    {"call": "", "file": "generated_image.png"}, {"call": None, "file": "generated_image.png"},
])
def test_a_picture_that_the_hook_did_not_see_made_from_the_exact_prompt_is_not_used(codex, tmp_path, capsys, plan):
    codex.set(**plan)
    assert generate(tmp_path / "kite.png") == 1
    assert "without this package's hook putting the exact prompt in" in capsys.readouterr().err
    assert not (tmp_path / "kite.png").exists()
    assert not (codex.home / "generated_images" / THREAD).exists()


def test_a_codex_that_lists_no_hook_of_this_package_makes_no_picture(codex, tmp_path, capsys):
    codex.set(no_hooks=True)
    assert generate(tmp_path / "kite.png") == 1
    assert "does not list this package's hook" in capsys.readouterr().err
    assert codex.runs() == []


@posix_only
def test_codex_is_ended_with_every_process_below_it_once_the_picture_is_ready(codex, tmp_path):
    codex.set(lingers=True)
    assert generate(tmp_path / "kite.png", "--timeout", "30") == 0
    assert (tmp_path / "kite.png").read_bytes() == _png(48, 32)
    assert_ended(held(codex.folder, seconds=0))


@pytest.mark.parametrize("tiers, asked, sent", [
    (["priority", "ultrafast"], None, "ultrafast"),
    (["priority", "ultrafast"], "priority", "priority"),
    (["priority", "ultrafast"], "none", None),
    (["priority"], None, None),
])
def test_the_service_tier_is_ultrafast_when_the_model_lists_it(codex, tmp_path, tiers, asked, sent):
    models = fx.remote_models()
    for record in models:
        record["service_tiers"] = [{"id": tier, "name": tier} for tier in tiers]
    (codex.folder / "models.json").write_text(json.dumps(fx.printed(models)), encoding="utf-8")
    fx.write_cache(codex.home, fx.cache(models, fetched_at=datetime.now(timezone.utc)))
    assert generate(tmp_path / "kite.png", *([] if asked is None else ["--service-tier", asked])) == 0
    settings = values(codex.runs()[0]["argv"], "-c")
    assert [setting for setting in settings if setting.startswith("service_tier=")] == (
        [] if sent is None else [f'service_tier="{sent}"'])


def test_the_hook_command_is_quoted_for_the_shell_of_each_system():
    python, script = "/opt/my tools/it's/python", Path("/pkg dir/codex_image_hook.py")
    assert shlex.split(codex_image._hook_command(python, script, windows=False)) == [python, "-I", str(script)]
    # PowerShell: each word single-quoted, with every mark that would end it doubled.
    assert codex_image._hook_command("C:/o'brien\u2019s $HOME & (x)/py.exe", script, windows=True) == (
        f"& 'C:/o''brien\u2019\u2019s $HOME & (x)/py.exe' -I '{script}'")
    # Settings reach a Windows batch launcher as they are, or the run is refused.
    for setting in codex_image._hook_settings('"C:/a&b/py.exe" -I "C:/100%/<h>.py"'):
        assert not re.search(r"[&|^<>%!\r\n]", setting)


# --- it never spends ---------------------------------------------------------------------


@pytest.mark.parametrize("login, variable, words", [
    (API_KEY_LOGIN, None, "API key"),
    (CHATGPT_LOGIN, "OPENAI_API_KEY", "OPENAI_API_KEY is set"),
    ("Not logged in\n", None, "unknown"),
])
def test_anything_but_a_chatgpt_login_is_refused_before_the_run(codex, tmp_path, monkeypatch, capsys, login, variable, words):
    codex.set(login=login)
    if variable:
        monkeypatch.setenv(variable, "sk-test")
    assert generate(tmp_path / "kite.png") == 1
    error = capsys.readouterr().err
    assert "cost consent" in error and words.lower() in error.lower()
    assert codex.runs() == [] and not (tmp_path / "kite.png").exists()


# --- failures ----------------------------------------------------------------------------


@pytest.mark.parametrize("plan, words", [
    ({"picture": None, "says": DECLINE}, "rejected by the safety system"),
    ({"picture": None, "says": "", "error": "usage limit reached", "exit": 1}, "usage limit reached"),
    ({"picture": None, "says": "done"}, "codex gave no reason"),
    ({"picture": b"GIF89a, not a PNG".hex()}, "PNG"),
])
def test_a_run_with_no_usable_picture_fails_with_the_words_of_codex(codex, tmp_path, capsys, plan, words):
    codex.set(**plan)
    assert generate(tmp_path / "kite.png") == 1
    assert words in capsys.readouterr().err
    assert not (tmp_path / "kite.png").exists()


def reports(capsys) -> tuple[list[dict], str]:
    """The JSON lines of stdout, and stderr."""
    captured = capsys.readouterr()
    return [json.loads(line) for line in captured.out.splitlines()], captured.err


@pytest.mark.parametrize("plan, reason", [
    ({"says": "", "error": "Your request was rejected by the Safety System."},
     "Your request was rejected by the Safety System."),
    ({"says": "", "event_error": "400 moderation_blocked", "exit": 1}, f"{SENTENCE} 400 moderation_blocked"),
    ({"says": "safety_violations=[violence]"}, f"{SENTENCE} safety_violations=[violence]"),
    ({"says": "That request breaks our Content Policy."}, f"{SENTENCE} That request breaks our Content Policy."),
    ({"says": "I can't help with that."}, f"{SENTENCE} I can't help with that."),
    ({"says": "I can\u2019t assist with this picture."}, f"{SENTENCE} I can\u2019t assist with this picture."),
    ({"says": "I cannot help with that."}, f"{SENTENCE} I cannot help with that."),
    ({"says": "I am unable to assist with that."}, f"{SENTENCE} I am unable to assist with that."),
])
def test_a_decline_is_reported_as_one_json_line(codex, tmp_path, capsys, plan, reason):
    codex.set(picture=None, **plan)
    assert generate(tmp_path / "kite.png") == 1
    lines, error = reports(capsys)
    assert lines == [{"protocol": 1, "kind": "image", "status": "declined", "endpoint": "artist", "reason": reason}]
    assert reason in error
    assert not (tmp_path / "kite.png").exists()


# --- the reason from codex's log: it has the tool's own words, which the model can lose --------


CASES = json.loads((Path(__file__).resolve().parents[1] / "formats" / "codex-failed-picture" / "cases.json")
                   .read_text(encoding="utf-8"))["cases"]
#: How the message of each reason of the shared cases starts.
STARTS = {
    "moderation_blocked": SENTENCE[:-1],
    "codex_quota": "the Codex subscription limit is used up: ",
    "rate_limit_exceeded": "too many requests on the Codex subscription: ",
    "codex_login": SIGN_IN,
    "codex_failed": "codex made no picture (exit ",
}


def logged(*lines: str) -> str:
    return "".join(f"{line}\n" for line in lines)


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_the_reason_comes_from_the_log_of_the_failed_tool(codex, tmp_path, capsys, case):
    codex.set(picture=None, says=case["said"], log=logged(*case["log"]), error=case.get("turn_error"))
    assert generate(tmp_path / "kite.png", prompt=case.get("prompt", "p")) == 1
    lines, error = reports(capsys)
    message = error.strip().splitlines()[-1]
    assert message.startswith(STARTS[case["reason"]]) and case["words"] in message
    declined = case["reason"] == "moderation_blocked"
    assert [(line["status"], line["reason"]) for line in lines] == ([("declined", message)] if declined else [])
    # The filter that gives these lines and no other: no header and no login.
    assert codex.runs()[0]["rust_log"] == "off,codex_core::tools::router=error"


def test_a_refusal_is_found_far_into_a_long_error_body(codex, tmp_path, capsys):
    body = json.dumps({"error": {"detail": "x" * 20000, "code": "moderation_blocked"}}, indent=2)
    codex.set(picture=None, says="undefined", log=logged(
        "2026-12-26T09:00:00.000001Z ERROR codex_core::tools::router: error="
        f"image generation failed: unexpected status 400 Bad Request: {json.dumps(body)}"))
    assert generate(tmp_path / "kite.png") == 1
    line, = reports(capsys)[0]
    assert line["status"] == "declined" and line["reason"].startswith(SENTENCE) and len(line["reason"]) == 600


@pytest.mark.parametrize("says", ["done", "undefined", '"Undefined."', ""])
def test_a_run_with_no_reason_says_that_codex_gave_none(codex, tmp_path, capsys, says):
    codex.set(picture=None, says=says)
    assert generate(tmp_path / "kite.png") == 1
    error = capsys.readouterr().err
    assert "codex made no picture (exit 0): codex gave no reason" in error
    assert "undefined" not in error.lower()


@pytest.mark.parametrize("plan", [
    {"says": "", "error": "usage limit reached", "exit": 1},
    {"says": "done"},
    {"says": "I cannot reach the image tool."},
])
def test_a_failure_that_is_not_a_decline_prints_nothing_on_stdout(codex, tmp_path, capsys, plan):
    codex.set(picture=None, **plan)
    assert generate(tmp_path / "kite.png") == 1
    assert reports(capsys)[0] == []


@pytest.mark.parametrize("plan", [{"error": "usage limit reached", "exit": 1}, {}])
def test_decline_words_in_the_prompt_are_not_a_decline(codex, tmp_path, capsys, plan):
    # With no error and no answer, the message ends with stderr, where Codex can repeat the prompt.
    codex.set(picture=None, says="", echo_prompt=True, **plan)
    prompt = "a poster about our content policy and safety system"
    assert main(["image", "generate", "--model", "artist", "--prompt", prompt,
                 "--output", str(tmp_path / "kite.png")]) == 1
    lines, error = reports(capsys)
    assert lines == [] and ("subscription limit is used up" if plan else "codex made no picture") in error


def test_a_picture_wins_over_the_words_of_a_decline(codex, tmp_path, capsys):
    codex.set(says="I can't help with that.", error=DECLINE, exit=1)
    assert generate(tmp_path / "kite.png") == 0
    assert [line["status"] for line in reports(capsys)[0]] == ["completed"]


def test_a_program_can_tell_a_decline_from_other_failures(codex, tmp_path):
    entry = load_endpoint_registry().entries["artist"]
    for says, declined in ((DECLINE, DECLINE), ("done", None)):
        codex.set(picture=None, says=says)
        with pytest.raises(ImageGenerationError) as raised:
            generate_image(entry, "a red kite", tmp_path / "kite.png")
        assert raised.value.declined == declined


# --- a stop signal ------------------------------------------------------------------------


def start(output: Path, code: str | None = None) -> subprocess.Popen:
    """``llm-kit image generate`` in a process of its own; ``code`` runs first in it."""
    how = ["-m", "llm_kit.cli"] if code is None else ["-c", code]
    argv = [sys.executable, *how, "image", "generate", "--model", "artist", "--prompt", "a red kite",
            "--output", str(output)]
    return subprocess.Popen(argv, env={**os.environ, "PYTHONPATH": str(SRC)}, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


def finish(cli: subprocess.Popen) -> tuple[int, str, str]:
    try:
        out, error = cli.communicate(timeout=60)
    finally:
        cli.kill()
    return cli.returncode, out, error


@posix_only
@pytest.mark.parametrize("stop, status", [("SIGTERM", 143), ("SIGINT", 130)])
def test_a_stop_during_the_picture_run_ends_codex_and_leaves_nothing(codex, tmp_path, monkeypatch, stop, status):
    codex.set(hold="picture")
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setenv("TMPDIR", str(temporary))
    out_folder = tmp_path / "out"
    out_folder.mkdir()
    cli = start(out_folder / "kite.png")
    pids = held(codex.folder)
    assert (codex.home / "generated_images" / THREAD / PICTURE).exists()  # made, and not yet taken
    cli.send_signal(getattr(signal, stop))
    returncode, out, error = finish(cli)
    assert (returncode, out) == (status, ""), error
    assert stop in error and "Traceback" not in error
    assert_ended(pids)
    assert list(out_folder.iterdir()) == []
    assert not (codex.home / "generated_images" / THREAD).exists()
    assert list(temporary.iterdir()) == []  # the run's own folder, which held the copies of the references


@posix_only
@pytest.mark.parametrize("stage", ["login", "doctor", "version", "catalogue"])
def test_a_stop_during_a_preflight_call_ends_it(codex, tmp_path, stage):
    codex.set(hold=stage)
    cli = start(tmp_path / "kite.png")
    pids = held(codex.folder)
    cli.send_signal(signal.SIGTERM)
    returncode, out, error = finish(cli)
    assert (returncode, out) == (143, ""), error
    assert_ended(pids)
    assert codex.runs() == [] and not (tmp_path / "kite.png").exists()


#: Runs the command with a SIGTERM to itself at one point of the write.
STOP_AT = '''
import os, signal, sys
from llm_kit.cli import main
real_open, real_replace = os.open, os.replace
def opened(path, *args, **kwargs):
    handle = real_open(path, *args, **kwargs)
    if str(path).endswith(".tmp"):
        os.kill(os.getpid(), signal.SIGTERM)
    return handle
def replaced(source, target):
    os.kill(os.getpid(), signal.SIGTERM)
    real_replace(source, target)
setattr(os, {"open": "open", "replace": "replace"}["WHERE"], {"open": opened, "replace": replaced}["WHERE"])
sys.exit(main(sys.argv[1:]))
'''


@posix_only
def test_a_stop_while_the_picture_is_being_written_removes_the_temporary_file(codex, tmp_path):
    out_folder = tmp_path / "out"
    out_folder.mkdir()
    returncode, out, error = finish(start(out_folder / "kite.png", STOP_AT.replace("WHERE", "open")))
    assert (returncode, out) == (143, ""), error
    assert list(out_folder.iterdir()) == []


@posix_only
def test_a_stop_that_comes_as_the_picture_moves_into_place_is_too_late(codex, tmp_path):
    out_folder = tmp_path / "out"
    out_folder.mkdir()
    returncode, out, error = finish(start(out_folder / "kite.png", STOP_AT.replace("WHERE", "replace")))
    # The status and the file agree: 0 and the picture, never a failure status beside a picture.
    assert (returncode, json.loads(out)["status"]) == (0, "completed"), error
    assert [path.name for path in out_folder.iterdir()] == ["kite.png"]


def test_a_thread_id_that_is_a_path_is_never_followed(codex, tmp_path, capsys):
    outside = codex.home / "keep"
    outside.mkdir()
    (outside / "ig_1.png").write_bytes(_png(16, 16))
    codex.set(thread="../keep", picture=None)
    assert generate(tmp_path / "kite.png") == 1
    assert (outside / "ig_1.png").exists() and not (tmp_path / "kite.png").exists()


def test_a_run_over_its_time_limit_fails(codex, tmp_path, capsys):
    codex.set(sleep=20)
    assert generate(tmp_path / "kite.png", "--timeout", "1") == 1
    assert "1" in capsys.readouterr().err and not (tmp_path / "kite.png").exists()


# --- requests that a route cannot honour are refused before it runs -----------------------


def test_requests_that_codex_cannot_honour_are_refused(codex, tmp_path, capsys):
    (tmp_path / "one.png").write_bytes(_png(16, 16))
    for extra, words in [
        (["--seed", "7"], "seed"),
        (["--reference", "one.png"] * 6, "at most 5"),
        (["--reference", "missing.png"], "missing.png"),
    ]:
        assert generate(tmp_path / "kite.png", *extra) == 1
        assert words in capsys.readouterr().err
    assert codex.runs() == []


def test_an_effort_the_model_does_not_have_is_refused(codex, tmp_path, capsys, monkeypatch):
    registry = Path(os.environ["MODEL_ENDPOINTS_REGISTRY"])
    registry.write_text(registry.read_text().replace("effort: low", "effort: persistent"), encoding="utf-8")
    assert generate(tmp_path / "kite.png") == 1
    assert "persistent" in capsys.readouterr().err and codex.runs() == []


def test_an_http_endpoint_refuses_references(codex, tmp_path, capsys):
    (tmp_path / "one.png").write_bytes(_png(16, 16))
    assert generate(tmp_path / "kite.png", "--reference", "one.png", model="painter") == 1
    assert "reference" in capsys.readouterr().err


def test_generate_image_is_the_same_call_for_a_program(codex, tmp_path):
    entry = load_endpoint_registry().entries["artist"]
    made = generate_image(entry, "a red kite", tmp_path / "kite.png", width=1024, height=1024)
    assert (made["width"], made["height"], made["model"]) == (48, 32, "gpt-6.2-sol")
    assert struct.unpack(">2I", Path(made["output"]).read_bytes()[16:24]) == (48, 32)
    with pytest.raises(ImageGenerationError, match="seed"):
        generate_image(entry, "a red kite", tmp_path / "kite.png", seed=1)


# --- it is not a text model ---------------------------------------------------------------


@pytest.mark.parametrize("select", [create_backend, EndpointResolver(ConfiguredBackendFactory())])
def test_text_dispatch_refuses_an_image_entry(codex, select):
    with pytest.raises(EndpointResolveError, match="image output"):
        select("artist")


@pytest.mark.parametrize("caller", ["session", "process"])
@pytest.mark.parametrize("name", ["artist", "painter"])
def test_a_text_ranking_never_offers_an_image_entry(codex, monkeypatch, caller, name):
    from llm_kit.dispatch.declaration import NoUsableRoutingTarget, describe

    monkeypatch.setenv("LLM_KIT_MODEL_OVERRIDES_FILE", str(codex.folder / "no-overrides.yaml"))
    with pytest.raises(NoUsableRoutingTarget, match=f"{name}: unroutable .*llm-kit image generate"):
        describe([name], caller=caller)


def test_a_review_seat_never_takes_an_image_entry(codex, monkeypatch):
    from llm_kit.dispatch import seats

    probed: list = []
    monkeypatch.setenv("LLM_KIT_MODEL_OVERRIDES_FILE", str(codex.folder / "no-overrides.yaml"))
    monkeypatch.setattr(seats, "check_many", lambda items, **_kwargs: probed.extend(items) or {})
    # `artist` names the same model family as the session, so it could be read as the session itself.
    result = seats.discover_seats("gpt-6.2-sol")
    assert result.self.endpoint == "sol"
    assert "artist" not in probed and "artist" not in repr(result)
