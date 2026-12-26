"""JSON Schemas of the llm-kit file formats that readers in other languages share.

Each format has one id and one JSON Schema file in this package:

- ``llm-kit.project-models/v1``: the tracked project model file
  (:mod:`llm_kit.registry.project_models`).
- ``llm-kit.project-models-local/v1``: its personal layer.
- ``llm-kit.prompt-file/v1``: the parsed form of a prompt file
  (:mod:`llm_kit.graph.prompt`).
- ``llm-kit.run-record/v1``: one attempt of one case on one model selection
  (:mod:`llm_kit.runs`).
- ``llm-kit.run-store/v1``: the policy file ``store.json`` of a run store.
- ``llm-kit.run-import/v1``: one line of a run import file.
- ``llm-kit.compare-case/v1``: one line of a comparison case file
  (:mod:`llm_kit.runs.compare`).
- ``llm-kit.fallback-chain/v1``: a fallback chain file: hosts in order and a
  model's copy on each host (:mod:`llm_kit.registry.fallback_chains`).
- ``llm-kit.call-record/v1``: one sent try of a model call, as the npm package
  ``@katsoft/llm-kit-send`` reports it.
- ``llm-kit.call-record/v2``: version 1 plus ``replayed`` (a reply cache answer).
- ``llm-kit.paid-call/v1``: the begin and end records a call ledger sink gets for
  each call that can be billed, as the npm package ``@katsoft/llm-kit-send``
  (0.4.0 and later) writes them.
- ``llm-kit.reply-entry/v1``: one stored answer of the reply cache
  (:mod:`llm_kit.registry.reply_cache`).
- ``llm-kit.consent/v2``: the user-level consent file, its cost-class policy and
  its connection approvals (:mod:`llm_kit.registry.consent`).
- ``llm-kit.graph-catalog/v1``: the graphs a rendered graph page draws
  (:mod:`llm_kit.graph.render`).
- ``llm-kit.graph-catalog/v2``: version 1 plus a required ``labels`` object, the
  titles, descriptions and edge texts inferred for each graph file
  (:mod:`llm_kit.graph.render.label_types`).
- ``llm-kit.graph-labels/v1``: one cache entry of inferred labels, the answer of
  one labelling request.
- ``llm-kit.model-overrides/v1``: the user usage policy.
- ``llm-kit.usage-verdicts/v1``: session pins, including dispatch halt provenance.
- ``llm-kit.claude-host-usage/v1``: desktop-host Claude usage accepted by
  ``llm-kit models describe --claude-usage``.
- ``llm-kit.claude-process-usage-cache/v1``: successfully parsed process usage
  windows cached for the short refresh throttle.
- ``llm-kit.codex-model-catalog/v1``: the Codex CLI's model catalogue, as
  ``codex debug models`` prints it and as its ``models_cache.json`` stores it
  (:mod:`llm_kit.adapters.codex_catalog`); read, never written.
- ``llm-kit.codex-login/v1``: the Codex login in the string
  ``LLM_KIT_CODEX_LOGIN``, the part of ``auth.json`` llm-kit relies on
  (:mod:`llm_kit.adapters.codex_login`).

The schemas are written in ``llm-scripting-kit.json-schema-subset/v1``, so
:mod:`llm_kit.schema.json_schema` checks and validates them with no third-party
package. A rule the subset cannot state is a reader rule; the shared cases under
``tests/formats/`` in the source repository fix every reader rule. The contract
is in ``docs/reference/llm-kit-formats.md``. This module is standard library
only.
"""

from __future__ import annotations

import json
from importlib import resources
from typing import Any

__all__ = [
    "PROJECT_MODELS_V1",
    "PROJECT_MODELS_LOCAL_V1",
    "PROMPT_FILE_V1",
    "RUN_RECORD_V1",
    "RUN_STORE_V1",
    "RUN_IMPORT_V1",
    "COMPARE_CASE_V1",
    "FALLBACK_CHAIN_V1",
    "CALL_RECORD_V1",
    "CALL_RECORD_V2",
    "PAID_CALL_V1",
    "REPLY_ENTRY_V1",
    "CONSENT_V2",
    "GRAPH_CATALOG_V1",
    "GRAPH_CATALOG_V2",
    "GRAPH_LABELS_V1",
    "IMAGE_GENERATION_REQUEST_V1",
    "MODEL_OVERRIDES_V1",
    "USAGE_VERDICTS_V1",
    "CLAUDE_HOST_USAGE_V1",
    "CLAUDE_PROCESS_USAGE_CACHE_V1",
    "CODEX_MODEL_CATALOG_V1", "CODEX_LOGIN_V1",
    "SCHEMA_FILES",
    "load_schema",
]

#: The tracked project model file.
PROJECT_MODELS_V1 = "llm-kit.project-models/v1"
#: The personal layer beside the project model file.
PROJECT_MODELS_LOCAL_V1 = "llm-kit.project-models-local/v1"
#: The parsed form of a prompt file.
PROMPT_FILE_V1 = "llm-kit.prompt-file/v1"
#: One attempt of one case on one model selection.
RUN_RECORD_V1 = "llm-kit.run-record/v1"
#: The policy file ``store.json`` at the root of a run store.
RUN_STORE_V1 = "llm-kit.run-store/v1"
#: One line of a run import file (JSON Lines).
RUN_IMPORT_V1 = "llm-kit.run-import/v1"
#: One line of a comparison case file (JSON Lines): a case id and its slot values.
COMPARE_CASE_V1 = "llm-kit.compare-case/v1"
#: A fallback chain file: hosts in order and a model's copy on each host.
FALLBACK_CHAIN_V1 = "llm-kit.fallback-chain/v1"
#: One sent try of a model call (tokens, cost, time; never text).
CALL_RECORD_V1 = "llm-kit.call-record/v1"
#: Version 1 plus ``replayed``: a sent try, or an answer the reply cache replayed.
CALL_RECORD_V2 = "llm-kit.call-record/v2"
#: The begin and end records of one call that can be billed (ids, host, path, model, usage, cost; never text).
PAID_CALL_V1 = "llm-kit.paid-call/v1"
#: One stored answer of the reply cache: a step's answer, or an operation's final refusal.
REPLY_ENTRY_V1 = "llm-kit.reply-entry/v1"
#: The user-level consent file (``schema: 2``): the cost-class policy and the connection approvals.
CONSENT_V2 = "llm-kit.consent/v2"
#: The graphs a rendered graph page draws: entry graphs, graph files, who runs each file.
GRAPH_CATALOG_V1 = "llm-kit.graph-catalog/v1"
#: Version 1 plus a required ``labels``: the titles, descriptions and edge texts a model inferred for each graph file.
GRAPH_CATALOG_V2 = "llm-kit.graph-catalog/v2"
#: One cache entry of inferred graph labels: the answer of one labelling request and the calls that made it.
GRAPH_LABELS_V1 = "llm-kit.graph-labels/v1"
IMAGE_GENERATION_REQUEST_V1 = "llm-kit.image-generation-request/v1"  # OpenAI-compatible image request body.
#: The user usage policy, separate from registry definitions and cost consent.
MODEL_OVERRIDES_V1 = "llm-kit.model-overrides/v1"
#: The session-pinned usage cache, including observed halt provenance.
USAGE_VERDICTS_V1 = "llm-kit.usage-verdicts/v1"
CLAUDE_HOST_USAGE_V1 = "llm-kit.claude-host-usage/v1"
CLAUDE_PROCESS_USAGE_CACHE_V1 = "llm-kit.claude-process-usage-cache/v1"
#: The Codex CLI's model catalogue (printed, or its cache file), as llm-kit reads it.
CODEX_MODEL_CATALOG_V1 = "llm-kit.codex-model-catalog/v1"
#: The Codex login in the string ``LLM_KIT_CODEX_LOGIN``: the part of ``auth.json`` llm-kit relies on.
CODEX_LOGIN_V1 = "llm-kit.codex-login/v1"

#: Format id -> the schema file name in this package. The file's ``$id`` is the format id.
SCHEMA_FILES = {
    PROJECT_MODELS_V1: "project-models.v1.schema.json",
    PROJECT_MODELS_LOCAL_V1: "project-models-local.v1.schema.json",
    PROMPT_FILE_V1: "prompt-file.v1.schema.json",
    RUN_RECORD_V1: "run-record.v1.schema.json",
    RUN_STORE_V1: "run-store.v1.schema.json",
    RUN_IMPORT_V1: "run-import.v1.schema.json",
    COMPARE_CASE_V1: "compare-case.v1.schema.json",
    FALLBACK_CHAIN_V1: "fallback-chain.v1.schema.json",
    CALL_RECORD_V1: "call-record.v1.schema.json",
    CALL_RECORD_V2: "call-record.v2.schema.json",
    PAID_CALL_V1: "paid-call.v1.schema.json",
    REPLY_ENTRY_V1: "reply-entry.v1.schema.json",
    CONSENT_V2: "consent.v2.schema.json",
    GRAPH_CATALOG_V1: "graph-catalog.v1.schema.json",
    GRAPH_CATALOG_V2: "graph-catalog.v2.schema.json",
    GRAPH_LABELS_V1: "graph-labels.v1.schema.json",
    IMAGE_GENERATION_REQUEST_V1: "image_generation_request.v1.json",
    MODEL_OVERRIDES_V1: "model-overrides.v1.schema.json",
    USAGE_VERDICTS_V1: "usage-verdicts.v1.schema.json",
    CLAUDE_HOST_USAGE_V1: "claude-host-usage.v1.schema.json",
    CLAUDE_PROCESS_USAGE_CACHE_V1: "claude-process-usage-cache.v1.schema.json",
    CODEX_MODEL_CATALOG_V1: "codex-model-catalog.v1.schema.json",
    CODEX_LOGIN_V1: "codex-login.v1.schema.json",
}


def load_schema(format_id: str) -> dict[str, Any]:
    """The JSON Schema of the format ``format_id``, as a new dict.

    ``format_id`` is a key of :data:`SCHEMA_FILES`. The result passes
    :func:`llm_kit.schema.json_schema.check_schema`; validate data with
    :func:`llm_kit.schema.json_schema.validate`. Raises :class:`KeyError` for an
    unknown format id.
    """
    if format_id not in SCHEMA_FILES:
        raise KeyError(f"unknown llm-kit format {format_id!r}; known: {sorted(SCHEMA_FILES)}")
    text = resources.files(__package__).joinpath(SCHEMA_FILES[format_id]).read_text(encoding="utf-8")
    return json.loads(text)
