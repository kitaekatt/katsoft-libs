// A login given to a server as a credential string (the `login` option or LLM_KIT_CODEX_LOGIN): where it is placed,
// what is refused, and that it reaches nothing else. Made-up values only; a stand-in codex program; no network.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, readdirSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";

import { CODEX_IMAGES_URL, postImages, setCallLedger, withCodexImages } from "../dist/index.js";
import { machine } from "./codex-stand-in.mjs";
import { ledgerSink } from "./support.mjs";

const SECRET = "made-up-refresh-0001";
const auth = (fields = {}) => JSON.stringify({
  auth_mode: "chatgpt", OPENAI_API_KEY: null, last_refresh: "2026-01-01T00:00:00Z",
  tokens: { id_token: "made-up", access_token: "made-up-access", refresh_token: SECRET, account_id: "made-up" }, ...fields,
});
const credentialOf = (bytes) => `codex-login-1.${Buffer.from(bytes).toString("base64url")}`;
const folderOf = (base, credential) => join(base, `login-${createHash("sha256").update(credential).digest("hex").slice(0, 16)}`);

/** A machine whose environment names no home, and the folder a server would name. */
function server(t) {
  const m = machine(t);
  const base = join(m.root, "lasting", "codex");
  return { ...m, base, env: { ...m.env, CODEX_HOME: base } };
}
const wrap = (m, options = {}) => withCodexImages(fetch, { env: m.env, ...options });
const ask = async (fetchImpl) => {
  const response = await fetchImpl(CODEX_IMAGES_URL, { method: "POST", body: JSON.stringify({ prompt: "p" }) });
  return { status: response.status, ...await response.json() };
};

test("the login option is placed in a home of its own, named by the credential, and codex runs in that home", async (t) => {
  const m = server(t);
  const bytes = auth();
  const credential = credentialOf(bytes);
  const fetchImpl = wrap(m, { login: credential });
  assert.equal(existsSync(m.base), false, "nothing is written before a picture is asked");
  assert.equal((await ask(fetchImpl)).status, 200);
  const folder = folderOf(m.base, credential);
  assert.deepEqual(readdirSync(m.base), [folder.slice(m.base.length + 1)]);
  assert.equal(readFileSync(join(folder, "auth.json"), "utf8"), bytes);
  if (process.platform !== "win32") {
    assert.deepEqual([statSync(folder).mode & 0o777, statSync(join(folder, "auth.json")).mode & 0o777], [0o700, 0o600]);
  }
  const [name] = readdirSync(join(folder, "calls")).filter((file) => file.endsWith(".json"));
  assert.equal(JSON.parse(readFileSync(join(folder, "calls", name), "utf8")).home, folder);
});

test("LLM_KIT_CODEX_LOGIN is read once, the option wins over it, and it reaches no child, message or record", async (t) => {
  const m = server(t);
  const credential = credentialOf(auth());
  m.env.LLM_KIT_CODEX_LOGIN = credential;
  const sink = ledgerSink();
  setCallLedger(sink);
  t.after(() => setCallLedger(null));
  const fetchImpl = wrap(m);
  delete m.env.LLM_KIT_CODEX_LOGIN;
  const answer = await postImages({ url: CODEX_IMAGES_URL, key: "", body: { prompt: "p" } }, { fetch: fetchImpl });
  assert.equal(answer.ok, true);
  const folder = folderOf(m.base, credential);
  const [name] = readdirSync(join(folder, "calls")).filter((file) => file.endsWith(".json"));
  const call = readFileSync(join(folder, "calls", name), "utf8");
  for (const [where, text] of [["the child", call], ["the records", JSON.stringify(sink.records)]]) {
    assert.ok(!text.includes(SECRET) && !text.includes(credential) && !text.includes("LLM_KIT_CODEX_LOGIN"), where);
  }
  m.env.LLM_KIT_CODEX_LOGIN = credential;
  const other = credentialOf(auth({ last_refresh: "2026-02-02T00:00:00Z" }));
  assert.equal((await ask(wrap(m, { login: other }))).status, 200);
  assert.ok(existsSync(folderOf(m.base, other)));
});

test("a second start keeps the login codex renewed, and a new credential has a folder beside the old one", async (t) => {
  const m = server(t);
  const first = credentialOf(auth());
  await ask(wrap(m, { login: first }));
  const renewed = auth({ last_refresh: "2026-03-03T00:00:00Z" });
  writeFileSync(join(folderOf(m.base, first), "auth.json"), renewed);
  assert.equal((await ask(wrap(m, { login: first }))).status, 200);
  assert.equal(readFileSync(join(folderOf(m.base, first), "auth.json"), "utf8"), renewed);
  const next = credentialOf(auth({ last_refresh: "2026-04-04T00:00:00Z" }));
  await ask(wrap(m, { login: next }));
  assert.equal(readdirSync(m.base).length, 2);
  assert.equal(readFileSync(join(folderOf(m.base, first), "auth.json"), "utf8"), renewed);
});

test("starts at once place one whole folder and leave nothing else", async (t) => {
  const m = server(t);
  const credential = credentialOf(auth());
  const answers = await Promise.all(Array.from({ length: 3 }, () => ask(wrap(m, { login: credential }))));
  assert.deepEqual(answers.map((answer) => answer.status), [200, 200, 200]);
  assert.deepEqual(readdirSync(m.base), [folderOf(m.base, credential).slice(m.base.length + 1)]);
});

test("a credential needs a named home that is not the developer's ~/.codex", (t) => {
  const m = server(t);
  const login = credentialOf(auth());
  mkdirSync(join(m.root, ".codex", "inside"), { recursive: true });
  const refused = [{ env: { ...m.env, CODEX_HOME: undefined } }, { home: join(m.root, ".codex") },
    { home: join(m.root, ".codex", "inside", "new") }];
  if (process.platform !== "win32") {
    symlinkSync(join(m.root, ".codex"), join(m.root, "link"));
    refused.push({ home: join(m.root, "link", "server") });
  }
  for (const options of refused) {
    assert.throws(() => wrap(m, { login, ...options }), (error) => error instanceof TypeError && /home/.test(error.message) && !error.message.includes(SECRET));
  }
  assert.doesNotThrow(() => wrap(m, { login, home: join(m.root, ".codex-server") }));
  assert.doesNotThrow(() => wrap(m, { home: join(m.root, ".codex") }), "without a credential ~/.codex is an ordinary home");
});

test("a string that is not a ChatGPT subscription login is a 401, and nothing is written", async (t) => {
  const m = server(t);
  const bad = [
    "made-up", "codex-login-2.e30", "codex-login-1.", `${credentialOf(auth())}=`, `${credentialOf(auth())}\n`, "codex-login-1.e3+/",
    credentialOf("not json"), credentialOf("[1]"), credentialOf("null"),
    credentialOf(auth({ auth_mode: "apikey", OPENAI_API_KEY: "made-up-key" })),
    credentialOf(auth({ auth_mode: undefined, OPENAI_API_KEY: "made-up-key" })),
    credentialOf(auth({ auth_mode: "chatgptAuthTokens" })),
    credentialOf(auth({ tokens: undefined })),
    credentialOf(auth({ tokens: { access_token: "made-up-access" } })),
    credentialOf(JSON.stringify({ auth_mode: "chatgpt", OPENAI_API_KEY: "made-up-key" })),
  ];
  for (const login of bad) {
    const answer = await ask(wrap(m, { login }));
    assert.deepEqual([answer.status, answer.error.code], [401, "codex_login"], login);
    assert.match(answer.error.message, /codex login --device-auth.*import a new credential/s);
    assert.ok(answer.error.message.includes(`CODEX_HOME=${m.base} `), "sign in without the credential, in the named home");
    // Nothing of the value is quoted; the words themselves name the form.
    for (const secret of [SECRET, "made-up-key", "made-up-access", login.slice("codex-login-1.".length)]) {
      if (secret.length > 3) assert.ok(!answer.error.message.includes(secret), answer.error.message);
    }
  }
  assert.equal(existsSync(m.base), false);
});

test("a browser sign-in, which also stores a key, is a subscription login, as codex reads it", async (t) => {
  const m = server(t);
  for (const fields of [{ OPENAI_API_KEY: "made-up-key" }, { auth_mode: undefined }]) {
    assert.equal((await ask(wrap(m, { login: credentialOf(auth(fields)) }))).status, 200);
  }
});

test("a login that no longer works is a 401 with both ways to repair it, and none of its words", async (t) => {
  const m = server(t);
  const login = credentialOf(auth());
  await ask(wrap(m, { login }));
  writeFileSync(join(folderOf(m.base, login), "login.txt"), `Not logged in: ${SECRET}`);
  const answer = await ask(wrap(m, { login }));
  assert.deepEqual([answer.status, answer.error.code], [401, "codex_login"]);
  assert.match(answer.error.message, new RegExp(`CODEX_HOME=\\S*login-[0-9a-f]{16} codex login --device-auth.*import a new credential.*LLM_KIT_CODEX_LOGIN`, "s"));
  assert.ok(!answer.error.message.includes(SECRET));
});
