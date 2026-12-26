// What a Codex run may read. The image tool takes file paths, and a prompt holds the words of an application's users,
// so a run is given a permission profile that reads its own folder and what codex itself needs. A stand-in codex program
// shows what codex is told; that codex enforces it was checked with codex 0.174.0 on a Mac (README).
import assert from "node:assert/strict";
import { dirname } from "node:path";
import { test } from "node:test";

import { CODEX_IMAGES_URL, withCodexImages } from "../dist/index.js";
import { machine } from "./codex-stand-in.mjs";

const data = (text) => ({ type: "image_url", image_url: { url: `data:image/png;base64,${Buffer.from(text).toString("base64")}` } });
async function post(m, body = {}) {
  const fetchImpl = withCodexImages(fetch, { env: m.env });
  const response = await fetchImpl(CODEX_IMAGES_URL, { method: "POST", body: JSON.stringify({ prompt: "p", ...body }) });
  return { status: response.status, ...await response.json() };
}
const values = (args, flag) => args.flatMap((arg, i) => arg === flag ? [args[i + 1]] : []);

test("codex is told to read the run's own folder and what codex needs, and no other file", async (t) => {
  const m = machine(t);
  assert.equal((await post(m, { input_references: [data("first"), data("second")] })).status, 200);
  const [call] = m.home.calls();
  // `-s` would name a sandbox mode, which reads the whole disk; codex does not take it beside a permission profile.
  assert.ok(!call.args.includes("-s") && !call.args.includes("--sandbox"));
  const settings = values(call.args, "-c");
  assert.ok(settings.includes('default_permissions="llm_kit"'));
  const profile = settings.filter((setting) => setting.startsWith("permissions."));
  assert.equal(profile.length, 1);
  const granted = /^permissions\.llm_kit\.filesystem=\{":minimal"="read", ("(?:[^"\\]|\\.)*")="read"\}$/.exec(profile[0]);
  assert.ok(granted, profile[0]);
  // The real path, which is what the system's sandbox compares: the folder of codex's own working folder and pictures.
  const folder = JSON.parse(granted[1]);
  assert.equal(dirname(call.cwd), folder);
  assert.deepEqual(call.images.map((image) => dirname(image.file)), [folder, folder]);
});

test("the model is told to hand the attached pictures to the tool without a file path", async (t) => {
  const m = machine(t);
  await post(m, { input_references: [data("first"), data("second")] });
  await post(m);
  const [withPictures, without] = m.home.calls();
  // A container may not let codex's sandbox start, and then no path can be read at all.
  assert.match(withPictures.prompt, /num_last_images_to_include 2\b.*no file paths/);
  assert.doesNotMatch(without.prompt, /num_last_images_to_include|file path/);
});

test("a codex older than 0.174.0 is refused before it runs, because it may read any file", async (t) => {
  const m = machine(t);
  for (const version of ["codex-cli 0.173.9", "codex-cli 0.99.0", "made-up"]) {
    m.home.version(version);
    const answer = await post(m);
    assert.deepEqual([answer.status, answer.error.code], [401, "codex_login"], version);
    assert.match(answer.error.message, /0\.174\.0.*update/s, version);
    assert.ok(answer.error.message.includes(version), answer.error.message);
  }
  assert.deepEqual(m.home.calls(), []);
  for (const version of ["codex-cli 0.174.0", "codex-cli 0.181.0-alpha.23", "codex-cli 1.0.0"]) {
    m.home.version(version);
    assert.equal((await post(m)).status, 200, version);
  }
});
