// The Codex route keeps what every postImages call has: the call ledger and the reply cache, with the rule of a backup
// key. And where the codex program is found. A stand-in codex program; no network.
import assert from "node:assert/strict";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { APP_CODEX, findCodex } from "../dist/codex-process.js";
import { CODEX_IMAGES_URL, postImages, setCallLedger, withBackupKey, withCodexImages } from "../dist/index.js";
import { machine, npmShim } from "./codex-stand-in.mjs";
import { check } from "./schema-check.mjs";
import { PACKAGE, ledgerSink, readJson } from "./support.mjs";

const SCHEMA = readJson(join(PACKAGE, "..", "katsoft-llm-kit", "src", "llm_kit", "schema", "formats", "paid-call.v1.schema.json"));
const call = { url: CODEX_IMAGES_URL, key: "", body: { model: "vendor/image", prompt: "A kite." } };
function memoryStore() {
  const rows = new Map();
  return { rows, async get(layer, key) { return rows.get(`${layer}:${key}`) ?? null; }, async put(layer, key, entry) { rows.set(`${layer}:${key}`, entry); } };
}
const cacheOf = (store, hosts = ["https://openrouter.ai/api/v1/", CODEX_IMAGES_URL]) => ({
  store, account: "codex:main", hosts, classify: (answer) => (answer.ok === false && answer.failure.error?.code === "moderation_blocked" ? "refusal" : null),
});

afterEach(() => setCallLedger(null));

test("the call ledger records a Codex picture as any images call, at cost 0", async (t) => {
  const m = machine(t);
  const sink = ledgerSink();
  setCallLedger(sink);
  const answer = await postImages(call, { fetch: withCodexImages(fetch, { env: m.env }), labels: { unit: 1 } });
  assert.equal(answer.ok, true);
  for (const record of sink.records) assert.deepEqual(check(record, SCHEMA), [], JSON.stringify(record));
  const [begin, end] = sink.records;
  assert.deepEqual([begin.transport, begin.host, begin.path, begin.model, begin.labels], ["postImages", "images", "", "vendor/image", { unit: 1 }]);
  assert.deepEqual([end.ok, end.status, end.cost, sink.records.length], [true, 200, 0, 2]);
});

test("the reply cache keeps a refusal of this route when its hosts hold the codex URL", async (t) => {
  const m = machine(t);
  m.home.mode("declined");
  const fetchImpl = withCodexImages(fetch, { env: m.env });
  const store = memoryStore();
  const first = await postImages(call, { fetch: fetchImpl, cache: cacheOf(store) });
  const second = await postImages(call, { fetch: fetchImpl, cache: cacheOf(store) });
  assert.deepEqual([first.status, first.replayed, second.status, second.replayed], [400, false, 400, true]);
  assert.equal(second.failure.error.code, "moderation_blocked");
  assert.equal(m.home.calls().length, 1);
  await assert.rejects(postImages(call, { fetch: fetchImpl, cache: cacheOf(store, ["https://openrouter.ai/api/v1/"]) }), TypeError);
});

test("a wrapper around a backup-key fetch is still refused by the reply cache", async (t) => {
  const m = machine(t);
  const backup = withBackupKey(fetch, { primary: "a", backup: "b", hosts: ["https://openrouter.ai/"], windowMs: 1000 });
  const fetchImpl = withCodexImages(backup, { env: m.env });
  await assert.rejects(postImages({ url: "https://openrouter.ai/api/v1/images", key: "a", body: {} }, { fetch: fetchImpl, cache: cacheOf(memoryStore()) }), /withBackupKey/);
});

test("the codex of the Mac's ChatGPT app is used only on a Mac, when PATH has none", (t) => {
  const m = machine(t);
  const none = { PATH: m.temp };
  assert.match(APP_CODEX, /^\/Applications\/ChatGPT\.app\//);
  assert.deepEqual(findCodex(undefined, none, "darwin", m.executable), { file: m.executable, args: [] });
  assert.equal(typeof findCodex(undefined, none, "darwin", join(m.temp, "codex")), "string");
  assert.equal(typeof findCodex(undefined, none, "linux", m.executable), "string");
});

test("the npm install of Windows starts with node, not through a shell", (t) => {
  const m = machine(t);
  const bin = join(m.root, "windows");
  const script = npmShim(bin);
  const started = { file: process.execPath, args: [script] };
  assert.deepEqual(findCodex(undefined, { Path: bin }, "win32"), started);
  assert.deepEqual(findCodex(join(bin, "codex.cmd"), {}, "win32"), started);
  assert.equal(typeof findCodex(undefined, { PATH: "" }, "win32"), "string");
  // A dependency of a project has its shim in node_modules/.bin, beside the package.
  const modules = join(m.root, "project", "node_modules");
  const local = npmShim(join(m.root, "project"));
  mkdirSync(join(modules, ".bin"));
  writeFileSync(join(modules, ".bin", "codex.cmd"), "@echo off\r\n");
  assert.deepEqual(findCodex(undefined, { Path: join(modules, ".bin") }, "win32"), { file: process.execPath, args: [local] });
});
