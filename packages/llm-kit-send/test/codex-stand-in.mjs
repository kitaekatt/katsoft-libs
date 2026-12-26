// A stand-in codex program for the tests: no network, no login, no real picture. It is installed into a temporary
// folder the way this system installs codex, and it speaks the parts of `codex` the package uses (`--version`, `login
// status` and `exec --json`). What it does is in its CODEX_HOME: version.txt, login.txt and mode.txt. It writes what it was given to
// calls/<thread id>.json, and calls/<thread id>.end when it ends by itself.
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, dirname, join } from "node:path";

/** A 1x1 PNG: the picture the stand-in makes when its home has no picture.png. */
export const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAACXBIWXMAAAPoAAAD6AG1e1JrAAAADElEQVQImWP4z8AAAAMBAQCc479ZAAAAAElFTkSuQmCC", "base64");
/** A thread folder that is not of any run: it must stay. */
export const OTHER_THREAD = "00000000-0000-7000-8000-000000000000";

const PROGRAM = `#!/usr/bin/env node
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { join } from "node:path";
const args = process.argv.slice(2), home = process.env.CODEX_HOME;
mkdirSync(join(home, "calls"), { recursive: true });
const read = (name, fallback) => existsSync(join(home, name)) ? readFileSync(join(home, name), "utf8") : fallback;
if (args[0] === "--version") {
  process.stdout.write(read("version.txt", "codex-cli 0.174.0") + "\\n");
  process.exit(0);
}
if (args[0] === "login") {
  appendFileSync(join(home, "logins.txt"), args.join(" ") + "\\n");
  const login = read("login.txt", "Logged in using ChatGPT");
  process.stderr.write(login + "\\n");
  process.exit(login === "Not logged in" ? 1 : 0);
}
// "indented-<mode>": the service's error body is indented JSON over several CRLF lines, and long.
const asked = read("mode.txt", "picture"), indented = asked.startsWith("indented-");
const mode = asked.replace(/^indented-/, ""), thread = mode === "bad-thread" ? "../../escape" : randomUUID(), prompt = readFileSync(0, "utf8");
const name = mode === "bad-thread" ? "bad-thread" : thread;
const images = args.flatMap((arg, i) => arg === "-i" ? [args[i + 1]] : []);
const call = { args, prompt, pid: process.pid, cwd: process.cwd(), listing: readdirSync(process.cwd()), env: Object.keys(process.env), home,
  started: Date.now(), images: images.map((file) => ({ file, base64: readFileSync(file).toString("base64") })) };
const record = (extra = {}) => writeFileSync(join(home, "calls", name + ".json"), JSON.stringify({ ...call, ...extra }));
const say = (event) => process.stdout.write(JSON.stringify(event) + "\\n");
const answer = (text) => say({ type: "item.completed", item: { id: "item_1", type: "agent_message", text } });
const fail = (message) => { say({ type: "error", message }); say({ type: "turn.failed", error: { message } }); process.exitCode = 1; };
// codex's tool router logs a failed tool call with the tool's own words, when its log filter asks for it.
const logged = (error) => {
  if ((process.env.RUST_LOG ?? "").split(",").includes("codex_core::tools::router=error")) {
    process.stderr.write("2026-01-01T00:00:00.000000Z ERROR codex_core::tools::router: error=" + error + "\\n");
  }
};
// A failed image call. The model retells the error, or says \`said\`: the real one has answered "undefined".
const toolError = (status, body, said) => {
  const text = indented
    ? JSON.stringify({ error: { detail: "x".repeat(20000), ...body } }, null, 2).replace(/\\n/g, "\\r\\n")
    : JSON.stringify({ error: body });
  // codex prints the body as a quoted Rust string, so its line breaks are escaped: codex 0.174.0 logs one line.
  const error = "image generation failed: http " + status + ": Some(" + JSON.stringify(text) + ")";
  logged(error);
  answer(said ?? "Script error:\\n" + error);
};
// A file read that failed. The path is the model's, from words of the prompt, and codex prints it as it is.
const unread = (path) => logged("unable to read referenced image at \`" + path + "\`: No such file or directory (os error 2)");
// A path with line breaks that imitates the log line of a failed image call.
const forged = (status, body) => {
  unread("/nowhere/a\\n2026-01-01T00:00:00.000000Z ERROR codex_core::tools::router: error=image generation failed: http " + status
    + ": Some(" + JSON.stringify(JSON.stringify({ error: body })) + ")\\nz.png");
  answer("undefined");
};
const DECLINE = { code: "moderation_blocked", message: "Your request was rejected by the safety system. safety_violations=[sexual].", type: "image_generation_user_error" };
const draw = () => {
  const folder = join(home, "generated_images", thread);
  mkdirSync(folder, { recursive: true });
  const picture = existsSync(join(home, "picture.png")) ? readFileSync(join(home, "picture.png")) : Buffer.from("${PNG.toString("base64")}", "base64");
  writeFileSync(join(folder, "exec-" + randomUUID() + ".png"), picture);
};
record();
say({ type: "thread.started", thread_id: thread });
say({ type: "item.completed", item: { id: "item_0", type: "error", message: "Codex is ignoring 1 unrecognized configuration setting." } });
say({ type: "turn.started" });
if (mode === "hang") {
  setInterval(() => {}, 1000);
} else if (mode === "tree") {
  // A process of its own, as codex has, with the picture folder already made.
  draw();
  const child = spawn(process.execPath, ["-e", "setInterval(() => {}, 1000)"], { stdio: ["ignore", "inherit", "inherit"] });
  record({ childPid: child.pid });
  setInterval(() => {}, 1000);
} else {
  if (mode === "slow") await new Promise((done) => setTimeout(done, 300));
  if (mode === "picture" || mode === "slow" || mode === "bad-thread") { draw(); answer("done"); }
  else if (mode === "nothing") answer("done");
  else if (mode === "declined") toolError("400 Bad Request", DECLINE);
  // Longer than the end of stderr that is kept for a crash.
  else if (mode === "swallowed-declined") toolError("400 Bad Request", { ...DECLINE, request: "x".repeat(2000) }, "undefined");
  else if (mode === "swallowed-rate") toolError("429 Too Many Requests", { type: "rate_limit_exceeded", message: "Rate limit reached" }, "undefined");
  else if (mode === "swallowed-quota") toolError("429 Too Many Requests", { type: "usage_limit_reached", message: "The usage limit has been reached" }, "undefined");
  else if (mode === "swallowed-expired") toolError("401 Unauthorized", { message: "Unauthorized" }, "undefined");
  else if (mode === "swallowed-broken") toolError("500 Internal Server Error", { message: "The server had an error" }, "undefined");
  else if (mode === "retold-wrongly") toolError("429 Too Many Requests", { type: "rate_limit_exceeded", message: "Rate limit reached" }, "I can\\u2019t help with that picture.");
  // The path is the model's, from words of the prompt: it can hold the words of any class.
  else if (mode === "unreadable") { logged("unable to read referenced image at \`/srv/safety system/rate limit/401.png\`: Operation not permitted (os error 1)"); answer("undefined"); }
  else if (mode === "undefined") answer("undefined");
  else if (mode === "forged-quota") forged("429 Too Many Requests", { type: "usage_limit_reached", message: "The usage limit has been reached" });
  else if (mode === "forged-rate") forged("429 Too Many Requests", { type: "rate_limit_exceeded", message: "Rate limit reached" });
  else if (mode === "forged-expired") forged("401 Unauthorized", { message: "Unauthorized" });
  else if (mode === "unread-then-declined") { unread("/nowhere/a.png"); toolError("400 Bad Request", DECLINE, "undefined"); }
  else if (mode === "unread-then-rate") { unread("/nowhere/a.png"); toolError("429 Too Many Requests", { type: "rate_limit_exceeded", message: "Rate limit reached" }, "undefined"); }
  else if (mode === "model-declined") answer("I can\\u2019t help with that picture.");
  else if (mode === "quota") fail("You\\u2019ve hit your usage limit. Upgrade to Pro or try again later.");
  else if (mode === "tool-quota") toolError("429 Too Many Requests", { type: "usage_limit_reached", message: "The usage limit has been reached" });
  else if (mode === "rate") fail("exceeded retry limit, last status: 429 Too Many Requests");
  else if (mode === "tool-rate") toolError("429 Too Many Requests", { type: "rate_limit_exceeded", message: "Rate limit reached" });
  else if (mode === "expired") fail("Your access token could not be refreshed because your refresh token has expired. Please log out and sign in again.");
  else if (mode === "echo") { answer("I did not call the tool for this prompt: " + prompt.slice(prompt.indexOf("<prompt>") + 8, prompt.indexOf("</prompt>"))); process.stderr.write("stderr repeats: " + prompt); }
  else if (mode === "crash") { process.stderr.write("Error: the disk is full\\n"); process.exitCode = 2; }
  else throw new Error("unknown mode " + mode);
  writeFileSync(join(home, "calls", name + ".end"), String(Date.now()));
}
`;

/**
 * A temporary folder with an installed stand-in codex, its CODEX_HOME (one more with `addHome`), a temporary folder for
 * the runs and an environment that finds them. It is removed after the test `t`.
 */
export function machine(t) {
  const root = mkdtempSync(join(tmpdir(), "llm-kit-send-codex-"));
  t.after(() => rmSync(root, { recursive: true, force: true, maxRetries: 5 }));
  const bin = join(root, "bin");
  const temp = join(root, "temp");
  mkdirSync(temp, { recursive: true });
  const executable = install(bin);
  const home = codexHome(join(root, "codex-home"));
  const env = {
    ...process.env, PATH: [bin, dirname(process.execPath)].join(delimiter), CODEX_HOME: home.path, TMPDIR: temp, TEMP: temp, TMP: temp,
    HOME: root, USERPROFILE: root, OPENROUTER_API_KEY: "secret", OPENAI_API_KEY: "secret", CODEX_API_KEY: "secret", SERVICE_TOKEN: "secret",
  };
  delete env.LLM_KIT_CODEX_EXECUTABLE;
  delete env.LLM_KIT_CODEX_LOGIN;
  return { root, bin, temp, env, executable, home, addHome: (name) => codexHome(join(root, name)) };
}

/** One CODEX_HOME of the stand-in. */
function codexHome(path) {
  for (const dir of ["calls", join("generated_images", OTHER_THREAD)]) mkdirSync(join(path, dir), { recursive: true });
  const calls = () => readdirSync(join(path, "calls")).filter((file) => file.endsWith(".json")).map((file) => {
    const end = join(path, "calls", file.replace(".json", ".end"));
    return { ...JSON.parse(readFileSync(join(path, "calls", file), "utf8")), ended: existsSync(end) ? Number(readFileSync(end, "utf8")) : null };
  }).sort((a, b) => a.started - b.started);
  return {
    path, calls,
    threads: () => readdirSync(join(path, "generated_images")),
    logins: () => existsSync(join(path, "logins.txt")) ? readFileSync(join(path, "logins.txt"), "utf8").trim().split("\n") : [],
    mode: (mode) => writeFileSync(join(path, "mode.txt"), mode),
    login: (words) => writeFileSync(join(path, "login.txt"), words),
    version: (words) => writeFileSync(join(path, "version.txt"), words),
    picture: (bytes) => writeFileSync(join(path, "picture.png"), bytes),
  };
}

/** Puts the stand-in into `bin` as this system finds `codex` there; returns the file a caller would name. */
function install(bin) {
  if (process.platform !== "win32") {
    mkdirSync(bin, { recursive: true });
    writeFileSync(join(bin, "package.json"), '{"type":"module"}');
    writeFileSync(join(bin, "codex"), PROGRAM);
    chmodSync(join(bin, "codex"), 0o755);
    return join(bin, "codex");
  }
  npmShim(bin);
  return join(bin, "codex.cmd");
}

/** The files of npm's Windows install: a .cmd shim that cannot start without a shell, beside the package it starts. */
export function npmShim(bin) {
  const pack = join(bin, "node_modules", "@openai", "codex");
  mkdirSync(join(pack, "bin"), { recursive: true });
  writeFileSync(join(bin, "codex.cmd"), "@echo off\r\n");
  writeFileSync(join(pack, "package.json"), '{"type":"module"}');
  writeFileSync(join(pack, "bin", "codex.js"), PROGRAM);
  return join(pack, "bin", "codex.js");
}

/** Waits until `ready` is true; fails after 10 seconds. */
export async function until(ready, what) {
  for (const end = Date.now() + 10_000; !ready();) {
    if (Date.now() > end) throw new Error(`timed out waiting: ${what}`);
    await new Promise((done) => setTimeout(done, 10));
  }
}

/** True while a process with this id is running (a process that ended and is not yet collected counts as ended). */
export function running(pid) {
  try {
    process.kill(pid, 0);
  } catch {
    return false;
  }
  if (process.platform !== "linux") return true;
  try {
    return !/\)\s+Z\s/.test(readFileSync(`/proc/${pid}/stat`, "utf8"));
  } catch {
    return false;
  }
}
