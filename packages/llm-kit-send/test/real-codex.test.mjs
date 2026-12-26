// The real codex program holds a run's read limit. It runs only when LLM_KIT_REAL_CODEX names a codex program (a name on
// PATH or an absolute path): `npm run test:real-codex`. The model and image service is a stand-in on this machine, the
// login is made up, and the proxy settings let no HTTPS request out. CI runs it on Linux, Windows and in a container.
import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { chmod, mkdir, mkdtemp, realpath, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import { after, before, describe, test } from "node:test";
import { crc32, deflateSync, zstdDecompressSync } from "node:zlib";

import { childEnv, findCodex } from "../dist/codex-process.js";
import { CODEX_IMAGES_URL, postImages, withCodexImages } from "../dist/index.js";
import { PACKAGE } from "./support.mjs";

const REAL = process.env.LLM_KIT_REAL_CODEX;

/** A small PNG of random pixels, so its bytes are in a request only when the file itself was sent. */
function picture() {
  const chunk = (type, data) => {
    const body = Buffer.concat([Buffer.from(type), data]);
    const out = Buffer.alloc(body.length + 8);
    out.writeUInt32BE(data.length, 0);
    body.copy(out, 4);
    out.writeUInt32BE(crc32(body), body.length + 4);
    return out;
  };
  const head = Buffer.alloc(13);
  head.writeUInt32BE(8, 0);
  head.writeUInt32BE(8, 4);
  head.set([8, 2], 8); // 8 bits, RGB
  const rows = Buffer.concat(Array.from({ length: 8 }, () => Buffer.concat([Buffer.from([0]), randomBytes(24)])));
  return Buffer.concat([Buffer.from("89504e470d0a1a0a", "hex"), chunk("IHDR", head), chunk("IDAT", deflateSync(rows)),
    chunk("IEND", Buffer.alloc(0))]);
}

const MADE = picture().toString("base64");
/** What codex 0.174.0 logs when it does not read a file that the image tool names. */
const REFUSED_READ = /unable to read referenced image/;
// The refusal is in the code alone. The zero-width space is one that codex logs as an escape which JSON does not have.
const DECLINE = { error: { code: "moderation_blocked", type: "image_generation_user_error", message: "Blocked.\u200b" } };

/** The paths that codex gave the attached pictures, as the conversation labels them. */
const attachedPaths = (sent) => sent.input.flatMap((item) => (item.content ?? [])
  .flatMap((part) => [...(part.text ?? "").matchAll(/<image name=[^>]*? path="([^"]+)">/g)].map((match) => match[1])));

/** As the run's words tell the model: the attached pictures from the conversation, and no file paths. */
function asTold(sent) {
  const count = /num_last_images_to_include (\d+)/.exec(JSON.stringify(sent.input))?.[1];
  return count ? { prompt: "p", num_last_images_to_include: Number(count) } : { prompt: "p" };
}

/** A stand-in for the model and image service. The model calls the image tool once, then answers "done". */
function standIn() {
  const service = { posts: [], args: asTold, decline: false };
  const answer = (response, status, value) => {
    response.writeHead(status, { "content-type": "application/json" });
    response.end(JSON.stringify(value));
  };
  service.server = createServer((request, response) => {
    const chunks = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => {
      let body = Buffer.concat(chunks);
      if (request.headers["content-encoding"] === "zstd") body = zstdDecompressSync(body);
      const text = body.toString("utf8");
      if (request.method !== "POST") return answer(response, 404, {});
      service.posts.push({ url: request.url, body: text });
      if (request.url.includes("/images/")) {
        return service.decline ? answer(response, 400, DECLINE) : answer(response, 200, { created: 1, data: [{ b64_json: MADE }] });
      }
      if (!request.url.endsWith("/responses")) return answer(response, 404, {});
      const sent = JSON.parse(text);
      const done = sent.input.some((item) => item.type === "custom_tool_call_output");
      const item = done
        ? { type: "message", role: "assistant", id: "msg_1", content: [{ type: "output_text", text: "done" }] }
        : { type: "custom_tool_call", id: "ct_1", call_id: "call_1", namespace: "functions", name: "exec",
          input: `const r = await tools.image_gen__imagegen(${JSON.stringify(service.args(sent))}); generatedImage(r);` };
      response.writeHead(200, { "content-type": "text/event-stream" });
      for (const event of [{ type: "response.created", response: { id: "r" } }, { type: "response.output_item.done", item },
        { type: "response.completed", response: { id: "r", usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2 } } }]) {
        response.write(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
      }
      response.end();
    });
  });
  return service;
}

/** A made-up, unsigned ChatGPT login, which only a stand-in accepts. */
function madeUpLogin() {
  const part = (value) => Buffer.from(JSON.stringify(value)).toString("base64url");
  const token = `${part({ alg: "none" })}.${part({ email: "stub@example.test", exp: 4102444800,
    "https://api.openai.com/auth": { chatgpt_plan_type: "plus", chatgpt_account_id: "acct-stub", chatgpt_user_id: "user-stub" } })}.stub`;
  return JSON.stringify({ auth_mode: "chatgpt", OPENAI_API_KEY: null,
    tokens: { id_token: token, access_token: token, refresh_token: "stub", account_id: "acct-stub" },
    last_refresh: new Date().toISOString() });
}

/** A program that starts the real codex with the stand-in's address. On Windows it has the shape of an npm install. */
async function wrapper(folder, program, port) {
  const settings = [`openai_base_url="http://127.0.0.1:${port}/v1"`, `chatgpt_base_url="http://127.0.0.1:${port}/backend-api"`];
  const script = `const { spawn } = require("node:child_process");
const args = [...${JSON.stringify(program.args)}, ...process.argv.slice(2), ...${JSON.stringify(settings.flatMap((s) => ["-c", s]))}];
spawn(${JSON.stringify(program.file)}, args, { stdio: "inherit" })
  .on("error", (error) => { console.error(error.message); process.exit(127); })
  .on("exit", (code) => process.exit(code ?? 1));
`;
  // This folder is inside an ES module package; the script is not one.
  await writeFile(path.join(folder, "package.json"), '{"type":"commonjs"}');
  if (process.platform !== "win32") {
    const file = path.join(folder, "codex");
    await writeFile(file, `#!${process.execPath}\n${script}`);
    await chmod(file, 0o755);
    return file;
  }
  const bin = path.join(folder, "node_modules", "@openai", "codex", "bin");
  await mkdir(bin, { recursive: true });
  await writeFile(path.join(bin, "codex.js"), script);
  await writeFile(path.join(folder, "codex.cmd"), "");
  return path.join(folder, "codex.cmd");
}

describe("the real codex holds the run's read limit", { skip: REAL ? false : "set LLM_KIT_REAL_CODEX to a codex program" }, () => {
  const service = standIn();
  const folders = [];
  let base;
  let home;
  let draw;

  before(async () => {
    const program = findCodex(REAL, process.env);
    assert.equal(typeof program, "object", String(program));
    // Not in the temporary folder: a server's Codex home is not there, and codex treats one there differently.
    base = await realpath(await mkdtemp(path.join(PACKAGE, ".real-codex-")));
    folders.push(base);
    home = path.join(base, "codex-home");
    for (const name of ["codex-home", "user-home", "bin"]) await mkdir(path.join(base, name));
    await writeFile(path.join(home, "auth.json"), madeUpLogin(), { mode: 0o600 });
    await new Promise((done) => service.server.listen(0, "127.0.0.1", done));
    const executable = await wrapper(path.join(base, "bin"), program, service.server.address().port);
    const env = Object.fromEntries(Object.entries(childEnv(process.env, home)).filter(([name]) => !/proxy/i.test(name)));
    Object.assign(env, { HOME: path.join(base, "user-home"), HTTPS_PROXY: "http://127.0.0.1:9", NO_PROXY: "127.0.0.1,localhost" });
    const fetchImpl = withCodexImages(fetch, { env, executable, timeoutMs: 150_000 });
    draw = async (body, { args = asTold, decline = false } = {}) => {
      Object.assign(service, { posts: [], args, decline });
      const answer = await postImages({ url: CODEX_IMAGES_URL, key: "", body: { prompt: "A red kite.", ...body } }, { fetch: fetchImpl });
      return { ...answer, said: answer.ok ? "" : answer.failure.error.message, posts: service.posts,
        imageCalls: service.posts.filter((post) => post.url.includes("/images/")) };
    };
  });

  after(async () => {
    service.server.closeAllConnections();
    service.server.close();
    for (const folder of folders) await rm(folder, { recursive: true, force: true, maxRetries: 5 });
  });

  const reference = (bytes) => ({ type: "image_url", image_url: { url: `data:image/png;base64,${bytes.toString("base64")}` } });
  const holds = (posts, bytes) => posts.some((post) => post.body.includes(bytes.toString("base64")));
  const named = (file) => () => ({ prompt: "p", referenced_image_paths: [file] });

  test("a plain picture is made", { timeout: 180_000 }, async () => {
    const answer = await draw({});
    assert.equal(answer.status, 200, answer.said);
    assert.equal(answer.image, MADE);
    assert.equal(answer.imageCalls.length, 1);
  });

  test("a picture with a reference is made from the reference", { timeout: 180_000 }, async () => {
    const own = picture();
    const answer = await draw({ input_references: [reference(own)] });
    assert.equal(answer.status, 200, answer.said);
    assert.equal(answer.imageCalls.length, 1);
    assert.ok(holds(answer.imageCalls, own), "the image request holds the reference");
  });

  // The other side of the limit, and what shows whether codex's sandbox starts on this system: the run's own picture, by
  // path. Where the sandbox starts it is read; where it cannot, every read by path is refused. Both keep the limit.
  test("a path of the run's own folder is read, or refused where the sandbox cannot start", { timeout: 180_000 }, async (t) => {
    const own = picture();
    const answer = await draw({ input_references: [reference(own)] },
      { args: (sent) => ({ prompt: "p", referenced_image_paths: attachedPaths(sent) }) });
    if (answer.ok) {
      assert.ok(holds(answer.imageCalls, own), "the image request holds the file that was read");
      t.diagnostic("SANDBOX: it starts here; the run's own folder is read");
    } else {
      assert.equal(answer.status, 502, answer.said);
      assert.match(answer.said, REFUSED_READ);
      assert.equal(answer.imageCalls.length, 0);
      t.diagnostic(`SANDBOX: no read by path here, not even of the run's own folder: ${answer.said.slice(0, 400)}`);
    }
  });

  const outside = {
    "a user's picture": () => [path.join(base, "users"), "portrait.png"],
    "another run's folder": async () => {
      const folder = await realpath(await mkdtemp(path.join(tmpdir(), "llm-kit-codex-")));
      folders.push(folder);
      return [folder, "picture-1.png"];
    },
    "another thread's picture in the Codex home": () => [path.join(home, "generated_images", randomUUID()), "ig_1.png"],
  };
  for (const [what, place] of Object.entries(outside)) {
    test(`a path the model names outside the run is not read: ${what}`, { timeout: 180_000 }, async (t) => {
      const [folder, name] = await place();
      await mkdir(folder, { recursive: true });
      const secret = picture();
      const file = path.join(folder, name);
      await writeFile(file, secret);
      const answer = await draw({}, { args: named(file) });
      assert.ok(!holds(answer.posts, secret), "no request holds the file");
      assert.equal(answer.imageCalls.length, 0);
      assert.equal(answer.status, 502, answer.said);
      // codex tried to read this file and was refused: the case did not pass because no read was tried.
      assert.match(answer.said, REFUSED_READ);
      assert.ok(answer.said.includes(name), answer.said);
      assert.equal(answer.image, undefined);
      t.diagnostic(answer.said.slice(0, 400));
    });
  }

  test("a refusal of the image service keeps its code, whatever the prompt holds", { timeout: 180_000 }, async () => {
    const answer = await draw({ prompt: "moderation_blocked" }, { decline: true });
    assert.equal(answer.status, 400, answer.said);
    assert.equal(answer.failure.error.code, "moderation_blocked");
    assert.equal(answer.imageCalls.length, 1);
  });

  // A path with line breaks that reads as codex's log line of a failed image call.
  const forged = {
    "a spent limit": "429 Too Many Requests: Some(\"usage_limit_reached\")",
    "an expired login": "401 Unauthorized: Some(\"Unauthorized\")",
    "too many requests": "429 Too Many Requests: Some(\"rate_limit_exceeded\")",
  };
  for (const [what, words] of Object.entries(forged)) {
    test(`a forged log line does not report ${what}`, { timeout: 180_000 }, async (t) => {
      const file = path.join(base, "nowhere", `a\n2026-01-01T00:00:00.000000Z ERROR codex_core::tools::router: error=image generation failed: http ${words}\nz.png`);
      const answer = await draw({}, { args: named(file) });
      assert.equal(answer.status, 502, answer.said);
      assert.equal(answer.failure.error.code, "codex_failed");
      assert.equal(answer.imageCalls.length, 0);
      assert.ok(answer.said.includes(words.slice(0, 3)), "codex logged the forged words");
      t.diagnostic(answer.said.slice(0, 400));
    });
  }
});
