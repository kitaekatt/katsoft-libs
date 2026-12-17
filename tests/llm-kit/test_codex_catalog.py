"""The Codex catalogue reader (llm_kit.adapters.codex_catalog) with a fake CLI.

Run: uv run --extra dev pytest tests/llm-kit/test_codex_catalog.py
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import codex_catalog_fixture as fx
from llm_kit.adapters import codex_command
from llm_kit.adapters import codex_catalog as cc
from llm_kit.registry.model_family import ModelResolutionError


def _read(tmp_path, fake, **kwargs):
    env = {"CODEX_HOME": str(tmp_path / "home"), "MARK": "dispatch-env"}
    return cc.read_codex_catalog(tmp_path / "work", argv_prefix=["codex"], runner=fake, env=env, now=fx.NOW, **kwargs)


def test_reads_one_verified_snapshot_in_the_dispatch_cwd_and_environment(tmp_path):
    fx.write_cache(tmp_path / "home", fx.cache())
    fake = fx.FakeCodex()
    snap = _read(tmp_path, fake)
    assert [c["argv"] for c in fake.calls] == [["codex", "--version"], ["codex", "debug", "models"]]
    assert all(c["cwd"] == tmp_path / "work" for c in fake.calls)
    assert all(c["env"]["MARK"] == "dispatch-env" for c in fake.calls)
    assert snap.codex_home == tmp_path / "home" and snap.client_version == fx.CLI_VERSION
    assert snap.get("gpt-6.2-sol") is not None


def test_codex_home_defaults_to_dot_codex(monkeypatch, tmp_path):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert cc.codex_home() == tmp_path / ".codex"
    assert cc.codex_home({"CODEX_HOME": "/x"}) == Path("/x")


def test_the_configured_executable_is_used(monkeypatch, tmp_path):
    monkeypatch.setattr(codex_command, "resolve_codex_cli", lambda env=None: ("/opt/codex",))
    fx.write_cache(tmp_path / "home", fx.cache())
    fake = fx.FakeCodex()
    cc.read_codex_catalog(tmp_path, runner=fake, env={"CODEX_HOME": str(tmp_path / "home")}, now=fx.NOW)
    assert fake.calls[0]["argv"][0] == "/opt/codex"


def test_a_missing_cli_is_harness_unavailable(monkeypatch, tmp_path):
    monkeypatch.setattr(codex_command, "resolve_codex_cli", lambda env=None: None)
    with pytest.raises(ModelResolutionError, match="LLM_KIT_CODEX_EXECUTABLE") as caught:
        cc.read_codex_catalog(tmp_path, runner=fx.FakeCodex(), env={}, now=fx.NOW)
    assert caught.value.reason == "harness-unavailable"


def test_no_cache_means_bundled_fallback(tmp_path):
    with pytest.raises(ModelResolutionError, match="bundled") as caught:
        _read(tmp_path, fx.FakeCodex())
    assert caught.value.reason == "catalog-unverified"


def test_a_failed_or_unparseable_command_is_unreadable(tmp_path):
    fx.write_cache(tmp_path / "home", fx.cache())
    with pytest.raises(ModelResolutionError, match="exit 1") as caught:
        _read(tmp_path, fx.FakeCodex(returncode=1))
    assert caught.value.reason == "catalog-unreadable"
    with pytest.raises(ModelResolutionError, match="no JSON") as caught:
        _read(tmp_path, fx.FakeCodex(stdout="not json"))
    assert caught.value.reason == "catalog-unreadable"


def test_an_identity_race_on_the_read_and_its_retry_is_refused(tmp_path):
    home = tmp_path / "home"
    fx.write_cache(home, fx.cache())
    calls = []

    def other_account_rewrites(index):
        calls.append(index)
        fx.write_cache(home, fx.cache(fx.remote_models()[:2], identity=f"id-{len(calls)}"))

    fake = fx.FakeCodex(on_models=other_account_rewrites)
    with pytest.raises(ModelResolutionError, match="another Codex account") as caught:
        _read(tmp_path, fake)
    assert caught.value.reason == "catalog-unverified" and caught.value.identity_changed
    assert fake.model_reads == 2  # the read, and one retry


def test_a_stale_cache_is_refused(tmp_path):
    from datetime import timedelta

    fx.write_cache(tmp_path / "home", fx.cache(fetched_at=fx.NOW - timedelta(hours=1)))
    with pytest.raises(ModelResolutionError) as caught:
        _read(tmp_path, fx.FakeCodex())
    assert caught.value.reason == "catalog-stale"


def test_a_corrupt_cache_is_unreadable(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "models_cache.json").write_text("{", encoding="utf-8")
    with pytest.raises(ModelResolutionError) as caught:
        _read(tmp_path, fx.FakeCodex())
    assert caught.value.reason == "catalog-unreadable"
    (home / "models_cache.json").write_text(json.dumps([1]), encoding="utf-8")
    with pytest.raises(ModelResolutionError):
        _read(tmp_path, fx.FakeCodex())


def test_the_schema_admits_what_the_reader_accepts_and_refuses_a_record_without_a_slug():
    """The fixture shapes (printed and cached) conform; a record the reader refuses does not."""
    from llm_kit.registry.model_family import parse_catalog
    from llm_kit.schema import formats
    from llm_kit.schema.json_schema import validate

    schema = formats.load_schema(formats.CODEX_MODEL_CATALOG_V1)
    for document in (fx.printed(), fx.cache()):
        assert not validate(schema, document)
        parse_catalog(document)
    bad = fx.printed([{"visibility": "list"}])
    assert validate(schema, bad)
    with pytest.raises(ModelResolutionError, match="no slug"):
        parse_catalog(bad)


def test_an_identity_only_race_on_the_read_and_its_retry_is_refused(tmp_path):
    home = tmp_path / "home"
    fx.write_cache(home, fx.cache())
    calls = []

    def other_account_same_records(_index):
        calls.append(_index)
        fx.write_cache(home, fx.cache(identity=f"id-{len(calls)}"))

    fake = fx.FakeCodex(on_models=other_account_same_records)
    with pytest.raises(ModelResolutionError, match="another Codex account") as caught:
        _read(tmp_path, fake)
    assert caught.value.reason == "catalog-unverified" and fake.model_reads == 2


def test_an_identity_race_on_the_first_read_only_is_retried_once_and_accepted(tmp_path):
    home = tmp_path / "home"
    fx.write_cache(home, fx.cache())

    def other_account_rewrites_once(index):
        if index == 0:
            fx.write_cache(home, fx.cache(identity="id-b"))

    fake = fx.FakeCodex(on_models=other_account_rewrites_once)
    snap = _read(tmp_path, fake)
    assert snap.identity == "id-b" and fake.model_reads == 2
    assert [c["argv"][-1] for c in fake.calls] == ["--version", "models", "--version", "models"]


def test_no_other_refusal_is_retried(tmp_path):
    fake = fx.FakeCodex()  # no cache: the bundled catalogue
    with pytest.raises(ModelResolutionError) as caught:
        _read(tmp_path, fake)
    assert caught.value.reason == "catalog-unverified" and not caught.value.identity_changed
    assert fake.model_reads == 1


def test_the_snapshot_records_the_directory_it_was_read_in(tmp_path):
    fx.write_cache(tmp_path / "home", fx.cache())
    assert _read(tmp_path, fx.FakeCodex()).cwd == tmp_path / "work"


def test_an_explicit_env_governs_the_executable(monkeypatch, tmp_path):
    """The child env decides which codex runs, exactly as it decides CODEX_HOME."""
    import sys

    monkeypatch.delenv(codex_command.CODEX_EXECUTABLE_ENV, raising=False)
    home = tmp_path / "home"
    fx.write_cache(home, fx.cache())
    runner = fx.FakeCodex()
    env = {"CODEX_HOME": str(home), codex_command.CODEX_EXECUTABLE_ENV: sys.executable,
           "PATH": str(tmp_path)}
    cc.read_codex_catalog(tmp_path, runner=runner, env=env, now=fx.NOW)
    assert Path(runner.calls[0]["argv"][0]) == Path(sys.executable)
    # an env whose PATH has no codex and names none: unavailable, whatever this process's PATH holds
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ModelResolutionError) as caught:
        cc.read_codex_catalog(tmp_path, runner=fx.FakeCodex(), env={"CODEX_HOME": str(home), "PATH": str(empty)},
                              now=fx.NOW)
    assert caught.value.reason == "harness-unavailable"


def test_a_misconfigured_executable_is_a_typed_resolution_failure(tmp_path):
    env = {"CODEX_HOME": str(tmp_path / "home"), codex_command.CODEX_EXECUTABLE_ENV: "relative/codex"}
    with pytest.raises(ModelResolutionError, match="relative path") as caught:
        cc.read_codex_catalog(tmp_path, runner=fx.FakeCodex(), env=env, now=fx.NOW)
    assert caught.value.reason == "harness-unavailable"


def test_an_unreadable_cache_is_a_typed_resolution_failure(tmp_path):
    home = tmp_path / "home"
    (home / cc.CACHE_FILENAME).mkdir(parents=True)  # a directory where the cache file belongs
    with pytest.raises(ModelResolutionError) as caught:
        _read(tmp_path, fx.FakeCodex())
    assert caught.value.reason == "catalog-unreadable"


def test_a_timed_out_catalogue_command_is_a_typed_resolution_failure(tmp_path):
    from llm_kit.completion.halt import AgentTimeoutError

    fx.write_cache(tmp_path / "home", fx.cache())

    def hangs(argv, request, cwd, **kwargs):
        raise AgentTimeoutError("codex debug models timed out", cmd=argv, elapsed_s=60.0, stdout="", stderr="")

    with pytest.raises(ModelResolutionError, match="timed out") as caught:
        _read(tmp_path, hangs)
    assert caught.value.reason == "catalog-unreadable"


def test_a_cache_that_is_not_utf8_is_a_typed_resolution_failure(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / cc.CACHE_FILENAME).write_bytes(b'{"models": "\xff\xfe"}')
    with pytest.raises(ModelResolutionError, match="UTF-8") as caught:
        _read(tmp_path, fx.FakeCodex())
    assert caught.value.reason == "catalog-unreadable"
