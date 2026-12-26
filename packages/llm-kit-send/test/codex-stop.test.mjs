// How a Codex picture ends early and how pictures wait: the abort, the time limit, the process tree, the queue of each
// home and the exit of the process. A stand-in codex program; no network.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { pathToFileURL } from "node:url";

import { CODEX_IMAGES_URL, postImages, withCodexImages } from "../dist/index.js";
import { OTHER_THREAD, machine, running, until } from "./codex-stand-in.mjs";
import { PACKAGE } from "./support.mjs";

const route = (m, options = {}) => withCodexImages(async (input) => { throw new Error(`network: ${input}`); }, { env: m.env, ...options });
const ask = (fetchImpl, signal) => fetchImpl(CODEX_IMAGES_URL, { method: "POST", body: JSON.stringify({ prompt: "A kite." }), signal });
/** The most calls that ran at one moment. */
const together = (calls) => Math.max(...calls.map((a) => calls.filter((b) => b.started <= a.started && (b.ended ?? Infinity) > a.started).length));

test("an abort rejects at once with the signal's reason and ends codex and the processes below it", async (t) => {
  const m = machine(t);
  m.home.mode("tree");
  const stop = new AbortController();
  const reason = new Error("the caller left");
  const made = ask(route(m), stop.signal);
  await until(() => m.home.calls()[0]?.childPid, "codex started a process of its own");
  const [call] = m.home.calls();
  assert.deepEqual([running(call.pid), running(call.childPid)], [true, true]);
  const rejected = assert.rejects(made, (error) => error === reason);
  stop.abort(reason);
  await rejected;
  await until(() => !running(call.pid) && !running(call.childPid), "the whole tree ended");
  await until(() => !existsSync(dirname(call.cwd)) && m.home.threads().join() === OTHER_THREAD, "the folders are removed");
});

test("postImages throws the reason of an abort", async (t) => {
  const m = machine(t);
  m.home.mode("hang");
  const stop = new AbortController();
  const made = postImages({ url: CODEX_IMAGES_URL, key: "", body: { prompt: "p" } }, { fetch: route(m), signal: stop.signal });
  const rejected = assert.rejects(made, /enough/);
  await until(() => m.home.calls().length === 1, "codex runs");
  stop.abort(new Error("enough"));
  await rejected;
});

test("a signal that is already aborted starts nothing", async (t) => {
  const m = machine(t);
  await assert.rejects(ask(route(m), AbortSignal.abort(new Error("gone"))), /gone/);
  assert.deepEqual([m.home.calls(), m.home.logins()], [[], []]);
});

test("an abort in the queue never starts codex, and every place is free again", async (t) => {
  const m = machine(t);
  m.home.mode("hang");
  const fetchImpl = route(m, { atOnce: 1 });
  const first = new AbortController();
  const second = new AbortController();
  const one = assert.rejects(ask(fetchImpl, first.signal), /first/);
  await until(() => m.home.calls().length === 1, "the first runs");
  const two = assert.rejects(ask(fetchImpl, second.signal), /second/);
  const third = ask(fetchImpl);
  await new Promise((done) => setTimeout(done, 100));
  second.abort(new Error("second"));
  await two;
  assert.equal(m.home.calls().length, 1);
  m.home.mode("picture");
  first.abort(new Error("first"));
  await one;
  assert.equal((await third).status, 200);
  assert.equal(m.home.calls().length, 2, "the aborted one never ran");
});

test("three pictures of one home are made at once, and each home has its own queue", async (t) => {
  const m = machine(t);
  const other = m.addHome("other-home");
  m.home.mode("slow");
  other.mode("slow");
  const mine = route(m);
  const theirs = route(m, { home: other.path });
  const answers = await Promise.all([...Array.from({ length: 5 }, () => ask(mine)), ...Array.from({ length: 2 }, () => ask(theirs))]);
  assert.ok(answers.every((answer) => answer.status === 200));
  assert.deepEqual([m.home.calls().length, other.calls().length], [5, 2]);
  assert.equal(together(m.home.calls()), 3);
  assert.ok(together([...m.home.calls(), ...other.calls()]) > 3, "the second home did not wait for the first");
});

test("two wrappers of one home share its queue", async (t) => {
  const m = machine(t);
  m.home.mode("slow");
  await Promise.all([ask(route(m, { atOnce: 1 })), ask(route(m, { atOnce: 1 }))]);
  assert.equal(together(m.home.calls()), 1);
});

test("the time limit is a 504, ends codex and counts the wait in line", async (t) => {
  const m = machine(t);
  m.home.mode("hang");
  const fetchImpl = route(m, { atOnce: 1, timeoutMs: 1500 });
  const answers = await Promise.all([ask(fetchImpl), ask(fetchImpl)]);
  for (const answer of answers) {
    assert.equal(answer.status, 504);
    const { error } = await answer.json();
    assert.deepEqual([error.code, error.metadata.provider_name], ["codex_timeout", "Codex"]);
  }
  const [call] = m.home.calls();
  await until(() => !running(call.pid), "codex ended");
});

test("an exit of the process leaves no codex and no folder", async (t) => {
  const m = machine(t);
  m.home.mode("tree");
  const script = join(m.root, "host.mjs");
  writeFileSync(script, `import { existsSync, readFileSync, readdirSync } from "node:fs";
import { CODEX_IMAGES_URL, withCodexImages } from ${JSON.stringify(pathToFileURL(join(PACKAGE, "dist", "index.js")).href)};
const calls = ${JSON.stringify(join(m.home.path, "calls"))};
withCodexImages(fetch)(CODEX_IMAGES_URL, { method: "POST", body: JSON.stringify({ prompt: "p" }) });
setInterval(() => {
  if (readdirSync(calls).some((name) => readFileSync(calls + "/" + name, "utf8").includes("childPid"))) process.exit(0);
}, 20);
`);
  const host = spawnSync(process.execPath, [script], { env: m.env, encoding: "utf8", timeout: 20_000 });
  assert.equal(host.status, 0, host.stderr);
  const [call] = m.home.calls();
  await until(() => !running(call.pid) && !running(call.childPid), "no process is left");
  assert.equal(existsSync(dirname(call.cwd)), false);
  assert.deepEqual(m.home.threads(), [OTHER_THREAD]);
});

test("atOnce and timeoutMs are positive whole numbers", () => {
  for (const options of [{ atOnce: 0 }, { atOnce: 1.5 }, { timeoutMs: -1 }]) assert.throws(() => withCodexImages(fetch, options), TypeError);
});

test("an abort at any moment of the start is one rejection of the call and no other", async (t) => {
  const m = machine(t);
  const fetchImpl = route(m);
  const stray = [];
  const listener = (reason) => stray.push(reason);
  process.on("unhandledRejection", listener);
  t.after(() => process.off("unhandledRejection", listener));
  for (let ticks = 0; ticks < 40; ticks++) {
    const stop = new AbortController();
    // A request that needs sharp, which is loaded before codex starts.
    const made = fetchImpl(CODEX_IMAGES_URL, { method: "POST", body: JSON.stringify({ prompt: "p", size: "4x4" }), signal: stop.signal });
    const rejected = assert.rejects(made, /left/);
    for (let i = 0; i < ticks; i++) await null;
    stop.abort(new Error("left"));
    await rejected;
  }
  await new Promise((done) => setTimeout(done, 50));
  assert.deepEqual(stray, []);
});
