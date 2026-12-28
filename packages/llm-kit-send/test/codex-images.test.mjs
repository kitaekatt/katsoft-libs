// The Codex route of postImages (withCodexImages), with a stand-in codex program: the request and the answer, what
// codex gets, the other requests, refused bodies, the login and each failure. No network and no real login.
import assert from "node:assert/strict";
import { existsSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";

import { CODEX_IMAGES_URL, postImages, withCodexImages } from "../dist/index.js";
import { OTHER_THREAD, PNG, machine } from "./codex-stand-in.mjs";

const data = (text, type = "image/png") => ({ type: "image_url", image_url: { url: `data:${type};base64,${Buffer.from(text).toString("base64")}` } });
const noNetwork = async (input) => { throw new Error(`network: ${input}`); };
const route = (m, options = {}) => withCodexImages(noNetwork, { env: m.env, ...options });
const picture = (fetchImpl, body = {}, options = {}) =>
  postImages({ url: CODEX_IMAGES_URL, key: "", body: { prompt: "A red kite.", ...body } }, { fetch: fetchImpl, ...options });
/** The status and parsed body of one POST. */
async function post(fetchImpl, body) {
  const response = await fetchImpl(CODEX_IMAGES_URL, { method: "POST", body: typeof body === "string" ? body : JSON.stringify(body) });
  return { status: response.status, ...await response.json() };
}
/** The values of one flag of a codex command line. */
const values = (args, flag) => args.flatMap((arg, i) => arg === flag ? [args[i + 1]] : []);

test("postImages gets the picture of one codex run: cost 0, the fields codex cannot use are named, the folders are removed", async (t) => {
  const m = machine(t);
  const answer = await picture(route(m), {
    model: "openai/gpt-image-2", quality: "low", moderation: "low", n: 1, output_format: "png",
    input_references: [data("first"), data("second", "image/webp"), data("third", "image/jpeg")],
  });
  assert.equal(answer.ok, true);
  assert.deepEqual([answer.status, answer.image, answer.cost, answer.usage], [200, PNG.toString("base64"), 0, { cost: 0 }]);
  assert.deepEqual(answer.payload.not_applied, ["model", "quality", "moderation"]);
  assert.equal(typeof answer.payload.created, "number");

  const [call] = m.home.calls();
  assert.deepEqual(call.images.map((image) => Buffer.from(image.base64, "base64").toString()), ["first", "second", "third"]);
  assert.deepEqual(call.images.map((image) => image.file.split(".").pop()), ["png", "webp", "jpg"]);
  assert.match(call.prompt, /<prompt>A red kite\.<\/prompt>/);
  assert.match(call.prompt, /attached pictures as its reference pictures/);
  assert.doesNotMatch(call.prompt, /picture, \d+:\d+|overlay|is a row/);
  assert.deepEqual(m.home.threads(), [OTHER_THREAD], "only the folder of this run is removed");
  assert.equal(existsSync(dirname(call.cwd)), false, "the working folders are removed");
});

test("codex runs in an empty folder of its own, with no tools, user files or saved session, and no key of the caller", async (t) => {
  const m = machine(t);
  await picture(route(m), { input_references: [data("first")] });
  const [call] = m.home.calls();
  const settings = values(call.args, "-c");
  assert.equal(call.args[0], "exec");
  for (const flag of ["--json", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check"]) assert.ok(call.args.includes(flag), flag);
  for (const setting of ['approval_policy="never"', 'model_provider="openai"', 'model_reasoning_effort="low"', 'web_search="disabled"',
    "features.shell_tool=false", "features.apps=false", "features.plugins=false", "features.remote_plugin=false", "features.multi_agent=false",
    "features.hooks=true", "features.browser_use=false", "features.computer_use=false", "features.view_image=false", "features.shell_snapshot=false", "agents.enabled=false",
    "skills.include_instructions=false", "skills.bundled.enabled=false", "project_doc_max_bytes=0"]) {
    assert.ok(settings.includes(setting), setting);
  }
  // The newest sol that codex offers (not the first listed, nor a hidden or retiring one), in its ultrafast tier.
  assert.deepEqual(values(call.args, "-m"), ["gpt-9.10-sol"]);
  assert.ok(settings.includes('service_tier="ultrafast"'), settings.join(" "));
  // Codex takes every word after -i up to the next option as a picture, so the picture options come before another option.
  const last = call.args.lastIndexOf("-i");
  assert.match(call.args[last + 2], /^--/);
  assert.equal(call.args.at(-1), "-");
  assert.deepEqual(call.listing, [], "the working folder is empty");
  assert.equal(existsSync(call.cwd), false);
  assert.deepEqual(call.env.filter((name) => /KEY|TOKEN|SECRET|LOGIN/i.test(name)), []);
});

test("options choose the codex program, its home, model and effort", async (t) => {
  const m = machine(t);
  const other = m.addHome("other-home");
  const env = { ...m.env, PATH: join(m.root, "nothing-here") + (process.platform === "win32" ? ";" : ":") + join(process.execPath, ".."), CODEX_HOME: undefined };
  const fetchImpl = withCodexImages(noNetwork, { env, executable: m.executable, home: other.path, model: "vendor-model", effort: "medium" });
  assert.equal((await picture(fetchImpl)).ok, true);
  const [call] = other.calls();
  assert.deepEqual([call.home, values(call.args, "-m")], [other.path, ["vendor-model"]]);
  assert.ok(values(call.args, "-c").includes('model_reasoning_effort="medium"'));
  assert.deepEqual(m.home.calls(), []);
});

test("LLM_KIT_CODEX_EXECUTABLE names the program, and ~/.codex is the home without CODEX_HOME", async (t) => {
  const m = machine(t);
  const dotted = m.addHome(".codex");
  const env = { ...m.env, PATH: join(process.execPath, ".."), LLM_KIT_CODEX_EXECUTABLE: m.executable, CODEX_HOME: undefined };
  assert.equal((await picture(withCodexImages(noNetwork, { env }))).ok, true);
  assert.equal(dotted.calls().length, 1);
});

test("every other request goes to the next fetch with the same arguments", async (t) => {
  const m = machine(t);
  const seen = [];
  const answer = new Response("next");
  const fetchImpl = withCodexImages(async (...args) => { seen.push(args); return answer; }, { env: m.env });
  const init = { method: "POST", body: "{}" };
  for (const args of [["https://openrouter.ai/api/v1/images", init], [CODEX_IMAGES_URL], [`${CODEX_IMAGES_URL}/more`, init], [new URL("https://images.example/")]]) {
    assert.equal(await fetchImpl(...args), answer);
    const got = seen.at(-1);
    assert.equal(got[0], args[0]);
    assert.equal(got[1], args[1]);
  }
  assert.deepEqual(m.home.calls(), []);
});

test("a Request object to the codex URL is answered too", async (t) => {
  const m = machine(t);
  const response = await route(m)(new Request(CODEX_IMAGES_URL, { method: "POST", body: JSON.stringify({ prompt: "A kite." }) }));
  assert.equal(response.status, 200);
});

test("a body that codex cannot answer is a 400 with a clear message, and nothing starts", async (t) => {
  const m = machine(t);
  const fetchImpl = route(m);
  const bad = [
    [{ prompt: "p", n: 2 }, /n is 2.*one picture/],
    [{}, /prompt/],
    [{ prompt: "  " }, /prompt/],
    [{ prompt: "p", input_references: [{ type: "image_url", image_url: { url: "https://images.example/a.png" } }] }, /reference 1.*data URL/],
    [{ prompt: "p", input_references: [data("a"), data("b", "image/svg+xml")] }, /reference 2.*data URL/],
    [{ prompt: "p", input_references: "a" }, /input_references/],
    [{ prompt: "p", markup: { url: "data:image/png;base64,AAAA" } }, /markup.*data URL/],
    [{ prompt: "p", background: "transparent" }, /unknown field.*background/i],
    [{ prompt: "p", size: "big" }, /size/],
    [{ prompt: "p", size: "99999x10" }, /size/],
    [{ prompt: "p", output_format: "gif" }, /output_format/],
    [{ prompt: "p", quality: 1 }, /quality/],
    ["not json", /JSON/],
    ["[1]", /JSON object/],
  ];
  for (const [body, words] of bad) {
    const answer = await post(fetchImpl, body);
    assert.equal(answer.status, 400, JSON.stringify(body));
    assert.match(answer.error.message, words);
    assert.deepEqual([answer.error.code, answer.error.metadata], ["invalid_request", { provider_name: "Codex" }]);
  }
  assert.deepEqual([m.home.calls(), m.home.logins()], [[], []]);
});

test("a login that is not a ChatGPT subscription is refused, and is asked again at the next picture", async (t) => {
  const m = machine(t);
  const fetchImpl = route(m);
  for (const login of ["Logged in using an API key - sk-***", "Not logged in", "Logged in using access token"]) {
    m.home.login(login);
    const answer = await post(fetchImpl, { prompt: "p" });
    assert.deepEqual([answer.status, answer.error.code], [401, "codex_login"], login);
    assert.match(answer.error.message, /codex login/);
  }
  assert.deepEqual(m.home.calls(), [], "no picture was asked with such a login");
  m.home.login("Logged in using ChatGPT");
  assert.equal((await post(fetchImpl, { prompt: "p" })).status, 200);
  assert.deepEqual(new Set(m.home.logins()), new Set(["login status"]));
});

test("with no codex program the answer is 401 and says what to do", async (t) => {
  const m = machine(t);
  const empty = { ...m.env, PATH: m.temp };
  for (const [options, words] of [
    [{ env: empty }, /no codex program.*install.*codex login/i],
    [{ env: m.env, executable: join(m.temp, "codex") }, /no codex program at /i],
    [{ env: { ...empty, LLM_KIT_CODEX_EXECUTABLE: "not-there" } }, /LLM_KIT_CODEX_EXECUTABLE/],
    [{ env: m.env, executable: "./bin/codex" }, /absolute path/],
  ]) {
    // The Mac's ChatGPT app has a codex of its own, which a machine with that app would find.
    if (!options.executable && !options.env.LLM_KIT_CODEX_EXECUTABLE && process.platform === "darwin"
      && existsSync("/Applications/ChatGPT.app")) continue;
    const answer = await post(withCodexImages(noNetwork, options), { prompt: "p" });
    assert.equal(answer.status, 401, JSON.stringify(answer));
    assert.match(answer.error.message, words);
  }
  assert.deepEqual(m.home.calls(), []);
});

test("a decline, a spent limit, too many requests, a lost login and every other failure have their own answers", async (t) => {
  const m = machine(t);
  const fetchImpl = route(m);
  for (const [mode, status, code, words] of [
    ["declined", 400, "moderation_blocked", /^Your request was rejected by the safety system.*safety_violations=\[sexual\]/s],
    ["model-declined", 400, "moderation_blocked", /^Your request was rejected by the safety system/],
    ["quota", 429, "codex_quota", /usage limit/],
    ["tool-quota", 429, "codex_quota", /usage_limit_reached/],
    ["rate", 429, "rate_limit_exceeded", /429 Too Many Requests/],
    ["tool-rate", 429, "rate_limit_exceeded", /rate_limit_exceeded/],
    ["expired", 401, "codex_login", /codex login/],
    ["nothing", 502, "codex_failed", /no picture \(exit 0\): codex gave no reason$/],
    ["crash", 502, "codex_failed", /exit 2.*the disk is full/],
    ["bad-thread", 502, "codex_failed", /no picture/],
  ]) {
    m.home.mode(mode);
    const answer = await post(fetchImpl, { prompt: "p" });
    assert.deepEqual([answer.status, answer.error.code, answer.error.metadata.provider_name], [status, code, "Codex"], mode);
    assert.match(answer.error.message, words, mode);
  }
  assert.deepEqual(m.home.threads(), [OTHER_THREAD]);
  for (const call of m.home.calls()) assert.equal(existsSync(dirname(call.cwd)), false);
});

test("the code of a failed tool call comes from the tool's words, whatever the model makes of them", async (t) => {
  const m = machine(t);
  const fetchImpl = route(m);
  for (const [mode, status, code, words] of [
    ["swallowed-declined", 400, "moderation_blocked", /^Your request was rejected by the safety system.*safety_violations=\[sexual\]/s],
    ["swallowed-rate", 429, "rate_limit_exceeded", /rate_limit_exceeded/],
    ["swallowed-quota", 429, "codex_quota", /usage_limit_reached/],
    ["swallowed-expired", 401, "codex_login", /codex login.*401 Unauthorized/s],
    ["swallowed-broken", 502, "codex_failed", /500 Internal Server Error.*The server had an error/],
    ["retold-wrongly", 429, "rate_limit_exceeded", /rate_limit_exceeded/],
    ["unreadable", 502, "codex_failed", /unable to read referenced image at .*Operation not permitted/],
    ["undefined", 502, "codex_failed", /no picture \(exit 0\): codex gave no reason$/],
    // A path can hold lines that look like codex's log. codex writes its own words before a path, so once a call has
    // failed that is not the image service's, the log decides nothing but a refusal.
    ["forged-quota", 502, "codex_failed", /no picture \(exit 0\): unable to read referenced image at/],
    ["forged-rate", 502, "codex_failed", /unable to read referenced image at/],
    ["forged-expired", 502, "codex_failed", /unable to read referenced image at/],
    ["unread-then-declined", 400, "moderation_blocked", /^Your request was rejected by the safety system/],
    ["unread-then-rate", 502, "codex_failed", /unable to read referenced image at/],
    ["indented-swallowed-declined", 400, "moderation_blocked", /^Your request was rejected by the safety system/],
    ["indented-swallowed-rate", 429, "rate_limit_exceeded", /429 Too Many Requests/],
    ["indented-swallowed-quota", 429, "codex_quota", /subscription limit is used up/],
    ["indented-swallowed-expired", 401, "codex_login", /codex login.*401 Unauthorized/s],
  ]) {
    m.home.mode(mode);
    const answer = await post(fetchImpl, { prompt: "p" });
    assert.deepEqual([answer.status, answer.error.code], [status, code], mode);
    assert.match(answer.error.message, words, mode);
    assert.doesNotMatch(answer.error.message, /undefined|can.t help/, mode);
  }
});

test("a thread id that is not a plain id names no folder to read or remove", async (t) => {
  const m = machine(t);
  m.home.mode("bad-thread");
  const { status } = await post(route(m), { prompt: "p" });
  assert.equal(status, 502);
  // The stand-in drew into <home>/generated_images/../../escape, which is outside the home.
  assert.equal(readdirSync(join(m.root, "escape")).length, 1);
});

test("words of the prompt never decide what a failure is", async (t) => {
  const m = machine(t);
  m.home.mode("echo");
  const prompt = "A poster about the safety system, its content policy, a usage limit, 429 Too Many Requests and 401 Unauthorized.";
  const answer = await post(route(m), { prompt });
  assert.deepEqual([answer.status, answer.error.code], [502, "codex_failed"]);
});

test("the overlay words and the shape are in the prompt", async (t) => {
  const m = machine(t);
  m.home.mode("nothing");
  await post(route(m), { prompt: "p", size: "1024x1536", markup: data("overlay") });
  const [call] = m.home.calls();
  assert.match(call.prompt, /<prompt>Tall portrait picture, 2:3 \(1024x1536\)\.\nThe last attached picture is an overlay: [^\n]*\np<\/prompt>/);
  assert.deepEqual(call.images.map((image) => Buffer.from(image.base64, "base64").toString()), ["overlay"]);
});
