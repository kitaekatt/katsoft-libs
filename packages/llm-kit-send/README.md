# @katsoft/llm-kit-send

Sends OpenAI-compatible chat-completions calls (OpenRouter, Moonshot, a local llama.cpp or vLLM server, any host with
the same wire): plain or streamed, with stream limits, one fallback before the first output, a reasoning-off retry,
retries while the host is busy, a backup key, call records with costs and a call ledger that records every paid call
before it is sent. Sends picture, voice and video requests to
media hosts (OpenAI-compatible images, Venice, Ideogram, fal, Sunra, ElevenLabs), downloads their result links, and
runs a fallback chain of hosts read from a `llm-kit.fallback-chain/v1` file. Makes pictures on a Codex (ChatGPT
subscription) login behind the same images call. Keeps an optional reply cache on the
non-stream calls: a stored refusal, or a stored success of a temperature-0 chat call, answers the same wire request
again with no send.

The package sends the body you give it, byte for byte (through your `encode`). It does not choose models or build
prompts. To build a body from an llm-kit model file, use `@katsoft/llm-kit-config`.

Node 24 or later. No runtime dependency. The Codex route fits pictures with `sharp`, an optional peer dependency.

```sh
npm install @katsoft/llm-kit-send
```

## A streamed call with limits and a fallback

```js
import { sendChat, withFallback } from "@katsoft/llm-kit-send";

const url = "https://openrouter.ai/api/v1/chat/completions";
const key = process.env.OPENROUTER_API_KEY;
const messages = [{ role: "user", content: "Say hello." }];
const limits = { firstMs: 20_000, gapMs: 15_000 };
let emitted = false;
const onDelta = (text) => { emitted = true; process.stdout.write(text); };

const answer = await withFallback(
  () => sendChat({ url, key, body: { model: "primary/model", messages, stream: true } }, { limits, onDelta }),
  () => sendChat({ url, key, body: { model: "backup/model", messages, stream: true } }, { limits, onDelta }),
  { emitted: () => emitted },
);
console.log(answer.usage);
```

- `limits.firstMs`: the longest wait for the first real output; the wait for the response headers counts.
- `limits.gapMs`: the longest silence after the first output.
- `limits.pace`: an optional floor, `{windowMs, minCharsPerS}`.
- Real output is content, thinking (`reasoning`, `reasoning_content`, `reasoning_details`) and tool call names or
  arguments. A comment line (`: PROCESSING`) or a role-only chunk is not.
- On a limit the request is aborted before the error is thrown, so two models never run and bill at once.

## A body from an llm-kit model file

```js
import { chatFields, loadRegistry, resolveRequest } from "@katsoft/llm-kit-config";
import { sendChat } from "@katsoft/llm-kit-send";

// Your application owns the host and the key. The model file does not.
const url = "https://llm.example.com/v1/chat/completions";
const key = process.env.LLM_API_KEY;

const registry = loadRegistry(".llm-kit/models.yaml");
const request = resolveRequest(registry, "summary.write");
const messages = [{ role: "user", content: "Summarize this text." }];
const body = { model: request.wire_model, messages, ...chatFields(request) };
const answer = await sendChat({ url, key, body });
```

The model file is untrusted repository content. It can name any host in `base_url`, any environment variable in
`key_env` and any wire field in `extras`. Do not send a credential to a `base_url` read from it, or read a key from a
`key_env` named in it, unless your own approval rule allows that exact host and variable. The rules are in
[The file is untrusted](../llm-kit-config/README.md#the-file-is-untrusted) in the `@katsoft/llm-kit-config` README (on
npm the link may not resolve; find that section in the package's own README).

## Errors

Every failure is a `SendError` with a `kind`: `http`, `network`, `body`, `no_first_token`, `stalled`, `slow`,
`stream_error`, `incomplete` or `aborted`. It carries the HTTP `status`, the provider's `code` and `providerMessage`
(clipped), the serving host (`provider`), the upstream host's short `reason` and the parsed error `payload`. It never
holds prompt or reply text. `fallback` is true when one try on another model is worth it (a 5xx, 404, 408 or 429, a
400 "Provider returned error", and every stream, network and body failure).

## Media hosts

Each transport sends one request (or one queue job) with the body you give it and returns what you need to record the
call: the status, whether the host delivered, the cost it reported. You decide what an answer means.

| Name | Purpose |
|---|---|
| `postImages` | POST to an OpenAI-compatible images endpoint: `{ok, status, image, link, usage, cost}` or the failure. |
| `postVenice`, `isVeniceViolation` | The raw response of a Venice image request, and its content-violation header. |
| `ideogramEdit` | POST your form to Ideogram's precise edit: the first result or the reject reason. |
| `postFal` | The raw response of a synchronous fal run. |
| `falQueue` | A fal queue job (submit, poll, result) with your refusal rule; a failure keeps its stage and `completed`. |
| `sunraQueue` | A Sunra queue job; a failure keeps its stage, code and `completed`. |
| `elevenLabsRequest`, `elevenLabsError` | The raw response of an ElevenLabs request, and the code and detail of its error body. |
| `fetchFile` | Download a result link with no key, with an optional size limit. |

Base URLs: `VENICE_URL`, `IDEOGRAM_URL`, `FAL_RUN_URL`, `FAL_QUEUE_URL`, `SUNRA_QUEUE_URL`, `ELEVENLABS_URL`. Each
host transport takes an optional `baseUrl`.

```js
import { fetchFile, postImages } from "@katsoft/llm-kit-send";

const picture = await postImages({ url: "https://openrouter.ai/api/v1/images", key, body: { model, prompt } });
const bytes = picture.ok && picture.link ? await fetchFile(picture.link, { maxBytes: 20_000_000 }) : null;
```

## Pictures on a Codex subscription

`withCodexImages(next)` is a fetch that answers a POST to `CODEX_IMAGES_URL` with one run of the Codex CLI's image
tool, on the ChatGPT subscription the CLI is signed in to. It gives every other request to `next`. So `postImages` does
not change: a paid images host and Codex differ only in the URL and the key, and both have the same ledger, reply cache,
abort rules and `ImagesAnswer`. Which route a call takes is your configuration:

```js
import { CODEX_IMAGES_URL, postImages, withCodexImages } from "@katsoft/llm-kit-send";

const routes = {
  openrouter: { url: "https://openrouter.ai/api/v1/images", key: process.env.OPENROUTER_API_KEY },
  codex: { url: CODEX_IMAGES_URL, key: "" },
};
const route = routes[process.env.IMAGE_ROUTE];          // set for each environment
const imagesFetch = withCodexImages(fetch);             // once: it keeps one queue for each Codex home

const body = { model: "openai/gpt-image-2", prompt: "A red kite.", size: "1024x1536", quality: "low" };
const picture = await postImages({ ...route, body }, { fetch: imagesFetch });
```

Options: `executable` (else `LLM_KIT_CODEX_EXECUTABLE`, else `codex` on PATH, else the one of the Mac's ChatGPT app),
`home` (else `CODEX_HOME`, else `~/.codex`), `login` (see the next section), `model`, `serviceTier`, `effort`
(default `"low"`), `atOnce` (default 3 for each home in the process; the others wait), `timeoutMs` (default 300000, the
wait in line included) and `env`.

- `model` is the Codex model that hands the request to the image tool, not the image model. A family name (`"sol"`, the
  default) is the newest model of that family that this Codex offers; a full slug (`"gpt-6.2-sol"`) is that model. With
  no `model` option and no Sol on offer, Codex's own default runs.
- `serviceTier` is that model's service tier: `"ultrafast"` by default, sent only when the model lists it. `null` sends
  none. A faster tier can use more of the subscription's limit.
- Codex itself says what it offers: the package asks `codex app-server`, which starts no model, once an hour in a
  process.

- The body is the images API's. `prompt`, `size` (`"WIDTHxHEIGHT"`), `output_format` (`png`, `jpeg`, `webp`),
  `input_references` and `markup` (pictures in data URLs) work. `n` may only be 1. Any other field is refused.
- `model`, `quality` and `moderation` have no effect on Codex. The answer names the sent ones in
  `payload.not_applied`. The cost is 0.
- With `size`, the picture has exactly that size: scaled to cover it, the rest cut evenly. Without it the picture stays
  as Codex made it.
- Codex takes five pictures. With more (the overlay counts), the last references before the overlay are joined into one
  row, and the prompt says which part is which. The first reference stays the edit target. The overlay goes last, scaled
  to the first reference's size.
- Fitting, converting, the overlay and the row need `sharp` (`npm install sharp`). Without it such a request is a 502
  that names the package, and Codex does not run.
- A failure has OpenRouter's shape, `{error: {code, message, metadata: {provider_name: "Codex"}}}`:

| Status | Code | Meaning |
|---|---|---|
| 400 | `invalid_request` | The body cannot be answered. Nothing was started. |
| 400 | `moderation_blocked` | The run said the request was refused for safety. The message starts as OpenAI's does. |
| 401 | `codex_login` | No codex program, one older than 0.174.0, or no ChatGPT subscription login. Any other login is refused: it would be billed. |
| 429 | `rate_limit_exceeded` | Too many requests at once. |
| 429 | `codex_quota` | The subscription's limit is used up. |
| 502 | `codex_failed` | Any other failure. |
| 504 | `codex_timeout` | The time limit. |

The code of a failed image call comes from what the image tool answered, which Codex logs, and not from what its model
says of it: that model can lose a tool's error and answer only `undefined`. So each run has Codex log its failed tool
calls, and nothing else, to its stderr (`RUST_LOG`); the line holds the image service's status and body.

A file path that the model names is printed as it is, so a prompt can make it look like more of that log. So when any
failed call is not the image service's (a file the run may not read, for example), the answer is 400 for a refusal and
otherwise 502 with the tool's words: never a spent limit, too many requests or a lost login.

To keep refusals of this route in the reply cache, add `CODEX_IMAGES_URL` to the cache's `hosts`.

Codex runs in an empty temporary folder, with its shell tool, web search, apps, plugins, sub-agents and skills turned
off, with no user configuration or project document and no hook but this package's, and it saves no session. It gets no
key or token of your process. Only this run's picture folder is read, and it is removed.

Codex always loads the global `AGENTS.md` of its home, and no setting turns that off; a server home with only a login
has none.

### The exact prompt, and no hook but one

The model reads the whole prompt and the pictures, and writes one word in the prompt's place. A Codex `PreToolUse` hook
of this package then gives the image tool the exact prompt, so nothing is retyped and nothing is changed. When the
tool has saved its picture, a `PostToolUse` hook says which prompt it had, and Codex is ended at once: the model's last
word adds nothing.

- A picture is returned only when the hook saw the tool run with the exact prompt. Otherwise the answer is 502
  `codex_failed`, never a picture made from the one word.
- The package trusts its own hook for its own run, by the hash that Codex reports for it. It does not use
  `--dangerously-bypass-hook-trust` and writes nothing to your Codex configuration. A hook of the Codex home or of a
  project does not run, also one that you trusted.
- Hooks that an administrator manages (the system's, a device profile's, managed requirements) run as they always do. A
  managed requirement that forbids this hook means no picture.
- The hook is this package's `dist/codex-hook.js`, run with the Node that runs your process; a bundle must keep that
  file beside the others. It reads and writes only the run's own folder.
- Codex starts a hook in a shell: PowerShell without a profile on Windows, and your account's shell on macOS and Linux
  (`zsh -c`, `bash -c`). Text that a startup file of that shell prints (`~/.zshenv` for zsh) fails the run.

### What a run can read

The image tool takes file paths, and a prompt can hold the words of your users. So each run has a Codex permission
profile: its tools read the run's own temporary folder and the system files that Codex needs, write nothing and use no
network. A file that the prompt makes the model name (your users' pictures, another run's folder, another run's picture
in the Codex home) is not read, and the run makes no picture.

- **Checked:** codex 0.174.0 with a stand-in for the model service (`test/real-codex.test.mjs` in this package's
  repository), in CI on Linux, in a container and on Windows, and by hand on macOS. On each, pictures and references were
  made, and no file outside the run was read.
- **macOS, and Linux on Ubuntu 26.04:** Codex's sandbox starts. The run's own folder is read; other files are not.
- **Linux in a container with Docker's default limits:** the sandbox cannot start, because it gets no user namespaces.
  Codex then reads no file by path, not even one of the run's own folder.
- **Windows:** Codex's unelevated sandbox cannot limit reads, so Codex reads no file by path.
- The attached pictures need no read: the model is told to hand them to the tool from the conversation. Where Codex reads
  no file by path, a model that names a reference by its path all the same makes no picture (502).
- **Still readable:** system folders. On macOS `/System/Library` frameworks, `/usr/lib`, `/usr/share`, `/bin`, `/sbin`,
  `/etc`, `/var/db` and `/Library/Preferences`; on Linux `/bin`, `/sbin`, `/usr`, `/etc`, `/lib`, `/lib64` and
  `/nix/store`. Keep no private picture there (`/usr/src/app`, the folder of some container images, is in `/usr`).
- **Version:** an older codex than 0.174.0 is not run.
- A machine whose managed Codex requirements allow only some permission profiles puts its own in place of this one. Do
  not send it prompts of strangers.

An abort ends Codex and every process below it. So does the exit of your process. The package installs no signal
handler, and a signal that only your process gets ends it with no exit: turn such a signal into an exit, or into an
abort of your calls.

```js
import { constants } from "node:os";

for (const signal of ["SIGINT", "SIGTERM"]) process.once(signal, () => process.exit(128 + constants.signals[signal]));
```

## Codex on a server

The server needs the Codex CLI (`npm install -g @openai/codex`; the npm package has programs for Linux, macOS and
Windows), `sharp` when pictures are fitted, and a Codex home on a disk that lasts and that Codex can write. A project may
have `@openai/codex` as a dependency instead: its program is `node_modules/.bin/codex`, on PATH under `npm run`;
otherwise name it with `executable` or `LLM_KIT_CODEX_EXECUTABLE`. Each server has its own login and its own home. There are two ways to give it a login.

**Sign in on the server.** This is the normal way:

```sh
mkdir -p /data/codex
CODEX_HOME=/data/codex codex login --device-auth
```

Then run your application with `CODEX_HOME=/data/codex` (or the `home` option).

**Import a credential**, for a server where nobody can sign in. Make it on your machine with `llm-kit login codex`,
from the Python package katsoft-llm-kit (2.4.0 or newer):

```sh
(umask 077; llm-kit login codex > codex-login.txt)
```

It signs in to a new login of its own (`--device-auth` for a browser on another device) and writes one string,
`codex-login-1.` and the unpadded base64url form of that login's `auth.json`, the format `llm-kit.codex-login/v1`. A
string made from a login that is in use does not work for long: Codex renews the tokens of a login, and a renewal ends
the old ones for every other copy. A string that holds an API key is refused: that key would be billed, and it is how a
copy of someone's everyday `auth.json` looks. (A home where a person signed in, key beside the tokens, stays a good
login.) Keep the string as a secret. On the server set it as `LLM_KIT_CODEX_LOGIN` (or give the `login` option) and
name a home (`CODEX_HOME` or `home`) that is not `~/.codex` or inside it.

- `withCodexImages` reads the credential once. It goes into `<home>/login-<hash of the credential>/auth.json`, readable
  by its owner only, before the first login check. A folder that is there is used as it is, because Codex may have
  renewed the login in it. Nothing is replaced or removed, so a new credential gets a new folder.
- The credential reaches no child process, message, log or ledger record. Take it out of your process's environment
  after the call (`delete process.env.LLM_KIT_CODEX_LOGIN`), so that nothing else you start gets it.
- The disk must last. On a disk that is emptied, the credential's first login comes back, which Codex has already
  renewed, and it no longer works.
- One process uses such a home at a time.
- A login that no longer works is a 401. Sign in again on the server (the message names the folder), or import a new
  credential.

On a server too, `model`, `quality` and `moderation` have no effect, the cost is 0, and the limits are those of the one
subscription: `atOnce` is for one process.

## Fallback chains as data

A `llm-kit.fallback-chain/v1` file lists the hosts of a chain in order, the failure classes that move on (`no_key`
skips a host with no key), and the same model's endpoint and input on each host. `readFallbackChains` checks a parsed
file (`ChainFormatError` names the place); `mapInput` builds one host's input from another's; `runChain` runs the
steps with your attempt function. The format and its rules: `docs/reference/llm-kit-formats.md` in the source
repository; the Python reader is `llm_kit.registry.fallback_chains` in katsoft-llm-kit.

```js
const chains = readFallbackChains(JSON.parse(readFileSync("fallback-chains.json", "utf8")));
const result = await runChain(chains.chains.speech.steps, {
  hasKey: (host) => Boolean(keys[host]),
  attempt: async (step, { previous }) => trySpeech(step.host, previous),   // {ok: true, value} or {ok: false, failure}
});
```

## The reply cache

Every non-stream call takes a `cache` option: your store (bound to one owner), a non-secret account label, the hosts
that may be cached, and, on the parsed transports (`sendChat`, `sendWithRetries`, `postImages`, `ideogramEdit`),
`classify`, your reading of the parsed result as `"refusal"`, `"success"` or `null`. The key (`stepKey`,
`llm-kit.reply-key/v1`) is the request as sent: one added space is a new request; secrets, attribution headers and the
multipart boundary are not part of it. The rules:

- A stored refusal always replays: nothing is sent, the stored answer is read by the same code, and the result says
  `replayed: true` (cost 0, no usage). `freshCheck: true` (a deliberate second look) still replays a refusal.
- A success is stored and replayed only for a deterministic request: a chat transport whose sent body has
  `temperature` exactly 0, and not `freshCheck`. A picture is never deterministic.
- Only complete answers whose body parsed are stored, never a busy answer (408, 429, 5xx), a network failure, an abort
  or a body over `maxBytes`.
- A store failure is `ReplyCacheError`: never retried, never a fallback, never read as no answer. `onPutError` turns a
  failed write into a report and the normal answer.

The raw transports (`postChat`, `postVenice`) give a `CachedResponse`: read the response as usual, then call
`settle(verdict)` (`{headersOnly: true}` for a refusal stated in the headers). Stored entries have the format
`llm-kit.reply-entry/v1` (`readEntry`); the Python reader is `llm_kit.registry.reply_cache` in katsoft-llm-kit.

```js
const cache = { store, account: "router:main", hosts: ["https://openrouter.ai/api/v1/"],
  classify: (answer) => (answer.ok === false && answer.status === 400 ? "refusal" : null) };
const answer = await postImages({ url, key, body }, { cache });   // the same refused body again sends nothing
```

## The call ledger

Every call that can be billed is told to one sink per process: `begin` before the first byte of the request leaves, `end`
when the call ends. An app installs the sink once (`setCallLedger`) and keeps its own cost table, report or guard on the
records. The records have the format `llm-kit.paid-call/v1` (`PAID_CALL_FORMAT`; the schema and shared cases are in
katsoft-llm-kit). They never hold prompt or reply text, a query string or a key.

```js
import { requireCallLedger, sendChat, setCallLedger } from "@katsoft/llm-kit-send";

setCallLedger({
  begin: (record) => table.insert({ id: record.id, model: record.model, ...myContext.get() }), // runs in your async context
  end: (record) => table.update(record.id, { ok: record.ok, cost: record.cost, generation: record.generationId }),
});
requireCallLedger(true); // or LLM_KIT_CALL_LEDGER=required: a call with no sink throws CallLedgerError before it sends
const answer = await sendChat(call, { labels: { workflow: "story", unit: 3 } }); // answer.callId, answer.generationId
```

- `begin` runs synchronously, after `encode`, `beforeSend` and a cache miss, in the caller's async context, so the sink
  can read your own context (a player, a request). It has the transport, method, host, path (no query), model, `stream`,
  `attempt`, `startedAt` and your `labels` (a `labels` option of every transport: string, finite number or `null`
  values).
- `end` has `ok`, `status`, `errorKind`, `aborted`, `replayed`, the served model and host, the provider's
  `generationId`, the raw `usage`, the token counts and the reported `cost`. It runs once for each `begin`.
- One call for each HTTP send: a retry of `sendWithRetries` and the reasoning-off retry of `sendChat` are each a call
  (`attempt`). A stream ends in a `finally` with the chunk id as `generationId`, also when it stalled or was cut;
  `ChatAnswer` and `SendError` carry `callId` and `generationId`, so a cut call's cost can be looked up later. A queue job
  (`falQueue`, `sunraQueue`) is one call from submit to result; the polls run inside it and are not recorded.
- `postChat`, `postVenice`, `postFal` and `elevenLabsRequest` return the raw response, so their call ends when the body is
  read to its end, fails or is cancelled. The body passes through a bounded tap: the same status, headers and chunks,
  read only as you read, and its usage and generation id are read from the bytes that pass (a JSON body up to 1 MiB). A
  body you never read leaves the call open: count such calls in your report.
- A stored answer of the reply cache is a call with `replayed: true`, cost 0 and no usage; nothing was sent. A GET,
  a DELETE and `fetchFile` are not recorded.
- `activeCall()` is the id of the call the code runs in, also with no sink. A guard on `globalThis.fetch` uses it: a
  request to a paid host with no active call bypassed this package.
- With no sink the call goes on and the process gets one warning, code `LLMKIT_NO_CALL_LEDGER`. A sink that throws, or
  returns a rejected promise, is reported as a warning (`LLMKIT_CALL_LEDGER_SINK_ERROR`) and the call goes on.

## Other parts

| Name | Purpose |
|---|---|
| `postChat` | The raw POST: the untouched response of any status. |
| `sendWithRetries` | A plain call with retries while the host is busy (429, 5xx, no answer), one deadline, one `CallRecord` per try. |
| `retryWait`, `pause`, `isTransient` | The wait with jitter and Retry-After within a budget, an abortable pause, the busy statuses. |
| `withBackupKey`, `isKeyLimit` | A fetch wrapper that resends once with a backup key when the host refuses the main key for its limit. |
| `usageCost`, `tokenCost` | The cost the host reported, or one from a per-token price. |
| `upstreamReason` | The upstream host's short reason from OpenRouter's `metadata.raw`. |

Options that hold your rules: `encode` (rewrite the body for an endpoint, for example a privacy field), `beforeSend`
(refuse a call before any byte leaves), `reasoningRetry` (the budget when a host will not turn reasoning off).

Examples that run with plain `node` and no network: `examples/`.

## License

MIT
