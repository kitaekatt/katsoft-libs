# katsoft-llm-kit

LLM access, durable agent jobs and batch content pipelines in one library.
The import package is `llm_kit`; the console script is `llm-kit`.

```
pip install katsoft-llm-kit
pip install "katsoft-llm-kit[sdk,jobs,config]"
llm-kit --help
```

The library needs no AI harness, Claude Code, bootstrap or plugins-kit to
install and use.

The base install depends on `katsoft-contracts` (execution-event envelope,
interrupt contract, model declaration parser) and nothing else. Extras:
`config`, `jobs` and `pipeline` bring PyYAML; `sdk` brings the OpenAI client
(the OpenAI-compatible HTTP path, which serves OpenRouter and any other compatible endpoint); `local` brings psutil; `frontdoor` brings
FastAPI, uvicorn and httpx.

## Supervised local jobs

`llm_kit.jobs.supervisor` adds opt-in local process ownership in version 1.6.
It requires the `local` extra. The existing job ledger and CLI remain unchanged.

The public functions are `start`, `inspect`, `adopt` and `cancel`.
`JobProcessSpec` declares the command, working directory, deadline and optional ledger cancellation command.
`start` returns a `ProcessHandle` after the durable dispatch handshake.
Handles and status records have JSON-compatible `to_dict()` methods.
`ProcessHandle.from_dict()` restores a saved handle.

Managers can restart while a detached supervisor retains its job.
`adopt` inspects a live supervisor or stops a vanished supervisor's remaining processes.
Cancellation stops the owned tree before the ledger cancellation command runs.
Survivors and failed ledger cancellation retain the resource lease and report `indeterminate`.

Use one shared `lease_path` for all supervised commands that write the same ledger.
Ordinary jobs commands do not participate in this opt-in lease.
Keep run directories private and machine-local. They contain command arguments and explicit environment overrides.
The supervisor does not supply harness permissions, task policy or acceptance evidence.

POSIX ownership covers recorded descendants and the command's session.
A descendant that starts a separate session and reparents before observation can escape that boundary.
Windows uses a kill-on-close Job Object and refuses dispatch if assignment fails.
These are process lifecycle controls, not a security sandbox.

## Codex execution controls

Job `options.extras` and `BackendOptions.extras` accept `native_subagents: "deny"`.
The Codex backend emits `agents.enabled=false`, `features.multi_agent=false` and `features.multi_agent_v2=false`.
Other non-null values refuse before dispatch.
With `sandbox: "workspace-write"`, `network: false` emits an explicit `sandbox_workspace_write.network_access=false` override.
This override prevents a user configuration from silently enabling workspace network access.
`add_dirs`, `scratch_dir` and `network: true` widen the sandbox, so they are the calling code's to set.
The tracked project model file may not carry them in a row's or a profile's `extras` (it is refused at validation); `network: false` is allowed there. `output_schema` and `__llm_kit_` names are refused there too.
Capabilities report these emitted controls. Callers still need version-specific harness evidence for their permission policy.

## Scoped job denials

From version 1.7.1, a Claude job can deny `Agent,Task` without disabling its ordinary tools.
This source expands canonical `subagent-spawn` denial to name `Workflow` and `SendMessage`.
Claude Code 2.1.310 exposes workflow agent creation and stopped-agent resumption through these tools.
Scheduling tools such as `CronCreate` and `ScheduleWakeup` are separate caller policy; they are not child-agent aliases.
Broad write or shell denial requirements still select text-only mode.
A scoped rule such as `Bash(git push --force*)` keeps its original argument filter.
Scoped rules and unknown tool names require a literal `disallowed-tools` control and matching response provenance.
Adapters without that control are refused before dispatch.
Filters must have balanced parentheses. Separators apply only outside filters.
Mixed floors retain their whole-tool guarantees: `Write,Bash(git push *)` still requires filesystem-write denial.
The existing OpenCode permission mapping is unchanged.
These records describe emitted controls; verify the actual harness behavior for your policy.

## Claude tool modes

`BackendOptions.allowed_tools` selects the tools of a `ClaudeCliBackend` call.
With `None` or `""`, the call has no tools. The argv carries `--tools ""`, no MCP servers, no skills, no settings or CLAUDE.md, and `--permission-mode dontAsk`.
With tool names or rules, such as `"Read,Grep,Glob"`, `--tools` names only those tools.
The child has exactly the named built-in tools; the other built-in tools are absent.
`--allowedTools` pre-approves every clause except a bare `Read`, `Grep` or `Glob`.
The same isolation follows, and `dontAsk` denies a call that would otherwise prompt.
So a bare `Read` reads only inside the working directory (measured), and the permissions reference says the same of `Grep` and `Glob` (not measured).
A scoped rule such as `Read(/data/**)` is pre-approved with exactly the scope written.
A grant that names `default`, an MCP tool (`mcp__...`) or anything other than a built-in tool name is refused before dispatch.
With `ALL_TOOLS` (`"*"`, from `llm_kit.completion.types`), the call is an agent worker.
The argv carries `--permission-mode bypassPermissions --allowedTools ""`: every built-in tool, with no permission check.
`disallowed_tools` still applies in every mode.
A completion job on Claude that names no `allowed_tools` runs as an `ALL_TOOLS` worker, unless a deny floor arms text-only mode.
Agent-loop review lanes grant `Read,Grep,Glob`, so their file reads stay inside the project root, their working directory.
Measured by the gated live suite (`tests/llm-kit/live`, run with `LLM_KIT_LIVE_CLAUDE=1`) on Claude Code 2.1.328 (2026-11-19): the no-grant child starts with no tools.
With `--tools Read,Grep,Glob` and no `--allowedTools`, Read and Grep work in the working directory; the child calls Read on an absolute path outside it, on a `../` path and through a link out of it, and Grep and Glob on a sibling directory, and each call is refused; the grant exposes no write or shell tool.
With a bare `--allowedTools Read,Grep,Glob`, an outside read succeeded (Claude Code 2.1.327).
Not measured: pre-approved Bash or write tools.

An agent session (`ClaudeAgentSession`) always runs with `--permission-mode bypassPermissions`.
Its grant is `--tools <names>` (`""`: no built-in tool), never `--allowedTools`, which restricts nothing under the bypass.
A scoped rule, `default`, an MCP tool name, and `Agent`, `Task` or `Skill` (a subagent or a skill may use tools outside the grant) are refused before the spawn.
A grant removes built-in tools only: the session still loads every settings source and the plugins' skills and MCP servers.
That `--tools` restricts under the bypass rests on the CLI reference only: no test runs the CLI with that argv.

## Runtime mode

`llm_kit._runtime.mode()` reports how the library is deployed. This
distribution is `"package"`: the contracts come from `katsoft-contracts`.
`llm_kit._runtime.fleet()` reports whether `bootstrap_lib`, the plugin
marketplace's shared library, imports in the same environment. With it, the
features that need it (claudx propagation, skill context,
the code-review lane) work and the model registry reads the layered config.
Without it, features that require the shared library raise
`UnsupportedInPackageMode`, Codex reachability uses a PATH check, and the model
registry reads the shipped defaults; point `MODEL_ENDPOINTS_REGISTRY` at a
registry file to change them. The Codex adapter itself works in package mode
and does not require Claude Code, bootstrap or plugins-kit.

Development source trees also use package contract routing.
Their marker has `MODE = "source"` and carries no release identity.
Release wheels have `MODE = "package"` with a verified version, commit, and tag.
`_runtime.mode()` returns `"package"` for both standalone forms.
A source tree beside installed `katsoft-llm-kit` metadata is refused as ambiguous.

Do not install this distribution into an environment that also holds a
path-linked copy of the `llm_kit` source tree.

## CLI executables

The library starts the Claude and Codex command-line tools by name from PATH. Two environment
variables name a different build, each either a bare command name (looked up on PATH) or an
absolute path to an executable file:

- `LLM_KIT_CLAUDE_EXECUTABLE` replaces `claude`.
- `LLM_KIT_CODEX_EXECUTABLE` replaces `codex`.

A value that is empty, is a relative path, or names nothing runnable raises an error naming the
variable; the library never falls back to PATH in that case. Unset, the tool is `claude` or
`codex` on PATH.

## Harness logins

llm-kit uses the sign-in of the Claude and Codex command-line tools. The one credential that it writes
to disk is a Codex login string that you give it (below).
`llm_kit.adapters.harness_auth` asks each tool who pays: `subscription`, `metered` or `unknown`.
`unknown` counts as spend.

### Claude on a server

1. On a machine with a browser, run `claude setup-token`. It prints a one-year token for a Claude
   subscription and saves nothing.
2. On the server, set `CLAUDE_CODE_OAUTH_TOKEN` to that token from your secret store. Keep it out of
   files that you check in.

llm-kit counts the token as `subscription` only when all of these are true. Otherwise it is
`metered`, and the reason says what llm-kit saw.

- `claude auth status` reports `oauth_token` with `firstParty`.
- `claude auth status --text` names `CLAUDE_CODE_OAUTH_TOKEN` as the auth token.
- That text has no `Anthropic base URL` line, not even one with the first-party URL. So leave
  `ANTHROPIC_BASE_URL` unset.
- That text has no other line than `Proxy` and `Additional CA cert(s)`.
- No variable that routes billing elsewhere is set, and `ANTHROPIC_UNIX_SOCKET` and
  `CLAUDE_CODE_USE_GATEWAY` are unset.

Limits:

- `claude auth status` does not test the token. A wrong or expired one fails at the first call with
  status 401, and the error names `claude setup-token`.
- A `claude --bg` session does not sign in with the environment of the command that launches it. It
  uses the environment of the background service, which the launch that started the service set.
  So the verdict above does not cover the background driver: treat its runs as `metered`. The driver
  does not check this itself.
- The relay's resumed Claude turn receives the token. Its Codex turn does not.
- The status text does not show `ANTHROPIC_CUSTOM_HEADERS`, `ANTHROPIC_UNIX_SOCKET` or
  `CLAUDE_CODE_USE_GATEWAY` when a settings file sets them, and it does not show a base URL from the
  settings of a project directory. Do not set them there on a server.

### Codex on a server

The normal way is to sign in on the server, once:

```bash
CODEX_HOME=<folder on a disk that lasts> codex login --device-auth
```

Codex keeps the login in `auth.json` in that folder and renews it in place. Set the same
`CODEX_HOME` for your program.

When you cannot sign in on the server, export a login on your machine and import it there.

1. On your machine, send the output into your secret store or a file that only you can read:

   ```bash
   (umask 077; llm-kit login codex > codex-login.txt)
   ```

   This signs in to a new login in a temporary `CODEX_HOME`, so it is never a copy of your
   `~/.codex`, and removes that folder. It refuses to write to a terminal. `--device-auth` signs in
   with a code in a browser on another device. The string holds no API key: the command sets
   `OPENAI_API_KEY` to null, so the key that a browser sign-in also gets does not go to the server.
2. On the server, set `LLM_KIT_CODEX_LOGIN` to the string from your secret store, and set
   `CODEX_HOME` to a folder on a disk that lasts. It must not be `~/.codex` or a folder inside it.

llm-kit writes the login to `<CODEX_HOME>/login-<hash of the string>` the first time it starts
Codex, and uses that folder from then on. A new string gets a new folder. llm-kit removes neither.
It refuses a string that is not a ChatGPT subscription login, also one made by hand from your
`~/.codex`: a server needs a login of its own.

- The disk must last. Codex renews the login in its folder. llm-kit can only write the login as it
  was at sign-in again, and Codex may no longer accept that one.
- Make one login for each server.
- Run one process at a time on a server's home.
- llm-kit takes `LLM_KIT_CODEX_LOGIN` out of the environment of the `codex`, `claude` and
  `opencode` processes that it starts itself. Git, job contract commands, scorer commands and Python
  workers keep the variable, because they run your own programs, which may use llm-kit themselves.
- llm-kit's usage readings for Codex and the relay's list of Codex sessions look in `~/.codex`, not
  in the login's folder.

### Codex access tokens

llm-kit counts `CODEX_ACCESS_TOKEN` as spend until it is known who pays for its use. OpenAI offers
access tokens to ChatGPT Business and Enterprise workspaces. These facts would settle it:

1. A statement from OpenAI that use with an access token draws on the usage the plan includes, and
   not on billed credits.
2. The line that `codex login status` prints for a real token. Codex 0.174.0 has the texts
   `Logged in using access token` and `Logged in using personal access token`; llm-kit accepts only
   `Logged in using ChatGPT`, so a token stored with `codex login --with-access-token` is also
   `unknown` if Codex prints one of them.
3. The provider and auth mode that `codex doctor --json --network-only` reports for that token.

## Pictures

`llm-kit image generate` makes one PNG with a model entry that has `output: image`. The entry is an
OpenAI-compatible image server, or the Codex CLI:

```yaml
version: 1
models:
  codex-image:
    harness: codex
    model_family: sol
    effort: low
    output: image
```

```sh
llm-kit image generate --model codex-image --prompt "A red paper kite" --width 1536 --height 1024 --output kite.png
```

A Codex entry uses the login of the Codex CLI. On a ChatGPT login the picture is on the subscription
and has no API cost. With an API key, or when the login cannot be proven, the entry is `metered`, and
the default cost consent refuses it before the run.

`model` or `model_family` names the Codex model that calls the image tool. Codex chooses the image
model. The image tool of Codex takes no size, so the command puts the shape in the prompt: `width`
and `height` in the report are the size that was made, and `requested_width` and `requested_height`
the size that was asked for. `--reference FILE` attaches a reference picture; repeat it for up to 5.
The pictures go to the image tool from the run's conversation, so it needs no file path.
`--seed` is only for an image server, and `--reference` only for Codex. From Python, call
`llm_kit.adapters.image_generation.generate_image()`; it checks no cost.
A picture run is ephemeral: Codex saves no session of it.

The run asks for the `ultrafast` service tier of the entry's model, and sends it only when the model
lists it. `--service-tier` (from Python, `service_tier=`) names another; `none` (`None`) sends none.
A faster tier can use more of the subscription's limit.

### The exact prompt

The model reads the whole prompt and the pictures, and writes one word in the prompt's place. A Codex
`PreToolUse` hook of this package then gives the image tool the exact prompt. When the tool has saved
its picture, a `PostToolUse` hook says which prompt it had, and Codex is ended at once.

A picture is written only when the hook saw the tool run with the exact prompt; otherwise the command
fails, and never keeps a picture made from the one word. The package trusts its own hook for its own
run, by the hash that `codex app-server` reports for it. It bypasses no trust and writes nothing to the
Codex configuration.

The hook runs with the Python that runs llm-kit. Codex starts it in a shell: PowerShell without a
profile on Windows, and your account's shell on macOS and Linux (`zsh -c`, `bash -c`). Text that a
startup file of that shell prints (`~/.zshenv` for zsh) fails the run.

An image entry is never used for text: completions and pipelines refuse it, `models describe` reports
it as `unroutable`, and it is never a review seat.

### What a run can read

The image tool takes file paths, and a prompt can hold the words of your users. So each picture run works
in a temporary folder of its own under a Codex permission profile: codex's tools read that folder and the
system files that Codex needs, write nothing and use no network. A file that the prompt makes the model
name (your users' pictures, another run's folder, a picture in the Codex home) is not read, and the run
makes no picture. Text runs of the Codex backend are not changed.

A picture run also has no tool but the image tool: no shell, web search, connected apps, plugins,
sub-agents, browser, computer use, goals or skills. It reads no user configuration, rules or
project document, so neither your connected apps nor a web search is in reach of a prompt. No hook of
the Codex home or of a project runs; hooks that an administrator manages run as they always do, and a
managed requirement that forbids this package's hook means no picture.

Codex always loads the global `AGENTS.md` of its home, and no setting turns that off; a server home
with only a login has none.

- **Version:** a codex older than 0.174.0 is not run for pictures.
- **Checked:** codex 0.174.0 on macOS. Linux and Windows were not run.
- **Still readable:** system folders. On macOS `/System/Library` frameworks, `/usr/lib`, `/usr/share`,
  `/bin`, `/sbin`, `/etc`, `/var/db` and `/Library/Preferences`; on Linux `/bin`, `/sbin`, `/usr`,
  `/etc`, `/lib`, `/lib64` and `/nix/store`. Keep no private picture there.
- A machine whose managed Codex requirements allow only some permission profiles puts its own in place
  of this one. Do not send it prompts of strangers.

### Why a run made no picture

A failed run exits 1 and gives its reason on stderr:

| The message starts with | When |
|---|---|
| `Your request was rejected by the safety system.` | Codex refused the request for safety |
| `the Codex subscription limit is used up:` | `usage limit`, `quota exceeded`, `insufficient_quota` |
| `too many requests on the Codex subscription:` | `429`, `too many requests`, `rate limit` |
| `codex is not signed in with a ChatGPT subscription.` | `401`, `unauthorized`, `sign in again` |
| `codex made no picture (exit N):` | every other failure; it ends `codex gave no reason` when there is none |

The words of the third column come from codex's log of the failed tool call, which has the image
service's status and body (the run sets `RUST_LOG=off,codex_core::tools::router=error`). When no tool
call failed, they come from the errors and answers of Codex. A file path that the model names is printed
in that log as it is, so a prompt can make it look like more of the log. So when any failed call is not
the image service's (a file the run may not read, for example), the answer is a refusal or
`codex made no picture` with the tool's words: never a spent limit, too many requests or a lost login.
The words of the prompt never decide. A run that made a picture is completed, whatever Codex said.

For a refusal, stdout also holds one line:

```json
{"protocol":1,"kind":"image","status":"declined","endpoint":"codex-image","reason":"Your request was rejected by the safety system. I can't help with that."}
```

Every other failure prints nothing on stdout. A refusal is an error or an answer that holds
`safety system`, `safety_violations`, `moderation_blocked`, `content policy`, or `can't`, `cannot` or
`unable to` followed by `help with` or `assist with`. An image server has no `declined` line. From
Python, `ImageGenerationError.declined` holds the message, else `None`.

### Stopping a run

Send SIGTERM or SIGINT to `llm-kit image generate`. Every process that it started ends, the run's
picture folder and the temporary file are removed, nothing is written to `--output`, and the exit
status is 143 or 130. A signal that comes as the picture moves into place is too late: the picture
stays and the status is 0.

SIGKILL runs no handler, so Codex keeps running. A caller that must force a stop kills the process
group of `llm-kit`, which Codex is in.

Windows ends a process without running its handlers. A Windows caller ends the whole tree with
`taskkill /T /F /PID <id of llm-kit>`. Nothing is then cleaned up: the run's folder under
`%CODEX_HOME%\generated_images` and a `.<output name>.<id>.tmp` file beside `--output` can stay.
`--output` itself is never partly written.

`generate_image()` takes no signal. An exception that leaves it, `KeyboardInterrupt` included, ends
Codex. A program that wants the same on SIGTERM raises an exception from its own handler.

## Consent

The library makes no model calls of its own: the code that uses it does, so the library gates
nothing on a caller's behalf. Every model entry is classified `local`, `subscription` or
`metered` (paid or unverified billing), and the class and the reason for it are reported
(`llm-kit models catalog`, `models describe`, and protocol 2 responses). A protocol 2
request that does not opt in reports a `claude` or `codex` entry's class as `null`, because the
authentication probe that decides it runs only for an opted-in request.

### User usage overrides

`describe()`, `Reselector` and `discover_seats()` read the user's usage policy on each selection.
The file is `$XDG_CONFIG_HOME/llm-kit/model-overrides.yaml`, or `~/.config/llm-kit/model-overrides.yaml` by default.
`LLM_KIT_MODEL_OVERRIDES_FILE` replaces that path.
A missing file applies no overrides. Reads create nothing.

```yaml
schema_version: 1
harnesses:
  claude: {reserve: 40}
models:
  luna: {reserve: 0}
  opus: {disabled: true}
```

Harness fields apply first. Model fields replace them individually.
Disabled entries receive no probe and cannot be the default.
`reserve` is a number from 0 to 100 (default 0), set here as a preference for Codex over Claude. For example, with `claude: {reserve: 40}`, an otherwise eligible Claude entry with positive balance remains available as fallback when Codex is out of quota.
Unknown keys (the removed `reset_mode` included), non-mapping scopes, duplicate keys, a non-boolean `disabled` and a `reserve` outside 0 to 100 raise an error that names the file and field.
Projects cannot supply this user policy.

`llm-kit models overrides` prints the path, configured fields and resolved policy as JSON, without probes.
`models describe`, `models usage` and `models seats` apply the effective reserve and show it in text and JSON.
The describe JSON includes per-entry `reserve` and `disabled`, and, when a reserve is set, the actual `remaining` and `window_remaining`.
Seats include a per-seat `reserve` and a separate `disabled` list.
See [the usage override contract](../../docs/reference/llm-kit-formats.md#user-usage-overrides-llm-kitmodel-overridesv1) for pacing, ordering, eligibility, cache compatibility and the schema.

The optional consent layer applies a policy you configure only when you
opt in, and you may build your own policy instead. To opt in, pass `--consent [--consent-scope NAME]` to
`llm-kit models describe`, send `"consent": true` or `"consent": {"scope": "NAME"}` in a
protocol 2 request, or call `llm_kit.registry.consent.policy(scope=None)`. To apply your own
filter instead, pass `--allow local,subscription` (not combinable with `--consent`).

With the layer applied and no file, `local` and `subscription` are on and `metered` is off.
One file, `$XDG_CONFIG_HOME/llm-kit/consent.json` (`~/.config/llm-kit/consent.json` by
default; `LLM_KIT_CONSENT_FILE` overrides), holds the global policy and optional named scopes.
A scope overrides the global default for the classes it states, in either direction (a scope `on` over a global `off` allows that class for the scope only); a class the scope omits inherits the global value.

```
llm-kit consent show [--scope NAME] [--json]
llm-kit consent set [--scope NAME] --local|--subscription|--metered on|off
```

The same file holds the connection approvals, which always apply. A project model file
(`.llm-kit/models.yaml`) may connect an endpoint this machine does not know, with the name of
the environment variable that holds its key. Because that file is repository content, a call
sends the key only when the base URL is https (or plain http to a literal loopback address),
no endpoint of this machine sends that key variable to another host, and you have approved
exactly that endpoint name, host and key variable. The refusal prints the command:

```
llm-kit consent connection on|off --endpoint NAME --host HOST --key-env VAR
```

A keyless connection (`key_env: null`) needs no approval. The rules are in
`docs/reference/llm-kit-formats.md`, "Approval of a connection that sends a key".

## Adapter names

The adapter for every non-harness entry is the OpenAI-compatible HTTP completion, and its name
is `openai-compat`. OpenRouter is one endpoint it serves, not its name. `llm-kit models`,
`llm-kit models catalog`, `llm-kit invoke` results, ledger events and the capability table
(`llm_kit.adapters.capabilities.adapter_capabilities()`) report `openai-compat`. The
`openrouter` registry entry, openrouter.ai URLs and `llm-kit account` keep their names.

Since 1.17.0: before it the adapter was named
`openrouter`. The old name is still read: a capability table, constructor table or catalog
`modes_by_adapter` keyed by `openrouter` serves `openai-compat`; a `BackendSpec` that says
`backend="openrouter"` builds the same backend; job-ledger and pipeline-run rows that store
`openrouter` read back as `openai-compat`. New writes use `openai-compat`. The response-cache
key is unchanged, so a stored cache keeps hitting. A custom `BackendFactory` should accept
both spellings. The Python names `OpenRouterBackend` (in `llm_kit.adapters.backends`,
`llm_kit.pipeline.runtime` and `llm_kit.pipeline.runtime.backends`) and
`OPENROUTER_CAPABILITIES` are deprecated aliases of `OpenAICompatBackend` and
`OPENAI_COMPAT_CAPABILITIES` that warn on use and are removable after 1.19.0.

## Output cap

A model row of the project model file (`.llm-kit/models.yaml`) may declare `max_output_tokens`
(a positive integer; `llm-kit models catalog` shows it). A protocol 2 call to an OpenAI-compatible
row sends, in order: the request's `max_tokens`, the row's `max_output_tokens`, the row's
`request_defaults.extras.max_tokens`, then on openrouter.ai no cap (the model's full allowance)
and on other endpoints 4096. Explicit values are never clamped. When a call fails after the
provider answered, the protocol 2 `error.finish_reason` is the provider's raw stop string;
`"length"` means the cap ended the answer. Full statement: `completion-seam-contract.md` in the
plugin references.

## Effort style `reasoning-object`

An endpoint (or a front-door `routing`) may opt in with `effort_style: reasoning-object`
to send an effort as the OpenRouter `reasoning` object. The default `top-level` style and
every other style are unchanged; nothing selects the new style implicitly.

- A typed effort `low|medium|high|minimal|xhigh|max` sends `{"reasoning": {"effort": value}}`;
  `none` sends `{"reasoning": {"enabled": false}}`. An effort outside that vocabulary is refused
  before any request. A typed effort of `None` sends nothing. An exact-model menu
  (`llm-kit models catalog`) can still narrow what a model accepts.
- A caller `extras["reasoning"]` wins as a whole over the typed effort. A mapping is sent
  intact (`exclude`, `max_tokens` and other members included, and it is copied, not mutated);
  `None` sends no `reasoning` at all; any other value, or a mapping beside a non-null
  `reasoning_effort` (top-level or in `chat_template_kwargs`), is refused before any request.
  This holds even when the typed effort is `None`.
- The front door treats an incoming `reasoning` object as opaque and forwards it intact. An
  incoming scalar `reasoning_effort` (top-level or in `chat_template_kwargs`) is translated to the
  nested object. A malformed object or a scalar beside an object returns HTTP 400.
- A project-file row on such an endpoint may not default `request_defaults.extras.reasoning`.

MiMo (`xiaomi/mimo-v2.6-pro`) exposes only the measured `none` control on a
`reasoning-object` endpoint. Other styles expose an empty menu for that model.
A live Novita probe on 2026-10-24 used the same prompt and a 4096-token cap.
`reasoning.enabled=false` returned 0 reasoning tokens. `reasoning.enabled=true` returned 596.
This evidence establishes an off switch. It does not establish positive effort levels.
A typed effort of `None` omits the control and retains the provider's default behavior.

## Upgrading to 1.21

Machines that ran `llm-kit relay peer export` before 1.21 must run
`llm-kit relay rotate-credentials`. The hub and its peers upgrade together:
the mailbox moves to schema v2 and the peer export format moves to /2.

## Front door: sized names

A `frontdoor: true` registry entry may carry `frontdoor_group` (the routing group its `model`
name stands for) and a `context_window`, the largest request a caller of that name may send.
The front door routes that name only to tiers whose `context_window` holds it, answers HTTP 400
when no tier does (naming the largest size the group holds), and lists the sized names in
`/v1/models`. A plain group name keeps its meaning: with a front-door entry for it, that
entry's window; without one, no size filter. A tier with `routing.size_only: true` is used only
when no ordinary tier holds the size, never as busy-spill (for a tier that costs a model swap).
Spill on a busy tier is immediate, as before. The access log records `requested` and `size`.

## Front door: model preference lists

A request whose `model` is a comma-separated list of door names (`"qwen3.8-flash-next,qwen3.8"`)
may be served by any of them, in that order of preference. Every name must be known (404) and
none empty (400); a single name routes exactly as before. Deployments that share a `base_url`
are treated as one swapper (such as llama-swap) that holds one model at a time. For each such
host serving more than one listed name, the door picks one: when the host is busy with a listed
model (it has requests in flight through the door), that model, so the request costs no swap;
when the host is idle, the listed model its swapper reports loaded or loading (llama-swap's
`GET /running`, asked with a 1 s bound; it reads state and loads nothing), which also costs no
swap; else the first listed name's model, which the swapper may swap in. A host that does not
answer `/running` in llama-swap's shape gets the first listed name's model. A list never
refuses a request because a model is not loaded. When
several listed models are in flight on one host (one is queued behind a swap), the one in
flight longest keeps the host. The chosen model takes the host's first place in the walk; the
host's other listed models stand by right after it. A standby serves only when the chosen model
fails for this request, never because the chosen model is full (that would swap a busy host),
so a failure stays on local hardware before the walk reaches a later tier.

A list also steers by size. The door estimates the request's tokens on the high side (the
serialized `messages` and `tools` at 3 characters per token, plus `max_completion_tokens` or
`max_tokens`) and drops each deployment whose `context_window` is smaller, before choosing; a
name left with no deployment is skipped. So `"fast-64k,big-240k"` sends a small request to the
first name and a large one to the second. The estimate never refuses a request: when it would
leave nothing, the list routes unsteered and the servers judge the size. Other hosts keep their places, in list order and then tier order. "Busy" counts only
requests that pass through the door; a direct call to the swapper is not seen. The access log's
`group` and `size` are the serving deployment's; `requested` is the list as sent.

A registry entry can carry the list: `frontdoor: true` with `model: "qwen3.8-flash-next,qwen3.8-64k"`.
The door ignores it as a name of its own (it is not a group) and serves the list it sends;
`frontdoor_group_members` expands it into each listed name's members, so a client that falls
through past the door reaches the same deployments. Its cost class is `local` only when every
deployment of every listed name is unmetered and self-owned; a list that names no paid
deployment therefore never reaches one.

## Upgrading to 1.23

The mailbox moves to schema v3, and a 1.22 relay cannot read it. Remote resume is
off until `relay.yaml` sets `resume.enabled: true`.

## Windows fixes in 1.24

`relay serve` and `relay hub` also stop gracefully on Ctrl+Break (`SIGBREAK`); the mailbox database is
created with the owner-plus-SYSTEM protected ACL; Codex writer locks are probed by exclusive open (a
`psutil.open_files` scan took about half a minute); graph files refuse rooted and drive paths on every
platform; the graph store serializes concurrent writes of one value.

## Windows fixes in 1.24.1

Graph content stores and run records no longer fail with `PermissionError` on Windows when several
processes or threads write or read one file at once. A content-addressed write that cannot replace a file
another handle holds open accepts identical bytes already in place (different bytes raise `StoreError`);
reads and run-record replaces wait a bounded time (about 2 seconds) for a sharing violation to clear.
POSIX behavior is unchanged.

## Shared file formats in 1.25

The project model file, its personal layer and the prompt file each have a format id and a JSON
Schema in `llm_kit.schema.formats` (`load_schema`). `project_models.validate_portable_document` checks a
project model file without the machine's endpoint registry. `graph.prompt.read_prompt_file` returns
a prompt file's header, body, slots and body SHA-256. Every reader removes one leading byte order
mark and reads CRLF and CR as LF. The contract is `docs/reference/llm-kit-formats.md` in the source
repository, and so is the example `packages/katsoft-llm-kit/examples/validate_and_render.py`.
Changes are in `CHANGELOG.md` beside this README.

## Run records and run stores in 1.26

`llm_kit.runs` keeps model runs in one format (`llm-kit.run-record/v1`: one attempt of one case on
one model selection; a comparison is the records that share a group id) and one store: write-once
started and result events, content-addressed blobs, a content-class policy (`synthetic`, `internal`,
`sensitive`) and a derived metadata index that is never committed. The store checks a whole batch
(validity, policy, blob completeness) before it writes anything. Writers in other languages write a
`llm-kit.run-import/v1` JSON Lines file and run `llm-kit runs import`. The CLI is
`llm-kit runs init|import|list|show|reindex`; the store is `--store DIR` or `LLM_KIT_RUN_STORE`.
The contract is `docs/reference/llm-kit-runs.md` and `docs/reference/llm-kit-formats.md` in the
source repository; the example is `packages/katsoft-llm-kit/examples/record_runs.py`.

## Graph pages

`llm-kit graph render` writes one self-contained HTML page that draws graph files: every graph in the project config with a graph browser, or the graphs you name. By default a model (`haiku`, under the consent scope `graph-labels`) also writes a title and description for each node, a text for each read and a gloss for each input and output, drawn as inferred text that a Labels button in the page hides; it sends the graph definitions and the first 40 lines of each prompt file to the model's provider, caches the answers outside the project, and `--no-labels` skips it all. See `docs/reference/llm-kit-graph.md` ("Render") in the source repository. The page bundles elkjs 0.12.1 (https://github.com/kieler/elkjs), the JavaScript build of the Eclipse Layout Kernel, under the Eclipse Public License 2.0; its licence text ships as `llm_kit/graph/render/vendor/elkjs-LICENSE.md`. The file `llm_kit/graph/render/vendor/elk.bundled.js` is the unmodified `lib/elk.bundled.js` of the npm package `elkjs@0.12.1`.

## Source

The source lives in the katsoft-libs repository (`packages/katsoft-llm-kit/src/llm_kit`).
Releases are tagged `katsoft-llm-kit-v<version>` in the repository named by the
`Source` project URL.

## Protocol 2 workspace requests

Protocol 2 accepts optional `images`, `codex_config` and `watch_files` fields.
`images` is a list of relative paths to existing regular files without symlink
components. Codex attaches them to the initial prompt with `-i`; adapters without
image input refuse the request. In workspace mode paths are relative to
`working_dir`; in completion mode they are relative to `project_root`.

`codex_config` is a closed object. It accepts
`"shell_environment_policy.inherit": "none"` or `"core"`, and
`"approval_policy": "never"`. Each field is optional, and omitted fields emit
no configuration override. Request values override the matching row default in
`request_defaults.extras.codex_config`. Every Codex protocol 2 call requires the effective sandbox to be
`read-only` or `workspace-write`. Other keys and values are refused; callers cannot pass raw `-c` text through the request.

`watch_files` is an optional, non-empty list of normalized relative POSIX paths
in workspace mode. The receipt hashes the union of this list and `expect_files`
by direct file lookup. The result reports `manifest.scope: "watch"` and the
paths it checked. This scope does not detect writes to unlisted files. Deletions
are not reported in either `all` or `watch` scope. Omitting `watch_files` keeps
the full-tree receipt and reports `manifest.scope: "all"`.

Keep `.llm-kit/models.yaml` in the consumer's own worktree, set
`project_root` to that worktree, and use `watch_files` for a focused receipt.
For isolated work, prepare a separate project root with its own model file and
endpoint configuration, then point the request at that root. For example:

```json
{
  "protocol": 2,
  "project_root": "scratch-run",
  "file": ".llm-kit/models.yaml",
  "model": "writer",
  "prompt": "Create the requested files",
  "mode": "workspace",
  "working_dir": ".",
  "watch_files": ["result.md"]
}
```

`working_dir` must be the project root or an existing descendant directory,
with no symlink components. The library does not add an external writable
directory to Codex.
