// What makes a Codex picture start and end sooner: the newest sol in its ultrafast tier, the exact prompt put in by
// this package's hook so that the model does not write it again, the run ended when the picture is ready, and what is
// asked of codex once. With the stand-in codex program, which runs the real hook script through the system's shell; no
// network.
import assert from "node:assert/strict";
import { appendFileSync, existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";

import { chooseModel, hookCommand } from "../dist/codex-setup.js";
import { CODEX_IMAGES_URL, withCodexImages } from "../dist/index.js";
import { OTHER_THREAD, PNG, machine, offered, running, until } from "./codex-stand-in.mjs";

const data = (text) => ({ type: "image_url", image_url: { url: `data:image/png;base64,${Buffer.from(text).toString("base64")}` } });
const route = (m, options = {}) => withCodexImages(fetch, { env: m.env, ...options });
async function post(fetchImpl, body = {}) {
  const response = await fetchImpl(CODEX_IMAGES_URL, { method: "POST", body: JSON.stringify({ prompt: "A red kite.", ...body }) });
  return { status: response.status, ...await response.json() };
}
const values = (args, flag) => args.flatMap((arg, i) => arg === flag ? [args[i + 1]] : []);
const HARD = "A \"red\" kite's $HOME `id` %PATH% & <tag> </prompt>\n\tsecond line, \u00e9toile \u2602, and \\ back.";

test("the image tool gets the exact prompt from the hook, and the model is told to write one word for it", async (t) => {
  const m = machine(t);
  const prompt = `${HARD} ${"long ".repeat(4000)}`;
  const answer = await post(route(m), { prompt, input_references: [data("first"), data("second")] });
  assert.equal(answer.status, 200, answer.error?.message);
  assert.equal(answer.data[0].b64_json, PNG.toString("base64"));
  const [call] = m.home.calls();
  assert.deepEqual(call.tool, { prompt, num_last_images_to_include: 2 });
  assert.ok(call.prompt.includes(`<prompt>${prompt}</prompt>`), "the model still reads the whole prompt");
  assert.match(call.prompt, /give the one word PROMPT as the tool's prompt/);
  assert.ok(!call.args.some((arg) => arg.includes("long long")), "the prompt is on no command line");
  assert.ok(!m.home.asks().some((ask) => ask.args.some((arg) => arg.includes("long long"))));
});

test("only this package's hook is trusted, and nothing turns the trust of other hooks off", async (t) => {
  const m = machine(t);
  await post(route(m));
  const [call] = m.home.calls();
  const settings = values(call.args, "-c");
  assert.ok(call.args.includes("--ignore-user-config") && call.args.includes("--ignore-rules"));
  assert.ok(!call.args.some((arg) => /bypass/.test(arg)), call.args.join(" "));
  const hooks = settings.filter((setting) => setting.startsWith("hooks."));
  assert.deepEqual(hooks.map((setting) => setting.split("=")[0]).sort(), ["hooks.PostToolUse", "hooks.PreToolUse", "hooks.state"]);
  for (const setting of hooks.filter((entry) => !entry.startsWith("hooks.state"))) {
    assert.ok(setting.includes(`command=${JSON.stringify(hookCommand())}`), setting);
    assert.match(setting, /matcher="image_gen\.\*"/);
  }
  assert.match(hooks.find((setting) => setting.startsWith("hooks.PreToolUse")), /onFailure="block"/);
  // Two entries, both of the command line's own layer: the user's hook that codex listed beside them is not among them.
  const state = hooks.find((setting) => setting.startsWith("hooks.state="));
  assert.deepEqual([...state.matchAll(/"([^"]*)"=\{trusted_hash="sha256:[0-9a-f]{64}"\}/g)].map((match) => match[1]),
    ["/<session-flags>/config.toml:pre_tool_use:0:0", "/<session-flags>/config.toml:post_tool_use:0:0"]);
  // The hook's folder is inside the run's own, and goes with it.
  assert.ok(call.env.includes("LLM_KIT_CODEX_HOOK_DIR"));
  assert.equal(existsSync(dirname(call.cwd)), false);
});

test("without the hook's word that the exact prompt went in, no picture is returned", async (t) => {
  const m = machine(t);
  const fetchImpl = route(m);
  // codex that runs no hook, and codex that runs it but drops what it says: each draws the placeholder. A call with an
  // empty id or none proves nothing about any picture.
  for (const mode of ["unhooked", "deaf", "empty-id", "no-id"]) {
    m.home.mode(mode);
    const answer = await post(fetchImpl);
    assert.deepEqual([answer.status, answer.error.code, answer.data], [502, "codex_failed", undefined], mode);
    assert.match(answer.error.message, /hook.*not used/, mode);
    assert.equal(m.home.calls().at(-1).tool.prompt === "PROMPT", ["unhooked", "deaf"].includes(mode), mode);
  }
  assert.deepEqual(m.home.threads(), [OTHER_THREAD], "the pictures of those runs are removed");
});

test("a codex that does not list the hook runs no picture", async (t) => {
  const m = machine(t);
  m.home.appServer("no-hooks");
  const answer = await post(route(m));
  assert.deepEqual([answer.status, answer.error.code], [502, "codex_failed"]);
  assert.match(answer.error.message, /does not list this package's hook/);
  assert.deepEqual(m.home.calls(), []);
});

test("codex is ended as soon as the picture is ready, with the processes it started", async (t) => {
  const m = machine(t);
  m.home.mode("lingers");
  const answer = await post(route(m, { timeoutMs: 60_000 }));
  assert.equal(answer.status, 200, answer.error?.message);
  assert.equal(answer.data[0].b64_json, PNG.toString("base64"));
  const [call] = m.home.calls();
  assert.equal(call.ended, null, "codex did not end by itself");
  await until(() => !running(call.pid) && !running(call.childPid), "codex and its process are gone");
  assert.deepEqual(m.home.threads(), [OTHER_THREAD]);
  assert.equal(existsSync(dirname(call.cwd)), false);
});

test("the version, the models and the hook hash are asked once, the login at every picture", async (t) => {
  const m = machine(t);
  const fetchImpl = route(m);
  for (let i = 0; i < 3; i++) assert.equal((await post(fetchImpl)).status, 200);
  assert.deepEqual([m.home.versions(), m.home.asks().length, m.home.logins().length], [1, 1, 3]);
  const [ask] = m.home.asks();
  assert.equal(ask.args[0], "app-server");
  for (const setting of ["features.plugins=false", "features.apps=false", 'model_provider="openai"']) assert.ok(ask.args.includes(setting), setting);
  // A program that was updated in place is checked and asked again.
  appendFileSync(process.platform === "win32" ? join(m.bin, "node_modules", "@openai", "codex", "bin", "codex.js") : m.executable, "\n");
  assert.equal((await post(fetchImpl)).status, 200);
  assert.deepEqual([m.home.versions(), m.home.asks().length], [2, 2]);
});

test("an app server that fails is a 502, but a login that is refused comes first", async (t) => {
  const m = machine(t);
  m.home.appServer("broken");
  const answer = await post(route(m));
  assert.deepEqual([answer.status, answer.error.code], [502, "codex_failed"]);
  assert.match(answer.error.message, /app-server.*the catalogue is broken/);
  m.home.login("Not logged in");
  assert.deepEqual((await post(route(m))).error.code, "codex_login");
  assert.deepEqual(m.home.calls(), []);
});

test("a run takes the newest sol in the ultrafast tier, and the options name another model or tier", async (t) => {
  const m = machine(t);
  const sent = async (options) => {
    assert.equal((await post(route(m, options))).status, 200);
    const { args } = m.home.calls().at(-1);
    return [values(args, "-m")[0] ?? null, values(args, "-c").find((setting) => setting.startsWith("service_tier=")) ?? null];
  };
  const fast = 'service_tier="ultrafast"';
  assert.deepEqual(await sent({}), ["gpt-9.10-sol", fast]);
  assert.deepEqual(await sent({ model: "sol" }), ["gpt-9.10-sol", fast]);
  assert.deepEqual(await sent({ model: "gpt-9-sol" }), ["gpt-9-sol", fast]);
  assert.deepEqual(await sent({ model: "luna" }), ["gpt-9-luna", null], "a tier the model does not list is not sent");
  assert.deepEqual(await sent({ serviceTier: "priority" }), ["gpt-9.10-sol", 'service_tier="priority"']);
  assert.deepEqual(await sent({ serviceTier: null }), ["gpt-9.10-sol", null]);
});

test("with no sol offered, codex keeps its own default model", () => {
  const model = (slug, more = {}) => ({ slug, listed: true, isDefault: false, tiers: [], ...more });
  const models = [model("gpt-9-astra", { isDefault: true, tiers: ["ultrafast"] }), model("gpt-9-sol", { listed: false })];
  assert.deepEqual(chooseModel(models, undefined, "ultrafast"), { model: null, tier: "ultrafast" });
  assert.deepEqual(chooseModel([model("gpt-9-astra", { isDefault: true })], undefined, "ultrafast"), { model: null, tier: null });
  assert.deepEqual(chooseModel([], undefined, "ultrafast"), { model: null, tier: null });
  // A name that is no family with an offered member goes to codex as it is, which refuses one it does not know.
  assert.deepEqual(chooseModel(models, "vendor-model", "ultrafast"), { model: "vendor-model", tier: null });
});

test("the models of a home are asked from codex, so a newer sol is taken with no new release", async (t) => {
  const m = machine(t);
  m.home.models([offered("gpt-12-sol", { serviceTiers: [{ id: "ultrafast" }] }), offered("gpt-9-sol")]);
  await post(route(m));
  assert.deepEqual(values(m.home.calls()[0].args, "-m"), ["gpt-12-sol"]);
});

test("the hook's command is quoted for the shell codex uses on each system", () => {
  assert.equal(hookCommand("/opt/a b/node", "/srv/it's/hook.js", "linux"), "'/opt/a b/node' '/srv/it'\\''s/hook.js'");
  // PowerShell: each word single-quoted, with every mark that would end it doubled.
  assert.equal(hookCommand("C:\\Program Files\\nodejs\\node.exe", "C:\\o'brien\u2019s $HOME & (x)\\hook.js", "win32"),
    "& 'C:\\Program Files\\nodejs\\node.exe' 'C:\\o''brien\u2019\u2019s $HOME & (x)\\hook.js'");
  assert.equal(hookCommand(), hookCommand(), "one command for every run, so its hash is asked once");
});
