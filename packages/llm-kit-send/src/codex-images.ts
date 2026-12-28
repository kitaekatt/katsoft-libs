// Pictures on a Codex (ChatGPT subscription) login, behind the images API: a fetch that answers a POST to
// CODEX_IMAGES_URL with one `codex exec` run of Codex's image tool, in OpenRouter's answer shapes and at cost 0. The
// model that calls the tool writes one word as its prompt, this package's hook puts the exact prompt in, and the run is
// ended when the hook has seen the tool finish with it.
import { existsSync, readFileSync, readdirSync, rmSync } from "node:fs";
import { mkdir, mkdtemp, readFile, realpath, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";

import { arrange, fit, loadSharp, MOST_PICTURES } from "./codex-fit.js";
import type { Picture } from "./codex-fit.js";
import { checkLogin, prepareHome, readLogin, signInWords } from "./codex-login.js";
import type { Login } from "./codex-login.js";
import { askCodex, chooseModel, HOOK_FOLDER, hookSettings } from "./codex-setup.js";
import type { Setup } from "./codex-setup.js";
import { atExit, checkVersion, childEnv, findCodex, run } from "./codex-process.js";
import type { Program } from "./codex-process.js";
import { BACKUP_KEY_FETCH } from "./reply-cache.js";

/**
 * The images URL that {@link withCodexImages} answers: a POST to it makes a picture with Codex. Give it as the `url` of
 * `postImages`, and list it in a reply cache's `hosts` to keep refusals of this route. It takes no parameters, returns
 * nothing and throws nothing.
 */
export const CODEX_IMAGES_URL = "codex://images";

/** The options of {@link withCodexImages}. */
export interface CodexImagesOptions {
  /** The codex program, a name on PATH or an absolute path. Else `LLM_KIT_CODEX_EXECUTABLE`, else `codex` on PATH, else
   * the codex of the Mac's ChatGPT app. */
  readonly executable?: string;
  /** The Codex home, which holds the login. Else `CODEX_HOME`, else `~/.codex`; read once, by {@link withCodexImages}.
   * It must be writable, and without a credential it must exist. */
  readonly home?: string;
  /** A login as a credential string, for a server where nobody can sign in: `codex-login-1.` and the unpadded base64url
   * form of the bytes of an `auth.json` of a ChatGPT login without an API key, as `llm-kit login codex` writes it. Else
   * `LLM_KIT_CODEX_LOGIN`; read once, by {@link withCodexImages}. It is written into a folder of its own in the home,
   * which must be named. */
  readonly login?: string;
  /** The Codex model that calls the image tool: a family (`"sol"`), which gives the newest member this Codex offers, or a
   * whole slug. `"sol"` when not given; Codex's own default when it offers no sol. */
  readonly model?: string;
  /** The service tier of that model (default `"ultrafast"`); `null` sends none. A tier the model does not list is not
   * sent. */
  readonly serviceTier?: string | null;
  /** The reasoning effort of that model; `"low"` when not given. */
  readonly effort?: string;
  /** The most pictures made at once for one home in this process (default 3); the others wait in line. */
  readonly atOnce?: number;
  /** The time limit of one request, the wait in line included, in milliseconds (default 300000). */
  readonly timeoutMs?: number;
  /** The environment that the program, the home and codex's variables are read from; `process.env` (a
   * `NodeJS.ProcessEnv` fits) when not given. */
  readonly env?: Readonly<Record<string, string | undefined>>;
}

/** One checked request. */
interface Job {
  readonly prompt: string;
  readonly size: { readonly width: number; readonly height: number; readonly text: string } | null;
  readonly format: string | null;
  readonly references: readonly Picture[];
  readonly overlay: Picture | null;
  /** The sent fields that codex cannot use. */
  readonly notApplied: readonly string[];
}

/** One request with what runs it. */
interface Work {
  readonly job: Job;
  readonly program: Program;
  readonly login: Login;
  readonly env: NodeJS.ProcessEnv;
  readonly model: string | undefined;
  readonly serviceTier: string | null;
  readonly effort: string;
  readonly stop: AbortSignal;
}

const failure = (status: number, code: string, message: string): Response =>
  Response.json({ error: { code, message, metadata: { provider_name: "Codex" } } }, { status });
const invalid = (message: string): Response => failure(400, "invalid_request", message);

// MARK: - The request

const UNUSED = ["model", "quality", "moderation"];
const FIELDS = new Set([...UNUSED, "prompt", "size", "output_format", "input_references", "markup", "n"]);
const FORMATS = new Set(["png", "jpeg", "webp"]);
/** The longest side of a picture that may be asked for. */
const LONGEST_SIDE = 8192;

function readPicture(value: unknown): Picture | null {
  const url = (value as { image_url?: { url?: unknown } } | null)?.image_url?.url;
  const match = typeof url === "string" ? /^data:image\/(png|jpeg|jpg|webp|gif);base64,([A-Za-z0-9+/=\s]+)$/.exec(url) : null;
  return match ? { type: match[1] === "jpg" ? "jpeg" : match[1]!, data: Buffer.from(match[2]!, "base64") } : null;
}

/** The job of a request body, or why the body cannot be answered. */
function readJob(text: string): Job | string {
  let body: Record<string, unknown>;
  try {
    body = JSON.parse(text);
  } catch {
    return "the request body is not JSON";
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) return "the request body is not a JSON object";
  const unknown = Object.keys(body).filter((field) => !FIELDS.has(field));
  if (unknown.length) return `unknown field in the request: ${unknown.join(", ")}`;
  const { prompt, size, output_format: format, input_references: sent = [], markup, n } = body;
  for (const field of UNUSED) {
    if (body[field] !== undefined && typeof body[field] !== "string") return `${field} is not a string`;
  }
  if (typeof prompt !== "string" || !prompt.trim()) return "the request has no prompt";
  if (n !== undefined && n !== 1) return `n is ${JSON.stringify(n)}, and Codex makes one picture for each request`;
  if (format !== undefined && !FORMATS.has(format as string)) return "output_format is not png, jpeg or webp";
  let wanted: Job["size"] = null;
  if (size !== undefined) {
    const match = typeof size === "string" ? /^([1-9]\d*)x([1-9]\d*)$/.exec(size) : null;
    const [width, height] = [Number(match?.[1]), Number(match?.[2])];
    if (!match || width > LONGEST_SIDE || height > LONGEST_SIDE) return `size is not "WIDTHxHEIGHT" with sides up to ${LONGEST_SIDE}`;
    wanted = { width, height, text: match[0] };
  }
  if (!Array.isArray(sent)) return "input_references is not a list";
  const references: Picture[] = [];
  for (const [i, item] of sent.entries()) {
    const picture = readPicture(item);
    if (!picture) return `reference ${i + 1} is not a PNG, JPEG, WebP or GIF picture in a data URL`;
    references.push(picture);
  }
  const overlay = markup === undefined ? null : readPicture(markup);
  if (markup !== undefined && !overlay) return "markup is not a PNG, JPEG, WebP or GIF picture in a data URL";
  return {
    prompt, size: wanted, format: (format as string | undefined) ?? null, references, overlay,
    notApplied: UNUSED.filter((field) => body[field] !== undefined),
  };
}

/** True when the request cannot be answered without sharp. */
const needsSharp = (job: Job): boolean => job.size !== null || (job.format ?? "png") !== "png"
  || (job.overlay !== null && job.references.length > 0) || job.references.length + (job.overlay ? 1 : 0) > MOST_PICTURES;

// MARK: - The queue

interface Queue {
  running: number;
  readonly waiting: { readonly atOnce: number; readonly start: () => void }[];
}
const QUEUES = Symbol.for("katsoft.llm-kit-send.codexQueues");
const slots = globalThis as unknown as Record<symbol, any>;
// One queue for each home, shared by every copy of this package in the process.
const queues: Map<string, Queue> = (slots[QUEUES] ??= new Map<string, Queue>());

/** Runs `work` when the home has a free place. An abort ends the wait; the place is free when `work` has settled. */
async function queued<T>(home: string, atOnce: number, stop: AbortSignal, work: () => Promise<T>): Promise<T> {
  let queue = queues.get(home);
  if (!queue) queues.set(home, queue = { running: 0, waiting: [] });
  const { waiting } = queue;
  stop.throwIfAborted();
  if (!waiting.length && queue.running < atOnce) queue.running++;
  else {
    await new Promise<void>((resolve, reject) => {
      const place = { atOnce, start: () => { stop.removeEventListener("abort", leave); resolve(); } };
      const leave = () => { waiting.splice(waiting.indexOf(place), 1); reject(stop.reason); };
      waiting.push(place);
      stop.addEventListener("abort", leave, { once: true });
    });
  }
  try {
    return await work();
  } finally {
    queue.running--;
    while (waiting[0] && queue.running < waiting[0].atOnce) {
      queue.running++;
      waiting.shift()!.start();
    }
  }
}

// MARK: - One picture

/** The prompt the image tool gets: the shape, what the attached pictures are, and the caller's own words. */
function toolPrompt(job: Job, joined: readonly number[]): string {
  let shape = "";
  if (job.size) {
    const { width, height, text } = job.size;
    const divisor = (a: number, b: number): number => (b ? divisor(b, a % b) : a);
    const by = divisor(width, height);
    const name = width === height ? "Square" : width < height ? "Tall portrait" : "Wide landscape";
    shape = `${name} picture, ${width / by}:${height / by} (${text}).\n`;
  }
  const row = joined.length
    ? `Attached picture ${joined[0]} is a row of ${joined.length} separate reference pictures. From left to right they are Image ${joined.join(", Image ")}.\n`
    : "";
  const overlay = job.overlay ? "The last attached picture is an overlay: it marks the area of the first picture to change.\n" : "";
  return `${shape}${row}${overlay}${job.prompt}`;
}

/**
 * The words for the Codex model. It reads the prompt and the pictures, so it calls the tool as it should, but writes one
 * word as the tool's prompt: the hook puts the exact prompt there, which saves the time of writing it again.
 */
function request(prompt: string, pictures: number): string {
  // The attached pictures are in the conversation, so the tool needs no file: its reads are limited, and in a container
  // where codex's sandbox cannot start it can read none.
  const attached = pictures
    ? `, with the attached pictures as its reference pictures, all of them and in their order (num_last_images_to_include ${pictures}, no file paths),`
    : "";
  return `Call the image generation tool once${attached}. The prompt is the text between the prompt tags. Do not write it `
    + "again: give the one word PROMPT as the tool's prompt, and the application puts that exact text in its place before "
    + `the tool runs. Then answer "done". If the tool gives an error, answer with the exact words of the error.\n<prompt>${prompt}</prompt>`;
}

/**
 * The arguments of one `codex exec`: no tool but the image tool that can be turned off, nothing of the user's, no saved
 * session, and no hook but this package's, which alone is trusted. The image tool takes file paths and a prompt holds
 * the words of an application's users, so a permission profile (and no `-s` sandbox mode, which reads the whole disk)
 * lets the run read `folder` and what codex itself needs, write nothing and use no network.
 */
function execArgs(work: Work, folder: string, files: readonly string[], setup: Setup): string[] {
  const { model, tier } = chooseModel(setup.models, work.model, work.serviceTier);
  const settings = [
    'approval_policy="never"', 'model_provider="openai"', `model_reasoning_effort=${JSON.stringify(work.effort)}`,
    'web_search="disabled"', "features.shell_tool=false", "features.apps=false", "features.plugins=false",
    "features.remote_plugin=false", "features.multi_agent=false", "features.browser_use=false",
    "features.computer_use=false", "features.goals=false", "features.view_image=false", "features.shell_snapshot=false",
    "agents.enabled=false",
    "skills.include_instructions=false", "skills.bundled.enabled=false", "project_doc_max_bytes=0",
    'instructions="You only relay one request to the image tool."',
    'default_permissions="llm_kit"', `permissions.llm_kit.filesystem={":minimal"="read", ${JSON.stringify(folder)}="read"}`,
    ...hookSettings(), setup.trust, ...(tier === null ? [] : [`service_tier=${JSON.stringify(tier)}`]),
  ];
  // `-i` takes every word up to the next option as a picture, so the pictures come first and an option follows them.
  return ["exec", ...files.flatMap((file) => ["-i", file]), "--json", "--ephemeral", "--ignore-user-config", "--ignore-rules",
    "--skip-git-repo-check", ...(model === null ? [] : ["-m", model]),
    ...settings.flatMap((setting) => ["-c", setting]), "-"];
}

/** The JSON events of the stream; a line that is not a JSON object is progress text. */
function eventsOf(stdout: readonly string[]): any[] {
  return stdout.join("").split("\n").flatMap((line) => {
    try {
      const event = JSON.parse(line);
      return event && typeof event === "object" ? [event] : [];
    } catch {
      return [];
    }
  });
}

/**
 * Where codex keeps the pictures of this run. The folder is read and removed, so the id from the stream must be a plain
 * id: a path would lead to a folder that is not this run's.
 */
function threadFolder(home: string, events: readonly any[]): string | null {
  const thread = events.find((event) => event.type === "thread.started")?.thread_id;
  return typeof thread === "string" && /^[0-9a-f-]{36}$/i.test(thread) ? path.join(home, "generated_images", thread) : null;
}

/** Codex's words for a refusal, a spent subscription limit, too many requests and a login that is not accepted. */
const DECLINED = /safety system|safety_violations|moderation_blocked|content[ _]policy|(?:can['\u2019]t|cannot|unable to) (?:help|assist) with/i;
const SPENT = /usage[ _]limit|quota[ _]exceeded|insufficient_quota/i;
const BUSY = /\b429\b|too many requests|rate[ _]limit/i;
const SIGNED_OUT = /\b401\b|unauthorized|sign in again/i;

/**
 * The log filter of a run: nothing but the line codex's tool router writes when a tool call fails. It holds the tool's
 * own words (for the image service, its status and body), no header and no login.
 */
const TOOL_LOG = "off,codex_core::tools::router=error";

/**
 * The words of the tool calls that failed, from codex's log. The model calls the image tool from code and can lose the
 * error (it has answered "undefined"), so what a failure is comes from here and not from what the model says.
 */
const toolErrors = (log: string): string[] =>
  [...log.matchAll(/ ERROR codex_core::tools::router: error=(.*)/g)].map((line) => line[1]!.trim());

/** An answer of the model that gives no reason: the word it was asked for, or what it prints for a lost error. */
const NO_REASON = /^\W*(?:done|undefined)\W*$/i;

/** A failed image call: the HTTP status, then the service's error body, if any, as Rust quotes a string. */
const SERVICE_ANSWER = /^image generation failed: (?:http|unexpected status) (\d{3})\b[^:]*(?::\s*(?:Some\()?"([^"\\]*(?:\\.[^"\\]*)*)")?/;
/** One escape of a string that Rust quoted: a code point, or one letter. */
const RUST_ESCAPE = /\\(?:u\{([0-9a-fA-F]{1,5}|10[0-9a-fA-F]{4})\}|(.))/g;
const LETTERS: Readonly<Record<string, string>> = { n: "\n", r: "\r", t: "\t", 0: "\0" };

/** Every string in a value of JSON. */
function stringsOf(value: unknown): string[] {
  const found: string[] = [];
  const open = [value];
  while (open.length) {
    const next = open.pop();
    if (typeof next === "string") found.push(next);
    else if (next && typeof next === "object") open.push(...Object.values(next).reverse());
  }
  return found;
}

/**
 * What the image service answered in one failed call: its HTTP status and the `code` and `type` of its JSON body, which
 * are the service's own and which no prompt changes, and its free text, which can quote the prompt. A body that is not
 * JSON has no code or type, and the whole line is its free text.
 */
function serviceAnswer(line: string): { readonly status: string; readonly codes: string; readonly texts: string[] } {
  const [, status = "", quoted] = SERVICE_ANSWER.exec(line) ?? [];
  let body: any = null;
  if (quoted !== undefined) {
    const plain = quoted.replace(RUST_ESCAPE, (_, point: string | undefined, letter: string) =>
      point ? String.fromCodePoint(parseInt(point, 16)) : LETTERS[letter] ?? letter);
    try {
      body = JSON.parse(plain);
    } catch {
      body = null;
    }
  }
  if (!body || typeof body !== "object") return { status, codes: "", texts: [line] };
  const error = body.error && typeof body.error === "object" ? body.error : body;
  const codes = [error.code, error.type].filter((value) => typeof value === "string").join(" ");
  return { status, codes, texts: stringsOf(body) };
}

const signedOut = (home: string, words: string): Response =>
  failure(401, "codex_login", `codex is not signed in with a ChatGPT subscription. ${signInWords(home)} ${words}`.trim());

/** The answer for a run that made no picture, from what codex logged of its tool and what the run's own events said. */
function noPicture(work: Work, events: readonly any[], log: string, code: number | null, stderr: string): Response {
  // The words of the failed turn come first: the message is cut, and earlier errors are of tries that codex made again.
  const faults = [
    ...events.flatMap((event) => event.type === "turn.failed" ? [event.error?.message] : []),
    ...events.flatMap((event) => event.type === "error" ? [event.message] : []),
  ];
  const said = events.flatMap((event) => event.item?.type === "agent_message" && !NO_REASON.test(event.item.text) ? [event.item.text] : []);
  // "image generation failed: ..." is what the image service answered; codex prints its body quoted, on one line. Other
  // words of the tool can hold a path the model took from the prompt, printed as it is, with line breaks and text that
  // reads as more of the log. codex writes its own words before a path, so once any failed call is not the service's, the
  // log decides nothing but a refusal, which only declines the request that forged it.
  const failed = toolErrors(log);
  const service = failed.filter((error) => error.startsWith("image generation "));
  const answers = service.map(serviceAnswer);
  const doubted = service.length < failed.length;
  const told = doubted ? [...service, ...faults] : service.length ? service : [...faults, ...said];
  const words = told.join(" ").replace(/\s+/g, " ").trim();
  const shown = (doubted ? failed.join(" ") : words).slice(0, 600);
  // Free text can quote the prompt, and the words of the prompt decide nothing. Only a prompt that holds such words is
  // taken out: a short one is also a part of other words.
  const { prompt } = work.job;
  const quotable = [DECLINED, SPENT, BUSY, SIGNED_OUT].some((pattern) => pattern.test(prompt));
  const answered = answers.flatMap((answer) => answer.texts);
  const free = (doubted ? [...answered, ...faults] : service.length ? answered : [...faults, ...said])
    .map((text) => (quotable ? String(text ?? "").split(prompt).join(" ") : String(text ?? "")))
    .join(" ").replace(/\s+/g, " ");
  const codes = answers.map((answer) => answer.codes).join(" ");
  const statuses = answers.map((answer) => answer.status);
  if (DECLINED.test(codes) || DECLINED.test(free)) {
    const sentence = "Your request was rejected by the safety system.";
    const at = words.search(/your request was rejected by the safety system/i);
    return failure(400, "moderation_blocked", (at >= 0 ? words.slice(at) : `${sentence} ${words}`).slice(0, 600));
  }
  const noPictureAnswer = (): Response => failure(502, "codex_failed",
    `codex made no picture (exit ${code}): ${shown || stderr.replace(/\s+/g, " ").trim().slice(-300) || "codex gave no reason"}`);
  if (doubted) return noPictureAnswer();
  const limited = (evidence: string, answeredWith: readonly string[]): Response | null => {
    if (SPENT.test(evidence)) return failure(429, "codex_quota", `the Codex subscription limit is used up: ${shown}`);
    if (answeredWith.includes("429") || BUSY.test(evidence)) {
      return failure(429, "rate_limit_exceeded", `too many requests on the Codex subscription: ${shown}`);
    }
    if (answeredWith.includes("401") || SIGNED_OUT.test(evidence)) return signedOut(work.login.home, shown);
    return null;
  };
  // The service's status and fields decide first, then the free text.
  return limited(codes, statuses) ?? limited(free, []) ?? noPictureAnswer();
}

/** The pictures of a run's folder. */
const pictureFiles = (folder: string | null): string[] => (folder && existsSync(folder)
  ? readdirSync(folder).filter((file) => /\.(png|jpe?g|webp)$/i.test(file)).sort() : []);

/** The picture of one image tool call, which codex names by the call's id with other marks as `_`. */
function pictureOf(folder: string | null, call: string): string | null {
  const stem = call.replace(/[^A-Za-z0-9_-]/g, "_");
  return pictureFiles(folder).find((file) => path.parse(file).name === stem) ?? null;
}

async function readPictureFile(folder: string, name: string): Promise<Picture> {
  const extension = path.extname(name).slice(1).toLowerCase();
  return { type: extension === "jpg" ? "jpeg" : extension, data: await readFile(path.join(folder, name)) };
}

/**
 * What the hook saw after the image tool: the call that ran with the exact prompt, `changed` when one ran with another,
 * or null. Each is a file that holds the call's id as text, renamed into place, so it is whole. An empty id names no call.
 */
function proofOf(folder: string): { readonly call: string } | "changed" | null {
  if (existsSync(path.join(folder, "changed"))) return "changed";
  const exact = path.join(folder, "exact");
  const call = existsSync(exact) ? readFileSync(exact, "utf8") : "";
  return call ? { call } : null;
}

/** How often a run is looked at for the hook's word. */
const LOOK_MS = 50;

/**
 * Checks the login, runs codex once and reads the picture. Codex is ended as soon as the hook has seen the tool finish
 * with the exact prompt, because its model's last word adds nothing. It settles when codex has ended and its folders are
 * gone.
 */
async function makePicture(work: Work): Promise<Response> {
  const { job, program, login, stop } = work;
  const { home } = login;
  const env = childEnv(work.env, home);
  // The real path, which is what the system's sandbox compares.
  const root = await realpath(await mkdtemp(path.join(tmpdir(), "llm-kit-codex-")));
  const stdout: string[] = [];
  const log: string[] = [];
  const forget = atExit(() => {
    for (const folder of [root, threadFolder(home, eventsOf(stdout))]) if (folder) rmSync(folder, { recursive: true, force: true });
  });
  try {
    const cwd = path.join(root, "cwd");
    await mkdir(cwd);
    // First the home: any run of codex may make its folder, and an imported login is placed only where none is.
    await prepareHome(login);
    const unusable = await checkVersion(program, cwd, env, stop);
    if (unusable !== null) return failure(401, "codex_login", unusable);
    // At once, and all ended before the folders go. The login's answer comes first, whatever the others say.
    const [status, asked, arranged] = await Promise.allSettled([
      checkLogin(program, login, cwd, env, stop),
      askCodex(program, home, cwd, env, stop, login.imported !== null),
      arrange(job.references, job.overlay),
    ]);
    stop.throwIfAborted();
    if (status.status === "rejected") throw status.reason;
    if (status.value !== null) return signedOut(home, status.value);
    if (asked.status === "rejected") throw asked.reason;
    if (arranged.status === "rejected") throw arranged.reason;
    const { pictures, joined } = arranged.value;
    const files: string[] = [];
    for (const [i, { type, data }] of pictures.entries()) {
      files.push(path.join(root, `picture-${i + 1}.${type === "jpeg" ? "jpg" : type}`));
      await writeFile(files[i]!, data);
    }
    const hook = path.join(root, "hook");
    await mkdir(hook);
    const prompt = toolPrompt(job, joined);
    await writeFile(path.join(hook, "prompt.txt"), prompt);
    const ready = new AbortController();
    const look = setInterval(() => {
      const proof = proofOf(hook);
      // codex saves the picture before the tool ends; where it could not save, the run goes on to say so.
      if (proof === "changed" || (proof && pictureOf(threadFolder(home, eventsOf(stdout)), proof.call))) ready.abort();
    }, LOOK_MS);
    let ended;
    try {
      ended = await run(program, execArgs(work, root, files, asked.value), {
        cwd, env: { ...env, RUST_LOG: TOOL_LOG, [HOOK_FOLDER]: hook }, signal: AbortSignal.any([stop, ready.signal]),
        stdout, log, input: request(prompt, files.length),
      });
    } finally {
      clearInterval(look);
    }
    stop.throwIfAborted();
    const events = eventsOf(stdout);
    const folder = threadFolder(home, events);
    const proof = proofOf(hook);
    const name = proof && proof !== "changed" ? pictureOf(folder, proof.call) : null;
    if (!name) {
      // Without the hook's word no picture is returned: the tool may have drawn the placeholder.
      if (proof === "changed" || (!proof && pictureFiles(folder).length)) {
        return failure(502, "codex_failed", "codex ran the image tool without this package's hook putting the exact "
          + "prompt in, so its picture is not used");
      }
      return noPicture(work, events, log.join(""), ended.code, ended.stderr);
    }
    const image = await fit(await readPictureFile(folder!, name), job.size, job.format);
    return Response.json({
      created: Math.floor(Date.now() / 1000), data: [{ b64_json: image.toString("base64") }], usage: { cost: 0 }, not_applied: job.notApplied,
    });
  } finally {
    for (const folder of [root, threadFolder(home, eventsOf(stdout))]) {
      if (folder) await rm(folder, { recursive: true, force: true, maxRetries: 5 });
    }
    forget();
  }
}

// MARK: - The fetch

/** The answer to one POST. It rejects only with the caller's abort reason. */
async function answer(input: Parameters<typeof fetch>[0], init: RequestInit | undefined, login: Login,
  options: Required<Pick<CodexImagesOptions, "atOnce" | "timeoutMs">> & CodexImagesOptions): Promise<Response> {
  const signal = init?.signal ?? (input instanceof Request ? input.signal : null);
  signal?.throwIfAborted();
  const job = readJob(await new Request(input, init).text());
  if (typeof job === "string") return invalid(job);
  if (login.refused) {
    return failure(401, "codex_login",
      `the Codex login credential is not used: ${login.refused}. Remove it, or give a good one. ${signInWords(login.base)}`);
  }
  const env = options.env ?? process.env;
  const program = findCodex(options.executable, env);
  if (typeof program === "string") return failure(401, "codex_login", program);
  const limit = AbortSignal.timeout(options.timeoutMs);
  const stop = signal ? AbortSignal.any([signal, limit]) : limit;
  try {
    // A request that needs sharp fails before it uses any of the subscription.
    if (needsSharp(job)) await loadSharp();
    stop.throwIfAborted();
    const serviceTier = options.serviceTier === undefined ? "ultrafast" : options.serviceTier;
    const work: Work = { job, program, login, env, model: options.model, serviceTier, effort: options.effort ?? "low", stop };
    return await orAbort(queued(login.home, options.atOnce, stop, () => makePicture(work)), stop);
  } catch (error) {
    // The caller's own abort is thrown, as fetch throws it.
    signal?.throwIfAborted();
    if (limit.aborted) return failure(504, "codex_timeout", `codex made no picture within ${options.timeoutMs / 1000} seconds`);
    return failure(502, "codex_failed", `codex made no picture: ${(error as Error).message}`);
  }
}

/** `work`, or the abort's reason as soon as `stop` aborts; `work` then goes on to end codex and remove its folders. */
function orAbort<T>(work: Promise<T>, stop: AbortSignal): Promise<T> {
  let leave = () => {};
  const aborted = new Promise<never>((_, reject) => {
    leave = () => reject(stop.reason);
    if (stop.aborted) leave();
    else stop.addEventListener("abort", leave, { once: true });
  });
  return Promise.race([work, aborted]).finally(() => stop.removeEventListener("abort", leave));
}

/**
 * A fetch that answers a POST to {@link CODEX_IMAGES_URL} with a picture made by the Codex CLI on its ChatGPT
 * subscription login, and gives every other request to `next` unchanged. So
 * `postImages({url: CODEX_IMAGES_URL, key: "", body}, {fetch})` works as it does with a paid images host, with the same
 * ledger, reply cache and abort rules.
 *
 * The body is the images API's: `prompt`, `size` (`"WxH"`), `output_format` (`png`, `jpeg`, `webp`),
 * `input_references` and `markup` (pictures in data URLs, `{type: "image_url", image_url: {url}}`), `n` (only 1), and
 * `model`, `quality` and `moderation`, which Codex cannot use. The answer is 200 with
 * `{created, data: [{b64_json}], usage: {cost: 0}, not_applied: [...]}`, where `not_applied` names the sent fields that
 * had no effect. The picture has the asked size (scaled to cover it, the rest cut evenly) and format.
 *
 * A failure is `{error: {code, message, metadata: {provider_name: "Codex"}}}`: 400 `invalid_request` (nothing starts),
 * 400 `moderation_blocked`, 401 `codex_login` (no codex, one older than 0.174.0, or no ChatGPT login), 429 `rate_limit_exceeded`, 429
 * `codex_quota`, 502 `codex_failed` and 504 `codex_timeout`.
 *
 * Fitting a size or format, scaling an overlay and joining more than five pictures need the optional peer dependency
 * `sharp`.
 *
 * Codex runs under a permission profile: its tools read the run's own folder and the system files codex needs, write
 * nothing and use no network, so words of the prompt cannot make the image tool read another file (checked on Linux, Windows and
 * macOS; README, "What a run can read").
 *
 * The Codex model that calls the image tool is the newest sol this Codex offers, in its ultrafast service tier (the
 * `model` and `serviceTier` options). It writes one word as the tool's prompt, and a hook of this package, which alone is
 * trusted, puts the exact prompt in; no picture is returned unless the hook saw the tool run with that prompt. No hook of
 * the user or of a project runs. Codex is ended as soon as the picture is saved.
 *
 * The login is the one `codex login` put into the home, or an imported credential (the `login` option or
 * `LLM_KIT_CODEX_LOGIN`), which goes into `<home>/login-<hash of the credential>` before the first login check. A folder
 * that is there is used as it is. The credential reaches no child process, message or record; take it out of the
 * process's environment after this call. One process uses such a home at a time.
 *
 * @param next - The fetch for every other request.
 * @param options - The program, home, login, model, service tier, effort, places, time limit and environment.
 * @returns The wrapped fetch. A POST to {@link CODEX_IMAGES_URL} rejects only with the reason of its abort signal; codex
 *   and every process below it are then ended. They are also ended when this process exits; no signal handler is
 *   installed.
 * @throws {TypeError} When `atOnce` or `timeoutMs` is not a positive whole number, or a credential has no named home of
 *   its own (none named, or `~/.codex` or inside it). A credential that is not a ChatGPT login is a 401 at a request.
 */
export function withCodexImages(next: typeof fetch, options: CodexImagesOptions = {}): typeof fetch {
  const { atOnce = 3, timeoutMs = 300_000 } = options;
  for (const [name, value] of Object.entries({ atOnce, timeoutMs })) {
    if (!Number.isInteger(value) || value < 1) throw new TypeError(`${name} must be a positive whole number.`);
  }
  const login = readLogin(options, options.env ?? process.env);
  const wrapped = (async (input: Parameters<typeof fetch>[0], init?: RequestInit) => {
    const request = input instanceof Request ? input : null;
    const post = (init?.method ?? request?.method ?? "GET").toUpperCase() === "POST";
    if (!post || (request?.url ?? String(input)) !== CODEX_IMAGES_URL) return next(input, init);
    return answer(input, init, login, { ...options, atOnce, timeoutMs });
  }) as typeof fetch;
  // The reply cache refuses a fetch that can change the key it sends; a fetch around one is one too.
  if ((next as { [BACKUP_KEY_FETCH]?: unknown })[BACKUP_KEY_FETCH]) Object.defineProperty(wrapped, BACKUP_KEY_FETCH, { value: true });
  return wrapped;
}
