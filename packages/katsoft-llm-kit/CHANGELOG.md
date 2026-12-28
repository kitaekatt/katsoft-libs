# Changelog: katsoft-llm-kit

Each released version has one entry. The quality bar is in the repository's root `AGENTS.md`, "Quality bar". An entry records which bar lines pass for the pieces that version adds or changes.

## 2.5.0

A Codex picture starts sooner and the command ends sooner.

- The model no longer retypes the prompt. It writes one word, and a Codex hook of this package puts the exact prompt into the image tool. Codex's hooks are on for this one hook alone, trusted by the hash that `codex app-server` reports, for its own run; the hooks of the Codex home and of projects do not run. A picture is written only when the hook saw the tool run with the exact prompt. README, "The exact prompt".
- Codex is ended when its picture is saved; the model's last word is not waited for.
- A picture run asks for the `ultrafast` service tier where the entry's model lists it. `generate_image()` takes a new optional `service_tier`, and `llm-kit image generate` a new `--service-tier`; `None` or `none` sends none. The entry still names the model.
- `run_cli_streaming` takes three new optional parameters: `stop_when`, which ends the child and every process below it as soon as it is true, `keep_stdin`, which leaves stdin open after the request, and `exact_stdin`, which sends the request without turning its line breaks into CR LF on Windows. A Codex picture run sends its request so.
- Line 1: pass; `generate_image`, `run_cli_streaming` and the `image` command document the new parameters. No public name is added: `llm_kit.adapters.codex_image_hook` is the script of the hook.
- Line 2: pass; package version is `2.5.0` (a minor release: new optional parameters and a new default) and this entry records the change.
- Line 3: pass; `tests/llm-kit/test_codex_image_generation.py` calls the command and `generate_image()` against a stand-in program that runs the hooks as Codex does: the exact prompt, the trust, no picture without the hook's word, the early end, the service tier and the hook command of each system. `run_cli_streaming`'s new parameters are exercised through those calls.
- Line 4: pass; the prompts and names are generic.
- Line 5: pass; no example changes.
- Line 6: pass; no file format is added: the run and its hook pass the prompt and the call's id as plain text in the run's own folder, which is removed with it.
- Line 7: pass; the Codex route is updated in place.
- Line 8: pass; tests assert that only the package's hook is trusted and no trust is bypassed, that the prompt is on no command line, that a run the hook did not see with the exact prompt keeps no picture, and that the early end leaves no process. That codex runs no hook of the user's home or of a project, and that a failing hook blocks the tool, is checked with codex 0.174.0 by `test/real-codex.test.mjs` of `@katsoft/llm-kit-send`, which gives Codex the same settings.
- Live Claude suite (`docs/reference/package-release.md` step 4, `adapters/` changed) on Claude Code 2.1.354: 10 passed.

## 2.4.0

An application can now stop `llm-kit image generate` with a Codex entry, and can tell a refusal from a fault. A prompt can no longer make a picture run read a file of the user. A server can use a Claude or a Codex subscription from a credential in a variable (README, "Harness logins").

- SIGTERM or SIGINT ends every process that the command started, removes the run's picture folder and temporary file, writes nothing to `--output`, and exits 143 or 130. A signal that comes as the picture moves into place is ignored. Windows runs no handler: a caller there ends the tree with `taskkill /T /F`.
- A run with no picture because Codex refused the request for safety prints `{"protocol":1,"kind":"image","status":"declined","endpoint":...,"reason":...}` on stdout and exits 1. `reason`, the stderr message and `ImageGenerationError.declined` are the same words, which start `Your request was rejected by the safety system`.
- A Codex run with no picture says why from codex's log of the failed tool call, then from codex's words: a refusal, a spent subscription limit, too many requests or a lost login, else what failed, or `codex gave no reason` (never the model's `undefined`). When any failed call is not the image service's, such as a file that could not be read, the answer is a refusal or what failed, because a path from the prompt can imitate the log. The words are those of `@katsoft/llm-kit-send`. Shared cases for every language: `tests/formats/codex-failed-picture/`.
- A Codex picture run works in a folder of its own under a Codex permission profile that reads that folder and the system files codex needs, in place of `-s read-only`, which read any file of the user that a prompt made the model name. It also has no tool but the image tool, as in `@katsoft/llm-kit-send`: web search, connected apps, plugins, sub-agents, hooks, browser, computer use, goals and skills are off, and no rules file or project document is read; `build_codex_exec_argv` takes a new optional `ignore_rules` flag. References are attached to the conversation and the model passes no file path. A codex older than 0.174.0 is refused for pictures. Text runs are unchanged. `build_codex_exec_argv` accepts `sandbox=None`. The `cwd` of `generate_image()` is now where the model catalogue is read.
- `run_cli_streaming`, which the Claude, Codex and OpenCode backends and the Codex catalogue reader also use, now ends the child and every process below it on a timeout, on a hard-stop marker and on any exception that leaves it. Before, a timeout or marker killed only the direct child, and an exception left it running. It takes a new optional `stdout_lines` list.
- `generate_image()` takes a new optional `before_write` callable.
- A pre-release Codex such as `0.180.0-alpha.5.1` now accepts the catalogue cache that says `0.180.0`; before, every read was refused as `catalog-stale`. A cache of any other version is still stale.
- A picture run passes `--ephemeral`, so it no longer leaves a saved Codex session. Other Codex runs do not pass it. `build_codex_exec_argv` takes a new optional `ephemeral` flag.
- A `claude setup-token` sign-in (`CLAUDE_CODE_OAUTH_TOKEN`) now counts as `subscription` when `claude auth status` and its `--text` form show the first-party sign-in with no Anthropic base URL; before, it was `metered`. A stored login whose text form shows another base URL is now `metered`. A call that fails with status 401 while the token is set names `claude setup-token`. The relay's resumed Claude turn keeps the token.
- On Windows, a process that has exited but is still listed by the system no longer counts as alive: not as a supervised job's surviving process, not as the holder of a relay registration, and not as an agent session's survivor. Before, this could leave a finished supervised job `indeterminate` with its lease held, or refuse a new registration with `registration_conflict`.
- On Windows, a state file that a reader holds open no longer makes its atomic replacement fail; the writer waits up to about two seconds. Before, a status read could make a supervisor record a good job as `indeterminate`.
- `llm-kit login codex` signs in to a new Codex ChatGPT login of its own and writes it to stdout as one string, `codex-login-1.` and the base64url form of its `auth.json` with no API key. It refuses a terminal.
- With `LLM_KIT_CODEX_LOGIN` set to that string and `CODEX_HOME` set to a lasting folder, every start of Codex by llm-kit uses a home of the login's own below that folder, and no `codex`, `claude` or `opencode` child gets the string. The new public names are in `llm_kit.adapters.codex_login`. A new file format, `llm-kit.codex-login/v1`, has a schema and shared cases in `tests/formats/codex-login/`.
- Line 1: pass; `run_cli_streaming`, `generate_image`, `ImageGenerationError` and the `image` command document the new behaviour. The new public names (`CODEX_LOGIN_ENV`, `CodexLoginError`, `codex_environment`, `export_credential`, `CODEX_LOGIN_V1`) are documented and listed in `public-surface.json`; `claude_auth` and `codex_auth` keep their signatures.
- Line 2: pass; package version is `2.4.0` (a minor release: the new parameters, command and variable are optional) and this entry records the change.
- Line 3: pass; `tests/llm-kit/test_runner_stops_processes.py` calls `run_cli_streaming`, and `tests/llm-kit/test_codex_image_generation.py` stops and calls the command and `generate_image()`, against stand-in programs, with the reads, the version gate, the references and the failure reasons. `tests/llm-kit/test_codex_login.py` calls `codex_environment` and runs `llm-kit login codex`, which calls `export_credential`, against a stand-in `codex`; `tests/llm-kit/test_harness_auth.py` calls `claude_auth`.
- Line 4: pass; the prompts and names are generic.
- Line 5: pass; no example changes.
- Line 6: pass; `codex-login.v1.schema.json` covers the part of `auth.json` that llm-kit relies on, `docs/reference/llm-kit-formats.md` states the format, and the cases and the export are validated against the schema. The picture-failure cases read codex's log, which is codex's format, not a file format of this package.
- Line 7: pass; the Codex route and the runner are updated in place. `codex_login` and its format pass the other lines before a client adopts them.
- Line 8: pass; tests assert that a stop ends the stand-in and its child, during the run and during each preflight call, and leaves no picture, picture folder or temporary file. For the logins: `test_harness_auth.py` asserts every `metered` case of a token sign-in; `test_codex_image_generation.py` asserts that a picture run names no sandbox mode and lets codex's tools read only the run's own folder, which is removed, that it has no tool but the image tool, that an older codex is not run, and that a file error or a forged log line decides no quota or login state (the shared cases); `test_codex_login.py` asserts that each start of Codex gets the login's home and not the string, that a Claude or OpenCode child never gets it, that a refused string writes nothing and appears in no error, the folder and file modes, the refusal of a `CODEX_HOME` in `~/.codex`, and that a failed or stopped export prints nothing and removes its temporary home; the shared cases in `tests/formats/codex-login/cases.json` fix the import rules for every language.
- Live check of pictures with codex-cli 0.174.0 on macOS, on a ChatGPT login: a picture from a prompt and one reference picture was made with every other tool off, and codex reported no setting as unknown; a prompt naming a picture file outside the run made none, with `unable to read referenced image at ...: Operation not permitted`.
- Check with codex-cli 0.174.0, no model call (a local server that never answers as the model provider): a stopped command left none of `codex` and the `git` processes it had started, and exited 143 and 130.
- Live Claude suite (`docs/reference/package-release.md` step 4, `adapters/` changed) on Claude Code 2.1.354: 10 passed. An earlier run of the same day gave 9 passed, 1 failed: in `test_haiku_labels_the_story_file_completely_and_a_follow_up_is_pinned` the model's answer did not fit the answer schema (edge labels of the wrong type).
- Live Claude suite again after the token and login changes (`adapters/` and `relay/resume.py` changed) on Claude Code 2.1.354: 10 passed.
- Live Claude suite after the OpenCode login fix and the Codex picture changes (`adapters/` changed) on Claude Code 2.1.354: 10 passed. Earlier runs of the same day had 1 failure each in `test_haiku_labels_the_story_file_completely_and_a_follow_up_is_pinned`: the test's own prompt did not say that an edge label is a string, and haiku sometimes gave an object. The prompt now states the shape, as the shipped one does; the test then passed 10 of 10 alone.

## 2.3.0

`llm-kit image generate` and `generate_image()` can make a picture with the Codex CLI. A Codex entry in the model-endpoints registry declares `output: image`. On a ChatGPT login the picture is on the subscription, with no API cost; any other login is `metered`, and the default cost consent refuses it before the run. `--reference` (and the `references` parameter) attaches up to 5 reference pictures. A refusal for cost now ends with its reason. An image entry, HTTP or Codex, is `unroutable` in a declaration of text models.

- Line 1: pass; `generate_image` documents the new parameters, results and errors. No public name is added: `llm_kit.adapters.codex_image` is internal.
- Line 2: pass; package version is `2.3.0` (a minor release: nothing is removed or changed for an HTTP entry) and this entry records the change.
- Line 3: pass; `tests/llm-kit/test_codex_image_generation.py` calls the command and `generate_image()` against a fake `codex` program.
- Line 4: pass; the entry names and prompts are generic.
- Line 5: pass; no example changes.
- Line 6: pass; no file format is added. The registry's `output` key now also applies to a Codex entry, and any other harness that declares it is skipped with a note.
- Line 7: pass; no client uses the Codex route yet.
- Line 8: pass; tests assert the read-only sandbox with approvals off, no user configuration, no project document, no shell tool, the prompt outside the argv, the refusal of every login but ChatGPT before the run, and that a thread id which is a path is never followed or removed.
- Live check with codex-cli 0.174.0: one picture from a prompt and one from a reference picture, both 1536x1024 as requested, on a ChatGPT login.
- The live Claude suite (`docs/reference/package-release.md` step 4) passed: 10 passed with Claude Code 2.1.354.

## 2.2.0

Adds `llm-kit image generate` for OpenAI-compatible image endpoints in the model-endpoints registry. Requests support top-level and stable-diffusion.cpp prompt-embedded seeds, require dimensions that are positive multiples of 16, check the returned PNG dimensions, and write atomically. Cost consent applies before dispatch.

- Line 1: pass; `ImageGenerationError`, `generate_image`, and `IMAGE_GENERATION_REQUEST_V1` are documented and listed in `public-surface.json`.
- Line 2: pass; package version is `2.2.0` and this entry records the change.
- Line 3: pass; `tests/llm-kit/test_image_generation.py` exercises registry parsing, both seed shapes, success, invalid size, HTTP errors, and modality refusals.
- Line 4: pass; tests use a local synthetic HTTP server and generic endpoint labels.
- Line 5: pass; no example changes.
- Line 6: pass; `image_generation_request.v1.json` describes the request and is validated by the HTTP contract test.
- Line 7: pass; the image generation path is not adopted by a client in this change.
- Line 8: pass; endpoint modality and consent checks run before dispatch; modality refusal is covered by tests.
- The live Claude suite (`docs/reference/package-release.md` step 4) passed: 10 passed with Claude Code 2.1.354.

## 2.1.0

Usage reserves now express a routing preference instead of consuming actual quota. An otherwise eligible entry with a positive measured balance at or below its reserve stays available; the reserve changes pacing and ordering only. A measured zero balance or observed quota/credit halt still blocks it. See the [usage override contract](../../docs/reference/llm-kit-formats.md#user-usage-overrides-llm-kitmodel-overridesv1) for the precise declaration and consult ordering. This supersedes the reserve-based hard block introduced in 1.51.0.

- Line 1: pass; this changes existing reserve, ranking and seat-selection behavior without adding public API.
- Line 2: pass; package version is `2.1.0` and this entry records the change.
- Line 3: pass; reserve ranking, default fallback and zero-quota behavior have focused regression coverage.
- Line 4: pass; tests use synthetic usage data and do not call live harnesses.
- Line 5: pass; no examples changed.
- Line 6: pass; no file formats changed.
- Line 7: pass; existing usage, ranking and seat-selection paths are updated in place.
- Line 8: pass; reserve changes preference only and does not add or change a security property.

- Live Claude suite (`docs/reference/package-release.md` step 4, `adapters/` changed): 10 passed on Claude Code 2.1.347.

## 2.0.1

The Codex catalogue reader retries one refusal once: a cache whose account identity changed during the read. `codex debug models` refetches and rewrites `models_cache.json` whenever the cache carries another identity than its own, so on a machine where Codex sessions with different identities share one `CODEX_HOME`, a read that follows another session's write saw the identity change and refused, and a dispatch failed intermittently. The second read starts from this CLI's own identity.

- `ModelResolutionError.identity_changed` is True only for the identity-change refusal of `accept_snapshot`; `read_codex_catalog` runs the whole read once more (identity before, `codex --version`, `codex debug models`, cache read) on that refusal and accepts only a second read that passes every check. A second identity change refuses as before. No other refusal is retried.
- Line 1: pass; `identity_changed` is a keyword attribute of an existing public class and is documented there. Line 2: pass; package version is `2.0.1` and this entry records the change.
- Line 3: pass; `test_codex_catalog.py` covers an identity change on the first read only (accepted after one retry), on both reads (refused after two reads) and a refusal that is not retried.
- Line 4: pass; the tests use synthetic catalogues. Line 5: pass; no example changes. Line 6: pass; no file format changes. Line 7: pass; the existing reader is updated in place. Line 8: pass; a catalogue is still accepted only when one read is self-consistent.
- Live Claude suite (`docs/reference/package-release.md` step 4, `adapters/` changed): 10 passed on Claude Code 2.1.352.

## 2.0.0

Shipped Codex defaults use the newest model of their line instead of a pinned version. The `sol`, `luna` and `astra` registry entries declare `model_family` (`sol`, `luna`, `astra`) and no `model`. When an entry is selected for dispatch, llm-kit reads the active Codex CLI's model catalogue once and resolves the family to its newest listed member (`gpt-<major>[.<minor>]-<family>`, versions compared as integers; hidden ids and ids with an `upgrade` are skipped; a tie is refused). A family never resolves to another family. The effort is checked after the model is chosen, against that model's catalogue menu; neither is lowered.

- Breaking: the Codex effort profiles are removed from `llm_kit.registry.model_profiles`. A Codex model's menu is the one its catalogue lists, so a new model or effort token (such as `persistent`) needs no release. `harness_effort_order("codex")` and `effort_menu` for a Codex endpoint are empty (model-defined). `CODEX_EFFORT_ORDER` and `CODEX_EFFORT_MENU` stay exported; no validator reads them.
- Breaking: `EndpointEntry.model` is `None` for a family entry, which carries `model_family`. Code that reads `entry.model` for a Codex entry resolves it with `llm_kit.dispatch.model_resolution.resolve_entry` (or reads `BackendSelection.model` / `BackendSelection.resolved`).
- `llm_kit.registry.model_family` (pure, standard library): the slug grammar, `parse_catalog`, `accept_snapshot`, `select_newest`, `resolve_in_snapshot`, `ResolvedModel`, and `ModelResolutionError` with a `reason` (`harness-unavailable`, `catalog-unreadable`, `catalog-unverified`, `catalog-stale`, `family-unknown`, `family-ambiguous`, `model-unlisted`, `effort-unsupported`, `unresolved`).
- `llm_kit.adapters.codex_catalog.read_codex_catalog` runs `codex --version` and `codex debug models` with the dispatch working directory and environment; the environment's `LLM_KIT_CODEX_EXECUTABLE` and `PATH` decide the executable. It accepts the printed catalogue only when `$CODEX_HOME/models_cache.json` exists, names the running CLI version, was fetched at most 15 minutes ago (`max_age`) and not in the future, keeps the same account identity through the read, and holds the same normalized records with no duplicate slug. A bundled fallback, a stale cache, or a cache another Codex account rewrote during the read (even with the same records) is refused with its reason, never used. An unreadable or non-UTF-8 cache, a misconfigured executable and a hung or unlaunchable command are `ModelResolutionError`s too, so a ranking moves to the next entry.
- One snapshot per selection: `create_backend`, `EndpointResolver`, `describe` for a process caller with a backend factory, `run`, the review lane and the pipeline route resolve an entry once and bind the backend to that snapshot (`BackendSpec.catalog`, `CodexCliBackend.catalog`). `BackendSelection.resolved` and `EntryState.selection` carry the resolution. `CodexAdapter.build_argv` takes an optional `resolved` (it sends that resolution's validated effort when the call names none, and refuses a resolution of another entry, harness or selector through `ResolvedModel.check_selector`, such as a same-id resolution made from another registry layer; an exact id the caller named, `ResolvedModel.override`, still runs) and otherwise reads one snapshot in its `cwd`.
- The catalogue is read in the directory the selection's calls run in, never the project root: `create_backend`, `EndpointResolver`, `harness_selection` and `describe` take `cwd` (default: the current directory, where a call that names none runs), `run` uses its request options' `cwd`, `invoke` its confined workspace directory, the review lane its lane directory, `llm-kit complete` its `--cwd` (or a protocol request's `options.cwd`), and the pipeline's `route`, `routed_model`, `declared_backend_and_model` and `resolve_declaration` take `cwd`. A backend factory passed to `describe`, `run` or `invoke` receives `cwd` when the call names a directory. `CatalogSnapshot.cwd` records where a snapshot was read; the Codex backend and `build_argv` refuse a selection made for another directory (`catalog-unverified`).
- The pipeline ranks the declaration and resolves its Codex entries on every `route()` call, not once per process (the memoized `Reselector` still keeps reachability and recorded failures), so a newly released model, or a preferred family that becomes available, is selected by the next run. `routed_model(backend=)` and `declared_backend_and_model(backend=)` report the model of the backend `route()` returned, so overlapping routes of one declaration never answer for each other; without `backend` they rank and resolve again. A fall-through dispatches the resolution its re-ranking made. Pipeline rankings (`route`, `resolve_declaration`) resolve Codex entries, so one that cannot be resolved here is `unavailable` and skipped.
- `describe` reports an entry it cannot resolve as the new disposition `unavailable` (with the reason) and selects the next. A session `describe` and `llm-kit models catalog` read no catalogue; a Codex row lists `effort_source` `harness-catalog` (or `harness-catalog+project-subset`) and a note. Offline project validation keeps a Codex row's declared `efforts` subset and checks only its shape; dispatch enforces the subset and the catalogue menu. A Codex session id (`gpt-6.2-sol`) matches its family entry by grammar for `is_self` and `models seats`.
- Config layers: a layer that sets `model` for an endpoint replaces a lower layer's `model_family`, and the reverse, so `model: gpt-6.1-sol` in a user layer pins the shipped `sol` entry. `model_family` is accepted only for the `codex` harness, and an entry sets exactly one of the two.
- The CLI maps `ModelResolutionError` to exit 1 with `{"error": {"kind": "model-resolution", "reason", "message"}}`; `llm-kit models resolve` adds `model_family`, `efforts` and `catalog` for a Codex entry, resolves once (with `--model` and `--cheap` applied while ranking, as `complete` does), and refuses a default effort the resolved model's menu lacks (`effort-unsupported`) instead of reporting it deliverable.
- Line 1: pass; every new public name is in `public-surface.json` and has a docstring.
- Line 2: pass; package version is `2.0.0` (a major version: entries and profiles consumers read changed shape) and this entry records the change.
- Line 3: pass; `test_model_family.py` (grammar, ordering, hidden and retiring ids, ties, snapshot acceptance, effort after model), `test_codex_catalog.py` (the reader, its command and environment, and the schema), `test_latest_resolution.py` (factory, resolver, layers, describe, session describe, the call directory, effort reporting and `build_argv`, a pipeline run through `complete()` and a second run that selects a newer release, one catalogue read per selection) and `test_model_profiles.py` (both Codex paths check the catalogue menu).
- Line 4: pass; the catalogue tests use synthetic catalogues; no real catalogue is pinned.
- Line 5: pass; `examples/resolve_latest.py` resolves the `sol` family against a stand-in Codex CLI in plain Python.
- Line 6: pass; `llm-kit.codex-model-catalog/v1` (`codex-model-catalog.v1.schema.json`) describes the catalogue llm-kit reads, and `test_codex_catalog.py` checks that the reader and the schema agree.
- Line 7: pass; existing registry, dispatch, pipeline and CLI pieces are updated in place.
- Line 8: pass; a bundled, stale, future-dated, foreign-account (also with identical records) or mismatched catalogue is refused in `test_model_family.py` and `test_codex_catalog.py`, so dispatch never runs a model the active account's catalogue does not list.
- Live Claude suite (`docs/reference/package-release.md` step 4, `adapters/` changed): 10 passed on Claude Code 2.1.352.

## 1.51.2

The shipped `sol` registry entry resolves to `gpt-6.2-sol`, the newest sol model the Codex catalogue (fetched 2026-12-17, Codex CLI 0.178.0) lists. It was `gpt-6.1-sol`. This is an interim move that keeps the 1.x static ids current; it is not a change of model family.

- `gpt-6.2-sol` has a model profile with the same menu as the other Sol ids (low through ultra). `gpt-6.1-sol` stays listed as an older generation.
- `luna` (`gpt-6-luna`) and `astra` (`gpt-6.3-astra`) are unchanged: each is already the newest of its family.
- The comment on the shipped sol and luna entries no longer claims a 2026-10-23 measurement; it cites the 2026-12-17 catalogue.
- Line 1: pass; no public name changes. Line 2: pass; package version is `1.51.2` and this entry records the change.
- Line 3: pass; `test_model_profiles.py` pins the `gpt-6.2-sol` menu and the shipped sol id.
- Line 4: pass; the change is a public model id. Line 5: pass; no example changes. Line 6: pass; no file format changes (the `models_endpoints` golden names the new id). Line 7: pass; an existing registry entry is updated. Line 8: pass; no security property changes.
- The live Claude suite (`docs/reference/package-release.md` step 4) did not run: no file under `adapters/` or a Claude spawn path changed.

## 1.51.1

The shipped `astra` registry entry resolves to `gpt-6.3-astra`, the model the Codex catalogue (fetched 2026-12-16, Codex CLI 0.178.0) ranks first ("Our most capable and intuitive model."). It was `gpt-6-astra`, which the same catalogue lists as a previous generation.

- `gpt-6.3-astra` has a model profile with the same menu as the older Astra ids (low through ultra). The catalogue also lists a `persistent` level for it; that level is not on `EFFORT_SCALE`, so it is not offered. `gpt-6.2-astra` and `gpt-6-astra` stay listed as older generations.
- `sol` (`gpt-6.1-sol`) and `luna` are unchanged.
- Line 1: pass; no public name changes. Line 2: pass; package version is `1.51.1` and this entry records the change.
- Line 3: pass; `test_model_profiles.py` pins the `gpt-6.3-astra` menu and `test_model_catalog.py` pins the shipped astra seat.
- Line 4: pass; the change is a public model id. Line 5: pass; no example changes. Line 6: pass; no file format changes (the catalog golden hashes change with the model id). Line 7: pass; an existing registry entry is updated. Line 8: pass; no security property changes.
- The live Claude suite (`docs/reference/package-release.md` step 4) did not run: no file under `adapters/` or a Claude spawn path changed.

## 1.51.0

A per-entry usage `reserve` replaced `reset_mode`. In 1.51.0, `reserve` was a number from 0 to 100 (default 0) at harness or model scope in `model-overrides.yaml`: the percent of every usage window held back for the user. That release reduced each paced entry's remaining share before computing pace and usability, so the window closest to running out after the reserve bound. At 0 behavior was unchanged. At 100 a paced entry was never usable. Unpaced entries ignored it. The 2.1.0 behavior supersedes this reserve-based eligibility rule.

- Breaking, no shim: `reset_mode` is now an unknown key and fails loading with the file and field named; `reset_ids`, `reset_endpoints`, the `Reset:` render line, the "reset available (config)" label, reset-first ordering and the session rule's reset wording are removed. The exhaustion bypass has no replacement.
- `ModelOverride` and `Disposition`/`EntryState`/`Seat` carry `reserve` (percent) in place of `reset_mode`. `ConserveSpec.reserve` and `Budget.reserve` carry the percent into the readers; `Budget.remaining` stays the actual share, `Budget.effective_remaining` is the share after the reserve, and `Budget.held_by_reserve` marks real quota the reserve holds back. `conserve_usage` never parses `reserve`; only the overrides file sets it.
- In 1.51.0, an entry the reserve emptied was out of quota and rendered `out of quota until <reset> (reserved: 40% held, 35% left)`; that output and eligibility rule were superseded in 2.1.0. `describe` JSON adds per-entry `reserve` (and actual `remaining` and `window_remaining` when a reserve is set); `models usage` applies the same reserve.
- The session pin records the reserve each measured verdict used and recomputes when it changes; an observed dispatch halt holds under any reserve. `llm-kit.usage-verdicts/v1` accepts the optional `reserve` in `spec` and `budget`.
- Line 1: pass; the changed public classes (`ModelOverride`, `ModelOverrides`, `ConserveSpec`, `Budget`) keep their docstrings and document the `reserve` field and its percent unit.
- Line 2: pass; package version is `1.51.0` and this entry records the change.
- Line 3: pass; `test_usage_reserve.py` covers the readers, every-window binding, the 40% worked example, reserve 100, held rendering, unpaced entries, pin recompute, halts and seats; `test_model_overrides.py` covers loading, precedence, validation and the seat parity vector.
- Line 4: pass; the change is generic usage policy with synthetic readings only.
- Line 5: pass; `examples/usage_overrides.py` resolves a harness `reserve` and a model `disabled` in plain Python.
- Line 6: pass; `llm-kit.model-overrides/v1` now validates `reserve` (number, 0 to 100) and rejects `reset_mode`; the shared cases in `tests/formats/model-overrides/cases.json` run against both the schema and the reader.
- Line 7: pass; existing dispatch and registry pieces are updated before adoption.
- Line 8: pass; in 1.51.0, `test_usage_reserve.py` asserted the reserve-based block and `test_model_overrides.py` asserted that an observed halt survived a reserve change. The former behavior was superseded in 2.1.0.
- Live Claude suite (`docs/reference/package-release.md` step 4, `adapters/usage_sources.py` changed): 10 passed on Claude Code 2.1.347.

## 1.50.0

Claude pacing uses the desktop account's host reading when supplied by the orchestrator. Process callers refresh their own login with `claude -p /usage`; the statusline snapshot is not a usage source.

- `parse_host_plan_usage` validates and normalizes host plan windows, and `use_host_claude_usage` sets or clears the process-scoped reading. `read_claude_pool` evaluates applicable five-hour, all-model weekly and matching model weekly windows and binds to the least remaining pace; unavailable host status returns no data with its note.
- Process reads run Claude Code with plugins, hooks and MCP disabled, require the local `/usage` result and a config-cache timestamp from that run, then atomically cache parsed windows for a 120-second throttle. A failed refresh returns no data even when an older throttle cache exists. Host and process readings use the same window selection and pacing verdict. The public `CLAUDE_SNAPSHOT` name was removed.
- `llm-kit models describe --claude-usage PATH` accepts a plan JSON object or a whole `get_usage` result and reports malformed input as a configuration error.
- `llm-kit.claude-process-usage-cache/v1` defines the atomic 120-second process cache and is checked by its reader and writer tests.
- Line 1: pass; `HostClaudeUsage`, `parse_host_plan_usage`, `use_host_claude_usage`, and `CLAUDE_PROCESS_USAGE_THROTTLE_SECONDS` are documented; the removed `CLAUDE_SNAPSHOT` is no longer exported.
- Line 2: pass; package version is `1.50.0` and this entry records the change.
- Line 3: pass; `test_claude_host_usage.py` covers parsing, host precedence, applicable window binding, unavailable status, CLI input shapes and ranking; `test_claude_process_usage.py` covers result validation, cache provenance, failed refresh, throttle, five-hour binding and model-scoped Fable usage.
- Line 4: pass; the implementation adds generic Claude host usage support and synthetic tests only.
- Line 5: pass; no example behavior changed; package examples remain plain Python.
- Line 6: pass; `llm-kit.claude-host-usage/v1` documents both accepted JSON shapes, and `test_claude_host_usage.py` validates each reader shape against the schema; `llm-kit.claude-process-usage-cache/v1` validates process cache reads and writes.
- Line 7: pass; existing adapter and CLI pieces are updated before adoption.
- Line 8: pass; the spawn test checks the exact `/usage` argv and proves the child environment removes `CLAUDECODE`; the reader tests assert failed refreshes return no number and cache provenance is current-run-only.

## 1.49.0

Every caller's `describe` treats usage headroom as a binding route choice. Usable reset entries stay first. Among the remaining declaration blocks, unpaced local entries keep their positions; paced entries fill the other positions in descending pace, then unpaced subscription, metered, or unknown-cost entries remain in declaration order. A positive remaining reading about to reset outranks ordinary pace values while still rendering as "about to reset". Front-door groups move as a unit according to their declared entry.

- The session rule dispatches to `[default]`. It permits another entry only for independence, a printed row constraint triggered by a fact about the unit, or a failed dispatch; every choice from a multi-entry declaration is announced with a required reason.
- An omitted `conserve_usage` key remains distinct from explicit `false`. A Claude or Codex entry with verified subscription auth uses the harness `seven_day` pool for ranking and quota checks for every caller; observed halts propagate to omitted-key siblings on the same harness account. Explicit pool mappings remain unchanged.
- Observed quota halts on omitted-key Claude or Codex entries now pin the inferred pool across CLI, dispatch, jobs, and seats paths.
- Line 1: pass; no public names changed. The internal omission marker and ranking state are documented at their parsing and data boundaries.
- Line 2: pass; package version is `1.49.0` and this entry records the behavior change.
- Line 3: pass; `test_pace_binding.py` covers process and session default routes, local position, about-to-reset ordering, omitted versus explicit false, and shared-pool halt propagation. The full llm-kit suite passes.
- Line 4: pass; only generic harness and routing behavior was added.
- Line 5: pass; no example behavior changed.
- Line 6: pass; no file format changed.
- Line 7: pass; existing dispatch and registry pieces were updated before adoption.
- Line 8: pass; the selection and shared-pool behaviors are asserted by the tests above; no new security policy was introduced.

## 1.48.0

Claude and Codex count as subscription when their login is a subscription login.

- `ANTHROPIC_BASE_URL` set to the first-party endpoint `https://api.anthropic.com` (with or without a trailing slash) does not divert billing. The Claude probe then reads `claude auth status`, and claude.ai auth counts as subscription. Any other base URL, an API key or an auth token still counts as metered.
- One definition of the rule, the new public `registry.cost.billing_diverting_hits` (with `FIRST_PARTY_ANTHROPIC_BASE_URL`), serves `harness_auth.claude_auth`, the `claude_bg` preflight and callers that judge a session environment, such as an orchestrator's native Agent-tool entries.
- The Codex probe reads `codex login status` first (an API key login counts as metered), then `codex doctor --json --network-only` for the model provider. It does not run the full doctor, which took 5 to 30 s or more and timed out. Each command has a 60 s bound.
- Line 1: pass; `registry.cost.billing_diverting_hits` and `FIRST_PARTY_ANTHROPIC_BASE_URL` are listed in `public-surface.json`; the docstring gives purpose, input, output and errors.
- Line 2: pass; package version is `1.48.0` and this entry records the change.
- Line 3: pass; `tests/llm-kit/test_harness_auth.py` covers first-party URL, proxy URL, key with first-party URL, the shared preflight rule, Codex ChatGPT login with a slow full doctor, and Codex API key login.
- Line 4: pass; no client names, prompts or data added.
- Line 5: pass; no example behavior changed.
- Line 6: pass; no file format changed.
- Line 7: pass; existing modules updated.
- Line 8: pass; the billing rule has one definition and the tests above assert it. Live suite (`LLM_KIT_LIVE_CLAUDE=1`, Claude Code 2.1.337): 10 of 10 pass. The graph-labels case failed once on a model answer that did not fit the schema, then passed 2 of 2 reruns. Before this change the same case was refused on this machine (`ANTHROPIC_BASE_URL is set`).

## 1.47.0

- Codex-backed review lanes set `extras.sandbox` to `read-only` and `extras.network` to `false`; other backends receive no extra controls. The review-lane CLI exposes `--sandbox read-only` as its only sandbox value.
- Line 1: pass for the changed `run_lane` behavior and CLI argument (existing docstrings plus argument help describe the policy).
- Line 2: pass; package version is `1.47.0` and this entry records the change.
- Line 3: pass; `test_a_codex_review_lane_uses_read_only_without_a_network_flag` covers the Codex path; existing lane tests cover other harness dispatch.
- Line 4: pass; no client names, prompts or data added.
- Line 5: pass; no example behavior changed.
- Line 6: pass; no file format changed.
- Line 7: pass; this existing review-lane module is updated before client adoption.
- Line 8: pass; the argv regression asserts `-s read-only` and absence of a Codex network configuration flag.

## 1.46.0

Declarations and consult seats share the user's per-model usage overrides.

- `registry.model_overrides` reads `model-overrides.yaml` from the neutral user config directory, or `LLM_KIT_MODEL_OVERRIDES_FILE`.
  Reads create nothing. Invalid structure, unknown keys, duplicate keys and non-boolean switches fail loudly.
  Harness fields apply first, then model fields individually; disabled takes precedence over reset.
- `describe()` and `Reselector` exclude disabled entries before probes and retain them in floor diagnostics.
  Usable reset entries come first in declaration order, ahead of the remaining pace order.
  Reset also takes precedence over ordinary front-door member order.
  Actual usage remains visible in text and JSON. A usable reset adds the reset choice rule and `Reset:` line.
  Reachability, requirements, consent and caller exclusions still apply.
- Observed dispatch halts still block reset entries and their pool siblings until the reset time.
  The session cache retains explicit halt provenance and recognizes earlier halt pins.
- `discover_seats()` marks disabled seats, restores reset seats from measured exhaustion and removes their behind-pace penalty.
  Relation precedence and tier order remain; reset takes priority within a relation and tier.
- `llm-kit models overrides` prints the path and resolved policy as JSON.
  `models describe` and `models seats` show overrides; JSON includes effective switches and reset ids.
- Schemas describe user overrides and the session usage cache. Shared cases cover malformed overrides and seat parity.
  `examples/usage_overrides.py` uses a temporary file and runs without a harness or client app.

Quality bar review:

1. Public API documented: pass. New policy types, methods and loader have input, result and error documentation.
   `public-surface.json` lists the policy module, path helpers, schema ids and changed selection records.
2. Semver and changelog: pass. Minor version 1.46.0 and this entry.
3. Tests for each public function: pass. The 33 override cases fail against source commit 636a6329 and pass after the changes.
   The targeted suite passes 802 tests. `uv run --extra dev pytest -n 4` passes 5,890 tests with 106 skips.
4. No client names, prompts or data: pass. Only generic user policy, harness names and synthetic test entries.
5. Examples without a client app: pass. `WHEEL_CLOSURE_SOURCE=local uv run --extra dev pytest tests/packaging` passes all 58 checks.
   The checks build the wheels, install them in empty environments, and run the examples with plain Python.
6. JSON Schema for each file format: pass. Override reader cases validate against `MODEL_OVERRIDES_V1`.
   Halt pin tests validate new and earlier records against `USAGE_VERDICTS_V1`.
7. Gate before adoption: pass. Lines 1 to 6 and 8 pass; no client adoption or publication in this unit.
8. Security properties tested: pass. `test_disabled_is_never_probed_or_default_and_harness_floor`,
   `test_reset_respects_exclusion_reachability_and_consent`, `test_jobs_halted_endpoints_still_exclude_reset`,
   `test_observed_halt_beats_reset_for_pool_siblings_then_expires` and `test_a_legacy_observed_halt_pin_still_beats_reset` cover the selection boundaries.
   The schema and YAML refusals use shared cases under `tests/formats/model-overrides/`.
   No adapter or Claude spawn path changed; the gated live Claude suite is not required.

## 1.45.0

Graph pages show the graph files that nothing runs, and the carry and until of a repeat.

Added:

- `llm-kit graph render` with no `GRAPH` lists every `*.graph.yaml` under the project root that no entry graph reaches under an "Unused" heading in the browser sidebar. Each is browsable like any file and is labelled when labels are on, so its graph text goes to the labelling model like any other graph file's. A file that fails to load does not stop the page: it is listed with its error text (the root's path taken out) and opens nothing. A file that an unused file runs is itself unused. The walk stays inside the root and skips directories that start with `.`, `node_modules` and `__pycache__`. A render with named graphs lists none.
- The catalog's optional `unused` list (`{file}` or `{file, error}`, sorted by file; a loaded file is also a key of `files`) in `llm-kit.graph-catalog/v1` and `/v2`: an optional key rather than a new version, because `render_page` has refused unknown keys since 1.44.0 (`docs/reference/llm-kit-formats.md`). `build_catalog` takes `unused=` (graph files to add when no entry reaches them); `project_catalog` with no names passes the files it finds. Shared cases `unused-file`, `unused-files-one-loaded-one-broken`, `labelled-with-unused-file` and four refused shapes.
- Browser: an opened `repeat` shows its `max`, `until` and each `carry` (name, initial value, next value) as mono text on its header, at most three carries and a count of the rest; the full text is its tooltip.

Changed:

- An opened `repeat` header no longer repeats "up to N rounds" in its second line; `max` is in the new mono line.

Quality bar for the pieces above:

1. Public API documented: pass. `build_catalog` and `project_catalog` docstrings state `unused`; the catalog module docstring and `docs/reference/llm-kit-graph.md` ("Render") describe the list and the walk. No public name is added, so `public-surface.json` is unchanged.
2. Semver release with a changelog: pass; version 1.45.0 in `pyproject.toml` and this entry.
3. Tests for each public function: pass. `test_render.py` calls `project_catalog`, `build_catalog` and the command's `run` on a fixture copy with unreached, broken and skipped files; `test_labels.py` calls `label_catalog` on a catalog with an unused file; `test_render_browser.py` pins the Unused group and the repeat header in the script.
4. No client names, prompts or data: pass. The tests use the `demo.*` fixture project.
5. Examples run without a client app: unchanged; `examples/render_graphs.py` needs no change.
6. JSON Schema for each file format: pass. `unused` is in `graph-catalog.v1.schema.json` and `graph-catalog.v2.schema.json`; the shared cases run in `test_the_shared_catalog_cases`, `test_render_page_is_the_reader_of_every_shared_catalog_case` and `test_formats.py`, and `test_a_graph_file_no_entry_reaches_is_listed_as_unused_and_a_broken_one_carries_its_error` validates the writer's output.
7. Gate before adoption: lines 1 to 6 and 8 pass; no client has adopted the change.
8. Security properties are tested: pass. The walk stays inside the root (`test_the_walk_stays_inside_the_project_root`, a link to a file outside is not listed); a load error carries no machine path (`test_a_graph_file_no_entry_reaches_is_listed_as_unused_and_a_broken_one_carries_its_error`); the browser sets the error and repeat text as text (`test_browser_script_never_parses_markup`, `test_the_list_has_an_unused_group_with_load_errors_shown_as_text`).

## 1.44.0

Graph pages carry inferred labels. `llm-kit graph render` asks a model (`haiku` by default) to write a title and description for each node, a text for each read between nodes and a gloss for each graph input and output, and draws them as inferred text that a Labels button in the page hides. Labels are on by default; if they cannot be made the command exits 3 and writes no page.

Added:

- `llm-kit graph render` flags `--no-labels`, `--relabel`, `--label-model IDS`, `--label-jobs N`, `--label-batch N` and `--label-cache DIR`, and exit status 3 (the labels could not be made: consent refused, no model usable, an unusable answer, a damaged cache entry; no page is written and an existing output file is left as it was; the message names the consent command or `--no-labels`). Progress lines go to standard error. `run(argv, *, labeller=None)` takes a labeller in place of the model. `llm_kit.graph.render` re-exports the label names lazily.
- `label_catalog` (`llm_kit.graph.render.labels`) labels a v1 catalog and returns a `llm-kit.graph-catalog/v2` catalog; one call per graph file (or per `--label-batch` nodes), concurrent (default 4), every answer checked against the call schema and the asked-for keys, one follow-up for missing keys pinned to the serving entry; cached by SHA-256 of what the model sees (`llm-kit.graph-labels/v1` under `$XDG_CACHE_HOME/llm-kit/graph-labels`, else `~/.cache/...`); a damaged entry fails loudly; evidence is read only inside the project root (symlinks resolved), op descriptions by a static `ast` scan, and the evidence fence escapes markup. Also `LabelCache`, `default_cache_dir`, `DEFAULT_JOBS` and `CACHE_DIRNAME`. `llm_kit.registry.user_paths` gains `cache_home()` and `neutral_cache_dir()`.
- `model_labeller` (`llm_kit.graph.render.label_model`) asks `haiku` (or the `--label-model` entries) through the declaration seam. Consent is read once per labeller under the scope `graph-labels` and the approved entries fix every call's entry map; the call is text-only and runs in the project root; a follow-up is pinned to the entry that served the first call; a refusal raises `LabelRefused` naming the exact `llm-kit consent set` command and `--no-labels`; it is thread-safe. Also `CONSENT_SCOPE`, `DEFAULT_LABEL_MODELS` and `DEFAULT_TIMEOUT_S`.
- The formats `llm-kit.graph-catalog/v2` (version 1 plus a required `labels`; `GRAPH_CATALOG_V2`, `graph-catalog.v2.schema.json`, shared cases `tests/formats/graph-catalog/cases.v2.json`) and `llm-kit.graph-labels/v1` (the cache entry; `GRAPH_LABELS_V1`, `graph-labels.v1.schema.json`, shared cases `tests/formats/graph-labels/cases.json`), and the label types in `llm_kit.graph.render.label_types` (`LabelCall`, `LabelReply`, `Labeller`, `LabelError`, `LabelRefused`, `LabelFailed`).
- Browser: inferred titles, descriptions, edge texts and port glosses in purple italic, a Labels toggle that is remembered in local storage, and a fit-to-window first view.
- The example `examples/label_graphs.py` (a canned labeller; no model).

Changed:

- `llm-kit graph render` labels by default; `--no-labels` writes today's version 1 page. The page sends the graph definitions and up to 40 lines of each prompt file to the model's provider (`docs/reference/llm-kit-graph.md`, "Render").
- `render_page` validates the catalog against the schema of its version (1 or 2) and raises `ValueError` for a catalog that fails; it refuses a version 2 catalog without `labels`.

Fixed:

- `dispatch.usage_budget`: the pinned-verdict cache is safe under threads. `pinned_evaluate` and `record_observed_halt` hold a module lock across each read-modify-write, and `_store_cache` writes a unique temp file and replaces it atomically, so concurrent calls in one process no longer corrupt the file or lose an update (an observed halt included). Separate processes can still lose updates to each other.

Quality bar for the pieces above:

1. Public API documented: pass. Each new public name has a docstring or a comment on its constant; `public-surface.json` lists the `labels`, `label_model` and `label_types` names and `user_paths.cache_home` and `neutral_cache_dir`, and `test_public_surface_lists_the_graph_names` and `test_public_surface_lists_the_cache_location_names_and_each_is_documented` check them.
2. Semver release with a changelog: pass; version 1.44.0 in `pyproject.toml` and this entry.
3. Tests for each public function: pass. `test_labels.py` calls `label_catalog`, `LabelCache` and `default_cache_dir`; `test_label_model.py` calls `model_labeller`; `test_render.py` calls the command's `run` with a fake labeller (default on, `--no-labels`, refusal, `--relabel`, flag errors); `test_neutral_user_state.py` calls `cache_home` and `neutral_cache_dir`.
4. No client names, prompts or data: pass. The tests use the `demo.*` fixture project and fake labellers; the label prompt's style example is generic.
5. Examples run without a client app: pass from the source tree (`test_the_example_runs_from_the_source_tree` runs `label_graphs.py`); the wheel check runs at release.
6. JSON Schema for each file format: pass. `graph-catalog.v2.schema.json` and `graph-labels.v1.schema.json`; the shared cases run in `test_render_page_is_the_reader_of_every_shared_catalog_case` and `test_formats.py`, and the label writer's output is validated in `test_every_node_edge_and_port_is_labelled_and_the_result_is_a_valid_v2_catalog`.
7. Gate before adoption: lines 1 to 6 and 8 pass; no client has adopted it.
8. Security properties are tested: pass. File text cannot close the evidence fence (`test_hostile_text_cannot_close_the_fence`); prompt files, op sources and graph files outside the project root are not read (`test_prompt_outside_the_root_is_not_read`, `test_namespace_outside_the_root_is_not_read`, `test_outside_graph_reads_no_prompt`); labelling imports no consumer code (`test_op_descriptions_import_nothing`); consent is read before any backend exists (`test_consent_refusal_dispatches_nothing`) and a fallback never reaches a refused entry (`test_fallback_cannot_reach_a_refused_entry`); the call is text-only (`test_label_calls_are_armed_text_only`); label text cannot close the page's script element (`test_render_page_label_text_cannot_close_its_script_element`); the browser never parses markup (`test_browser_script_never_parses_markup`); a render writes only the page and the cache, never the project tree (`test_labelled_render_writes_only_the_page_and_the_cache`); a damaged cache entry is never used (`test_a_damaged_cache_entry_fails_loudly`); the quota-cache lock and atomic write (`tests/llm-kit/test_usage_budget_concurrency.py`).

## 1.43.0

Front door: an idle swapper host keeps the listed model it has loaded. For a preference list (`"model": "a,b"`) whose names share one swapper host with no request in flight, the door asks the host's llama-swap `GET /running` (1 s bound) and prefers the listed model it reports `ready` or `starting`, so an idle host is not swapped away from a warm model. A busy host is still decided by its in-flight model; a host that does not answer in llama-swap's shape gets the first listed name, as before. No request is refused.

Quality bar for this change: no public name is added or changed, so lines 1, 5, 6 and 7 do not apply. 2: pass; version 1.43.0 in `pyproject.toml` and this entry. 3: pass; `tests/llm-kit/test_frontdoor_preference.py` covers the choice, and `test_idle_host_keeps_the_listed_model_it_has_loaded` and `test_list_request_on_an_idle_door_uses_the_model_the_swapper_has_loaded` fail without it. 4: pass. 8: no security property changes; `/running` is read-only and the door sends it no request data.

## 1.42.0

Graph pages: `llm-kit graph render` draws graph files as one self-contained HTML page.

Added:

- `llm-kit graph render [--project DIR] [GRAPH ...] [-o FILE] [--title TEXT]` (`llm_kit.graph.commands.render`). With no graph it renders every graph in the project config with a graph browser; with graph names or graph file paths it renders those (a path needs no project config).
- `llm_kit.graph.render.catalog`: `build_catalog`, `project_catalog` and `CATALOG_FORMAT`. A catalog holds the entry graphs, every graph file they run (each once) and the nodes that run each file.
- `llm_kit.graph.render.page`: `render_page` and `write_page`. The page embeds the catalog, the browser script and the layout library (elkjs 0.12.1, Eclipse Public License 2.0, unmodified, licence text beside it) and makes no network requests.
- The format `llm-kit.graph-catalog/v1`: `llm_kit.schema.formats.GRAPH_CATALOG_V1`, `graph-catalog.v1.schema.json`, the shared cases `tests/formats/graph-catalog/cases.json` and its section in `docs/reference/llm-kit-formats.md`.
- The example `examples/render_graphs.py`.

Quality bar for the pieces above:

1. Public API documented: pass. Each new public name has a docstring; `public-surface.json` lists `llm_kit.graph.render.catalog`, `llm_kit.graph.render.page` and `GRAPH_CATALOG_V1`, and `test_public_surface_lists_the_graph_names` and `test_public_surface_lists_the_format_names` check them.
2. Semver release with a changelog: pass. Version 1.42.0 in `pyproject.toml` and this entry.
3. Tests for each public function: pass. `tests/llm-kit/graph/test_render.py` calls `build_catalog`, `project_catalog`, `render_page`, `write_page` and the command's `run`.
4. No client names, prompts or data: pass. The tests use the `demo.*` fixture project and graphs written in the test.
5. Examples run without a client app: pass from the source tree (`test_the_example_runs_from_the_source_tree`); the wheel check runs at release.
6. JSON Schema for each file format: pass. Catalog writer tests validate against `graph-catalog.v1.schema.json`; the shared cases run in `test_the_shared_catalog_cases`.
7. Gate before adoption: no client has adopted it.
8. Security properties are tested: pass. Text from a graph file cannot close the page's script element (`test_render_page_text_from_a_graph_cannot_close_its_script_element`, shown to fail with the `<` and `>` escapes removed), and the page loads nothing from the network (`test_render_page_embeds_the_catalog_and_loads_nothing_from_the_network`). The browser script sets all catalog text as text, never as markup; no test runs the script in a browser.

## 1.41.0

A preference-list front-door entry is classified by what it lists. 1.40.0 looked for a routing group named like the whole list, found none, and classed every list entry `metered`, so a consent policy that refuses metered entries refused a list of local models.

Added:

- `preference_list_members(entry, entries)` in `llm_kit.registry.model_endpoints`: each listed name of a list entry, in order, with the deployment ids it reaches. `frontdoor_group_members` now uses it.

Changed:

- The cost class of a list entry (`llm_kit.registry.cost.classify`): `local` when every deployment of every listed name is unmetered and self-owned; `metered` when one is not, or a listed name reaches no deployment.

Quality bar:

1. Public API documented: pass, with the 1.33.0 exception. `preference_list_members` has a docstring; `registry.model_endpoints` is not in `covers` and is not listed whole, so its names (like `frontdoor_group_members`) stay unlisted.
2. Semver release with a changelog: pass. Version 1.41.0 (a new public function and a classification fix); this entry.
3. Tests for each public function: pass. `test_frontdoor_members_of_a_preference_list_follow_each_name` calls `preference_list_members`; `test_frontdoor_preference_list_classifies_by_every_listed_name` (`test_cost_class.py`) pins the classification.
4. No client names, prompts or data: pass.
5. Examples run without a client app: pass. No example changed.
6. JSON Schema for each file format: pass. No file format changed.
7. Gate before adoption: pass, with the line 1 exception.
8. Security properties are tested: pass. The cost class gates paid use; its list rule has the test above.

## 1.40.0

Model preference lists steer by request size, and their failover order is fixed. The door estimates a list request's tokens on the high side and skips a listed name whose deployments cannot hold it, so one list (`"fast-64k,big-240k"`) sends small requests to the first name and large ones to the second. The estimate never refuses: when it would leave nothing, the list routes unsteered. Fixes 1.39.0's failover order: the other listed models on a swapper host moved to the end of the walk, so when the chosen model failed, the request reached every later tier (a paid one included) before the same host's other local model. They now stand by right after the chosen model: a standby serves once the chosen model has failed for the request, and never because the chosen model is full, which would swap a busy host.

Added:

- Size steering for a list request (private `_estimated_tokens`, `_steer_by_size`; `_ESTIMATE_CHARS_PER_TOKEN` = 3). A single name routes as before.

Changed:

- `frontdoor_group_members` expands a plain group name in a list with no size filter, as the door reads it (1.39.0 applied the list entry's `context_window`, so a 240k list started its fall-through at a size-only tier).
- The private `_preference_tiers` also returns the standby map; the private `_active_tiers` drops a standby until its host's choice is excluded.

Quality bar:

1. Public API documented: pass. No public name changes; the README states the size and standby rules.
2. Semver release with a changelog: pass. Version 1.40.0 (new request behaviour for a list, plus a fix); this entry.
3. Tests for each public function: pass. `test_frontdoor_preference.py` pins size steering (small request, request too big for the first name, `max_tokens` counted, the estimate never refusing), the standby placement, `test_a_standby_serves_only_after_its_host_choice_is_excluded` the activation rule, and `test_failed_choice_falls_back_through_the_list` the failover through `create_app`.
4. No client names, prompts or data: pass.
5. Examples run without a client app: pass. No example changed.
6. JSON Schema for each file format: pass. No file format changed.
7. Gate before adoption: pass.
8. Security properties are tested: pass. No security property changed.

## 1.39.0

The front door accepts a model preference list. A request whose `model` is a comma-separated list of door names (`"fast,slow"`) may be served by any of them; on a swapper host (deployments sharing a `base_url`) the door keeps a busy host on the listed model it is already serving and sends an idle host the first listed one, so mixed callers stop forcing model swaps. A request with one name routes exactly as before. README "Front door: model preference lists" states the rule.

Added:

- `create_app`'s `/v1/chat/completions` reads a comma-separated `model` as a preference list. An unknown name is a 404 naming it, an empty item a 400. The access log's `group` and `size` are the serving deployment's.
- `frontdoor_group_members` expands a `frontdoor: true` entry whose `model` is a preference list into the members of each listed name, in list order: a name another front-door entry declares has that entry's members (at its size); any other name is a group at the list entry's `context_window`. A client's fall-through past a list entry therefore reaches the same deployments the door would.

Changed:

- The front door walks a precomputed list of tiers (private `_order_tiers`, `_preference_tiers`); a single name's tiers are its `routing.order` groups, as before. A runtime deployment records when it last became busy (`busy_since`).

Quality bar:

1. Public API documented: pass. No public name is added; `create_app`'s request contract is documented in the README, and `frontdoor_group_members`'s docstring states the list rule.
2. Semver release with a changelog: pass. Version 1.39.0 (a minor release: new request behaviour, no change for a single name); this entry.
3. Tests for each public function: pass. `test_frontdoor_preference.py` covers the rule through `_preference_tiers` (idle host, busy host, busy with the first choice, two in flight, another host busy) and through `create_app` (idle list request, failover through the list, unknown and empty items); `test_frontdoor_members_of_a_preference_list_follow_each_name` covers `frontdoor_group_members`; the existing front-door tests pass unchanged.
4. No client names, prompts or data: pass. Generic hosts and names.
5. Examples run without a client app: pass. No example changed.
6. JSON Schema for each file format: pass. No file format changed.
7. Gate before adoption: pass. Lines 1 to 6 and 8 pass.
8. Security properties are tested: pass. No security property changed; the guard tests pass unchanged.

## 1.38.0

Hardening follow-ups to the 1.37.0 security release. An agent session's tool grant now restricts the tools it names, no Claude child inherits the Claude Code session marker, the Windows batch-launcher guard covers more characters and one more spawn path, and the live suite proves each refusal it reports. Several of these change behaviour: a call or a job that worked before can now be refused or run with fewer tools. Read the first list before upgrading.

Changed behaviour (read before upgrading):

- An agent session's (`ClaudeAgentSession`) `allowed_tools` is now passed as `--tools <names>`, not `--allowedTools`. The session always runs with `--permission-mode bypassPermissions`, where an approval list restricts nothing, so in 1.37.0 a grant did not restrict the session at all. Now the session has only the named built-in tools. When the job sets no `mcp_config`, a grant also carries `--strict-mcp-config --mcp-config {"mcpServers":{}}`, so no settings-sourced MCP server adds a tool. An agent job that used tools outside its grant now runs without them.
- `allowed_tools: ""` leaves an agent session with no built-in tool (`--tools ""`). `None` and `ALL_TOOLS` (`"*"`) keep every tool, as before.
- An agent-session grant is refused before the spawn when it names a scoped rule (`Bash(git log *)`, `Read(./**)`: the bypass does not enforce a rule's scope), `default` in any case, an MCP tool name (`mcp__...`, also when the job sets `mcp_config`: `--tools` takes built-in names only), or `Agent`, `Task` or `Skill` in any case (a subagent or a skill may use tools outside the grant). A job that wants subagents or skills passes no grant or `ALL_TOOLS`.
- The agent record's ledger control is `tool-grant` (effect CONFINE), reported when the argv carries `--tools`. The `allowed-tools` control is no longer on the agent record or in an agent attempt's `execution_controls_applied`.
- On a Windows batch launcher (`claude.cmd`, `codex.cmd`, `.bat`), the refused argv characters are now `&`, `|`, `^`, `<`, `>`, `%` and `!`, plus carriage return and line feed (1.37.0: the first five and the line breaks, on the Claude paths only). An argv element that contains `%` or `!` is refused before a process starts, for both the Claude and the Codex CLI: cmd.exe expands `%VAR%`, and `!VAR!` when delayed expansion is on, which the registry can turn on for every `cmd.exe /c`. A Codex argv element with a line break is now refused too (the Claude paths already refused it). A system prompt with these characters still travels by file. `claude.exe`, `codex.exe` and other platforms are unchanged.
- The relay's resumed Claude turn (`ResumeRunner`) passes the same batch-launcher check: on a Windows `claude.cmd`, a `claude_argv` element with a refused character is refused before the spawn.
- A custom `ClaudeCliBackend` runner is now called with `env=` (the Claude child environment); a runner that takes neither `env` nor `**kwargs` fails. A custom `ClaudeCli` runner now always receives `env=` as a dict, never None.
- `CLAUDECODE` no longer reaches any Claude child: the completion backend, the agent session, the relay's resumed turn, every `ClaudeCli` call (the `--bg` launch, `agents`, `stop`, `rm`, `respawn`, `--version`, the preflight probes), `claude auth status` (`harness_auth.claude_auth`) and `claude --version` (`dispatch.reachability.check_harness`). A command the caller names (a job's contract command, a compare scorer, a supervised process, a graph `llm.subprocess` node) is not a Claude spawn of this package and keeps the environment it had; a caller whose command starts `claude` inside a Claude Code session removes `CLAUDECODE` itself. On Windows the name matches in any case. A `--bg` run's recorded overlay that names `CLAUDECODE` raises `ValueError` instead of putting it back.
- `validate_document` (Python) checks the sandbox extras of the `requests` profiles after every profile's structure, in sorted order of the profile names, the code point order `resolveRequest` uses (1.37.0: in the file's key order, interleaved). A file with more than one refused profile now reports the first by name, as `@katsoft/llm-kit-config` `resolveRequest` does; a file with a structural problem in one profile and a refused extra in an earlier one now reports the structural problem.

Added:

- `tests/llm-kit/live/test_claude_grant_live.py`, the gated live suite (`LLM_KIT_LIVE_CLAUDE=1`, marker `live_claude`). It runs the real `claude` through `ClaudeCliBackend` with the library-built argv (output format swapped to stream-json so it can read the CLI's events) and asserts what a completion grant confines: the init event's tool list for a tool the grant leaves out, and for a tool it includes, that the model called it toward the outside path and that the CLI refused the call. A run in which the model makes no such call is an expected failure marked INCONCLUSIVE, never a pass. `docs/reference/package-release.md` requires it before a release that changes a Claude spawn path.
- Two shared cases in `tests/formats/project-models/tracked-extras.json` (36 in all): two refused profiles in non-sorted file order, and two refused rows.

Changed:

- `llm_kit.adapters.claude_env._claude_child_env` (a private name) is the one definition of a Claude child's environment. `llm_kit.adapters._cmd_shell` (private) is the one definition of the batch-launcher character set and check; its docstring records the decision for each cmd.exe special character, from an echo launcher with npm's cmd-shim structure: `"`, `(`, `)`, `,`, `;`, `=` and a trailing backslash arrive unchanged and stay allowed.
- The capability notes and docstrings of the agent session say plainly what a grant does not confine: the session still loads every settings source (hooks, enabled plugins) and the plugins' skills and MCP servers. No behaviour change there.
- The README's "Claude tool modes" states what the live suite measured and the agent-session grant.

Live suite: `LLM_KIT_LIVE_CLAUDE=1 uv run --extra dev pytest tests/llm-kit/live` on Claude Code 2.1.328 (haiku, Windows 11), 9 passed, 0 expected-failure (INCONCLUSIVE) and 0 failed: every negative case saw a refused attempt (no-grant child had no tools; Read refused for an absolute outside path, a `../` path and a link out; Grep and Glob refused on a sibling directory; no write or shell tool exposed).

Rests on documentation only, not on a test: that `--tools` restricts an agent session under `--permission-mode bypassPermissions`. This rests on the Claude Code CLI reference, and no test runs it: no test starts the CLI with that argv (the live suite runs the completion path only, under `dontAsk`), so the agent-session grant, its refusals of scoped rules and of `Agent`, `Task` and `Skill`, and the statement that settings sources and plugin MCP servers still load are not measured.

Quality bar for the pieces above:

1. Public API documented: pass, with the 1.37.0 exception unchanged. No public name is added, so `public-surface.json` lists no new entry; its purpose now says that private modules and names (`llm_kit.adapters.claude_env._claude_child_env`, `llm_kit.adapters._cmd_shell`) are never listed, and `test_public_surface_lists_no_private_module_or_name` (`test_formats.py`) checks it. The docstrings of the changed public names state the new behaviour: `ClaudeAgentSession` (module docstring), `compose_worker_environment`, `ClaudeCli` (through `_invoke`) and `claude_auth`. `claude_auth`, `check_harness` and `ResumeRunner` are in modules the file does not list, as before.
2. Semver release with a changelog: pass. Version 1.38.0 in `pyproject.toml` (a minor release: security hardening that changes behaviour, listed first; no public name is removed); this entry.
3. Tests for each public function: pass. `test_claude_spawn_env.py` calls `ClaudeCliBackend.complete`, `ClaudeAgentSession.run`, `ResumeRunner._run_claude`, `dispatch_wave`, each `ClaudeCli` call, `claude_auth`, `check_harness` and `compose_worker_environment`; `test_capability_invariants.py` calls `ClaudeAgentSession.build_argv` and `applied_controls`; `test_codex_tracked_extras.py` runs `validate_document` over the shared cases; `test_cmd_shell.py` and `test_claude_batch_shim.py` call `check_batch_shim_argv`, `batch_shim_spawn_argv` and the Codex builders. `uv run --extra dev pytest` passes (5196 passed, 480 skipped, 0 failed in 736 s on Windows 11; 867 passed, 15 skipped in the nine POSIX-relevant test files under WSL Ubuntu).
4. No client names, prompts or data: pass. Generic paths, names and prompts only.
5. Examples run without a client app: pass. No example changed; `tests/packaging/test_examples.py` runs each example from the built wheel (`WHEEL_CLOSURE_SOURCE=local uv run --extra dev pytest tests/packaging`: 57 passed, 1 skipped).
6. JSON Schema for each file format: pass. No file format changes; the two new shared cases are read by both readers' existing tests.
7. Gate before adoption: pass. Lines 1 to 6 pass for the pieces above; line 8 passes except for the one untested claim it names; no new piece is offered for adoption.
8. Security properties are tested: pass for every claim below; one claim has no test and is not claimed as tested: that `--tools` restricts an agent session under `bypassPermissions` (CLI reference only, stated above; no test runs it). Each other claim of this release and its test:
   - An agent grant is `--tools` and reported as `tool-grant`, with no ALLOW control beside the bypass: `test_no_record_lists_an_allow_control_beside_an_unconditional_bypass`, `test_the_agent_record_advertises_the_grant_as_confining` (`test_capability_invariants.py`) and `test_a_grant_runs_the_session_with_only_the_granted_tools_and_reports_the_tool_grant` (`test_claude_session.py`, POSIX).
   - The refused agent grants: `test_an_agent_grant_the_completion_path_would_refuse_is_refused_before_the_spawn` (scoped rules, `default`, MCP names), `test_an_agent_grant_refuses_an_mcp_tool_name_also_when_the_job_sets_mcp_config`, `test_an_agent_grant_refuses_the_tools_that_reach_outside_it` (`Agent`, `Task`, `Skill`).
   - What a completion grant confines on the real CLI: the nine cases of `tests/llm-kit/live/test_claude_grant_live.py`.
   - No Claude child gets `CLAUDECODE`: `test_each_path_spawns_with_an_env_from_the_one_definition` and `test_claudecode_in_the_parent_reaches_no_child` over 12 paths, `test_every_process_spawn_in_the_package_is_a_claude_site_or_a_named_exception` (whole-package scan), `test_every_module_that_resolves_the_claude_executable_is_covered_by_a_path`, `test_names_compare_without_case_where_the_platform_ignores_case`, `test_an_extra_may_not_put_back_a_removed_variable` and `test_a_bg_worker_overlay_that_names_the_marker_raises` (`test_claude_spawn_env.py`).
   - The batch-launcher character set, for both CLIs: the parametrized tests of `test_cmd_shell.py` over `REFUSED_CHARACTERS`, and its Windows echo-launcher tests, which observe `%` and `^` change, `!VAR!` expand under delayed expansion with no `/v:off` on the launch, and each allowed character arrive unchanged; `test_a_system_prompt_with_any_cmd_special_character_travels_by_file` and the relay's `test_relay_resume_on_a_shim_refuses_a_refused_character_before_any_spawn` (`test_claude_batch_shim.py`).
   - Both readers report the same first refused extra: the `first-problem-*` shared cases, run by `test_codex_tracked_extras.py` and `test/tracked-extras.test.mjs`.
   Each policy has one definition: the child environment (`_claude_child_env`), the refused-character set (`_cmd_shell.REFUSED_CHARACTERS`), the agent grant (`_claude_agent_tool_args`) and the tracked-extras rule (the shared cases file).

## 1.37.0

Security fixes. A tracked project file, a project-tree config file, a front door that a web page can reach and a Windows batch launcher each let text that the machine's owner did not write reach a key, a sandbox, a tool set or a command line. Several of these fixes change behaviour: a call or a file that worked before can now be refused, ignored or run with fewer tools. Read the first list before upgrading.

Changed behaviour (read before upgrading):

- A project model file's connection that names a key variable is refused at call time until the machine owner approves it. A tracked `.llm-kit/models.yaml` can declare `endpoints.<name>: {base_url, key_env}` for an endpoint the machine does not know; before, that file alone made the library send the value of any environment variable as a bearer token to any host it named. Now `endpoint_connection` returns such a connection only when the `base_url` names a plain host over https (or plain http to a literal loopback address, `127.0.0.0/8` or `::1`), no endpoint of the machine (machine config layers, shipped defaults and the endpoint registry; never a file in the project tree) sends that key variable to another host, and the user-level consent file holds an approval of exactly that endpoint name, host and key variable. Otherwise it raises `ProjectModelsError` with code `unapproved`, and a protocol 2 call (so `llm-kit runs compare` too) refuses with `unapproved: ...` before it builds a backend or reads a key. The one-time step for each connection, which the refusal message prints with the values filled in: `llm-kit consent connection on --endpoint NAME --host HOST --key-env VAR`. Plain http to a non-loopback host, a `base_url` that names no plain host, and a key variable that a machine endpoint already sends to another host cannot be approved. A keyless connection (`key_env: null`) and an endpoint the machine already knows need no approval. An approval is not read from a file in the project tree. On Windows, key variables compare as the environment reads them (case-insensitive).
- A tracked project file that sets `add_dirs`, `scratch_dir`, `output_schema`, any extras key that starts with `__llm_kit_`, or a `network` value other than `false` in a row's `request_defaults.extras` or in a `requests` profile's `extras` no longer binds: binding refuses it with `invalid` and names the key. `network: false` stays allowed. Portable validation (a read with no machine endpoints) still accepts these keys, and the calling code (`BackendOptions.extras`) and a call layer still set them.
- A model-config layer inside the project tree can no longer set an endpoint's `base_url`, `key_env`, `key_file`, `billing`, `frontdoor` or `endpoint`, for a new endpoint or an existing one. `load_model_config` drops those keys before the merge and writes one note to stderr for each file, endpoint and key; it does not raise. Declare them in the user-level or fleet config. Every other project-layer key is unchanged.
- A Claude completion (`ClaudeCliBackend`) with no `allowed_tools` is now tool-less: `--tools ""`, no MCP servers, no skills, no settings (so none of their hooks or environment) and no CLAUDE.md, permission mode `dontAsk`. Before, it ran every tool under `bypassPermissions` with settings loaded. A machine whose Claude sign-in or proxy lives in a settings file could fail; it worked on the machine tested (Claude Code 2.1.327). A caller that relied on the old default must pass `ALL_TOOLS` (`"*"`).
- A completion job with `allowed_tools: ""` is now tool-less, and a job that names a grant is restricted to it (`--tools` with `dontAsk`, no MCP servers, skills or settings). A Claude completion job with no `allowed_tools` is unchanged: it passes `ALL_TOOLS`, so its argv is the one it had.
- Agent-loop review lanes get only Read, Grep and Glob. None of the three is pre-approved, so a read stays in the working directory (the lane's project root, else the process directory).
- A front door reached through a reverse proxy or a forwarded port answers 421 when its Host header is not a name the bind owns. A loopback bind accepts loopback names on its own port; add other names with `--allowed-hosts` (or `FRONTDOOR_ALLOWED_HOSTS`). A POST under `/v1/` whose Content-Type is not `application/json` answers 415 on every app, including one built with `create_app` and no bind.
- On a Windows batch launcher (`claude.cmd` or `.bat`), any argv element that contains `&`, `|`, `^`, `<`, `>` or a line break is refused before a process starts, in the completion backend, the agent session and the `--bg` driver. An `mcp_config` value that contains one is refused too. A `--bg` launch whose prompt has a line break or one of those characters (a multi-line prompt) is refused, and its system prompt is never moved to a file. `claude.exe` and other platforms are unchanged.

Added:

- Connection approvals in the user-level consent file: `registry.consent.ConnectionApproval(endpoint, host, key_env)`, `approve_connection` and `revoke_connection` (idempotent; they keep the cost-class policy and the other approvals), `connection_command` (the exact `llm-kit consent connection` command), `connection_host(base_url)` (the host an approval records, or None), `env_name_key` and `ENV_NAMES_IGNORE_CASE`, `ConsentConfig.connections` and `save_config(connections=)`. `llm-kit consent show` lists each approval (`connections` in its JSON), and `llm-kit consent connection on|off --endpoint NAME --host HOST --key-env VAR` changes one and prints what an approval allows.
- `llm_kit.registry.project_models.CODE_UNAPPROVED` (`"unapproved"`), the `ProjectModelsError` code.
- Format `llm-kit.consent/v2` for the consent file (`llm_kit.schema.formats.CONSENT_V2`, schema `consent.v2.schema.json`, 25 shared cases in `tests/formats/consent/cases.json`). The file's integer `schema` stays 2. A writer stores `connections` only when an approval exists, so a file without one still reads in an earlier release; an earlier release refuses a file that holds one (unknown key).
- `llm_kit.completion.types.ALL_TOOLS` (`"*"`), the `allowed_tools` value for the agent-worker mode: every built-in tool with permission checks bypassed (`--permission-mode bypassPermissions --allowedTools ""`; the deny list still applies). It must be the whole value, and a text-only backend refuses it.
- Execution control `tool-grant` in the Claude capability record (a named grant: `--tools`, the isolation and `dontAsk`). `permission-bypass` is now keyed to `allowed_tools="*"`, so a call that is not in the agent-worker mode no longer reports it in `execution_controls_applied`; `allowed-tools` is reported for a named grant when `--allowedTools` is emitted, and for `ALL_TOOLS`.
- `llm_kit.adapters.claude_command.is_batch_shim`, `check_batch_shim_argv` and `batch_shim_spawn_argv`: the one function the three Claude spawn paths pass their argv through. With a batch launcher it sends each system prompt as a temp file (`--system-prompt-file`, `--append-system-prompt-file`) and refuses any other element that cmd.exe would re-parse; with a real executable, or off Windows, it changes nothing.
- Front door: `create_app(..., bind_host=, port=, allowed_hosts=, token=)`, the `--allowed-hosts` flag (`FRONTDOOR_ALLOWED_HOSTS`) and the optional `FRONTDOOR_TOKEN`, which makes every route require `Authorization: Bearer <token>` (401 otherwise, constant-time comparison; an empty value is refused). A non-loopback bind accepts any Host unless a list is set, and `main` warns once on stderr when it has neither a list nor a token. The checks run in the order Host, token, content type.
- `registry.models.CONNECTION_KEYS`, `COST_CLASS_KEYS` and `MACHINE_ONLY_ENDPOINT_KEYS`: the endpoint keys that a project-tree layer may not set.

Changed:

- Binding checks a tracked project file's Codex extras. `build_codex_exec_argv` and `CodexCliBackend` still take `add_dirs`, `scratch_dir`, `network` and `output_schema` from their caller; their docstrings now say that the tracked file may not supply them.
- `ClaudeCliBackend` with `text_only` set refuses any non-empty `allowed_tools` (`ALL_TOOLS` included) before dispatch, as before. It now also raises `TypeError` for a grant that is not a string, and `ValueError` for `default`, an MCP tool name, a name that is not a built-in tool, or `*` beside other names, before any process starts.
- The capability record that `llm-kit models endpoints` prints (golden `tests/llm-kit/goldens/cli/models_endpoints.json`) describes the new tool modes.

Quality bar for the pieces above:

1. Public API documented: pass, with one stated exception. Every new name has a docstring or a `#:` comment. `CONSENT_V2` and `CODE_UNAPPROVED` are new entries of `public-surface.json`, in modules it covers whole. The other new or changed public names are listed one by one in `public-surface.json` (22 entries): `registry.consent` (`ConnectionApproval`, `ConsentConfig`, `ConsentConfigError`, `ENV_NAMES_IGNORE_CASE`, `approve_connection`, `connection_command`, `connection_host`, `env_name_key`, `load_config`, `revoke_connection`, `save_config`), `adapters.claude_command` (`batch_shim_spawn_argv`, `check_batch_shim_argv`, `is_batch_shim`), `completion.types` (`ALL_TOOLS`, `BackendOptions`), `adapters.backends.ClaudeCliBackend`, `registry.models` (`CONNECTION_KEYS`, `COST_CLASS_KEYS`, `MACHINE_ONLY_ENDPOINT_KEYS`, `load_model_config`) and `frontdoor.server.create_app`. `test_public_surface_lists_the_1_37_names_and_each_is_documented` (`test_formats.py`) checks that each is listed, resolves in the code and has a docstring (a constant: a comment before it or a docstring after it). The exception is the practice of 1.33.0: those modules are not in `covers` and are not listed whole, so their older names stay unlisted and no test compares their names with the file. Covering them whole would need library changes (`registry.consent`, `adapters.claude_command` and `registry.models` have no `__all__`; `claude_command.CLAUDE_EXECUTABLE` has no comment; `frontdoor.server.main` has no docstring) and tests for older names. The CLI message constant `cli.consent.APPROVAL_NOTICE` (it has a `#:` comment) is not listed either. `frontdoor._guard` is a private module.
2. Semver release with a changelog: pass. Version 1.37.0 in `pyproject.toml` (a minor release: new names, a new format and security fixes that change behaviour, listed first); this entry.
3. Tests for each public function: pass. `test_consent.py` (`ConnectionApproval`, `approve_connection`, `revoke_connection`, `connection_command`, `connection_host`, `env_name_key`, `ENV_NAMES_IGNORE_CASE`, `save_config` and `load_config` with approvals); `test_cli_consent.py` (`llm-kit consent connection on|off` and `show`); `test_project_connection_approval.py` (`endpoint_connection`: each refusal rule, an approval of another endpoint, host or key, the lower-case host, the keyless connection, Windows key case, an approval in the project tree, an unreadable consent file) and `test_invoke_protocol.py` (an unapproved connection builds no backend and sends nothing; an approved one is called); `test_config_layer_connections.py` (`load_model_config` drops each connection and cost-class key from a project layer and notes it; a user layer still sets them); `test_codex_tracked_extras.py` (each refused extra in a row and a profile, `network: false`, portable validation, the calling code); `test_claude_tool_modes.py`, `test_claude_text_only_settings.py` and `test_targeted_deny_floor.py` (`ALL_TOOLS`, no grant, a named grant, a bare Read, each refused grant, the deny list, the capability record, review lanes, jobs); `test_claude_batch_shim.py` (`is_batch_shim`, `check_batch_shim_argv`, `batch_shim_spawn_argv` and the three spawn paths); `test_frontdoor_guard.py` (`is_loopback_bind`, `split_host`, and the Host, token and content type checks through `create_app` and `main`, which also run `check_options`, `host_permitted`, `error_body` and `GuardMiddleware` of the private `_guard` module). The three `registry.models` key tuples are constants with no test of their own; the `load_model_config` tests exercise them. Each commit states the tests that failed before its change.
4. No client names, prompts or data: pass. Generic hosts, endpoint and variable names (`api.vendor.example`, `VENDOR_API_KEY`).
5. Examples run without a client app: pass. No example changed; `tests/packaging/test_examples.py` runs each example from the built wheel.
6. JSON Schema for each file format: pass. The consent file, which had no schema, has `consent.v2.schema.json`. The reader tests (`test_consent_case` in `test_formats.py`, over the 25 shared cases) validate each readable case against it, and the writer tests (`test_an_approval_is_written_read_back_and_conforms_to_the_schema` and `test_every_shape_the_writer_stores_conforms_to_the_schema` in `test_consent.py`) validate the written file against it. The project model file's format and schema are unchanged: the new refusals happen at binding.
7. Gate before adoption: pass. Lines 1 to 6 pass for the pieces above, with the line 1 exception stated: a client may adopt the new format (`CONSENT_V2`, `consent.v2.schema.json`), `CODE_UNAPPROVED` and the 22 listed names from this version. The names of the modules outside `covers` that are not listed stay as before.

## 1.36.0

An agent session can be given exactly the MCP servers it may load. A headless Claude worker started by a client otherwise loaded every MCP server its user and project settings named, and a client had no way to give it one server of its own.

Added:

- Job option `mcp_config` (`llm_kit.completion.session_types.OPTION_MCP_CONFIG`), agent sessions only: a mapping `{"mcpServers": {<name>: {"command": <str>, "args": [<str>, ...], "env": {<str>: <str>}}}}` (`args` and `env` optional). When set, the agent argv carries `--strict-mcp-config --mcp-config <compact JSON>` after the other option flags and before the session id, so the session loads exactly those servers and none from any settings source. When absent (or `null`), no MCP flag is emitted and the argv is unchanged. It is job-level only: a `model_options` entry refuses it.
- `llm_kit.completion.session_types.check_mcp_config(value)`: validates that shape at the boundary and returns a deep plain copy. It refuses, with `ValueError`, a value that is not a mapping, a top-level key other than `mcpServers`, a blank or non-string server name, a server without a nonempty string `command`, a server key other than `command`, `args` and `env`, `args` that are not a list of strings, and `env` that is not a mapping of nonempty string names to string values. An empty `mcpServers` is accepted: the session loads no MCP server.
- `SessionOptions.mcp_config` and `SessionRequest.mcp_config` (default `None`) carry the validated copy; `jobs run` passes it from the job to the session.
- Execution control `mcp-servers` in `CLAUDE_AGENT_CAPABILITIES` (`emits` `--strict-mcp-config --mcp-config`, effect `confine`, source `request`, parameter `session.mcp_config`). `ClaudeAgentSession.applied_controls` reports it only when the request sets `mcp_config`, so the attempt's `execution_controls_applied` records it. The server names and commands are in the job mapping the ledger stores.

Changed:

- A completion job (`session` absent or `completion`) with `mcp_config` is refused when the job is built ("mcp_config requires session: agent"), as a bound or `resume_session` already is. The completion record does not advertise `mcp-servers`.
- `SESSION_OPTION_KEYS` has eight keys.

Quality bar for the pieces above:

1. Public API documented: pass. `OPTION_MCP_CONFIG` and `check_mcp_config` have a comment or docstring and are in `__all__` and `public-surface.json`; `test_jobs_agent_session.py` checks the list. The `SessionOptions` and `SessionRequest` docstrings name the new field.
2. Semver release with a changelog: pass. Version 1.33.0 in `pyproject.toml`; this entry.
3. Tests for each public function: pass. `test_session_types.py` (accepted shapes, every refused shape, the copy, the completion refusal, `SessionRequest` validation), `test_claude_session.py` (`test_agent_argv_strict_mcp_config`: the full argv and the applied controls through the fake CLI; `test_mcp_config_absent_emits_nothing`), `test_jobs_agent_session.py` (an agent job's argv and attempt controls end to end, no flags without it, `test_completion_refuses_mcp_config`, bad shapes and the `model_options` refusal at the job, the job's copy, the agent record). Removing the emission, emitting it always, dropping the applied control, the completion refusal, the top-level and unknown-key checks, the job's copy or the option key each turns its test red.
4. No client names, prompts or data: pass.
5. Examples run without a client app: pass. No example changed.
6. JSON Schema for each file format: pass. No file format changed: job options have no schema, and the session files are unchanged.
7. Gate before adoption: pass. Lines 1 to 6 pass for the pieces above, so a client may adopt them from this version on.

## 1.35.0

Added, for `@katsoft/llm-kit-send` 0.2.0 (fallback chains) and 0.3.0 (the reply cache):

- `llm_kit.registry.fallback_chains`: `read_fallback_chains`, `check_fallback_chains`, `map_input` and `FallbackChainError` (format `llm-kit.fallback-chain/v1`, the same rules as the TypeScript `readFallbackChains` and `mapInput`). It reads and checks a file and maps an input: it sends nothing.
- Schemas `fallback-chain.v1.schema.json` and `call-record.v1.schema.json` (`llm_kit.schema.formats.FALLBACK_CHAIN_V1`, `CALL_RECORD_V1`). Shared cases `tests/formats/fallback-chain/cases.json`, `tests/formats/call-record/cases.json`.
- `llm_kit.registry.reply_cache`: `request_key`, `step_key` and `FormPart` (format `llm-kit.reply-key/v1`, the same keys as the TypeScript `requestKey` and `stepKey`), `read_entry` and `ReplyEntryError` (format `llm-kit.reply-entry/v1`), `REPLY_KEY_FORMAT`, `REPLY_ENTRY_FORMAT`. It reads the formats only: no Python cache, no send.
- Schemas `reply-entry.v1.schema.json` and `call-record.v2.schema.json` (`llm_kit.schema.formats.REPLY_ENTRY_V1`, `CALL_RECORD_V2`); Shared cases `tests/formats/reply-key/cases.json`, `tests/formats/reply-entry/cases.json`, `tests/formats/call-record/cases.v2.json`.

Quality bar for the pieces above:

1. Public API documented: pass. Each name has a docstring and is in `__all__` and `public-surface.json`.
2. Semver release with a changelog: pass. Version 1.35.0 in `pyproject.toml` (a minor release: new modules, names and formats; nothing changed or removed); this entry.
3. Tests for each public function: pass. `tests/llm-kit/test_fallback_chains.py` runs every shared fallback chain case through `read_fallback_chains`, `check_fallback_chains` and `map_input` and validates them and the v1 call-record cases against the schemas. `tests/llm-kit/test_reply_cache.py` runs every shared key and entry case (the files the TypeScript tests run) and the v2 call-record cases against the schemas.
4. No client names, prompts or data: pass. Generic hosts and labels.
5. Examples run without a client app: pass. No example changed.
6. JSON Schema for each file format: pass. Each new format has a schema; the shared cases validate against them. The reply key is a key, not a file: shared cases, no schema.
7. Gate before adoption: pass. Lines 1 to 6 pass, so a client may adopt the pieces above from this version on.

## 1.34.0

Added:

- Row `wire_model` in the project model file: the model id the row's endpoint is sent, when it differs from `model` (a vendor's own id on its direct API, beside the aggregator-style name a consumer routes on). Omitted, the wire model is `model`, as before. Protocol 2 (`llm_kit.dispatch.invoke`) sends it and reports it as `resolved.requested_model`; binding reads the effort menu for it; `llm-kit runs compare` plans, prices (`--pricing` key) and records it (`resolved.model` of each run record, so it is in the reuse key); `llm-kit models catalog` shows it; the content pipeline's output cap lookup matches a row by it. The format stays `llm-kit.project-models/v1` (an optional key that an older reader refuses as unknown). New `llm_kit.registry.project_models.wire_model_of(row)`. 4 new shared cases in `tests/formats/project-models/cases.json`.
- The resolved request (`request_for`, `resolve_request`, `REQUEST_KEYS`) has the key `wire_model`, always present (`model` when the row names none). A caller that compares a whole resolved request sees the new key. 1 new shared case in `tests/formats/project-models/requests.json`; every other case states the new key.
- A row may declare the explicit effort `none` (reasoning off) as the first item of its `efforts` on a style that sends the effort as written (`top-level`, `chat_template_kwargs`) when the library measured no menu for its wire model. Those styles' menu is `low`, `medium`, `high` because not every server takes `none`; the row states that its provider does, and `none` is sent as written. Nothing else changes: no other effort is added, no value is remapped, a row that does not declare `none` still refuses it for a selection or a call, and a measured or harness menu is never widened. `llm-kit models catalog` reports such a row with `effort_source` `library-endpoint-style+project-none`. Contract: `docs/reference/llm-kit-formats.md`, "Portable validation and binding"; 1 new shared case.

Changed:

- `test_model_profiles.py`: an unmeasured openrouter.ai model on the `top-level` style may now declare `none` first; the test now pins that it still cannot declare an effort outside the style menu (`max`).

Quality bar for the pieces above:

1. Public API documented: pass. `wire_model_of` has a docstring and is in `__all__` and `public-surface.json`; the module docstrings of `project_models`, `request_settings` and `registry.catalog` state the field and the rule.
2. Semver release with a changelog: pass. Version 1.34.0 in `pyproject.toml` (a minor release: new optional key, new name, new resolved-request key); this entry.
3. Tests for each public function: pass. `test_project_models.py`: the declared `none` binds on both styles and is refused when undeclared, out of order, repeated, beside an effort outside the menu, on a measured menu; `wire_model` round-trips in canonical place and binds the wire model's menu. `test_invoke_protocol.py`: a connected row sends its wire model and `reasoning_effort: none`. `test_runs_compare.py`: the dry run, the price, the sent body and the record use the wire model. `test_model_catalog.py`, `test_pipeline_cap.py`, `test_request_settings.py` (protocol 2 sends each case's `wire_model`). Each fails before the change.
4. No client names, prompts or data: pass. Generic vendor names and ids.
5. Examples run without a client app: pass. No example changed.
6. JSON Schema for each file format: pass. `project-models.v1.schema.json` states `wire_model`; the shared cases validate their data against it.
7. Gate before adoption: pass. Lines 1 to 6 pass, so a client may adopt `wire_model` and the declared `none` from the release that carries this entry.

## 1.33.0

Added:

- A project model file can connect an endpoint the machine does not know: `endpoints.<name>.base_url` and `key_env` (the name of the environment variable that holds the key, or null for a keyless endpoint; never a key). The format stays `llm-kit.project-models/v1` (optional keys that an older reader refuses as unknown). Precedence: a machine whose model config or endpoint registry knows the name uses its own connection whole; otherwise the file's connection binds the rows, which are then not `unbound`; the file's `effort_style` wins either way. A protocol 2 call on such a row (so `llm-kit runs compare` too) sends the row's model as written, takes the key from the named variable and the `.env` layers, and records a native `usage.cost` as an estimate (the file declares no billing). Contract: `docs/reference/llm-kit-formats.md`, "Connections"; 10 new shared cases.
- `llm_kit.registry.project_models.endpoint_connection(document, name)` and `PROJECT_ENDPOINT` (the `EndpointInfo.kind` of such an endpoint); `llm_kit.registry.models.connection_endpoint(name, base_url=, key_env=, effort_style=)`; keyword `connection=` on `llm_kit.dispatch.factory.create_backend`, field `connection` on `OpenAICompatBackend`, keyword `resolved=` on `llm_kit.adapters.client.make_openai_client` and `llm_kit.registry.api_key.get_api_key`.

Quality bar for the pieces above:

1. Public API documented: pass. Each new name and keyword has a docstring; `endpoint_connection` and `PROJECT_ENDPOINT` are in `__all__` and `public-surface.json`.
2. Semver release with a changelog: pass. Version 1.33.0 in `pyproject.toml` (a minor release: new optional keys and names); this entry.
3. Tests for each public function: pass. `test_invoke_protocol.py`: a connected row is called on the file's connection, with the model as written and the file's effort style; the machine registry wins over the file; a client for a connection uses its base URL and the key its variable holds (and the keyless key); `endpoint_connection` is called directly. `test_runs_compare.py`: a compare calls a connected row. Each fails before the change.
4. No client names, prompts or data: pass. Generic endpoint names and hosts.
5. Examples run without a client app: pass. No example changed.
6. JSON Schema for each file format: pass. `project-models.v1.schema.json` states both endpoint shapes; the shared cases validate their data against it.
7. Gate before adoption: pass. Lines 1 to 6 pass for the pieces above, so a client may adopt them from this version on.

Changed:

- The shipped OpenRouter endpoints (`openrouter`, `or-qwen`, `or-gpt-mini`, `or-gemini-lite` in `DEFAULT_MODEL_CONFIG`) declare `billing: {mode: provider-reported}`. OpenRouter's `usage.cost` is the amount it charged, so a call on them reports it as the authoritative cost (`cost.usd`, `cost.source` `provider`) instead of an estimate (`estimated_source` `openrouter.usage.cost`). `llm-kit runs compare` records it with `source: reported`.
- Behavior change for spend ledgers on these endpoints: a call now settles on OpenRouter's reported cost. Before, a graph `llm.model` call had no `cost.usd`, so it settled as `unknown` at its reservation and never stopped a run. Now a call that costs more than its `services.spend.models` estimate is `overbilled`, and a row estimated at 0 that costs more is `unreserved`; both halt the ledger and stop the run. Set each OpenRouter row's estimate at or above its worst real cost. The content pipeline already reserves the worst case from its pricing and `max_tokens`, so a correct price table keeps reported costs inside the reservation. On 2026-11-16 no client graph config named an OpenRouter row (the Afterplay graphs estimate only harness rows, at 0). An endpoint that does not declare the billing mode keeps a native `usage.cost` as an estimate, as before; a user config layer that points `openrouter` at another base URL should drop the declaration.

Fixed:

- A process started through the console script `llm-kit` no longer holds the launcher open for its lifetime. On Windows the launcher `llm-kit.exe` is a zip archive that the interpreter puts at `sys.path[0]`; the first `importlib.metadata` scan (`library_version()` in `llm-kit relay serve`, the runtime identity check, any distribution lookup) caches a zip path object that keeps the archive open, so Windows refused to delete or rename `llm-kit.exe` (os error 32) and `uv sync` could not upgrade the environment while the relay ran. `llm_kit.cli.main()` called without `argv` (the console path) now drops a file at `sys.path[0]` before its first scan; a directory there (`python -m llm_kit.cli`) and a call with an explicit `argv` keep `sys.path` as it was. Bar: line 1 pass (the helper is private; `main` states the behavior in its docstring), line 3 pass (`test_cli_launcher_archive.py`: the first case fails before the change, with the archive open after the scan, and the other two keep the scope), lines 4 to 6 pass (no client name, no example change, no file format), line 2 pass (version 1.33.0; a patch-level change in a release that carries the minor-level entries above).
- The project model reader (`parse_yaml_document`, so every read of the tracked file and the personal layer) raises `ProjectModelsError` (`invalid`, `where` `""`) for every bad YAML value. Before, text that PyYAML resolves or an explicit tag names but cannot build escaped as `ValueError`, `KeyError`, `AttributeError` or `IndexError`: `2026-02-30`, `2026-01-01 25:00:00`, a timestamp offset of a day or more, `0x_`, `!!bool foo`, `!!int abc`, `!!int ''`, `!!float abc`, `!!timestamp foo`. A decimal integer of more than 4300 digits is refused on every interpreter. A value that nests more than 100 levels of lists and mappings (aliases count as copies) is refused, and a far deeper file no longer escapes as `RecursionError`. Contract: `docs/reference/llm-kit-formats.md`, "Bytes and YAML"; 16 new shared cases in `tests/formats/project-models/cases.json`, which the TypeScript reader runs too.

## 1.32.0

Deletion of a unit branch. A unit whose worktree is removed kept its branch with no supported way to delete it; a client deleting it by hand had no guard against deleting work that was never merged or that moved after the decision.

Added:

- `llm_kit.jobs.units.delete_unit_branch(registry, repository, unit, *, expected_tip, reason, target_ref=None)`, with `reason` in `BRANCH_DELETION_REASONS` (`"merged"`, `"discarded"`). It takes `repository_lock` itself (not reentrant: a caller must not hold it). It refuses, with the new `UnitBranchDeletionRefused` (a `UnitError` with `reason`), a unit that is not `removed`, a branch checked out in any worktree, a branch whose tip is not `expected_tip`, and for `"merged"` a tip that is not an ancestor of `target_ref` (`git merge-base --is-ancestor`; a squash or cherry-pick is not proof). `target_ref` is required for `"merged"` (a ref already fetched, or a commit id; nothing is fetched) and refused for `"discarded"`. The deletion is `git update-ref -d refs/heads/<branch> <expected_tip>`, so a branch that moves at the last moment is kept. A repeat call whose branch is already absent and whose row records the same reason and tip returns that record unchanged.
- `UnitRecord.branch_deleted_reason`, `branch_deleted_tip_sha`, `branch_deleted_target_sha` (`"merged"` only) and `branch_deleted_at`: the deletion evidence on the unit row, also in `to_mapping()`.

Changed:

- The registry schema is 2 (`REGISTRY_SCHEMA`): four nullable columns for the deletion evidence. Opening a version 1 registry migrates it in place and keeps its rows. An llm-kit before 1.32.0 then refuses that registry ("newer than this llm-kit reads"), so every process that shares a worktree root must run 1.32.0 or later.
- `unit_record.json` gains the four keys as optional properties, so a record written before 1.32.0 still conforms; the record `schema` stays 1.

Quality bar for the pieces above:

1. Public API documented: pass. `delete_unit_branch`, `UnitBranchDeletionRefused` and `BRANCH_DELETION_REASONS` have docstrings or comments and are in `__all__` and `public-surface.json`; `test_jobs_workspace.py` checks the list.
2. Semver release with a changelog: pass. Version 1.32.0 in `pyproject.toml`; this entry.
3. Tests for each public function: pass. `test_jobs_units.py`, against real Git: a merged branch is deleted and the evidence recorded; a branch not reachable from the target, a branch that moved past the expected tip, a unit that is not removed and a branch checked out in another worktree are refused and kept; a discarded branch is deleted; argument validation; a repeat call returns the same record and a mismatched one is refused; an absent branch without a recorded deletion is refused; a version 1 registry migrates. The ancestor check, the expected-tip check (alone and with the `update-ref` old value), the checked-out check, the state check and the idempotent return each turn their test red when reverted.
4. No client names, prompts or data: pass.
5. Examples run without a client app: pass. No example changed.
6. JSON Schema for each file format: pass. `unit_record.json` has the new keys; the tests validate deleted (merged and discarded) and migrated records against it.
7. Gate before adoption: pass. Lines 1 to 6 pass for the pieces above, so a client may adopt them from this version on.

## 1.31.0

The project model file can describe the whole request of a selection, so a request can be rebuilt, compared and cached from data. The format stays `llm-kit.project-models/v1`: every key below is optional, a file without them reads as before, and an older reader refuses a file that uses them (unknown keys), so none misreads one.

Added:

- Format keys: `endpoints` (`{<endpoint>: {effort_style}}`, which wins over the endpoint registry's style for this project's calls: menu, binding and wire), `requests` (named request profiles: `temperature`, `top_p`, `max_output_tokens`, `reasoning_budget`, `extras`), row `traits` (the consumer's labels; never sent), typed row `request_defaults` (`temperature`, `top_p`, `reasoning_budget`) and selection `request` (also in the personal layer). Schemas, the contract (`docs/reference/llm-kit-formats.md`, "Request settings") and 25 new shared cases in `tests/formats/project-models/cases.json`.
- `llm_kit.registry.request_settings`: `resolve_request(document, key, overrides=, call=)`, `request_for(document, selection, call=)` and `REQUEST_KEYS`. Layers: row < selection (effort, request profile) < call; `effort` and `reasoning_budget` are one reasoning control. Shared cases in `tests/formats/project-models/requests.json` (30), which the TypeScript reader runs too.
- `llm_kit.registry.project_models`: `check_setting`, `validate_profile`, `endpoint_styles`, `REQUEST_SETTINGS`, `PROFILE_RESERVED_EXTRAS`, `LEGACY_ROW_EXTRAS`, `CODE_UNKNOWN_SELECTION`, `KEEP_REQUEST`; `set_local_override(..., request=KEEP_REQUEST)` keeps the tracked selection's request profile when it overrides only the model.

Changed:

- Protocol 2 (`llm-kit completion complete`) sends the resolved request: `temperature`, `top_p`, the output cap and a reasoning budget (`reasoning: {max_tokens}`, `reasoning-object` style only) from the file; the project file's effort style places the effort. A harness row refuses `temperature`, `top_p` and `reasoning_budget` (kind `configuration`). A request whose fields are all from v1 files sends the same body as before.
- In a row's extras, `temperature` and `top_p` are now read as the row's typed defaults, as `max_tokens` already was; the body on the wire is the same. On a harness row they are now refused, where before the adapter dropped them.
- `llm-kit runs compare` records the resolved settings in each candidate's `request.extras`, so a changed temperature or budget is a new reuse key; traits are not in it.
- `llm-kit models catalog` shows row `traits` and the project file's effort style in `effort_delivery`.

Migration: a row that kept consumer flags in `request_defaults.extras` (sent as body fields) moves them to `traits`.

Quality bar for the pieces above:

1. Public API documented: pass. Each new name has a docstring and is in `public-surface.json`; `test_formats.py` checks the list.
2. Semver release with a changelog: pass. Version 1.31.0 in `pyproject.toml`; this entry.
3. Tests for each public function: pass. `test_formats.py` (both shared case files), `test_request_settings.py` (protocol 2 sends each case's wire fields through the real OpenAI-compatible backend; harness refusal; binding with the project style; catalog; the local-override writer), `test_runs_compare.py` (the candidate's settings are in the reuse key).
4. No client names, prompts or data: pass.
5. Examples run without a client app: pass. `examples/validate_and_render.py` resolves the request of each selection.
6. JSON Schema for each file format: pass. Both schemas gain the new keys; every valid case conforms.
7. Gate before adoption: pass. Lines 1 to 6 pass for the pieces above, so a client may adopt them from this version on.

## 1.30.0

A project model file whose rows name an endpoint this machine does not know now loads; a call to such a row refuses at the call. The endpoint is the consumer's name (the TypeScript reader `@katsoft/llm-kit-config` never resolved it), so a client may keep rows for its own endpoints (for example picture or video providers) in the same file.

Changed:

- Binding (`validate_document`, every read and write of `llm_kit.registry.project_models`) loads a row whose endpoint resolves to no registry endpoint as unbound, in place of refusing the file. The row keeps the checks that need no endpoint: its declared `efforts`, and the reserved extras other than `reasoning`.
- `ProjectModels.unbound` and `Validation.unbound`: the ids of the unbound rows, in catalogue order (`[]` when none). Both are in `to_json()`, so `llm-kit models project show` and `validate` print them.
- Protocol 2 (`llm-kit completion complete`) refuses a call whose model or selection resolves to an unbound row with kind `configuration`; the message names the row, the endpoint and the known endpoints.
- `llm-kit runs compare` (also `--dry-run`) refuses a selection that resolves to an unbound row (`invalid`, naming the selection, row and endpoint) before any write; the other selections of the file plan as before.
- `llm-kit models catalog` leaves an unbound row out of `models` and adds a note naming it, in place of a `KeyError`.
- `docs/reference/llm-kit-formats.md`, "Portable validation and binding": the rule; shared case `endpoint-is-opaque-text` in `tests/formats/project-models/cases.json`.

Quality bar for the pieces above:

1. Public API documented: pass. The two new attributes have docstrings on their classes; no name is added to `public-surface.json`.
2. Semver release with a changelog: pass. Version 1.30.0 in `pyproject.toml`; this entry.
3. Tests for each public function: pass. `test_project_models.py` (an unbound row loads and is named; its effort and reserved-extras checks stay), `test_formats.py` (the shared case, portable and bound), `test_invoke_protocol.py` (the call refuses; another row of the file still calls), `test_runs_compare.py` (the dry run plans; the unbound selection refuses before any write), `test_model_catalog.py` (the note); the `models project show` and `validate` CLI goldens print `unbound`.
4. No client names, prompts or data: pass. The tests use generic rows and endpoints.
7. Gate before adoption: pass. Lines 1 to 4 pass for the pieces above, so a client may adopt them from this version on.

## 1.29.0

Comparisons of model selections, recorded in a run store (`llm-kit runs compare`). A comparison sends one prompt file, filled with each case, to two or more selections of the project model file and records every attempt as a `llm-kit.run-record/v1` record of one `compare` group.

Added:

- `llm_kit.runs.compare` (also re-exported by `llm_kit.runs`): `plan_compare` (checks everything and writes no record: cases, prompt, candidates, content class against the store policy, a cost bound for each call, reuse and the group's recorded spend) and `run_compare` (runs the plan with a caller the client gives: the started event before each call, the result after it, no retry). Types `Candidate`, `Price`, `CallResult`, `CompareCase`, `Scorer`, `PlannedAttempt`, `ComparePlan`, `AttemptOutcome`, `CompareResult`, `CompareError`; helpers `read_cases`, `command_scorer`, `attempt_bound_usd`; constants `ACTIONS`, `CALL_STATUSES`, `INPUT_OVERHEAD_TOKENS`, `LABEL_BOUND`, `LABEL_REUSED_FROM`, `COMPARE_CASE_V1`.
  - Reuse: an attempt is `done` when its group holds an `ok` record with the same reuse key (`llm-kit.run-key/v1`) and the same scorer hash; a `copy` (a new record that reuses the answer with no call, label `compare.reused_from`) when an `ok` record with the key is in another group or has another scorer; else a `call`.
  - Budget (`max_usd`): the spend of the whole group across runs, with failed attempts at their recorded cost (their bound when unknown) and started events with no result at their bound (label `compare.bound_usd`). An attempt whose worst-case bound would cross the budget is not started. The bound is the prompt's byte count plus 64 input tokens and the output cap (else the price's `context_window`) at the candidate's price; a selection with no price or no output bound is refused before any write, and a harness only with a free price.
  - Scorer: a program that reads one `llm-kit.run-import/v1` line and returns it with `record.scores` filled; its name, version and hash are in `provenance.scorer`. A failed scorer records the attempt as `invalid` (`scorer-failed`) and stops the run.
- `llm-kit runs compare --prompt FILE --cases FILE --select A,B --flow F --content C --max-usd N [--pricing FILE] [--max-output-tokens N] [--dry-run] [--scorer COMMAND...]`: resolves each selection through the project model file and its personal layer, prices it from the pricing table (`load_pricing` format, by wire model; a `local` endpoint is free), and calls through `llm_kit.dispatch.invoke` with `max_retries: 0`. `--dry-run` prints the plan and the cost bound and calls nothing. The composition is in `llm_kit.cli._runs_compare`.
- The format `llm-kit.compare-case/v1` (one line of a case file: `{id, slots}`): `compare-case.v1.schema.json`, `llm_kit.schema.formats.COMPARE_CASE_V1`, shared cases in `tests/formats/compare-case/cases.json`.
- Protocol 2 of `llm-kit completion complete` takes `max_retries` (a non-negative integer): the automatic retries of an OpenAI-compatible transport call (0 sends the request once). Absent, the client default is kept, as before.
- `examples/compare_models.py`: a comparison with a stand-in caller, run again with every answer reused, and a zero budget that starts no call.

Changed:

- The `llm_kit.runs` component description in `docs/reference/llm-kit-architecture.md`: it makes no model call itself; a comparison takes the caller as an argument and the CLI composes it with `llm_kit.dispatch` and `llm_kit.registry`. The signed edges are unchanged (`runs -> {schema, graph, pipeline.artifacts}`).

Quality bar for the pieces above:

1. Public API documented: pass. Each name of `llm_kit.runs.compare.__all__` has a docstring and is in `public-surface.json` (with its `llm_kit.runs` re-export and `llm_kit.schema.formats.COMPARE_CASE_V1`); `test_runs_compare.py` and `test_runs_record.py` check the list against the code.
2. Semver release with a changelog: pass. Version 1.29.0 in `pyproject.toml`; this entry.
3. Tests for each public function: pass. `test_runs_compare.py` (record before send, no retry, failed, halted and raising callers, reuse by every input of the key, copies, scorers, the bound, the group budget with failed and pending attempts, plan refusals, the CLI through the project model file with `max_retries: 0` on the wire, dry run), `test_formats.py` (the compare-case shared cases) and `test_invoke_protocol.py` (`max_retries`).
4. No client names, prompts or data: pass. The tests and the example use generic models, prompts and cases.
5. Examples run without a client app: pass. `examples/compare_models.py` runs in the clean venv with no extra (`tests/packaging/test_examples.py`).
6. JSON Schema for each file format: pass. The case file has `compare-case.v1.schema.json`; the scorer reads and writes `llm-kit.run-import/v1` lines; the records are `llm-kit.run-record/v1`.
7. Gate before adoption: pass. Lines 1 to 6 pass for the pieces above, so a client may adopt them from this version on.

## 1.28.0

Recovery of a unit held before any job ledger exists. A client that holds a unit (`WorkspaceManager.hold`), runs a setup command and only then starts `llm-kit jobs run` had no recovery for a crash in that window: no ledger row names the unit, so `recover_run_units` cannot see it, and the lease lives only in the dead process.

Added:

- `llm_kit.jobs.units.record_unit_processes(registry, lease, processes)` and `WorkspaceManager.record_unit_processes(job_id, processes)`: the owner records the processes that may write the worktree (a setup command and its tree) in the unit's registry row, right after starting them. The identities accumulate while the unit is `active` and are cleared by the lease finalization. An unrecorded process is not known to recovery.
- `llm_kit.jobs.units.recover_owned_unit(registry, repository, unit, *, run_id, job_id, processes=(), timeout_s=...)`: finalizes, without its lease and without a ledger, the unit that `run_id`/`job_id` last held. It is `finalize_unit` without a lease, restricted to that owner: a dead owner's `active` unit is committed and parked (`committed` or `clean`) or held `dirty_held`; while any recorded or given process is alive it stays `active` and `indeterminate` and nothing is committed (detached survivors block finalization); a `writer_held` unit is re-checked; a `parked` unit is returned `clean` unchanged. A live owner raises `UnitOwnershipError`, as does another run or job.
- `finalize_unit(..., owned_by=(run_id, job_id))`: without a lease, refuses a unit whose recorded owner run and job differ, checked under the repository lock.

Changed:

- `finalize_unit` without a lease on an `active` unit whose owner died now also treats the identities recorded by `record_unit_processes` as possible writers. Before, only the `processes` argument counted, and a unit recorded by no ledger had none.

Quality bar for the pieces above:

1. Public API documented: pass. Each new name has a docstring; both new functions are in `__all__` and `public-surface.json`.
2. Semver release with a changelog: pass. Version 1.28.0 in `pyproject.toml`; this entry.
3. Tests for each public function: pass. `test_jobs_units.py` (recovery by run and job beside a recorded live writer and after it exits, another owner, a live owner, idempotence, recording needs the active lease, accumulation and clearing) and `test_jobs_workspace.py` (a real `hold`, record and crash in a child process, recovered without a ledger). Each fails with its change reverted (the recorded-process union, the `owned_by` check, the lease check, the manager method).
4. No client names, prompts or data: pass.
5. Examples run without a client app: pass. No example changed.
6. JSON Schema for each file format: pass. `unit_record.json` already allows `held_processes` in any state; the test validates an `active` record that carries them.
7. Gate before adoption: pass. Lines 1 to 6 pass for the pieces above, so a client may adopt them from this version on.

## 1.27.1

The example for agent sessions and branch mode. No library code changes; this release carries the example, its packaging test and the bar record that 1.26.0 and 1.27.0 left pending.

Added:

- `examples/agent_session_branch.py`: one agent-session job in branch mode, end to end, in a plain Python environment. It builds a temporary repository with a bare remote and the remote-tracking base ref `origin/dev`, writes a jobs file (`options.session: agent`, `workspace: {mode: branch, unit, root, base_ref}`), runs `llm-kit jobs run --session-root ... --supervisor-budget ...`, appends a mailbox message with `llm_kit.jobs.session.append_message` while the session runs, and then shows the end-of-run commit `WIP: <unit> run <n>` on the unit branch, that the base branch did not move, and the parked unit in the registry (`llm_kit.jobs.units.list_units`). It makes no model call: the documented override `LLM_KIT_CLAUDE_EXECUTABLE` names a stand-in for `claude` that is the same file started with `--as-fake-claude` (a small stream-json program). A real client changes only the executable and the harness entry. It needs the `local` extra (psutil) and the `config` or `jobs` extra (PyYAML), and `git` on PATH.
- `tests/packaging/test_examples.py::test_the_agent_session_examples_run_in_the_clean_venv` runs it from the built wheel in a clean venv (`session_venv` in `tests/packaging/conftest.py`: the closure venv plus the `local` extra), with a scratch HOME and no PYTHONPATH. The test fails when the example is broken: with `--session-root` misspelled, the example exits 1 with `unrecognized arguments: --session-rot` and the test reports it.

Quality bar for this version (all pieces of 1.26.0 and 1.27.0, plus the example):

1. Public API documented: pass. No public name changed. The 1.26.0 and 1.27.0 records stand; the example has a module docstring and a docstring on each function.
2. Semver release with a changelog: pass. Version 1.27.1 in `pyproject.toml`; this entry.
3. Tests for each public function: pass. No public function changed; the 1.26.0 and 1.27.0 tests stand. The example is itself run by the packaging test above.
4. No client names, prompts or data: pass. The example uses a generic unit id, repository and prompts.
5. Examples run without a client app: pass for agent sessions and branch mode, which 1.26.0 and 1.27.0 marked pending. `WHEEL_CLOSURE_SOURCE=local uv run --extra dev pytest tests/packaging` runs `agent_session_branch.py` from the built wheel in a clean venv.
6. JSON Schema for each file format: pass. No file format changed; the session-directory schemas of 1.26.0 and `unit_record.json` of 1.27.0 stand.
7. Gate before adoption: pass. Line 5 is satisfied for agent sessions (1.26.0) and branch mode (1.27.0), so a client may adopt either from this version on.

## 1.27.0

Branch-mode workspaces (agent-runs design 6.1, 6.2, 7.2, 11.5). A job with `workspace: {mode: branch, unit, root, base_ref, branch}` runs every attempt in the worktree of one unit of work, on the unit's own branch (default `agent/<unit>`), at the fixed path `<root>/<repo>/<unit>`. When the job's run ends for any reason, every remaining change is committed to the unit branch as `WIP: <unit> run <n>`. Ledger schema 15 records these worktrees with the workspace status `unit`.

Added:

- `llm_kit.jobs.units`: the unit registry `UnitRegistry` at `<root>/units.sqlite3` (its own schema version, `REGISTRY_SCHEMA` 1), `UnitRecord`, `UnitOwner`, `UnitLease`, `UnitState` (`active`, `parked`, `dirty_held`, `writer_held`, `removed`), `UnitFinalizeStatus`, `UnitFinalizeResult`, and `acquire_unit`, `finalize_unit`, `remove_unit_worktree`, `record_unit_merge`, `list_units`, `live_processes`, `check_unit_id`, `repository_identity`, `repository_lock`, with the errors `UnitError`, `UnitBusyError`, `UnitOwnershipError` and `UnitRemovalRefused`. A unit is identified by its repository's Git common directory and its unit id; the first registry to acquire a unit records itself in the repository configuration (`llm-kit-unit.<unit>.registry`), so a second registry cannot acquire it. Every change to a unit, its worktree or its branch holds an interprocess lock keyed by the Git common directory (`<git common dir>/llm-kit/units.lock`). An owner and every survivor are checked by process identity (pid and creation time), which needs the `local` extra (psutil). The JSON Schema of `UnitRecord.to_mapping` is `llm_kit/jobs/schemas/unit_record.json`.
- `llm_kit.jobs.workspace`: `WorkspaceSpec` branch mode (`mode: branch`, `unit`, `root`, `base_ref` (required), `branch`; exclusive with `isolate`); `resolve_unit_base_ref` (the base is a remote-tracking branch such as `origin/dev`, or a full commit id; never a local branch or the checkout HEAD); `unit_worktree_path`; `BranchWorkspaceHook` (the end-of-run commit: `committed` or `clean` parks the unit; a refused commit gives `dirty_held`; unconfirmed writers or detached survivors give `writer_held`, which `finalize_unit` without a lease finalizes after every recorded identity is gone; crash recovery reports a unit whose owner is gone but whose processes are alive as `indeterminate` in its `UnitRecoveryEntry`); `recover_run_units` and `UnitRecoveryEntry` (the crash path); `WorkspaceManager.working_directory`, `is_unit_job`, `hold` and `finalize_unit_run`, and its `run_id` argument; `WORKSPACE_STATUS_UNIT`.
- `llm-kit jobs cancel`: after the ledger cancellation it finalizes the units that the run's branch-mode jobs still own, terminal jobs included, and reports them under `units`.

Changed:

- Ledger schema 14 -> 15: attempts and reservations can record `workspace_status: unit`. No column changes. An llm-kit before this version refuses a schema 15 ledger and does not fail on a `unit` row. `JobStore.record_reservation_workspace` takes `workspace_status`.
- `jobs/run.py`: a branch-mode job always gets `BranchWorkspaceHook`. The supplied `workspace_hook` (default `NoWorkspaceHook`) serves the other jobs. The first attempt acquires the unit, and the unit stays owned through the retries, the contract and an answered continuation until the hook runs. A unit that another run owns, or that is held, fails the job before it is invoked. Each run and resume pass first calls `recover_run_units`, so a unit that a crashed or hard-cancelled pass left `active` is committed before dispatch. It stays `active` and `indeterminate`, and blocks reuse, merge and removal, while a process recorded in its `cleanup.json` is alive. `check_agent_session_run` adds `session_finalize_s` to each attempt of a branch-mode job. `run_job` refuses a branch-mode job when no `workspace_manager` is given.
- `WorkspaceFinalizeStatus` gains `writer_held`: the hook did not commit because a writer may still be running. `dirty_held` now means only that a commit was attempted and did not leave the branch clean.
- `jobs/run.py`: an agent attempt whose session raised after launching its process is recorded as unaccounted, because its detached processes were never reported. A retry in the same working directory is then refused: the job ends `failed` with `workspace_not_quiescent`. Before, the retry ran beside processes that could still write the directory (seen when the classifier raised on psutil's macOS `SystemError`).
- psutil 7.2 on macOS sometimes raises `SystemError` from `Process.environ()` under load. Both readers now treat it as an unreadable environment, as they already treated `AccessDenied`. The agent session classifier (`llm_kit.adapters.claude_session`) no longer raises during shutdown. It still classifies a process in the leader's session, a recorded member, or a process seen as a descendant without reading its environment. The relay resume tag scan (`llm_kit.relay.resume`) skips the process.
- `gc_workspaces` skips every `unit` attempt and reservation. The path is reused by later runs, so an old run never authorizes removing the worktree of a newer unit. It also does not report a unit worktree that the registry records as an orphan.

Quality bar for the pieces above (`llm_kit.jobs.units`, `llm_kit.jobs.workspace`, the `unit_record.json` format):

1. Public API documented: pass. Each listed name has a docstring (constants a `#:` comment or the module docstring). `public-surface.json` covers `llm_kit.jobs.units` and `llm_kit.jobs.workspace` whole; `tests/llm-kit/test_jobs_workspace.py` compares each list with the module's `__all__`.
2. Semver release with a changelog: pass. Version 1.27.0 in `pyproject.toml`; this entry.
3. Tests for each public function: pass. `test_jobs_units.py` (real Git: acquisition, the commit, held states, crash recovery, removal, merge records, the interprocess lock), `test_jobs_workspace.py` (detached and branch worktrees, base refs, concurrency, recovery, `jobs cancel`, GC, the spec) and `test_jobs_branch_mode.py` (agent sessions through the fake `claude` in a unit worktree, every exit path, a hard cancel) call each listed function. `test_jobs_ledger_v15.py` migrates a real schema 14 ledger (`fixtures/jobs_ledger_v14.sql`).
4. No client names, prompts or data: pass. Unit ids, repositories and prompts in the tests are generic.
5. Examples run without a client app: pending for branch mode. No example exercises it yet. The existing examples still run in the wheel closure venv (`tests/packaging/test_examples.py` with `WHEEL_CLOSURE_SOURCE=local`: 56 passed).
6. JSON Schema for each file format: pass. `unit_record.json` describes `UnitRecord.to_mapping`, and the registry tests validate every state against it. The registry file itself is SQLite with its own schema version.
7. Gate before adoption: recorded in this entry; line 5 is pending, so no client adopts branch mode until an example passes.

## 1.26.0

Agent sessions for jobs (agent-runs design, sections 5 and 11). A job with `options.session: agent` runs as a persisted `claude -p` stream-json agent session instead of a one-shot completion: the prompt is the first stdin message, a per-attempt mailbox feeds later messages and operator stops, Claude's stdout is kept verbatim as `events.jsonl`, and the last `result` event is the answer the contract judges. Ledger schema 14 records the session on each reservation and attempt.

Added:

- `llm_kit.completion.session_types`: the interface of the agent-session backend: `SessionMode`, `SessionOptions` and `SessionBounds` (job options `session`, `resume_session`, `session_quiescence_s`, `session_result_wait_s`, `session_eof_wait_s`, `session_sigint_wait_s`, `session_finalize_s`), `SessionRequest`, `SessionOutcome`, `SessionFailure`, `StopKind`, `StopMode`, `StopRequest`, `SessionPaths`, `MailboxRecord`, `MailboxState`, `MessageDelivery`, `SessionRecord`, `CleanupRecord`, `ProcessIdentity`, `DetachedSurvivor`, the `SessionChannel`, `AgentSessionBackend` and `SessionWorkspaceHook` protocols, `WorkspaceFinalizeResult`, the deadline helpers `AttemptBudget`, `JobBudget`, `required_supervisor_budget_s`, `check_supervisor_budget` and `SupervisorBudgetError`, and the ledger schema 14 column list `SESSION_LEDGER_COLUMNS`.
- `llm_kit.adapters.claude_stream`: `parse_stream_line`, `init_problem` and `StreamVerdict`, the stream-json parser shared by the relay and the session backend.
- `llm_kit.adapters.claude_session`: `ClaudeAgentSession` (the backend: argv, stdin driver thread, verbatim `events.jsonl`, quiescence, stop, shutdown with SIGINT and identity-bound kill escalation, `cleanup.json`, the outcome and its failure). Session shutdown and workspace writer quiescence are separate results: `SessionOutcome.shutdown_confirmed` means stdout was drained and the leader and every ATTACHED process are gone (a process recorded inside the leader's original session stays attached even after `setsid()`; a different process group alone is not detachment); DETACHED tagged processes (created after the leader, never recorded, outside its original session) are never signalled, get up to B_int to exit, and each survivor is persisted in `cleanup.json` (`detached_survivors`: pid, create time, cwd) and printed as a warning. `SessionOutcome.detached_survivors` and the derived `workspace_quiescent` report them, `user_message_line`, `interrupt_request_line`.
- `llm_kit.adapters.capabilities.CLAUDE_AGENT_CAPABILITIES`: the agent session's advertisement (no `no-session-persistence`, no text-only mode, `permission-bypass` fixed, `system_prompt_mode` default `append`).
- `llm_kit.dispatch.factory`: `create_agent_session`, `agent_session_capabilities`, `AgentSessionUnsupportedError`.
- `llm_kit.jobs.session`: the per-attempt session directory (`create_attempt_dir`, `append_message`, `request_stop`, `read_state`, `read_records`, `write_session_record`, `read_session_record`, `read_cleanup_record`, `FileSessionChannel`) and the JSON Schemas `mailbox_record.json`, `mailbox_state.json`, `session_record.json`, `event_line.json` and `cleanup_record.json` in `llm_kit/jobs/schemas/`.
- `llm_kit.storage.file_lock`: `file_lock`, `POLL_S` (the supervisor's file lock, moved unchanged).
- `llm_kit.jobs.select`: `select_session_endpoint_with_readings` (session admission: the first usable Claude entry; a job with no Claude entry is unroutable, never run as a completion) and `session_capabilities`.
- `llm_kit.jobs.run`: `check_agent_session_run`, `AgentSessionConfigError`, `NoWorkspaceHook` (returns `not_applicable`, naming any detached survivors in `detail`); `run_jobs`, `run_job_file` and `resume_run` take `session_root`, `supervisor_budget_s` and `workspace_hook`.
- `llm-kit jobs run` and `llm-kit jobs resume`: `--session-root <dir>` and `--supervisor-budget <seconds>`, both required when any job declares `session: agent`. The check covers the whole jobs file before the ledger is opened.

Changed:

- Ledger schema 13 -> 14: `session_mode`, `session_id`, `session_cwd`, `session_dir` and `stop_kind` on `attempts` and `reservations`. An agent reservation carries its session id, execution cwd and session directory before any attempt row exists. `LedgerReader` serves schema 10-13 ledgers without migrating them. An llm-kit before this version refuses a schema 14 ledger.
- An operator stop or pause ends the job `cancelled` with error code `operator_stop` / `operator_pause` after one attempt, whatever `max_attempts` is. A session whose attached processes were not all confirmed stopped ends the job `failed` (`shutdown_unconfirmed`) without running the contract. A confirmed shutdown with detached survivors does not fail: the result and contract proceed, and `SessionWorkspaceHook.finalize_run` receives `writers_stopped=False` and `detached_survivors`; its contract keeps finalization, reuse, merge and reaping blocked until each survivor is re-checked gone. A retry that would run in the SAME (non-isolated) working directory re-checks each survivor's identity first: if any is alive the job ends `failed` with the error `workspace_not_quiescent: ...` naming them and nothing is reserved; if all are gone the retry proceeds. A retry in a fresh isolated worktree is not blocked.
- The relay's resume runner reads Claude's stream through `llm_kit.adapters.claude_stream`; its first-valid-init and first-matching-result rules are unchanged.
- `ClaudeCliBackend`: its preparation, option flags and envelope-to-response steps are shared helpers used by both Claude backends; the completion argv and response are unchanged. A non-string `result` field now gives empty text.

Quality bar for the pieces above:

1. Public API documented: pass. Each listed name has a docstring (constants a `#:` comment). `public-surface.json` covers `llm_kit.completion.session_types`, `llm_kit.adapters.claude_stream`, `llm_kit.adapters.claude_session`, `llm_kit.jobs.session`, `llm_kit.storage.file_lock` and `llm_kit.jobs.run` whole; `tests/llm-kit/test_jobs_agent_session.py` compares each with the module (`__all__`, or the names `claude_stream` declares public, since it has no `__all__`).
2. Semver release with a changelog: pass. Version 1.26.0 in `pyproject.toml`; this entry.
3. Tests for each public function: pass. `test_session_types.py`, `test_claude_stream.py`, `test_jobs_session.py`, `test_jobs_ledger_v14.py`, `test_claude_session.py` and `test_jobs_agent_session.py` call each listed function; the session tests drive a fake `claude` (`tests/llm-kit/fixtures/fake_claude_session.py`) through stdin and stdout.
4. No client names, prompts or data: pass. The fake CLI and the tests use generic prompts.
5. Examples run without a client app: pending. No example exercises an agent session yet; one needs a logged-in Claude CLI.
6. JSON Schema for each file format: pass. The five session-directory files have schemas in `llm_kit/jobs/schemas/`; `test_jobs_session.py` validates every reader and writer against them; `events.jsonl` has the permissive event-line schema.
7. Gate before adoption: recorded in this entry; line 5 is pending, so no client adopts agent sessions until an example passes.

Run records and run stores (`llm_kit.runs`, Phase 2 unit 1). One format for model runs and comparisons, a store with a content-class policy, a derived index and the `llm-kit runs` CLI. The contract is `docs/reference/llm-kit-runs.md`; the formats are in `docs/reference/llm-kit-formats.md`.

Added:

- `llm_kit.runs.record`: the format `llm-kit.run-record/v1` with status-specific fields (`started`, `ok`, `invalid`, `failed`, `refused`), `validate_record`, `start_record`, `finish_record`, `blob_ref`, `blob_refs`, `reuse_key` (key contract `llm-kit.run-key/v1`, `REUSE_KEY_VERSION`), `RunRecordError`, `CONTENT_CLASSES` (`synthetic`, `internal`, `sensitive`), `RECORD_STATUSES`, `RESULT_STATUSES`.
- `llm_kit.runs.store`: `RunRecordStore` (`init`, `open`, `put`, `put_many`, `check_many`, `get`, `events`, `ids`, `records`, `has_blob`, `get_blob`, `export_line`, `index`, `check_ignored`), `PutResult`, `RunStoreError`, `read_import_file`, `import_file`, `resolve_store_path`, `STORE_ENV` (`LLM_KIT_RUN_STORE`), `INDEX_FILE`. Events are write-once (a started event and a result event per attempt; the result repeats every started field). A batch is checked whole (validity, blob hashes, policy, blob completeness, unreferenced blobs, conflicts) before any file is written.
- `llm_kit.runs.index`: `RunIndex` (`sync`, `rebuild`, `query`), `INDEX_COLUMNS`, `INDEX_VERSION`: a metadata-only SQLite cache at `.index.sqlite`, refused unless the store's `.gitignore` ignores it.
- `llm_kit.runs`: the names above, re-exported.
- `llm_kit.cli.runs` and the `runs` group of `llm-kit`: `init`, `import` (`--check`), `list`, `show` (`--with-blobs`), `reindex`.
- `llm_kit.schema.formats`: `RUN_RECORD_V1`, `RUN_STORE_V1`, `RUN_IMPORT_V1` and their schema files; shared cases in `tests/formats/run-record/cases.json`.
- `examples/record_runs.py`.

Changed:

- `llm_kit.graph.records.resolve_record_path` uses the new module helper `check_record_text` for its syntax check; its behavior is unchanged.

Quality bar for the pieces above (`llm_kit.runs`, `llm_kit.cli.runs`, the three formats):

1. Public API documented: pass. Each listed name has a docstring; `public-surface.json` covers `llm_kit.runs`, `llm_kit.runs.record`, `llm_kit.runs.store`, `llm_kit.runs.index` and `llm_kit.cli.runs` whole, and `tests/llm-kit/test_runs_record.py` compares each with the module's `__all__`.
2. Semver release with a changelog: pass. Version 1.26.0 in `pyproject.toml`; this entry.
3. Tests for each public function: pass. `test_runs_record.py`, `test_runs_store.py` and `test_runs_cli.py` call each listed function.
4. No client names, prompts or data: pass. The cases and tests use generic flows, models and text.
5. Examples run without a client app: pass. `examples/record_runs.py` needs no extra and no network.
6. JSON Schema for each file format: pass. `run-record.v1`, `run-import.v1` and `run-store.v1` schemas; the record, import and store tests validate their data against them. The index is a local SQLite cache, not an interchange format.
7. Gate before adoption: recorded in this entry. The owner signed off the `runs` component's import edges on 2026-11-14 (`docs/reference/llm-kit-architecture.md`, "Decision summary").

## 1.25.0

Shared file formats. Three llm-kit file formats get a format id, a JSON Schema and shared cases that readers in other languages also run. The contract is `docs/reference/llm-kit-formats.md`.

Added:

- `llm_kit.schema.formats`: `PROJECT_MODELS_V1`, `PROJECT_MODELS_LOCAL_V1`, `PROMPT_FILE_V1`, `SCHEMA_FILES`, `load_schema(format_id)`, and the schema files `project-models.v1.schema.json`, `project-models-local.v1.schema.json` and `prompt-file.v1.schema.json` (in `llm-scripting-kit.json-schema-subset/v1`).
- `llm_kit.registry.project_models.validate_portable_document(data)` and `validate_portable_local_document(data, tracked_document)`: validation of the project model file and its personal layer without the machine's endpoint registry (structure, JSON values, references). Binding (endpoints, effort menus, reserved extras) stays in `validate_document` and every read and write.
- `ProjectModelsError.where`: the path of the first problem (`catalog[1].efforts[0]`), `""` for the file as a whole.
- `llm_kit.registry.project_models.__all__`; the module's public names are listed in `public-surface.json`.
- `llm_kit.graph.prompt.PromptFile`, `parse_prompt_file(data)` and `read_prompt_file(path)`: a prompt file's header, body, slots and body SHA-256. `llm_kit.graph.loader.prompt_parts(text)`: header and body.
- `tests/formats/`: shared cases for the project model file (85) and the prompt file (32).
- `examples/validate_and_render.py`.

Changed:

- Prompt files (`llm-kit.prompt-file/v1`). Every reader removes one leading byte order mark and reads CRLF and lone CR as LF before it looks for the marker line. Before, `prompt_body`, `prompt_slots` and `render_prompt` split text only on LF and kept a byte order mark, while `render_prompt_file` and the graph loader read files with CRLF and CR changed to LF. Text with CR now reads the same through every function. A file that starts with a byte order mark now finds a marker on its first line, and its body no longer starts with U+FEFF. Graph node hashes of files with only LF and no byte order mark do not change.
- The project model YAML reader refuses merge keys (`<<`), `!!omap` and `!!pairs`. Before, a merge key was expanded and `!!omap` and `!!pairs` were read as nested lists.
- The project model file refuses an integer outside -(2**53 - 1) to 2**53 - 1 in `extras` and in `max_output_tokens`, because other JSON readers cannot hold it exactly.
- A value in `extras` that holds itself through a YAML alias is refused as `invalid`. Before, it caused a `RecursionError`.

Quality bar for the pieces above (`llm_kit.schema.formats`, the three formats, `llm_kit.registry.project_models`, the new names in `llm_kit.graph.prompt` and `llm_kit.graph.loader`):

1. Public API documented: pass. Each listed name has a docstring with its purpose, inputs, outputs and errors (constants have `#:` comments). `public-surface.json` lists them; `tests/llm-kit/test_formats.py` and the graph surface tests compare the list with each module's `__all__`.
2. Semver release with a changelog: pass. Version 1.25.0 in `pyproject.toml`; this entry. Versions before 1.25.0 have no entries here; `packages/released.json` records their release commits.
3. Tests for each public function: pass. Each listed function is called in `tests/llm-kit/test_formats.py`, `test_project_models.py` or `test_project_models_local.py`.
4. No client names, prompts or data: pass for these pieces. The example and the shared cases use generic names.
5. Examples run without a client app: pass. `tests/packaging/test_examples.py` installs the built wheels in a clean venv and runs each example.
6. JSON Schema for each file format: pass. The three schemas ship in `llm_kit.schema.formats`. The shared-case tests validate reader output against them, and the writer tests (`render_yaml`, `render_local_yaml`, `write_project_models`, `write_local_overrides`, `set_local_override`, `graph.testing.make_project`) validate written files against them.
7. Gate before adoption: recorded in this entry.

Open-label corpus mining. Pure functions for the map-reduce half of an LLM corpus analysis; the consumer owns the corpus, prompts and model calls. The contract is `docs/reference/llm-kit-mining.md`.

Added:

- `llm_kit.pipeline.analysis.mining`: `stable_batches` and `batch_key` (`Batch`, `KEY_CHARS`): chunk keys that survive appends to a group; `normalize_label` and `label_inventory` (`LabelCount`); `Taxonomy.from_answer`, `family_of` and `coverage` (`Family`, `TaxonomyError`, `OTHER`): a model's label families, checked and applied by code; `family_stats`: records, distinct counts, flag shares and detail tallies per family.
- `examples/mine_labels.py`.

Quality bar for `llm_kit.pipeline.analysis.mining`:

1. Public API documented: pass. Each name has a docstring (constants a `#:` comment) and is listed in `public-surface.json`.
2. Semver release with a changelog: pass. Part of 1.25.0; this entry.
3. Tests for each public function: pass. `tests/llm-kit/test_pipeline_mining.py` calls each function.
4. No client names, prompts or data: pass. The tests and the example use generic data.
5. Examples run without a client app: pass. `examples/mine_labels.py` needs no extras; `tests/packaging/test_examples.py` runs it.
6. JSON Schema for each file format: not applicable. The module reads and writes no file; the taxonomy answer is checked by `Taxonomy.from_answer`, and a consumer passes its own output schema to its model call.
7. Gate before adoption: recorded in this entry.
