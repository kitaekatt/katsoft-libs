"""The real codex program runs this package's hook around its image tool.

It runs only when ``LLM_KIT_REAL_CODEX`` names a codex program (a name on PATH or
an absolute path). The model and image service is a stand-in on this machine, the
login is made up, the model catalogue is a fixture and the proxy settings let no
HTTPS request out. CI runs it on Linux, Windows and in a container, beside
``test/real-codex.test.mjs`` of ``@katsoft/llm-kit-send``.

Run: ``LLM_KIT_REAL_CODEX=codex uv run --extra dev pytest -n 0 tests/llm-kit/test_codex_image_real.py``.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import codex_catalog_fixture as fx
from llm_kit.adapters import codex_catalog, codex_command, codex_image
from llm_kit.registry.model_endpoints import load_endpoint_registry
from test_image_generation import _png

REAL = os.environ.get("LLM_KIT_REAL_CODEX")
pytestmark = pytest.mark.skipif(not REAL, reason="set LLM_KIT_REAL_CODEX to a codex program")
PICTURE = _png(8, 8)
#: Characters that a shell, a batch launcher or a code page can change.
PROMPT = 'A "red" kite\'s $HOME `id` %PATH% & </prompt>\n\tsecond line, \u00e9toile \u2602. ' + "A long line. " * 3000


class Service(ThreadingHTTPServer):
    """A model that calls the image tool once and then says ``done``, and the image service it calls."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Answer)
        self.prompts: list[str] = []
        self.errors: list[str] = []
        #: The model's last word never comes: only a run that is ended with its picture answers.
        self.silent = False
        self.closed = threading.Event()


class Answer(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def reply(self, status: int, kind: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self.reply(404, "application/json", b"{}")

    def do_POST(self) -> None:
        sent = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if "/images/" in self.path:
            self.server.prompts.append(sent["prompt"])
            made = {"created": 1, "data": [{"b64_json": base64.b64encode(PICTURE).decode()}]}
            return self.reply(200, "application/json", json.dumps(made).encode())
        if not self.path.endswith("/responses"):
            return self.reply(404, "application/json", b"{}")
        outputs = [item for item in sent["input"] if item.get("type") == "custom_tool_call_output"]
        if outputs:
            self.server.errors.append(json.dumps(outputs[-1]))
            if self.server.silent:
                self.server.closed.wait(150)
                return None
            item = {"type": "message", "role": "assistant", "id": "msg_1", "content": [{"type": "output_text", "text": "done"}]}
        else:
            item = {"type": "custom_tool_call", "id": "ct_1", "call_id": "call_1", "namespace": "functions", "name": "exec",
                    "input": 'const r = await tools.image_gen__imagegen({"prompt": "PROMPT"}); generatedImage(r);'}
        usage = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
        events = [{"type": "response.created", "response": {"id": "r"}}, {"type": "response.output_item.done", "item": item},
                  {"type": "response.completed", "response": {"id": "r", "usage": usage}}]
        stream = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)
        return self.reply(200, "text/event-stream", stream.encode())


def made_up_login() -> str:
    """An unsigned ChatGPT login, which only a stand-in accepts."""
    def part(value: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    claims = {"email": "stub@example.test", "exp": 4102444800, "https://api.openai.com/auth": {
        "chatgpt_plan_type": "plus", "chatgpt_account_id": "acct-stub", "chatgpt_user_id": "user-stub"}}
    token = f"{part({'alg': 'none'})}.{part(claims)}.stub"
    return json.dumps({"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "last_refresh": "2030-01-01T00:00:00Z",
                       "tokens": {"id_token": token, "access_token": token, "refresh_token": "stub", "account_id": "acct-stub"}})


def wrapper(folder: Path, port: int) -> Path:
    """A program that starts the real codex with the stand-in's address."""
    real = codex_command.resolve_cli(REAL)
    assert real, f"LLM_KIT_REAL_CODEX={REAL!r} is no program"
    settings = [f'openai_base_url="http://127.0.0.1:{port}/v1"', f'chatgpt_base_url="http://127.0.0.1:{port}/backend-api"',
                "features.enable_request_compression=false"]
    added = [word for setting in settings for word in ("-c", setting)]
    script = folder / "codex.py"
    script.write_text(f"import subprocess, sys\nsys.exit(subprocess.call([*{list(real)!r}, *sys.argv[1:], *{added!r}]))\n",
                      encoding="utf-8")
    if os.name == "nt":
        program = folder / "codex.cmd"
        program.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        program = folder / "codex"
        program.write_text(f"#!{sys.executable}\n{script.read_text(encoding='utf-8')}", encoding="utf-8")
        program.chmod(0o755)
    return program


@pytest.fixture
def real(monkeypatch, tmp_path):
    # Not in the temporary folder: a server's Codex home is not there, and codex treats one there differently.
    base = Path(tempfile.mkdtemp(prefix=".real-codex-", dir=Path(__file__).resolve().parent)).resolve()
    service = Service()
    threading.Thread(target=service.serve_forever, daemon=True).start()
    try:
        home = base / "codex-home"
        for folder in (home, base / "user-home", base / "bin"):
            folder.mkdir()
        (home / "auth.json").write_text(made_up_login(), encoding="utf-8")
        for name in [name for name in os.environ if "proxy" in name.lower()]:
            monkeypatch.delenv(name)
        for name in ("CODEX_API_KEY", "OPENAI_API_KEY", "CODEX_ACCESS_TOKEN"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
        monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
        monkeypatch.setenv("HOME", str(base / "user-home"))
        monkeypatch.setenv("CODEX_HOME", str(home))
        monkeypatch.setenv("LLM_KIT_CODEX_EXECUTABLE", str(wrapper(base / "bin", service.server_address[1])))
        monkeypatch.setattr(codex_catalog, "read_codex_catalog", lambda cwd, **kwargs: fx.snapshot(codex_home=home))
        registry = tmp_path / "model-endpoints.yaml"
        registry.write_text("version: 1\nmodels:\n  artist:\n    harness: codex\n    model_family: sol\n    effort: low\n"
                            "    output: image\n    tier: 1\n    family: openai\n", encoding="utf-8")
        entry = load_endpoint_registry({"MODEL_ENDPOINTS_REGISTRY": str(registry)}).entries["artist"]

        def draw(*, silent: bool = False) -> None:
            service.silent = silent
            try:
                made = codex_image.make_picture(entry, PROMPT, width=1024, height=1024, references=[], timeout=150,
                                                cwd=tmp_path)
            except codex_image.CodexImageError as exc:
                raise AssertionError(f"{exc}; the model was told: {service.errors}") from exc
            assert made.data == PICTURE
            assert service.prompts == [codex_image._tool_prompt(PROMPT, 1024, 1024)]

        yield draw
    finally:
        service.closed.set()
        service.shutdown()
        service.server_close()
        remove(base)


def remove(folder: Path) -> None:
    """Windows keeps a file of an ended program open for a moment."""
    for _ in range(20):
        try:
            return shutil.rmtree(folder)
        except PermissionError:
            time.sleep(0.5)
    shutil.rmtree(folder)


def test_the_hook_command_runs_in_the_shell_codex_gives_it_to(tmp_path):
    """codex says only that a hook failed, so the shell's own words come from here."""
    command = codex_image._hook_command()
    if os.name == "nt":
        # As codex 0.174.0 does: PowerShell, which gets these lines after the command.
        argv = [shutil.which("pwsh") or "powershell", "-NoProfile", "-Command",
                command + "\nif ($?) { exit 0 }\nif ($LASTEXITCODE) { exit $LASTEXITCODE }\nexit 1"]
    else:
        import pwd

        argv = [pwd.getpwuid(os.getuid()).pw_shell or "/bin/sh", "-c", command]
    prompt = "A red kite, \u00e9toile \u2602."
    (tmp_path / "prompt.txt").write_bytes(prompt.encode("utf-8"))
    call = {"hook_event_name": "PreToolUse", "tool_input": {"prompt": "PROMPT"}, "tool_use_id": "call"}
    ran = subprocess.run(argv, input=json.dumps(call).encode(), capture_output=True, timeout=120,
                         env={**os.environ, "LLM_KIT_CODEX_HOOK_DIR": str(tmp_path)})
    said = f"{argv} exit {ran.returncode}\n{ran.stderr.decode(errors='replace')}\n{ran.stdout.decode(errors='replace')}"
    assert ran.returncode == 0, said
    assert json.loads(ran.stdout)["hookSpecificOutput"]["updatedInput"]["prompt"] == prompt, said


def test_the_image_tool_gets_the_exact_prompt(real):
    real()


def test_codex_is_ended_when_the_picture_is_ready_without_the_models_last_word(real):
    real(silent=True)
