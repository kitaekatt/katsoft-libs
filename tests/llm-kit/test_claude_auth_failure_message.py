"""What ``ClaudeCliBackend`` says when Claude Code refuses the sign-in (401).

``claude auth status`` calls a wrong or expired long-lived token "logged in", so
the first call is where it fails. The runner is injected; no claude runs.
"""
from __future__ import annotations

import json

import pytest

from llm_kit.adapters.backends import ClaudeCliBackend
from llm_kit.completion import halt

VARIABLE = "CLAUDE_CODE_OAUTH_TOKEN"
VALUE = "made-up-token-0000"


def _failure(monkeypatch, *, status: int, returncode: int, token: bool) -> str:
    if token:
        monkeypatch.setenv(VARIABLE, VALUE)
    else:
        monkeypatch.delenv(VARIABLE, raising=False)
    # Compact, as claude prints it: the halt markers match that form.
    envelope = json.dumps({"is_error": True, "api_error_status": status, "result": "API Error"}, separators=(",", ":"))

    def runner(cmd, user, cwd, **kwargs):
        return envelope, "", returncode

    with pytest.raises(RuntimeError) as raised:
        ClaudeCliBackend(runner=runner, executable="/x/claude").complete("s", "u", model="m")
    return str(raised.value)


# Claude Code 2.1.354 exits 1 with the envelope; exit 0 is the older hard-stop path.
@pytest.mark.parametrize("returncode", [1, 0])
def test_a_refused_sign_in_with_the_token_variable_names_setup_token(monkeypatch, returncode):
    message = _failure(monkeypatch, status=401, returncode=returncode, token=True)
    assert "`claude setup-token`" in message and VARIABLE in message
    assert VALUE not in message
    assert halt.classify_halt_text(message) == halt.HALT_AUTH


@pytest.mark.parametrize(
    ("status", "returncode", "token"),
    [(401, 1, False), (401, 0, False), (400, 1, True), (429, 0, True)],
    ids=["no-token", "no-token-exit-0", "bad-request", "rate-limit"],
)
def test_setup_token_is_not_named_otherwise(monkeypatch, status, returncode, token):
    message = _failure(monkeypatch, status=status, returncode=returncode, token=token)
    assert "setup-token" not in message
