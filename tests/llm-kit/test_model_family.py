"""Model-family grammar, catalogue acceptance and newest-member selection (llm_kit.registry.model_family).

Run: uv run --extra dev pytest tests/llm-kit/test_model_family.py
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

import codex_catalog_fixture as fx
from llm_kit.registry import model_family as mf

HOME = Path("/codex-home")


def _snapshot(models=None):
    return mf.accept_snapshot(
        fx.printed(models), fx.cache(models), cli_version=fx.CLI_VERSION, now=fx.NOW, codex_home=HOME
    )


@pytest.mark.parametrize("slug, expected", [
    ("gpt-6-sol", ("sol", (6, 0))),
    ("gpt-6.1-sol", ("sol", (6, 1))),
    ("gpt-6.10-sol", ("sol", (6, 10))),
    ("gpt-7-luna", ("luna", (7, 0))),
    ("gpt-0.9-terra", ("terra", (0, 9))),
])
def test_slug_grammar_parses_family_and_integer_version(slug, expected):
    parsed = mf.parse_slug(slug)
    assert (parsed.family, parsed.version) == expected


@pytest.mark.parametrize("slug", [
    "gpt-6.1.2-sol", "gpt-06-sol", "gpt-6.01-sol", "gpt-6-sol-mini", "codex-auto-review",
    "gpt-5.5", "gpt-reserve", "GPT-6-sol", "gpt-6-Sol", " gpt-6-sol", None, 6,
])
def test_malformed_slugs_belong_to_no_family(slug):
    assert mf.parse_slug(slug) is None


def test_versions_compare_as_integer_tuples():
    models = [fx.model("gpt-6.9-sol"), fx.model("gpt-6.10-sol"), fx.model("gpt-6.2-sol")]
    assert mf.select_newest(_snapshot(models), "sol").slug == "gpt-6.10-sol"
    models = [fx.model("gpt-6.9-sol"), fx.model("gpt-7-sol")]
    assert mf.select_newest(_snapshot(models), "sol").slug == "gpt-7-sol"


def test_newest_listed_member_wins_over_priority_hidden_and_retiring():
    models = fx.remote_models() + [
        fx.model("gpt-6.4-sol", visibility="hide", priority=99),
        fx.model("gpt-6.3-sol", priority=50, upgrade={"model": "gpt-6.2-sol", "retirement_at": "2026-12-30T00:00:00Z"}),
    ]
    snap = _snapshot(models)
    # catalogue priority would pick gpt-6.2-sol first anyway; version order decides, and the
    # hidden gpt-6.4-sol and the retiring gpt-6.3-sol are not candidates
    assert mf.select_newest(snap, "sol").slug == "gpt-6.2-sol"
    assert mf.select_newest(snap, "luna").slug == "gpt-6-luna"
    assert mf.select_newest(snap, "astra").slug == "gpt-6.3-astra"


def test_an_upgrade_suggestion_never_crosses_families():
    models = [fx.model("gpt-6-luna", upgrade={"model": "gpt-6.2-sol"}), fx.model("gpt-6.2-sol")]
    with pytest.raises(mf.ModelResolutionError) as caught:
        mf.select_newest(_snapshot(models), "luna")
    assert caught.value.reason == "family-unknown"
    assert "sol" in str(caught.value)  # the listed families are named


def test_a_tie_on_the_newest_version_is_ambiguous():
    models = [fx.model("gpt-6-sol"), fx.model("gpt-6.0-sol"), fx.model("gpt-5.9-sol")]
    with pytest.raises(mf.ModelResolutionError) as caught:
        mf.select_newest(_snapshot(models), "sol")
    assert caught.value.reason == "family-ambiguous"
    assert "gpt-6-sol" in str(caught.value) and "gpt-6.0-sol" in str(caught.value)


def test_catalogue_effort_tokens_are_kept_in_order_and_new_tokens_accepted():
    snap = _snapshot()
    assert snap.menu("gpt-6.3-astra") == ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")
    with pytest.raises(mf.ModelResolutionError) as caught:
        mf.parse_catalog({"models": [fx.model("gpt-6-sol", ["low", "Bad Token"])]})
    assert caught.value.reason == "catalog-unreadable"


def test_duplicate_slugs_are_refused():
    with pytest.raises(mf.ModelResolutionError, match="appears twice") as caught:
        mf.parse_catalog({"models": [fx.model("gpt-6-sol"), fx.model("gpt-6-sol")]})
    assert caught.value.reason == "catalog-unreadable"


def test_a_fresh_matching_cache_is_accepted_with_provenance():
    snap = _snapshot()
    assert snap.client_version == fx.CLI_VERSION and snap.identity == "id-a"
    assert snap.provenance()["source"] == "codex debug models"


def test_no_cache_means_the_bundled_catalogue_was_printed():
    with pytest.raises(mf.ModelResolutionError, match="codex login") as caught:
        mf.accept_snapshot(fx.printed(), None, cli_version=fx.CLI_VERSION, now=fx.NOW, codex_home=HOME)
    assert caught.value.reason == "catalog-unverified"


def test_same_slugs_with_different_metadata_are_refused():
    diverged = fx.remote_models()
    diverged[2] = fx.model("gpt-6.2-sol", visibility="hide", priority=3)  # same slug, other visibility
    with pytest.raises(mf.ModelResolutionError) as caught:
        mf.accept_snapshot(fx.printed(diverged), fx.cache(), cli_version=fx.CLI_VERSION, now=fx.NOW,
                           codex_home=HOME)
    assert caught.value.reason == "catalog-unverified"
    menus = fx.remote_models()
    menus[2] = fx.model("gpt-6.2-sol", fx.THROUGH_MAX, default="low", priority=3)  # same slug, other menu
    with pytest.raises(mf.ModelResolutionError):
        mf.accept_snapshot(fx.printed(menus), fx.cache(), cli_version=fx.CLI_VERSION, now=fx.NOW,
                           codex_home=HOME)


def test_an_identity_change_during_the_read_is_named():
    other = fx.remote_models()[:3]
    with pytest.raises(mf.ModelResolutionError, match="another Codex account") as caught:
        mf.accept_snapshot(fx.printed(), fx.cache(other, identity="id-b"), cli_version=fx.CLI_VERSION,
                           now=fx.NOW, codex_home=HOME, identity_before="id-a")
    assert caught.value.reason == "catalog-unverified"


def test_cli_version_skew_is_stale():
    with pytest.raises(mf.ModelResolutionError, match="0.177.0") as caught:
        mf.accept_snapshot(fx.printed(), fx.cache(client_version="0.177.0"), cli_version=fx.CLI_VERSION,
                           now=fx.NOW, codex_home=HOME)
    assert caught.value.reason == "catalog-stale"


@pytest.mark.parametrize("cached, running, accepted", [
    ("0.180.0", "0.180.0-alpha.5.1", True),  # a pre-release build writes its release version
    ("0.180.0-alpha.5.1", "0.180.0-alpha.5.1", True),
    ("0.180.0", "0.180.0", True),
    ("0.179.0", "0.180.0-alpha.5.1", False),
    ("0.180.0-alpha.5.1", "0.180.0", False),
])
def test_a_pre_release_build_accepts_the_cache_of_its_release(cached, running, accepted):
    def accept():
        return mf.accept_snapshot(fx.printed(), fx.cache(client_version=cached), cli_version=running,
                                  now=fx.NOW, codex_home=HOME)

    if accepted:
        assert accept().client_version == running
    else:
        with pytest.raises(mf.ModelResolutionError) as caught:
            accept()
        assert caught.value.reason == "catalog-stale"


def test_freshness_limit_and_its_boundary():
    limit = mf.DEFAULT_MAX_AGE
    assert limit == timedelta(minutes=15)
    at_limit = fx.cache(fetched_at=fx.NOW - limit)
    at_limit["fetched_at"] = (fx.NOW - limit).strftime("%Y-%m-%dT%H:%M:%SZ")
    mf.accept_snapshot(fx.printed(), at_limit, cli_version=fx.CLI_VERSION, now=fx.NOW, codex_home=HOME)
    with pytest.raises(mf.ModelResolutionError) as caught:
        mf.accept_snapshot(fx.printed(), fx.cache(fetched_at=fx.NOW - limit - timedelta(seconds=1)),
                           cli_version=fx.CLI_VERSION, now=fx.NOW, codex_home=HOME)
    assert caught.value.reason == "catalog-stale"
    # configurable
    mf.accept_snapshot(fx.printed(), fx.cache(fetched_at=fx.NOW - timedelta(hours=2)), cli_version=fx.CLI_VERSION,
                       now=fx.NOW, codex_home=HOME, max_age=timedelta(hours=3))


def test_a_future_fetch_time_is_refused():
    with pytest.raises(mf.ModelResolutionError, match="system clock") as caught:
        mf.accept_snapshot(fx.printed(), fx.cache(fetched_at=fx.NOW + timedelta(seconds=5)),
                           cli_version=fx.CLI_VERSION, now=fx.NOW, codex_home=HOME)
    assert caught.value.reason == "catalog-unverified"


def test_cli_version_is_parsed_from_version_output():
    assert mf.parse_cli_version("codex-cli 0.178.0\n") == "0.178.0"
    with pytest.raises(mf.ModelResolutionError):
        mf.parse_cli_version("something else")


def test_resolution_picks_the_model_first_then_refuses_an_unsupported_effort():
    models = fx.remote_models() + [fx.model("gpt-6.4-sol", ["low", "medium", "high"])]
    snap = _snapshot(models)
    with pytest.raises(mf.ModelResolutionError) as caught:
        mf.resolve_in_snapshot(snap, entry_id="sol", model_family="sol", effort="xhigh")
    assert caught.value.reason == "effort-unsupported"
    assert "gpt-6.4-sol" in str(caught.value) and "low|medium|high" in str(caught.value)
    resolved = mf.resolve_in_snapshot(snap, entry_id="sol", model_family="sol", effort="high")
    assert (resolved.model, resolved.effort, resolved.snapshot) == ("gpt-6.4-sol", "high", snap)


def test_an_exact_id_is_honoured_even_when_hidden_and_refused_when_unlisted():
    snap = _snapshot()
    hidden = mf.resolve_in_snapshot(snap, entry_id="sol", model="gpt-5.6-sol")
    assert hidden.model == "gpt-5.6-sol" and hidden.model_family is None
    with pytest.raises(mf.ModelResolutionError) as caught:
        mf.resolve_in_snapshot(snap, entry_id="sol", model="gpt-9-sol")
    assert caught.value.reason == "model-unlisted"


def test_an_identity_change_with_identical_records_is_refused():
    """Another account rewrote the cache with the same records: still not this account's verified catalogue."""
    with pytest.raises(mf.ModelResolutionError, match="another Codex account") as caught:
        mf.accept_snapshot(fx.printed(), fx.cache(identity="id-b"), cli_version=fx.CLI_VERSION,
                           now=fx.NOW, codex_home=HOME, identity_before="id-a")
    assert caught.value.reason == "catalog-unverified"
