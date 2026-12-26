"""``llm-kit image generate`` on a Codex harness entry (``output: image``).

The tests run a fake ``codex`` program: it answers ``login status``, ``doctor``,
``--version``, ``debug models`` and ``exec`` as the CLI does, writes its picture
where Codex writes one (``$CODEX_HOME/generated_images/<thread id>/``), and logs
each call. No network, login or quota is needed.

Run: ``uv run --extra dev pytest tests/llm-kit/test_codex_image_generation.py``.
"""
from __future__ import annotations

import json
import os
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

import codex_catalog_fixture as fx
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

THREAD = "01a169d7-9be6-7a73-acdc-e42674bb0079"
DECLINE = "Your request was rejected by the safety system. safety_violations=[violence]."

FAKE = '''
import json, os, pathlib, sys, time
here = pathlib.Path(__file__).parent
plan = json.loads((here / "plan.json").read_text())
args = sys.argv[1:]
stdin = sys.stdin.read() if args[0] == "exec" else ""
with (here / "calls.jsonl").open("a") as log:
    log.write(json.dumps({"argv": args, "stdin": stdin, "cwd": os.getcwd()}) + "\\n")
if args[:2] == ["login", "status"]:
    sys.stderr.write(plan["login"])
elif args[0] == "doctor":
    print(plan["doctor"])
elif args[0] == "--version":
    print("codex-cli " + plan["version"])
elif args[:2] == ["debug", "models"]:
    print((here / "models.json").read_text())
else:
    time.sleep(plan.get("sleep", 0))
    print(json.dumps({"type": "thread.started", "thread_id": plan["thread"]}))
    if plan.get("picture"):
        folder = pathlib.Path(os.environ["CODEX_HOME"], "generated_images", plan["thread"])
        folder.mkdir(parents=True)
        (folder / "ig_1.png").write_bytes(bytes.fromhex(plan["picture"]))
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
                     "picture": _png(48, 32).hex(), "says": "done"}
        self.set()

    def set(self, **changes) -> None:
        self.plan.update(changes)
        (self.folder / "plan.json").write_text(json.dumps(self.plan), encoding="utf-8")

    def runs(self) -> list:
        """The ``codex exec`` calls."""
        log = self.folder / "calls.jsonl"
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return [call for call in calls if call["argv"][0] == "exec"]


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
    clear_codex_auth_cache()


def generate(output: Path, *extra: str, model: str = "artist") -> int:
    return main(["image", "generate", "--model", model, "--prompt", "a red kite", "--output", str(output), *extra])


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


def test_the_run_can_write_nothing_and_reads_no_user_config_or_project_document(codex, tmp_path):
    assert generate(tmp_path / "kite.png") == 0
    argv = codex.runs()[0]["argv"]
    assert argv[argv.index("-s") + 1] == "read-only"
    assert "--ignore-user-config" in argv and "features.shell_tool=false" in argv
    assert "project_doc_max_bytes=0" in argv  # no AGENTS.md of the directory steers the run
    assert not any("network_access=true" in part for part in argv)
    assert 'approval_policy="never"' in argv  # nobody, a reviewer model included, can approve a step out of the sandbox
    assert argv[argv.index("-m") + 1] == "gpt-6.2-sol" and "model_reasoning_effort=low" in argv


def test_the_copy_in_the_codex_home_is_removed_and_other_threads_are_kept(codex, tmp_path):
    other = codex.home / "generated_images" / "another-thread" / "ig_1.png"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"theirs")
    assert generate(tmp_path / "kite.png") == 0
    assert [path.name for path in (codex.home / "generated_images").iterdir()] == ["another-thread"]
    assert other.read_bytes() == b"theirs"


def test_references_are_attached_in_order(codex, tmp_path):
    for name in ("one.png", "two.png"):
        (tmp_path / name).write_bytes(_png(16, 16))
    assert generate(tmp_path / "kite.png", "--reference", "one.png", "--reference", "two.png") == 0
    argv = codex.runs()[0]["argv"]
    attached = [argv[i + 1] for i, part in enumerate(argv) if part == "-i"]
    assert [Path(path).name for path in attached] == ["one.png", "two.png"]
    assert all(os.path.isabs(path) for path in attached)
    assert "reference" in codex.runs()[0]["stdin"]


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
    ({"picture": None, "says": "done"}, "made no picture"),
    ({"picture": b"GIF89a, not a PNG".hex()}, "PNG"),
])
def test_a_run_with_no_usable_picture_fails_with_the_words_of_codex(codex, tmp_path, capsys, plan, words):
    codex.set(**plan)
    assert generate(tmp_path / "kite.png") == 1
    assert words in capsys.readouterr().err
    assert not (tmp_path / "kite.png").exists()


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
